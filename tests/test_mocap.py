#!/usr/bin/env python3
"""The parts of tools/mocap that are arithmetic, on made-up people whose movements are known. Needs
numpy, scipy and OpenCV; no models, no clip.   python3 tests/test_mocap.py"""
import os
import sys

import cv2
import numpy as np
from scipy.spatial.transform import Rotation as Rot

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "mocap"))
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import camera
import capture
import hands
import held
import follow
import names
import people
import readings
import recognize
import rig as rigmod
import rounds
import solve
import weapons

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


def seen_from(x, z, tall=1.0, size=(640, 480), f=800.0, h=0.8, H=1.7):
    """The box of somebody at x, z metres, from a level camera h body heights up."""
    s = f / z
    y = size[1] / 2 + h * H * s
    return [size[0] / 2 + (x - 0.2) * s, y - tall * H * s, size[0] / 2 + (x + 0.2) * s, y]


def test_chain():
    """Uke walks behind Tori and out on the other side, falls and is not found for a while; two people dressed
    alike stand farther back, right where the picture has Uke for a moment."""
    n, fps = 40, 12.5
    uke = [seen_from(-0.8 + 0.05 * t, 5.0) for t in range(n)]
    tori = np.array([seen_from(0.1, 4.0)] * n)
    dets, found = [], []
    for t in range(n):
        others = [seen_from(0.6, 9.0) + [0.9], seen_from(1.4, 9.5) + [0.9]]
        dets.append(np.array([list(tori[t]) + [0.9]] + others))
        found.append([np.array(b) for b in others] + ([np.array(uke[t] + [0.6])] if not 14 <= t <= 26 else []))
    mat = people.Mat(dets, [tori[0], uke[0]], np.tile(np.eye(3), (n, 1, 1)), np.full(n, 800.0), (640, 480))
    x, z, up = mat([(0, tori[0]), (0, seen_from(0, 9.0))]).T
    check(abs(z[1] / z[0] - 9 / 4) < 0.25, "people standing say how far away a box is (%.2f times as far, truly 2.25)" % (z[1] / z[0]))
    way = people.chain(found, uke[0], {}, fps, mat, tori)
    right = [t for t in way if np.allclose(way[t][:4], uke[t])]
    check(len(right) == len(way) and len(way) >= 24, "somebody farther back is not taken for the one who went behind (%d sightings, %d right)" % (len(way), len(right)))


def test_readings():
    """A body turning slowly; some frames read as another body, some have a right second reading."""
    n, fps = 30, 12.5
    rng = np.random.default_rng(3)
    base = rng.uniform([-0.3, -0.8, -0.2], [0.3, 0.8, 0.2], (70, 3))
    true = np.stack([base @ Rot.from_euler("y", 4 * t, degrees=True).as_matrix().T for t in range(n)])
    kp = np.zeros((n, 2, 70, 3)); have = np.zeros((n, 2), bool); fit = np.zeros((n, 2))
    kp[:, 0], have[:, 0], fit[:, 0] = true + rng.normal(0, 0.02, true.shape), True, 0.85
    other = rng.uniform([-0.3, -0.8, -0.2], [0.3, 0.8, 0.2], (70, 3))
    for t in (8, 9, 10, 18, 19):
        kp[t, 0] = other                # well on the outline, but not how the body was a moment ago
    for t in (18, 19):
        kp[t, 1], have[t, 1], fit[t, 1] = true[t], True, 0.7
    pick = readings.choose(have, fit, kp, np.tile([0, 0, 5.0], (n, 2, 1)), np.tile(np.eye(3), (n, 1, 1)), fps)
    check((pick[[8, 9, 10]] == -1).all() and (pick[[18, 19]] == 1).all() and (np.delete(pick, [8, 9, 10, 18, 19]) == 0).all(),
          "a body does not jump: the reading that moves on is taken, or none")
    # Rolling right round in 0.7 s, its origin a metre from the hips and going round with it; halfway a reading of it standing up.
    n, fps = 20, 10.0
    hips = base[[9, 10]].mean(0)
    spin = [Rot.from_euler("x", 50 * np.clip(t - 6, 0, 7), degrees=True).as_matrix() for t in range(n)]
    true = np.stack([(base - hips) @ Q.T for Q in spin])
    at = np.stack([Q @ [0, 1.0, 0] for Q in spin])
    kp = np.stack([true - at[:, None]] * 2, 1); cam = np.stack([at + [0, 0, 5.0]] * 2, 1)
    have = np.zeros((n, 2), bool); have[:, 0] = have[9:11, 1] = True
    kp[9:11, 0], cam[9:11, 0] = kp[0, 0], cam[0, 0]
    pick = readings.choose(have, np.full((n, 2), 0.85), kp, cam, np.tile(np.eye(3), (n, 1, 1)), fps)
    check((pick[9:11] == 1).all() and (np.delete(pick, [9, 10]) == 0).all(), "a body may roll right over, but does not stand up in the middle of it")
    keys = capture.key_boxes(["1.02 uke 1,2,30,40"], ["tori", "uke"], [0.0, 0.5, 1.0])
    check(list(keys[1]) == [2] and not keys[0], "--at names a person and the nearest frame")


