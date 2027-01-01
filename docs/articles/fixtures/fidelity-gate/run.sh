#!/bin/sh
# usage: run.sh PATH_TO_book-to-skill_CHECKOUT_AT_9511132
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT
cp skill/SKILL.md.fixture "$workdir/SKILL.md"
for c in A-positive B-negative C-negation D-same-page E-other-page; do
  printf '%s: ' "$c"
  python3 "$1/tools/ground_check.py" "$workdir" --source full_text.txt --grounding "cases/$c.json" >/tmp/gc.out 2>&1
  echo "exit $?"; sed 's/^/    /' /tmp/gc.out
done
