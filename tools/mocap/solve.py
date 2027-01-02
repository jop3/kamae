#!/usr/bin/env python3
"""Step 2 of a capture: what the frames said -> two Kamae figures moving on a mat.

  python3 tools/mocap/solve.py OUT.npz techniques/captures/<slug>.json [--name "Katatedori Ikkyo"]
          [--swap] [--fps 30] [--smooth 5] [--phase "0.0 Grepp" --phase "1.2 Kuzushi" ...]

Takes seconds, so it can be repeated with other settings. In order:
  1. One body per person: the median of what every frame thought their build was. A single picture cannot tell a
     tall person far off from a short one near by, so they are taken to be 1.80 m on average; who is the taller
     of two is told by the mat they both stand on (heights).
  2. Of the readings of every frame, the ones that lie on the person and move as a body does (readings.py).
     Turning: each joint's rotation over time, smoothed; where a person is hidden the movement goes on.
  3. Which way is up and where the mat is, from the feet and from people standing.
  4. Kamae's skeleton with that person's proportions, following those rotations.
  5. Where each person is: on the line of sight that puts them over their picture, at the distance
     that has them touching the mat, without jumping, planted feet staying planted, and a hand that
     holds an arm at the arm.
The result (docs/video-capture.md has the format) plays in the 3D view and opens in the tool.
"""
import argparse
import base64
import json
import os
import sys

import numpy as np
import scipy.sparse as sp
from scipy.interpolate import CubicSpline
from scipy.optimize import least_squares
from scipy.sparse.linalg import spsolve
from scipy.spatial.transform import Rotation as Rot

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import held as held_by
import models
import readings
import rig as rigmod

FLIP = np.diag([1.0, -1.0, -1.0])      # MHR's axes (y up, z to the viewer) to a camera's (y down, z away)
SCALES = slice(136, 204)               # of MHR's model parameters: the build, not the pose
SEEN = [2, 3, 4, 8, 18, 19, 20, 24, 75, 76, 78, 39, 40, 42, 110, 113]   # joints matched to the picture
FEET = [("LeftFoot", "LeftToes"), ("RightFoot", "RightToes")]


def rotmean(q, w=None):
    return Rot.from_quat(q).mean(w)


REACH = 1.5      # metres between the hips of two who hold each other, at the very most: the longest in the captures, arms and body stretched
BETWEEN = 1.5    # seconds from one grip to the next in which they are taken not to have parted
LINK = 15.0      # how hard a grip pulls two bodies together along the line of sight
HAND = ("Hand", "Thumb", "Index", "Middle", "Ring", "Little")
OFF = 0.06       # of a person's height: figures this far off their pictures stand on a mat that is tilted wrong


def smooth_quats(q, cutoff, fps, weight=None):
    """[T, ..., 4] smoothed along T: a smoother with no lag that lets motion under `cutoff` Hz
    through, and turns down frames that stand out from it. weight: [T] or, for each joint, [T, J]."""
    T = len(q)
    if T < 4:
        return q
    shape = q.shape
    q = q.reshape(T, -1, 4).copy()
    for t in range(1, T):
        q[t] *= np.where((q[t] * q[t - 1]).sum(-1, keepdims=True) < 0, -1, 1)
    lam = penalty(cutoff, fps)
    D = sp.diags([1.0, -2.0, 1.0], [0, 1, 2], shape=(T - 2, T))
    P = lam * (D.T @ D)
    weight = np.ones(T) if weight is None else np.maximum(weight, 1e-4)
    # To judge which frames stand out, compare with a much smoother course than the one kept.
    P_slow = penalty(cutoff / 2.5, fps) * (D.T @ D)
    out = np.empty_like(q)
    for j in range(q.shape[1]):
        base = weight if weight.ndim == 1 else weight[:, j]
        w = base.copy()
        for _ in range(4):
            s = spsolve((sp.diags(w) + P_slow).tocsc(), w[:, None] * q[:, j])
            s /= np.linalg.norm(s, axis=1, keepdims=True)
            err = np.degrees(2 * np.arccos(np.clip(np.abs((s * q[:, j]).sum(1)), 0, 1)))
            limit = max(25.0, 4.0 * np.median(err))
            w = base * np.where(err < limit, (1 - (err / limit) ** 2) ** 2, 0) + 1e-4
        s = spsolve((sp.diags(np.maximum(w, 0.02 * base)) + P).tocsc(), np.maximum(w, 0.02 * base)[:, None] * q[:, j])
        out[:, j] = s / np.linalg.norm(s, axis=1, keepdims=True)
    return out.reshape(shape)


def penalty(cutoff, fps):
    """Weight of the second difference for which a smoother halves a motion of `cutoff` Hz."""
    omega = 2 * np.pi * min(cutoff, 0.45 * fps) / fps
    return 1.0 / (2 - 2 * np.cos(omega)) ** 2


def believe(d):
    """One reading for every person and frame (readings.choose), and how much it counts [n, m]: nothing
    where the person is hidden or nothing read there fits the frames around it."""
    n, m = d["have"].shape[:2]
    w, sure = np.zeros((n, m)), np.zeros((n, m, 2), bool)
    out = {k: np.zeros((n, m) + d[k].shape[3:]) for k in ("shape", "params", "cam_t", "kp3d", "kp2d", "roll")}
    picks = readings.each(d["have"], d["fit"], d["kp3d"], d["kp2d"], d["cam_t"], d["R"], float(d["fps"]))
    for p in range(m):
        pick = picks[:, p]
        known = np.nonzero(pick >= 0)[0]
        if len(known) == 0:
            raise SystemExit("nothing read of %s can be believed; look at the .track.jpg" % ("tori", "uke")[p])
        for t in range(n):
            near = t if pick[t] >= 0 else known[np.argmin(np.abs(known - t))]
            for k in out:
                out[k][t, p] = d[k][near, p, pick[near]]
            if pick[t] >= 0:
                w[t, p] = np.clip((d["fit"][t, p, pick[t]] - 0.25) / 0.5, 0.1, 1.0)
        if "hands_params" in d:          # hands.py read this same body's hands: theirs, where they are on their arms
            for t in known:
                if d["hands_read"][t, p] and np.abs(d["hands_of"][t, p] - out["params"][t, p]).max() < 1e-5:
                    for s in (0, 1):
                        if d["hands_ok"][t, p, s]:
                            out["params"][t, p, models.Hands.OWN[s]] = d["hands_params"][t, p, models.Hands.OWN[s]]
                    sure[t, p] = d["hands_ok"][t, p]
    d.update(out)
    d["hands_sure"] = sure
    return w


