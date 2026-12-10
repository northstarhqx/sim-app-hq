#!/usr/bin/env bash
# Stage 18: momentum (NFL only) + a pick for every game on the Picks tab.
# Run from the repo root:  bash install-stage18.sh
set -euo pipefail

STAGE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$STAGE/.."
REPO="$(pwd)"
[ -d engine ] && [ -d web ] || { echo "Run this from the sim-app repo root."; exit 1; }

BACKUP=".stage18-backup"
STAMP="$(date +%Y%m%dT%H%M%S)"
FILES=(
  engine/models/form.py
  engine/models/nfl.py
  engine/backtest_form.py
  engine/picks.py
  engine/assemble.py
  web/js/app.js
)

echo "== stage 18 =="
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

# CSS goes on the end, once, so it cannot fight the cascade above it
if grep -q "pk-grade.noedge" web/css/arena.css; then
  echo "  css: already present, left alone"
else
  mkdir -p "$BACKUP/$STAMP/web/css"
  cp web/css/arena.css "$BACKUP/$STAMP/web/css/arena.css"
  printf '\n' >> web/css/arena.css
  cat "$STAGE/css-append.css" >> web/css/arena.css
  echo "  appended 5 rules to web/css/arena.css"
fi

echo "== checks =="
fail=0
for py in engine/models/form.py engine/models/nfl.py engine/backtest_form.py engine/picks.py engine/assemble.py; do
  python3 -c "import py_compile,sys;py_compile.compile('$py',doraise=True)" \
    && echo "  py ok   $py" || { echo "  PY FAIL $py"; fail=1; }
done
node --check web/js/app.js && echo "  js ok   web/js/app.js" || { echo "  JS FAIL"; fail=1; }

grep -q "MOMENTUM = " engine/models/form.py            && echo "  form: momentum flags" || { echo "  MISSING momentum flags"; fail=1; }
grep -q "def momentum_delta" engine/models/form.py    && echo "  form: momentum_delta" || { echo "  MISSING momentum_delta"; fail=1; }
grep -q 'form.momentum_delta("NFL"' engine/models/nfl.py && echo "  nfl: momentum wired" || { echo "  MISSING nfl wiring"; fail=1; }
grep -q '"ES"' engine/backtest_form.py                && echo "  backtest: E/ES variants" || { echo "  MISSING backtest variants"; fail=1; }
grep -q 'item\["lane"\] = "EVERY"' engine/picks.py     && echo "  picks: every-game lane" || { echo "  MISSING every lane"; fail=1; }
grep -q 'EVERY: { title'  web/js/app.js               && echo "  web: lane registered" || { echo "  MISSING lane"; fail=1; }
grep -q 'pk-grade.noedge' web/css/arena.css           && echo "  css: noedge badge" || { echo "  MISSING css"; fail=1; }

if [ "$fail" -ne 0 ]; then
  echo
  echo "Checks failed. Restore with:"
  echo "  cp -R $BACKUP/$STAMP/. ."
  exit 1
fi

cat <<'DONE'

== installed ==
What changed:
  engine/models/form.py      momentum helper: last-10 win% + current streak, capped at 0.5 sigma
  engine/models/nfl.py       applies it, records simulation.inputs.momentum for each game
  engine/backtest_form.py    variants E and ES, so the claim can be re-tested later
  engine/picks.py            new EVERY lane: one card per game with a posted line
  engine/assemble.py         keeps the coverage cards out of the drawer's lane list
  web/js/app.js              "Every game" lane chip, header note, footer note
  web/css/arena.css          NO EDGE badge reads grey, not green

Next:
  git add -A && git commit -m "engine: nfl momentum + every-game picks lane" && git push
  Then: Actions -> Daily Simulation Update -> Run workflow (a push does not run it)
DONE
