#!/usr/bin/env bash
# stage 23: moneyline row on every game card
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT=$(pwd)
[ -f web/js/app.js ] || { echo "Run this from the repo root (no web/js/app.js here)."; exit 1; }

BACKUP=".stage23-backup/$(date +%Y%m%dT%H%M%S)"
mkdir -p "$BACKUP/web/js"
cp web/js/app.js "$BACKUP/web/js/app.js"
echo "backup: $BACKUP/web/js/app.js"

cp stage23/files/web/js/app.js web/js/app.js
echo "wrote web/js/app.js"

fail=0
node --check web/js/app.js && echo "  js ok   web/js/app.js" || { echo "  JS FAIL"; fail=1; }

check() {  # $1 file, $2 needle, $3 label
  if grep -q "$2" "$1"; then echo "  ok      $3"; else echo "  MISSING $3"; fail=1; fi
}
check web/js/app.js "function marketBest"        "js: market resolver"
check web/js/app.js "block\[side\]"              "js: market-block fallback"
check web/js/app.js "ml_home"                    "js: raw-feed moneyline fallback"
check web/js/app.js "gc-mkt-row"                 "js: strip row markup"
if grep -q 'if (!rows.length) return ""' web/js/app.js; then
  echo "  STALE   js: old early-return still present"; fail=1
else
  echo "  ok      js: old ML early-return removed"
fi

echo
if [ $fail -ne 0 ]; then
  echo "Checks failed. Restore with:"
  echo "  cp -R $BACKUP/. ."
  exit 1
fi
echo "All checks passed."
echo
echo "Next:"
echo "  git add -A && git commit -m \"web: moneyline row on every game card\" && git push"
