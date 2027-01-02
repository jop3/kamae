#!/usr/bin/env bash
# Runs headless tests, then renders a screenshot under Xvfb if available.
#   GODOT=/path/to/godot tests/run.sh
set -uo pipefail
cd "$(dirname "$0")/.."
GODOT="${GODOT:-godot}"
# A script that fails to compile leaves Godot spinning in its main loop, so every run is bounded.
TIMEOUT="${TIMEOUT:-180}"
run() { timeout "$TIMEOUT" "$@"; }
mkdir -p tests/out exports && touch exports/.gdignore
run "$GODOT" --headless --import >/dev/null 2>&1
status=0
# check PATTERN command...: runs it once, shows the lines matching PATTERN, and fails the run if it
# fails or any script error is printed.
log=$(mktemp); trap 'rm -f "$log"' EXIT
check() {
  local pattern="$1" code=0; shift
  "$@" >"$log" 2>&1 || code=$?
  grep -E "$pattern|SCRIPT ERROR" "$log" || true
  if [ "$code" -ne 0 ]; then echo "FAIL (exit $code) ${*: -3}"; status=1; fi
  if grep -q "SCRIPT ERROR" "$log"; then status=1; fi
}
for t in tests/test_*.gd; do
  echo "== $t"
  check "^(PASS|FAIL|RESULT)|SCRIPT ERROR" run "$GODOT" --headless -s "$t"
done
if python3 -c "import numpy, scipy, cv2" 2>/dev/null; then
  echo "== tests/test_mocap.py"; check "^(PASS|FAIL|RESULT)" run python3 tests/test_mocap.py
else
  echo "== tests/test_mocap.py not run: needs numpy, scipy and OpenCV (tools/mocap/requirements.txt)"
fi
RUN="$GODOT"; if [ -z "${DISPLAY:-}" ] && command -v xvfb-run >/dev/null; then RUN="xvfb-run -a $GODOT"; fi
echo "== rendered stills"
rm -f tests/out/m1_flat.png tests/out/m1_transparent.png   # a render that fails must not pass on the last run's
check "screenshot" timeout "$TIMEOUT" $RUN --resolution 1600x900 -- --screenshot "$PWD/tests/out/m1_flat.png"
check "screenshot" timeout "$TIMEOUT" $RUN --resolution 1600x900 -- --screenshot-transparent "$PWD/tests/out/m1_transparent.png"
echo "== gi demo (both figures dressed, checked against tests/golden)"
rm -rf tests/out/demo && mkdir -p tests/out/demo
check "SCRIPT ERROR" timeout "$TIMEOUT" $RUN --resolution 1600x900 -- --demo-gi "$PWD/tests/out/demo/gi.png"
echo "== hakama demo (Tori in gi and hakama standing, in hanmi, in seiza and rolling, checked against tests/golden)"
check "SCRIPT ERROR" timeout "$TIMEOUT" $RUN --resolution 1600x900 -- --demo-hakama "$PWD/tests/out/demo/hakama.png"
echo "== video draft import (imports/katatedori_tenkan.json -> tests/out/import, checked against tests/golden)"
rm -rf tests/out/import && mkdir -p tests/out/import/poses tests/out/import/sequences
check "SCRIPT ERROR" timeout "$TIMEOUT" $RUN --resolution 1600x900 -- --import-draft "$PWD/imports/katatedori_tenkan.json" --poses-dir "$PWD/tests/out/import/poses" --sequences-dir "$PWD/tests/out/import/sequences" --stills-dir "$PWD/tests/out/import"
check "^(PASS|FAIL|RESULT)" run "$GODOT" --headless -s tests/check_exports.gd
echo "== video export (Movie Maker child on the test_m5 sequence)"
rm -rf tests/out/m6 && mkdir -p tests/out/m6/frames
check "sequence rendered" timeout 300 $RUN --path . --write-movie "$PWD/tests/out/m6/frames/f.png" --fixed-fps 30 -- --render-sequence "$PWD/tests/out/poses_m5/katatedori_ikkyo.sequence.json" --poses-dir "$PWD/tests/out/poses_m5" --stills-dir "$PWD/tests/out/m6"
python3 tools/drop_prepare_frames.py "$PWD/tests/out/m6/frames"
echo "== Front+Side stills (child on the test_m5 sequence)"
rm -rf tests/out/m7 && mkdir -p tests/out/m7
check "SCRIPT ERROR" timeout 300 $RUN --path . --resolution 1920x1080 -- --render-stills "$PWD/tests/out/poses_m5/katatedori_ikkyo.sequence.json" --poses-dir "$PWD/tests/out/poses_m5" --stills-dir "$PWD/tests/out/m7"
check "^(PASS|FAIL|RESULT)|ffmpeg" run "$GODOT" --headless -s tests/check_movie.gd
echo "== acceptance techniques (poses/ and sequences/)"
check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_acceptance.gd
echo "== anatomy: joints, intersections, weapons and skin on every committed pose"
check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_anatomy.gd
echo "== grips: every gripping finger measured against what its hand holds"
check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_grips.gd
echo "== motion: the same checks on every frame a video shows, not only on the poses"
check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_motion.gd
echo "== floor: nothing of a body under the mat on any frame (body and gi skinned, the hakama rests on it)"
check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_floor.gd
if [ "${RENDER_ACCEPTANCE:-1}" = "1" ]; then
  echo "== acceptance exports: Front+Side stills and a video per technique into exports/"
  mkdir -p exports
  for s in sequences/*.json; do
    slug=$(basename "$s" .json)
    check "SCRIPT ERROR" timeout 300 $RUN --path . --resolution 1920x1080 -- --render-stills "$PWD/$s" --poses-dir "$PWD/poses" --stills-dir "$PWD/exports"
    rm -rf "exports/${slug}_frames" "exports/${slug}.mp4"; mkdir -p "exports/${slug}_frames"
    check "SCRIPT ERROR" timeout 600 $RUN --path . --write-movie "$PWD/exports/${slug}_frames/f.png" --fixed-fps 30 -- --render-sequence "$PWD/$s" --poses-dir "$PWD/poses" --stills-dir "$PWD/exports"
    python3 tools/drop_prepare_frames.py "$PWD/exports/${slug}_frames"   # the player's look at each pose
    if command -v ffmpeg >/dev/null; then
      ffmpeg -y -loglevel error -framerate 30 -i "$PWD/exports/${slug}_frames/f%08d.png" -c:v libx264 -pix_fmt yuv420p "exports/${slug}.mp4" || status=1
    fi
  done
  check "^(FAIL|RESULT)" run "$GODOT" --headless -s tests/check_acceptance_exports.gd
fi
echo "== golden stills (thumbnails under tests/golden/; UPDATE_GOLDEN=1 to accept new renders)"
check "^(FAIL|RESULT)|golden thumbnails" run "$GODOT" --headless -s tests/check_golden.gd
exit $status
