#!/usr/bin/env python3
"""A clip -> a movement in Kamae, from a recipe that says which clip and what was put right by hand
(docs/video-capture.md).

  python3 tools/capture.py captures/recipes/iriminage.json [more recipes | --all]
          [--track]     stop at the boxes: look at captures/build/<slug>.track.jpg first
          [--solve]     only the last step again, from what is captured already (seconds)
          [--mp4]       the overlay as a film too, not only a sheet

The recipe:
  {"name": "Iriminage", "source": "who, where from, licence",
   "clip": "iriminage.mpg",            in captures/clips/, or a path; clips stay out of the repository
   "start": 0, "end": 5.4, "fps": 12.5,
   "people": [[340, 250], [270, 200]], a point on Tori, then on Uke, in the first frame; or "solo": true
   "at": ["2.56 uke 198,190,356,328"], where the tracking is wrong
   "phases": [[0, "Hanmi"], [1.2, "Kuzushi"]], seconds from the start of the capture
   "uke_hakama": true, "swap": false, "smooth": 5, "focal": null,
   "tilt": 4,                          degrees the camera looks down, if the solve has it wrong
   "film_tilt": 5,                     how far down the camera looks in most of its film: for the clip too, unless its picture says otherwise
   "heights": [178, 171],               cm, Tori and Uke, when you know them
   "uke_height": 0.96,                  or only Uke's next to Tori's; else each clip judges for itself
   "weapons": {"tori": "bokken", "uke": "jo"},    what they hold in both hands (a bokken with the right hand in front)
   "hands": false}                     do not look at the hands close up (three times as quick)

Writes captures/<slug>.json (the movement) and captures/build/<slug>.overlay.jpg (it, over the clip).
"""
import argparse
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTURES = os.path.join(ROOT, "captures")
MOCAP = os.path.join(ROOT, "tools", "mocap")
KEYS = {"name", "source", "clip", "start", "end", "fps", "people", "solo", "at", "phases", "uke_hakama", "swap",
        "smooth", "focal", "tilt", "film_tilt", "heights", "uke_height", "note", "attack", "technique", "by", "hands", "weapons"}


def commands(recipe, slug, clip, a):
    r = recipe
    npz = os.path.join(CAPTURES, "build", slug + ".npz")
    out = os.path.join(CAPTURES, slug + ".json")
    cap = [os.path.join(MOCAP, "capture.py"), clip, npz, "--fps", str(r.get("fps", 15))]
    for k in ("start", "end", "focal"):
        if r.get(k) is not None:
            cap += ["--" + k, str(r[k])]
    if r.get("people"):
        cap += ["--people", " ".join("%g,%g" % tuple(p) for p in r["people"])]
    if r.get("solo"):
        cap += ["--solo"]
    for x in r.get("at", []):
        cap += ["--at", x]
    solve = [os.path.join(MOCAP, "solve.py"), npz, out, "--name", r["name"], "--source", r.get("source", "")]
    if r.get("tilt") is not None:
        solve += ["--tilt=%g" % r["tilt"]]
    if r.get("film_tilt") is not None:
        solve += ["--film-tilt=%g" % r["film_tilt"]]
    if r.get("heights"):
        solve += ["--heights"] + ["%g" % (x / 100) for x in r["heights"]]
    if r.get("uke_height"):
        solve += ["--uke-height", "%g" % r["uke_height"]]
    if r.get("smooth"):
        solve += ["--smooth", str(r["smooth"])]
    if r.get("swap"):
        solve += ["--swap"]
    if r.get("uke_hakama"):
        solve += ["--uke-hakama"]
    for t, name in r.get("phases", []):
        solve += ["--phase", "%g %s" % (t, name)]
    near = [] if r.get("hands") is False else [[os.path.join(MOCAP, "hands.py"), clip, npz]]
    if r.get("weapons"):
        sticks = [os.path.join(MOCAP, "weapons.py"), clip, npz, "--sheet", os.path.join(CAPTURES, "build", slug + ".weapons.jpg")]
        for who, kind in r["weapons"].items():
            sticks += ["--" + who, kind]
    else:
        solve += ["--no-weapons"]
    over = [os.path.join(MOCAP, "overlay.py"), clip, out, os.path.join(CAPTURES, "build", slug + ".overlay.jpg")]
    if near:
        over += ["--hands", os.path.join(CAPTURES, "build", slug + ".hands.jpg")]
    if a.mp4:
        over += ["--mp4", os.path.join(CAPTURES, "build", slug + ".overlay.mp4")]
    if a.track:
        return [cap + ["--track-only"]]
    return ([] if a.solve else [cap] + near) + ([sticks] if r.get("weapons") else []) + [solve, over]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recipes", nargs="*"); ap.add_argument("--all", action="store_true")
    ap.add_argument("--track", action="store_true"); ap.add_argument("--solve", action="store_true"); ap.add_argument("--mp4", action="store_true")
    a = ap.parse_args()
    recipes = sorted(glob.glob(os.path.join(CAPTURES, "recipes", "*.json"))) if a.all else a.recipes
    if not recipes:
        ap.error("which recipe? (or --all)")
    os.makedirs(os.path.join(CAPTURES, "build"), exist_ok=True)
    failed = []
    for path in recipes:
        slug = os.path.splitext(os.path.basename(path))[0]
        print("== %s" % slug, flush=True)
        r = json.load(open(path))
        unknown = set(r) - KEYS
        clip = next((c for c in (os.path.join(CAPTURES, "clips", r["clip"]), r["clip"]) if os.path.exists(c)), None)
        if unknown or clip is None:
            print("FAILED: " + ("the recipe says %s, which means nothing" % ", ".join(sorted(unknown)) if unknown else
                                "%s is not in captures/clips/" % r["clip"]))
            failed.append(slug)
            continue
        for c in commands(r, slug, clip, a):
            if subprocess.run([sys.executable] + c).returncode:
                print("FAILED at %s" % os.path.basename(c[0]))
                failed.append(slug)
                break
    if failed:
        sys.exit("FAILED: " + ", ".join(failed))


if __name__ == "__main__":
    main()
