"""Follows people through a clip by their outline: who each pixel belongs to, frame after frame.

SAM 2.1 (models.Follower holds its networks) remembers what a person looked like in the frames before
and looks for that, rather than for "a person": somebody walking by in the background is not them, and
neither is the one in front. Here the people are followed together, so that no pixel is two people's,
and a frame where one is barely seen is not remembered: what comes back out is compared with what
went in.
"""
import cv2
import numpy as np

SIZE = 1024
RECENT = 6          # frames remembered besides the ones that were pointed out
MEAN, STD = np.array([0.485, 0.456, 0.406]), np.array([0.229, 0.224, 0.225])


class Sight:
    """One frame as the network sees it."""

    def __init__(self, nets, img):
        x = cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)[:, :, ::-1] / 255.0
        x = ((x - MEAN) / STD).transpose(2, 0, 1)[None].astype(np.float32)
        out = nets.encoder.run(["feats0", "feats1", "feats2", "feats2_no_mem", "vision_pos_embed"], {"pixel_values": x})
        # Half precision: a clip's worth of these is held at once.
        self.f0, self.f1, self.f2, self.first = (o.astype(np.float16) for o in out[:4])
        self.pos = out[4].astype(np.float16)


class Follower:
    def __init__(self, nets, shots):
        self.nets = nets
        self.h, self.w = shots[0][1].shape[:2]
        self.sights = [Sight(nets, img) for _, img in shots]
        self.n = len(shots)

    def _decode(self, s, cond, points, labels):
        f = np.float32
        o = self.nets.decoder.run(["low_res_mask", "iou", "object_score_logits", "object_pointer"], {
            "feats0": s.f0.astype(f), "feats1": s.f1.astype(f), "feats2_cond": cond.astype(f),
            "input_points": np.array(points, f).reshape(1, 1, -1, 2), "input_labels": np.array(labels, np.int32).reshape(1, 1, -1)})
        return {"low": o[0][0, 0], "iou": float(o[1].ravel()[0]), "there": float(o[2].ravel()[0]), "pointer": o[3].reshape(256)}

    def _remember(self, s, got, given):
        high = cv2.resize(got["low"], (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)
        tok, pos = self.nets.memory.run(["memory_tokens", "memory_pos"], {
            "feats2": s.f2.astype(np.float32), "high_res_mask": high[None, None].astype(np.float32),
            "object_score_logits": np.array([[got["there"]]], np.float32), "binarize": np.array(1.0 if given else 0.0, np.float32)})
        got["mem"], got["mem_pos"] = tok, pos

    def _recall(self, i, given, recent):
        """The frame's features seen in the light of what is remembered. given: {frame: result} pointed
        out, before or after this one; recent: [(frame, result)], newest last."""
        s, C = self.sights[i], self.nets.constants
        near = sorted(given, key=lambda t: abs(t - i))[:3]
        keep = recent[-(7 - len(near)):]
        blocks = [(given[t], 6) for t in near] + [(r, min(abs(i - t), 6) - 1 if k == len(keep) - 1 else min(len(keep) - k, 6) - 1)
                                                  for k, (t, r) in enumerate(keep)]
        while len(blocks) < 7:
            blocks.append(blocks[-1])
        mem = np.concatenate([b["mem"] for b, _ in blocks])
        pos = np.concatenate([b["mem_pos"] + C["tpos"][row] for b, row in blocks])
        ptr = [(abs(i - t), given[t]["pointer"]) for t in near] + [(abs(i - t), r["pointer"]) for t, r in reversed(recent)]
        ptr = ptr[:16]
        while len(ptr) < 16:
            ptr.append(ptr[-1])
        far = max(min(self.n, 16) - 1, 1)
        tp = self.nets.tpos.run(None, {"normalized_diffs": np.array([d / far for d, _ in ptr], np.float32)})[0]
        mem = np.concatenate([mem, np.stack([p for _, p in ptr]).reshape(64, 1, 64)])
        pos = np.concatenate([pos, np.repeat(tp, 4, axis=0)[:, None]])
        flat = lambda x: x.astype(np.float32).reshape(256, -1).T[:, None]
        return self.nets.attention.run(None, {"current_vision_features": flat(s.f2), "current_vision_position_embeddings": flat(s.pos),
                                              "memory": mem.astype(np.float32), "memory_pos": pos.astype(np.float32)})[0]

    def follow(self, prompts, gates=None):
        """prompts, per person: {frame: (box or None, [points on them], [points not on them])}, in the
        clip's pixels, frame 0 among them. gates [n, m, 256, 256]: where each can be at all. Returns logits [n, m, 256, 256] (over 0: theirs), how sure of
        the outline [n, m] 0..1, and whether they are in sight at all [n, m]."""
        m = len(prompts)
        scale = np.array([SIZE / self.w, SIZE / self.h])
        given = [{} for _ in range(m)]
        for k in range(m):
            for i, (box, on, off) in prompts[k].items():
                pts, lab = [], []
                if box is not None:
                    pts += [np.array(box[:2]) * scale, np.array(box[2:]) * scale]; lab += [2, 3]
                pts += [np.array(p) * scale for p in on] + [np.array(p) * scale for p in off]
                lab += [1] * len(on) + [0] * len(off)
                if box is None:
                    pts.append([0, 0]); lab.append(-1)
                given[k][i] = self._decode(self.sights[i], self.sights[i].first, pts, lab)
        for i in sorted({i for g in given for i in g}):
            here = [k for k in range(m) if i in given[k]]
            self._share([given[k][i] for k in here])
            for k in here:
                self._remember(self.sights[i], given[k][i], True)
        low = np.full((self.n, m, 256, 256), -10, np.float16)
        sure, there = np.zeros((self.n, m)), np.zeros((self.n, m), bool)
        recent = [[] for _ in range(m)]
        for i in range(self.n):
            got = []
            for k in range(m):
                got.append(given[k][i] if i in given[k] else
                           self._decode(self.sights[i], self._recall(i, given[k], recent[k]), [[0, 0]], [-1]))
            if gates is not None:
                for k, g in enumerate(got):
                    g["low"] = np.where(gates[i, k], g["low"], -10)
            self._share([g for g in got])
            for k, g in enumerate(got):
                low[i, k], sure[i, k], there[i, k] = np.clip(g["low"], -20, 20), g["iou"], g["there"] > 0
                if i in given[k]:
                    continue
                area = [(r["low"] > 0).sum() for _, r in recent[k][-RECENT:]] or [(given[k][0]["low"] > 0).sum()]
                if g["there"] > 0 and g["iou"] > 0.5 and (g["low"] > 0).sum() > 0.35 * np.median(area) or not recent[k]:
                    self._remember(self.sights[i], g, False)
                    recent[k].append((i, g))
                    for _, old in recent[k][:-RECENT]:
                        old.pop("mem", None)
        return low, sure, there

    @staticmethod
    def _share(got):
        """No pixel is two people's: it goes to whoever is surer of it."""
        if len(got) < 2:
            return
        a, b = got[0]["low"], got[1]["low"]
        first = a >= b
        got[0]["low"] = np.where(first, a, np.minimum(a, -4))
        got[1]["low"] = np.where(first, np.minimum(b, -4), b)


def filled(on, box, w, h):
    """How well an outline [256, 256] fills a box of them: 1 when it reaches all its sides, near 0 for a
    scrap or a scatter of dots."""
    ys, xs = np.nonzero(cv2.morphologyEx(on.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)))
    if not len(xs):
        return 0.0
    a = np.array([xs.min() * w, ys.min() * h, (xs.max() + 1) * w, (ys.max() + 1) * h]) / 256.0
    b = np.array(box[:4], float)
    both = np.prod(np.maximum(np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2]), 0))
    return float(both / (np.prod(a[2:] - a[:2]) + np.prod(b[2:] - b[:2]) - both))


def mask(low, w, h):
    return cv2.resize(low.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR) > 0
