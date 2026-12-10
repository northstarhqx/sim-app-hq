#!/usr/bin/env bash
# Repair web/css/arena.css: strip every block this build appended and leave the
# sheet exactly as it was before, then let install-stage22.sh append them again.
# Run from the repo root:  bash stage22/repair-css.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f web/css/arena.css ] || { echo "No web/css/arena.css here."; exit 1; }

CSS=web/css/arena.css
BACKUP=".stage22-backup/repair-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$BACKUP/web/css"
cp "$CSS" "$BACKUP/web/css/arena.css"
echo "backup: $BACKUP/web/css/arena.css"

count() {  # $1 = file, $2 = char
  grep -o "$2" "$1" 2>/dev/null | wc -l | tr -d ' '
}
report() {
  local o c
  o=$(count "$1" "{")
  c=$(count "$1" "}")
  echo "  braces: $o open / $c close"
}

echo "before:"
report "$CSS"

# the earliest line this build ever appended - stage 22 markers, stage 21's slab,
# the stage 20 blocks, or the stage 19 strip that came in without a marker
line=$(grep -n -m1 -E '^(/\* stage2[0-9]:|/\* ── every-game lane: coverage)' "$CSS" | cut -d: -f1 || true)
if [ -z "$line" ]; then
  echo "Nothing marked as appended; leaving the file alone."
  echo "If the sheet is still unbalanced, the damage is above the append point:"
  echo "  git checkout -- $CSS"
  exit 0
fi

head -n $((line - 1)) "$CSS" > "$BACKUP/base.css"
tail -n +"$line" "$CSS" > "$BACKUP/removed.css"
echo "appended blocks start at line $line ($(wc -l < "$BACKUP/removed.css" | tr -d ' ') lines removed)"

cp "$BACKUP/base.css" "$CSS"
echo "after stripping:"
report "$CSS"

o=$(count "$CSS" "{")
c=$(count "$CSS" "}")
if [ "$o" != "$c" ]; then
  echo
  echo "The base sheet is itself unbalanced — the damage predates this build."
  echo "Restore the committed version and re-run the installer:"
  echo "  git checkout -- $CSS && bash stage22/install-stage22.sh"
  echo "Backup of what you have now: $BACKUP/web/css/arena.css"
  exit 1
fi

echo
echo "Base sheet is clean. Re-append the blocks:"
echo "  bash stage22/install-stage22.sh"
