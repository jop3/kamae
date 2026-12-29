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
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("capture"); ap.add_argument("out")
    ap.add_argument("--every", type=float, default=0.4)
    ap.add_argument("--mp4")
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
    W = 480
    ratio = W / w
    T = int(round(h * ratio))
    # From the side: at right angles to the clip's camera, level, over the whole of it.
    hips = cap.x[:, :, [0, 2]].reshape(-1, 2)
    mid = np.array([hips[:, 0].mean(), 0.8, hips[:, 1].mean()])
    eye0, R0, _ = cap.camera(0)
    right = R0[:, 0] * [1, 0, 1]; right /= np.linalg.norm(right)
    up = np.array([0, 1.0, 0]); back = right
    Rs = np.stack([np.cross(up, back), up, back], 1)
    reach = max(2.2, 1.3 * np.ptp(hips, axis=0).max() + 1.4)

    def tile(k):
        eye, R, f = cap.camera(k)
        img = cv2.resize(shots[k], (W, T)) if k in shots else np.zeros((T, W, 3), np.uint8)
        left = draw(img, cap, k, eye, R, f, (W / 2, T / 2), ratio)
        side = np.full((T, W, 3), 235, np.uint8)
        d = 2 * reach
        e = mid + right * d
        g = W * d / (2 * reach)
        y = int(T / 2 + 0.8 * g / d)
        cv2.rectangle(side, (0, y), (W, T), (190, 215, 200), -1)
        side = draw(side, cap, k, e, Rs, g, (W / 2, T / 2))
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
