#!/usr/bin/env python3
"""Builds a browsable page of every technique script: techniques/build/gallery/index.html with
its media beside it (the video, a poster still, the contact sheet, and the video comparison where
a script was built against a clip). Run after tools/technique.sh has built the techniques:

    python3 tools/gallery.py            # -> techniques/build/gallery/

Captures (captures/*.json, from tools/capture.sh) come first, played in 3D beside their own clip
when the clip is at hand (captures/clips/, or CAPTURE_CLIPS=dir); they need GODOT for the figures.

The page is self-contained (relative links only), so it opens from disk or can be published as is.
Needs ffmpeg for the posters and the smaller contact sheets.
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TECH = os.path.join(ROOT, "techniques")
BUILD = os.path.join(TECH, "build")
OUT = os.environ.get("GALLERY_OUT") or os.path.join(BUILD, "gallery")
CAPTURES = os.environ.get("CAPTURES_DIR") or os.path.join(ROOT, "captures")
CLIPS = os.environ.get("CAPTURE_CLIPS") or os.path.join(CAPTURES, "clips")
ONLY = [x for x in os.environ.get("GALLERY_ONLY", "").split(",") if x]   # slugs, for a trial page
ATTACKS = json.load(open(os.path.join(ROOT, "data", "attacks.json")))["attacks"]


def slug(text):
    # As PoseFile.slugify: accents come off the letter rather than taking it with them
    # ("Över" is "over", "Sätt" is "satt").
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def phase_starts(seq):
    """When each step is fully reached, as Sequence.step_start does."""
    starts, t = [], 0.0
    for i, step in enumerate(seq["steps"]):
        if i > 0:
            t += float(step.get("transition", 0.0))
        starts.append(t)
        t += float(step.get("hold", 0.0))
    return starts


def attack_of(script):
    for phase in script.get("phases", []):
        for move in phase.get("do", []):
            if "attack" in move:
                entry = ATTACKS.get(move["attack"], {})
                return entry.get("names", {}).get("short", move["attack"]), entry.get("names", {}).get("english", "")
    return "", ""


def collect():
    items = []
    for name in sorted(os.listdir(TECH)):
        if not name.endswith(".json"):
            continue
        script = json.load(open(os.path.join(TECH, name)))
        s = slug(script.get("name", name[:-5]))
        if ONLY and s not in ONLY:
            continue
        build = os.path.join(BUILD, s)
        video = os.path.join(build, s + ".mp4")
        seq_path = os.path.join(build, "sequences", s + ".json")
        if not (os.path.exists(video) and os.path.exists(seq_path)):
            print("skipped (not built with video):", name, file=sys.stderr)
            continue
        seq = json.load(open(seq_path))
        saved = [p for p in script["phases"] if p.get("save", True)]
        starts = phase_starts(seq)
        stills = os.path.join(build, "stills")
        view = "view" if os.path.exists(os.path.join(stills, f"{s}_{slug(saved[0]['name'])}_view.png")) else "side"
        # The poster is the phase where the technique happens: the kake if there is one.
        key = next((p for p in saved if p["name"].lower() in ("kake", "osae")), saved[len(saved) // 2])
        items.append({
            "slug": s, "script": script, "file": name, "build": build, "video": video,
            "phases": [(p["name"], starts[i] if i < len(starts) else 0.0) for i, p in enumerate(saved)],
            "duration": starts[-1] + float(seq["steps"][-1].get("hold", 0.0)),
            "poster": os.path.join(stills, f"{s}_{slug(key['name'])}_{view}.png"),
            "sheet": os.path.join(build, "contact_sheet.png"),
            "compare": os.path.join(build, "compare_with_video.png"),
            "attack": (script["label"], "") if script.get("label") else attack_of(script),
            "ukemi": name.startswith("ukemi_"),
            "viewer": os.path.join(build, "viewer"),
        })
    # The falls first (Uke on his own, every kind the techniques use), then the techniques.
    return [it for it in items if it["ukemi"]] + [it for it in items if not it["ukemi"]]


def collect_captures():
    out = []
    for name in sorted(os.listdir(CAPTURES)) if os.path.isdir(CAPTURES) else []:
        s = name[:-5]
        if not name.endswith(".json") or (ONLY and s not in ONLY):
            continue
        d = json.load(open(os.path.join(CAPTURES, name)))
        if d.get("kind") != "capture":
            continue
        clip = os.path.join(CLIPS, d["clip"]["file"])
        out.append({"slug": "capture_" + s, "file": name, "data": d, "clip": clip if d["clip"]["file"] and os.path.exists(clip) else None})
    return out


def build_captures(captures):
    media = os.path.join(OUT, "media")
    os.makedirs(media, exist_ok=True)
    for it in captures:
        d, s = it["data"], it["slug"]
        work = os.path.join(BUILD, s)
        figures = [os.path.join(work, cid + ".glb") for cid in d["characters"]]
        newest = max(os.path.getmtime(os.path.join(CAPTURES, it["file"])), os.path.getmtime(os.path.join(ROOT, "tools", "export_viewer.gd")))
        if any(not os.path.exists(f) or os.path.getmtime(f) < newest for f in figures):
            subprocess.run([os.environ.get("GODOT", "godot"), "--headless", "--path", ROOT, "-s", "tools/export_viewer.gd", "--",
                            "--capture", os.path.join(CAPTURES, it["file"]), work], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        it["figures"] = {cid: figure_file(cid, f, media) for cid, f in zip(d["characters"], figures)}
        with open(os.path.join(media, s + ".motion.json"), "w") as f:
            json.dump(d, f, separators=(",", ":"))
        if it["clip"]:   # the part that was captured, small, with a keyframe often enough to scrub
            ffmpeg("-ss", str(d["clip"]["start"]), "-i", it["clip"], "-t", str(d["duration"] + 0.05), "-an", "-vf",
                   "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", "-g", "5",
                   "-movflags", "+faststart", os.path.join(media, s + ".mp4"))


def capture_cards(captures):
    e = html.escape
    cards = ['<h2 class="section" id="captures">From video</h2>'] if captures else []
    for it in captures:
        d, s = it["data"], it["slug"]
        q = d.get("quality", {})
        phases = "".join(f'<li><button type="button" class="phase" data-t="{p["t"]:.2f}"><span class="num">{i + 1}</span>'
                         f'<span class="pname">{e(p["pose"])}</span><span class="pt">{p["t"]:.1f}s</span></button></li>'
                         for i, p in enumerate(d["phases"]))
        people = [q[c] for c in d["characters"] if c in q]
        off = "; ".join(f'{"Tori" if c == "tori" else "Uke"} lies within {q[c]["overlay_error_pct_of_height"]:.1f}% of their height of the picture (median)'
                        for c in d["characters"] if c in q)
        guessed = sum(p.get("frames_guessed", 0) for p in people)
        known = off + (f"; {guessed} person-frames are guessed, one being hidden" if guessed else "")
        clip = f'media/{s}.mp4' if it["clip"] else ""
        cards.append(f'''
<article class="tech" id="{s}">
  <div class="media" data-slug="{s}" data-figures='{e(json.dumps(it["figures"]))}' data-clip="{clip}">
    <video id="v-{s}" {f'src="{clip}"' if clip else ""} controls muted playsinline preload="metadata"></video>
    <div class="modes" role="group" aria-label="How to watch"><button type="button" class="mode on" data-mode="film">Clip</button><button type="button" class="mode" data-mode="3d">3D — turn, zoom, slow</button></div>
  </div>
  <div class="text">
    <p class="attack">captured from video</p>
    <h2>{e(d["name"])}</h2>
    <ol class="phases" data-video="v-{s}">{phases}</ol>
    <p class="known"><span>How true</span> {e(known)}</p>
    <p class="meta"><code>captures/{e(it["file"])}</code> · {d["duration"]:.1f} s{(" · " + e(d["source"])) if d.get("source") else ""}</p>
  </div>
</article>''')
    return "".join(cards)


def build_media(items):
    media = os.path.join(OUT, "media")
    os.makedirs(media, exist_ok=True)
    for it in items:
        s = it["slug"]
        shutil.copyfile(it["video"], os.path.join(media, s + ".mp4"))
        ffmpeg("-i", it["poster"], "-vf", "scale=960:-2", "-q:v", "4", os.path.join(media, s + "_poster.jpg"))
        ffmpeg("-i", it["sheet"], "-vf", "scale=900:-2", "-q:v", "5", os.path.join(media, s + "_sheet.jpg"))
        it["has_compare"] = os.path.exists(it["compare"])
        if it["has_compare"]:
            ffmpeg("-i", it["compare"], "-vf", "scale=900:-2", "-q:v", "5", os.path.join(media, s + "_compare.jpg"))
        build_viewer_media(it, media)


FIGURES = {}   # md5 of a slimmed figure -> its file name under media/


def figure_file(cid, glb, media):
    """A figure's model under media/, one file for all that look the same."""
    import hashlib
    slim = glb[:-4] + ".slim.glb"
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "slim_glb.py"), glb, slim], check=True)
    digest = hashlib.md5(open(slim, "rb").read()).hexdigest()
    if digest not in FIGURES:
        base = cid if cid not in [n.split(".")[0] for n in FIGURES.values()] else f"{cid}_{digest[:8]}"
        FIGURES[digest] = base + ".gltf.json"
        # glTF as JSON with its textures beside it: the published page serves no binary models.
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "slim_glb.py"), "--gltf", slim,
                        os.path.join(media, base + ".gltf.json"), base + "_tex"], check=True)
    return FIGURES[digest]


