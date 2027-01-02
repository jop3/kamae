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

The first capture downloads 4.2 GB of models to `~/.cache/kamae` (`KAMAE_MODELS` to put them elsewhere).
They are not part of this repository:

| Model | What for | Licence |
|---|---|---|
| SAM 3D Body (Meta), ONNX export | the body in each frame, hidden parts guessed; each hand close up | SAM License: commercial use allowed, no military use, licence travels with the weights |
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
   Two in white who pass in front of one another can come out with each other's names. If that leaves Tori on the mat at the end and Uke up, it is noticed
   and they are followed again (`names.py`); an exchange in a clip that stops before the fall is not, so look at who is who after they pass. Giving any `at` turns this off,
   as a technique where Tori really ends on the mat (kaeshi) needs.
   Both names can also end on one body. Then somebody beside them has none, which is noticed and printed with the `at` line that puts it right
   (once in a while it is only a bystander).
3. `python3 tools/capture.py captures/recipes/<slug>.json`. About 6 s per person and frame on four CPU cores, and
   twice more for the frames that need a second look (a 5 s clip at 12.5 fps: half an hour with step 2); with a GPU build of
   ONNX Runtime a small part of that. It can be stopped and goes on where it was.
4. Look at `captures/build/<slug>.overlay.jpg`: the figures drawn over the clip from the clip's own
   camera, and from the side; and at `<slug>.hands.jpg`: every hand close up, with the figure's fingers over it. Changing `phases`, `smooth` or who wears what needs only `--solve` (seconds).

### A long film of many techniques

`python3 tools/mocap/rounds.py film.mp4 --sheet rounds.jpg --out rounds.json` finds where two people meet, one goes down and they part (a minute or two per
minute of film), and draws a row of pictures for each. Look at them: now and then it cuts one in two, joins two, or takes a bow for a technique. Then one recipe for each round,
from just before the grip to the fall or the pin: some 14 minutes of work for 4.5 seconds at 10 frames a second.
Each round guesses how far down the camera looks, and prints it; the guesses differ by several degrees. Give every round of a film the middle one of them as
`"film_tilt": 5` and run `--solve` again. A round takes it unless its own picture comes out plainly worse with it (a quarter farther off), as where the camera was really
tilted: 16 of 152 rounds. Over those 152 the figures lie as close to their pictures as with their own guesses, and the rounds of a film stand on the same mat.
What the picture fits best is no better guide: taken alone it drove the rounds of a film further apart. `"tilt"` instead is never questioned.
A film cut together from several cameras has several tilts: take the middle one for each camera's rounds, if you can tell them apart.

### How tall they are

A single picture cannot tell a tall person far off from a short one near by, so people are taken to be 1.80 m on average. Who is the taller
of two is told by the mat they both stand on, and each clip prints it ("Uke is 0.92 as tall as Tori"). One clip is right to within a few hundredths, and
says nothing when somebody hardly stands upright in it. So when a film has several clips of the same two and they agree, give them all the usual value, `"uke_height": 0.92`.
Know their real heights? `"heights": [178, 171]` (cm, Tori and Uke) is better still, and makes every distance right too. Only `--solve` is needed after it.

## Watching and working with it

- `GODOT=… python3 tools/gallery.py` puts every capture first on the gallery page. In 3D: **Hands** goes close up on the two hands nearest each other and follows them; **Clip's camera**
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
  turned upright. Where that does not fit either, they are read from the other three sides too: in a roll nobody is the right way up for long.
  Of all readings the chain is taken that lies on the person and moves as a body
  does; where none does, they count as hidden. So do they when the reading is the other person's body over again, or is suddenly half as near again as just before. A body may turn over whole, at up to 10 radians a second or so; only how its shape changes is held to walking pace.
- **Their hands** (`hands.py`). In a picture of a whole person a hand is a few pixels, and the fingers read there are likely
  ones, not those in the film. So each hand is cut out of the clip and read again, close up, by the body model's own hand network. A hand that does not end its own arm, bends as no wrist does, or is the other's
  (in a grip) is turned down, and the movement goes on through it. The arm is then moved so that the wrist lies where it was seen. `"hands": false` in the recipe leaves this out, and takes a third of the time.