def turned_back(roll, pos, quat):
    """A body read off a picture turned by `roll` degrees, as it is in the picture itself."""
    t = np.radians(np.asarray(roll, float))
    M = np.tile(np.eye(3), (len(t), 1, 1))
    M[:, 0, 0] = M[:, 1, 1] = np.cos(t)
    M[:, 0, 1], M[:, 1, 0] = np.sin(t), -np.sin(t)
    M = FLIP @ M @ FLIP
    k = quat.shape[1]
    return np.einsum("tij,tkj->tki", M, pos), (Rot.from_matrix(np.repeat(M, k, 0)) * Rot.from_quat(quat.reshape(-1, 4))).as_quat().reshape(-1, k, 4)


def translation(P, uv, f, c):
    """Where the origin of points P [J,3] is in front of a camera that sees them at uv [J,2]."""
    x = (uv - c) / f
    A = np.zeros((2 * len(P), 3))
    A[0::2, 0] = 1; A[0::2, 2] = -x[:, 0]
    A[1::2, 1] = 1; A[1::2, 2] = -x[:, 1]
    b = np.empty(2 * len(P))
    b[0::2] = x[:, 0] * P[:, 2] - P[:, 0]
    b[1::2] = x[:, 1] * P[:, 2] - P[:, 1]
    return np.linalg.lstsq(A, b, rcond=None)[0]


def kneeling(pts, rough):
    """The shins (knee to toes) lying on the mat in one frame, and the points they lie on it with.
    pts [127,3], y down; rough: about up."""
    shins, on = [], []
    deepest = (pts[1:] @ rough).min()     # joint 0 is the model's origin, not in the body
    for hip, knee, toes in ((2, 3, 8), (18, 19, 24)):
        shin = pts[toes] - pts[knee]
        flat = abs(shin @ rough) < 0.42 * np.linalg.norm(shin)
        if flat and (pts[hip] - pts[knee]) @ rough > 0.05 and (pts[[knee, toes]] @ rough).min() - deepest < 0.15:
            shins.append(shin)
            on += [pts[knee], pts[toes]]
    if len(shins) == 2:
        shins.append(on[2] - on[0])
    return shins, on


FILM = 1.25      # so much farther off its picture a clip may come with the tilt of its film as with its own guess
USUAL = 1.80     # m: how tall people are when nobody says; a picture cannot tell, and the body model makes everybody 1.66
TALLER = 0.04    # how much two people's heights are thought to differ, before looking


def level(feet, upright, flat=(), tilt=None, who=None):
    """The up direction and the camera's height over the mat (in the first frame's camera axes, y
    down). `feet` are points that ought to be on the mat, `upright` the directions of people standing,
    `flat` lines that lie along the mat (the shins of people kneeling).
    With `who`, whose foot each is (0 or 1), instead how much taller the second is than they were thought to be next to the first:
    someone taken for too short is thought too near, with the feet too high."""
    flat = np.array(flat).reshape(-1, 3)
    flat = flat / np.linalg.norm(flat, axis=1, keepdims=True)
    lean = np.median(upright, axis=0) if len(upright) else np.array([0, -1.0, 0])
    lean /= np.linalg.norm(lean)

    def up(x):
        return Rot.from_euler("xz", x[:2]).apply([0, -1.0, 0])

    def cost(x):
        n = up(x)
        size = np.exp(0.5 * x[3] * side) if len(x) > 3 else 1.0
        z = ((feet @ n) * size + x[2]) / 0.06 / np.sqrt(len(feet)) * 6
        r = [np.sign(z) * np.sqrt(2 * (np.sqrt(1 + z ** 2) - 1)),       # a foot in the air counts for less
             [np.arccos(np.clip(n @ lean, -1, 1)) / np.radians(6), x[1] / np.radians(4)]]
        if len(x) > 3:
            r.append([x[3] / TALLER] + ([(x[0] - np.radians(tilt)) / 1e-3] if tilt is not None else []))
        if not len(upright):
            # Three weak clues: shins lie along the mat (the body model tilts them by some degrees, all
            # the same way, so many of them are no surer than a few), and people film from about here.
            r += [flat @ n / np.sin(np.radians(12)) / np.sqrt(max(len(flat), 1)), [(x[2] - 1.4) / 0.35]]
        return np.concatenate(r)
    pitch = np.arctan2(-lean[2], -lean[1])
    x0 = [pitch, 0.0, 0.0]
    x0[2] = -np.median(feet @ up(x0))
    if who is not None:
        side = np.where(np.asarray(who) == 1, 1.0, -1.0)
        return float(np.exp(least_squares(cost, x0 + [0.0]).x[3]))
    x = least_squares(cost, x0).x
    if tilt is not None:
        x[0] = np.radians(tilt)
        x[2] = -np.median(feet @ up(x))
    return up(x), x[2]


def standing(people, w):
    """(feet on the mat, the directions of those standing, whose each is, the shins of those kneeling, what they kneel on)."""
    feet, upright, whose, flat, knees = [], [], [], [], []
    for p, q in enumerate(people):
        for t in range(len(w)):
            if w[t, p] < 0.5:
                continue
            pts = q["cam0"][t] + q["t0"][t]
            ankles, neck = pts[[4, 20]].mean(0), pts[110]
            tall = np.linalg.norm(neck - ankles) / np.linalg.norm(q["bp"][110] - q["bp"][[4, 20]].mean(0))
            axis = (neck - ankles) / np.linalg.norm(neck - ankles)
            if tall > 0.9 and -axis[1] > 0.6:
                upright.append(axis)
                foot = pts[[8, 24]]
                feet.append(foot[np.argmax(foot[:, 1])])
                whose.append(p)
            else:
                shins, on = kneeling(pts, np.array([0, -1.0, 0]))
                flat += shins
                knees += on
    return feet, upright, whose, flat, knees


def resize(q, k):
    """Somebody k times as tall, and so k times as far away: the picture is the same."""
    for x in ("pos", "bp", "height", "t0", "cam0"):
        q[x] = q[x] * k


