#!/usr/bin/env python3
"""Step 1b of a capture: the hands, each looked at close up.

  python3 tools/mocap/hands.py clip.mp4 OUT.npz     # reads OUT.npz (capture.py), writes OUT.hands.npz

In a picture of a whole person a hand is a few pixels to the body model, which then draws a likely hand rather than the one
there. Here every hand big enough to see is cut out of the clip and read by SAM 3D Body's own hand network, whose wrist and
fingers replace the body's. In a grip the network may well read the other person's hand, so a hand is turned down
when it does not end its own arm, bends as no wrist does, or is the one somebody else has. About 11 s per person and frame on four CPU cores; it goes on where it stopped.
"""
import argparse
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import models
import readings

SEEN = {"l": slice(42, 63), "r": slice(21, 42)}      # of the 70 keypoints: each finger from its tip, the wrist last
SMALLEST = 20          # pixels from wrist to fingertip; under this there is nothing to see
LENGTH = 0.19          # metres, the same
WRIST = np.array([1.7, 1.0, 1.5])      # radians a wrist turns, bends sideways, and bends, at the most and a little over


def picks(d):
    """The reading solve.py will take, for every frame and person; -1 where there is none."""
    return np.stack([readings.choose(d["have"][:, p], d["fit"][:, p], d["kp3d"][:, p], d["cam_t"][:, p], d["R"], float(d["fps"]))
                     for p in range(d["have"].shape[1])], 1)


def judge(params, kp, body, length, agrees):
    """Which hands to believe [people, 2] in one frame: params [p, 204], kp and body [p, 2, 21, 2], length [p], agrees [p, 2]."""
    ok = np.zeros(agrees.shape, bool)
    off = np.linalg.norm(kp[:, :, 20] - body[:, :, 20], axis=2) / length[:, None]
    for p in range(len(params)):
        for s in (0, 1):
            wrist = np.abs(params[p, [47, 48, 49] if s == 0 else [37, 38, 39]])
            ok[p, s] = (wrist < WRIST).all() and off[p, s] < 0.6
    # One hand read as two people's, or as both of one's: it is whose arm it ends.
    every = [(p, s) for p in range(len(params)) for s in (0, 1)]
    for q, a in enumerate(every):
        for b in every[:q]:
            if ok[a] and ok[b] and np.linalg.norm(kp[a] - kp[b], axis=1).mean() < 0.3 * min(length[a[0]], length[b[0]]):
                worse = max((a, b), key=lambda x: (not agrees[x], off[x]))
                ok[worse] = False
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("capture")
    a = ap.parse_args()
    d = np.load(a.capture)
    out = os.path.splitext(a.capture)[0] + ".hands.npz"
    pick = picks(d)
    n, m = pick.shape
    z = d["cam_t"][np.arange(n)[:, None], np.arange(m)[None], np.maximum(pick, 0), 2]
    length = LENGTH * d["focal"][:, None] / np.maximum(z, 0.3)
    r = {"pick": pick, "times": d["times"], "params": np.zeros((n, m, 204), np.float32), "ok": np.zeros((n, m, 2), bool), "agrees": np.zeros((n, m, 2), bool),
         "read": np.zeros((n, m), bool), "kp2d": np.zeros((n, m, 2, 21, 2), np.float32), "length": length.astype(np.float32),
         "of": np.zeros((n, m, 204), np.float32)}
    for i in range(n):
        for p in range(m):
            if pick[i, p] >= 0:
                r["of"][i, p] = d["params"][i, p, pick[i, p]]
    if os.path.exists(out):
        o = np.load(out)
        if "agrees" in o and o["of"].shape == r["of"].shape and np.allclose(o["times"], d["times"]):
            same = np.abs(o["of"] - r["of"]).max(2) < 1e-6
            for k in ("params", "agrees", "read", "kp2d"):
                r[k][same] = o[k][same]
    todo = [(i, p) for i in range(n) for p in range(m) if pick[i, p] >= 0 and length[i, p] >= SMALLEST and not r["read"][i, p]]
    small = int((length < SMALLEST).sum())
    if small:
        print("hands are under %d pixels in %d of %d: too small to read" % (SMALLEST, small, n * m))
    if todo:
        reader = models.Hands()
        video = cv2.VideoCapture(a.clip)
        native = video.get(cv2.CAP_PROP_FPS) or 25.0
        at, image, t0, failed = -1, None, time.time(), 0
        for q, (i, p) in enumerate(todo, 1):
            f = int(round(float(d["times"][i]) * native))
            while at < f and video.grab():
                at += 1
                if at == f:
                    image = video.retrieve()[1]
            c = pick[i, p]
            body = d["kp2d"][i, p, c]
            try:
                r["params"][i, p], r["agrees"][i, p], r["kp2d"][i, p] = reader(image, r["of"][i, p], d["shape"][i, p, c], body, length[i, p], float(d["focal"][i]), float(d["roll"][i, p, c]))
            except Exception as e:      # the export knows only the ways a wrist was turned when it was made
                failed += 1
                if failed > 0.2 * len(todo) + 3:
                    raise
                print("frame %d: a hand could not be read (%s)" % (i, str(e).splitlines()[0][:90]))
            else:
                r["read"][i, p] = True
            if q % 10 == 0 or q == len(todo):
                np.savez(out, **r)
                each = (time.time() - t0) / q
                print("hands %d/%d, %.1f s each, %.0f min left" % (q, len(todo), each, each * (len(todo) - q) / 60), flush=True)
    for i in range(n):
        c = np.maximum(pick[i], 0)
        body = np.stack([np.stack([d["kp2d"][i, p, c[p]][SEEN[s]] for s in "lr"]) for p in range(m)])
        r["ok"][i] = judge(r["params"][i], r["kp2d"][i], body, length[i], r["agrees"][i]) & r["read"][i][:, None]
    np.savez_compressed(out, **r)
    print("%s: %d of %d hands read, the rest from the body" % (out, r["ok"].sum(), 2 * n * m))


if __name__ == "__main__":
    main()
