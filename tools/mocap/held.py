"""A weapon in two hands, part of solve.py: from the line a stick makes in the picture (weapons.py) and where the hands
seem to be, the stick in space, of its own length, moving as one thing; then the hands closed on it as the tool's figure
holds it (data/weapon_holds.json), and the arms following. Hands stay on it unless the film plainly shows one away.

A weapon's own axes are the tool's (src/weapons/Weapon.gd): y from the butt to the tip, the edge to -z, origin at the butt."""
import json
import os

import numpy as np
import scipy.sparse as sp
from scipy.optimize import least_squares
from scipy.sparse.linalg import spsolve
from scipy.spatial.transform import Rotation as Rot

import rig as rigmod

HOLDS = json.load(open(os.path.join(rigmod.ROOT, "data", "weapon_holds.json")))
SIDES = ("Left", "Right")


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def even(x, seconds, fps):
    """[T, ...] averaged over about `seconds`."""
    k = np.arange(-int(np.ceil(2 * seconds * fps)), int(np.ceil(2 * seconds * fps)) + 1)
    g = np.exp(-0.5 * (k / (seconds * fps)) ** 2)
    y = np.pad(x.reshape(len(x), -1), ((len(k) // 2,) * 2, (0, 0)), mode="edge")
    return np.stack([np.convolve(c, g / g.sum(), "valid") for c in y.T], 1).reshape(x.shape)


def project(P, cam_R, C, focal, c):
    q = np.einsum("tij,tj->ti", cam_R, P - C)
    return q[:, :2] / np.maximum(q[:, 2:], 0.1) * focal[:, None] + c, q[:, 2]


def which_way(line, sure, palms, length, usual, across, cam_R, focal, depth, fps, jo=False):
    """A first guess at the direction [T, 3]: a stick seen shorter than it is points to the camera or away from it, and
    which of the two the hands say, how one is usually held, and the frames around."""
    n = len(line)
    hands = unit(palms[:, 1] - palms[:, 0]) if jo else unit(unit(palms[:, 1] - palms[:, 0]) + usual)
    options = np.zeros((n, 3, 3))
    for t in range(n):
        v = line[t, 1] - line[t, 0]
        long = np.linalg.norm(v)
        flat = np.clip(long / focal[t] * depth[t] / length, 0.05, 1)
        for k, s in enumerate((1, -1)):
            u = np.r_[v / max(long, 1e-6) * flat, s * np.sqrt(1 - flat ** 2)] if sure[t] > 0 else cam_R[t] @ hands[t]
            options[t, k] = cam_R[t].T @ u
            if jo and sure[t] == 0:
                options[t, k] = s * hands[t]                               # either end may be the one to the right hand
        options[t, 2] = hands[t]
    like = np.stack([np.einsum("ti,ti->t", options[:, k], hands) for k in range(3)], 1)
    own = (1 - (np.abs(like) if jo else like)) * 0.6
    own += (0 if jo else 0.4) * np.stack([(np.einsum("ti,ti->t", options[:, k], across) / 0.35) ** 2 for k in range(3)], 1)
    own[:, 2] += 0.3 + 2.0 * sure
    cost, back = own[0], []
    for t in range(1, n):
        turn = np.arccos(np.clip(options[t - 1] @ options[t].T, -1, 1))
        x = cost[:, None] + np.minimum(turn / (18 / fps), 3) ** 2 * 0.5
        back.append(x.argmin(0)); cost = x.min(0) + own[t]
    k = int(cost.argmin()); out = np.zeros((n, 3))
    for t in range(n - 1, -1, -1):
        out[t] = options[t, k]
        if t:
            k = back[t - 1][k]
    return out


def stick(kind, line, sure, palms, shoulders, arm, usual, across, trust, cam_R, C, focal, c, fps):
    """The weapon's butt [T, 3], direction [T, 3] and how far from the butt each hand has it [T, 2]. A bokken is held where it always
    is; along a jo the hands slide, and either may be the nearer to an end. palms [T, 2, 3]: where the left and the right hand seem to hold it."""
    n, H = len(line), HOLDS[kind]
    L, at = H["length"], np.array([H["hands"][s]["t"] * H["length"] for s in SIDES])
    jo = kind == "jo"
    front = palms.mean(1) if jo else palms[:, 1]
    depth = np.einsum("tij,tj->ti", cam_R, front - C)[:, 2]
    u0 = which_way(line, sure, palms, L if jo else L - at[1], usual, across, cam_R, focal, depth, fps, jo)
    m0 = np.full(n, at.mean())
    if jo:                                                            # where between its two ends in the picture the hands are
        mid = project(palms.mean(1), cam_R, C, focal, c)[0]
        v = line[:, 1] - line[:, 0]
        part = ((mid - line[:, 0]) * v).sum(1) / np.maximum((v ** 2).sum(1), 1)
        ok = np.nonzero(sure > 0.3)[0]
        m0 = np.interp(np.arange(n), ok, np.clip(part[ok], 0.1, 0.9)) * L if len(ok) else np.full(n, L / 2)
    apart = ((palms - palms.mean(1, keepdims=True)) * u0[:, None]).sum(2) if jo else np.tile(at - at.mean(), (n, 1))
    x0 = np.concatenate([palms.mean(1) - u0 * m0[:, None], u0, np.clip(m0[:, None] + apart, 0.05, L - 0.05)], 1)
    N = 8 if jo else 6
    x0 = x0[:, :N]
    px = focal / depth                                               # pixels a metre
    d = np.where((sure > 0)[:, None], line[:, 1] - line[:, 0], [1.0, 0.0])
    long = np.linalg.norm(d, axis=1)
    d = d / np.maximum(long, 1e-6)[:, None]
    normal = np.stack([-d[:, 1], d[:, 0]], 1)
    toward = np.einsum("tji,j->ti", cam_R, [0, 0, 1.0])               # the way the camera looks, in the world
    see = np.sqrt(sure)
    sigma = np.array([2.5, 1.2]) * (12.5 / fps) ** 2 * 0.12              # metres off going straight on, tip and butt
    soft = lambda e, s: np.sign(e) * np.sqrt(2 * (np.sqrt(1 + (e / s) ** 2) - 1))

    def res(x):
        x = x.reshape(n, N)
        butt, u = x[:, :3], unit(x[:, 3:6])
        on = x[:, 6:] if jo else np.tile(at, (n, 1))
        tip = butt + u * L
        r = [np.linalg.norm(x[:, 3:6], axis=1) - 1]
        a, _ = project(butt + u * (0 if jo else at[1] + 0.08), cam_R, C, focal, c)
        b, _ = project(tip, cam_R, C, focal, c)
        for q, s in ((a, 0.02), (b, 0.02)):                              # on the line that was seen
            r.append(see * soft(((q - line[:, 1]) * normal).sum(1) / px, s))
        over = ((b - line[:, 1]) * d).sum(1) / px                         # and ending where it ended, or, blurred, beyond
        r.append(see * soft(np.where(over < 0, over, 0.35 * over), 0.05))
        if jo:                                                            # it has another end, and is no longer than it is
            over = ((line[:, 0] - a) * d).sum(1) / px
            r.append(see * soft(np.where(over < 0, over, 0.35 * over), 0.05))
            r += list(np.maximum(0.04 - on, 0).T / 0.02) + list(np.maximum(on - L + 0.04, 0).T / 0.02)
            r.append(np.maximum(0.10 - np.abs(on[:, 1] - on[:, 0]), 0) / 0.03)       # two hands do not have it in the same place
            for v in (on[2:] - 2 * on[1:-1] + on[:-2]).T / (1.2 * (12.5 / fps) ** 2 * 0.12):
                r.append(np.r_[0, v, 0])
        for k in range(2):
            e = butt + u * on[:, k:k + 1] - palms[:, k]
            z = (e * toward).sum(1)
            r.append(0.6 * trust * soft(z, 0.12))
            for v in (e - z[:, None] * toward).T:
                r.append(trust * soft(v, 0.05))
            r.append(np.maximum(np.linalg.norm(butt + u * on[:, k:k + 1] - shoulders[:, k], axis=1) - arm[k], 0) / 0.02)
        if not jo:
            r.append(0.5 * soft((u * across).sum(1), 0.25))               # held before the middle of the body
            for v in (u - usual).T:
                r.append((1 - see) * soft(v, 0.6))
        for q, s in ((tip, sigma[0]), (butt, sigma[1])):
            a2 = (q[2:] - 2 * q[1:-1] + q[:-2]) / s
            r += [np.r_[0, v, 0] for v in a2.T]
        return np.stack(r, 1).ravel()
    m = len(res(x0)) // n
    S = sp.lil_matrix((n * m, n * N), dtype=int)
    for t in range(n):
        S[t * m:(t + 1) * m, max(0, t - 1) * N:min(n, t + 2) * N] = 1
    x = least_squares(res, x0.ravel(), jac_sparsity=S, method="trf", max_nfev=80).x.reshape(n, N)
    return x[:, :3], unit(x[:, 3:6]), x[:, 6:] if jo else np.tile(at, (n, 1))


def habit(palms, shoulders, chest, head, fps):
    """How a weapon is held in two hands when nothing says otherwise: the direction [T, 3], out before the one who holds it and
    rising, or, the hands over the head, back over it; and the line across the shoulders [T, 3], which it does not lean along."""
    across = unit(even(unit((shoulders[:, 1] - shoulders[:, 0]) * [1, 0, 1]), 0.1, fps))
    ahead = np.cross(across, [0, 1.0, 0])                                 # the right shoulder at the right: this is forward
    ahead = -ahead if np.median(((palms.mean(1) - chest) * ahead).sum(1)) < 0 else ahead
    high = np.clip((palms.mean(1)[:, 1] - head[:, 1] + 0.10) / 0.20, 0, 1)[:, None]
    return unit((1 - high) * (ahead + [0, 0.45, 0]) + high * (-0.7 * ahead + [0, 0.7, 0])), across


def frame(butt, u, chest, fps):
    """The weapon's axes [T, 3, 3]: the back of the blade to the chest of the one who holds it, as it is in a cut."""
    z = chest - butt
    z = z - (z * u).sum(1, keepdims=True) * u
    z = even(z, 0.08, fps)
    z = unit(z - (z * u).sum(1, keepdims=True) * u)
    return np.stack([np.cross(u, z), u, z], 2)


def carried(u):
    """Axes [T, 3, 3] for a round weapon: none of its sides is another, so it turns about itself no more than it has to."""
    z = np.zeros_like(u)
    z[0] = np.cross(u[0], np.eye(3)[np.abs(u[0]).argmin()])
    for t in range(1, len(u)):
        z[t] = z[t - 1]
        z[t] -= z[t] @ u[t] * u[t]
        z[t] /= np.linalg.norm(z[t])
    z = unit(z)
    return np.stack([np.cross(u, z), u, z], 2)


def grips(kind, side, W, butt, place, G, elbow, scale, fps):
    """How the hand lies on the shaft: (its rotation [T, 3, 3], the wrist [T, 3]): from the side of the hilt, the thumb to the tip, the hilt
    slanting over the palm; about that, turned as leaves the wrist fairly straight, and never at a jump."""
    h = HOLDS[kind]["hands"][side]
    B = np.array(h["basis"]).T
    seat = np.array(h["seat"]) * scale
    at = butt + W[:, :, 1] * place[:, None]
    if kind == "jo":
        return round_grips(h, W, at, B, seat, G, elbow, fps)
    # The tool's own hold (`roll`, 45) has the palms more on top, where these arms would have to bend the wrist by 60 degrees and more.
    way = np.sign(h["roll"])                                          # the left hand is the right one mirrored
    side_on = way * 100.0
    rolls, skews = np.arange(-60, 61, 10.0), -way * np.arange(-10, 46, 10.0)
    cost, n = np.zeros((len(W), len(rolls), len(skews))), len(W)

    def hand(roll, skew):       # weapon in the hand: B turned about its own y, then about the z that gives; the hand is its inverse
        E = Rot.from_euler("y", side_on + roll[:, None], degrees=True).as_matrix() @ Rot.from_euler("z", skew[:, None], degrees=True).as_matrix()
        return W @ np.swapaxes(np.einsum("ij,...jk->...ik", B, E), -1, -2)
    for i, a in enumerate(rolls):
        for j, b in enumerate(skews):
            R = hand(np.full(n, a), np.full(n, b))
            wrist = at - np.einsum("tij,j->ti", R, seat)
            bent = np.degrees(np.arccos(np.clip((unit(wrist - elbow) * R[:, :, 1]).sum(1), -1, 1)))
            off = np.degrees(Rot.from_matrix(np.swapaxes(R, 1, 2) @ G).magnitude())
            cost[:, i, j] = (bent / 30) ** 2 + 0.3 * (off / 60) ** 2 + 0.2 * (a / 40) ** 2 + 0.3 * ((abs(b) - 20) / 30) ** 2
    cost = even(cost, 0.12, fps)
    k = cost.reshape(n, -1).argmin(1)
    roll, skew = even(rolls[k // len(skews)], 0.1, fps), even(skews[k % len(skews)], 0.1, fps)
    R = hand(roll, skew)
    return R, at - np.einsum("tij,j->ti", R, seat)


def ease(shoulder, elbow, wrist, along, fps):
    """The elbow [T, 3] swung about the line from shoulder to wrist where the wrist would bend too far for a hand that points `along`:
    a trade between the wrist and the elbow being where it was seen."""
    axis, turns = unit(wrist - shoulder), np.arange(-75, 76, 5.0)
    at = [shoulder + Rot.from_rotvec(axis * np.radians(a)).apply(elbow - shoulder) for a in turns]
    bent = np.stack([np.degrees(np.arccos(np.clip((unit(wrist - e) * along).sum(1), -1, 1))) for e in at], 1)
    cost = even((np.maximum(bent - 40, 0) / 15) ** 2 + (turns / 30) ** 2, 0.06, fps)
    a = even(turns[cost.argmin(1)], 0.08, fps)
    return shoulder + Rot.from_rotvec(axis * np.radians(a)[:, None]).apply(elbow - shoulder)


def round_grips(h, W, at, B, seat, G, elbow, fps):
    """The same on a jo: from any side, the thumb to either end, and it changes only as fast as a hand can turn."""
    n = len(W)
    ways = [(f, a, b) for f in (1, -1) for a in np.arange(0, 360, 15.0) for b in (-30.0, 0.0, 30.0)]
    f, a, b = np.array(ways).T
    E = Rot.from_euler("y", a[:, None], degrees=True).as_matrix() @ Rot.from_euler("z", b[:, None], degrees=True).as_matrix()
    inv = np.swapaxes((B * np.stack([f, f, 1 + 0 * f], 1)[:, None]) @ E, 1, 2)
    R = np.einsum("tij,kjl->tkil", W, inv)
    wrist = at[:, None] - R @ seat
    bent = np.degrees(np.arccos(np.clip((unit(wrist - elbow[:, None]) * R[..., 1]).sum(2), -1, 1)))
    off = np.degrees(np.arccos(np.clip((np.einsum("tkij,tij->tk", R, G) - 1) / 2, -1, 1)))
    own = (bent / 30) ** 2 + 0.6 * (off / 50) ** 2 + 0.3 * (b / 30) ** 2
    turn = np.degrees(np.arccos(np.clip((np.einsum("kij,lij->kl", inv, inv) - 1) / 2, -1, 1)))
    step = np.minimum((turn / (500 / fps)) ** 2, 12)
    cost, back = own[0], []
    for t in range(1, n):
        x = cost[:, None] + step
        back.append(x.argmin(0)); cost = x.min(0) + own[t]
    k = [int(cost.argmin())]
    for q in back[::-1]:
        k.append(int(q[k[-1]]))
    out = Rot.from_matrix(inv[k[::-1]]).as_quat()
    for t in range(1, n):
        out[t] *= 1 if out[t] @ out[t - 1] > 0 else -1
    R = W @ Rot.from_quat(unit(even(out, 0.08, fps))).as_matrix()
    return R, at - R @ seat


def away(wrist, seen, trust, cam_R, C, focal, c, fps):
    """[T] whether the hand is plainly not on the weapon: seen elsewhere, by more than a hand, for a quarter of a second."""
    uv, z = project(wrist, cam_R, C, focal, c)
    off = (np.linalg.norm(uv - seen, axis=1) * z / focal > 0.25) & (trust > 0.5)
    out, run = np.zeros(len(off), bool), 0
    for t in range(len(off) + 1):
        if t < len(off) and off[t]:
            run += 1
            continue
        if run >= max(3, 0.25 * fps):
            out[t - run:t] = True
        run = 0
    return out


def take(r, q, X, kind, line, sure, seen, bend_to, cam_R, focal, c, h, w, fps):
    """Puts the weapon in q's hands. bend_to: solve.bend. Returns (butt [T, 3], axes [T, 3, 3], hands off it [T, 2])."""
    C, s = np.array([0, h, 0.0]), q["scale"]
    P, G = q["P"] + X[:, None], q["G"]
    ix = {b + x: r.index[b + x] for b in SIDES for x in ("UpperArm", "LowerArm", "Hand")}
    H = HOLDS[kind]["hands"]
    palms = np.stack([P[:, ix[b + "Hand"]] + np.einsum("tij,j->ti", G[:, ix[b + "Hand"]], np.array(H[b]["seat"]) * s) for b in SIDES], 1)
    shoulders = np.stack([P[:, ix[b + "UpperArm"]] for b in SIDES], 1)
    arm = [np.linalg.norm(q["offsets"][ix[b + "LowerArm"]]) + np.linalg.norm(q["offsets"][ix[b + "Hand"]]) + 0.05 for b in SIDES]
    usual, across = habit(palms, shoulders, P[:, r.index["UpperChest"]], P[:, r.index["Head"]], fps)
    butt, u, place = stick(kind, line, sure, palms, shoulders, arm, usual, across, np.clip(w, 0.05, 1), cam_R, C, focal, c, fps)
    W = carried(u) if kind == "jo" else frame(butt, u, P[:, r.index["UpperChest"]], fps)
    off = np.zeros((len(X), 2), bool)
    for k, b in enumerate(SIDES):
        ha = ix[b + "Hand"]
        R, wrist = grips(kind, b, W, butt, place[:, k], G[:, ha], P[:, ix[b + "LowerArm"]], s, fps)
        off[:, k] = away(wrist, seen[:, ha], w, cam_R, C, focal, c, fps)
        on = even(1.0 - off[:, k], 0.06, fps)[:, None]
        for again in range(3):                                            # to the hilt, then the elbow eased and the grip with it
            elbow = None
            if again:
                el, sh = (q["P"][:, ix[b + x]] + X for x in ("LowerArm", "UpperArm"))
                eased = ease(sh, el, wrist, R[:, :, 1], fps)
                R, wrist = grips(kind, b, W, butt, place[:, k], G[:, ha], eased, s, fps)
                elbow = on * eased + (1 - on) * el
            bend_to(r, q, X, b, on * wrist + (1 - on) * P[:, ha], elbow)
            q["G"], q["P"] = r.fk(q["local"], q["offsets"], np.zeros_like(X))
        mix = Rot.from_matrix(R @ np.swapaxes(G[:, ha], 1, 2)).as_rotvec() * on
        want = Rot.from_rotvec(mix).as_matrix() @ G[:, ha]
        q["G"], q["P"] = r.fk(q["local"], q["offsets"], np.zeros_like(X))
        q["local"][:, ha] = Rot.from_matrix(np.swapaxes(q["G"][:, r.parent[ha]], 1, 2) @ want).as_quat()
        for bone, f in H[b]["fingers"].items():
            i = r.index[bone]
            have = Rot.from_quat(q["local"][:, i])
            q["local"][:, i] = (have * Rot.from_rotvec((have.inv() * Rot.from_quat(f)).as_rotvec() * on)).as_quat()
        q["G"], q["P"] = r.fk(q["local"], q["offsets"], np.zeros_like(X))
    return butt, W, off
