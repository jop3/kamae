#!/usr/bin/env python3
"""Step 1 of a capture: a clip -> what every frame says about the two people in it.

  python3 tools/mocap/capture.py clip.mp4 OUT.npz [--start 2.5] [--end 8] [--fps 15]
          [--people "210,280 330,270"] [--focal PX]

--people names Tori then Uke by a point on each in the first frame (pixels). Without it the two
largest people are taken and the one on the left is called Tori; `solve.py --swap` turns that round
later without capturing again.

This is the slow step (about 5 s per person and frame on four CPU cores; a fraction of a second with a
GPU build of ONNX Runtime). Every frame is kept as it is done, so a run that stops goes on where it was.
Everything after it (solve.py) takes seconds and can be repeated at will.
"""
import argparse
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import camera
import models


def frames(clip, start, end, fps):
    """The clip's frames at most `fps` a second, with their times. Upright, square pixels."""
    cap = cv2.VideoCapture(clip)
    if not cap.isOpened():
        raise SystemExit("cannot open %s" % clip)
    native = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1.0, native / fps)
    i, want = 0, start * native
    out = []
    while True:
        ok = cap.grab()
        if not ok or (end is not None and i / native > end):
            break
        if i >= want - 1e-6:
            ok, img = cap.retrieve()
            if ok:
                out.append((i / native, img))
            want += step
        i += 1
    if not out:
        raise SystemExit("no frames between %s and %s s" % (start, end))
    return out, native / step


def iou(a, b):
    x = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    y = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = lambda r: max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])
    return x * y / max(area(a) + area(b) - x * y, 1e-6)