def heights(people, feet, upright, whose, tilt, ratio, real):
    """Makes everybody as tall as told in metres (real), else USUAL on average, and two people as tall as they are next to
    each other: as told of Uke next to Tori (ratio), or as their feet on one mat say. True if that much is known."""
    k = USUAL / np.mean([q["height"] for q in people])
    for q in people:
        resize(q, k)
    if len(people) != 2:
        return False
    feet = np.array(feet) * k
    now = np.array([q["height"] for q in people])
    if real:
        want = np.array(real)
    else:
        if ratio:
            k = ratio * now[0] / now[1]
        elif min(np.bincount(np.array(whose, int), minlength=2)) >= 3:
            k = level(feet, np.array(upright), tilt=tilt, who=whose)
        else:
            return False
        want = now * [1, k]
        want *= USUAL / want.mean()
    for q, k in zip(people, want / now):
        resize(q, k)
    return True


def off_picture(people, feet, flat, Rc, focal, c, w, h, fps):
    """A function of the degrees a camera looks down: how far off their pictures the figures come on a mat tilted so, in heights."""
    obs = np.stack([q["seen"][:, SEEN] for q in people])
    size = np.array([q["height"] for q in people])[:, None] * focal / np.array([q["t0"][:, 2] for q in people]).clip(0.5)

    def off(tilt):
        up, high = level(feet, np.array([]), flat, tilt)
        fwd = np.array([0, 0, 1.0]); fwd -= up * (fwd @ up); fwd /= np.linalg.norm(fwd)
        S = np.stack([np.cross(up, -fwd), up, -fwd])
        cam_R = np.einsum("tij,kj->tik", Rc, S)
        pts = np.stack([q["cam0"] @ S.T for q in people])
        rel, low = pts[:, :, SEEN], pts[:, :, 1:, 1].min(2) - 0.04
        sole = 0.5 * (pts[:, :, [4, 20]] + pts[:, :, [8, 24]]) - [0, 0.06, 0]
        start = np.stack([q["t0"] @ S.T for q in people]) + [0, high, 0]
        X, _ = place(rel, obs, cam_R, focal, c, low, sole, start, w, high, fps, [])
        Q = np.einsum("tij,mtkj->mtki", cam_R, rel + X[:, :, None] - [0, high, 0])
        e = np.linalg.norm(Q[..., :2] / Q[..., 2:].clip(0.3) * focal[None, :, None, None] + c - obs, axis=-1).mean(2) / size
        return float(np.average(e, weights=w.T + 1e-6))
    return off


def best_tilt(off, guess, step=5):
    """Degrees the camera looks down in a clip where nobody stands: the guess, unless the figures, put on a mat
    tilted so, come plainly off their pictures (off_picture). Then the tilt nearest to it that lays them over as well as any does, or nearly.
    (Steeper than that often fits as well: the picture alone cannot tell, so no farther than needed.)"""
    own = off(guess)
    if own < OFF:
        return guess
    tilts = [t for t in np.arange(-10, 46, step) if abs(t - guess) > step / 2]
    errs = [off(t) for t in tilts]
    if min(errs) > 0.5 * own:
        return guess
    return min((abs(t - guess), t) for t, e in zip(tilts, errs) if e < 1.4 * min(errs))[1]


def film_tilt(off, own, film):
    """Degrees the camera looks down: as in the rest of its film, unless the figures come plainly farther off their pictures with that
    than with the clip's own guess. A clip alone is often some degrees wrong, but now and then somebody did tilt the camera."""
    return film if off(film) <= FILM * off(own) else own


def holding(links, T, fps):
    """[T]: the frames between one grip and the next, when that is not long: the two have not let each other go, though no
    hand on an arm says so (a hold round the body, a parry, a hand behind a back)."""
    held = np.zeros(T, bool)
    for (*_, t0, t1) in links:
        held[t0:t1 + 1] = True
    on = np.nonzero(held)[0]
    for a, b in zip(on[:-1], on[1:]):
        if b - a <= BETWEEN * fps:
            held[a:b] = True
    return held


def place(rel, obs, cam_R, focal, c, low, sole, start, w, h, fps, links):
    """Every person's path over the mat [M,T,3], solved at once and linear at each round.
    rel [M,T,J,3]: the seen joints from the hips; obs [M,T,J,2] in pixels; low [M,T]: how far below the
    hips the body's lowest point is; sole [M,T,2,3]: the feet from the hips; links: held hands."""
    M, T = rel.shape[:2]
    var = lambda m, t: 3 * (m * T + t)
    X = start.copy()
    C = np.array([0, h, 0])      # the camera, over the mat
    planted = np.zeros((M, T, 2), bool)
    held = holding(links, T, fps)
    for it in range(8):
        rows, cols, vals, rhs = [], [], [], []
        r = [0]

        def eq(items, b, weight):
            for col, v in items:
                rows.append(r[0]); cols.append(col); vals.append(v * weight)
            rhs.append(b * weight); r[0] += 1
        for m in range(M):
            for t in range(T):
                i = var(m, t)
                R, f = cam_R[t], focal[t]
                # Over their picture. A row of the projection, x - u z = 0, in pixels at this depth.
                Q = (rel[m, t] + X[m, t] - C) @ R.T
                for j in range(rel.shape[2]):
                    z = max(Q[j, 2], 0.5)
                    for a in (0, 1):
                        u = (obs[m, t, j, a] - c[a]) / f
                        g = R[a] - u * R[2]
                        off = g @ (rel[m, t, j] - C)
                        e = (g @ X[m, t] + off) * f / z
                        k = w[t, m] * f / z / 3.0 / np.sqrt(1 + (e / 8.0) ** 2) / np.sqrt(rel.shape[2])
                        eq([(i, g[0]), (i + 1, g[1]), (i + 2, g[2])], -off, k)
                # On the mat, unless the rest says they are clearly over it (a high breakfall).
                e = X[m, t, 1] + low[m, t]
                eq([(i + 1, 1.0)], -low[m, t], 60.0 / (1 + (max(e, 0) / 0.12) ** 2) if it else 60.0)
                # The size they appear at, loosely: what says how far when nothing else does.
                d = start[m, t] - C
                eq([(i + a, d[a] / np.linalg.norm(d)) for a in range(3)], start[m, t] @ d / np.linalg.norm(d), 0.4 * w[t, m])
                if 0 < t < T - 1:
                    for a in range(3):
                        k = fps ** 2 / 8.0   # a push of 8 m/s2 costs as much as being 3 px off the picture
                        eq([(i - 3 + a, 1.0), (i + a, -2.0), (i + 3 + a, 1.0)], 0.0, k)
                if t + 1 < T:
                    for s in (0, 1):
                        if planted[m, t, s] and planted[m, t + 1, s]:
                            for a in (0, 2):
                                eq([(i + 3 + a, 1.0), (i + a, -1.0)], sole[m, t, s, a] - sole[m, t + 1, s, a], 150.0)
        for (ma, mb, pa, pb, t0, t1) in links:
            for t in range(t0, t1 + 1):   # along the line of sight: across it the picture knows better
                d = X[ma, t] + pa[t] - C
                d /= np.linalg.norm(d)
                eq([(var(ma, t) + a, d[a]) for a in range(3)] + [(var(mb, t) + a, -d[a]) for a in range(3)],
                   (pb[t] - pa[t]) @ d, LINK)
        for t in np.nonzero(held)[0]:         # and never further apart than two outstretched arms
            way = X[1, t] - X[0, t]
            far = np.hypot(way[0], way[2])
            if far > REACH:
                d = 0.5 * (X[0, t] + X[1, t]) - C
                d[1] = 0
                d /= np.linalg.norm(d)
                deep = way @ d
                may = np.sqrt(max(REACH ** 2 - (far ** 2 - deep ** 2), 0))
                eq([(var(1, t) + a, d[a]) for a in range(3)] + [(var(0, t) + a, -d[a]) for a in range(3)], np.sign(deep) * may, LINK)
        A = sp.csr_matrix((vals, (rows, cols)), shape=(r[0], 3 * M * T))
        X = spsolve((A.T @ A + 1e-9 * sp.eye(3 * M * T)).tocsc(), A.T @ np.array(rhs)).reshape(M, T, 3)
        if it >= 2:
            at = sole + X[:, :, None]
            speed = np.linalg.norm(np.gradient(at, axis=1)[..., [0, 2]], axis=-1) * fps
            planted = (speed < 0.35) & (at[..., 1] < 0.05)
    return X, planted