def build_viewer_media(it, media):
    """The 3D viewer's files (tools/export_viewer.gd): the motion, and the figures, one file for
    every figure that looks the same in every technique (Tori in hakama, Uke in gi)."""
    s, v = it["slug"], it["viewer"]
    meta_path = os.path.join(v, s + ".motion.json")
    it["figures"] = None
    if not os.path.exists(meta_path):
        return
    meta = json.load(open(meta_path))
    figures = {}
    for cid in meta["characters"]:
        glb = os.path.join(v, cid + ".glb")
        if not os.path.exists(glb):
            return
        figures[cid] = figure_file(cid, glb, media)
    # The motion goes in the JSON too, base64, for the same reason.
    import base64
    meta["data"] = base64.b64encode(open(os.path.join(v, s + ".motion.bin"), "rb").read()).decode()
    with open(os.path.join(media, s + ".motion.json"), "w") as f:
        json.dump(meta, f, separators=(",", ":"))
    it["figures"] = figures


def page(items, captures=()):
    e = html.escape
    cards = []
    for n, it in enumerate(items):
        sc = it["script"]
        s = it["slug"]
        chips = "".join(
            f'<li><button type="button" class="phase" data-t="{t:.2f}"><span class="num">{i + 1}</span>'
            f'<span class="pname">{e(p)}</span><span class="pt">{t:.1f}s</span></button></li>'
            for i, (p, t) in enumerate(it["phases"]))
        attack, english = it["attack"]
        source = sc.get("source", "")
        extra = ""
        if it.get("has_compare"):
            extra += (f'<figure class="sheet"><img src="media/{s}_compare.jpg" loading="lazy" '
                      f'alt="Each phase of {e(sc["name"])} beside the matching frame of the source video">'
                      f'<figcaption>Left: the source clip at each phase\'s time. Right: the render.</figcaption></figure>')
        known = f'<p class="known"><span>Known</span> {e(sc["known"])}</p>' if sc.get("known") else ""
        if n == 0 or it["ukemi"] != items[n - 1]["ukemi"]:
            cards.append(f'<h2 class="section" id="{"ukemi" if it["ukemi"] else "techniques"}">'
                         f'{"Ukemi — falling and rolling" if it["ukemi"] else "Techniques"}</h2>')
        cards.append(f'''
<article class="tech" id="{s}">
  <div class="media" data-slug="{s}"{(" data-figures='" + e(json.dumps(it["figures"])) + "'") if it.get("figures") else ""}>
    <video id="v-{s}" src="media/{s}.mp4" poster="media/{s}_poster.jpg" controls muted playsinline preload="metadata"></video>
    {'<div class="modes" role="group" aria-label="How to watch"><button type="button" class="mode on" data-mode="film">Film</button><button type="button" class="mode" data-mode="3d">3D — turn, zoom, slow</button></div>' if it.get("figures") else ""}
  </div>
  <div class="text">
    <p class="attack">{e(attack)}{(" · " + e(english)) if english else ""}</p>
    <h2>{e(sc["name"])}</h2>
    <ol class="phases" data-video="v-{s}">{chips}</ol>
    <p class="desc">{e(sc.get("description", ""))}</p>
    {known}
    <p class="meta"><code>techniques/{e(it["file"])}</code> · {it["duration"]:.1f} s · {len(it["phases"])} phases{(" · " + e(source)) if source and not source.startswith("written from") else ""}</p>
    <details>
      <summary>Every phase, front and {"chosen view" if "view" in sc else "side"}</summary>
      <figure class="sheet"><img src="media/{s}_sheet.jpg" loading="lazy" alt="Contact sheet of every phase of {e(sc["name"])}"></figure>
      {extra}
    </details>
  </div>
</article>''')
    index = "".join(f'<li><a href="#{it["slug"]}">{e(it["data"]["name"])} (video)</a></li>' for it in captures) + "".join(f'<li><a href="#{it["slug"]}">{e(it["script"]["name"])}</a></li>' for it in items)
    falls = sum(1 for it in items if it["ukemi"])
    count = f"{len(items) - falls} techniques" + (f" · {falls} ukemi" if falls else "")
    if captures:
        count = f"{len(captures)} from video" + (" · " + count if items else "")
    cards.insert(0, capture_cards(captures))
    viewer = open(os.path.join(ROOT, "tools", "viewer.js")).read()
    about = ("<p>Those from video move as the people in the clip did, frame by frame. In 3D, look from the clip's own camera "
             "with the clip laid over the figures, or from anywhere else.</p>\n    ") if captures else ""
    return (TEMPLATE.replace("{{COUNT}}", count).replace("{{ABOUT_CAPTURES}}", about).replace("{{INDEX}}", index).replace("{{CARDS}}", "".join(cards))
            .replace("{{VIEWER_JS}}", viewer))


