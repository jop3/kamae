"""The room without the people: what is behind somebody, put together from the frames where they
were elsewhere. With it a person can be taken out of a frame, so that the one they hide is looked at
without them. Only for the networks to look at; nothing of it is kept."""
import cv2
import numpy as np

WIDE = 960      # the room is put together at this width at most


class Room:
    def __init__(self, shots, people, R, focal, most=40, near=9):
        """people: per frame a mask [h, w] of everybody in it, a little too big. R, focal: the camera
        (camera.Tracker.solve). Each spot is taken from the `near` frames closest in time that show it:
        people in the background come and go too."""
        self.near = near
        self.h, self.w = shots[0][1].shape[:2]
        self.r = min(1.0, WIDE / self.w)
        self.size = (int(round(self.w * self.r)), int(round(self.h * self.r)))
        self.R, self.focal = R, focal
        self.use = np.unique(np.linspace(0, len(shots) - 1, most).astype(int))
        self.imgs = [cv2.resize(shots[i][1], self.size, interpolation=cv2.INTER_AREA) for i in self.use]
        self.free = [cv2.resize((~people[i]).astype(np.uint8), self.size, interpolation=cv2.INTER_NEAREST) for i in self.use]

    def _K(self, i):
        f = self.focal[i] * self.r
        return np.array([[f, 0, self.size[0] / 2], [0, f, self.size[1] / 2], [0, 0, 1.0]])

    def at(self, i):
        """The room as frame i's camera sees it, and where it is known."""
        stack, count = [], np.zeros(self.size[::-1], int)
        order = np.argsort(np.abs(self.use - i), kind="stable")
        for k, img, free in ((self.use[o], self.imgs[o], self.free[o]) for o in order):
            if (count >= self.near).mean() > 0.995:
                break
            M = self._K(i) @ self.R[i] @ self.R[k].T @ np.linalg.inv(self._K(k))
            a = cv2.warpPerspective(img, M, self.size).astype(np.float32)
            ok = cv2.warpPerspective(free, M, self.size, flags=cv2.INTER_NEAREST).astype(bool)
            ok &= count < self.near
            count += ok
            a[~ok] = np.nan
            stack.append(a)
        a = np.sort(np.stack(stack), axis=0)                     # the unknown sort last
        mid = np.maximum(count - 1, 0) // 2
        room = np.take_along_axis(a, mid[None, ..., None], 0)[0]
        known = count > 0
        room = np.where(known[..., None], room, 0).astype(np.uint8)
        if not known.all():
            room = cv2.inpaint(room, (~known).astype(np.uint8), 5, cv2.INPAINT_TELEA)
        return cv2.resize(room, (self.w, self.h)), cv2.resize(known.astype(np.uint8), (self.w, self.h), interpolation=cv2.INTER_NEAREST).astype(bool)


def without(img, mask, room, grow):
    """img with what `mask` covers, and `grow` pixels round it, showing the room."""
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
    m = cv2.GaussianBlur(cv2.dilate(mask.astype(np.uint8), k).astype(np.float32), (0, 0), max(grow / 3, 0.8))[..., None]
    return (img * (1 - m) + room * m).astype(np.uint8)