def find_links(pos, obs, seen, idx, size, fps):
    """Hands that hold the other's arm: [(whose, of whom, hand, arm, first, last, the point held [T,3])].
    A hand and an arm are together in the picture for a third of a second or more (a single frame between may say otherwise).
    Two that only pass in front of each other are so too, so they must also come within arm's reach in depth at some
    moment of it, or go the same way together. How far apart they are the rest of the time says nothing: that is the depth's own
    error, a metre or two at worst, and what the grip is there to put right.
    seen [T,M]: whether each was seen at all; size [M,T]: how tall each would stand there, in pixels."""
    if len(pos) < 2:
        return []
    T = pos.shape[1]
    out = []
    for a, b in ((0, 1), (1, 0)):
        for ha in ("LeftHand", "RightHand"):
            for hb in ("Left", "Right"):
                hand = obs[a][:, idx[ha]]
                arm = obs[b][:, [idx[hb + x] for x in ("Hand", "LowerArm", "UpperArm")]]
                away, up, to = np.full(T, np.inf), np.zeros(T), np.zeros((T, 3))
                for bone, (x, y) in enumerate((("Hand", "LowerArm"), ("LowerArm", "UpperArm"))):
                    jx, jy = idx[hb + x], idx[hb + y]
                    axis = obs[b][:, jy] - obs[b][:, jx]
                    u = np.clip(((hand - obs[b][:, jx]) * axis).sum(1) / np.maximum((axis ** 2).sum(1), 1e-6), 0, 1)[:, None]
                    far = np.linalg.norm(obs[b][:, jx] + u * axis - hand, axis=1) / size[b]
                    m = far < away
                    away[m], up[m] = far[m], bone + u[m, 0]
                    to[m] = (pos[b][:, jx] + u * (pos[b][:, jy] - pos[b][:, jx]))[m]
                near = (away < 0.085) & (seen[:, [a, b]] > 0).all(1)
                near[1:-1] |= near[:-2] & near[2:] & (away[1:-1] < 0.17)
                gap = np.linalg.norm(pos[a][:, idx[ha]] - to, axis=1)
                t = 0
                while t < T:
                    if near[t]:
                        e = t
                        while e + 1 < T and near[e + 1]:
                            e += 1
                        if e - t + 1 >= fps / 3 and (gap[t:e + 1].min() < 0.7 or together(hand[t:e + 1], arm[t:e + 1], up[t:e + 1], size[b, t:e + 1])):
                            out.append((a, b, ha, hb, t, e, to))
                        t = e
                    t += 1
    return out


