# Stage 23 — a moneyline on every card

The strip on the card face was reading `pick.edges` only. That array holds *graded* rows, so a
game the picker skipped, or one whose moneyline didn't clear the grading bar, rendered no ML row at
all — and with it gone the card couldn't tell you the price of the side you were looking at.

`marketBest()` now resolves each market through three sources, in order:

1. **A graded edge** from `pick.edges` — unchanged behaviour, keeps the grade dot colour.
2. **`pick.markets[market]`** — both sides carry a posted price, `edge` and `ev_pct` even when the
   row never became a pick. Best side by edge; edge printed, grade derived from the thresholds.
3. **The raw feed prices** — `g.market.ml_home` / `ml_away` (favourite side) and
   `home_spread` / `spread_price`. Price only, no edge figure.

So the ML row is now printed for every game in the feed, and the SPR row appears whenever a line is
posted. Where there is no model edge the percentage is simply omitted rather than faked with a
zero.

Before: 9 of 11 cards carried an ML row. After: 11 of 11, no page errors, prices match the feed.

## Install

```bash
cd ~/sim-app
tar -xzf ~/Downloads/stage23-sim.tar.gz
bash stage23/install-stage23.sh
```

One file (`web/js/app.js`), backed up to `.stage23-backup/<stamp>/`, `node --check`ed, five marker
checks, and it refuses to pass if the old `if (!rows.length) return ""` gate is still in place.
Independent of stages 19–22 — install it on top of any of them.
