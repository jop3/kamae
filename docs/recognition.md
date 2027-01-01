# What a movement is called

```sh
python3 tools/recognize.py captures/<slug>.json    # attack, technique, and what it is most like
python3 tools/recognize.py --test                  # each technique we have, named by the others
```

A captured film and a technique script end as the same thing: two figures moving in metres. So a film is named in 3D,
not from its picture. What is compared is how far each one's hands, feet, elbows, knees, head and hips are from their own and the
other's, and how high over the mat; near distances count most, since a grip is what tells most techniques apart. The camera's
place, the direction, left or right side, height and pace fall out (`tests/test_mocap.py` checks that they do). The attack is known by its first touch, from films of attacks (below), or for a script the moment in the first half most like
one of `data/attacks.json`; the technique is the rest, run beside each known one at the pace that suits best. The number is a
distance: 0 is the same movement, and past 0.25 the answer is "not known".

## How good it is (2027-01-01): kinds, not yet names

The first fair test: one series, seven techniques against katatedori, by three pairs (`captures/recipes/tw1a_*`, `tw1b_*`, `tw1w_*`), each round named by
everything but its own people's rounds.

- The name, each round compared only with the other two pairs' (23 rounds, seven techniques): the right one is nearest for 19. All 14 throws (kokyunage, kirikaeshi,
  zenponage, kaitennage) are right; of the 9 pins, 5: ikkyo all three times, nikyo and yonkyo once each. The pins differ in the grip.
  Reading the hands close up (the second pair's, 40 pixels long, the largest of the three) did not help: in the grips they are blurred or hidden, and fewer than
  half could be read in ikkyo. Comparing only the end of the movement did not either (at best 5 of 9). It takes closer or sharper film.
- With two pairs it was 8 of 11: a third film of the same series did more than any change to the comparison.
- Two of the third pair's rounds were first wrong because Tori and Uke had got each other's names in the capture as one passed behind the other. That is now noticed
  (`tools/mocap/names.py`), and it is the first thing to check when a round is unlike all others of its name.
- Four of the names were first given wrongly, and kokyunage then failed: **the first three techniques of this series are done in turn, then again on the
  other side**, while the rest have their two sides after each other. Never name by order without comparing the same round in two films.
- Every distance between films is 0.4 to 0.8, so all are "not known". The limit of 0.25 fits our own scripts, not films.
- The attack was found in 2 of 14 with the catalogue, one still pose for each attack: Uke reaching for a wrist passes through something like a punch.

### Attacks, from films of them

So attacks are now learned from films: the movement from half a second before Uke's hand first touches Tori to a third of a second after, run beside
the same stretch of every filmed attack (`attack_by_films`). Seven attacks, each by two teachers, a person's own rounds never used to name that person's:

| Attack | Nearest is right |
|---|---|
| katatedori | 21 of 22 |
| yokomenuchi | 4 of 4 |
| shomenuchi | 3 of 4 |
| ryokatadori | 9 of 11 |
| chudan_tsuki | 5 of 11 |
| katadori_menuchi | 4 of 9 |
| ryotedori | 0 of 4 |

The settings were fixed after the first ten clips that are not katatedori. Of the 14 that came next 7 were right, and of the 19 after those (ryokatadori, chudan_tsuki, katadori_menuchi;
by then with more examples of each) 13; one in seven would be chance. Nearer than 0.35 the name is given: 32 right, 5 wrong. The mistakes are mostly katatedori, which has twice
the examples of any other. Script motions are still named by the catalogue.

Before that, on our own scripts:

- Of the 12 scripts with another of their kind in the library, 7 are named right, 0 wrong and 5 are "not known"; the right name is among the
  first three for 11, but there are only nine names. Those named right are mostly near copies of each other, scripts built from the same phases, some
  of them on the other side. The limit of 0.25 was set on these same twelve.
- The attacks are all named right, which proves little: the scripts start from the very catalogue they are compared with.
- The film `iriminage` is **not known**. By distance, iriminage is not among its first three.

What is missing is not a cleverer comparison but examples: every teacher does a technique otherwise, and we
have most from one script or two films. Tuning the comparison on so few would only fit it to them.

## Teaching it

A recipe that says what its film shows teaches it, as soon as it is captured:

```json
"attack": "shomenuchi", "technique": "iriminage"
```

A film of an attack alone names only `"attack"`. `"by"` says who does it ("teacher 1", never a name): `--test` then keeps all of that person's rounds out.

Attack names are the keys of `data/attacks.json`, technique names those of `TECHNIQUES` in `tools/recognize.py`. A film is never
compared with itself, and `--test` never compares two rounds of one film (recipes with the same `by` or `clip`). Look at its `.overlay.jpg` first: a bad capture teaches the wrong thing. Films whose title or
narration says what they show are the place to start; about five to ten of each technique, by different people, is a guess at
what a first fair test needs. Hold whole teachers out when testing, not single clips, or it learns the teacher.

With some tens of films per name, a small trained network over the same distances is the next step. `data/moves.npz` holds only our own scripts; it is
made with `--learn DIR` from motions exported by `tools/export_viewer.gd`, one folder each, the attacks' named `attack_<key>`.
What is captured from other people's films stays out of git, as before.