def together(hand, arm, up, size):
    """A hand [T,2] and the place it is at on an arm [T,3,2] (wrist, elbow, shoulder; `up`: 0 to 2 along it) go a fifth of a
    body's height or more, and hardly from each other."""
    k = np.median(up)
    i = min(int(k), 1)
    place = arm[:, i] + (k - i) * (arm[:, i + 1] - arm[:, i])
    way = min(np.ptp(x / size[:, None], axis=0).max() for x in (hand, place))
    off = (hand - place) / size[:, None]
    return way > 0.2 and np.linalg.norm(off - np.median(off, 0), axis=1).mean() < 0.1 * way


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture"); ap.add_argument("out")
    ap.add_argument("--name"); ap.add_argument("--source", default="")
    ap.add_argument("--swap", action="store_true", help="the first person is Uke")
    ap.add_argument("--no-hands", action="store_true", help="hands as the body model has them, not as hands.py read them")
    ap.add_argument("--no-reach", action="store_true", help="leave the arms as they fall when the body is laid over its picture")
    ap.add_argument("--no-weapons", action="store_true", help="empty hands, though weapons.py found something in them")
    ap.add_argument("--uke-hakama", action="store_true", help="Uke wears a hakama too")
    ap.add_argument("--tilt", type=float, help="degrees the camera looks down in the first frame, when you know better")
    ap.add_argument("--film-tilt", type=float, help="what it usually is in the film the clip is from: taken unless the picture says otherwise")
    ap.add_argument("--heights", type=float, nargs=2, metavar=("TORI", "UKE"), help="in metres, when you know them")
    ap.add_argument("--uke-height", type=float, help="next to Tori's, 0.95 for a little shorter; else each clip judges for itself")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--smooth", type=float, default=5.0, help="Hz; lower is smoother, 3 for a slow clip, 8 for a fast one")
    ap.add_argument("--phase", action="append", default=[], help='"SECONDS NAME", seconds from the start of the capture')
    a = ap.parse_args()
    d = dict(np.load(a.capture))
    n, m = d["params"].shape[:2]
    fps = float(d["fps"])
    if n < 5:
        raise SystemExit("too short: %d frames" % n)
    order = [1, 0] if a.swap and m == 2 else list(range(m))
    if "have" not in d:
        raise SystemExit("%s is of an older kind; capture it again" % a.capture)
    near = os.path.splitext(a.capture)[0] + ".hands.npz"
    if os.path.exists(near) and not a.no_hands:
        o = np.load(near)
        if o["of"].shape[:2] == d["have"].shape[:2] and np.allclose(o["times"], d["times"]):
            d.update({"hands_" + k: o[k] for k in ("params", "ok", "read", "of")})
    sticks = os.path.splitext(a.capture)[0] + ".weapons.npz"
    for k in ("shape", "params", "cam_t", "kp3d", "kp2d", "box", "detected", "have", "roll", "fit") + (
            ("hands_params", "hands_ok", "hands_read", "hands_of") if "hands_of" in d else ()):
        d[k] = d[k][:, order]
    W, H = d["size"]
    c = np.array([W / 2, H / 2])
    ids = ["tori", "uke1"][:m]
    r = rigmod.Rig()
    B = len(r.names)
    J = np.array([rigmod.MHR[b] for b in r.names])
    mhr = models.Mhr()
    w = believe(d)
    for p in range(m):
        gaps = [g for g in np.split(np.nonzero(w[:, p] == 0)[0], np.nonzero(np.diff(np.nonzero(w[:, p] == 0)[0]) > 1)[0] + 1) if len(g)]
        if gaps:
            print("%s is hidden, and moves on through it: %s s" % (ids[p], ", ".join("%.2f-%.2f" % (g[0] / fps, g[-1] / fps) for g in gaps)))

    rest_p, rest_q = (x[0] for x in mhr(np.zeros(45), np.zeros(204)))
    people = []
    for p in range(m):
        good = w[:, p] >= np.median(w[:, p])
        shape = np.median(d["shape"][good, p], 0)
        build = np.median(d["params"][good, p][:, SCALES], 0)
        params = d["params"][:, p].copy()
        raw_p, _ = turned_back(d["roll"][:, p], *mhr(d["shape"][:, p], params))
        params[:, SCALES] = build
        pos, quat = turned_back(d["roll"][:, p], *mhr(shape, params))
        still = np.zeros(204); still[SCALES] = build
        bp, bq, bv = (x[0] for x in mhr(shape, still, vertices=True))
        height = bv[:, 1].max() - bv[:, 1].min()
        # What the frame saw: its own joints, over the picture.
        cam = raw_p @ FLIP + d["cam_t"][:, p][:, None]
        seen = cam[..., :2] / cam[..., 2:] * d["focal"][:, None, None] + c
        people.append({"pos": pos, "quat": quat, "bp": bp, "height": height, "seen": seen})

    # Up and the mat.
    Rc = d["R"]
    for q in people:
        cam = q["pos"] @ FLIP
        t0 = np.array([translation(cam[t][SEEN], q["seen"][t][SEEN], d["focal"][t], c) for t in range(n)])
        q["t0"] = np.einsum("tji,tj->ti", Rc, t0)                      # hips frame origin, first camera's axes
        q["cam0"] = np.einsum("tji,tkj->tki", Rc, cam)
    feet, upright, whose, flat, knees = standing(people, w)
    if heights(people, feet, upright, whose, a.tilt, a.uke_height, a.heights):
        print("Uke is %.2f as tall as Tori" % (people[1]["height"] / people[0]["height"]))
    feet, upright, whose, flat, knees = standing(people, w)
    if len(upright) < 5 and len(flat) >= 5:
        print("nobody stands in this clip: the mat's tilt is a guess, from the shins of those kneeling (--tilt)")
        feet, upright = knees, []
    elif len(feet) < 5:
        print("nobody stands in this clip: the camera is taken to be level")
        feet = [q["cam0"][t][1:][np.argmax(q["cam0"][t][1:, 1])] + q["t0"][t] for q in people for t in range(n)]
    up, h = level(np.array(feet), np.array(upright), flat, a.tilt)
    own = tilt = float(np.degrees(np.arctan2(-up[2], -up[1])))
    if a.tilt is None:
        off = off_picture(people, np.array(feet), flat, Rc, d["focal"], c, w, h, fps)
        if not len(upright):
            tilt = best_tilt(off, own)
            if tilt != own:
                print("with the mat tilted %.0f deg they come off their pictures: %.0f deg" % (own, tilt))
        if a.film_tilt is not None:
            tilt = film_tilt(off, tilt, a.film_tilt)
            if tilt != a.film_tilt:
                print("the camera looks %.0f deg down here, not %.0f as in the rest of the film" % (tilt, a.film_tilt))
        if tilt != own:
            up, h = level(np.array(feet), np.array(upright), flat, tilt)
    fwd = np.array([0, 0, 1.0]); fwd -= up * (fwd @ up); fwd /= np.linalg.norm(fwd)
    # World axes: y up, the camera looking along -z, x to its right: rows are the world's axes seen
    # from the first camera.
    S = np.stack([np.cross(up, -fwd), up, -fwd])
    cam_R = np.einsum("tij,kj->tik", Rc, S)                         # world -> camera of frame t

    # Kamae's skeleton with their proportions, turned as they turned.
    for p, q in enumerate(people):
        s = q["height"] / r.height
        turn = np.einsum("ij,tjk,kl->til", S, np.transpose(Rc, (0, 2, 1)), FLIP)   # MHR axes -> world
        D = np.einsum("tij,tkjl->tkil", turn, (Rot.from_quat(q["quat"].reshape(-1, 4)) *
                      Rot.from_quat(np.tile(rest_q, (n, 1))).inv()).as_matrix().reshape(n, 127, 3, 3))
        wpos = np.einsum("tij,tkj->tki", turn, q["pos"])
        follow = J.copy()
        for side, twist in (("Left", 103), ("Right", 67)):   # half-way along the forearm: half the wrist's twist
            follow[r.index[side + "LowerArm"]] = twist
        G = np.zeros((n, B, 3, 3))
        for b, name in enumerate(r.names):
            G[:, b] = D[:, follow[b]] @ align(r, rest_p, name) @ Rot.from_quat(r.rest_rot[b]).as_matrix()
        offsets = r.offset * s
        hip_mid = wpos[:, [2, 18]].mean(1)
        # Lengths of the limbs and where the shoulders and neck sit, as this person has them.
        k_hip = 0.5 * (r.rest_pos[r.index["LeftUpperLeg"]] + r.rest_pos[r.index["RightUpperLeg"]])
        in_hips = Rot.from_quat(r.rest_rot[0]).inv().apply(k_hip - r.rest_pos[0]) * s
        root = hip_mid - np.einsum("tij,j->ti", G[:, 0], in_hips)
        P = np.zeros((n, B, 3)); P[:, 0] = root
        for b in range(1, B):
            pa = r.parent[b]
            name = r.names[b]
            if name in ("Neck", "LeftUpperArm", "RightUpperArm"):
                target = wpos[:, J[b]] - P[:, pa]
                offsets[b] = np.average(np.einsum("tji,tj->ti", G[:, pa], target), axis=0, weights=w[:, p] + 1e-3)
            elif r.names[pa] in rigmod.AIM and rigmod.AIM[r.names[pa]] == name:
                bones = np.linalg.norm(q["bp"][J[b]] - q["bp"][J[pa]])
                want = wpos[:, J[b]] - P[:, pa]
                have = np.einsum("tij,j->ti", G[:, pa], r.offset[b] / np.linalg.norm(r.offset[b]))
                G[:, pa] = swing(have, want) @ G[:, pa]
                offsets[b] = r.offset[b] / np.linalg.norm(r.offset[b]) * bones
            P[:, b] = P[:, pa] + np.einsum("tij,j->ti", G[:, pa], offsets[b])
        local = np.zeros((n, B, 4))
        for b, pa in enumerate(r.parent):
            M = G[:, b] if pa < 0 else np.transpose(G[:, pa], (0, 2, 1)) @ G[:, b]
            local[:, b] = Rot.from_matrix(M).as_quat()
        each = np.repeat(w[:, p, None], B, 1)
        for b, name in enumerate(r.names):        # a hand really seen counts for more than one only likely
            if any(k in name for k in HAND):
                each[:, b] *= np.where(d["hands_sure"][:, p, int(name.startswith("Right"))], 1.0, 0.1)
        q["local"] = smooth_quats(local, a.smooth, fps, each)
        q["offsets"], q["scale"] = offsets, s
        q["G"], q["P"] = r.fk(q["local"], offsets, np.zeros((n, 3)))
        skin = r.skinned(q["G"], q["P"], s)
        q["low"] = skin[..., 1].min(1)
        q["start"] = np.einsum("ij,tj->ti", S, q["t0"]) + root + [0, h, 0]

    hands = {b: i for i, b in enumerate(r.names)}
    seen_b = [b for b in range(B) if J[b] in SEEN]
    rel = np.stack([q["P"][:, seen_b] for q in people])
    obs = np.stack([q["seen"][:, J[seen_b]] for q in people])
    low = np.stack([q["low"] for q in people])
    sole = np.stack([np.stack([0.5 * (q["P"][:, hands[x]] + q["P"][:, hands[y]]) for x, y in FEET], 1) for q in people])
    # A foot's own height over the mat when it stands on it.
    rest_sole = 0.5 * (r.rest_pos[hands["LeftFoot"]][1] + r.rest_pos[hands["LeftToes"]][1])
    sole[..., 1] -= np.array([q["scale"] for q in people])[:, None, None] * rest_sole
    start = np.stack([q["start"] for q in people])
    X, planted = place(rel, obs, cam_R, d["focal"], c, low, sole, start, w, h, fps, [])
    allobs = [q["seen"][:, J] for q in people]
    C = np.array([0, h, 0])
    said = []
    for _ in range(2):                     # a grip that puts one depth right can bring out another
        size = np.stack([q["height"] * d["focal"] / np.linalg.norm(X[i] - C, axis=1) for i, q in enumerate(people)])
        links, said = [], []
        for (pa, pb, ha, hb, t0, t1, at) in find_links(np.stack([q["P"] + X[i][:, None] for i, q in enumerate(people)]), allobs, w, hands, size, fps):
            links.append((pa, pb, people[pa]["P"][:, hands[ha]], at - X[pb], t0, t1))
            said.append("%s's %s on %s's %s arm, %.2f-%.2f s" % (ids[pa], ha, ids[pb], hb.lower(), t0 / fps, t1 / fps))
        if not links:
            break
        X, planted = place(rel, obs, cam_R, d["focal"], c, low, sole, start, w, h, fps, links)
    for line in said:
        print(line)

    if not a.no_reach:
        for p, q in enumerate(people):
            for side in ("Left", "Right"):
                reach(r, q, X[p], side, allobs[p], cam_R, d["focal"], c, h, w[:, p], fps, a.smooth)
            q["G"], q["P"] = r.fk(q["local"], q["offsets"], np.zeros((n, 3)))
    held = []
    if os.path.exists(sticks) and not a.no_weapons:
        o = np.load(sticks)
        for p, q in enumerate(people):
            kind = str(o["kind"][order[p]]) if len(o["times"]) == n else ""
            if kind:
                butt, axes, off = held_by.take(r, q, X[p], kind, o["line"][:, order[p]], o["sure"][:, order[p]], allobs[p], bend, cam_R, d["focal"], c, h, w[:, p], fps)
                held.append((kind, p, butt, axes))
                for k, side in enumerate(("left", "right")):
                    if off[:, k].any():
                        print("%s's %s hand is off the %s for %.2f s" % (ids[p], side, kind, off[:, k].sum() / fps))
    write(a, d, r, people, ids, X, cam_R, h, fps, W, H, c, seen_b, obs, w, held)


