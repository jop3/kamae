#!/usr/bin/env python3
"""Step 0 of a long film: where one technique ends and the next begins.

  python3 tools/mocap/rounds.py film.mp4 [--every 0.2] [--sheet OUT.jpg] [--out OUT.json]

In a filmed series two people meet, one throws or pins the other, they part, and meet again. So people are looked for
some times a second, and a round runs from when the two come together until the one thrown is down and they are apart, or up again after a
pin. Writes the rounds and a sheet with some pictures of each, to be named by someone who knows: a round can be
two techniques, or none. About 3 minutes a minute of film at the default.
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def two(dets, was, H):
    """The two people of a frame, by size, sureness and nearness to where they were: [(x, foot, height)] left to right, fewer if they are one blob."""
    c = [(0.5 * (d[0] + d[2]), d[3], d[3] - d[1], d[4], d[2] - d[0]) for d in dets if d[4] > 0.4]
    big = max([max(x[2], x[4]) for x in c], default=0)
    c = [x for x in c if max(x[2], x[4]) > 0.45 * big]
    near = lambda x: min([abs(x[0] - w[0]) for w in was], default=0) / H
    c.sort(key=lambda x: near(x) - x[3])
    return sorted(x[:3] for x in c[:2])


def series(found, every, H, wide):
    """gap [n]: how far apart the two are, in heights of a standing person (0 when they are one blob, much when one has left the picture); low [n]: how low the lower one is, 1 upright."""
    gap, low = np.zeros(len(found)), np.ones(len(found))
    was = None
    for i, f in enumerate(found):
        if len(f) == 2:
            gap[i] = np.hypot(f[1][0] - f[0][0], f[1][1] - f[0][1]) / H
            was = f
        elif len(f) == 1 and was:
            gone = max(was, key=lambda x: abs(x[0] - f[0][0]))            # last seen at the edge of the picture: out of it
            gap[i] = 9.0 if min(gone[0], wide - gone[0]) < 0.35 * H and abs(gone[0] - f[0][0]) > 0.6 * H else 0.0
        if f:
            low[i] = min(x[2] for x in f) / H
    k = max(1, int(round(0.4 / every))) | 1
    med = lambda x: np.median(np.lib.stride_tricks.sliding_window_view(np.pad(x, k // 2, mode="edge"), k), 1)
    return med(gap), med(low)


def cut(gap, low, every, near=0.62, apart=0.8, least=0.8, lead=0.7, tail=0.4):
    """[(start, end)] seconds of the rounds in it."""
    out, n, i = [], len(gap), 0
    while i < n:
        if not (gap[i] < near and low[i] > 0.7):
            i += 1
            continue
        a = i
        while a > 0 and gap[a - 1] < 1.0 and gap[a - 1] >= gap[a] and low[a - 1] > 0.7 and (i - a) * every < 1.5:
            a -= 1
        down = False
        while i < n:
            down |= low[i] < 0.6
            if down and low[i] > 0.75 or gap[i] > apart:          # up again; or thrown away
                break
            i += 1
        while i < n and not down and gap[i] > apart and low[i] > 0.6 and low[i:i + int(1.2 / every)].min(initial=1) < 0.6:
            i += 1                                                 # thrown, and not on the mat yet
        parts, side = [a], int(1.6 / every)
        while (i - parts[-1]) * every > 6:                             # one may have been down behind the other, unseen: where they stand well apart
            k = [j for j in range(parts[-1] + side, i - side) if low[j] > 0.65 and gap[j] >= 0.45
                 and gap[j] > gap[j - side:j].min() + 0.25 and gap[j] > gap[j + 1:j + side].min() + 0.25]
            if not k:
                break
            parts.append(k[0])
        for b, e in zip(parts, parts[1:] + [i]):
            if (e - b) * every >= least:
                out.append((max(0, b * every - lead), min(n * every, e * every + tail)))
        i += 1
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("film"); ap.add_argument("--every", type=float, default=0.2); ap.add_argument("--sheet"); ap.add_argument("--out")
    a = ap.parse_args()
    cache = os.path.splitext(a.out or a.film)[0] + ".people.npz"
    v = cv2.VideoCapture(a.film)
    fps, total = v.get(cv2.CAP_PROP_FPS), v.get(cv2.CAP_PROP_FRAME_COUNT)
    step = max(1, int(round(a.every * fps)))
    every, dets, small = step / fps, [], []
    old = np.load(cache, allow_pickle=False) if os.path.exists(cache) else None
    if old is not None and abs(float(old["every"]) - every) > 1e-6:
        old = None
    if old is None:
        import models
        detect = models.Detector()
    k = 0
    while v.grab():
        if k % step == 0:
            ok, im = v.retrieve()
            i = k // step
            dets.append(old["d"][old["i"] == i] if old is not None else np.asarray(detect(im)).reshape(-1, 5))
            small.append(cv2.resize(im, (240, int(240 * im.shape[0] / im.shape[1])), interpolation=cv2.INTER_AREA))
        k += 1
    np.savez_compressed(cache, every=every, d=np.concatenate(dets), i=np.repeat(np.arange(len(dets)), [len(x) for x in dets]))
    tall = [x[3] - x[1] for d in dets for x in d if x[4] > 0.6]
    H = float(np.percentile(tall, 80))
    found, was = [], []
    for d in dets:
        f = two(d, was, H)
        was = f if len(f) == 2 else was
        found.append(f)
    gap, low = series(found, every, H, v.get(cv2.CAP_PROP_FRAME_WIDTH))
    rounds = cut(gap, low, every)
    for r, (s, e) in enumerate(rounds):
        print("%2d  %6.1f - %6.1f  (%.1f s)" % (r + 1, s, e, e - s))
    if a.out:
        json.dump({"film": os.path.basename(a.film), "rounds": [[round(s, 2), round(e, 2)] for s, e in rounds]}, open(a.out, "w"), indent=1)
    if a.sheet:
        rows = []
        for r, (s, e) in enumerate(rounds):
            row = []
            for t in np.linspace(s, e, 8):
                im = small[min(len(small) - 1, int(round(t / every)))].copy()
                cv2.putText(im, "%d  %.1f" % (r + 1, t), (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2, cv2.LINE_AA)
                row.append(im)
            rows.append(np.hstack(row))
        cv2.imwrite(a.sheet, np.vstack(rows))
        print(a.sheet)


if __name__ == "__main__":
    main()
