#!/usr/bin/env bash
# stage 24: drop the eye, wordmark-only bar, new icon set
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f web/index.html ] || { echo "Run this from the repo root (no web/index.html here)."; exit 1; }

BACKUP=".stage24-backup/$(date +%Y%m%dT%H%M%S)"
mkdir -p "$BACKUP/web/img" "$BACKUP/web/css"
for f in web/index.html web/manifest.webmanifest web/img/icon-192.png web/img/icon-512.png \
         web/img/apple-touch-icon.png web/img/og.png web/css/arena.css; do
  [ -f "$f" ] && cp "$f" "$BACKUP/$f"
done
echo "backup: $BACKUP/"

for f in web/index.html web/manifest.webmanifest web/img/icon-192.png web/img/icon-512.png \
         web/img/apple-touch-icon.png web/img/og.png; do
  cp "stage24/files/$f" "$f"
  echo "  wrote $f"
done

if grep -q "stage24:70-brand" web/css/arena.css; then
  echo "  css: 70-brand.css already present, skipped"
else
  { printf '\n'; cat stage24/css/70-brand.css; } >> web/css/arena.css
  echo "  css: 70-brand.css appended ($(wc -l < stage24/css/70-brand.css | tr -d ' ') lines)"
fi

echo "== checks =="
fail=0
check() {  # $1 file, $2 needle, $3 label
  if grep -q "$2" "$1"; then echo "  ok      $3"; else echo "  MISSING $3"; fail=1; fi
}
nocheck() {
  if grep -q "$2" "$1"; then echo "  PRESENT $3"; fail=1; else echo "  ok      $3"; fi
}
nocheck web/index.html "eye"                  "markup: no eye left"
nocheck web/index.html "brand-mark"           "markup: brand mark removed"
check   web/index.html "brand-word"           "markup: wordmark kept"
check   web/index.html "league-trigger"       "markup: league dropdown kept"
check   web/index.html "id=\"count-all\""      "markup: counts kept"
check   web/index.html "#26262c"              "markup: theme colour is graphite"
check   web/index.html "stroke-width=%276.5%27" "markup: new favicon"
check   web/manifest.webmanifest "#26262c"    "manifest: graphite theme"
check   web/css/arena.css "stage24:70-brand"  "css: 70-brand block"
check   web/css/arena.css "stage22:60-theme"  "css: graphite theme still installed"

for p in "192 x 192:web/img/icon-192.png" "512 x 512:web/img/icon-512.png" \
         "180 x 180:web/img/apple-touch-icon.png" "1200 x 630:web/img/og.png"; do
  dim=${p%%:*}; f=${p#*:}
  if file "$f" | grep -q "$dim"; then echo "  ok      png: $f ($dim)"; else echo "  BAD     png: $f not $dim"; fail=1; fi
done

block=web/css/arena.css
o=$(grep -o "{" "$block" | wc -l | tr -d ' '); c=$(grep -o "}" "$block" | wc -l | tr -d ' ')
if [ "$o" = "$c" ]; then echo "  ok      css: $o rules, braces balanced"
else echo "  WARN    css: braces $o/$c - run stage22/repair-css.sh"; fi

echo
if [ $fail -ne 0 ]; then
  echo "Checks failed. Restore with:"
  echo "  cp -R $BACKUP/. ."
  exit 1
fi
echo "All checks passed. No workflow run needed: this is markup, CSS and images only."
echo
echo "Next:"
echo "  git add -A && git commit -m \"web: drop the eye, wordmark bar, new icon set\" && git push"
