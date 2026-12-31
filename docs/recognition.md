# What a movement is called

```sh
python3 tools/recognize.py captures/<slug>.json    # attack, technique, and what it is most like
python3 tools/recognize.py --test                  # each technique we have, named by the others
```

A captured film and a technique script end as the same thing: two figures moving in metres. So a film is named in 3D,
not from its picture. What is compared is how far each one's hands, feet, elbows, knees, head and hips are from their own and the
other's, and how high over the mat; near distances count most, since a grip is what tells most techniques apart. The camera's
place, the direction, left or right side, height and pace fall out (`tests/test_mocap.py` checks that they do). The attack is the moment in the first half most like
one of `data/attacks.json`; the technique is the rest, run beside each known one at the pace that suits best. The number is a
distance: 0 is the same movement, and past 0.25 the answer is "not known".

## How good it is (2026-12-30): not yet

- Of the 12 scripts with another of their kind in the library, 7 are named right, 0 wrong and 5 are "not known"; the right name is among the
  first three for 11, but there are only nine names. Those named right are mostly near copies of each other, scripts built from the same phases, some
  of them on the other side. The limit of 0.25 was set on these same twelve.
- The attacks are all named right, which proves little: the scripts start from the very catalogue they are compared with.
- The one film whose technique we know, `iriminage`, is **not known**. By distance, iriminage is not among its first three.

What is missing is not a cleverer comparison but examples: every teacher does iriminage otherwise, and we
have it from one script. Tuning the comparison on so few would only fit it to them.

## Teaching it

A recipe that says what its film shows teaches it, as soon as it is captured:

```json
"attack": "shomenuchi", "technique": "iriminage"
```

Attack names are the keys of `data/attacks.json`, technique names those of `TECHNIQUES` in `tools/recognize.py`. A film is never
compared with itself, and `--test` never compares two rounds of one film (recipes with the same `clip`). Look at its `.overlay.jpg` first: a bad capture teaches the wrong thing. Films whose title or
narration says what they show are the place to start; about five to ten of each technique, by different people, is a guess at
what a first fair test needs. Hold whole teachers out when testing, not single clips, or it learns the teacher.

With some tens of films per name, a small trained network over the same distances is the next step. `data/moves.npz` holds only our own scripts; it is
made with `--learn DIR` from motions exported by `tools/export_viewer.gd`, one folder each, the attacks' named `attack_<key>`.
What is captured from other people's films stays out of git, as before.