def smooth_points(x, cutoff, fps, weight):
    """[T,3] smoothed as smooth_quats does turnings."""
    if len(x) < 4:
        return x
    D = sp.diags([1.0, -2.0, 1.0], [0, 1, 2], shape=(len(x) - 2, len(x)))
    out, k = x, np.ones(len(x))
    for _ in range(4):
        v = np.maximum(weight * k, 1e-4)
        out = spsolve((sp.diags(v) + penalty(cutoff, fps) * (D.T @ D)).tocsc(), v[:, None] * x)
        err = np.linalg.norm(out - x, axis=1)
        k = 1 / (1 + (err / max(0.04, 2 * np.median(err))) ** 2)
    return out


def reach(r, q, X, side, obs, cam_R, focal, c, h, w, fps, cutoff):
    """The arm moved so that the wrist is where the picture has it. A whole body laid over its picture is right on the
    whole, and that leaves the hands, at the end of the chain, up to a hand's length off. The shoulder stays, the elbow bends in the
    plane it did, the hand keeps the way it was turned, and how far away it is changes as little as it can."""
    ua, fa, ha = (r.index[side + x] for x in ("UpperArm", "LowerArm", "Hand"))
    C = np.array([0, h, 0])
    P = q["P"] + X[:, None]
    S, E, W = P[:, ua], P[:, fa], P[:, ha]

    def over(p, j):
        """The point nearest p that lies over joint j in the picture."""
        ray = np.einsum("tji,tj->ti", cam_R, np.c_[(obs[:, j] - c) / focal[:, None], np.ones(len(p))])
        ray /= np.linalg.norm(ray, axis=1, keepdims=True)
        return C + ray * ((p - C) * ray).sum(1, keepdims=True), ray
    T, ray = over(W, ha)
    l1, l2 = np.linalg.norm(q["offsets"][fa]), np.linalg.norm(q["offsets"][ha])
    # Out of reach there: along the line of sight towards the shoulder, no farther than needed.
    long = 0.998 * (l1 + l2)
    foot = C + ray * ((S - C) * ray).sum(1, keepdims=True)
    gap = np.linalg.norm(S - foot, axis=1)
    half = np.sqrt(np.maximum(long ** 2 - gap ** 2, 0))
    along = ((T - foot) * ray).sum(1)
    T = foot + ray * np.clip(along, -half, half)[:, None]
    W = W + smooth_points(T - W, cutoff, fps, w)
    elbow = E + smooth_points(over(E, fa)[0] - E, cutoff, fps, w)
    bend(r, q, X, side, W, elbow)


