#!/usr/bin/env python3
"""The parts of tools/mocap that are arithmetic, on made-up people whose movements are known. Needs
numpy, scipy and OpenCV; no models, no clip.   python3 tests/test_mocap.py"""
import os
import sys

import numpy as np
from scipy.spatial.transform import Rotation as Rot

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "mocap"))
import capture
import rig as rigmod
import solve

failed = 0


def check(ok, what):
    global failed
    print(("PASS " if ok else "FAIL ") + what)
    failed += not ok


def test_rig():
    r = rigmod.Rig()
    # rest_rot is the bones' global rest: turned into locals it must give the rest back.
    local = np.zeros((1, len(r.names), 4))
    for b, pa in enumerate(r.parent):
        q = Rot.from_quat(r.rest_rot[b])
        local[0, b] = (q if pa < 0 else Rot.from_quat(r.rest_rot[pa]).inv() * q).as_quat()
    G, P = r.fk(local, r.offset, np.array(r.rest_pos[0])[None])
    check(np.abs(P[0] - r.rest_pos).max() < 1e-5, "the figure at rest stands as in its model")
    low = r.skinned(G, P, 1.0)[..., 1].min()
    check(abs(low) < 0.02, "with its soles on the floor (%.1f mm)" % (low * 1000))


def test_track():
    n = 40
    tori = np.array([[100 + 4 * t, 50, 180 + 4 * t, 300] for t in range(n)], float)
    uke = np.array([[400 - 4 * t, 60, 470 - 4 * t, 290] for t in range(n)], float)
    dets = []
    for t in range(n):
        d = [list(tori[t]) + [0.9]]
        if not 12 <= t <= 30:           # behind Tori and then on the mat: not found
            d.append(list(uke[t]) + [0.8])
        d.append([600, 100, 640, 200, 0.7])    # somebody else on the mat
        dets.append(np.array(d))
    boxes, seen = capture.track(dets, [tori[0], uke[0]], [{}, {21: uke[21]}])
    check(np.abs(boxes[:, 0] - tori).max() < 1e-6 and seen[:, 0].all(), "whoever is found on every frame is followed")
    check(np.abs(boxes[:, 1] - uke).max() < 12, "whoever is lost is looked for on the way to where they turn up (%.0f px off at most)" % np.abs(boxes[:, 1] - uke).max())
    check(np.array_equal(boxes[21, 1], uke[21]) and not seen[14, 1], "a box given by hand stands, and guesses are marked")
    keys = capture.key_boxes(["1.02 uke 1,2,30,40"], ["tori", "uke"], [0.0, 0.5, 1.0])
    check(list(keys[1]) == [2] and not keys[0], "--at names a person and the nearest frame")


def test_doubt():
    kp = np.zeros((2, 2, 70, 2)); rng = np.random.default_rng(1)
    box = np.array([[[0, 0, 100, 200], [300, 0, 400, 200]]] * 2, float)
    for t in range(2):
        for p in range(2):
            kp[t, p] = rng.uniform([10, 10], [90, 190], (70, 2)) + [300 * p, 0]
    kp[1, 1] = kp[1, 0]                 # Uke read off Tori
    d = {"kp2d": kp, "kp3d": np.zeros((2, 2, 70, 3)), "box": box, "detected": np.ones((2, 2), bool)}
    w, _ = solve.doubtful(d)
    check(w[0].min() == 1 and w[1, 1] == 0 and w[1, 0] == 1, "a body found on the other person is not believed")


def test_smooth():
    fps, t = 30.0, np.arange(90) / 30.0
    true = Rot.from_euler("y", 60 * np.sin(2 * np.pi * 0.8 * t)[:, None], degrees=True)
    rng = np.random.default_rng(2)
    noisy = (true * Rot.from_rotvec(np.radians(3) * rng.normal(size=(90, 3)))).as_quat()
    noisy[40:43] = Rot.from_euler("x", 150, degrees=True).as_quat()     # three frames of nonsense
    noisy[::2] *= -1                                                    # the same turns, written the other way
    out = Rot.from_quat(solve.smooth_quats(noisy[:, None], 5.0, fps)[:, 0])
    err = np.degrees((out * true.inv()).magnitude())
    check(np.median(err) < 3.0, "noise is smoothed without dulling the move (%.1f degrees)" % np.median(err))
    check(err[38:46].max() < 12, "three nonsense frames are passed over (%.1f degrees)" % err[38:46].max())


