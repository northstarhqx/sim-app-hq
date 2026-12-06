"""NCAAB Monte Carlo simulation (college team-level model).

Same points-for / points-against baseline as the NBA model, with college
constants and neutral-site handling: a game at the T-Mobile Center is not a
home game for either side, and the extra home edge college basketball carries
is the single biggest constant to get right.


Usage:
    python engine/models/ncaab.py             # full run (50,000 trials per game)
    python engine/models/ncaab.py --quick     # 2,000 trials, for testing
    python engine/models/ncaab.py --iters 100000
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import dist_util  # noqa: E402
import prob_cal  # noqa: E402
import numpy as np  # noqa: E402

# ---- Tunable model constants (visible on purpose) ----
HOME_ADV_NET = 3.2                 # net home-court edge in points (college runs higher than the NBA)
NEUTRAL_HOME_ADV = 0.0             # neutral-site games get no home edge at all
SHRINK = 0.35                      # pull team ratings 35% toward league average
TEAM_SD = 10.8                     # per-team scoring noise (points)
PACE_SD = 0.05                     # shared game-pace variation (5%)
OT_FRACTION = 5 / 40               # an overtime is 5 of 40 minutes
MAX_OT_ROUNDS = 10

CLUTCH_TIE_PROBS = {1: 0.24, 2: 0.18, 3: 0.11}  # late-game close-margin tie compression
# College feeds expose rosters but no dependable injury statuses, so these
# penalties are smaller than the NBA's and rarely fire. They exist so that a
# reported status is never silently ignored.
STARTER_OUT_PEN = 1.10             # pts per missing starter (Out / IR)
STARTER_OUT_CAP = 3.00
STARTER_Q_PEN = 0.40               # pts per Questionable / Day-To-Day starter
STARTER_Q_CAP = 1.20

# How uncertain this model should be, from engine/calibrate_probs.py. When the fit
# has not earned a change this returns the constant above and nothing moves.
TEAM_SD = prob_cal.team_sd("NCAAB", TEAM_SD)


DATA_GAPS = [
    "No reliable injury feed for college teams: most games run with no player adjustment",
    "Ratings are points for/against, not adjusted efficiency - early-season schedules vary wildly in strength",
    "No strength-of-schedule correction yet: a 9-1 record against weak teams still reads as a 9-1 record",
    "Neutral-site games are handled as zero home edge, not as a separate venue effect",
]


def load(name: str) -> dict:
    path = config.DATA_DIR / name
    if not path.exists():
        print(f"Missing {path}. Run the ingest script first.")
        sys.exit(1)
    return json.loads(path.read_text())


def load_rosters():
    path = config.DATA_DIR / "rosters_ncaab.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def ncaab_injury_adj(rosters, abbr):
    entry = rosters.get(abbr) or {}
    roster = entry.get("players") or entry.get("roster") or []
    out_names, q_names = [], []
    for p in roster:
        if not p.get("starter"):
            continue
        st = (p.get("status") or "").strip()
        if st in ("Out", "Injured Reserve"):
            out_names.append(p.get("name") or "Starter")
        elif st in ("Questionable", "Day-To-Day"):
            q_names.append(p.get("name") or "Starter")
    pen = min(STARTER_OUT_CAP, len(out_names) * STARTER_OUT_PEN) + min(STARTER_Q_CAP, len(q_names) * STARTER_Q_PEN)
    return {"pts_delta": -round(pen, 2), "out_starters": out_names, "q_starters": q_names}


def team_rates(entry):
    """Return (points_for, points_against, games_played) or None if data is missing."""
    if not entry:
        return None
    s = entry.get("stats", {})
    if "avgPointsFor" not in s or "avgPointsAgainst" not in s:
        return None
    gp = int(s.get("wins", 0) + s.get("losses", 0))
    return s["avgPointsFor"], s["avgPointsAgainst"], gp


def expected_points(away, home, league_avg, home_adv=None):
    home_adv = HOME_ADV_NET if home_adv is None else home_adv

    def shrunk(x):
        return league_avg + (1 - SHRINK) * (x - league_avg)

    a_off, a_def = shrunk(away[0]), shrunk(away[1])
    h_off, h_def = shrunk(home[0]), shrunk(home[1])
    exp_away = a_off + h_def - league_avg - home_adv / 2
    exp_home = h_off + a_def - league_avg + home_adv / 2
    return exp_away, exp_home


def simulate_game(rng, exp_away, exp_home, n):
    pace = rng.normal(1.0, PACE_SD, n)
    away = np.rint(rng.normal(exp_away * pace, TEAM_SD)).astype(int)
    home = np.rint(rng.normal(exp_home * pace, TEAM_SD)).astype(int)

    # Late-game clutch compression on 1-3 pt regulation finishes (~6% OT overall)
    diff = np.abs(home - away)
    tie_p = np.where(diff == 1, CLUTCH_TIE_PROBS[1],
            np.where(diff == 2, CLUTCH_TIE_PROBS[2],
            np.where(diff == 3, CLUTCH_TIE_PROBS[3], 0.0)))
    force_tie = rng.random(n) < tie_p
    away = np.where(force_tie & (away < home), home, away)
    home = np.where(force_tie & (home < away), away, home)

    went_ot = away == home
    tied = went_ot.copy()
    ot_sd = TEAM_SD * np.sqrt(OT_FRACTION)
    for _ in range(MAX_OT_ROUNDS):
        idx = np.flatnonzero(tied)
        if idx.size == 0:
            break
        away[idx] += np.rint(rng.normal(exp_away * OT_FRACTION * pace[idx], ot_sd)).astype(int)
        home[idx] += np.rint(rng.normal(exp_home * OT_FRACTION * pace[idx], ot_sd)).astype(int)
        tied = away == home

    home_win = home > away
    leftover = away == home            # essentially never happens; coin flip if it does
    if leftover.any():
        home_win[leftover] = rng.random(leftover.sum()) < 0.5
    return away, home, went_ot, home_win


def pct(arr):
    return {f"p{p}": float(np.percentile(arr, p)) for p in (10, 25, 50, 75, 90)}


def summarize(game, away, home, went_ot, home_win, exp_a, exp_h, n, a_gp, h_gp, league_avg):
    total = away + home
    margin = home - away               # positive = home team ahead

    keys = away * 1000 + home
    uniq, counts = np.unique(keys, return_counts=True)
    top = np.argsort(counts)[::-1][:5]
    top_scorelines = [
        {"away": int(uniq[i] // 1000), "home": int(uniq[i] % 1000), "prob": float(counts[i] / n)}
        for i in top
    ]

    edges = np.arange(90, 211, 10)
    hist, _ = np.histogram(total, bins=edges)
    buckets = [
        {"range": f"{int(edges[i])}-{int(edges[i + 1] - 1)}", "prob": float(hist[i] / n)}
        for i in range(len(hist)) if hist[i] > 0
    ]

    p_home = float(home_win.mean())
    return {
        "id": game["id"],
        "sport": "NCAAB",
        "start_time": game["start_time"],
        "status": game["status"],
        "venue": game["venue"],
        "teams": game["teams"],
        "simulation": {
            "iterations": n,
            "model_basis": "points_for_against_college_baseline",
            "win_prob": {"away": 1 - p_home, "home": p_home, "tie": 0.0},
            "overtime_prob": float(went_ot.mean()),
            "score_mean": {"away": float(away.mean()), "home": float(home.mean())},
            "score_median": {"away": float(np.median(away)), "home": float(np.median(home))},
            "total_mean": float(total.mean()),
            "margin_mean": float(margin.mean()),
            "percentiles": {
                "away_points": pct(away),
                "home_points": pct(home),
                "total_points": pct(total),
                "margin": pct(margin),
            },
            # compact CDFs so any spread/total line can be priced (see engine/picks.py)
            "dist": {
                "margin": dist_util.cdf_block(margin),
                "total": dist_util.cdf_block(total),
            },
            "game_script": {
                "close_within_5": float((np.abs(margin) <= 5).mean()),
                "blowout_12_plus": float((np.abs(margin) >= 12).mean()),
                "blowout_15_plus": float((np.abs(margin) >= 15).mean()),
                "overtime": float(went_ot.mean()),
            },
            "top_scorelines": top_scorelines,
            "total_distribution": buckets,
            "inputs": {
                "expected_points_before_noise": {"away": exp_a, "home": exp_h},
                "league_avg_ppg": league_avg,
                "games_played": {"away": a_gp, "home": h_gp},
            },
        },
        "lineups": None,
        "weather": {"available": True, "indoor": True,
                    "summary": "Indoor arena; weather has no model impact"},
        "props": [],
        "news_ids": [],
        "data_gaps": DATA_GAPS,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--iters", type=int)
    args = parser.parse_args()

    if args.quick:
        n = config.ITERATIONS_QUICK
    elif args.iters is not None:
        if not 50_000 <= args.iters <= 100_000:
            print("--iters must be between 50,000 and 100,000 (use --quick for small test runs).")
            sys.exit(1)
        n = args.iters
    else:
        n = config.iterations()

    ratings = load("ratings_ncaab.json")["teams"]
    schedule = load("schedule_ncaab.json")
    games = schedule["games"]
    if not games:
        empty_out = {
            "meta": {
                "league": "NCAAB",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "schedule_date_et": schedule.get("meta", {}).get("date_et"),
                "games": 0,
            },
            "games": [],
        }
        (config.DATA_DIR / "sim_ncaab.json").write_text(json.dumps(empty_out, indent=2))
        print("The saved NBA schedule has no games; wrote empty sim_ncaab.json.")
        sys.exit(0)

    # Teams with no games played report 0.0 and would drag the league average down.
    usable = [
        r["stats"]["avgPointsFor"] for r in ratings.values()
        if r.get("stats", {}).get("avgPointsFor", 0) > 0
        and (r["stats"].get("wins", 0) + r["stats"].get("losses", 0)) > 0
    ]
    league_avg = float(np.mean(usable))
    rosters = load_rosters()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    results, skipped = [], []
    t0 = time.time()

    for g in games:
        a_abbr, h_abbr = g["teams"]["away"]["abbr"], g["teams"]["home"]["abbr"]
        a = team_rates(ratings.get(a_abbr))
        h = team_rates(ratings.get(h_abbr))
        if a is None or h is None:
            skipped.append(f"{a_abbr} @ {h_abbr}")
            continue
        neutral = bool(g.get("neutral"))
        home_adv = NEUTRAL_HOME_ADV if neutral else HOME_ADV_NET
        exp_a, exp_h = expected_points(a, h, league_avg, home_adv)
        inj_a, inj_h = ncaab_injury_adj(rosters, a_abbr), ncaab_injury_adj(rosters, h_abbr)
        exp_a = max(45.0, exp_a + inj_a["pts_delta"])
        exp_h = max(45.0, exp_h + inj_h["pts_delta"])
        rng = config.rng_for_game(g["id"], run_id)
        away, home, went_ot, home_win = simulate_game(rng, exp_a, exp_h, n)
        res = summarize(g, away, home, went_ot, home_win, exp_a, exp_h, n, a[2], h[2], league_avg)
        res["simulation"]["inputs"]["injury_adjustment"] = {"away": inj_a, "home": inj_h}
        res["simulation"]["inputs"]["neutral_site"] = neutral
        res["simulation"]["inputs"]["home_adv_used"] = home_adv
        results.append(res)

    out = {
        "meta": {
            "league": "NCAAB",
            "run_id": run_id,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "iterations": n,
            "schedule_date_et": schedule["meta"].get("date_et"),
            "model_basis": "points_for_against_college_baseline",
            "constants": {"home_adv_net": HOME_ADV_NET, "neutral_home_adv": NEUTRAL_HOME_ADV,
                          "shrink": SHRINK, "team_sd": TEAM_SD, "pace_sd": PACE_SD},
            "league_avg_ppg": league_avg,
            "is_sample": False,
        },
        "games": results,
    }
    path = config.DATA_DIR / "sim_ncaab.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"NCAAB: simulated {len(results)} game(s) x {n:,} trials in {time.time() - t0:.1f}s\n")
    print(f"{'MATCHUP':<14}{'AWAY%':>7}{'HOME%':>8}{'AVG SCORE':>14}{'TOTAL':>8}{'MARGIN(H)':>11}{'OT%':>6}")
    for r in results:
        s = r["simulation"]
        t = r["teams"]
        label = f"{t['away']['abbr']} @ {t['home']['abbr']}"
        print(f"{label:<14}{s['win_prob']['away'] * 100:6.1f}%{s['win_prob']['home'] * 100:7.1f}%"
              f"{s['score_mean']['away']:8.1f}-{s['score_mean']['home']:<5.1f}"
              f"{s['total_mean']:8.1f}{s['margin_mean']:+10.1f}{s['overtime_prob'] * 100:6.1f}")
    if skipped:
        print("\nSkipped (missing team data):", ", ".join(skipped))
    print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