def bend(r, q, X, side, W, elbow=None):
    """The arm with its wrist at W [T, 3] (or as near as it reaches), the elbow on the side of `elbow`, or where it was. The shoulder and
    the way the hand is turned stay. q["local"] only: q["G"] and q["P"] are as they were."""
    ua, fa, ha = (r.index[side + x] for x in ("UpperArm", "LowerArm", "Hand"))
    P = q["P"] + X[:, None]
    S, E = P[:, ua], P[:, fa]
    l1, l2 = np.linalg.norm(q["offsets"][fa]), np.linalg.norm(q["offsets"][ha])
    long = 0.998 * (l1 + l2)
    elbow = E if elbow is None else elbow
    d = W - S
    n = np.linalg.norm(d, axis=1)
    n2 = np.clip(n, abs(l1 - l2) + 0.02, long)
    d = d / np.maximum(n, 1e-6)[:, None]
    out = elbow - S
    out -= (out * d).sum(1, keepdims=True) * d
    old = E - S
    old -= (old * d).sum(1, keepdims=True) * d
    out = np.where(np.linalg.norm(out, axis=1, keepdims=True) > 0.03, out, old + 1e-6)
    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)
    x = (l1 ** 2 - l2 ** 2 + n2 ** 2) / (2 * n2)
    joint = S + d * x[:, None] + out * np.sqrt(np.maximum(l1 ** 2 - x ** 2, 0))[:, None]
    wrist = S + d * n2[:, None]
    G = q["G"]
    G1 = swing(E - S, joint - S) @ G[:, ua]
    G2 = swing(P[:, ha] - E, wrist - joint) @ G[:, fa]
    turned = lambda parent, child: Rot.from_matrix(np.transpose(parent, (0, 2, 1)) @ child).as_quat()
    q["local"][:, ua] = turned(G[:, r.parent[ua]], G1)
    q["local"][:, fa] = turned(G1, G2)
    q["local"][:, ha] = turned(G2, G[:, ha])


def swing(have, want):
    """The smallest turns taking directions `have` to `want` [T,3]."""
    x = have / np.linalg.norm(have, axis=1, keepdims=True)
    y = want / np.maximum(np.linalg.norm(want, axis=1, keepdims=True), 1e-9)
    ax = np.cross(x, y)
    s = np.linalg.norm(ax, axis=1)
    ang = np.arctan2(s, (x * y).sum(1))
    return Rot.from_rotvec(ax / np.maximum(s, 1e-9)[:, None] * ang[:, None]).as_matrix()


_align = {}


def align(r, rest_p, name):
    """The turn from Kamae's rest pose to MHR's for one bone: both stand in an A-pose, but not
    quite the same one."""
    if name in _align:
        return _align[name]
    i = r.index[name]
    out = np.eye(3)

    def frame(p, a, b):
        x = p[a] - p[0]; y = p[b] - p[0]
        x /= np.linalg.norm(x)
        z = np.cross(x, y); z /= np.linalg.norm(z)
        return np.stack([x, np.cross(z, x), z], 1)
    limb = any(k in name for k in ("Arm", "Leg", "Shoulder"))
    finger = any(name.endswith(k) for k in ("Proximal", "Intermediate", "Distal", "Metacarpal"))
    if name.endswith("Hand"):
        side = name[:-4]
        ks = [i] + [r.index[side + f + "Proximal"] for f in ("Middle", "Index")]
        js = [rigmod.MHR[r.names[k]] for k in ks]
        out = frame(rest_p[js], 1, 2) @ frame(r.rest_pos[ks], 1, 2).T
    elif limb or finger:
        child = [k for k, p in enumerate(r.parent) if p == i]
        if child:
            have, want = r.rest_pos[child[0]] - r.rest_pos[i], rest_p[rigmod.MHR[r.names[child[0]]]] - rest_p[rigmod.MHR[name]]
        else:   # a fingertip: MHR has a joint at its end, Kamae's bone points along its own y
            j = rigmod.MHR[name]
            have, want = Rot.from_quat(r.rest_rot[i]).apply([0, 1, 0]), rest_p[j + 1] - rest_p[j]
        out = swing(have[None], want[None])[0]
    _align[name] = out
    return out


