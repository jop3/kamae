"""Notices when two people got each other's names while they passed in front of one another.

The one who ends up on the mat is Uke. If that is the one called Tori, the names were exchanged on the
way, and the frame where that happened shows: there each outline goes on better in the other's.
"""
import numpy as np

LOWER = 0.12        # of a standing person's height: this much lower than the other, who may kneel, ...
DOWN = 0.75         # ... and no taller than this, is down on the mat
LEFT = 0.3          # an exchange this plain in what was followed again: the frame was not the right one
JUMP = -0.5         # an exchange leaves at least this much (0: both ways go on as well; -2: everybody goes on only as themselves)
SAME = 0.6          # two boxes that share this much of the smaller are perhaps round one body


def iou(a, b):
    return (a & b).sum() / max((a | b).sum(), 1)


def wrong_way(boxes, seen):
    """Tori is on the mat at the end and Uke is not. boxes [n, 2, 4], Tori first."""
    n = len(boxes)
    last = [i for i in range(n - max(3, n // 6), n) if i >= 0 and seen[i].all()]
    if not last:
        return False
    tall = np.median(boxes[: max(n // 4, 1), :, 3] - boxes[: max(n // 4, 1), :, 1])
    lower = np.median(boxes[last, 0, 1] - boxes[last, 1, 1])
    # Half of somebody hidden is not low: who is on the mat reaches down to where the other stands.
    floor = np.median(boxes[last, 0, 3] - boxes[last, 1, 3]) > -0.2 * tall
    return bool(floor and lower > LOWER * tall and np.median(boxes[last, 0, 3] - boxes[last, 0, 1]) < DOWN * tall)


def exchange(on):
    """(frame, how well it fits): from this frame on the names are most likely the other way round. on [n, 2, h, w]: the outlines."""
    best = (0, -9.0)
    for i in range(1, len(on)):
        a, b, c, d = on[i - 1, 0], on[i - 1, 1], on[i, 0], on[i, 1]
        gain = iou(a, d) + iou(b, c) - iou(a, c) - iou(b, d)
        if gain > best[1]:
            best = (i, float(gain))
    return best


def clear(on, boxes, seen, sure):
    """The frames in which the two are plainly apart and whole [n]."""
    size = on.reshape(len(on), 2, -1).sum(2)
    usual = np.median(size, axis=0)
    apart = np.minimum(boxes[:, 0, 2], boxes[:, 1, 2]) - np.maximum(boxes[:, 0, 0], boxes[:, 1, 0]) < 0.25 * (boxes[:, :, 2] - boxes[:, :, 0]).min(1)
    return seen.all(1) & (sure > 0.8).all(1) & (size > 0.6 * usual).all(1) & apart


def put_right(on, boxes, seen, sure, at=None):
    """(frame, {tori's boxes by frame}, {uke's}) to follow the two by again, or None if nothing is wrong or it cannot be told where.
    at: the frame, if it is known."""
    if not wrong_way(boxes, seen):
        return None
    t, fits = (at, 0.0) if at is not None else exchange(on)
    plain = np.nonzero(clear(on, boxes, seen, sure))[0]
    before, after = [i for i in plain if 0 < i < t], [i for i in plain if i > t]
    if fits < JUMP or not after:
        return None
    keys = ({}, {})
    for i in before[-1:]:
        keys[0][int(i)], keys[1][int(i)] = boxes[i, 0].copy(), boxes[i, 1].copy()
    for i in {after[0], after[len(after) // 2], after[-1]}:
        keys[0][int(i)], keys[1][int(i)] = boxes[i, 1].copy(), boxes[i, 0].copy()
    return t, *keys


def left_out(dets, boxes, seen, on, size):
    """[(frame, box)]: where somebody plain to see has no name, while the two names are on one body or one of them is
    only guessed at. dets: per frame [[x0, y0, x1, y1, score], ...]; on [n, 2, h, w]: the outlines of a picture of this size."""
    out = []
    tall = np.median(boxes[:, :, 3] - boxes[:, :, 1])
    for i, found in enumerate(dets):
        a, b = on[i]
        x = max(0, min(boxes[i, :, 2]) - max(boxes[i, :, 0])) * max(0, min(boxes[i, :, 3]) - max(boxes[i, :, 1]))
        one = x / max(((boxes[i, :, 2] - boxes[i, :, 0]) * (boxes[i, :, 3] - boxes[i, :, 1])).min(), 1) > SAME
        if seen[i].all() and not one:
            continue
        h, w = a.shape
        for d in found:
            if d[4] < 0.6 or not 0.5 * tall < d[3] - d[1] < 1.5 * tall:
                continue
            mid, near = (d[0] + d[2]) / 2, 0.6 * tall       # by the two, not one who looks on
            if not boxes[i, :, 0].min() - near < mid < boxes[i, :, 2].max() + near:
                continue
            q = [0.75 * d[0] + 0.25 * d[2], 0.9 * d[1] + 0.1 * d[3], 0.25 * d[0] + 0.75 * d[2], 0.3 * d[1] + 0.7 * d[3]]
            q = (np.array(q) * [w / size[0], h / size[1], w / size[0], h / size[1]]).astype(int)
            if (a | b)[q[1]:q[3] + 1, q[0]:q[2] + 1].mean() < 0.25:
                out.append((i, d[:4]))
                break
    return out