def clothes(img, kp2d):
    """Colour of the jacket and of the trousers or hakama (Lab), to tell two people apart after one
    has been behind the other."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    out = []
    for quad in ((5, 6, 10, 9), (9, 10, 12, 11)):
        mask = np.zeros(img.shape[:2], np.uint8)
        cv2.fillConvexPoly(mask, cv2.convexHull(kp2d[list(quad)].astype(np.int32)), 255)
        out += list(cv2.mean(lab, mask)[:3])
    return out


def choose(dets, points):
    if len(dets) == 0:
        raise SystemExit("nobody found in the first frame; start where the people are in view")
    if points:
        picked = []
        for p in points:
            inside = [d for d in dets if d[0] <= p[0] <= d[2] and d[1] <= p[1] <= d[3] and not any(d is q for q in picked)]
            if not inside:
                raise SystemExit("nobody at %s in the first frame; people are at %s" % (p, dets[:, :4].astype(int).tolist()))
            # Of the boxes around the point, the one it is most in the middle of.
            picked.append(min(inside, key=lambda d: abs((d[0] + d[2]) / 2 - p[0]) / (d[2] - d[0]) + abs((d[1] + d[3]) / 2 - p[1]) / (d[3] - d[1])))
        return [d[:4] for d in picked]
    big = sorted(dets, key=lambda d: -(d[3] - d[1]))[:2]
    return [d[:4] for d in sorted(big, key=lambda d: d[0] + d[2])]


def key_boxes(args, names, times):
    """--at "SECONDS WHO x0,y0,x1,y1": where a person is at a moment, said by whoever looked."""
    keys = [{} for _ in names]
    for text in args or []:
        try:
            t, who, box = text.split()
            box = np.array([float(v) for v in box.split(",")])
            k = names.index(who.lower())
            assert len(box) == 4 and box[2] > box[0] and box[3] > box[1]
        except (ValueError, AssertionError):
            raise SystemExit('--at "%s": expected "SECONDS %s x0,y0,x1,y1"' % (text, "|".join(names)))
        keys[k][int(np.argmin(np.abs(np.array(times) - float(t))))] = box
    return keys


def track(dets, first, keys):
    """The box to look in for each person on every frame. A detection where they were heading is
    theirs; between two of those (one behind the other, on the mat, where detectors fail) the box
    goes evenly from the one to the other. `keys` ({frame: box} per person) are not argued with."""
    n, m = len(dets), len(first)
    boxes, seen = np.zeros((n, m, 4)), np.zeros((n, m), bool)
    sure = [dict(k) for k in keys]
    for k in range(m):
        sure[k].setdefault(0, np.array(first[k], float))
    last = [(0, sure[k][0], np.zeros(4)) for k in range(m)]
    for i in range(1, n):
        predicted = []
        for k in range(m):
            t0, b0, v = last[k]
            ahead = min((t for t in keys[k] if t > i), default=None)
            if ahead is not None:
                predicted.append(b0 + (keys[k][ahead] - b0) * (i - t0) / (ahead - t0))
            else:   # carried on at the speed they had, less and less: people stop
                predicted.append(b0 + v * (1 - 0.8 ** (i - t0)) / 0.2 * 0.8)
        pairs = sorted(((iou(d, p), a, k) for a, d in enumerate(dets[i]) for k, p in enumerate(predicted)
                        if i not in keys[k]), reverse=True)
        used = set()
        for score, a, k in pairs:
            if score > 0.45 and i not in sure[k] and a not in used:
                sure[k][i] = dets[i][a][:4].astype(float)
                used.add(a)
        for k in range(m):
            if i in sure[k]:
                t0, b0, _ = last[k]
                last[k] = (i, sure[k][i], np.clip((sure[k][i] - b0) / (i - t0), -30, 30))
    for k in range(m):
        t = np.array(sorted(sure[k]))
        at = np.array([sure[k][x] for x in t])
        boxes[:, k] = np.stack([np.interp(np.arange(n), t, at[:, c]) for c in range(4)], 1)
        seen[t, k] = True
    return boxes, seen


def track_sheet(path, shots, boxes, seen, names, every, tile=560):
    """The boxes over the clip, with a scale in the clip's own pixels, to check before the slow step."""
    h, w = shots[0][1].shape[:2]
    r = tile / w
    colours = [(40, 140, 255), (255, 150, 40)]
    tiles, due = [], -1e9
    for i, (t, img) in enumerate(shots):
        if t < due - 1e-6 and i != len(shots) - 1:
            continue
        due = t + every
        v = cv2.resize(img, (tile, int(h * r)))
        for x in range(0, w, 100 if w <= 1000 else 200):
            cv2.line(v, (int(x * r), 0), (int(x * r), 6), (255, 255, 255), 1)
            cv2.putText(v, str(x), (int(x * r) + 2, 16), 0, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
        for y in range(0, h, 100 if w <= 1000 else 200):
            cv2.line(v, (0, int(y * r)), (6, int(y * r)), (255, 255, 255), 1)
            cv2.putText(v, str(y), (8, int(y * r) + 4), 0, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
        for k, name in enumerate(names):
            b = (boxes[i, k] * r).astype(int)
            cv2.rectangle(v, tuple(b[:2].tolist()), tuple(b[2:].tolist()), colours[k], 2 if seen[i, k] else 1)
            cv2.putText(v, name if seen[i, k] else name + "?", (int(b[0]) + 3, int(b[3]) - 5), 0, 0.5, colours[k], 1, cv2.LINE_AA)
        cv2.putText(v, "%.2f s" % t, (tile - 80, 20), 0, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
        tiles.append(v)
    while len(tiles) % 3:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(path, np.vstack([np.hstack(tiles[k:k + 3]) for k in range(0, len(tiles), 3)]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--people", help='"x,y x,y": a point on Tori, then on Uke, in the first frame')
    ap.add_argument("--solo", action="store_true", help="one person (ukemi, a kata alone)")
    ap.add_argument("--at", action="append", metavar='"SECONDS WHO x0,y0,x1,y1"',
                    help="where tori or uke is at a moment, in the clip's pixels, when the tracking has it wrong (repeat)")
    ap.add_argument("--track-only", action="store_true", help="stop after OUT.track.jpg, the boxes to check (seconds)")
    ap.add_argument("--focal", type=float, help="focal length in pixels of the clip, if known")
    a = ap.parse_args()
    models.fetch()
    shots, fps = frames(a.clip, a.start, a.end, a.fps)
    h, w = shots[0][1].shape[:2]
    detect = models.Detector()
    dets = [detect(img) for _, img in shots]
    cam = camera.Tracker((w, h))
    for (_, img), d in zip(shots, dets):
        cam.add(img, d)
    view = cam.solve(a.focal)
    print("%d frames at %.1f fps, %dx%d; focal %.0f px (%s), camera turned %.1f deg, off by %.1f px" % (
        len(shots), fps, w, h, view["focal"][0], view["focal_from"],
        np.degrees(np.arccos(np.clip((np.trace(view["R"][-1]) - 1) / 2, -1, 1))), np.nanmedian(view["residual_px"])), flush=True)
    if view["lost"]:
        print("the background was lost at %s s: a cut in the clip? Capture each side on its own."
              % ", ".join("%.2f" % shots[i][0] for i in view["lost"][:8]), flush=True)
    points = [tuple(float(v) for v in p.split(",")) for p in a.people.split()] if a.people else None
    boxes = choose(dets[0], points)
    if a.solo:
        boxes = boxes[:1] if points else [max(dets[0], key=lambda d: d[3] - d[1])[:4]]
    if len(boxes) < 2 and not a.solo:
        raise SystemExit("only one person in the first frame (--solo if that is right)")
    n, m = len(shots), len(boxes)
    names = ["tori", "uke"][:m]
    times = [t for t, _ in shots]
    boxes, seen = track(dets, boxes, key_boxes(a.at, names, times))
    sheet = os.path.splitext(a.out)[0] + ".track.jpg"
    track_sheet(sheet, shots, boxes, seen, names, 0.25 if times[-1] - times[0] < 12 else 0.5)
    for k in range(m):
        gaps, t = [], 0
        while t < n:
            if not seen[t, k]:
                e = t
                while e + 1 < n and not seen[e + 1, k]:
                    e += 1
                gaps.append("%.2f-%.2f" % (times[t], times[e]))
                t = e
            t += 1
        if gaps:
            print("%s is not found, only guessed at: %s s" % (names[k], ", ".join(gaps)))
    print("the boxes to check: %s" % sheet, flush=True)
    if a.track_only:
        return
    data = {"shape": np.zeros((n, m, 45), np.float32), "params": np.zeros((n, m, 204), np.float32),
            "cam_t": np.zeros((n, m, 3), np.float32), "kp3d": np.zeros((n, m, 70, 3), np.float32),
            "kp2d": np.zeros((n, m, 70, 2), np.float32), "box": boxes.astype(np.float32),
            "clothes": np.zeros((n, m, 6), np.float32), "detected": seen}
    done = np.zeros((n, m), bool)
    # What an earlier run saw in the same box of the same frame, whole or stopped halfway, holds.
    partial = a.out + ".partial.npz"
    for old in (partial, a.out):
        if not os.path.exists(old):
            continue
        o = np.load(old)
        if str(o["clip"]) != os.path.basename(a.clip) or "clothes" not in o:
            continue
        have = o["done"] if "done" in o else np.ones(o["box"].shape[:2], bool)
        for i in range(n):
            at = np.nonzero(np.abs(o["times"] - times[i]) < 1e-3)[0]
            if len(at) == 0 or abs(o["focal"][at[0]] / view["focal"][i] - 1) > 0.01:
                continue
            for k in range(m):
                for q in range(have.shape[1]):
                    if not done[i, k] and have[at[0], q] and np.abs(o["box"][at[0], q] - boxes[i, k]).max() < 1.5:
                        for x in ("shape", "params", "cam_t", "kp3d", "kp2d", "clothes"):
                            data[x][i, k] = o[x][at[0], q]
                        done[i, k] = True
    todo = [(i, k) for i in range(n) for k in range(m) if not done[i, k]]
    if len(todo) < n * m:
        print("%d of %d person-frames are there already" % (n * m - len(todo), n * m), flush=True)
    common = dict(clip=os.path.basename(a.clip), size=np.array([w, h]), fps=fps, times=np.array(times), R=view["R"],
                  focal=view["focal"], by_hand=bool(a.at), focal_from=view["focal_from"], residual_px=view["residual_px"])
    body = models.Body() if todo else None
    t0 = time.time()
    for c, (i, k) in enumerate(todo, 1):
        r = body(shots[i][1], boxes[i, k], view["focal"][i])
        data["shape"][i, k] = r["shape"]; data["params"][i, k] = r["model_params"]
        data["cam_t"][i, k] = r["cam_t"]; data["kp3d"][i, k] = r["kp3d"]; data["kp2d"][i, k] = r["kp2d"]
        data["clothes"][i, k] = clothes(shots[i][1], r["kp2d"])
        done[i, k] = True
        if c % 10 == 0 or c == len(todo):
            np.savez(partial, done=done, **common, **data)
            each = (time.time() - t0) / c
            print("%d/%d, %.1f s each, %.0f min left" % (c, len(todo), each, each * (len(todo) - c) / 60), flush=True)
    np.savez_compressed(a.out, **common, **data)
    if os.path.exists(partial):
        os.remove(partial)
    print(a.out)


if __name__ == "__main__":
    main()
