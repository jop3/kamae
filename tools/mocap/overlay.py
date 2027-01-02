#!/usr/bin/env python3
"""Step 3 of a capture: Kamae's figures drawn over the clip they were taken from, to see how
true they are.

  python3 tools/mocap/overlay.py clip.mp4 techniques/captures/<slug>.json OUT.jpg [--every 0.4] [--mp4 OUT.mp4]

Each tile is a frame of the clip with both figures over it from the clip's own camera (Tori orange, Uke blue),
beside the same moment seen from the side, which is where a wrong depth shows. The clip is only read.
"""
import argparse
import base64
import json
import os
import subprocess
import sys

import cv2
import numpy as np
from scipy.spatial.transform import Rotation as Rot

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rig as rigmod

COLOURS = [(40, 140, 255), (255, 150, 40)]


class Capture:
    """A capture file, unpacked: figures' joints and skin at any of its frames, in world metres."""

    def __init__(self, path):
        self.meta = m = json.load(open(path))
        x = np.frombuffer(base64.b64decode(m["data"]), "<f4")
        self.fps, self.n, k, b = x[0], int(x[1]), int(x[2]), int(x[3])
        self.x = x[4:].reshape(self.n, k, 7 + 4 * b + 3 * len(m["moving"])).astype(float)
        self.rig = rigmod.Rig()
        self.B = b
        self.people = k

    def pose(self, p, frames=None):
        r, f = self.rig, self.meta["figures"][p]
        x = self.x[:, p] if frames is None else self.x[frames, p]
        s = f["scale"]
        off = np.array([[0, 0, 0]] + [f["offsets"][b] for b in r.names[1:]]) * s
        root = x[:, :3] + x[:, 7 + 4 * self.B:][:, :3] * s
        return r.fk(x[:, 7:7 + 4 * self.B].reshape(len(x), self.B, 4), off, root)

    def skin(self, p, frames=None):
        G, P = self.pose(p, frames)
        return self.rig.skinned(G, P, self.meta["figures"][p]["scale"])

    def weapons(self, i):
        """[(which figure's, points along it [k, 3])] at frame i."""
        out = []
        for x in self.meta.get("weapons", []):
            v = np.frombuffer(base64.b64decode(x["data"]), "<f4").reshape(self.n, 7)[i].astype(float)
            t = np.linspace(0, 1, 9)
            bow = 0.02 * t ** 2 if x["type"] == "bokken" else 0 * t
            out.append((self.meta["characters"].index(x["holder"]), v[:3] + Rot.from_quat(v[3:]).apply(np.stack([0 * t, t * x["length"], bow], 1))))
        return out

    def camera(self, i):
        c = self.meta["camera"]
        return np.array(c["position"]), Rot.from_quat(c["rotation"][i]).as_matrix(), c["focal"][i]


def draw(img, cap, i, eye, R, f, c, ratio=1.0):
    depth = []
    for p in range(cap.people):
        G, P = cap.pose(p, [i])
        V = cap.skin(p, [i])[0]
        cam = (V - eye) @ R
        depth.append((-cam[:, 2].mean(), p, cam, (P[0] - eye) @ R))
    over = img.copy()
    proj = lambda q: np.stack([q[:, 0] / -q[:, 2] * f * ratio + c[0], -q[:, 1] / -q[:, 2] * f * ratio + c[1]], 1)
    for _, p, cam, joints in sorted(depth, reverse=True):
        for u, v in proj(cam[cam[:, 2] < -0.1]).astype(int):
            cv2.circle(over, (int(u), int(v)), max(1, int(0.012 * f * ratio / max(-cam[:, 2].mean(), 1))), COLOURS[p], -1)
    out = cv2.addWeighted(over, 0.45, img, 0.55, 0)
    for _, p, cam, joints in sorted(depth, reverse=True):
        uv = proj(joints)
        for b, a in enumerate(cap.rig.parent):
            if a >= 0 and not any(k in cap.rig.names[b] for k in ("Index", "Middle", "Ring", "Little", "Thumb")):
                cv2.line(out, tuple(uv[a].astype(int)), tuple(uv[b].astype(int)), COLOURS[p], 2, cv2.LINE_AA)
    for p, x in cap.weapons(i):
        uv = proj((x - eye) @ R).astype(int).reshape(-1, 1, 2)
        cv2.polylines(out, [uv], False, (255, 255, 255), 4, cv2.LINE_AA)
        cv2.polylines(out, [uv], False, [int(0.6 * v) for v in COLOURS[p]], 2, cv2.LINE_AA)
    return out


