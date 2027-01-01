#!/usr/bin/env python3
"""Puts a name to a movement: which attack, and which technique, of the ones the library knows.

  python3 tools/recognize.py captures/<slug>.json ...      # its names, or that it is not known
  python3 tools/recognize.py --learn DIR                    # the library again, from exported motions
  python3 tools/recognize.py --test                         # every technique named by the others

A capture and a technique script end as the same thing, two figures moving in metres, so they are compared
in 3D: the camera's place, which way the pair faces, how tall they are, left or right side and the pace make no difference. What is
compared is how far each one's hands, feet, head, hips are from their own and the other's, and from the mat.
The library is data/moves.npz (from our own scripts and data/attacks.json) and every capture in captures/ whose recipe
says what it is: "attack": "yokomenuchi", "technique": "iriminage". The more films that are named, the better.
"""
import argparse
import glob
import json
import os
import sys

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mocap"))
LIBRARY = os.path.join(ROOT, "data", "moves.npz")
FPS = 10.0
KEYS = ["Hips", "UpperChest", "Head", "LeftLowerArm", "RightLowerArm", "LeftHand", "RightHand",
        "LeftLowerLeg", "RightLowerLeg", "LeftFoot", "RightFoot"]
MIRROR = [KEYS.index(k.replace("Left", "@").replace("Right", "Left").replace("@", "Right")) for k in KEYS]
LINKS = [(s + a, s + b) for s in ("Left", "Right") for a, b in (("LowerArm", "Hand"), ("LowerLeg", "Foot"))]
LINKS_AT_170 = 1.292  # metres of them in our figure
# The names a technique's script goes by, the longest first; what is done, apart from what it answers.
TECHNIQUES = ["ikkyo", "nikyo", "sankyo", "yonkyo", "gokyo", "iriminage", "kotegaeshi", "shihonage", "kaitennage", "tenchinage",
              "kokyunage", "kokyudosa", "koshinage", "udekimenage", "jujigarami", "aikiotoshi", "sumiotoshi", "zenponage", "kirikaeshi"]
# A name is given when a movement is as good as the same as one known by it, or when it is fairly near one and clearly
# nearer than to anything of another name: (so near, and so much of the way to the second). The second tells far more than the first;
# it was measured on films and holds for them alone, our scripts being far from everything.
KNOWN = 0.25
TECHNIQUE = (0.5, 0.85)
LIKELY = 0.9  # of the way to the second at most, for a filmed technique to be "probably" something
LEAD = 1.5  # of an attack by both ways over the second, to be named without "probably"; measured on films too


def joints(x, k, b, offsets, scales, moving, names, rig):
    """The joints KEYS of both figures [frames, 2, keys, 3] of a motion's rows [frames, k, 7 + 4 b + 3 moving]."""
    out = []
    for p in range(2):
        root = x[:, p, :3].copy()
        rest = np.array(rig.rest_pos[0]) * scales[p]
        hips = x[:, p, 7 + 4 * b:7 + 4 * b + 3] * scales[p] if moving and moving[0] == "Hips" else None
        turn = Rotation.from_quat(x[:, p, 3:7])
        G, P = rig.fk(x[:, p, 7:7 + 4 * b].reshape(len(x), b, 4), offsets[p], np.zeros((len(x), 3)))
        P = P + (rest if hips is None else hips[:, None])
        n = P.shape[1]
        P = turn.as_matrix() @ P.transpose(0, 2, 1)
        P = P.transpose(0, 2, 1) + root[:, None]
        out.append(P[:, [names.index(q) for q in KEYS]])
    return np.stack(out, 1)


