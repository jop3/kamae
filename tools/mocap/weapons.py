#!/usr/bin/env python3
"""Step 1c of a capture: where the bokken or the jo is in every frame.

  python3 tools/mocap/weapons.py clip.mp4 OUT.npz --tori bokken --uke bokken [--sheet OUT.jpg]

A stick is thin, straight and of a known length, and starts at the hands that hold it. So from each person's hands, straight lines in
every direction are tried over what is thin and darker than its surroundings, and of the likely ones the chain is kept that
swings as a weapon does. Writes OUT.weapons.npz: for every person and frame the line in the picture (from the hands to the
tip; a jo from end to end) and how surely it is seen. solve.py makes a weapon in space of it, with the hands on it. Seconds.
"""
import argparse
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hands

LENGTH = {"bokken": 1.02, "jo": 1.28}
PAST_HANDS = {"bokken": 0.90, "jo": 1.28}      # metres of it that can stick out from between the hands
ANGLES = np.radians(np.arange(0, 360, 3))
KEEP = 10


def thin(image, width, bodies=None):
    """How much of a thin dark thing each pixel is part of, 0..1; `width` pixels at the most. Folds, arms and belts are such
    things too, so what lies on a body counts for less, and off them a cut so fast that it is a blur counts."""
    g = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * width + 1,) * 2)
    b = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, k).astype(np.float32)
    if bodies is None:
        return np.clip(b / 30, 0, 1)
    return np.where(bodies, 0.6 * np.clip(b / 30, 0, 1), np.clip((b - 3) / 14, 0, 1)).astype(np.float32)


def lines(E, grip, longest, reach, towards=np.zeros(2), both=False):
    """The likeliest lines from about `grip`: [(score, angle, start [2], length, score by sight alone)], best first, one for each direction.
    towards [2]: from the rear hand to the front one, 1 for as far apart as they get; the tip is on that side.
    both: a jo, that sticks out on both sides of the hands and has no tip: from end to end, each line once either way round."""
    s = np.arange(0, longest, 1.0)
    o = np.arange(-reach, reach + 1, 2.0)
    ox, oy = (x.ravel() for x in np.meshgrid(o, o))
    ux, uy = np.cos(ANGLES), np.sin(ANGLES)
    x = grip[0] + ox[:, None, None] + ux[None, :, None] * s
    y = grip[1] + oy[:, None, None] + uy[None, :, None] * s
    v = cv2.remap(E, x.reshape(len(ox), -1).astype(np.float32), y.reshape(len(ox), -1).astype(np.float32), cv2.INTER_LINEAR, borderValue=0).reshape(x.shape)
    run = np.cumsum(v - 0.3, 2)                    # as far as it goes on being there
    end = run.argmax(2)
    best = run.max(2) / longest - 0.004 * np.hypot(ox, oy)[:, None]
    behind = np.zeros_like(end)
    if both:
        half = len(ANGLES) // 2
        behind = np.roll(end, half, 1)
        best += np.roll(run.max(2), half, 1) / longest - 0.5 * np.maximum((end + behind) / longest - 1.1, 0)
    seen = best.copy()
    along = ux * towards[0] + uy * towards[1]
    best += 0.15 * (np.abs(along) if both else along)
    k = best.argmax(0)
    score = best[k, np.arange(len(ANGLES))]
    out = []
    for a in np.argsort(-score):
        if len(out) >= (2 if both else 1) * KEEP or score[a] < 0.03:
            break
        if all(abs((ANGLES[a] - q[1] + np.pi) % (2 * np.pi) - np.pi) > np.radians(10) for q in out):
            back = float(behind[k[a], a])
            start = np.array([grip[0] + ox[k[a]] - back * ux[a], grip[1] + oy[k[a]] - back * uy[a]])
            out.append((float(score[a]), float(ANGLES[a]), start, float(end[k[a], a]) + back, float(seen[k[a], a])))
    return out


def same(a, b, longest):
    """Whether two people's lines are one and the same stick."""
    if a is None or b is None:
        return False
    u = np.array([np.cos(a[1]), np.sin(a[1])])
    q = np.array([b[2], b[2] + b[3] * np.array([np.cos(b[1]), np.sin(b[1])])]) - a[2]
    off, along = np.abs(q @ [-u[1], u[0]]), np.sort(q @ u)
    return bool(off.max() < 0.12 * longest and min(along[1], a[3]) - max(along[0], 0) > 0.4 * min(a[3], b[3]))


