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
distance: 0 is the same movement. A name is given below 0.25, and for films also when one name has a clear lead: it is fairly near (0.5)
and at most 0.85 of the way to the second; with at most 0.9 of the way it is "probably" that. An attack is looked at in two ways, and its number is how far it is behind the likest: when the two ways agree it is
named, with "probably" unless the lead is clear (1.5). Otherwise the answer is "not known", and the list says what it is least unlike.

## How good it is (2027-01-01): a name when it is clear, else the first three

Two series: seven techniques against katatedori by three pairs (`captures/recipes/tw1a_*`, `tw1b_*`, `tw1w_*`), and six against shomenuchi by two teachers
(`tw7y_*`, `tw7w_*`). Each round is named by everything but its own people's rounds, whatever the attack.

- The right name is nearest for 27 of 35: 19 of 23 in the first series (12 of 14 throws, 7 of 9 pins), 8 of 12 in the second, which was filmed from farther
  off, has one other teacher to go by, and was first seen after the method was fixed (then 7 of 12). It is among the first three for 34.
- The distance between the two people matters more than how they are compared: when a grip began to put the bodies' depth right (`find_links` in
  `tools/mocap/solve.py`), the same rounds went from 23 to 27, the pins of the first series from 4 to 7 of 9, with nothing changed here.
- What did not help the pins: reading the hands close up (in the grips they are blurred or hidden, and fewer than half could be read in the largest film), and
  comparing only the end of the movement. Both were tried before the depth was put right.
- With two pairs it was 8 of 11, with three 19 of 23. But the second series cost the first three rounds before the depth was put right: more names are also more to mistake it for.
- Two of the third pair's rounds were first wrong because Tori and Uke had got each other's names in the capture as one passed behind the other. That is now noticed
  (`tools/mocap/names.py`), and it is the first thing to check when a round is unlike all others of its name.
- Four of the names were first given wrongly, and kokyunage then failed: **the first three techniques of this series are done in turn, then again on the
  other side**, while the rest have their two sides after each other. Never name by order without comparing the same round in two films.
- **The lead over the second says whether the name can be trusted, the distance hardly does** (films are all 0.3 to 0.8 from each other). Of 37 filmed
  rounds (two more of shihonage since) the 17 with the clearest lead are all right, while by distance the first wrong one is the ninth. With the limits above 10 of 37 are
  named, all rightly. With a round's own name taken out of the library, so that it is something never seen, 3 of 37 are still named, wrongly of course. The limits
  were chosen on these same rounds, so expect a little worse.
- Learning what tells the names apart (a linear discriminant over the same distances) was worse for techniques, 21 to 24 of 37 against 29. Adding it to the
  nearest film, which helps with attacks, does not help here either: 28 to 36 of 49 against 34, by how it is done.
- With Tsuzukiwaza 2 and 4 in, 79 rounds: 21 are named rightly, 1 wrongly, 6 are "probably" and right, 51 not known; the right name is among the first three for 69.
  Zenponage and kirikaeshi are taken for each other: both end in a throw forwards.
- With Tsuzukiwaza 3 in as well, 91 rounds, and everything captured again with the camera's turning followed along bare walls too (2027-01-02, `docs/video-capture.md`):
  25 named rightly, 1 wrongly, 12 "probably" and right, 4 "probably" and wrong, 49 not known, 82 among the first three. Before they were captured again it was 22, 2, 9, 2, 56 and 82.
- "Probably" came later, with 49 filmed rounds: the nearest name is right for 34, and for 21 of the 24 with at most 0.9 of the way to the second. **It cannot tell
  a technique it has never seen**: with the right name taken out of the library, 15 of the 49 still get a name, 2 of them without the "probably".
- The attack was found in 2 of 14 with the catalogue, one still pose for each attack: Uke reaching for a wrist passes through something like a punch.

### Attacks, from films of them

So attacks are now learned from films: the movement from half a second before Uke's hand first touches Tori to a third of a second after, run beside
the same stretch of every filmed attack (`attack_by_films`). A second way learns from all films at once what tells the attacks apart (`Traits`, a linear
discriminant over the touch and half a second after it), and the two are added up (`attack_by_both`). Eleven attacks, each by two teachers or more, a person's own rounds never used to name that person's:

| Attack | Nearest is right |
|---|---|
| mae_geri | 6 of 7 |
| katatedori | 24 of 27 |
| ryotedori | 19 of 23 |
| ryokatadori | 8 of 11 |
| ushiro_katatedori | 19 of 26 |
| shomenuchi | 11 of 16 |
| morotedori | 20 of 30 |
| yokomenuchi | 10 of 22 |
| katadori_menuchi | 3 of 9 |
| chudan_tsuki | 5 of 17 |
| ushiro_ryokatadori | 2 of 8 |

127 of 196 (2027-01-02). The same films gave 133 before they were captured again with a better camera. Neither number is that sure: changing a little when a hand counts
as touching gives anything from 127 to 135, so a difference of five or so says nothing. It was 127 of 184 before Tsuzukiwaza 3, 102 of 159 before the captures took account of who is the taller (`docs/video-capture.md`); then the closest film alone had 89 and the
traits alone 94. They are wrong about different films, so together they are better, and for both teachers. Morotedori and ryotedori were never right while there was one teacher or a few short clips of them to go by; more films, and
clips that go on for a second after the touch, did that.

**How sure**: the two ways agree on 111 of 196, 91 rightly. With a clear lead besides (25) the plain name is given, 24 times rightly; the other 86 are "probably ...",
67 rightly. The limit for a clear lead was chosen on these same films.

Attacks from behind are hard: Uke takes the wrist in front and is behind only later, or comes from behind to begin with, and no two films do it alike.
Punches are taken for grips, since Tori's hand meets the fist.

**From the front or from behind** (`SIDES`): ryokatadori and ushiro_ryokatadori are the same grip, and are now told apart by whether Tori's back is to Uke in the
half second after the touch, whatever film is nearest. That took the two from 6 to 11 of 19 when it was made; with the films since, and both ways added up, it is
10 of 19, all from the front.

What to expect of films not seen before is less than the table says:

- 32 clips captured after the comparison was fixed: 21 nearest right.
- 12 more (four morotedori, and eight of ushiro_ryokatadori, which had never been filmed): 2 nearest right, none of the eight, and of the four given a
  "probably" two were wrong. The rule for front and behind was made after seeing that.
- 12 more of ushiro_katatedori (Tsuzukiwaza 2, six techniques by two teachers). With only older films to go by: the attack nearest right for 8, the technique for 3, and among
  the first three for 6; one got a wrong plain name (kotegaeshi called kokyunage). With the other teacher's round of the same technique in as well: 10, 7 and 11, none wrongly named.
  So a technique is mostly known once somebody else has been seen doing it from the same attack.
- 12 more of ryotedori (Tsuzukiwaza 4, each a technique), the first after the two ways were added up: the attack nearest right for 7, the technique for 5, and
  among the first three for 11. None of the 12 attacks or techniques got a plain name that was wrong but one, a zenponage called kirikaeshi.
- 13 more of punches and kicks (Tsuzukiwaza 9): none of six punches, five of seven kicks, an attack never filmed before (the other teacher's films were enough).
  Adding the two ways up was decided after seeing these.

Tried without gain: comparing longer after the touch; the traits of Uke's hands and feet alone; taking which way each faces from shoulders and hips instead of knees (a steadier direction, but 68 to 74 right
against 76, the more it counted the worse).

Script motions are still named by the catalogue.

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