def load(path):
    """(joints [frames, 2, keys, 3] at FPS, seconds) of a capture (.json) or an exported motion (.motion.bin)."""
    import rig as rigmod
    rig = rigmod.Rig()
    if path.endswith(".json"):
        import base64
        m = json.load(open(path))
        raw = np.frombuffer(base64.b64decode(m["data"]), "<f4")
        if len(m["figures"]) < 2:
            raise SystemExit("%s: a technique takes two" % path)
        scales = [f["scale"] for f in m["figures"]]
        offsets = [np.array([[0, 0, 0]] + [f["offsets"][b] for b in rig.names[1:]]) * f["scale"] for f in m["figures"]]
    else:
        m = json.load(open(path.replace(".bin", ".json")))
        raw = np.fromfile(path, "<f4")
        scales, offsets = [1.0, 1.0], [rig.offset, rig.offset]
    fps, n, k, b = raw[0], int(raw[1]), int(raw[2]), int(raw[3])
    x = raw[4:].reshape(n, k, 7 + 4 * b + 3 * len(m["moving"])).astype(float)
    at = np.round(np.arange(0, n / fps, 1 / FPS) * fps).astype(int)
    return joints(x[at[at < n]], k, b, offsets, scales, m["moving"], rig.names, rig), m


def size(P):
    """Their height, from what does not bend: forearms and shins."""
    link = lambda x, y: np.median(np.linalg.norm(P[:, :, KEYS.index(x)] - P[:, :, KEYS.index(y)], axis=2))
    return 1.7 * sum(link(*q) for q in LINKS) / LINKS_AT_170


def words(P):
    """What is compared, for every frame [frames, features]: distances, in body heights, near ones counting most."""
    tall = size(P)
    n, K = len(P), len(KEYS)
    near = lambda d: np.log(0.12 + d / tall)
    a, b = np.triu_indices(K, 1)
    own = [near(np.linalg.norm(P[:, p, a] - P[:, p, b], axis=2)) for p in (0, 1)]
    between = near(np.linalg.norm(P[:, 0, :, None] - P[:, 1, None], axis=3)).reshape(n, -1)
    up = [near(np.maximum(P[:, p, :, 1], 0)) for p in (0, 1)]
    # Which way each turns their chest to the other: before, behind, beside.
    face = []
    for p in (0, 1):
        side = P[:, p, KEYS.index("LeftLowerLeg")] - P[:, p, KEYS.index("RightLowerLeg")]
        to = P[:, 1 - p, 0] - P[:, p, 0]
        f = np.cross(side, [0, 1.0, 0])
        f[:, 1] = to[:, 1] = 0
        f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-6
        face.append((f * to).sum(1, keepdims=True) / (np.linalg.norm(to, axis=1, keepdims=True) + 0.2))
    part = lambda x, w: x * w / np.sqrt(x.shape[1])
    return np.concatenate([part(own[0], 0.7), part(own[1], 1.0), part(between, 1.4), part(up[0], 0.6), part(up[1], 1.2)]
                          + [part(f, 0.35) for f in face], 1)


def mirrored(P):
    return P[:, :, MIRROR] * [-1, 1, 1]


def far(A, B):
    """How unlike two movements are: the mean over the best way to run one beside the other, begun and ended a
    little early or late, neither standing still for long while the other goes on."""
    D = np.sqrt(((A[:, None] - B[None]) ** 2).sum(2))
    n, m = D.shape
    cost = np.full((n, m), np.inf); steps = np.ones((n, m))
    ea, eb = n // 4, m // 4
    for i in range(n):
        for j in range(m):
            best, s = (0.0, 0) if (i == 0 and j <= eb) or (j == 0 and i <= ea) else (np.inf, 0)
            for di, dj, w in ((1, 1, 1.0), (1, 2, 1.0), (2, 1, 1.0), (1, 0, 1.25), (0, 1, 1.25)):
                if i >= di and j >= dj and cost[i - di, j - dj] + (w - 1) * D[i, j] < best:
                    best, s = cost[i - di, j - dj] + (w - 1) * D[i, j], steps[i - di, j - dj]
            cost[i, j], steps[i, j] = best + D[i, j], s + 1
    ends = [cost[i, m - 1] / steps[i, m - 1] for i in range(n - 1 - ea, n)] + [cost[n - 1, j] / steps[n - 1, j] for j in range(m - 1 - eb, m)]
    return float(np.min(ends))


def names_in(slug):
    """(attack or None, technique or None) of a script's file name."""
    attacks = sorted(json.load(open(os.path.join(ROOT, "data", "attacks.json")))["attacks"], key=len, reverse=True)
    t = next((x for x in TECHNIQUES if slug.endswith(x) or x in slug.split("_")), None)
    return next((x for x in attacks if slug.startswith(x + "_") or slug == x), None), t