def write(a, d, r, people, ids, X, cam_R, h, fps, W, H, c, seen_b, obs, w, held=()):
    n, m, B = len(X[0]), len(people), len(r.names)
    t_in = np.arange(n) / fps
    duration = float(t_in[-1])
    N = int(np.floor(duration * a.fps)) + 1
    t_out = np.arange(N) / a.fps
    centre = np.median(X.reshape(-1, 3), 0) * [1, 0, 1]

    def quats(q):   # through every frame, evenly: a cubic on the quaternions, which are close together
        q = q.copy()
        for t in range(1, len(q)):
            q[t] *= np.where((q[t] * q[t - 1]).sum(-1, keepdims=True) < 0, -1, 1)
        o = CubicSpline(t_in, q)(t_out)
        return o / np.linalg.norm(o, axis=-1, keepdims=True)
    figures, report, lifts = [], {}, []
    data = [np.array([a.fps, N, m, B], np.float32)]
    per = []
    for p, q in enumerate(people):
        L = quats(q["local"])
        root = CubicSpline(t_in, X[p] - centre)(t_out)
        G, P = r.fk(L, q["offsets"], root)
        low = r.skinned(G, P, q["scale"])[..., 1].min(1)
        # The last of the mat's give: nothing goes under it, and it is lifted smoothly.
        lift = np.maximum(0, -low)
        if lift.max() > 0:
            k = max(1, int(0.12 * a.fps))
            wide = np.array([lift[max(0, i - k):i + k + 1].max() for i in range(N)])
            lift = np.convolve(np.pad(wide, k, "edge"), np.ones(2 * k + 1) / (2 * k + 1), "valid")
            root[:, 1] += lift
            P[..., 1] += lift[:, None]
        lifts.append(lift)
        # Over its own picture: how far each joint is from where the frame saw it.
        at = np.einsum("tij,tkj->tki", cam_R, q["P"][:, seen_b] + X[p][:, None] - [0, h, 0])
        uv = at[..., :2] / at[..., 2:] * d["focal"][:, None, None] + c
        tall = np.median(at[..., 2]) and d["focal"][:, None] * r.height * q["scale"] / at[:, 0, 2][:, None]
        off = np.linalg.norm(uv - obs[p], axis=2) / tall
        q["uv_err"] = off
        report[ids[p]] = {"height_m": round(float(q["height"]), 3),
                          "overlay_error_pct_of_height": round(float(100 * np.median(off[w[:, p] > 0])), 2),
                          "overlay_error_worst_frame_pct": round(float(100 * np.median(off, 1).max()), 2),
                          "under_mat_before_lift_cm": round(float(100 * max(0, -low.min())), 1),
                          "frames_guessed": int((w[:, p] == 0).sum()),
                          "hands_seen": [int(x) for x in d["hands_sure"][:, p].sum(0)]}
        ground = root * [1, 0, 1]
        hips = (root - ground) / q["scale"]
        per.append(np.concatenate([ground, np.tile([0, 0, 0, 1.0], (N, 1)), L.reshape(N, -1), hips], 1))
        off_local = q["offsets"] / q["scale"]
        figures.append({"scale": round(float(q["scale"]), 4), "hakama": p == 0 or a.uke_hakama,
                        "offsets": {b: np.round(off_local[i], 5).tolist() for i, b in enumerate(r.names) if i > 0}})
    data.append(np.stack(per, 1).reshape(-1))
    cam = np.array([Rot.from_matrix(R.T @ FLIP).as_quat() for R in cam_R])   # looks along its own -z, as viewers do
    cq = quats(cam[:, None])[:, 0]
    cf = np.interp(t_out, t_in, d["focal"])
    phases = []
    for x in a.phase or ["0 Start"]:
        t, _, label = x.strip().partition(" ")
        phases.append({"pose": label.strip() or "Phase", "t": float(t)})
    weapons = []
    for k, (kind, p, butt, axes) in enumerate(held):
        # Through the hands between the frames too: in the holder's front hand, which moves as it does.
        hand = r.index["RightHand"]
        Gh, Ph = people[p]["G"][:, hand], people[p]["P"][:, hand] + X[p]
        inv = np.swapaxes(Gh, 1, 2)
        turn = Rot.from_matrix(inv @ axes).as_quat()
        off = np.einsum("tij,tj->ti", inv, butt - Ph)
        q = people[p]
        G, P = r.fk(quats(q["local"]), q["offsets"], CubicSpline(t_in, X[p] - centre)(t_out))
        R = G[:, hand] @ Rot.from_quat(quats(turn[:, None])[:, 0]).as_matrix()
        at = P[:, hand] + np.einsum("tij,tj->ti", G[:, hand], np.stack([np.interp(t_out, t_in, v) for v in off.T], 1))
        at[:, 1] += lifts[p]
        weapons.append({"id": kind + str(k + 1), "type": kind, "length": held_by.HOLDS[kind]["length"], "holder": ids[p],
                        "data": base64.b64encode(np.concatenate([at, Rot.from_matrix(R).as_quat()], 1).astype("<f4").tobytes()).decode()})
    name = a.name or os.path.splitext(os.path.basename(a.out))[0].replace("_", " ").capitalize()
    out = {"format": 1, "kind": "capture", "name": name, "source": a.source,
           "clip": {"file": str(d["clip"]), "start": round(float(d["times"][0]), 3), "size": [int(W), int(H)]},
           "fps": a.fps, "frames": N, "duration": round((N - 1) / a.fps, 4), "characters": ids, "figures": figures,
           "bones": r.names, "moving": ["Hips"], "phases": sorted(phases, key=lambda x: x["t"]),
           "camera": {"position": np.round(-centre + [0, h, 0], 4).tolist(), "rotation": np.round(cq, 5).tolist(),
                      "focal": np.round(cf, 1).tolist(), "focal_from": str(d["focal_from"])},
           **({"weapons": weapons} if weapons else {}),
           "quality": {**report, "camera_residual_px": round(float(np.nanmedian(d["residual_px"])), 2)},
           "data": base64.b64encode(np.concatenate(data).astype("<f4").tobytes()).decode()}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(json.dumps(out["quality"], indent=1))
    print("camera %.2f m over the mat, looking %.0f deg down; %s: %d frames, %d KB" % (
        h, np.degrees(np.arcsin(-(cam_R[0].T @ [0, 0, 1])[1])), a.out, N, os.path.getsize(a.out) // 1024))


if __name__ == "__main__":
    main()
