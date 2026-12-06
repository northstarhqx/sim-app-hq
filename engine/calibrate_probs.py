"""Fit how uncertain each model should actually be, from results it never saw.

The sims publish a win probability built from a margin distribution with a fixed noise
term (TEAM_SD in the models). If that noise is set too low the model is overconfident:
it says 79% and the favourite wins 71%. This script measures it instead of guessing.

Method, per league:
  1. replay every completed game walk-forward, building ratings only from earlier games
     of the same season (identical to engine/backtest_form.py, so the numbers agree)
  2. compare each predicted margin with the real one -> residual SD and bias
  3. grid-search the noise term that minimises Brier on the win probabilities, and
     cross-check with a two-parameter temperature/offset fit
  4. write data/prob_calibration.json

The models read that file and use the fitted number when the sample is big enough, so the
certainty the site publishes is the certainty the model has actually earned.

    python engine/calibrate_probs.py
    python engine/calibrate_probs.py --leagues NBA,NFL --json data/prob_calibration.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "models"))

import backtest_form as bt  # noqa: E402

MIN_SAMPLE = 150          # below this, keep the model's own constant
MIN_CONFIDENCE = 0.90     # a change must beat the old constant 9 times in 10
SIGMA_GRID = {"NHL": (1.0, 5.0, 0.05)}   # (lo, hi, step) in goals; points elsewhere


def phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def brier(ps, ys) -> float:
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / max(1, len(ps))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def collect(league_key: str, games: list[dict]) -> dict:
    """Walk-forward margins and outcomes for one league, using its shipped variant."""
    league = bt.LEAGUE_LABEL[league_key]
    variant = "B" if getattr(__import__("form"), "RECENCY", {}).get(league) else "A"
    by_date = defaultdict(list)
    for g in games:
        by_date[datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date()].append(g)
    seasons = {g["game_id"]: bt.season_key(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date())
               for g in games}

    margins, actual, ys = [], [], []
    for d in sorted(by_date):
        sk = bt.season_key(d)
        prior = [g for g in games
                 if seasons[g["game_id"]] == sk
                 and datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date() < d]
        for g in by_date[d]:
            r = bt.predict(g, prior, league, variant, d)
            if not r:
                continue
            margins.append(r["margin"])
            actual.append(r["margin_act"])
            ys.append(r["y"])
    return {"league": league, "variant": variant, "margins": margins,
            "actual": actual, "ys": ys}


def fit_sigma(margins, ys, lo: float, hi: float, step: float):
    best = None
    s = lo
    while s <= hi + 1e-9:
        br = brier([phi(m / s) for m in margins], ys)
        if best is None or br < best[1]:
            best = (s, br)
        s += step
    return best


def fit_temperature(margins, ys):
    """Two-parameter calibration (scale + offset on the logit) for comparison."""
    cut = max(60, int(len(ys) * 0.6))
    best = None
    for i in range(40, 131, 5):
        a = i / 100
        for j in range(-40, 41, 4):
            b = j / 100
            br = brier([sigmoid(a * logit(p) + b) for p in
                        (phi(m / bt.MODEL["NBA"]["sigma"]) for m in margins[:cut])], ys[:cut])
            if best is None or br < best[0]:
                best = (br, a, b)
    if not best:
        return None
    _, a, b = best
    sigma = bt.MODEL["NBA"].get("sigma", 13.0)
    before = brier([phi(m / sigma) for m in margins[cut:]], ys[cut:])
    after = brier([sigmoid(a * logit(phi(m / sigma)) + b) for m in margins[cut:]], ys[cut:])
    return {"temperature": a, "offset": b,
            "brier_holdout_before": round(before, 4),
            "brier_holdout_after": round(after, 4)}


def gate(margins, ys, sigma_old: float, sigma_new: float) -> dict:
    """Paired bootstrap: is the new noise term better often enough to be worth changing?

    A 0.0004 Brier 'gain' is not a gain if it only shows up on a lucky sample. This is the
    same bar engine/backtest_form.py holds features to.
    """
    old = [(phi(m / sigma_old) - y) ** 2 for m, y in zip(margins, ys)]
    new = [(phi(m / sigma_new) - y) ** 2 for m, y in zip(margins, ys)]
    return bt.paired_bootstrap([o - n for o, n in zip(old, new)])


def fit_league(league_key: str, games: list[dict]) -> dict:
    data = collect(league_key, games)
    ys = data["ys"]
    n = len(ys)
    league = data["league"]
    out = {"league": league, "n": n, "variant": data["variant"],
           "sigma_current": bt.MODEL[league]["sigma"], "source": "default"}
    if n < MIN_SAMPLE:
        out["note"] = f"needs {MIN_SAMPLE} scored games, has {n}"
        return out

    resid = [a - p for a, p in zip(data["actual"], data["margins"])]
    out["residual_sd"] = round(st.pstdev(resid), 2)
    out["margin_bias"] = round(st.mean(resid), 2)
    out["brier_current"] = round(brier([phi(m / out["sigma_current"]) for m in data["margins"]], ys), 4)

    lo, hi, step = SIGMA_GRID.get(league, (6.0, 30.0, 0.25))
    sigma, br = fit_sigma(data["margins"], ys, lo, hi, step)
    out["sigma_fitted"] = round(sigma, 2)
    out["brier_fitted"] = round(br, 4)
    out["delta"] = round(out["brier_current"] - br, 4)

    test = gate(data["margins"], ys, out["sigma_current"], sigma)
    out["significance"] = test
    at_edge = abs(sigma - hi) < step or abs(sigma - lo) < step
    confident = test.get("p_new_better", 0) >= MIN_CONFIDENCE
    if at_edge:
        out["source"] = "default"
        out["rejected"] = "fit ran to the edge of the grid - unstable, keeping the model constant"
    elif not confident:
        out["source"] = "default"
        out["rejected"] = (f"improvement is within noise (P(better)={test.get('p_new_better', 0):.2f}"
                           f" < {MIN_CONFIDENCE})")
    elif out["delta"] <= 0:
        out["source"] = "default"
        out["rejected"] = "no improvement on the current constant"
    else:
        out["source"] = "fitted"
    temp = fit_temperature(data["margins"], ys)
    if temp:
        out["temperature_fit"] = temp
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--leagues", default="NBA,NFL,NHL,NCAAB,NCAAF")
    ap.add_argument("--json", default="data/prob_calibration.json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    results = {}
    for key in [s.strip().lower() for s in args.leagues.split(",") if s.strip()]:
        games = bt.load_games(root / "data", key)
        if len(games) < 40:
            continue
        rep = fit_league(key, games)
        results[rep["league"]] = rep
        if not args.quiet:
            if "brier_current" not in rep:
                print(f"  {rep['league']:<6} {rep.get('note','no sample')}")
                continue
            mark = "ok  " if rep["source"] == "fitted" else "keep"
            print(f"  {mark} {rep['league']:<6} n={rep['n']:<5} "
                  f"sigma {rep['sigma_current']:.2f} -> {rep['sigma_fitted']:.2f}   "
                  f"Brier {rep['brier_current']:.4f} -> {rep['brier_fitted']:.4f} "
                  f"({rep['delta']:+.4f})   residual SD {rep['residual_sd']:.2f}")
            if rep.get("rejected"):
                print(f"         kept the model constant: {rep['rejected']}")

    path = Path(args.json)
    if not path.is_absolute():
        path = root / path
    payload = {
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "method": "walk-forward margin residuals; sigma minimising Brier on win probabilities",
        "min_sample": MIN_SAMPLE,
        "leagues": results,
    }
    path.write_text(json.dumps(payload, indent=2))
    if not args.quiet:
        print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
