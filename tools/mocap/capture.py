#!/usr/bin/env python3
"""Step 1 of a capture: a clip -> what every frame says about the two people in it.

  python3 tools/mocap/capture.py clip.mp4 OUT.npz [--start 2.5] [--end 8] [--fps 15]
          [--people "210,280 330,270"] [--focal PX]

--people names Tori then Uke by a point on each in the first frame (pixels). Without it the two
largest people are taken and the one on the left is called Tori; `solve.py --swap` turns that round
later without capturing again.

First who is where (people.py: outlines followed from frame to frame, kept in OUT.who.npz), then what
their bodies do (models.Body; about 6 s per person and frame on four CPU cores, a fraction of a second with a GPU
build of ONNX Runtime), and where that does not convince, a second look (readings.py). Every frame is
kept as it is done, so a run that stops goes on where it was. Everything after it (solve.py) takes
seconds and can be repeated at will.
"""
import argparse
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import camera
import models
import names as namesmod
import readings
from people import People


READINGS = 6      # of a person in a frame: as it is, alone in the room, alone and turned, and by the other three quarter turns


def frames(clip, start, end, fps):
    """The clip's frames at most `fps` a second, with their times. Upright, square pixels."""
    cap = cv2.VideoCapture(clip)
    if not cap.isOpened():
        raise SystemExit("cannot open %s" % clip)
    native = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1.0, native / fps)
    i, want = 0, start * native
    out = []
    while True:
        ok = cap.grab()
        if not ok or (end is not None and i / native > end):
            break
        if i >= want - 1e-6:
            ok, img = cap.retrieve()
            if ok:
                out.append((i / native, img))
            want += step
        i += 1
    if not out:
        raise SystemExit("no frames between %s and %s s" % (start, end))
    return out, native / step


def choose(dets, points):
    if len(dets) == 0:
        raise SystemExit("nobody found in the first frame; start where the people are in view")
    if points:
        picked = []
        for p in points:
            inside = [d for d in dets if d[0] <= p[0] <= d[2] and d[1] <= p[1] <= d[3] and not any(d is q for q in picked)]
            if not inside:      # a point just off somebody still means them
                off = lambda d: max(d[0] - p[0], p[0] - d[2], d[1] - p[1], p[1] - d[3]) / (d[3] - d[1])
                inside = sorted((d for d in dets if off(d) < 0.05 and not any(d is q for q in picked)), key=off)[:1]
            if not inside:
                raise SystemExit("nobody at %s in the first frame; people are at %s" % (p, dets[:, :4].astype(int).tolist()))
            # Of the boxes around the point, the one it is most in the middle of.
            picked.append(min(inside, key=lambda d: abs((d[0] + d[2]) / 2 - p[0]) / (d[2] - d[0]) + abs((d[1] + d[3]) / 2 - p[1]) / (d[3] - d[1])))
        return [d[:4] for d in picked]
    big = sorted(dets, key=lambda d: -(d[3] - d[1]))[:2]
    return [d[:4] for d in sorted(big, key=lambda d: d[0] + d[2])]


def key_boxes(args, names, times):
    """--at "SECONDS WHO x0,y0,x1,y1": where a person is at a moment, said by whoever looked."""
    keys = [{} for _ in names]
    for text in args or []:
        try:
            t, who, box = text.split()
            box = np.array([float(v) for v in box.split(",")])
            k = names.index(who.lower())
            assert len(box) == 4 and box[2] > box[0] and box[3] > box[1]
        except (ValueError, AssertionError):
            raise SystemExit('--at "%s": expected "SECONDS %s x0,y0,x1,y1"' % (text, "|".join(names)))
        keys[k][int(np.argmin(np.abs(np.array(times) - float(t))))] = box
    return keys


