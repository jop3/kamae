"""How the camera turned and zoomed during a clip, read from the background.

A teacher filmed by hand is followed: the camera pans, and everybody would seem to slide over the
mat the other way. The camera is taken to stand in one place and turn (a pan, a tilt, a tripod, a
hand), which is what the background tells without knowing any distances. Walking cameras are not
handled; `residual_px` says how far the model is off.

A dojo is often a bare wall over a plain mat, with hardly a clear point to hold on to. Then the faint ones are used
(`faint`, `turned`): stains, folds and seams that only show with the contrast raised. Most of their matches are wrong, but the right
ones all tell of one and the same turn, and two of them are enough to propose it.
"""
import cv2
import numpy as np

MIN_INLIERS = 25
MIN_FAINT = 5      # faint points that agree on one turn: fewer is chance


def _rays(p, f, c):
    d = np.c_[(p - c) / f, np.ones(len(p))]
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def _kabsch(a, b):
    """R with b = R a."""
    u, _, vt = np.linalg.svd(b.T @ a)
    return u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt


def _project(d, f, c):
    return d[:, :2] / d[:, 2:3] * f + c


def features(image, boxes):
    """SIFT points of the background: not on the people, nor right beside them."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = np.full(grey.shape, 255, np.uint8)
    for b in boxes:
        m = 0.08 * (b[3] - b[1])
        cv2.rectangle(mask, (int(b[0] - m), int(b[1] - m)), (int(b[2] + m), int(b[3] + m)), 0, -1)
    kp, des = cv2.SIFT_create(1500).detectAndCompute(grey, mask)
    return np.array([k.pt for k in kp], np.float64).reshape(-1, 2), des


def match(a, b):
    """Points of `a` and `b` that are the same place in the background, by a homography."""
    if a[1] is None or b[1] is None or len(a[0]) < 8 or len(b[0]) < 8:
        return None
    pairs = cv2.BFMatcher().knnMatch(a[1], b[1], k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < MIN_INLIERS:
        return None
    pa = a[0][[m.queryIdx for m in good]]
    pb = b[0][[m.trainIdx for m in good]]
    H, ok = cv2.findHomography(pa, pb, cv2.USAC_MAGSAC, 2.0)
    if H is None or ok.sum() < MIN_INLIERS:
        return None
    ok = ok.ravel().astype(bool)
    return pa[ok], pb[ok]


def faint(image, boxes):
    """Like `features`, in a picture with the slow changes of light taken out and the rest made five times as strong."""
    g = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 0.8)
    g = (128 + 5 * (g - cv2.GaussianBlur(g, (0, 0), 20))).clip(0, 255).astype(np.uint8)
    mask = np.zeros(g.shape, np.uint8)
    mask[8:-8, 8:-8] = 255
    for b in boxes:
        m = 0.12 * (b[3] - b[1])
        cv2.rectangle(mask, (int(b[0] - m), int(b[1] - m)), (int(b[2] + m), int(b[3] + m)), 0, -1)
    kp, des = cv2.SIFT_create(3000, contrastThreshold=0.02, edgeThreshold=20).detectAndCompute(g, mask)
    if des is not None:
        des = np.sqrt(des / (des.sum(1, keepdims=True) + 1e-6))
    return np.array([k.pt for k in kp], np.float64).reshape(-1, 2), des


def turned(a, b, f, c, tol=2.0, tries=400):
    """Points of `a` and `b` that are the same place, by the turn of the camera most of them agree on, or None."""
    if a[1] is None or b[1] is None or len(a[0]) < MIN_FAINT or len(b[0]) < MIN_FAINT:
        return None
    like = a[1] @ b[1].T
    i, two = np.arange(len(like)), np.argsort(-like, 1)[:, :2]
    far = 2 - 2 * like[i[:, None], two]
    ok = (far[:, 0] < 0.8 * far[:, -1]) & (like.argmax(0)[two[:, 0]] == i)
    pa, pb = a[0][ok], b[0][two[ok, 0]]
    if len(pa) < MIN_FAINT:
        return None
    P, Q = _rays(pa, f, c), _rays(pb, f, c)
    rng = np.random.default_rng(0)

    def agree(R):
        d = P @ R.T
        return (d[:, 2] > 0.1) & (np.linalg.norm(d[:, :2] / d[:, 2:].clip(0.1) * f + c - pb, axis=1) < tol)
    best = np.zeros(len(P), bool)
    for _ in range(tries):
        j, k = rng.choice(len(P), 2, False)
        ok = agree(_kabsch(np.array([P[j], P[k], np.cross(P[j], P[k])]), np.array([Q[j], Q[k], np.cross(Q[j], Q[k])])))
        if ok.sum() > best.sum():
            best = ok
    for _ in range(3):
        if best.sum() < MIN_FAINT:
            return None
        best = agree(_kabsch(P[best], Q[best]))
    return (pa[best], pb[best]) if best.sum() >= MIN_FAINT else None


def _fit(pa, pb, fa, fb, c):
    R = _kabsch(_rays(pa, fa, c), _rays(pb, fb, c))
    err = np.linalg.norm(_project(_rays(pa, fa, c) @ R.T, fb, c) - pb, axis=1)
    return R, float(np.median(err))


class Tracker:
    """Feed frames in order. Afterwards `solve()` gives, per frame, the rotation taking the first
    frame's camera axes to that frame's, and the focal length in pixels."""

    def __init__(self, size):
        self.c = np.array([size[0] / 2, size[1] / 2])
        self.diag = float(np.hypot(*size))
        self.key = None
        self.key_index = 0
        self.last = None
        self.seen = []     # per frame: its picture and the people in it, or its faint points once asked for
        self.links = []    # per frame: (index of the frame it is measured against, points there, here) or None

    def faint(self, i):
        if isinstance(self.seen[i][0], np.ndarray) and self.seen[i][0].ndim == 3:
            self.seen[i] = faint(*self.seen[i])
        return self.seen[i]

    def add(self, image, boxes):
        f = features(image, boxes)
        i = len(self.links)
        self.seen.append((image, boxes))
        if i == 0:
            self.key, self.links = f, [None]
        else:
            m = match(self.key, f)
            if m is None or len(m[0]) < 3 * MIN_INLIERS:
                m2 = match(self.last, f)   # the key frame has gone out of view: measure from the last frame
                if m2 is not None and (m is None or len(m2[0]) > 2 * len(m[0])):
                    self.key, self.key_index, m = self.last, i - 1, m2
            link = None if m is None else (self.key_index, m[0], m[1])
            for j in (self.key_index, i - 1, i - 2) if link is None else ():
                if j >= 0:
                    m = turned(self.faint(j), self.faint(i), self.diag, self.c)
                    if m is not None and (link is None or len(m[0]) > 2 * len(link[1])):
                        link = (j, m[0], m[1])
                    if link is not None and len(link[1]) > MIN_INLIERS:
                        break
            self.links.append(link)
            if link is None:                     # a new start, for what comes after it
                self.key, self.key_index = f, i
            elif link[0] != self.key_index:
                self.key, self.key_index = self.last, i - 1
        self.last = f

    def solve(self, focal=None):
        """focal: known focal length in pixels; None works it out from the pan where there is one
        (turning by a few degrees shows it), else takes the image's diagonal, a normal lens."""
        found = focal
        if focal is None:
            wide = [l for l in self.links if l is not None and len(l[1]) >= MIN_INLIERS and np.median(np.linalg.norm(l[1] - l[2], axis=1)) > 0.1 * self.diag]
            wide = wide[::max(1, len(wide) // 12)]
            if len(wide) >= 3:
                grid = self.diag * np.geomspace(0.5, 3.0, 40)
                cost = [np.median([_fit(l[1], l[2], f, f, self.c)[1] for l in wide]) for f in grid]
                k = int(np.argmin(cost))
                # Only believed when it is a real minimum, clearly better than the usual lens.
                usual = float(np.interp(self.diag, grid, cost))
                if 0 < k < len(grid) - 1 and cost[k] < 0.7 * usual:
                    found = float(grid[k])
        f0 = found or self.diag
        n = len(self.links)
        R, F, res = [np.eye(3)], [f0], [0.0]
        lost = []
        for i in range(1, n):
            l = self.links[i]
            if l is None:
                R.append(R[-1]); F.append(F[-1]); res.append(np.nan); lost.append(i)
                continue
            j, pa, pb = l
            best = None
            for z in np.linspace(0.97, 1.03, 13) * (F[i - 1] / F[j]):
                r, e = _fit(pa, pb, F[j], F[j] * z, self.c)
                # A zoom has to earn its place: a pixel's noise must not pump the picture in and out.
                e2 = e + 0.5 * abs(np.log(z * F[j] / F[i - 1]))
                if best is None or e2 < best[0]:
                    best = (e2, r, z, e)
            if len(pa) < MIN_INLIERS or best[3] - _fit(pa, pb, F[j], F[i - 1], self.c)[1] > -0.15:   # no zoom explains it as well
                r, e = _fit(pa, pb, F[j], F[i - 1], self.c)
                best = (e, r, F[i - 1] / F[j], e)
            R.append(best[1] @ R[j]); F.append(F[j] * best[2]); res.append(best[3])
        return {"R": np.array(R), "focal": np.array(F), "residual_px": np.array(res), "lost": lost,
                "few": [i for i in range(1, n) if self.links[i] is not None and len(self.links[i][1]) < MIN_INLIERS],
                "focal_from": "given" if focal else ("pan" if found else "assumed")}
