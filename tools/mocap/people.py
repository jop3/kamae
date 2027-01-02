"""Who is where in every frame: the two people of a capture told from each other and from everybody
else, by what they look like and by how people move.

  1. Both are followed by their outline (follow.py). Whoever is in front comes out right.
  2. For the other, the one in front is taken out of the frames (room.py), and people are looked for again.
  3. Of all that is found then, the one chain is taken that a person could have gone: no faster than
     people go, their feet no sudden step nearer or farther, no taller or smaller standing than before.
     Where nothing fits they are hidden, which is no shame, rather than somebody else.
  4. They are followed by their outline again, from those sightings, with nobody in front of them.
"""
import cv2
import numpy as np

import follow
import room as roommod

FAST = 2.5       # body heights a second, 4 m/s
HIDDEN = 0.55    # what a frame without a sighting costs; a sure sighting that fits costs less than nothing


def steady(boxes, R, focal, size):
    """[n, 4] boxes of frames n -> as the first frame's camera would have them, so that a pan is not a walk."""
    c = np.array(size) / 2
    out = []
    for i, b in boxes:
        mid = np.array([[(b[0] + b[2]) / 2, b[1]], [(b[0] + b[2]) / 2, b[3]]])
        d = np.c_[(mid - c) / focal[i], [1, 1]] @ R[i]
        q = d[:, :2] / d[:, 2:] * focal[0] + c
        out.append([q[1, 0], q[1, 1], q[1, 1] - q[0, 1], (b[2] - b[0]) * focal[0] / focal[i]])
    return np.array(out).reshape(-1, 4)          # x and y of the feet, height, width


class Mat:
    """Where on the mat a box stands, in body heights, from the picture alone: everybody standing in the clip
    is about as tall, so how tall they look against how low their feet are says where the horizon is and
    how high the camera."""

    def __init__(self, dets, first, R, focal, size):
        self.R, self.focal, self.size = R, focal, size
        W, Hh = size
        some = [(i, b[:4]) for i, d in enumerate(dets) for b in d
                if b[4] > 0.6 and 2.0 < (b[3] - b[1]) / max(b[2] - b[0], 1) < 4.5 and b[1] > 3 and b[3] < Hh - 4]
        at = steady(some + [(0, b) for b in first] * 3, R, focal, size)
        y, tall = at[:, 1], at[:, 2]
        own = np.median([b[3] - b[1] for b in first]); feet = np.median([b[3] for b in first])
        best, self.y0 = -1, min(Hh / 2, feet - 0.5 * own)
        for y0 in np.linspace(feet - 2.2 * own, feet - 0.35 * own, 80):      # a camera from the knees to twice a man's height
            k = np.median(tall / np.maximum(y - y0, 1))
            err = np.abs(np.log(tall / np.maximum(k * (y - y0), 1)))
            fit = np.exp(-(err / 0.1) ** 2).sum() - 0.02 * len(y) * ((y0 - Hh / 2) / (0.2 * Hh)) ** 2
            if fit > best:
                best, self.y0 = fit, y0
        self.k = np.median(tall / np.maximum(y - self.y0, 1))

    def __call__(self, boxes):
        """[(frame, box)] -> x, distance (body heights), how tall they look against somebody standing there."""
        at = steady(boxes, self.R, self.focal, self.size)
        down = np.maximum(at[:, 1] - self.y0, 4)
        z = self.focal[0] / (self.k * down)
        return np.stack([(at[:, 0] - self.size[0] / 2) / self.focal[0] * z, z, at[:, 2] / (self.k * down)], 1)