def test_read_twice():
    """Two people; for a while the one behind is read as the one in front, or as somebody tiny far off."""
    n, fps = 30, 10.0
    rng = np.random.default_rng(5)
    a, b = rng.uniform([-0.3, -0.8, -0.2], [0.3, 0.8, 0.2], (2, 70, 3))
    a[[9, 10]], b[[9, 10]] = [[0.1, 0, 0], [-0.1, 0, 0]], [[0.1, 0, 0], [-0.1, 0, 0]]
    kp = np.tile(np.stack([a, b])[None, :, None], (n, 1, 1, 1, 1)) + rng.normal(0, 0.01, (n, 2, 1, 70, 3))
    cam = np.tile([[[0, 0, 5.0]], [[0.2, 0, 5.5]]], (n, 1, 1, 1))
    fit = np.full((n, 2, 1), 0.9)
    kp[10:16, 1], cam[10:16, 1] = kp[10:16, 0], cam[10:16, 0]
    cam[20:24, 1, 0, 2] = 11.0
    see = kp + cam[:, :, :, None]
    pick = readings.each(np.ones((n, 2, 1), bool), fit, kp, see[..., :2] / see[..., 2:] * 800, cam, np.tile(np.eye(3), (n, 1, 1)), fps)
    check((pick[:, 0] == 0).all() and (pick[10:16, 1] == -1).all(), "one body read for two people is the one's it moves with, and the other is hidden")
    check((pick[20:24, 1] == -1).all() and (np.delete(pick[:, 1], [*range(10, 16), *range(20, 24)]) == 0).all(), "and nobody is twice as far off for a moment")


def test_pointed_out_is_not_overruled():
    low = lambda x0, x1, v: np.where((np.arange(20) >= x0) & (np.arange(20) < x1), v, -9.0)[None] * np.ones((20, 1))
    for told in ((False, True), (True, False), (False, False)):
        # One who was pointed out, not strongly seen, and one who is followed and spills over them.
        weak, strong = {"low": low(8, 16, 2.0)}, {"low": low(0, 16, 6.0)}
        got = [weak, strong] if told[0] else [strong, weak]
        follow.Follower._share(got, told)
        mine = (weak["low"] > 0).sum()
        check(not ((got[0]["low"] > 0) & (got[1]["low"] > 0)).any(), "no pixel is two people's")
        check(mine == (160 if any(told) else 0), "who is pointed out keeps their outline (%d px, told %s)" % (mine, told))


def test_within_reach():
    """Two who hold each other, let go of the arms for a second while the one is read two metres too far off, and hold again."""
    fps, T = 10.0, 30
    joints = np.array([[0, 0.6, 0], [0.2, 0.4, 0], [-0.2, 0.4, 0], [0.1, -0.88, 0], [-0.1, -0.88, 0]])
    at = np.array([[0, 0.93, -4.0], [0.2, 0.93, -4.4]])
    R = np.tile(np.diag([1.0, -1, -1]), (T, 1, 1)); f = np.full(T, 800.0); c = np.array([320, 240.0]); h = 1.0
    rel = np.tile(joints, (2, T, 1, 1))
    start = np.tile(at[:, None], (1, T, 1))
    start[1, 11:20] = [0.3, 0.93, -6.5]
    cam = np.einsum("tij,mtkj->mtki", R, rel + start[:, :, None] - [0, h, 0])
    obs = cam[..., :2] / cam[..., 2:] * 800 + c
    sole = np.tile(joints[3:] + [0, -0.05, 0], (2, T, 1, 1))
    hand = np.zeros((T, 3))
    links = [(0, 1, hand, hand + [0, 0, 0.3], t0, t1) for t0, t1 in ((2, 9), (21, 28))]
    gap = [np.linalg.norm(np.diff(solve.place(rel, obs, R, f, c, np.full((2, T), -0.93), sole, start, np.ones((T, 2)), h, fps, k)[0], axis=0)[0][15, [0, 2]]) for k in ([], links)]
    check(gap[0] > 1.8 and gap[1] < solve.REACH + 0.15, "between one grip and the next they stay within reach of each other (%.1f m, not %.1f)" % (gap[1], gap[0]))
    check(solve.holding(links, T, fps)[2:29].all() and not solve.holding([links[0], (*links[1][:4], 27, 28)], T, fps)[10:27].any(), "but not when it is long till the next")