- **What they hold** (`weapons.py`, `held.py`), when the recipe names it: `"weapons": {"tori": "jo", "uke": "bokken"}`. A stick is thin,
  straight and starts at the hands, so lines from each person's hands are tried in every direction, and the chain kept that swings as a
  weapon does, and is not the other's. In space it has its real length: how short it looks says how far it points to or from the camera. Then the hands
  are closed on it as the tool's figures hold it, and the arms follow: a hand comes off only if the film plainly shows it elsewhere for a quarter of a second.
  A bokken is held with the right hand in front; along a jo the hands slide, and either end may lead. Check `captures/build/<slug>.weapons.jpg`.
- **The movement** (`solve.py`). One movement is made of it: one build per person; rotations smoothed, going on through what is hidden; up and the
mat from the feet; Kamae's skeleton given that person's proportions; and each path over the mat solved
at once so that the figures lie over their pictures, touch the mat, do not slide on planted feet, and
hands that hold an arm are at the arm; between one grip and the next the two stay within reach of each other. `tests/test_mocap.py` holds the arithmetic to made-up
movements that are known; `tests/test_capture.gd` holds the tool to the file, bone for bone.

## What it cannot do

- **Depth is weaker than the picture.** Seen from the clip's camera the figures match it; how far
  they are apart along the line of sight is worked out from size, the mat, and hands that hold the other's arm. Without a grip it can be
  10–30 cm off, in small pictures half a metre or more. A grip is seen in the picture, a third of a second or longer, and then
  trusted over the depth, which had put some pins two metres apart. Tried on 107 grips, each left out of the solve in turn
  and the others kept: the hand came within 28 cm of the arm it held on average (36 before, when a grip counted only if the depth
  agreed already), and within 41 cm for nine of ten (60).
  The lens is guessed unless `focal` is given, and so is their size: metres are right to within some 5 % (people taken to be 1.80 m), and true only with `heights` in the recipe.
- **Techniques on the knees are placed less surely.** Standing people say which way is up; kneeling ones hardly do,
  so the camera's tilt is then a guess, put right only when the figures come plainly off their pictures. If the figures float, sink or drift apart in depth, give `tilt`.
- **What nobody can see is a guess**, a likely one: the solve says when a person was hidden, and for how many frames.
- **Hands are near, fingers are not exact.** A hand that is free and large in the picture is turned the right way, open or closed as it was.
  Against another hand reader (MediaPipe, itself no truth) the fingertips of the finished figure are typically off by a quarter of a hand's
  length, 4–5 cm, in two full-HD clips. In a grip, where one hand covers the other, which finger goes where is a guess, and the
  hold can be on the wrong side of the wrist. Under about 60 pixels a hand is not worth reading. To see a grip: film in 4K or stand closer, from the side the
  fingers close on, with a fast shutter. Both whole bodies must still be in the picture: a film of hands alone is not handled.
- **A weapon behind a body is a guess**, from the hands and the frames around it, and so is the tip of a cut fast enough to blur. Which way the edge
  faces is assumed: away from the holder. A bokken in one hand or left-handed, a tanto, and a weapon taken from one by the other are not handled. The stick has to be darker than what is behind it.
- **The camera may turn and zoom, not walk.** A walking camera shows as people gliding. Its turn is read from the background; along a bare wall
  from faint stains and seams, most of whose matches are wrong, but the right ones all tell of one turn (`camera.turned`, a few tenths of a degree). When
  even that fails, the capture says at which seconds "the background was lost", and takes the camera to stand still there: do not overlook that line.
- **Two cameras are not combined**, though two captures of the same technique can be compared.

## The file

`captures/<slug>.json`: `format` 1, `kind` "capture", `name`, `source`, `clip` {`file`, `start`, `size`}, `fps`,
`frames`, `duration`, `characters`, `figures` (per character `scale`, `hakama`, `offsets`: every bone's place in
its parent, before scale), `bones`, `moving` (["Hips"]), `phases` [{`pose`, `t`}], `camera` {`position`, `rotation` per
frame (xyzw, looking along −z), `focal` per frame in the clip's pixels}, perhaps `weapons` [{`id`, `type`, `length`, `holder`, `data`: float32 per frame, the butt (3) and
the rotation (4); +y to the tip, the edge to −z}], `quality`, and `data`: base64 little-endian float32, a header
[fps, frames, characters, bones], then per frame and character the ground position (3), a rotation (4), every bone's rotation in its
parent (4 each) and the hips' height over the ground position, before scale (3).

Films in Google Drive over 10 MB cannot be fetched by the agent. `tools/small_copies.ipynb`, run in Google Colab, cuts those in the folder `kamae` into pieces
under the limit, in `kamae/small`, without coding them again.