def chain(found, first, keys, fps, mat, partner=None):
    """found: per frame [[x0, y0, x1, y1, score], ...]. The likeliest way through them for the person
    that is at `first` in frame 0 and at keys {frame: box}; partner [n, 4]: the other one's boxes, whom they
    stay near. Returns {frame: box}."""
    keys = {0: first, **keys}
    n = len(found)
    nodes = [(i, np.append(np.array(keys[i], float), 1.0)[:5]) for i in keys]
    nodes += [(i, np.array(b, float)) for i, f in enumerate(found) if i not in keys for b in f]
    nodes.sort(key=lambda x: x[0])
    at = mat(nodes)
    near = mat(list(enumerate(partner))) if partner is not None else None
    tall = np.array([b[3] - b[1] > 1.9 * (b[2] - b[0]) for _, b in nodes])
    must = sorted(keys)
    skip = HIDDEN * min(1, 12 / fps)
    cost = np.full(len(nodes), np.inf); back = np.full(len(nodes), -1)
    for j, (i, b) in enumerate(nodes):
        x, z, up = at[j]
        own = 0.9 * (0.45 - b[4])
        if tall[j]:                      # upright, but not as tall as somebody standing there would look
            own += min((np.log(max(up, 0.05)) / 0.25) ** 2, 9) * 0.4
        own += min((max(up - 1.25, 0) / 0.15) ** 2, 9)
        if near is not None:
            d = np.hypot(x - near[i, 0], max(abs(z - near[i, 1]) - 0.12 * z, 0))
            own += (max(d - 1.4, 0) / 0.45) ** 2
        within = [overlap(b, o) for o in found[i] if o[4] > 0.6 * b[4] and overlap(o, b) > 0.75 and overlap(b, o) < 0.7]
        if i not in keys and (max(within, default=0) > 0.35 or sum(x > 0.12 for x in within) > 1):
            own += 1.2                   # a box with others in it: two people, or one and a half
        if i in keys:
            own = -5.0
        if i == 0:
            cost[j] = own
            continue
        since = max((k for k in must if k < i), default=0)
        for p in range(j - 1, -1, -1):
            ip = nodes[p][0]
            if ip == i:
                continue
            if ip < since or i - ip > 4 * fps:
                break
            dt = (i - ip) / fps
            reach = FAST * min(dt, 0.5) + 0.5 * max(dt - 0.5, 0)
            go = (abs(x - at[p, 0]) / (0.2 + reach)) ** 2 + (abs(z - at[p, 1]) / (0.12 * z + 0.7 * reach)) ** 2
            if go > 12:
                continue
            c = cost[p] + go + own + skip * (i - ip - 1)
            if c < cost[j]:
                cost[j], back[j] = c, p
    end = cost + np.array([skip * (n - 1 - i) if i >= must[-1] else np.inf for i, _ in nodes])
    j = int(np.argmin(end))
    out = {}
    while j >= 0:
        out[nodes[j][0]] = nodes[j][1]
        j = back[j]
    return out


def between(sure, n):
    """A box for every frame from the ones that are known."""
    t = np.array(sorted(sure))
    at = np.array([sure[x][:4] for x in t])
    return np.stack([np.interp(np.arange(n), t, at[:, c]) for c in range(4)], 1)


def outline_box(m, least=60):
    """The box round a mask, crumbs left out."""
    k, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    if k < 2:
        return None
    big = st[1:, 4].max()
    if big < least:
        return None
    s = st[1:][st[1:, 4] > max(0.08 * big, least / 2)]
    return np.array([s[:, 0].min(), s[:, 1].min(), (s[:, 0] + s[:, 2]).max(), (s[:, 1] + s[:, 3]).max()], float)


def overlap(a, b):
    x = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return x / max((a[2] - a[0]) * (a[3] - a[1]), 1)       # how much of a lies in b