def test_turned():
    pos = np.random.default_rng(4).normal(size=(1, 5, 3)); q = Rot.random(5, random_state=1).as_quat()[None]
    t = np.radians(90); Q = np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])
    F = solve.FLIP
    turned = pos @ F @ Q.T @ F, (Rot.from_matrix(F @ Q @ F) * Rot.from_quat(q[0])).as_quat()[None]
    p2, q2 = solve.turned_back([90.0], *turned)
    check(np.abs(p2 - pos).max() < 1e-6 and (Rot.from_quat(q2[0]).inv() * Rot.from_quat(q[0])).magnitude().max() < 1e-6, "a body read in a turned picture is turned back")


def test_recognize():
    """A movement of the library seen from elsewhere, on the other side, by taller people, at another pace."""
    lib = recognize.library()
    P = next(q for slug, _, _, q in lib if slug == "yokomenuchi_shihonage")
    R = Rot.from_euler("y", 130, degrees=True).as_matrix()
    t = np.linspace(0, len(P) - 1, int(len(P) * 1.4))
    i = np.minimum(t.astype(int), len(P) - 2)
    slow = P[i] + (t - i)[:, None, None, None] * (P[i + 1] - P[i])
    other = recognize.mirrored(slow) @ R.T * 1.04 + [3, 0, -2]
    att, tech, like = recognize.recognize(other, lib)
    check(like[0][0] == "yokomenuchi_shihonage" and like[0][1] < 0.12 and recognize.verdict(att) == "yokomenuchi" and recognize.verdict(tech) == "shihonage",
          "a known movement is known from another side, mirrored, taller and slower (%.2f; the next %.2f)" % (like[0][1], like[1][1]))
    rng = np.random.default_rng(6)
    check(recognize.verdict([("a", 0.45), ("b", 0.46)], recognize.TECHNIQUE) is None and recognize.verdict([("a", 0.45), ("b", 0.60)], recognize.TECHNIQUE) == "a",
          "fairly near is a name only when nothing else is as near")
    check([recognize.technique_named([("a", 0.60), ("b", x)]) for x in (0.72, 0.64)] + [recognize.technique_named([("a", 0.45), ("b", 0.60)])] == ["probably a", None, "a"],
          "or probably, if it is far off or the lead is smaller")
    check(recognize.verdict(recognize.recognize(P[rng.permutation(len(P))] + rng.normal(0, 0.3, P.shape), lib)[1], recognize.TECHNIQUE) is None, "and what is no technique is not named")


def test_reach():
    """An arm that fell beside its picture is brought over it, bones as long as they were, the hand turned as it was."""
    r = rigmod.Rig()
    T, B = 20, len(r.names)
    local = np.zeros((T, B, 4))
    for b, pa in enumerate(r.parent):
        g = Rot.from_quat(r.rest_rot[b])
        local[:, b] = (g if pa < 0 else Rot.from_quat(r.rest_rot[pa]).inv() * g).as_quat()
    q = {"local": local, "offsets": r.offset, "scale": 1.0}
    q["G"], q["P"] = r.fk(local, r.offset, np.zeros((T, 3)))
    X = np.tile([0.2, r.rest_pos[0][1], -4.0], (T, 1))
    cam, f, c, h = np.tile(np.diag([1.0, -1, -1]), (T, 1, 1)), np.full(T, 1000.0), np.array([320.0, 240]), 1.2
    see = lambda P: (lambda Q: Q[..., :2] / Q[..., 2:] * 1000 + c)((P + X[:, None] - [0, h, 0]) @ cam[0].T)
    obs = see(q["P"])
    ha, fa = r.index["LeftHand"], r.index["LeftLowerArm"]
    obs[:, ha] += [-30, -40]; obs[:, fa] += [-10, -20]          # 12 and 16 cm from where it fell
    before, G0 = q["P"].copy(), q["G"].copy()
    solve.reach(r, q, X, "Left", obs, cam, f, c, h, np.ones(T), 30.0, 5.0)
    G, P = r.fk(q["local"], r.offset, np.zeros((T, 3)))
    off = np.linalg.norm(see(P)[:, ha] - obs[:, ha], axis=1).max()
    check(off < 3, "the wrist is where it was seen (%.1f px off, from 50)" % off)
    bones = lambda P: np.linalg.norm(P[:, fa] - P[:, r.index["LeftUpperArm"]], axis=1) + np.linalg.norm(P[:, ha] - P[:, fa], axis=1)
    check(np.abs(bones(P) - bones(before)).max() < 1e-6 and np.abs(G[:, ha] - G0[:, ha]).max() < 1e-6 and np.abs(P[:, r.index["RightHand"]] - before[:, r.index["RightHand"]]).max() < 1e-9,
          "and nothing else about it is changed")


