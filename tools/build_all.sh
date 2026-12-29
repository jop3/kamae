#!/usr/bin/env bash
# Builds and renders every technique script, then the gallery page that shows them all.
#   GODOT=/path/to/godot tools/build_all.sh        (about 3-5 minutes per technique)
set -uo pipefail
cd "$(dirname "$0")/.."
log=$(mktemp); trap 'rm -f "$log"' EXIT
failed=()
for s in techniques/*.json; do
  echo "== $s"
  tools/technique.sh "$s" >"$log" 2>&1 || { failed+=("$s"); tail -20 "$log"; echo "FAILED $s"; continue; }
  grep -E "^pose|^MOTION|^FLOOR|video:|SCRIPT ERROR|ERRORS" "$log" || true
done
python3 tools/gallery.py
[ ${#failed[@]} -eq 0 ] || { echo "FAILED: ${failed[*]}" >&2; exit 1; }