def test_level():
    rng = np.random.default_rng(3)
    up = Rot.from_euler("x", 12, degrees=True).apply([0, -1.0, 0])
    side = np.cross(up, [0, 0, 1.0]); side /= np.linalg.norm(side)
    ahead = np.cross(side, up)
    feet = [side * rng.uniform(-1, 1) + ahead * rng.uniform(3, 6) * np.sign(ahead[2]) - up * 1.5 + rng.normal(0, 0.01, 3) for _ in range(60)]
    n, h = solve.level(np.array(feet), np.array([up + rng.normal(0, 0.05, 3) for _ in range(30)]))
    check(np.degrees(np.arccos(np.clip(n @ up, -1, 1))) < 1.0 and abs(h - 1.5) < 0.05, "up and the camera's height come from feet and people standing")


def test_kneeling():
    """Two people sitting in seiza, the camera looking 12 degrees down: the shins say so, though they
    are not trusted alone."""
    rng = np.random.default_rng(5)
    up = Rot.from_euler("x", 12, degrees=True).apply([0, -1.0, 0])
    side = np.array([1.0, 0, 0]); away = np.cross(side, up)
    shins, on = [], []
    for k in range(60):
        a = rng.uniform(0, 2 * np.pi)
        f = np.cos(a) * side + np.sin(a) * away; g = np.cross(up, f)
        base = -1.4 * up + 5 * away + rng.normal(0, 0.05, 3)
        pts = np.tile(base + 0.5 * up, (127, 1))
        for (hip, knee, toes), s in (((2, 3, 8), 0.1), ((18, 19, 24), -0.1)):
            pts[hip] = base + s * g + 0.25 * up
            pts[knee] = base + s * g + 0.4 * f + rng.normal(0, 0.02, 3)
            pts[toes] = base + s * g + rng.normal(0, 0.02, 3)
        pts[0] = base - 0.5 * up      # the model's origin, under the mat
        x, y = solve.kneeling(pts, np.array([0, -1.0, 0]))
        shins += x; on += y
    got, h = solve.level(np.array(on), np.array([]), shins)
    off = np.degrees(np.arccos(np.clip(got @ up, -1, 1)))
    check(len(shins) > 100 and off < 5 and abs(h - 1.4) < 0.4, "kneeling people level the mat (%.1f deg, %.2f m)" % (off, h))


def test_place():
    """Someone walks and stops; the picture is a few pixels off and the first guess a hand's breadth."""
    fps, T = 15.0, 45
    rng = np.random.default_rng(4)
    joints = np.array([[0, 0.6, 0], [0.2, 0.4, 0], [-0.2, 0.4, 0], [0.1, -0.45, 0.05], [-0.1, -0.45, 0], [0.1, -0.88, 0], [-0.1, -0.88, 0]])
    x = np.interp(np.arange(T), [0, 20, T - 1], [-0.8, 0.4, 0.4])
    true = np.stack([x, np.full(T, 0.93), -4.0 + 0.2 * x], 1)
    R = np.tile(np.diag([1.0, -1, -1]), (T, 1, 1)); f = np.full(T, 800.0); c = np.array([320, 240.0]); h = 1.4
    rel = np.tile(joints, (1, T, 1, 1))
    cam = np.einsum("tij,tkj->tki", R, rel[0] + true[:, None] - [0, h, 0])
    obs = (cam[..., :2] / cam[..., 2:] * 800 + c + rng.normal(0, 3, (T, 7, 2)))[None]
    low = np.full((1, T), -0.93)
    sole = np.tile(joints[5:7] + [0, -0.05, 0], (1, T, 1, 1))
    start = (true + rng.normal(0, 0.1, true.shape))[None]
    X, planted = solve.place(rel, obs, R, f, c, low, sole, start, np.ones((T, 1)), h, fps, [])
    err = np.linalg.norm(X[0] - true, axis=1)
    slide = np.linalg.norm(np.diff(X[0, 26:], axis=0)[:, [0, 2]], axis=1).sum()
    check(np.median(err) < 0.05, "the path over the mat is found again (%.0f mm off)" % (np.median(err) * 1000))
    check(np.abs(X[0, :, 1] - 0.93).max() < 0.02, "on the mat, not over or under it")
    check(slide < 0.03, "and feet that stand do not slide (%.0f mm in a second)" % (slide * 1000))


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn()
print("RESULT " + ("ok" if not failed else "%d failed" % failed))
sys.exit(1 if failed else 0)