def test_hands():
    rng = np.random.default_rng(7)
    body = np.zeros((2, 2, 21, 2)); body[0, 0] = [100, 100]; body[0, 1] = [300, 100]; body[1, 0] = [330, 110]; body[1, 1] = [600, 100]
    body = body + rng.uniform(-20, 20, body.shape)
    kp, params, length, agrees = body + 3, np.zeros((2, 204)), np.array([60.0, 60.0]), np.ones((2, 2), bool)
    check(hands.judge(params, kp, body, length, agrees).all(), "hands at the end of their arms are believed, near each other too")
    kp[0, 1] = kp[1, 0] + 1; agrees[0, 1] = False               # Tori's right was read off Uke's left
    params[1, 38] = 1.4                                         # and Uke's right is bent sideways as no wrist is
    ok = hands.judge(params, kp, body, length, agrees)
    check(ok[0, 0] and ok[1, 0] and not ok[0, 1] and not ok[1, 1], "the other's hand is not, nor a wrist no one has")


def test_stick_found():
    """Two people's sticks crossing before a wall, one of them blurred: each gets their own."""
    import cv2
    found, n = [[], []], 9
    for t in range(n):
        im = np.full((240, 400, 3), 150, np.uint8)
        for p, (x, a) in enumerate(((100, -10 - 8 * t), (300, -170 + 8 * t))):
            tip = (int(x + 95 * np.cos(np.radians(a))), int(150 + 95 * np.sin(np.radians(a))))
            cv2.line(im, (x, 150), tip, (90, 110, 130) if p else (70, 90, 110), 3, cv2.LINE_AA)
        for p, x in enumerate((100, 200 + 100)):
            found[p].append(weapons.lines(weapons.thin(im, 5), np.array([x + 4.0, 153.0]), 100, 12))
    took = weapons.chain(found, 0.08, 100)
    off = [abs((np.degrees(found[p][t][took[t, p]][1]) - (-10 - 8 * t, -170 + 8 * t)[p] + 180) % 360 - 180) if took[t, p] >= 0 else 180
           for t in range(n) for p in (0, 1)]
    check(max(off) < 5, "each person's stick is found, crossing or not (%.0f degrees off at most)" % max(off))
    a = (0.5, 0.0, np.array([0.0, 0.0]), 90.0); b = (0.5, np.pi, np.array([95.0, 2.0]), 90.0); e = (0.5, 1.2, np.array([0.0, 0.0]), 90.0)
    check(weapons.same(a, b, 100) and not weapons.same(a, e, 100), "one stick is not two people's")


def test_held():
    """A cut with a bokken, one hand of the reading fallen off it: the sword is where it was seen, and both hands are on it."""
    r = rigmod.Rig()
    T, fps = 30, 15.0
    local = np.zeros((T, len(r.names), 4))
    for b, pa in enumerate(r.parent):
        g = Rot.from_quat(r.rest_rot[b])
        local[:, b] = (g if pa < 0 else Rot.from_quat(r.rest_rot[pa]).inv() * g).as_quat()
    q = {"local": local, "offsets": r.offset, "scale": 1.0}
    X = np.tile([0.0, r.rest_pos[0][1], -4.0], (T, 1))
    refresh = lambda: q.update(zip(("G", "P"), r.fk(q["local"], r.offset, np.zeros((T, 3)))))
    refresh()
    cam, f, c, h = np.tile(np.diag([1.0, -1, -1]) @ Rot.from_euler("y", -90, degrees=True).as_matrix(), (T, 1, 1)), np.full(T, 1000.0), np.array([320.0, 240]), 1.2
    X = X * [0, 1, 0] - cam[0].T @ [0, 0, -4.0] * [1, 0, 1]                     # side on, four metres off
    a = np.radians(60 - 50 * 0.5 * (1 - np.cos(np.linspace(0, np.pi, T))))
    u = np.stack([0 * a, np.sin(a), np.cos(a)], 1)
    butt = X * [1, 0, 1] + np.stack([0 * a, 1.05 + 0.1 * np.sin(a), 0.32 + 0 * a], 1)
    L = held.HOLDS["bokken"]["length"]
    see = lambda P: held.project(P, cam, np.array([0, h, 0]), f, c)[0]
    line = np.stack([see(butt + 0.3 * u), see(butt + L * u)], 1)
    ha = [r.index[s + "Hand"] for s in held.SIDES]
    for k, s in enumerate(held.SIDES):
        hold = held.HOLDS["bokken"]["hands"][s]
        at = butt + u * hold["t"] * L - q["G"][:, r.index[s + "Hand"]] @ np.array(hold["seat"])     # the palm on it, the hand turned as it was
        if s == "Left":
            at[10:14] += [0, -0.2, 0.05]                                        # let go, says the reading
        solve.bend(r, q, X, s, at)
    refresh()
    seen = np.stack([see(q["P"][:, j] + X) for j in range(len(r.names))], 1)
    b2, W, off = held.take(r, q, X, "bokken", line, np.ones(T), seen, solve.bend, cam, f, c, h, np.ones(T), fps)
    ang = np.degrees(np.arccos(np.clip((W[:, :, 1] * u).sum(1), -1, 1)))
    check(np.median(ang) < 6 and ang.max() < 15, "the sword points as it did (%.0f degrees off, %.0f at most)" % (np.median(ang), ang.max()))
    gap = max(np.linalg.norm(q["P"][:, j] + X + q["G"][:, j] @ np.array(held.HOLDS["bokken"]["hands"][s]["seat"])
                             - b2 - W[:, :, 1] * held.HOLDS["bokken"]["hands"][s]["t"] * L, axis=1).max() for j, s in zip(ha, held.SIDES))
    check(gap < 0.03 and not off.any(), "both hands are on it all along (%.1f cm off at most)" % (100 * gap))


