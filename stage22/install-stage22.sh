#!/usr/bin/env bash
# Stage 22: stage 19 (momentum, every-game lane, card-face picks) + one type system.
# Run from anywhere:  bash install-stage22.sh
set -euo pipefail

STAGE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$STAGE/.."
REPO="$(pwd)"
[ -d engine ] && [ -d web ] || { echo "Put the stage22 folder inside the sim-app repo root."; exit 1; }

BACKUP=".stage22-backup"
STAMP="$(date +%Y%m%dT%H%M%S)"
FILES=(
  engine/models/form.py
  engine/models/nfl.py
  engine/backtest_form.py
  engine/picks.py
  engine/assemble.py
  web/js/app.js
  web/index.html
)

echo "== stage 20 =="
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

# CSS arrives as whole blocks, each stamped with a marker, so a re-run is a no-op
# and a half-written block can never land in the file
mkdir -p "$BACKUP/$STAMP/web/css"
cp web/css/arena.css "$BACKUP/$STAMP/web/css/arena.css" 2>/dev/null || true
for block in "$STAGE"/css/*.css; do
  marker="$(head -1 "$block" | tr -d '\r')"
  name="$(basename "$block")"
  if grep -qF "$marker" web/css/arena.css; then
    echo "  css: $name already present, skipped"
    continue
  fi
  printf '\n' >> web/css/arena.css
  cat "$block" >> web/css/arena.css
  echo "  css: $name appended ($(wc -l < "$block" | tr -d ' ') lines)"
done

echo "== checks =="
fail=0
for py in engine/models/form.py engine/models/nfl.py engine/backtest_form.py engine/picks.py engine/assemble.py; do
  python3 -c "import py_compile;py_compile.compile('$py',doraise=True)" \
    && echo "  py ok   $py" || { echo "  PY FAIL $py"; fail=1; }
done
node --check web/js/app.js && echo "  js ok   web/js/app.js" || { echo "  JS FAIL"; fail=1; }

check() { grep -qF "$2" "$1" && echo "  ok      $3" || { echo "  MISSING $3"; fail=1; }; }
check engine/models/form.py    "MOMENTUM = "               "form: momentum flags"
check engine/models/nfl.py     'form.momentum_delta("NFL"' "nfl: momentum wired"
check engine/picks.py          'item["lane"] = "EVERY"'    "picks: every-game lane"
check engine/picks.py          'e["grade"] = grade_for'    "picks: grade on every side"
check web/js/app.js            "function pickStrip"        "web: card pick strip"
check web/js/app.js            "toFixed(1)}%"              "web: edge as a percentage"
check web/js/app.js            "setLeagueMenu"             "web: league menu"
check web/index.html           "league-trigger"            "markup: league dropdown"
check web/css/arena.css        "stage22:60-theme"          "css: graphite theme"
check web/css/arena.css        ".nav-drop.open"            "css: dropdown open state"
check web/css/arena.css        "stage21:50-slab"           "css: grey slab cards"
check web/css/arena.css        "stage20:30-type"           "css: type system"
check web/css/arena.css        ".gc-mkt-row"               "css: card pick strip"
check web/css/arena.css        ".pk-grade.noedge"          "css: no-edge badge"
check web/css/arena.css        "font-variant-numeric"      "css: tabular numbers"

# the whole sheet still has to parse as CSS: braces and comments must balance
os=$(grep -o "/\*" web/css/arena.css | wc -l | tr -d ' ')
cs=$(grep -o "\*/" web/css/arena.css | wc -l | tr -d ' ')
ob=$(grep -o "{" web/css/arena.css | wc -l | tr -d ' ')
cb=$(grep -o "}" web/css/arena.css | wc -l | tr -d ' ')
if [ "$os" = "$cs" ] && [ "$ob" = "$cb" ]; then
  echo "  ok      css: $ob rules, comments balanced"
else
  echo "  CSS BROKEN: comments $os/$cs braces $ob/$cb"; fail=1
fi

if [ "$fail" -ne 0 ]; then
  echo
  echo "Checks failed. Restore with:"
  echo "  cp -R $BACKUP/$STAMP/. ."
  exit 1
fi

cat <<'DONE'

== installed ==
  engine/models/form.py    last-10 win% + streak, NFL only (backtested, +0.0036/game)
  engine/models/nfl.py     applies it and records it per game
  engine/backtest_form.py  variants E and ES so the claim stays testable
  engine/picks.py          every-game lane, a grade on every graded side
  engine/assemble.py       keeps coverage cards out of the drawer lane list
  web/js/app.js            league dropdown controller, card-face ML/SPR strip
  web/index.html           one dropdown replaces the league row
  web/css/arena.css        graphite page, frosted cards, league dropdown

Next:
  git add -A && git commit -m "web: graphite theme, frosted cards, league dropdown" && git push
  Then: Actions -> Daily Simulation Update -> Run workflow (a push does not run it)
DONE
