"""Does recency, rest and league trend actually help? Walk-forward A/B.

Scores three variants on the *identical* set of completed games, so the only thing that
differs is the feature set:

    A  season average          - what the models did before stage 5
    B  A + recency             - decay-weighted team rates, shrink target unchanged
    C  B + rest + league trend - decay-weighted rates, weighted shrink target,
                                 plus a fatigue/freshness term

Every prediction uses only games played on earlier dates. Nothing is fitted on the games
it is scored on, so a win here is a real win and not a curve fit.

    python engine/backtest_form.py                       # all leagues with logs
    python engine/backtest_form.py --leagues NBA,NFL
    python engine/backtest_form.py --json data/form_report.json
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

from form import FormBook, MIN_GAMES, load_games, team_momentum  # noqa: E402

VARIANTS = ("A", "B", "C", "D", "E", "ES")
import ratings_adj  # noqa: E402

# Same shrinkage/home-edge/noise constants the shipping models use.
MODEL = {
    "NBA":   {"shrink": 0.30, "hfa": 2.2, "sigma": 13.0},
    "NFL":   {"shrink": 0.40, "hfa": 1.8, "sigma": 13.6},
    "NHL":   {"shrink": 0.20, "hfa": 0.12, "sigma": 2.50},
    "NCAAB": {"shrink": 0.30, "hfa": 2.6, "sigma": 13.0},
    "NCAAF": {"shrink": 0.45, "hfa": 2.8, "sigma": 14.5},
}
LEAGUE_LABEL = {"nba": "NBA", "nfl": "NFL", "nhl": "NHL", "ncaab": "NCAAB", "ncaaf": "NCAAF"}


def phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def brier(ps, ys) -> float:
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / max(1, len(ps))


def log_loss(ps, ys) -> float:
    e = 1e-9
    return -sum(y * math.log(max(p, e)) + (1 - y) * math.log(max(1 - p, e))
                for p, y in zip(ps, ys)) / max(1, len(ps))


def accuracy(ps, ys) -> float:
    return sum(1 for p, y in zip(ps, ys) if (p > 0.5) == (y > 0.5)) / max(1, len(ps))


def season_state(games: list[dict]):
    """Point-in-time (pf, pa, games) per team from a list of earlier games."""
    pf, pa, gp = defaultdict(float), defaultdict(float), defaultdict(int)
    tot, n = 0.0, 0
    for g in games:
        h, a = g["home"], g["away"]
        hs, as_ = g["home_score"], g["away_score"]
        pf[h] += hs; pa[h] += as_; gp[h] += 1
        pf[a] += as_; pa[a] += hs; gp[a] += 1
        tot += hs + as_; n += 2
    return pf, pa, gp, (tot / n if n else None)


def predict(game: dict, prior_games: list[dict], league: str, variant: str, book_as_of: date,
            adjusted: dict | None = None):
    cfg = MODEL[league]
    shrink, hfa, sigma = cfg["shrink"], cfg["hfa"], cfg["sigma"]
    aw, hm = game["away"], game["home"]

    pf, pa, gp, season_avg = season_state(prior_games)
    if gp[aw] < MIN_GAMES or gp[hm] < MIN_GAMES or not season_avg:
        return None
    book = FormBook(league, prior_games, as_of=book_as_of)

    if variant == "D":
        if not adjusted:
            return None
        ar = adjusted["rates"]
        if aw not in ar or hm not in ar:
            return None
        rates = {t: ar[t] for t in (aw, hm)}
        lg = adjusted["league_avg"]
        rest = 0.0
    elif variant == "A":
        lg = season_avg
        rates = {t: (pf[t] / gp[t], pa[t] / gp[t]) for t in (aw, hm)}
        rest = 0.0
    else:
        # B/C use decay-weighted team rates; C also moves the shrink target and adds rest
        lg = (book.league_avg() or season_avg) if variant == "C" else season_avg
        rates = {}
        for t in (aw, hm):
            r = book.rates(t)
            rates[t] = (r[0], r[1]) if r else (pf[t] / gp[t], pa[t] / gp[t])
        rest = (book.rest_delta(aw) - book.rest_delta(hm)) if variant == "C" else 0.0

    sh = lambda x: lg + (1 - shrink) * (x - lg)          # noqa: E731
    a_off, a_def = sh(rates[aw][0]), sh(rates[aw][1])
    h_off, h_def = sh(rates[hm][0]), sh(rates[hm][1])
    exp_a = a_off + h_def - lg - hfa / 2 + rest / 2
    exp_h = h_off + a_def - lg + hfa / 2 - rest / 2
    if variant in ("E", "ES"):
        # last-10 win% (E) and, for ES, the current streak on top of it
        import form as _form
        hm_f, aw_f = team_momentum(prior_games, hm), team_momentum(prior_games, aw)
        if hm_f and aw_f:
            delta = _form.MOMENTUM_K * sigma * (hm_f[0] - aw_f[0])
            if variant == "ES":
                delta += _form.STREAK_K * sigma * max(-6.0, min(6.0, hm_f[1] - aw_f[1]))
            delta = max(-0.5 * sigma, min(0.5 * sigma, delta))
            exp_h += delta / 2
            exp_a -= delta / 2
    margin = exp_h - exp_a
    return {
        "p_home": phi(margin / sigma),
        "total": exp_a + exp_h,
        "margin": margin,
        "y": 0.0 if game["home_score"] < game["away_score"] else (0.5 if game["home_score"] == game["away_score"] else 1.0),
        "total_act": game["home_score"] + game["away_score"],
        "margin_act": game["home_score"] - game["away_score"],
    }


def season_key(d: date) -> int:
    """Season a date belongs to: NBA/NHL/NFL seasons straddle the new year."""
    return d.year if d.month >= 7 else d.year - 1


def paired_bootstrap(diffs: list[float], iters: int = 2000) -> dict:
    """Mean per-game squared-error difference and how often it favours the new variant."""
    import random
    rng = random.Random(7)
    n = len(diffs)
    if n < 30:
        return {"n": n, "status": "insufficient sample"}
    mean = sum(diffs) / n
    wins = 0
    means = []
    for _ in range(iters):
        m = sum(diffs[rng.randrange(n)] for _ in range(n)) / n
        means.append(m)
        wins += 1 if m > 0 else 0
    means.sort()
    lo, hi = means[int(0.05 * iters)], means[int(0.95 * iters)]
    return {"n": n,
            "mean_gain_per_game": round(mean, 5),
            "ci90": [round(lo, 5), round(hi, 5)],
            "p_new_better": round(wins / iters, 3)}


def score_league(league_key: str, games: list[dict]) -> dict:
    league = LEAGUE_LABEL[league_key]
    by_date = defaultdict(list)
    for g in games:
        by_date[datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date()].append(g)

    out = {v: {"preds": [], "ys": [], "tot_p": [], "tot_a": [], "mar_p": [], "mar_a": []}
           for v in VARIANTS}
    all_games = list(games)
    seasons = {g["game_id"]: season_key(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date())
               for g in all_games}
    for d in sorted(by_date):
        sk = season_key(d)
        prior = [g for g in all_games
                 if seasons[g["game_id"]] == sk
                 and datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date() < d]
        adjusted = ratings_adj.fit(prior) if prior else None
        for g in by_date[d]:
            for v in VARIANTS:
                r = predict(g, prior, league, v, d, adjusted)
                if not r:
                    continue
                b = out[v]
                b["preds"].append(r["p_home"]); b["ys"].append(r["y"])
                b.setdefault("se", {})[g["game_id"]] = (r["p_home"] - r["y"]) ** 2
                b["tot_p"].append(r["total"]); b["tot_a"].append(r["total_act"])
                b["mar_p"].append(r["margin"]); b["mar_a"].append(r["margin_act"])

    se_a = out["A"].get("se") or {}
    for v in VARIANTS[1:]:
        se_v = out[v].get("se") or {}
        common = sorted(set(se_a) & set(se_v))
        if len(common) >= 30:
            out[v]["vs_A"] = paired_bootstrap([se_a[k] - se_v[k] for k in common])

    report = {"league": league, "games": len(games), "variants": {}}
    for v, b in out.items():
        n = len(b["ys"])
        if n < 30:
            report["variants"][v] = {"n": n, "status": "insufficient sample"}
            continue
        report["variants"][v] = {
            "n": n,
            "brier": round(brier(b["preds"], b["ys"]), 4),
            "log_loss": round(log_loss(b["preds"], b["ys"]), 4),
            "accuracy": round(accuracy(b["preds"], b["ys"]), 4),
            "total_mae": round(st.mean(abs(a - p) for p, a in zip(b["tot_p"], b["tot_a"])), 2),
            "total_bias": round(st.mean(p - a for p, a in zip(b["tot_p"], b["tot_a"])), 2),
            "margin_mae": round(st.mean(abs(a - p) for p, a in zip(b["mar_p"], b["mar_a"])), 2),
            "margin_bias": round(st.mean(p - a for p, a in zip(b["mar_p"], b["mar_a"])), 2),
            "vs_A": b.get("vs_A"),
        }
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--leagues", default="NBA,NFL,NHL,NCAAB,NCAAF")
    ap.add_argument("--days", type=int, default=0, help="ignore games older than N days")
    ap.add_argument("--json", default="data/form_report.json")
    args = ap.parse_args()

    data_dir = Path(__file__).resolve().parent.parent / "data"
    reports = []
    for key in [s.strip().lower() for s in args.leagues.split(",") if s.strip()]:
        games = load_games(data_dir, key)
        if args.days:
            cutoff = date.today().toordinal() - args.days
            games = [g for g in games
                     if datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date().toordinal() >= cutoff]
        if len(games) < 40:
            print(f"{key.upper():<6} only {len(games)} games logged - run engine/ingest/espn_results.py first")
            continue
        reports.append(score_league(key, games))

    for rep in reports:
        print(f"\n=== {rep['league']} ===  ({rep['games']} games logged)")
        va = rep["variants"].get("A", {})
        if "brier" not in va:
            print("  insufficient sample"); continue
        print(f"  {'variant':<34}{'n':>5}{'Brier':>8}{'acc':>7}{'tot MAE':>9}{'tot bias':>10}{'mar MAE':>9}")
        labels = {
            "A": "A  season average (before)",
            "E": "E  + last-10 momentum",
            "ES": "ES + momentum + streak",
            "B": "B  + recency",
            "C": "C  + rest + league trend",
            "D": "D  opponent-adjusted ratings",
        }
        for v in VARIANTS:
            d = rep["variants"].get(v, {})
            if "brier" not in d:
                continue
            print(f"  {labels[v]:<34}{d['n']:>5}{d['brier']:>8.4f}{d['accuracy']*100:>6.1f}%"
                  f"{d['total_mae']:>9.2f}{d['total_bias']:>+10.2f}{d['margin_mae']:>9.2f}")
        for v in VARIANTS[1:]:
            t = rep["variants"].get(v, {}).get("vs_A")
            if t and "ci90" in t:
                print(f"  {v} vs A: {t['mean_gain_per_game']:+.5f} sq-err/game  "
                      f"90% CI [{t['ci90'][0]:+.5f}, {t['ci90'][1]:+.5f}]  "
                      f"P({v} better)={t['p_new_better']:.2f}")
        best = min((v for v in VARIANTS if "brier" in rep["variants"][v]),
                   key=lambda v: rep["variants"][v]["brier"])
        d = rep["variants"]
        print(f"  -> best Brier: {best}   "
              f"Brier {d['A']['brier']:.4f} -> {d[best]['brier']:.4f}   "
              f"totals bias {d['A']['total_bias']:+.2f} -> {d[best]['total_bias']:+.2f}")

    if args.json and reports:
        path = Path(args.json)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path
        path.write_text(json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                                    "reports": reports}, indent=2))
        print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
