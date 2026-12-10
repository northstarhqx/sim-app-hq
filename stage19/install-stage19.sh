#!/usr/bin/env bash
# Stage 19: everything from stage 18, plus the pick strip on the face of every game card.
# Run from anywhere:  bash install-stage19.sh
set -euo pipefail

# resolve the repo root as the parent of this script's folder
STAGE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$STAGE/.."
REPO="$(pwd)"
[ -d engine ] && [ -d web ] || { echo "Put the stage19 folder inside the sim-app repo root."; exit 1; }

BACKUP=".stage19-backup"
STAMP="$(date +%Y%m%dT%H%M%S)"
FILES=(
  engine/models/form.py
  engine/models/nfl.py
  engine/backtest_form.py
  engine/picks.py
  engine/assemble.py
  web/js/app.js
)

echo "== stage 19 =="
for f in "${FILES[@]}"; do
  [ -f "$STAGE/files/$f" ] || { echo "missing files/$f"; exit 1; }
  if [ -f "$f" ]; then
    mkdir -p "$BACKUP/$STAMP/$(dirname "$f")"
    cp "$f" "$BACKUP/$STAMP/$f"
  fi
  mkdir -p "$(dirname "$f")"
  cp "$STAGE/files/$f" "$f"
  echo "  wrote $f"
done

# CSS is appended once, at the very end, so it cannot lose a cascade fight
BLOCK="$STAGE/css-append.css"
added=0
while IFS= read -r line; do
  case "$line" in
    ""|\/\**|\ \**) continue ;;
  esac
  selector="${line%%,*}"
  selector="${selector%% *}"
  if ! grep -qF "$selector" web/css/arena.css; then
    if [ "$added" -eq 0 ]; then
      mkdir -p "$BACKUP/$STAMP/web/css"
      cp web/css/arena.css "$BACKUP/$STAMP/web/css/arena.css"
      printf '\n' >> web/css/arena.css
    fi
    printf '%s\n' "$line" >> web/css/arena.css
    added=$((added + 1))
  fi
done < "$BLOCK"
echo "  css: $added new rule line(s) appended"

echo "== checks =="
fail=0
for py in engine/models/form.py engine/models/nfl.py engine/backtest_form.py engine/picks.py engine/assemble.py; do
  python3 -c "import py_compile;py_compile.compile('$py',doraise=True)" \
    && echo "  py ok   $py" || { echo "  PY FAIL $py"; fail=1; }
done
node --check web/js/app.js && echo "  js ok   web/js/app.js" || { echo "  JS FAIL"; fail=1; }

check() { grep -qF "$2" "$1" && echo "  ok      $3" || { echo "  MISSING $3"; fail=1; }; }
check engine/models/form.py      "MOMENTUM = "                  "form: momentum flags"
check engine/models/form.py      "def momentum_delta"           "form: momentum_delta"
check engine/models/nfl.py       'form.momentum_delta("NFL"'    "nfl: momentum wired"
check engine/backtest_form.py    '"ES"'                         "backtest: E/ES variants"
check engine/picks.py            'item["lane"] = "EVERY"'       "picks: every-game lane"
check engine/picks.py            'e["grade"] = grade_for'       "picks: grade on every side"
check web/js/app.js              "EVERY: { title"               "web: every-game lane"
check web/js/app.js              "function pickStrip"           "web: card pick strip"
check web/css/arena.css          ".gc-mkt"                      "css: card pick strip"
check web/css/arena.css          ".pk-grade.noedge"             "css: no-edge badge"

if [ "$fail" -ne 0 ]; then
  echo
  echo "Checks failed. Restore with:"
  echo "  cp -R $BACKUP/$STAMP/. ."
  exit 1
fi

cat <<'DONE'

== installed ==
  engine/models/form.py      last-10 win% + streak term, NFL only (backtested)
  engine/models/nfl.py       applies it, records simulation.inputs.momentum
  engine/backtest_form.py    variants E and ES so the claim can be re-tested
  engine/picks.py            EVERY lane + a grade on every graded side
  engine/assemble.py         keeps every-game cards out of the drawer lane list
  web/js/app.js              every-game lane, and ML / SPR on the face of each card
  web/css/arena.css          pick strip and no-edge badge

Next:
  git add -A && git commit -m "engine: nfl momentum, every-game lane, card-face picks" && git push
  Then: Actions -> Daily Simulation Update -> Run workflow (a push does not run it)
DONE