TEMPLATE = r'''<meta charset="utf-8">
<title>Kamae Technique Library</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Shippori+Mincho:wght@500;700&family=Zen+Kaku+Gothic+New:wght@400;500;700&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* Layout: a single reading column of techniques, each a video beside its phases, like a
   handout page; the phases are the technique's own sequence and seek the video. */
:root {
  --ground: #f1f3ee;      /* tatami-pale */
  --paper: #fbfcf9;
  --ink: #1b2130;         /* hakama indigo-black */
  --muted: #5c6472;
  --rule: #d6dbcf;
  --accent: #2c4a7c;      /* aizome */
  --belt: #b5801c;        /* the belt colour cue */
  --display: "Shippori Mincho", "Hiragino Mincho ProN", Georgia, serif;
  --body: "Zen Kaku Gothic New", "Hiragino Sans", system-ui, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --ground: #11141a; --paper: #181c24; --ink: #e8eae4; --muted: #9aa1ad; --rule: #2a303b;
  --accent: #8fb0e6; --belt: #e0b04c; color-scheme: dark } }
:root[data-theme="dark"] {
  --ground: #11141a; --paper: #181c24; --ink: #e8eae4; --muted: #9aa1ad; --rule: #2a303b;
  --accent: #8fb0e6; --belt: #e0b04c; color-scheme: dark }
body { background: var(--ground); color: var(--ink); font: 400 15px/1.6 var(--body); }
.wrap { max-width: 1120px; margin: 0 auto; padding-block: 40px 64px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }
header { display: grid; gap: 12px; padding-bottom: 28px; border-bottom: 1px solid var(--rule); }
header .kicker { font: 500 12px/1 var(--mono); letter-spacing: .12em; text-transform: uppercase; color: var(--belt); margin: 0; }
h1 { font: 700 clamp(30px, 5vw, 46px)/1.1 var(--display); margin: 0; text-wrap: balance; }
header p { margin: 0; max-width: 64ch; color: var(--muted); }
nav ul { list-style: none; padding: 0; margin: 8px 0 0; display: flex; flex-wrap: wrap; gap: 6px 14px; }
nav a { color: var(--accent); text-decoration: none; font-size: 14px; }
nav a:hover, nav a:focus-visible { text-decoration: underline; }
.section { font: 700 clamp(22px, 3vw, 30px)/1.2 var(--display); margin: 40px 0 0; padding-bottom: 8px;
  border-bottom: 2px solid var(--ink); scroll-margin-top: 16px; }
.tech { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 28px;
  padding-block: 36px; border-bottom: 1px solid var(--rule); scroll-margin-top: 16px; }
.media video { width: 100%; max-width: 100%; aspect-ratio: 16 / 9; background: #000; border-radius: 4px; display: block; }
.text { min-width: 0; display: grid; gap: 12px; align-content: start; }
.attack { margin: 0; font: 500 12px/1.3 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--belt); }
h2 { font: 700 26px/1.15 var(--display); margin: 0; text-wrap: balance; }
.phases { list-style: none; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.phase { display: inline-flex; align-items: baseline; gap: 6px; padding: 5px 10px; border: 1px solid var(--rule);
  border-radius: 999px; background: var(--paper); color: var(--ink); font: 500 13px/1.2 var(--body); cursor: pointer; }
.phase:hover { border-color: var(--accent); }
.phase:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.phase .num { font: 500 11px/1 var(--mono); color: var(--muted); }
.phase .pt { font: 400 11px/1 var(--mono); color: var(--muted); font-variant-numeric: tabular-nums; }
.phase.on { border-color: var(--accent); color: var(--accent); }
.desc { margin: 0; max-width: 62ch; }
.known { margin: 0; font-size: 13px; color: var(--muted); max-width: 62ch; }
.known span { font: 500 11px/1 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--belt); margin-right: 6px; }
.meta { margin: 0; font-size: 12px; color: var(--muted); }
.meta code { font: 400 12px/1 var(--mono); color: var(--ink); }
details summary { cursor: pointer; color: var(--accent); font-size: 14px; }
details summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.sheet { margin: 12px 0 0; }
.sheet img { width: 100%; border-radius: 3px; border: 1px solid var(--rule); }
.sheet figcaption { font-size: 12px; color: var(--muted); margin-top: 4px; }
.modes { display: flex; gap: 6px; margin-top: 8px; }
.mode { padding: 5px 12px; border: 1px solid var(--rule); border-radius: 999px; background: var(--paper);
  color: var(--ink); font: 500 13px/1.2 var(--body); cursor: pointer; }
.mode.on { border-color: var(--accent); color: var(--accent); }
.mode:focus-visible, .vbar button:focus-visible, .vbar select:focus-visible, .vbar input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.stage { position: relative; width: 100%; aspect-ratio: 16 / 9; background: #d9dbd6; border-radius: 4px; overflow: hidden; touch-action: none; }
.stage canvas { display: block; width: 100%; height: 100%; outline: none; }
.stage .note { position: absolute; right: 8px; bottom: 8px; font: 400 11px/1.3 var(--mono); color: #4a5160;
  background: rgba(255,255,255,.75); padding: 3px 6px; border-radius: 3px; pointer-events: none; }
.stage .phase-label { position: absolute; left: 10px; top: 8px; font: 700 18px/1.2 var(--display); color: #1b2130;
  background: rgba(255,255,255,.7); padding: 2px 8px; border-radius: 3px; pointer-events: none; }
.stage .phase-label:empty { display: none; }
.stage .clip { position: absolute; left: 0; bottom: 0; pointer-events: none; display: none; background: #000; object-fit: fill; }
.stage .clip[data-mode="corner"] { display: block; left: 8px; bottom: 8px; border-radius: 3px; box-shadow: 0 1px 6px rgba(0,0,0,.4); }
.stage .clip[data-mode="over"] { display: block; left: 50%; top: 0; bottom: auto; transform: translateX(-50%); opacity: .5; }
.stage .loading { position: absolute; inset: 0; display: grid; place-items: center; font: 500 14px/1.4 var(--body); color: #3a4150; }
.vbar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; margin-top: 8px; font: 400 12px/1 var(--mono); }
.vbar button, .vbar select { padding: 5px 9px; border: 1px solid var(--rule); border-radius: 6px; background: var(--paper);
  color: var(--ink); font: 500 12px/1.1 var(--body); cursor: pointer; min-width: 34px; }
.vbar button.on { border-color: var(--accent); color: var(--accent); }
.vbar input[type=range] { flex: 1 1 160px; min-width: 120px; accent-color: var(--accent); }
.vbar .time { color: var(--muted); font-variant-numeric: tabular-nums; min-width: 9ch; }
.vbar .group { display: inline-flex; gap: 4px; flex-wrap: wrap; }
footer { padding-top: 24px; font-size: 13px; color: var(--muted); max-width: 70ch; }
@media (max-width: 760px) { .tech { grid-template-columns: minmax(0, 1fr); gap: 16px; } }
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto !important; } }
</style>
<div class="wrap">
  <header>
    <p class="kicker">Kamae · {{COUNT}}</p>
    <h1>Technique library</h1>
    {{ABOUT_CAPTURES}}<p>Each technique is a short script of moves, built into poses and filmed by the Kamae posing engine. Tori wears the hakama, Uke the gi with the coloured belt. The falls come first: every kind of ukemi the techniques use, Uke on his own. Click a phase to jump the video to it. Switch a technique to 3D to walk round it: drag to turn the view, scroll or pinch to zoom, right-drag or two fingers to move it, and play it as slowly as you like or a frame at a time, forward and back.</p>
    <nav aria-label="Techniques"><ul>{{INDEX}}</ul></nav>
  </header>
  {{CARDS}}
  <footer>Rendered with Kamae from the scripts in <code>techniques/</code>. These are drafts written from descriptions and a few clips; an instructor's corrections go into the scripts.</footer>
</div>
<script>
for (const list of document.querySelectorAll('.phases')) {
  const video = document.getElementById(list.dataset.video);
  const buttons = [...list.querySelectorAll('.phase')];
  for (const b of buttons) b.addEventListener('click', () => {
    if (video.closest('.media').dataset.mode === '3d' && window.kamaeViewer) {
      window.kamaeViewer.seek(parseFloat(b.dataset.t));
      return;
    }
    video.currentTime = parseFloat(b.dataset.t);
    video.pause();
  });
  video.addEventListener('timeupdate', () => {
    let current = 0;
    buttons.forEach((b, i) => { if (video.currentTime + 0.05 >= parseFloat(b.dataset.t)) current = i; });
    buttons.forEach((b, i) => b.classList.toggle('on', i === current));
  });
}
</script>
<script type="importmap">
{"imports": {"three": "https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
             "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}
</script>
<script type="module">
{{VIEWER_JS}}
</script>
'''


def main():
    items = collect()
    captures = collect_captures()
    if not items and not captures:
        sys.exit("nothing built yet: run tools/technique.sh on the scripts first")
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    build_captures(captures)
    build_media(items)
    with open(os.path.join(OUT, "index.html"), "w") as f:
        f.write(page(items, captures))
    print(os.path.join(OUT, "index.html"), len(items), "techniques,", len(captures), "captures")


if __name__ == "__main__":
    main()
