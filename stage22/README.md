# Stage 22 — graphite daylight, frosted cards, one league menu

Black is gone. The page is graphite (`#26262c`), the cards are frosted white over it, and the
nine-pill league row is now a single dropdown at the top left.

## The theme

| token | before | now |
|---|---|---|
| page | `#232329`-ish black | `#26262c` graphite, two soft white lights top-left and top-right |
| card | opaque `#35353a → #2b2b30` | translucent `rgba(255,255,255,.10) → .055` over the page |
| card edge | hairline | hairline **+ inner light** (`inset 0 1px 0 rgba(255,255,255,.16)`) |
| ink | `#fff` / `#c6c6cd` / `#9b9ba4` | `#fff` / `#d3d3da` / `#a2a2ac` |
| hover | border only | surface lifts one step (`…,.135 → .075`) plus a brighter edge |

**Frost, not gloss.** No `backdrop-filter` anywhere — the frosted read comes from translucency,
a 1px inner highlight and a soft shadow. That keeps the ORBIX lesson: nothing blurs the page behind
it, so nothing repaints on scroll.

## The league menu

Top left, next to the wordmark: a small trigger showing the current surface with its icon and a
chevron. The panel lists every surface, each with a 16px line icon and its live count — All leagues,
the five leagues, then Picks, Props and Wire below a divider, the way you'd split games from tools.

* Inline SVG, `stroke: currentColor`, so icons inherit the text colour. No icon font, no sprite
  request.
* Opens on click or `ArrowDown`, `↑`/`↓` walk the rows, `Enter` picks, `Esc` closes, clicking
  outside closes. Focus returns to the trigger on Escape via native order.
* 160–220ms opacity/translate transition, and every one of those transitions is switched off under
  `prefers-reduced-motion`.
* The trigger keeps the current label and swaps its icon when you switch, so the bar always says
  where you are.
* `z-index` 50 on the bar and 60 inside the panel: above the board, below the drawer backdrop, so
  the menu can never float over an open drawer.

The same edit changes the mobile header from two wrapped rows to brand + trigger on one line.

## Compatibility

No id was removed. `count-all … count-news`, `search-input`, `content-root`, `sub-toolbar`,
`telemetry-stats`, `status-*`, `starsCv`, `athens-clock` are untouched — the pills were re-marked as
`.lp-row` inside `#league-seg`, and `app.js` now queries `#league-seg [data-view]`, so the existing
click/active logic drives the menu without a rewrite.

## Install

```bash
cd ~/sim-app
tar -xzf ~/Downloads/stage22-sim.tar.gz
bash stage22/install-stage22.sh
```

Contains stages 19–21 as well. New in this bundle: `web/index.html` is replaced (backed up first).
Six CSS blocks, each with a marker; a re-run skips what is present. The installer checks 15 markers
plus that the finished sheet parses (1,063 rules, comments and braces balanced).

Verified on a scratch copy of the repo: everything passes, second run appends nothing, and the
installed page computes `rgb(38,38,44)` on the body and the frosted white gradient on the cards.

CSS + markup + JS only: push and Pages redeploys. The workflow run is still only needed for the
engine side.

## Files

```
files/engine/…          unchanged from stage 21 (momentum, EVERY lane, grades)
files/web/app.js        league-menu controller; card strip; edge as a percentage
files/web/index.html    one dropdown replaces the nine-pill nav row
css/10-noedge.css       NO EDGE badge in grey
css/20-card-picks.css   ML / SPR strip on every card
css/30-type.css         one face, four sizes, tabular numbers
css/40-strip-fix.css    record strip back to one line
css/50-slab.css         the grey slab from stage 21
css/60-theme.css        graphite page, frost, dropdown, chips, ticker
```