def test_jo():
    """A jo from end to end in the picture, whichever way it is looked along; and in space, the hands sliding on it."""
    import cv2
    im = np.full((240, 400, 3), 150, np.uint8)
    cv2.line(im, (120, 170), (280, 90), (70, 90, 110), 3, cv2.LINE_AA)
    best = weapons.lines(weapons.thin(im, 5), np.array([182.0, 141.0]), 185, 10, both=True)[0]
    ends = np.sort([best[2][0], best[2][0] + best[3] * np.cos(best[1])])
    check(np.abs(ends - [120, 280]).max() < 8, "a jo is seen to both its ends (%.0f to %.0f)" % tuple(ends))

    T, fps, L = 30, 15.0, held.HOLDS["jo"]["length"]
    cam, f, c, h = np.tile(np.diag([1.0, -1, -1]), (T, 1, 1)), np.full(T, 1000.0), np.array([320.0, 240]), 1.2
    s = np.linspace(0, 1, T)
    a = np.radians(10 + 60 * s)
    u = np.stack([np.cos(a), np.sin(a), 0 * a], 1)
    butt = np.stack([-0.6 + 0.2 * s, 0.9 + 0.1 * s, -4 + 0 * s], 1)
    place = np.stack([0.75 + 0 * s, 0.30 + 0.30 * s], 1)                 # the right hand nearer the butt, sliding up to the left
    rng = np.random.default_rng(1)
    palms = butt[:, None] + u[:, None] * place[..., None] + rng.normal(0, 0.02, (T, 2, 3))
    see = lambda P: held.project(P, cam, np.array([0, h, 0]), f, c)[0]
    line = np.stack([see(butt), see(butt + L * u)], 1)
    sure = np.ones(T); sure[12:16] = 0                                     # lost for a moment
    b, v, on = held.stick("jo", line, sure, palms, palms + [0, 0.3, 0], [0.6, 0.6], u, u, np.ones(T), cam, np.array([0, h, 0]), f, c, fps)
    ang = np.degrees(np.arccos(np.clip((v * u).sum(1), -1, 1)))
    check(np.median(ang) < 8 and np.median(np.abs(on - place)) < 0.04, "in space it points as it did, and the hands slide along it (%.0f degrees, %.1f cm off)"
          % (np.median(ang), 100 * np.median(np.abs(on - place))))


def test_choose():
    """Two people overlapping, pointed at by hand: a point a few pixels off one of them still means them; one in the empty room, nobody."""
    dets = np.array([[850, 136, 1018, 639, 0.9], [788, 119, 910, 611, 0.9]], float)
    a, b = capture.choose(dets, [(785.0, 357.0), (924.0, 357.0)])
    check(a[0] == 788 and b[0] == 850, "a point just off somebody means them")
    try:
        capture.choose(dets, [(600.0, 357.0)])
        check(False, "a point at nobody is refused")
    except SystemExit:
        check(True, "a point at nobody is refused")


def test_names():
    """Uke runs past behind Tori and is thrown. The outlines are right, but after they pass they carry each other's names."""
    n = 30
    right = np.zeros((n, 2, 4))
    for i in range(n):
        u = 10 + 4 * i if i < 20 else 86
        right[i] = [[60, 20, 76, 80], [u, 20, u + 16, 80] if i < 20 else [u, 60, u + 34, 80]]
    def drawn(boxes):
        on = np.zeros((n, 2, 100, 140), bool)
        for i in range(n):
            for k in (1, 0):
                x0, y0, x1, y1 = boxes[i, k].astype(int)
                on[i, k, y0:y1, x0:x1] = True
        return on
    got = right.copy()
    got[13:] = right[13:, ::-1]
    seen, sure = np.ones((n, 2), bool), np.ones((n, 2))
    fix = names.put_right(drawn(got), got, seen, sure)
    check(fix is not None and abs(fix[0] - 13) <= 1, "two who got each other's names in passing are found out, and where")
    check(fix is not None and all(np.allclose(b, right[i, k]) for k in (0, 1) for i, b in fix[1 + k].items()) and max(fix[1]) > 20,
          "and are followed again by their own")
    check(names.put_right(drawn(right), right, seen, sure) is None, "nobody else's names are touched")
    dets = [[np.r_[b, 0.9] for b in right[i]] for i in range(n)]
    both = right.copy()
    both[22:, 0] = right[22:, 1]
    left = names.left_out(dets, both, seen, drawn(both), (140, 100))
    check([i for i, _ in left] == list(range(22, n)) and np.allclose(left[0][1], right[22, 0]), "both names on one body: the one left without is found")
    check(not names.left_out(dets, right, seen, drawn(right), (140, 100)), "and nobody is missed when both have their own")


