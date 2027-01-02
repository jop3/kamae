"""Which reading of a body to believe. A frame can be read more than once (as it is, with everybody else taken
out, turned the right way up); each reading is held against the person's outline, and of all of them the one
chain is taken that moves as a body does. A frame where nothing fits is left out, and the movement goes on
through it."""
import cv2
import numpy as np

BONES = [(5, 6), (9, 10), (5, 9), (6, 10), (5, 7), (7, 62), (6, 8), (8, 41), (9, 11), (11, 13), (10, 12), (12, 14), (0, 69)]
JOINTS = [0, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 41, 62]
TURNING = 10.0       # radians a second a body may well turn over at, as in a roll
SIZE = 1.45          # so many times nearer or farther than just before and after nobody is
SAME = 0.05          # of a body's size in the picture: two readings as near each other as this are of one and the same person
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


def wrong_size(have, cam_t, fps):
    """Readings far nearer or farther than the person is over the three seconds around them [n, c]: a strip of somebody, seen
    beside whoever hides them, is easily read as a whole body twice as far off, and lies well on that strip."""
    z = np.where(have, cam_t[:, :, 2].clip(0.1), np.nan)
    first = np.where(have.any(1), z[np.arange(len(z)), have.argmax(1)], np.nan)     # the picture as it is, where it was read so
    k = int(round(1.5 * fps))
    out = np.zeros(have.shape, bool)
    for t in range(len(z)):
        near = first[max(0, t - k):t + k + 1]
        near = near[~np.isnan(near)]
        if len(near) >= 5:
            out[t] = have[t] & (np.abs(np.log(np.where(have[t], z[t], 1.0) / np.median(near))) > np.log(SIZE))
    return out


def choose(have, fit, kp3d, cam_t, R, fps, prefer=0.06):
    """have, fit [n, c]; kp3d [n, c, 70, 3]; cam_t [n, c, 3]. The reading for every frame, -1 for none."""
    n, c = have.shape
    have = have & ~wrong_size(have, cam_t, fps)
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


def each(have, fit, kp3d, kp2d, cam_t, R, fps):
    """choose, for everybody in the picture [n, people, ...]: the reading for every frame and person [n, people]. Somebody hidden
    behind another is easily read as that other one; the body then is the one's it moves with, and not the other's as well."""
    have = have.copy()
    people = range(have.shape[1])
    pick = np.stack([choose(have[:, p], fit[:, p], kp3d[:, p], cam_t[:, p], R, fps) for p in people], 1)
    if len(people) != 2:
        return pick
    body = np.einsum("tji,tpckj->tpcki", R, kp3d[:, :, :, JOINTS] - kp3d[:, :, :, [9, 10]].mean(3, keepdims=True))

    def apart(t, p, a, q, b):
        x, y = kp2d[t, p, a][JOINTS], kp2d[t, q, b][JOINTS]
        return np.linalg.norm(x - y, axis=1).mean() / max(np.ptp(x, axis=0).max(), 1)

    for _ in range(4):
        one = np.zeros(len(pick), bool)
        for t in np.nonzero((pick >= 0).all(1))[0]:
            lies = fit[t, [0, 1], pick[t]]              # nearly the same, and badly on one of them while well on the other, is the same too
            one[t] = apart(t, 0, pick[t, 0], 1, pick[t, 1]) < SAME * (2 if lies.min() < 0.72 and np.ptp(lies) > 0.15 else 1)
        if not one.any():
            break
        on = np.nonzero(one)[0]
        for run in np.split(on, np.nonzero(np.diff(on) > 2)[0] + 1):
            far = []
            for p in people:                      # from how this one is just before and after, where there are two bodies
                mine = np.nonzero((pick[:, p] >= 0) & ~one)[0]
                before, after = mine[mine < run[0]], mine[mine > run[-1]]
                ends = [(before[-1], run[0])] * bool(len(before)) + [(after[0], run[-1])] * bool(len(after))
                far.append(np.mean([np.linalg.norm(body[s, p, pick[s, p]] - body[t, p, pick[t, p]], axis=1).mean() for s, t in ends]) if ends else np.inf)
            other = int(far[1] > far[0])
            for t in run:
                for a in np.nonzero(have[t, other])[0]:
                    if apart(t, 1 - other, pick[t, 1 - other], other, a) < 2.5 * SAME:
                        have[t, other, a] = False
        pick = np.stack([choose(have[:, p], fit[:, p], kp3d[:, p], cam_t[:, p], R, fps) for p in people], 1)
    return pick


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
