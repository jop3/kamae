"""Which reading of a body to believe. A frame can be read more than once (as it is, with everybody else taken
out, turned the right way up); each reading is held against the person's outline, and of all of them the one
chain is taken that moves as a body does. A frame where nothing fits is left out, and the movement goes on
through it."""
import cv2
import numpy as np

BONES = [(5, 6), (9, 10), (5, 9), (6, 10), (5, 7), (7, 62), (6, 8), (8, 41), (9, 11), (11, 13), (10, 12), (12, 14), (0, 69)]
JOINTS = [0, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 41, 62]
TURNING = 10.0       # radians a second a body may well turn over at, as in a roll
LEFT_OUT = 0.9       # what a frame without a reading costs, at 12 frames a second


def fits(kp2d, own, others):
    """0..1: how well a body found lies on its person. own: their outline [h, w]; others: whoever could be
    in front of them. A body may go on behind somebody else, not over the empty mat."""
    h, w = own.shape
    p = kp2d[JOINTS]
    size = max(np.linalg.norm(kp2d[[5, 6]].mean(0) - kp2d[[9, 10]].mean(0)), np.ptp(p, axis=0).max() * 0.25, 4)
    line = np.concatenate([kp2d[a] + np.linspace(0, 1, 9)[:, None] * (kp2d[b] - kp2d[a]) for a, b in BONES])
    k = 2 * int(0.08 * size) + 1
    near = cv2.dilate(own.astype(np.uint8), np.ones((k, k), np.uint8)) > 0
    x, y = np.round(line).astype(int).T
    inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
    on, hid = near[y, x] & inside, others[y, x] & inside & ~near[y, x]
    off = 1 - (on | hid | ~inside).mean()
    if own.sum() < 30:
        return 0.0
    body = np.zeros((h, w), np.uint8)
    for a, b in BONES:
        cv2.line(body, tuple(int(v) for v in np.clip(kp2d[a], -5000, 5000)), tuple(int(v) for v in np.clip(kp2d[b], -5000, 5000)), 1, max(int(0.55 * size), 2))
    bare = 1 - (body & own).sum() / own.sum()              # of the person, with no body over it (a hakama is wide)
    seen = min(on.mean() / 0.35, 1)                          # little of them in sight says little about them
    return float(max(1 - 2.2 * off - 1.2 * max(bare - 0.15, 0), 0) * (0.3 + 0.7 * seen))


def turned(a, b):
    """How far the bodies a [c, joints, 3] turn as a whole to lie best on b [joints, 3]: radians [c], and what is left of
    the way between them then, in metres [c]. Both about the hips."""
    U, D, V = np.linalg.svd(np.einsum("cji,jk->cik", a, b))
    U[:, :, 2] *= np.sign(np.linalg.det(U @ V))[:, None]
    Q = U @ V                                                                # a @ Q lies on b
    angle = np.arccos(np.clip((np.trace(Q, axis1=1, axis2=2) - 1) / 2, -1, 1))
    return angle, np.sqrt((np.linalg.norm(a @ Q - b, axis=2) ** 2).mean(1))


def choose(have, fit, kp3d, cam_t, R, fps, prefer=0.06):
    """have, fit [n, c]; kp3d [n, c, 70, 3]; cam_t [n, c, 3]. The reading for every frame, -1 for none."""
    n, c = have.shape
    body = np.einsum("tji,tckj->tcki", R, kp3d[:, :, JOINTS] - kp3d[:, :, [9, 10]].mean(2, keepdims=True))
    at = np.einsum("tji,tcj->tci", R, cam_t + kp3d[:, :, [9, 10]].mean(2))      # the hips; the body's own origin swings about them
    skip = LEFT_OUT * min(1, 12 / fps)
    cost = np.full((n, c), np.inf); back = np.full((n, c, 2), -1)
    for t in range(n):
        for a in np.nonzero(have[t])[0]:
            own = 2.5 * (0.62 - fit[t, a]) * min(1, 12 / fps) * 1.0 + prefer * min(a, 2)
            best, frm = skip * t, (-1, -1)
            for s in range(t - 1, max(-1, t - int(3 * fps) - 1), -1):
                gap = skip * (t - s - 1)
                dt = min((t - s) / fps, 0.6)
                go = np.linalg.norm(body[t, a] - body[s], axis=2)                       # [c, joints]
                move = (np.sqrt((go ** 2).mean(1)) / (0.07 + 2.2 * dt)) ** 2
                # Somebody rolling turns over whole: then the shape may change as much as ever, and the turning has its own limit.
                angle, left = turned(body[s], body[t, a])
                move = np.minimum(move, (left / (0.07 + 2.2 * dt)) ** 2 + (angle / (0.2 + TURNING * dt)) ** 2)
                side = (np.linalg.norm((at[t, a] - at[s]) * [1, 1, 0.3], axis=1) / (0.15 + 3.0 * dt)) ** 2
                total = np.where(have[s], cost[s] + gap + 1.2 * move + 0.5 * side, np.inf)
                q = int(np.argmin(total))
                if total[q] < best:
                    best, frm = total[q], (s, q)
            cost[t, a], back[t, a] = own + best, frm
    end = cost + skip * (n - 1 - np.arange(n))[:, None]
    t, a = np.unravel_index(int(np.argmin(end)), end.shape)
    out = np.full(n, -1)
    while t >= 0:
        out[t] = a
        t, a = back[t, a]
    return out


def doubtful(fit, kp3d, cam_t, R, fps):
    """Frames whose first reading should not be taken on its own [n]: it lies badly on the person, or it is
    left out of, or barely fits, the best chain."""
    n = len(fit)
    pick = choose(np.ones((n, 1), bool), fit[:, None], kp3d[:, None], cam_t[:, None], R, fps)
    body = np.einsum("tji,tkj->tki", R, kp3d[:, JOINTS] - kp3d[:, [9, 10]].mean(1, keepdims=True))
    jump = np.sqrt((np.linalg.norm(np.diff(body, axis=0), axis=2) ** 2).mean(1)) * fps      # m/s
    bad = (fit < 0.72) | (pick < 0)
    bad[1:] |= jump > 2.6
    bad[:-1] |= jump > 2.6
    return bad


def unread(have, fit, kp3d, cam_t, R, fps, good=0.65):
    """Frames with no reading that lies well on the person and moves with the rest."""
    pick = choose(have, fit, kp3d, cam_t, R, fps)
    return np.nonzero((pick < 0) | (fit[np.arange(len(fit)), pick] < good))[0]


def lean(kp2d):
    """Degrees to turn the picture for this body to be upright in it."""
    d = kp2d[[5, 6]].mean(0) - kp2d[[9, 10]].mean(0)
    return float(np.degrees(np.arctan2(-d[0], -d[1]))) if np.linalg.norm(d) > 1 else 0.0