def test_rounds():
    """Three meetings: a throw, a pin, and a throw behind the other's back, where only their standing apart shows."""
    every, gap, low = 0.2, [], []
    for g, l, sec in ((1.6, 1, 2), (0.3, 0.9, 2), (0.9, 0.4, 1.4), (1.3, 0.95, 1), (0.3, 0.9, 2.4), (0.2, 0.3, 2), (0.9, 0.9, 1),
                      (0.2, 0.9, 3.4), (0.55, 0.8, 0.6), (0.2, 0.9, 3.4), (1.5, 0.9, 2)):
        k = int(round(sec / every)); gap += [g] * k; low += [l] * k
    out = rounds.cut(np.array(gap), np.array(low), every)
    check(len(out) == 4, "a film is cut where people part (%s)" % ", ".join("%.1f-%.1f" % x for x in out))
    left = rounds.series([[(250, 400, 300), (580, 400, 300)]] * 5 + [[(250, 400, 300)]] * 5, every, 300, 640)[0]
    hidden = rounds.series([[(250, 400, 300), (330, 400, 300)]] * 5 + [[(290, 400, 300)]] * 5, every, 300, 640)[0]
    check(left[-1] > 2 and hidden[-1] < 0.1, "one who has left the picture is not near, one behind the other is (%.1f, %.1f)" % (left[-1], hidden[-1]))


def test_attack_by_films():
    """Attacks learned from movements, not poses: our scripts stand in for the films, seen from elsewhere, slower and on the other side."""
    lib = {x[0]: (x[1], x[3]) for x in recognize.library() if not x[0].startswith("film ")}
    films = [(s, lib[s][0], recognize.onset(lib[s][1])) for s in ("katatedori_ikkyo", "ryotedori_tenchinage", "ushiro_ryotedori_kotegaeshi", "morotedori_kokyunage")]
    turn = np.array([[0, 0, 1.0], [0, 1, 0], [-1, 0, 0]])
    for s, a, _ in films:
        P = lib[s][1]
        Q = recognize.mirrored(P[np.minimum(np.arange(0, len(P), 0.8).astype(int), len(P) - 1)]) @ turn * 0.93 + [1, 0, 2]
        r = recognize.attack_by_films(Q, films)
        check(r[0][0] == a and r[0][1] < 0.77 * r[1][1], "%s known from a film of it (%s)" % (a, recognize.show(r)))


def test_traits():
    """The second way to know an attack: what they have in common, from several of each, seen from elsewhere and on the other side."""
    rng = np.random.default_rng(8)
    lib = {x[0]: (x[1], x[3]) for x in recognize.library() if not x[0].startswith("film ")}
    some = ("katatedori_ikkyo", "ryotedori_tenchinage", "ushiro_ryotedori_kotegaeshi", "shomenuchi_ikkyo")
    films = []
    for s in some:
        for k in range(3):
            P = lib[s][1] + rng.normal(0, 0.02, lib[s][1].shape)
            films.append((s, lib[s][0], None, recognize.moment(P), recognize.moment(recognize.mirrored(P))))
    traits = recognize.Traits(films)
    turn = np.array([[0, 0, 1.0], [0, 1, 0], [-1, 0, 0]])
    got = [traits.name(recognize.mirrored(lib[s][1]) @ turn.T * 1.05) for s in some]
    check(got == [lib[s][0] for s in some], "attacks known by what they have in common (%s)" % ", ".join(got))
    films = [(f[0], f[1], recognize.onset(lib[f[0]][1]), f[3], f[4]) for f in films]
    both = [recognize.attack_by_both(recognize.mirrored(lib[s][1]) @ turn.T * 1.05, films, traits) for s in some]
    check([r[0][0] for r, _ in both] == [lib[s][0] for s in some] and all(agreed for _, agreed in both), "and by both ways at once")
    r = [("a", 0.0), ("b", recognize.LEAD + 0.1)]
    said = [recognize.attack_named(r, True), recognize.attack_named([r[0], ("b", 0.1)], True), recognize.attack_named(r, False)]
    check(said == ["a", "probably a", None], "a clear lead gives the name, a small one a probable name, and disagreement none")