def learn(folder):
    P, label = {}, []
    for f in sorted(glob.glob(os.path.join(folder, "*", "*.motion.bin"))):
        slug = os.path.basename(f)[:-len(".motion.bin")]
        if len(json.load(open(f.replace(".bin", ".json")))["characters"]) < 2:
            continue                                     # a fall on one's own
        q, _ = load(f)
        attack, technique = names_in(slug[len("attack_"):] if slug.startswith("attack_") else slug)
        if slug.startswith("attack_"):
            q, technique = q[-1:], None
        elif technique is None:
            continue
        P["%d" % len(label)] = q.astype(np.float16)
        label.append([slug, attack or "", technique or ""])
    np.savez_compressed(LIBRARY, labels=np.array(label), **P)
    print("%s: %d techniques, %d attacks, %d KB" % (LIBRARY, sum(bool(x[2]) for x in label), sum(not x[2] for x in label), os.path.getsize(LIBRARY) // 1024))


def library(without=()):
    z = np.load(LIBRARY)
    out = [(s, a, t, z["%d" % i].astype(float)) for i, (s, a, t) in enumerate(z["labels"])]
    for r in glob.glob(os.path.join(ROOT, "captures", "recipes", "*.json")):
        d, slug = json.load(open(r)), os.path.splitext(os.path.basename(r))[0]
        c = os.path.join(ROOT, "captures", slug + ".json")
        if (d.get("technique") or d.get("attack")) and os.path.exists(c):
            P = load(c)[0]
            # A film of an attack alone is kept for the learning of attacks; its last moment is not the attack.
            if d.get("technique"):
                out.append(("film " + slug, d.get("attack", ""), d["technique"], P))
    return [x for x in out if x[0] not in without]


def attacks_filmed(without=()):
    """[(slug, attack, its onset, its moment, the moment mirrored, all of it)] of every captured film whose recipe names the attack."""
    out = []
    for r in sorted(glob.glob(os.path.join(ROOT, "captures", "recipes", "*.json"))):
        d, slug = json.load(open(r)), "film " + os.path.splitext(os.path.basename(r))[0]
        c = os.path.join(ROOT, "captures", slug[5:] + ".json")
        if d.get("attack") and slug not in without and os.path.exists(c):
            P = load(c)[0]
            out.append((slug, d["attack"], onset(P), moment(P), moment(mirrored(P)), P))
    return out


def touch(P):
    """The frame where Uke's hand first comes to Tori's arms, trunk or head."""
    hands = [KEYS.index("LeftHand"), KEYS.index("RightHand")]
    upper = [i for i, k in enumerate(KEYS) if not k.endswith(("LowerLeg", "Foot"))]
    d = np.linalg.norm(P[:, 1, hands][:, :, None] - P[:, 0, upper][:, None], axis=3).min((1, 2)) / size(P)
    return next((i for i in range(max(len(P) * 2 // 3, 1)) if d[i] < 0.15), len(P) // 2)


def onset(P):
    """The attack itself: half a second before the touch to a third of a second after."""
    c = touch(P)
    return P[max(0, c - 5):c + 4]


def moment(P):
    """The touch and the half second after it, as one row of numbers, for Traits."""
    c = touch(P)
    return words(P)[np.clip(np.arange(c - 1, c + 6), 0, len(P) - 1)].ravel()


def behind(P):
    """Whether Tori's back is to Uke in the half second after the touch."""
    c = touch(P)
    return words(P)[c:c + 7, -2].mean() < 0


# The same grip from the front and from behind. So alike otherwise that which side Uke is on has to settle it.
SIDES = ("ryokatadori", "ushiro_ryokatadori")


def sided(like, P):
    """The attacks with their distances {name: distance}, the nearer of the two SIDES being the one Uke is on."""
    if all(a in like for a in SIDES):
        right = int(behind(P))
        like[SIDES[right]], like[SIDES[1 - right]] = sorted(like[a] for a in SIDES)
    return like


class Traits:
    """What tells the attacks apart, learned from all films of them at once (a linear discriminant), where
    attack_by_films asks for the one film that is most alike. The two are as often right, but not wrong about the same films:
    attack_by_both."""

    def __init__(self, films):
        X = np.concatenate([[f[3] for f in films], [f[4] for f in films]])
        names = np.array([f[1] for f in films] * 2)
        self.names = sorted(set(names))
        mean = np.stack([X[names == a].mean(0) for a in self.names])
        self.mid = mean.mean(0)
        Z = np.concatenate([X[names == a] - mean[k] for k, a in enumerate(self.names)]) / np.sqrt(len(X))
        ridge = 0.3 * (Z ** 2).sum() / min(Z.shape)
        V = mean - self.mid
        self.W = (V - (V @ Z.T) @ np.linalg.inv(Z @ Z.T + ridge * np.eye(len(Z))) @ Z) / ridge
        self.b = -0.5 * (V * self.W).sum(1)

    def rank(self, P):
        """The attacks, the likest first, the less the liker."""
        like = np.max([(moment(Q) - self.mid) @ self.W.T + self.b for Q in (P, mirrored(P))], axis=0)
        return rank(sided({a: -float(x) for a, x in zip(self.names, like)}, P))

    def name(self, P):
        return self.rank(P)[0][0]


def attack_by_films(P, films):
    """The attacks, the likest first, going by films of them, from the whole movement."""
    ways, like = [words(Q) for Q in (onset(P), onset(mirrored(P)))], {}
    for _, a, Q, *_ in films:
        W = words(Q)
        like[a] = min(like.get(a, 9), min(far(w, W) for w in ways))
    return rank(sided(like, P))


def attack_by_both(P, films, traits):
    """(the attacks by both ways at once, each with how far it is behind the likest; whether each way alone says the same).
    Each way's distances count by how they stand among its own, in standard deviations."""
    ways, like = [attack_by_films(P, films), traits.rank(P)], {}
    for way in ways:
        d = np.array([x for _, x in way])
        for (a, _), x in zip(way, (d - d.mean()) / (d.std() + 1e-9)):
            like[a] = like.get(a, 0) + float(x)
    best = rank(sided(like, P))
    return [(a, x - best[0][1]) for a, x in best], ways[0][0][0] == ways[1][0][0]


def attack_named(ranked, agreed):
    """What to say of attack_by_both's answer: the name, the name with "probably" or None."""
    return None if not agreed else ranked[0][0] if ranked[1][1] > LEAD else "probably " + ranked[0][0]


def film(slug):
    """Whose a movement is: who does it ("by" in the recipe), or else the film it was cut from. A teacher's own rounds prove nothing about each other."""
    p = os.path.join(ROOT, "captures", "recipes", slug[len("film "):] + ".json")
    if not slug.startswith("film ") or not os.path.exists(p):
        return slug
    d = json.load(open(p))
    return d.get("by") or d["clip"]


def rank(scores):
    return sorted(scores.items(), key=lambda x: x[1])


def verdict(ranked, limit=(0, 0), known=KNOWN):
    """The name, if it can be believed; None otherwise."""
    if not ranked:
        return None
    name, d = ranked[0]
    clear = len(ranked) > 1 and d < limit[0] and d < limit[1] * ranked[1][1]
    return name if d < known or clear else None


def technique_named(ranked):
    """What to say of a filmed technique: the name, the name with "probably" or None."""
    name = verdict(ranked, TECHNIQUE)
    if name or len(ranked) < 2:
        return name
    return "probably " + ranked[0][0] if ranked[0][1] <= LIKELY * ranked[1][1] else None


def done(P):
    """What is done, without the attack it answers, which would else outweigh it."""
    return P[len(P) // 3:]


def recognize(P, lib):
    """Attack, technique and movement of the library, each a list of (name, distance), the likest first."""
    ways = [words(P), words(mirrored(P))]
    acts = [words(done(P)), words(mirrored(done(P)))]
    tech, like, att = {}, {}, {}
    first = max(len(P) // 2, 1)
    for slug, a, t, Q in lib:
        if t and len(Q) > 3:
            W = words(done(Q))
            like[slug] = min(far(w, W) for w in acts)
            tech[t] = min(tech.get(t, 9), like[slug])
        if a and not t:      # one moment of the first half
            W = words(Q[-1:])
            att[a] = min(np.sqrt(((w[:first] - W) ** 2).sum(1)).min() for w in ways)
    return rank(att), rank(tech), rank(like)


def test():
    """Each technique named by the others, a filmed one never by rounds of the same person or film. The attacks prove little: the scripts are
    built from the same catalogue they are compared with."""
    lib = library()
    of = {x[0]: film(x[0]) for x in lib}
    moves = [x for x in lib if x[2] and len(x[3]) > 3]
    count = {"named right": 0, "named wrong": 0, "probably right": 0, "probably wrong": 0, "not known": 0, "right name among the first three": 0}
    for slug, a, t, P in moves:
        att, tech, _ = recognize(P, [x for x in lib if of[x[0]] != of[slug]])
        others = any(x[2] == t and of[x[0]] != of[slug] for x in moves)
        v = technique_named(tech) if slug.startswith("film ") else verdict(tech)
        if others:
            count["not known" if v is None else ("probably " if v.startswith("probably") else "named ") + ("right" if tech[0][0] == t else "wrong")] += 1
            count["right name among the first three"] += t in [k for k, _ in tech[:3]]
        print("%-32s %-22s %-14s %s%s" % (slug, a + " (filmed)" if slug.startswith("film ") else att[0][0] + ("" if att[0][0] == a or not a else " (WRONG)"), v or "not known", show(tech), "" if others else "   (the only one of its kind)"))
    summary = ", ".join("%s %d" % x for x in count.items()) + " of %d" % sum(any(x[2] == y[2] and of[x[0]] != of[y[0]] for x in moves) for y in moves)
    films, right, sure, likely, traits = attacks_filmed(), {}, [0, 0], [0, 0], {}
    for slug, a, _, _, _, whole in films:
        rest = [x for x in films if film(x[0]) != film(slug)]
        if a in [x[1] for x in rest]:
            who = film(slug)
            traits[who] = traits.get(who) or Traits(rest)
            att, agreed = attack_by_both(whole, rest, traits[who])
            said = attack_named(att, agreed) or "not known"
            n = right.setdefault(a, [0, 0])
            n[0] += att[0][0] == a; n[1] += 1
            if agreed:
                (likely if said.startswith("probably") else sure)[att[0][0] != a] += 1
            print("attack  %-24s %-18s %s%s   (%s)" % (slug, a, "" if att[0][0] == a else "WRONG ", show(att), said))
    print(summary)
    if right:
        print("attacks by films of others, nearest right:", ", ".join("%s %d of %d" % (a, *n) for a, n in right.items()))
        print("attacks clear enough to be named: %d right, %d wrong, of %d" % (*sure, sum(n for _, n in right.values())))
        print("attacks both ways agree on, without a clear lead, so probably: %d right, %d wrong" % tuple(likely))


def show(ranked):
    return ", ".join("%s %.2f" % x for x in ranked[:3])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("captures", nargs="*"); ap.add_argument("--learn", metavar="DIR"); ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    if a.learn:
        learn(a.learn)
    if a.test:
        test()
    for c in a.captures:
        slug = os.path.splitext(os.path.basename(c))[0]
        P, m = load(c)
        att, tech, like = recognize(P, library(without=("film " + slug,)))
        films = attacks_filmed(without=("film " + slug,)) if c.endswith(".json") else []
        filmed, maybe = len({x[1] for x in films}) > 2, None
        if filmed:      # a film is better known by films than by the catalogue's still poses
            att, agreed = attack_by_both(P, films, Traits(films))
            maybe = attack_named(att, agreed)
        print("%s   (0 is the same movement; without a clear lead over the second it is only the least unlike)" % m.get("name", slug))
        for what, r in (("attack", att), ("technique", tech), ("most like", like)):
            name = "" if what == "most like" else (maybe if what == "attack" and filmed else technique_named(r) if what == "technique"
                                                   and c.endswith(".json") else verdict(r)) or "not known"
            print("  %-10s %-26s %s" % (what, name, show(r)))


if __name__ == "__main__":
    main()