def chain(found, seconds, longest):
    """found[person][frame]: the lines to choose from. For every frame the index of each person's, -1 for none: likely in themselves,
    near where they last were, and not the same stick twice."""
    none = 0.06                                    # what a line has to be worth to be better than none
    n, m = len(found[0]), len(found)

    def turn(p, t):
        was, now = found[p][t - 1], found[p][t]
        out = np.full((len(was) + 1, len(now) + 1), 0.03)          # losing sight of it, and finding it
        out[-1, -1] = 0
        for i, a in enumerate(was):
            for j, b in enumerate(now):
                d = abs((a[1] - b[1] + np.pi) % (2 * np.pi) - np.pi)
                out[i, j] = 0.12 * min(d / (18 * seconds), 2.0) ** 2            # 18 radians a second is a fast cut
        return out
    cost, back = None, []
    for t in range(n):
        own = [np.array([none - c[0] for c in found[p][t]] + [0.0]) for p in range(m)]
        if m == 1:
            here = own[0][:, None]
        else:
            here = own[0][:, None] + own[1][None]
            for i, a in enumerate(found[0][t]):
                for j, b in enumerate(found[1][t]):
                    if same(a, b, longest):
                        here[i, j] += 0.5
        if t == 0:
            cost = here
            continue
        # The two people move on their own: first the best past for one, then for the other.
        x = cost[:, None, :] + turn(0, t)[:, :, None]                      # [was0, now0, was1]
        b0 = x.argmin(0); x = x.min(0)
        if m == 1:
            y, b1 = x, np.zeros_like(b0)
        else:
            z = x[:, :, None] + turn(1, t)[None]                           # [now0, was1, now1]
            b1 = z.argmin(1); y = z.min(1)
        back.append((b0, b1))
        cost = y + here
    k = np.unravel_index(int(cost.argmin()), cost.shape)
    out = np.zeros((n, m), int)
    for t in range(n - 1, -1, -1):
        for p in range(m):
            out[t, p] = k[p] if k[p] < len(found[p][t]) else -1
        if t:
            b0, b1 = back[t - 1]
            was1 = b1[k[0], k[1]] if m > 1 else 0
            k = (b0[k[0], was1], was1)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("capture")
    ap.add_argument("--tori", choices=sorted(LENGTH)); ap.add_argument("--uke", choices=sorted(LENGTH))
    ap.add_argument("--sheet", metavar="OUT.jpg")
    a = ap.parse_args()
    d = np.load(a.capture)
    n, m = d["params"].shape[:2]
    kind = [a.tori, a.uke][:m]
    pick = hands.picks(d)
    video = cv2.VideoCapture(a.clip)
    images = []
    for t in d["times"]:
        video.set(cv2.CAP_PROP_POS_MSEC, 1000 * float(t))
        ok, im = video.read()
        images.append(im if ok else images[-1])
    line, sure = np.zeros((n, m, 2, 2)), np.zeros((n, m))
    grips = np.zeros((n, m, 2, 2))
    who = os.path.splitext(a.capture)[0] + ".who.npz"
    masks = np.load(who)["low"].astype(np.float32).max(1) if os.path.exists(who) else None        # everybody's outlines, small
    if masks is not None and len(masks) != n:
        masks = None
    found, longest = [], 0
    for p in range(m):
        if not kind[p]:
            found.append([[] for _ in range(n)])
            continue
        known = np.nonzero(pick[:, p] >= 0)[0]
        c = np.maximum(pick[:, p], 0)
        kp = np.stack([d["kp2d"][t, p, c[t]] for t in range(n)])
        flat = kp[known].reshape(len(known), -1)              # where nothing was read, between the frames around it
        kp = np.stack([np.interp(np.arange(n), known, x) for x in flat.T], 1).reshape(kp.shape)
        px = np.median(d["focal"] / np.array([d["cam_t"][t, p, c[t], 2] for t in range(n)]))        # pixels a metre
        grips[:, p] = np.stack([kp[:, hands.SEEN[s]].mean(1) for s in "lr"], 1)
        long = PAST_HANDS[kind[p]] * px
        longest = max(longest, long)
        each = []
        for t in range(n):
            E = thin(images[t], max(3, int(round(0.045 * px))), None if masks is None else cv2.resize(masks[t], (images[t].shape[1], images[t].shape[0])) > 0)
            apart = (grips[t, p, 1] - grips[t, p, 0]) / (0.2 * px)
            each.append(lines(E, grips[t, p].mean(0), long, max(4, int(0.12 * px)), apart / max(1, np.linalg.norm(apart)), kind[p] == "jo"))
        found.append(each)
    took = chain(found, 1 / float(d["fps"]), longest)
    for p in range(m):
        for t in np.nonzero(took[:, p] >= 0)[0]:
            _, ang, at, long, s = found[p][t][took[t, p]]
            if s <= 0.05:
                continue
            line[t, p] = [at, at + long * np.array([np.cos(ang), np.sin(ang)])]
            sure[t, p] = min(1.0, s / 0.3)
        if kind[p]:
            print("%s's %s: seen in %d of %d frames" % (["tori", "uke"][p], kind[p], (sure[:, p] > 0).sum(), n))
    out = os.path.splitext(a.capture)[0] + ".weapons.npz"
    np.savez_compressed(out, kind=np.array([k or "" for k in kind]), line=line, sure=sure, times=d["times"])
    print(out)
    if a.sheet:
        tiles = []
        for t in range(n):
            im = images[t].copy()
            for p in range(m):
                if sure[t, p] > 0:
                    q = (line[t, p] * 4).astype(int)
                    cv2.line(im, tuple(int(v) for v in q[0]), tuple(int(v) for v in q[1]), [(40, 140, 255), (255, 150, 40)][p], 1, cv2.LINE_AA, 2)
                    cv2.circle(im, tuple(int(v) for v in line[t, p, 1]), 4, [(40, 140, 255), (255, 150, 40)][p], 1, cv2.LINE_AA)
            box = np.concatenate([d["box"][..., :2].reshape(-1, 2), d["box"][..., 2:].reshape(-1, 2)])
            x0, y0 = np.maximum(box.min(0) - 60, 0).astype(int); x1, y1 = (box.max(0) + [60, 0]).astype(int)
            im = im[y0:y1, x0:x1]
            im = cv2.resize(im, (400, int(400 * im.shape[0] / im.shape[1])), interpolation=cv2.INTER_AREA)
            cv2.putText(im, "%.2f s" % (t / float(d["fps"])), (5, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1, cv2.LINE_AA)
            tiles.append(im)
        tiles = tiles[::max(1, len(tiles) // 48)]
        while len(tiles) % 6:
            tiles.append(tiles[0] * 0)
        cv2.imwrite(a.sheet, np.vstack([np.hstack(tiles[i:i + 6]) for i in range(0, len(tiles), 6)]))
        print(a.sheet)


if __name__ == "__main__":
    main()