def test_sides():
    """Both shoulders from the front and from behind are told apart by where Uke is, whatever the films are nearest to."""
    P = {x[0]: x[3] for x in recognize.library()}["katatedori_ikkyo"]
    c = recognize.touch(P)
    P = np.repeat(P[c:c + 1], 12, 0)
    P[:, 0] += [0.0, 0, 0] - P[:1, 0, :1] * [1, 0, 1]
    P[:, 1] += -P[:1, 1, :1] * [1, 0, 1]
    side = P[0, 0, recognize.KEYS.index("LeftLowerLeg")] - P[0, 0, recognize.KEYS.index("RightLowerLeg")]
    ahead = np.cross(side, [0, 1.0, 0]) * [1, 0, 1]
    ahead *= 0.6 / np.linalg.norm(ahead)
    front, back = P.copy(), P.copy()
    front[:, 1] += ahead; back[:, 1] -= ahead
    check(not recognize.behind(front) and recognize.behind(back), "Uke before Tori is not behind them, and Uke behind is")
    films = [("a", a, recognize.onset(Q)) for a, Q in (("ryokatadori", back), ("ushiro_ryokatadori", front))]
    got = [recognize.attack_by_films(Q, films)[0][0] for Q in (front, back)]
    check(got == ["ryokatadori", "ushiro_ryokatadori"], "both shoulders, from the front and from behind (%s)" % ", ".join(got))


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


def test_heights():
    """Two people on one mat, each taken for 1.66 m tall though one is 1.72 and the other 1.60: the picture is the same, the mat is not."""
    rng = np.random.default_rng(6)
    up = Rot.from_euler("x", 8, degrees=True).apply([0, -1.0, 0])
    side = np.array([1.0, 0, 0]); ahead = np.cross(side, up) * np.sign(np.cross(side, up)[2])
    whose = np.repeat([0, 1], 40)
    true = np.array([side * rng.uniform(-1, 1) + ahead * rng.uniform(4, 6) - up * 1.5 for _ in whose])
    upright = np.array([up + rng.normal(0, 0.05, 3) for _ in whose])
    for a, b in ((1.72, 1.60), (1.66, 1.66), (1.62, 1.70)):
        taken = true * (1.66 / np.where(whose == 1, b, a))[:, None] + rng.normal(0, 0.01, true.shape)
        q = [{"height": 1.66, "pos": np.ones(3), "bp": np.ones(3), "t0": taken[whose == p], "cam0": np.ones(3)} for p in (0, 1)]
        solve.heights(q, taken, upright, whose, None, None, None)
        got = q[1]["height"] / q[0]["height"]
        check(abs(got - b / a) < 0.015, "Uke's height next to Tori's, from the mat they share (%.3f, in truth %.3f)" % (got, b / a))
        check(abs(q[0]["height"] + q[1]["height"] - 2 * solve.USUAL) < 1e-6, "and both as tall as people usually are, on average")
    alone = [{"height": 1.66, "pos": np.ones(3), "bp": np.ones(3), "t0": np.ones(3), "cam0": np.ones(3)}]
    solve.heights(alone, [], [], [], None, None, None)
    check(abs(alone[0]["height"] - solve.USUAL) < 1e-6 and abs(alone[0]["t0"][0] - solve.USUAL / 1.66) < 1e-6, "somebody alone too, and as much farther away")
    solve.heights(q, taken, upright, whose, None, 0.9, None)
    told = q[1]["height"] / q[0]["height"]
    solve.heights(q, taken, upright, whose, None, None, [1.80, 1.71])
    check(abs(told - 0.9) < 1e-6 and abs(q[0]["height"] - 1.80) < 1e-6 and abs(q[1]["height"] - 1.71) < 1e-6, "or as the recipe says")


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


def test_best_tilt():
    """Two people on their knees, seen from 30 degrees above, by a guess that says 5."""
    rng = np.random.default_rng(3)
    T, f, c = 12, 900.0, np.array([320.0, 240.0])
    S = Rot.from_euler("x", 30, degrees=True).as_matrix()          # a level camera's axes (y down) -> this one's
    people, feet = [], []
    for at, far in ((-0.8, 5.5), (0.7, 7.0)):
        body = np.zeros((127, 3))
        body[:, 0], body[:, 2] = rng.uniform(-0.25, 0.25, 127), rng.uniform(-0.3, 0.3, 127)
        body[:, 1] = -rng.uniform(0.1, 1.0, 127)
        body[[4, 20, 8, 24], 1] = -0.05
        cam0 = np.repeat((body @ S.T)[None], T, 0)
        t0 = np.array([[at, 3.0, far]] * T) @ S.T       # the mat is 3 m under the camera
        p = cam0 + t0[:, None]
        people.append({"cam0": cam0, "t0": t0, "height": 1.7, "seen": p[..., :2] / p[..., 2:] * f + c})
        feet += list(p[:, [4, 20]].reshape(-1, 3))
    off = solve.off_picture(people, np.array(feet), [], np.tile(np.eye(3), (T, 1, 1)), np.full(T, f), c, np.ones((T, 2)), 1.5, 10.0)
    got = solve.best_tilt(off, 5.0)
    check(abs(got - 30) <= 10, "a mat guessed level is tilted as the picture needs (%.0f deg, 30 is right)" % got)
    check(solve.best_tilt(off, 29.0) == 29.0, "a guess that fits is left alone")
    check(solve.film_tilt(off, 22.0, 30.0) == 30.0 and solve.film_tilt(off, 29.0, 5.0) == 29.0, "the film's tilt is taken, unless the picture says this clip has another")