class People:
    """boxes [n, m, 4]; seen [n, m]: found, not guessed at; low: outlines, as logits [n, m, 256, 256]; sure [n, m];
    alone(i, k): frame i with only person k in the room, as far as the room is known."""

    KEEP = ("low", "sure", "boxes", "seen")

    def __init__(self, shots, fps, dets, first, keys, view, nets=None, detect=None, known=None, say=print):
        """known: what an earlier run found ({name: array} of KEEP), for the same frames, people and keys."""
        self.shots, self.n, self.m, self.dets = shots, len(shots), len(first), dets
        self.h, self.w = shots[0][1].shape[:2]
        self.R, self.focal, self._bg = view["R"], view["focal"], {}
        if known is not None:
            for x in self.KEEP:
                setattr(self, x, known[x])
        else:
            self.find(shots, fps, dets, first, keys, nets() if callable(nets) else nets, detect, say)
        self.make_room()

    def make_room(self):
        n, w, h = self.n, self.w, self.h
        everybody = []
        for i in range(n):
            a = np.zeros((h, w), np.uint8)
            for k in range(self.m):
                a |= self.mask(i, k)
            a = cv2.dilate(a, np.ones((2 * (h // 70) + 1,) * 2, np.uint8))
            for b in self.dets[i]:
                e = 0.05 * (b[3] - b[1])
                a[max(int(b[1] - e), 0):int(b[3] + e), max(int(b[0] - e), 0):int(b[2] + e)] = 1
            everybody.append(a > 0)
        self.room, self._bg = roommod.Room(self.shots, everybody, self.R, self.focal), {}

    def find(self, shots, fps, dets, first, keys, nets, detect, say):
        n, m, w, h = self.n, self.m, self.w, self.h
        start = []
        for k in range(m):
            p = {0: (first[k], [], [])}
            p.update({i: (b, [], []) for i, b in keys[k].items()})
            start.append(p)
        say("following the outlines of %d people through %d frames (about %.0f min)" % (m, n, n * (2.5 + 2 * m) / 60 / 1.3))
        f = follow.Follower(nets, shots)
        self.low, self.sure, _ = f.follow(start)
        del f
        self.make_room()
        self.boxes, self.seen = np.zeros((n, m, 4)), np.zeros((n, m), bool)
        firm = [np.mean(self.sure[:, k] > 0.75) for k in range(m)]
        front = int(np.argmax(firm))                        # whoever is in front is followed most surely
        for k in sorted(range(m), key=lambda k: -firm[k]):
            H = first[k][3] - first[k][1]
            way = {0: first[k], **keys[k]}
            if m == 2 and k != front and (self.sure[:, k] < 0.7).any():
                say("looking for %s again with the other one taken out" % ("tori", "uke")[k])
                clear, found = [], []
                for i in range(n):
                    img = self.erased(i, 1 - k)
                    clear.append((shots[i][0], img))
                    found.append(self.look(detect, img, i, 1 - k))
                way = chain(found, first[k], keys[k], fps, Mat(dets, first, self.R, self.focal, (w, h)), self.boxes[:, 1 - k])
                guess = between(way, n)
                f = follow.Follower(nets, clear)
                prompts, last = {0: (first[k], [], [])}, 0
                for i in sorted(way):
                    if i and (i in keys[k] or way[i][4] > 0.5 and i - last >= max(2, fps / 5)):
                        prompts[i] = (way[i][:4], [], [])
                        last = i
                gates = np.stack([self.gate(guess[i], H, min(abs(i - t) for t in way)) for i in range(n)])
                low, sure, _ = f.follow([prompts], gates[:, None])
                del f
                # Taking the other one out can take some of this one too. Round a place pointed out by hand,
                # where they are is known: the look that fills it better stays.
                for i in range(n):
                    if i and any(abs(i - t) <= fps / 2 for t in keys[k]):
                        was, now = (follow.filled(x > 0, guess[i], w, h) * s for x, s in (
                            (self.low[i, k], self.sure[i, k]), (low[i, 0], sure[i, 0])))
                        if was > now:
                            low[i, 0], sure[i, 0] = self.low[i, k], self.sure[i, k]
                self.low[:, k] = np.where(self.low[:, 1 - k] > 0, np.minimum(low[:, 0], -4), low[:, 0])
                self.sure[:, k] = sure[:, 0]
            box = {}
            for i in range(n):
                b = outline_box(self.mask(i, k)) if self.sure[i, k] > 0.45 else None
                if i in keys[k]:
                    b = keys[k][i]
                elif i in way and len(way[i]) > 4 and way[i][4] > 0.35 and (b is None or self.sure[i, k] < 0.85):
                    b = way[i][:4] if b is None else np.r_[np.minimum(b[:2], way[i][:2]), np.maximum(b[2:], way[i][2:4])]
                if b is not None:
                    box[i] = np.array(b[:4], float)
            # A scrap of somebody is no box of them.
            area = {i: (b[2] - b[0]) * (b[3] - b[1]) for i, b in box.items()}
            for i in list(box):
                around = [area[t] for t in area if 0 < abs(t - i) <= max(3, fps / 3)]
                if i and i not in keys[k] and around and area[i] < 0.3 * np.median(around):
                    del box[i]
            self.boxes[:, k] = between(box, n)
            self.seen[list(box), k] = True

    def mask(self, i, k):
        return follow.mask(self.low[i, k], self.w, self.h).astype(np.uint8)

    def gate(self, box, H, gap):
        """Where they can be [256, 256]: round where they are thought to be, wider the longer unseen."""
        e = H * (0.2 + 0.03 * min(gap, 8))
        g = np.zeros((256, 256), bool)
        s = np.array([256 / self.w, 256 / self.h] * 2)
        b = ((np.array(box) + [-e, -e, e, 0.6 * e]) * s).astype(int)
        g[max(b[1], 0):max(b[3], 0) + 1, max(b[0], 0):max(b[2], 0) + 1] = True
        return g

    def background(self, i):
        if i not in self._bg:
            if len(self._bg) > 3:
                self._bg.clear()
            self._bg[i] = self.room.at(i)
        return self._bg[i]

    def erased(self, i, k):
        """Frame i without person k."""
        return roommod.without(self.shots[i][1], self.mask(i, k), self.background(i)[0], max(self.h // 110, 3))

    def alone(self, i, k):
        """Frame i with person k and an empty room. Where their outline is unsure, more of the frame is left."""
        grow = max(self.h // 60, 4) * (1 if self.sure[i, k] > 0.8 else 3)
        keep = cv2.dilate(self.mask(i, k), np.ones((2 * grow + 1,) * 2, np.uint8))
        for q in range(self.m):
            if q != k:
                keep[self.mask(i, q) > 0] = 0
        return roommod.without(self.shots[i][1], 1 - keep, self.background(i)[0], 2)

    def look(self, detect, img, i, other):
        """People in a frame somebody was taken out of; also with the frame turned, since detectors do not know
        people who are upside down or lie."""
        h, w = img.shape[:2]
        out = [b for b in detect(img, 0.25)]
        for turn, back in ((cv2.ROTATE_180, lambda b: [w - b[2], h - b[3], w - b[0], h - b[1]]),
                           (cv2.ROTATE_90_CLOCKWISE, lambda b: [b[1], h - b[2], b[3], h - b[0]]),
                           (cv2.ROTATE_90_COUNTERCLOCKWISE, lambda b: [w - b[3], b[0], w - b[1], b[2]])):
            for b in detect(cv2.rotate(img, turn), 0.35):
                q = np.array(back(b[:4]) + [b[4] * 0.9])
                if not any(overlap(q, o) > 0.6 and overlap(o, q) > 0.6 for o in out):
                    out.append(q)
        # What is left of the one taken out is not a person.
        gone = self.mask(i, other)
        keep = []
        for b in out:
            x0, y0, x1, y1 = np.clip(b[:4], 0, [w, h, w, h]).astype(int)
            if x1 - x0 < 8 or y1 - y0 < 8 or gone[y0:y1, x0:x1].mean() > 0.6 and (y1 - y0) > 0.8 * (outline_box(gone)[3] - outline_box(gone)[1]):
                continue
            keep.append(b)
        return keep
