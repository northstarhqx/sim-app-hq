# Stage 20 — one typeface, four sizes

The reference is a bet slip: one geometric sans does the title, the number and the small grey
label, and three sizes carry the whole hierarchy. Ours was mixing three families (Outfit for
headlines, Inter for body, JetBrains Mono for every number) across a dozen sizes, which is why
"consistent fonts and sizes" was the ask.

This stage makes the three family tokens the same face, cuts the scale to four steps, and pins
each role to one of them. No structure, markup, ID or data contract changed — it is CSS, plus one
formatting fix in `app.js`.

## The scale

| step | size | weight | used for |
|---|---|---|---|
| `--t-micro` | 10px | 500, tracking .1em, uppercase | eyebrow, badge, footnote, row label |
| `--t-label` | 11px | 500 | the grey label above a value, meta rows |
| `--t-data` | 13px | 600 | every number in a card or row |
| `--t-sub` | 16px | 600, -.012em | card and row titles |
| `--t-num` | 22px | 600, -.02em | the one big number on a game card |
| `--t-h2` | 17px | 600 | section headings |

Family: **Outfit** for all three tokens (`--sans`, `--display`, `--mono`), which is already loaded —
no new request, no new dependency. Every numeric element gets `font-variant-numeric: tabular-nums`
so columns still line up without a mono face.

## What it looks like

* Team names 16px semibold, projected scores 22px semibold and right-aligned — the slip's title /
  value contrast.
* The pick-card foot now stacks **label over value** (`EV` above `+15.3%`, `PRICE` above `+250`),
  which is the Wager / Payout shape in the reference. Same markup, one CSS rule.
* The record strip stays a single line; only the pick cards take the stacked shape.
* Cards: one radius (22px) and one padding (17/18/15) across game and pick cards.
* Edge was printing as `+1.3` in one place and `+2.5%` in another. It is now a percentage
  everywhere — `fmtSignedEdge` appends the sign and the unit in one function.

## Install

```bash
cd ~/sim-app
tar -xzf ~/Downloads/stage20-sim.tar.gz
bash stage20/install-stage20.sh
```

Stage 20 contains all of stage 19 as well, so it installs over a clean repo or on top of 18/19.
Backups go to `.stage20-backup/<timestamp>/`. The CSS arrives as four whole blocks, each stamped
with a `/* stage20:… */` marker: a re-run skips every block already present, and a block can never
land half-written. The installer also checks that the finished sheet still parses — balanced
comments and braces — which is the failure mode this kind of append actually has.

Verified on a scratch copy of the repo: 14 checks pass, second run appends nothing, and the
finished `arena.css` renders identically to the build these screenshots came from (team font
computes to Outfit, score to 22px).

## When it shows up

CSS and JS only — commit and push, and Pages redeploys. **No workflow run needed for the look.**
The momentum term and the Every-game lane still need **Actions → Daily Simulation Update → Run
workflow**, since those change what the engine produces.

## Files

```
files/engine/models/form.py      momentum (NFL only, backtested +0.0036/game)
files/engine/models/nfl.py       applies and records it
files/engine/backtest_form.py    variants E and ES
files/engine/picks.py            EVERY lane, grade on every graded side
files/engine/assemble.py         coverage cards kept out of the drawer lane list
files/web/js/app.js              card-face ML/SPR strip; edge printed as a percentage
css/10-noedge.css                NO EDGE badge in grey
css/20-card-picks.css            the ML / SPR strip on every card
css/30-type.css                  the type system
css/40-strip-fix.css             record strip back to one line
```