FINGERS = [("Thumb", ("Metacarpal", "Proximal", "Distal"))] + [(f, ("Proximal", "Intermediate", "Distal")) for f in ("Index", "Middle", "Ring", "Little")]
HUES = [(60, 60, 255), (60, 200, 255), (80, 255, 80), (255, 200, 60), (255, 80, 220)]


def hand_joints(cap, p, side, frames):
    """Wrist, then each finger from the palm to its tip [frames, 16 + 5, 3], thumb first."""
    r = cap.rig
    G, P = cap.pose(p, frames)
    s = cap.meta["figures"][p]["scale"]
    out = [P[:, r.index[side + "Hand"]]]
    for f, bones in FINGERS:
        i = [r.index[side + f + b] for b in bones]
        out += [P[:, k] for k in i]
        out.append(P[:, i[-1]] + 0.024 * s * G[:, i[-1]][:, :, 1])       # a last bone points along its own y
    return np.stack(out, 1)


def hands_sheet(path, cap, shots, ks, size=300):
    """Each hand close up, as filmed and with the figure's over it."""
    w, h = cap.meta["clip"]["size"]
    rows = []
    for k in ks:
        eye, R, f = cap.camera(k)
        row = []
        for p in range(cap.people):
            for side in ("Left", "Right"):
                q = (hand_joints(cap, p, side, [k])[0] - eye) @ R
                uv = np.stack([q[:, 0] / -q[:, 2] * f + w / 2, -q[:, 1] / -q[:, 2] * f + h / 2], 1)
                a = size / (0.34 * f / -q[0, 2])
                mid = (uv.min(0) + uv.max(0)) / 2
                M = np.array([[a, 0, size / 2 - a * mid[0]], [0, a, size / 2 - a * mid[1]]])
                crop = cv2.warpAffine(shots[k], M, (size, size), flags=cv2.INTER_CUBIC)
                over = crop.copy()
                x = uv * a + M[:, 2]
                for n in range(5):
                    line = np.vstack([x[0], x[1 + 4 * n:5 + 4 * n]]).astype(int)
                    cv2.polylines(over, [line.reshape(-1, 1, 2)], False, HUES[n], 3, cv2.LINE_AA)
                cv2.putText(crop, "%.2f s %s %s" % (k / cap.fps, cap.meta["characters"][p], side.lower()), (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1, cv2.LINE_AA)
                row += [crop, over]
        rows.append(np.hstack(row))
    cv2.imwrite(path, np.vstack(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("capture"); ap.add_argument("out")
    ap.add_argument("--every", type=float, default=0.4)
    ap.add_argument("--mp4")
    ap.add_argument("--hands", metavar="OUT.jpg", help="a sheet of every hand close up as well")
    a = ap.parse_args()
    cap = Capture(a.capture)
    m = cap.meta
    video = cv2.VideoCapture(a.clip)
    native = video.get(cv2.CAP_PROP_FPS) or 25.0
    shots, i = {}, 0
    want = {int(round((m["clip"]["start"] + k / cap.fps) * native)): k for k in range(cap.n)}
    while video.grab():
        if i in want:
            shots[want[i]] = video.retrieve()[1]
        i += 1
    w, h = m["clip"]["size"]
    W = 640
    ratio = W / w
    T = int(round(h * ratio))
    # From the side: at right angles to the clip's camera, a little from above, as near as the two of them allow
    # at their widest, and going with them.
    P = np.stack([cap.pose(p)[1] for p in range(cap.people)], 1).reshape(cap.n, -1, 3)
    mid = (P.min(1) + P.max(1)) / 2
    sigma = 0.4 * cap.fps
    kernel = np.exp(-0.5 * (np.arange(-int(3 * sigma), int(3 * sigma) + 1) / sigma) ** 2)
    ends = len(kernel) // 2
    mid = np.stack([np.convolve(np.pad(mid[:, a], ends, mode="edge"), kernel / kernel.sum(), "valid") for a in range(3)], 1)
    mid[:, 1] = np.median(mid[:, 1])
    R0 = cap.camera(0)[1]
    right = R0[:, 0] * [1, 0, 1]; right /= np.linalg.norm(right)
    back = right * np.cos(np.radians(10)) + np.array([0, np.sin(np.radians(10)), 0])
    across = np.cross([0, 1.0, 0], back); across /= np.linalg.norm(across)
    Rs = np.stack([across, np.cross(back, across), back], 1)
    far = 7.0
    q = (P - mid[:, None]) @ Rs
    room = 0.16                          # metres round the joints, for the head, hands and feet beyond them
    depth = far - q[..., 2]
    zoom = min((W / 2) / ((np.abs(q[..., 0]) + room) / depth).max(), (T / 2) / ((np.abs(q[..., 1]) + room) / depth).max())

    def mat(img, e):
        """The mat, with a line every metre, so that it shows when they move over it."""
        def line(a, b):
            c = (np.array([a, b]) - e) @ Rs
            if (c[:, 2] < -0.5).all():
                uv = np.stack([c[:, 0] / -c[:, 2] * zoom + W / 2, -c[:, 1] / -c[:, 2] * zoom + T / 2], 1)
                cv2.line(img, *[tuple(int(v) for v in x) for x in uv], (165, 190, 175), 1, cv2.LINE_AA)
        img[:] = (190, 215, 200)
        n = 5
        o = np.round([e[0] - back[0] * far, e[2] - back[2] * far])
        for v in range(-n, n + 1):
            line([o[0] + v, 0, o[1] - n], [o[0] + v, 0, o[1] + n])
            line([o[0] - n, 0, o[1] + v], [o[0] + n, 0, o[1] + v])

    def tile(k):
        eye, R, f = cap.camera(k)
        img = cv2.resize(shots[k], (W, T)) if k in shots else np.zeros((T, W, 3), np.uint8)
        left = draw(img, cap, k, eye, R, f, (W / 2, T / 2), ratio)
        side = np.zeros((T, W, 3), np.uint8)
        e = mid[k] + back * far
        mat(side, e)
        side = draw(side, cap, k, e, Rs, zoom, (W / 2, T / 2))
        out = np.hstack([left, side])
        cv2.putText(out, "%.2f s" % (k / cap.fps), (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2, cv2.LINE_AA)
        return out
    near = sorted(shots)
    ks = sorted({min(near, key=lambda q: abs(q - k)) for k in np.arange(0, cap.n, a.every * cap.fps)})
    tiles = [tile(k) for k in ks]
    cols = 2
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(a.out, np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]))
    print(a.out)
    if a.hands:
        hands_sheet(a.hands, cap, shots, ks)
        print(a.hands)
    if a.mp4:
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "%dx%d" % (2 * W, T), "-r", str(cap.fps),
                              "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", a.mp4], stdin=subprocess.PIPE)
        last = near[0]
        for k in range(cap.n):
            if k in shots:
                last = k
            shots.setdefault(k, shots[last])
            p.stdin.write(tile(k).tobytes())
        p.stdin.close()
        p.wait()
        print(a.mp4)


if __name__ == "__main__":
    main()
