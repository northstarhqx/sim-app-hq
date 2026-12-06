"""Backtest the APEX simulation models against real results.

This is the missing feedback loop: it replays each league's *point-in-time* expectation
formula on completed games, scores the resulting win probabilities and totals, and writes a
report you can commit next to the data.

    python engine/backtest.py                  # last 60 days, all leagues
    python engine/backtest.py --days 120       # longer window
    python engine/backtest.py --leagues NBA,NFL
    python engine/backtest.py --no-fetch       # reuse data/backtest_results.jsonl

Outputs
    data/backtest_report.json    headline metrics + reliability table per league
    data/backtest_results.jsonl  cache of completed games (safe to commit, ~100 KB)

Notes
    * Only completed games are used, and ratings for a game are built exclusively from games
      played on earlier dates — no leakage.
    * Constants mirror engine/models/*.py. If you retune a model, update CONSTANTS here too
      (the report stamps the values it used so old reports stay interpretable).
    * NHL is scored with the points-based expectation, which is NOT the shot-and-save model
      that ships in engine/models/nhl.py. Treat its numbers as a floor, not a verdict.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

ESPN = {
    "NBA": "basketball/nba",
    "NFL": "football/nfl",
    "NHL": "hockey/nhl",
}

# Mirror of the tunable constants in engine/models/*.py
CONSTANTS = {
    "NBA": {"shrink": 0.30, "hfa": 2.2, "sigma": 13.0, "approximate": False},
    "NFL": {"shrink": 0.40, "hfa": 1.8, "sigma": 13.6, "approximate": False},
    "NHL": {"shrink": 0.20, "hfa": 0.12, "sigma": 2.50, "approximate": True},
}
MIN_GAMES_BEFORE_PREDICTING = 3     # don't score a team before it has a real sample


# ── helpers ────────────────────────────────────────────────────────────────────────────────
def phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def brier(ps, ys) -> float:
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / len(ps)


def log_loss(ps, ys) -> float:
    e = 1e-9
    return -sum(y * math.log(max(p, e)) + (1 - y) * math.log(max(1 - p, e)) for p, y in zip(ps, ys)) / len(ps)


def accuracy(ps, ys) -> float:
    return sum(1 for p, y in zip(ps, ys) if (p > 0.5) == (y > 0.5)) / len(ps)


def reliability(ps, ys, edges=(0.3, 0.4, 0.5, 0.6, 0.7), min_n=8):
    bounds = [0.0] + list(edges) + [1.0]
    out = []
    for lo, hi in zip(bounds, bounds[1:]):
        idx = [i for i, p in enumerate(ps) if lo <= p < hi]
        if len(idx) < min_n:
            continue
        out.append({
            "bucket": f"{lo:.2f}-{hi:.2f}",
            "n": len(idx),
            "predicted": round(st.mean(ps[i] for i in idx), 4),
            "realised": round(st.mean(ys[i] for i in idx), 4),
            "gap": round(st.mean(ys[i] for i in idx) - st.mean(ps[i] for i in idx), 4),
        })
    return out


def fit_temperature(ps, ys):
    """One-parameter shrink toward 50% (plus offset). Returns (a, b, brier_before, brier_after)."""
    cut = max(30, int(len(ps) * 0.6))
    if len(ps) - cut < 20:
        return None
    best = None
    for i in range(40, 131, 5):          # a from 0.40 to 1.30
        a = i / 100
        for j in range(-50, 51, 5):      # b from -0.50 to 0.50
            b = j / 100
            br = brier([sigmoid(a * logit(p) + b) for p in ps[:cut]], ys[:cut])
            if best is None or br < best[0]:
                best = (br, a, b)
    if best is None:
        return None
    _, a, b = best
    before = brier(ps[cut:], ys[cut:])
    after = brier([sigmoid(a * logit(p) + b) for p in ps[cut:]], ys[cut:])
    return {"temperature": a, "offset": b,
            "brier_raw_out_of_sample": round(before, 4),
            "brier_calibrated_out_of_sample": round(after, 4),
            "delta": round(before - after, 4)}


def massey_fit(played, lam=6.0):
    """Opponent-adjusted ratings from point margins: margin = hfa + r_home - r_away."""
    try:
        import numpy as np
    except ImportError:
        return None, 0.0
    teams = sorted({t for g in played for t in g[:2]})
    if len(played) < len(teams) + 4:
        return None, 0.0
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams) + 1
    A = np.zeros((len(played), n))
    b = np.zeros(len(played))
    for k, (h, a, hs, as_) in enumerate(played):
        A[k, idx[h]] += 1.0
        A[k, idx[a]] -= 1.0
        A[k, -1] = 1.0
        b[k] = hs - as_
    reg = lam * np.eye(n)
    reg[-1, -1] = 0.0
    sol, *_ = np.linalg.lstsq(A.T @ A + reg, A.T @ b, rcond=None)
    return {t: float(sol[i]) for t, i in idx.items()}, float(sol[-1])


# ── harvest ───────────────────────────────────────────────────────────────────────────────
def fetch_day(league: str, d: date, retries: int = 3):
    url = f"https://site.api.espn.com/apis/site/v2/sports/{ESPN[league]}/scoreboard?dates={d:%Y%m%d}"
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=25) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(1.5)
    return {}


def harvest(leagues, days, cache_path: Path, fetch: bool):
    rows = [json.loads(l) for l in cache_path.read_text().splitlines()] if cache_path.exists() else []
    if not fetch:
        return rows
    have = {(r["league"], r["date"]) for r in rows}
    end = date.today()
    with cache_path.open("a") as fh:
        for lg in leagues:
            for back in range(days, -1, -1):
                d = end - timedelta(days=back)
                if (lg, d.isoformat()) in have:
                    continue
                for ev in fetch_day(lg, d).get("events", []):
                    comp = (ev.get("competitions") or [{}])[0]
                    if not comp.get("status", {}).get("type", {}).get("completed"):
                        continue
                    sides = {c["homeAway"]: c for c in comp.get("competitors", []) if "homeAway" in c}
                    if "home" not in sides or "away" not in sides:
                        continue
                    try:
                        hs, as_ = int(sides["home"]["score"]), int(sides["away"]["score"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    row = {
                        "league": lg, "date": d.isoformat(), "id": ev.get("id"),
                        "home": sides["home"]["team"].get("abbreviation"),
                        "away": sides["away"]["team"].get("abbreviation"),
                        "home_score": hs, "away_score": as_,
                        "neutral": bool(comp.get("neutralSite")),
                        "ot": int((comp.get("status") or {}).get("period") or 0) > 4,
                    }
                    rows.append(row)
                    fh.write(json.dumps(row) + "\n")
                time.sleep(0.12)
    return rows


# ── replay + score ────────────────────────────────────────────────────────────────────────
def backtest_league(league: str, rows) -> dict:
    cfg = CONSTANTS[league]
    shrink, hfa, sigma = cfg["shrink"], cfg["hfa"], cfg["sigma"]
    games = sorted([r for r in rows if r["league"] == league], key=lambda r: (r["date"], r["id"] or ""))

    pf, pa, gp = defaultdict(float), defaultdict(float), defaultdict(int)
    lg_pf, lg_team_scores = 0.0, 0
    played: list[tuple] = []
    preds, ys = [], []
    tot_pred, tot_act, mar_pred, mar_act = [], [], [], []
    massey_preds, massey_margins = [], []
    cur_date, pending = None, []

    for r in games:
        if r["date"] != cur_date:
            for h, a, hs, as_ in pending:          # earlier dates only → no leakage
                pf[h] += hs; pa[h] += as_; gp[h] += 1
                pf[a] += as_; pa[a] += hs; gp[a] += 1
                lg_pf += hs + as_; lg_team_scores += 2
                played.append((h, a, hs, as_))
            pending, cur_date = [], r["date"]

        aw, hm, hs, as_ = r["away"], r["home"], r["home_score"], r["away_score"]
        if gp[aw] >= MIN_GAMES_BEFORE_PREDICTING and gp[hm] >= MIN_GAMES_BEFORE_PREDICTING and lg_team_scores:
            lgm = lg_pf / lg_team_scores              # league average points/goals per TEAM
            sh = lambda x: lgm + (1 - shrink) * (x - lgm)
            exp_a = sh(pf[aw] / gp[aw]) + sh(pa[hm] / gp[hm]) - lgm - hfa / 2
            exp_h = sh(pf[hm] / gp[hm]) + sh(pa[aw] / gp[aw]) - lgm + hfa / 2
            margin = exp_h - exp_a
            y = 0.5 if hs == as_ else (1.0 if hs > as_ else 0.0)
            preds.append(phi(margin / sigma)); ys.append(y)
            tot_pred.append(exp_a + exp_h); tot_act.append(hs + as_)
            mar_pred.append(margin); mar_act.append(hs - as_)

            ratings, hfa_hat = massey_fit(played)
            if ratings and hm in ratings and aw in ratings:
                m2 = hfa_hat + ratings[hm] - ratings[aw]
                massey_preds.append(phi(m2 / sigma))
                massey_margins.append((m2, hs - as_))

        pending.append((hm, aw, hs, as_))

    n = len(ys)
    out = {"league": league, "games_scored": n, "constants": cfg}
    if n < 40:
        out["status"] = "insufficient sample"
        return out

    home_rate = sum(1 for r in games if r["home_score"] > r["away_score"]) / max(1, len(games))
    out.update({
        "status": "ok",
        "home_win_rate": round(home_rate, 4),
        "brier": {
            "coin_flip": 0.25,
            "home_rate_constant": round(brier([home_rate] * n, ys), 4),
            "model": round(brier(preds, ys), 4),
            "model_skill_vs_coinflip": round(0.25 - brier(preds, ys), 4),
        },
        "log_loss": round(log_loss(preds, ys), 4),
        "accuracy": round(accuracy(preds, ys), 4),
        "totals": {
            "mae": round(st.mean(abs(a - b) for a, b in zip(tot_pred, tot_act)), 2),
            "bias": round(st.mean(a - b for a, b in zip(tot_pred, tot_act)), 2),
        },
        "margin": {
            "mae": round(st.mean(abs(a - b) for a, b in zip(mar_pred, mar_act)), 2),
            "bias": round(st.mean(a - b for a, b in zip(mar_pred, mar_act)), 2),
        },
        "reliability": reliability(preds, ys),
        "calibration_fit": fit_temperature(preds, ys),
    })
    if massey_preds:
        k = len(massey_preds)
        out["opponent_adjusted"] = {
            "note": "Massey ratings on the same information; isolates the cost of using raw points for/against",
            "brier": round(brier(massey_preds, ys[-k:]), 4),
            "delta_vs_model": round(brier(preds[-k:], ys[-k:]) - brier(massey_preds, ys[-k:]), 4),
            "margin_mae": round(st.mean(abs(a - b) for a, b in massey_margins), 2),
        }
    return out


def print_scoreboard(report: dict) -> None:
    print("\nAPEX SIM — backtest")
    print("=" * 78)
    for lg, r in report["leagues"].items():
        if r.get("status") != "ok":
            print(f"\n{lg}: {r.get('status')} ({r.get('games_scored', 0)} games)")
            continue
        flag = "  (approximate replay — not the shipped shot model)" if r["constants"]["approximate"] else ""
        print(f"\n{lg} — {r['games_scored']} games scored{flag}")
        b = r["brier"]
        print(f"  Brier      model {b['model']:.4f}   coin flip 0.2500   home-rate {b['home_rate_constant']:.4f}"
              f"   skill {b['model_skill_vs_coinflip']:+.4f}")
        if "opponent_adjusted" in r:
            o = r["opponent_adjusted"]
            print(f"  Opp-adj    Brier {o['brier']:.4f}  (Δ {o['delta_vs_model']:+.4f} vs current ratings)")
        print(f"  Log loss   {r['log_loss']:.4f}    accuracy {r['accuracy'] * 100:.1f}%")
        print(f"  Totals     MAE {r['totals']['mae']:.2f}  bias {r['totals']['bias']:+.2f}")
        print(f"  Margin     MAE {r['margin']['mae']:.2f}  bias {r['margin']['bias']:+.2f}")
        cal = r.get("calibration_fit")
        if cal:
            print(f"  Calibration temperature {cal['temperature']:.2f}, offset {cal['offset']:+.2f} →"
                  f" out-of-sample Brier {cal['brier_raw_out_of_sample']:.4f} → {cal['brier_calibrated_out_of_sample']:.4f}"
                  f" (Δ {cal['delta']:+.4f})")
        print("  reliability   bucket      n   predicted  realised   gap")
        for row in r["reliability"]:
            print(f"                {row['bucket']:<10} {row['n']:>3}   {row['predicted'] * 100:6.1f}%  "
                  f"{row['realised'] * 100:6.1f}%  {row['gap'] * 100:+.1f}pp")
    print("\n" + "=" * 78)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--leagues", default="NBA,NFL,NHL")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "backtest_report.json"))
    ap.add_argument("--cache", default=str(Path(__file__).resolve().parent.parent / "data" / "backtest_results.jsonl"))
    ap.add_argument("--no-fetch", action="store_true", help="reuse the cached results file")
    args = ap.parse_args()

    leagues = [x.strip().upper() for x in args.leagues.split(",") if x.strip()]
    unknown = [x for x in leagues if x not in ESPN]
    if unknown:
        sys.exit(f"Unknown league(s): {', '.join(unknown)}")

    cache = Path(args.cache)
    rows = harvest(leagues, args.days, cache, fetch=not args.no_fetch)
    print(f"cached results: {len(rows)} completed games")

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "window_days": args.days,
        "method": "point-in-time replay of each league's expectation formula; ratings built only from earlier dates",
        "leagues": {lg: backtest_league(lg, rows) for lg in leagues},
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print_scoreboard(report)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
