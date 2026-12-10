# Stage 18 — momentum that pays, and a pick for every game

Two things land here. One is a model change that was only allowed past because it beat the
baseline in the walk-forward harness; the other is the coverage you asked for on the Picks tab.

## 1. Form and streaks as a real input — NFL only, because that is where it is real

The repo already had form machinery (`engine/models/form.py`): decay-weighted team rates with a
per-league `RECENCY` switch, and `engine/backtest_form.py`, a walk-forward harness that scores
variants on the *identical* completed games with a paired bootstrap on squared error.

So instead of adding a second form model, I added two variants to the harness and let it decide:

* **E** — the team's win% over its last 10 games, expressed in points (0.20 σ per full win% of difference).
* **ES** — E plus the length of the current streak (0.01 σ per game, capped at ±6).

Measured on every league we have logs for (2,000-game samples for NBA/NHL, 639 for NFL):

| league | games | Brier A | Brier E | Brier ES | E vs A (per game) | P(E better) | verdict |
|---|---|---|---|---|---|---|---|
| **NFL** | 639 | 0.2208 | **0.2172** | **0.2168** | **+0.00360** | **0.99** | **on** |
| NBA | 1895 | 0.2192 | 0.2217 | 0.2226 | −0.00248 | 0.03 | off |
| NHL | 2131 | 0.2509 | 0.2554 | 0.2567 | −0.00448 | 0.00 | off |
| NCAAF | 212 | 0.2117 | 0.2147 | 0.2144 | −0.00302 | 0.19 | off |
| NCAAB | 246 logged | — | — | — | — | — | not enough completed games |

Read the table the way it is written: momentum is worth about **0.0036 squared error per game in
the NFL** and is a *loss* in the NBA and NHL. That is not a tuning problem — in an 82-game season a
hot streak is mostly schedule and shooting variance, and the season average is the better estimate.
It is real in football because a week is a real unit: 17 games, injuries, and a market that re-prices
a team within days.

So `MOMENTUM` is a flag map, like `RECENCY`: `{"NFL": True, ...everything else False}`. The term is
capped at half a sigma (~6.8 points), so no streak can flip a game on its own, and every game that
gets one records it:

```json
"simulation": { "inputs": { "momentum": {
  "home_points": 1.36, "away_points": -1.36,
  "rule": "last 10 win% + streak, 0.20 sigma per win%, cap 0.5 sigma" } } }
```

Live examples from the real NFL log (last-10 win%, streak):

* MIA (80%, W1) at DEN (10%, L6) → **+2.72 pts to Miami**
* DET (30%, L5) hosting ATL (80%, W1) → **−2.18 pts to Detroit**
* JAX (90%, W7) hosting CHI (70%, L1) → **+1.36 pts to Jacksonville**

### What I did not ship, and why

**Home/away splits.** Your "playing on home ground" instinct is already in the model as a league
constant (`HOME_ADV_NET` / `hfa`). Splitting each team's scoring into home and away rates made things
*worse* in every league tested (NBA −0.0144, NFL −0.0105, NHL −0.0071 per game, P→0). Twenty away
games is too small a sample to estimate a team's road strength separately; it mostly adds noise to a
number that was already fine.

**Recency re-tuning.** Untouched. It was tested before, it loses in the NBA and NHL, and nothing in
this run changes that.

If you want form *visible* even where it does not belong in the probability — a small "L10 7–3 · W4"
line on the card and in the drawer, marked as context and not fed into the sim — that is a clean
follow-up and I would rather do it as display-only than pretend it is an input.

## 2. Every game gets a pick

The Value lane only ever showed sides that cleared the WATCH threshold, so a quiet slate looked like
the model had no opinion on half the board. There is now a fifth lane, **Every game**: one card per
game that has a posted line, best side only, sorted by start time.

* Grade is still the honest one. A side that does not clear WATCH prints **NO EDGE** in grey, and the
  footer says what that means (model and market agree to within a point).
* Moneyline or spread, whichever the model likes better, plus totals when that is the best side —
  same `evaluate_game` that feeds the value lane, so the number on the card is the number in the sim.
* **Nothing in this lane is logged, settled or counted in the record.** The Value lane stays the
  record; coverage is a view of the whole slate, not a reason to inflate a hit rate.

Tested on an 11-game bundle: 11/11 games covered, 10 value picks, 0 games left without a card.

## Install

```bash
cd ~/sim-app
# copy the stage18 folder in, then:
bash install-stage18.sh
```

The installer backs up every file it touches to `.stage18-backup/<timestamp>/`, appends the five CSS
rules only if they are not already there (so it is safe to run twice), then checks: `py_compile` on
all five Python files, `node --check` on the JS, and grep for each of the seven markers. Any failure
prints the exact restore command.

Then:

```bash
git add -A && git commit -m "engine: nfl momentum + every-game picks lane" && git push
```

and in GitHub: **Actions → Daily Simulation Update → Run workflow**. A push does not start the
pipeline — that is why the site looked stale before.

## Verify after the run

* Workflow log line: `Momentum: last-10 win% + streak on (walk-forward: +0.0036 sq-err/game, P(better) 1.00)`.
* `picks.json` → `meta.lanes.EVERY` should equal the number of games with a market line, and
  `games_with_pick` should be ≤ that.
* Picks tab → the **Every game** chip, and a count that matches the number of games on the board.
* NFL games in the drawer: `simulation → inputs → momentum` present with non-zero points.

## Files

```
files/engine/models/form.py       momentum flags + team_momentum() + momentum_delta()
files/engine/models/nfl.py        applies the delta, records it per game
files/engine/backtest_form.py     variants E and ES (VARIANTS tuple)
files/engine/picks.py             EVERY lane + meta.lanes.EVERY + meta.lane_rules.EVERY
files/engine/assemble.py          keeps EVERY cards out of the drawer lane list
files/web/js/app.js               lane chip, header note, footer note, safe grade classes
css-append.css                    NO EDGE badge and card border in grey
backtest_nfl.json                 harness output, NFL, all six variants
backtest_other_leagues.json       harness output, NBA + NHL + NCAAF
```