def test_links():
    """A hand held for most of a second, the bodies put two metres apart in depth: still a grip. One that only passes in front is not."""
    T, fps = 20, 10.0
    idx = {s + k: i for i, (s, k) in enumerate((s, k) for s in ("Left", "Right") for k in ("Hand", "LowerArm", "UpperArm"))}
    size = np.full((2, T), 200.0)                # pixels; the one on the mat is no smaller for lying there

    def scene(hand, deep):
        """Uke's left arm goes across the picture; Tori's right hand is at `hand` [T,2] from its elbow. 100 pixels a metre."""
        obs = np.zeros((2, T, 6, 2)); obs[0] += 900; obs[1, :, 3:] -= 900
        arm = np.c_[np.linspace(200, 320, T), np.full(T, 300.0)]
        for k, off in (("LeftHand", 25), ("LeftLowerArm", 0), ("LeftUpperArm", -28)):
            obs[1, :, idx[k]] = arm + [off, 0]
        for k, off in (("RightHand", 0), ("RightLowerArm", -80), ("RightUpperArm", -150)):       # from above
            obs[0, :, idx[k]] = arm + hand + [0, off]
        pos = np.concatenate([obs / 100, np.zeros((2, T, 6, 1))], 3)
        pos[1, ..., 2] = deep
        return pos, obs
    held = np.full((T, 2), 400.0); held[5:14] = [-10, 3]; held[9] = [-10, 25]
    seen = np.ones((T, 2))
    got = solve.find_links(*scene(held, 2.0), seen, idx, size, fps)
    check([x[:6] for x in got] == [(0, 1, "RightHand", "Left", 5, 13)], "a grip by the elbow is a grip, however far apart the bodies were put")
    check(len(got) == 1 and np.allclose(got[0][6][5, 2], 2.0), "and it is the other's arm that is held")
    passing = np.c_[np.linspace(-150, 110, T), np.zeros(T)]
    check(not solve.find_links(*scene(passing, 2.0), seen, idx, size, fps), "a hand passing in front, two metres off, is not")
    check(not solve.find_links(*scene(held, 2.0), seen * [1, 0], idx, size, fps), "nor one on an arm that was not seen")


def test_bare_room():
    """A camera panned 16 degrees and back along a wall with some faint stains over a plain mat, two people before it:
    no clear point to hold on to."""
    size, f, c = (640, 480), 800.0, (320.0, 240.0)
    rng = np.random.default_rng(3)
    pan = np.r_[np.linspace(0, 16, 12), np.linspace(15, 9, 5)]
    turns = [Rot.from_euler("yx", [p, 0.1 * p], degrees=True).as_matrix() for p in pan]
    y, x = np.mgrid[0:480, 0:640].astype(np.float32)
    stains = cv2.GaussianBlur(rng.normal(0, 1, (900, 1600)).astype(np.float32), (0, 0), 6)
    stains *= 1.5 / stains.std()                         # one and a half of 255 greys

    def shot(R, t):
        d = np.stack([(x - c[0]) / f, (y - c[1]) / f, np.ones_like(x)], -1) @ R       # seen from the first frame
        u, v = (d[..., 0] / d[..., 2] * f + 800).astype(np.float32), (d[..., 1] / d[..., 2] * f + 450).astype(np.float32)
        g = np.where(v < 490, 150, 100) + cv2.remap(stains, u, v, cv2.INTER_LINEAR) + rng.normal(0, 1, u.shape)
        g = np.repeat(g[..., None], 3, 2)
        boxes = [(200 + 5 * t, 120, 270 + 5 * t, 330), (330, 130, 400, 340)]
        for b in boxes:
            g[b[1]:b[3], b[0]:b[2]] = rng.uniform(0, 255, 3)
        return g.clip(0, 255).astype(np.uint8), boxes
    cam = camera.Tracker(size)
    for t, R in enumerate(turns):
        cam.add(*shot(R, t))
    view = cam.solve()
    off = [np.degrees(Rot.from_matrix(a @ b.T).magnitude()) for a, b in zip(view["R"], turns)]
    clear = [camera.match(camera.features(*shot(a, 0)), camera.features(*shot(b, 0))) for a, b in zip(turns[:4], turns[1:])]
    check(all(m is None for m in clear) and not view["lost"], "a bare room has too few clear points, but is not lost")
    check(max(off) < 0.5, "and the camera's turn is found (%.2f deg off at most)" % max(off))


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