def track_sheet(path, shots, who, names, every, tile=560):
    """Outlines and boxes over the clip, with a scale in the clip's own pixels, to check before the slow step."""
    h, w = shots[0][1].shape[:2]
    r = tile / w
    colours = [(40, 140, 255), (255, 150, 40)]
    tiles, due = [], -1e9
    for i, (t, img) in enumerate(shots):
        if t < due - 1e-6 and i != len(shots) - 1:
            continue
        due = t + every
        v = img.copy()
        for k in range(len(names)):
            on = who.mask(i, k) > 0
            v[on] = (0.5 * v[on] + 0.5 * np.array(colours[k])).astype(np.uint8)
        v = cv2.resize(v, (tile, int(h * r)))
        for x in range(0, w, 100 if w <= 1000 else 200):
            cv2.line(v, (int(x * r), 0), (int(x * r), 6), (255, 255, 255), 1)
            cv2.putText(v, str(x), (int(x * r) + 2, 16), 0, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
        for y in range(0, h, 100 if w <= 1000 else 200):
            cv2.line(v, (0, int(y * r)), (6, int(y * r)), (255, 255, 255), 1)
            cv2.putText(v, str(y), (8, int(y * r) + 4), 0, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
        for k, name in enumerate(names):
            b = (who.boxes[i, k] * r).astype(int)
            cv2.rectangle(v, tuple(b[:2].tolist()), tuple(b[2:].tolist()), colours[k], 2 if who.seen[i, k] else 1)
            cv2.putText(v, name if who.seen[i, k] else name + "?", (int(b[0]) + 3, int(b[3]) - 5), 0, 0.5, colours[k], 1, cv2.LINE_AA)
        cv2.putText(v, "%.2f s" % t, (tile - 80, 20), 0, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
        tiles.append(v)
    while len(tiles) % 3:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(path, np.vstack([np.hstack(tiles[k:k + 3]) for k in range(0, len(tiles), 3)]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip"); ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--people", help='"x,y x,y": a point on Tori, then on Uke, in the first frame')
    ap.add_argument("--solo", action="store_true", help="one person (ukemi, a kata alone)")
    ap.add_argument("--at", action="append", metavar='"SECONDS WHO x0,y0,x1,y1"',
                    help="where tori or uke is at a moment, in the clip's pixels, when the tracking has it wrong (repeat)")
    ap.add_argument("--track-only", action="store_true", help="stop after OUT.track.jpg, who is where")
    ap.add_argument("--focal", type=float, help="focal length in pixels of the clip, if known")
    a = ap.parse_args()
    models.fetch()
    shots, fps = frames(a.clip, a.start, a.end, a.fps)
    h, w = shots[0][1].shape[:2]
    detect = models.Detector()
    dets = [detect(img) for _, img in shots]
    cam = camera.Tracker((w, h))
    for (_, img), d in zip(shots, dets):
        cam.add(img, d)
    view = cam.solve(a.focal)
    print("%d frames at %.1f fps, %dx%d; focal %.0f px (%s), camera turned %.1f deg, off by %.1f px" % (
        len(shots), fps, w, h, view["focal"][0], view["focal_from"],
        np.degrees(np.arccos(np.clip((np.trace(view["R"][-1]) - 1) / 2, -1, 1))), np.nanmedian(view["residual_px"])), flush=True)
    if view["lost"]:
        print("the background was lost at %s s: a cut in the clip? Capture each side on its own."
              % ", ".join("%.2f" % shots[i][0] for i in view["lost"][:8]), flush=True)
    points = [tuple(float(v) for v in p.split(",")) for p in a.people.split()] if a.people else None
    boxes = choose(dets[0], points)
    if a.solo:
        boxes = boxes[:1] if points else [max(dets[0], key=lambda d: d[3] - d[1])[:4]]
    if len(boxes) < 2 and not a.solo:
        raise SystemExit("only one person in the first frame (--solo if that is right)")
    n, m = len(shots), len(boxes)
    names = ["tori", "uke"][:m]
    times = [t for t, _ in shots]
    keys = key_boxes(a.at, names, times)
    asked = np.concatenate([np.ravel(boxes)] + [np.r_[k, i, b] for k in range(m) for i, b in sorted(keys[k].items())])
    kept, known = os.path.splitext(a.out)[0] + ".who.npz", None
    if os.path.exists(kept):
        o = np.load(kept)
        if str(o["clip"]) == os.path.basename(a.clip) and np.array_equal(o["times"], times) and o["asked"].shape == asked.shape and np.allclose(o["asked"], asked, atol=0.5):
            known = {x: o[x] for x in People.KEEP}
    who = People(shots, fps, dets, boxes, keys, view, models.Outliner, detect, known, say=lambda x: print(x, flush=True))
    # Whoever passes behind the other may come out with the other's name. Places given by hand are believed instead.
    if m == 2 and not a.at and namesmod.wrong_way(who.boxes, who.seen):
        fix = namesmod.put_right(who.low > 0, who.boxes, who.seen, who.sure)
        if fix:
            print("Tori is the one on the mat at the end: the two got each other's names at %.2f s; following them again" % times[fix[0]], flush=True)
            follow = lambda keys: People(shots, fps, dets, boxes, keys, view, models.Outliner, detect, None, say=lambda x: print(x, flush=True))
            first, who, known = who, follow(fix[1:]), None
            # Followed right up to a wrong frame, the names change over where they really did: once more, from there.
            t, left = namesmod.exchange(who.low > 0)
            if left > namesmod.LEFT and t != fix[0]:
                fix = namesmod.put_right(first.low > 0, first.boxes, first.seen, first.sure, t)
                if fix:
                    print("no, at %.2f s; once more" % times[t], flush=True)
                    other = follow(fix[1:])
                    if namesmod.exchange(other.low > 0)[1] < left and not namesmod.wrong_way(other.boxes, other.seen):
                        who, left = other, namesmod.exchange(other.low > 0)[1]
            if left > namesmod.LEFT:
                print("around %.2f s it is not sure who is who: look, and say where they are (\"at\")" % times[namesmod.exchange(who.low > 0)[0]], flush=True)
        if namesmod.wrong_way(who.boxes, who.seen):
            print("TORI IS ON THE MAT AT THE END and Uke is not: if they are the wrong way round, swap them in \"people\", or say where one is after they pass (\"at\")", flush=True)
    if m == 2:
        alone = namesmod.left_out(dets, who.boxes, who.seen, who.low > 0, (w, h))
        if len(alone) > 1:
            print("SOMEBODY HAS NO NAME while the two are on one body, or one is only guessed at. If it is Tori (or Uke), say so in the recipe (one is enough):", flush=True)
            for i, b in alone[:6]:
                print('  "at": ["%.2f tori %s"]' % (times[i], ",".join("%.0f" % v for v in b)), flush=True)
    if known is None:
        np.savez_compressed(kept, clip=os.path.basename(a.clip), times=times, asked=asked, **{x: getattr(who, x) for x in People.KEEP})
    boxes, seen = who.boxes, who.seen
    sheet = os.path.splitext(a.out)[0] + ".track.jpg"
    track_sheet(sheet, shots, who, names, 0.25 if times[-1] - times[0] < 12 else 0.5)
    for k in range(m):
        gaps, t = [], 0
        while t < n:
            if not seen[t, k]:
                e = t
                while e + 1 < n and not seen[e + 1, k]:
                    e += 1
                gaps.append("%.2f-%.2f" % (times[t], times[e]))
                t = e
            t += 1
        if gaps:
            print("%s is not seen, only guessed at: %s s" % (names[k], ", ".join(gaps)))
    print("who is where, to check: %s" % sheet, flush=True)
    if a.track_only:
        return
    # Every person-frame has room for READINGS readings; the first is of the picture as it is.
    FIELDS = {"shape": 45, "params": 204, "cam_t": 3, "kp3d": (70, 3), "kp2d": (70, 2)}
    shape = lambda v: (n, m, READINGS) + (v if isinstance(v, tuple) else (v,))
    data = {x: np.zeros(shape(v), np.float32) for x, v in FIELDS.items()}
    data.update(have=np.zeros((n, m, READINGS), bool), roll=np.zeros((n, m, READINGS), np.float32), fit=np.zeros((n, m, READINGS), np.float32),
                box=boxes.astype(np.float32), detected=seen)
    common = dict(clip=os.path.basename(a.clip), size=np.array([w, h]), fps=fps, times=np.array(times), R=view["R"],
                  focal=view["focal"], focal_from=view["focal_from"], residual_px=view["residual_px"], sure=who.sure)
    # What an earlier run read in the same box of the same frame, whole or stopped halfway, holds.
    partial = a.out + ".partial.npz"
    for old in (partial, a.out):
        if not os.path.exists(old):
            continue
        o = np.load(old)
        if str(o["clip"]) != os.path.basename(a.clip) or "have" not in o or o["have"].shape[1] != m or o["have"].shape[2] > READINGS:
            continue
        for i in range(n):
            at = np.nonzero(np.abs(o["times"] - times[i]) < 1e-3)[0]
            if len(at) == 0 or abs(o["focal"][at[0]] / view["focal"][i] - 1) > 0.01:
                continue
            for k in range(m):
                if not data["have"][i, k].any() and np.abs(o["box"][at[0], k] - boxes[i, k]).max() < 1.5:
                    for x in [*FIELDS, "have", "roll", "fit"]:
                        data[x][i, k, :o[x].shape[2]] = o[x][at[0], k]
    body = []
    clock = [time.time(), 0]

    def read(i, k, c, img, roll=0.0):
        if not body:
            body.append(models.Body())
            clock[0] = time.time()
        r = body[0](img, boxes[i, k], view["focal"][i], roll)
        for x, y in (("shape", "shape"), ("params", "model_params"), ("cam_t", "cam_t"), ("kp3d", "kp3d"), ("kp2d", "kp2d")):
            data[x][i, k, c] = r[y]
        data["have"][i, k, c], data["roll"][i, k, c] = True, roll

    def progress(done, of, what):
        if done % 10 == 0 or done == of:
            np.savez(partial, **common, **data)
            each = (time.time() - clock[0]) / done
            print("%s %d/%d, %.1f s each, %.0f min left" % (what, done, of, each, each * (of - done) / 60), flush=True)

    todo = [(i, k) for i in range(n) for k in range(m) if not data["have"][i, k, 0]]
    for q, (i, k) in enumerate(todo, 1):
        read(i, k, 0, shots[i][1])
        progress(q, len(todo), "reading bodies")

    def judge():
        for i in range(n):
            masks = [who.mask(i, k) > 0 for k in range(m)]
            for k in range(m):
                others = np.any([masks[q] for q in range(m) if q != k] or [np.zeros((h, w), bool)], axis=0)
                for c in np.nonzero(data["have"][i, k])[0]:
                    data["fit"][i, k, c] = readings.fits(data["kp2d"][i, k, c], masks[k], others)
    judge()
    # Where that does not convince, the person is looked at again alone in the room, and turned upright
    # as they were in the frames around it that do convince.
    again = []
    for k in range(m):
        bad = readings.doubtful(data["fit"][:, k, 0], data["kp3d"][:, k, 0], data["cam_t"][:, k, 0], view["R"], fps)
        good = np.nonzero(~bad)[0]
        for i in np.nonzero(bad)[0]:
            near = good[np.argmin(np.abs(good - i))] if len(good) else i
            again += [(i, k, 1, 0.0), (i, k, 2, round(readings.lean(data["kp2d"][near, k, 0]) / 15) * 15.0 or 180.0)]

    def look_again(what, at):
        at, clock[:] = [x for x in at if not data["have"][x[0], x[1], x[2]]], [time.time(), 0]
        for q, (i, k, c, roll) in enumerate(at, 1):
            read(i, k, c, who.alone(i, k), roll)
            progress(q, len(at), what)
        judge()
    look_again("looking again", again)
    # Somebody rolling is the right way up in none of these for long: where still nothing fits, from all sides.
    again = []
    for k in range(m):
        for i in readings.unread(data["have"][:, k], data["fit"][:, k], data["kp3d"][:, k], data["cam_t"][:, k], view["R"], fps):
            again += [(i, k, 2 + q, (data["roll"][i, k, 2] + 90.0 * q + 180) % 360 - 180) for q in (1, 2, 3)]
    look_again("from all sides", again)
    np.savez_compressed(a.out, **common, **data)
    if os.path.exists(partial):
        os.remove(partial)
    print(a.out)


if __name__ == "__main__":
    main()
