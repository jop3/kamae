# Capturing a movement from video

A clip goes in; two figures come out that move as the people in it moved, frame by frame, on a mat
you can walk round, zoom into, slow down and mirror, and whose moments can be saved as ordinary
poses to make variations of. Nothing is posed by hand and nothing between two moments is invented.

This is the way to put a filmed technique into Kamae. Writing a technique script
(`docs/technique-scripts.md`) is for techniques nobody has filmed, or for a clean handout version.

## Once

```sh
pip install -r tools/mocap/requirements.txt
```

The first capture downloads 3.9 GB of models to `~/.cache/kamae` (`KAMAE_MODELS` to put them elsewhere).
They are not part of this repository:

| Model | What for | Licence |
|---|---|---|
| SAM 3D Body (Meta), ONNX export | the body in each frame, hidden parts guessed | SAM License: commercial use allowed, no military use, licence travels with the weights |
| MHR (Meta) | the skeleton it speaks in | Apache 2.0 |
| SAM 2.1 tiny (Meta), ONNX export with its memory | following each person's outline | Apache 2.0 |
| YOLOX-m HumanArt (OpenMMLab) | finding people | Apache 2.0 |

## A clip

1. Put the clip in `captures/clips/` (never committed) and write `captures/recipes/<slug>.json`. The
   fields are listed in `tools/capture.py`. One recipe is one continuous shot: a cut in the clip is
   two recipes. `people` is a point on Tori and one on Uke in the first frame.
2. `python3 tools/capture.py captures/recipes/<slug>.json --track` (about 7 s a frame on four CPU cores). Look at
   `captures/build/<slug>.track.jpg`: Tori's outline orange, Uke's blue, a thick box where they are seen, a thin
   one with `?` where they are only guessed at. **This decides whether the capture is any good**, and it
   is usually right by itself. Where it is not (the outline on somebody else, or on half a person), read the
   right box off the sheet (the scale along its edges is in the clip's own pixels) and give it:
   `"at": ["2.56 uke 198,190,356,328"]`. One is often enough: it is remembered from there on.
3. `python3 tools/capture.py captures/recipes/<slug>.json`. About 6 s per person and frame on four CPU cores, and
   twice more for the frames that need a second look (a 5 s clip at 12.5 fps: half an hour with step 2); with a GPU build of
   ONNX Runtime a small part of that. It can be stopped and goes on where it was.
4. Look at `captures/build/<slug>.overlay.jpg`: the figures drawn over the clip from the clip's own
   camera, and from the side. Changing `phases`, `smooth` or who wears what needs only `--solve` (seconds).

## Watching and working with it

- `GODOT=… python3 tools/gallery.py` puts every capture first on the gallery page. In 3D: **Clip's camera**
  looks from where the clip was filmed; **Clip** puts the clip in the corner, then over the figures;
  turn, zoom, ¼ speed, frame by frame, **Mirror**, hide either figure.
- In the tool, the panel's **From video**: load, scrub, the clip's camera, and **Make poses and a
  sequence**, which saves the phases as poses in time with the clip. Those are ordinary poses: change them, attach
  grips, retime them. The capture stays as filmed.
- As a film with the tool's own rendering:
  `godot --path . --write-movie out.avi --fixed-fps 30 -- --render-capture captures/<slug>.json --camera clip|side|front`

## How it works

Movements are smooth, and people do not jump from one place to another: that is used three times.

- **Who is where** (`people.py`, `follow.py`, `room.py`). Each person's outline is followed from frame to frame by
  a network that remembers what they looked like. Whoever is in front comes out right; for the other, the one in
  front is painted out with the room behind them, taken from frames where they stood elsewhere, and people
  are looked for again. How tall people look against how low their feet are says where on the mat each stands, and of all that is found the one
  chain is kept that a person could have walked, near their partner. Somebody in the background is metres
  away, however close in the picture, and is never it.
- **What they do** (`models.Body`, `readings.py`). The body model reads every person on every frame. Where its body does not lie on the
  person's outline, or is not one they could have moved into, they are read again alone in the empty room, and
  turned upright. Of all readings the chain is taken that lies on the person and moves as a body
  does; where none does, they count as hidden.
- **The movement** (`solve.py`). One movement is made of it: one build per person; rotations smoothed, going on through what is hidden; up and the
mat from the feet; Kamae's skeleton given that person's proportions; and each path over the mat solved
at once so that the figures lie over their pictures, touch the mat, do not slide on planted feet, and
hands that hold an arm are at the arm. `tests/test_mocap.py` holds the arithmetic to made-up
movements that are known; `tests/test_capture.gd` holds the tool to the file, bone for bone.

## What it cannot do

- **Depth is weaker than the picture.** Seen from the clip's camera the figures match it; how far
  they are apart along the line of sight is worked out from size and the mat, and can be 10–30 cm off.
  The lens is guessed unless `focal` is given.
- **Techniques on the knees are placed less surely.** Standing people say which way is up; kneeling ones hardly do,
  so the camera's tilt is then a guess. If the figures float, sink or drift apart in depth, give `tilt`.
- **What nobody can see is a guess**, a likely one: the solve says when a person was hidden, and for how many frames.
- **Grips are near, not exact**: fingers come from a body model at this size of picture. For a handout,
  make poses and attach the grip.
- **Weapons are not captured.**
- **The camera may turn and zoom, not walk.** A walking camera shows as people gliding.
- **Two cameras are not combined**, though two captures of the same technique can be compared.

## The file

`captures/<slug>.json`: `format` 1, `kind` "capture", `name`, `source`, `clip` {`file`, `start`, `size`}, `fps`,
`frames`, `duration`, `characters`, `figures` (per character `scale`, `hakama`, `offsets`: every bone's place in
its parent, before scale), `bones`, `moving` (["Hips"]), `phases` [{`pose`, `t`}], `camera` {`position`, `rotation` per
frame (xyzw, looking along −z), `focal` per frame in the clip's pixels}, `quality`, and `data`: base64 little-endian float32, a header
[fps, frames, characters, bones], then per frame and character the ground position (3), a rotation (4), every bone's rotation in its
parent (4 each) and the hips' height over the ground position, before scale (3).
