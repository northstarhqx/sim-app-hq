"""NFL Monte Carlo simulation (drive-based baseline model).

Usage:
    python engine/models/nfl.py             # full run (50,000 trials per game)
    python engine/models/nfl.py --quick     # 2,000 trials, for testing
    python engine/models/nfl.py --iters 100000
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import dist_util  # noqa: E402
import form  # noqa: E402
import numpy as np  # noqa: E402

# ---- Tunable model constants (visible on purpose) ----
HOME_ADV_NET = 1.8        # net home-field edge in points
SHRINK = 0.40             # pull team scoring/allowed 40% toward league average
DRIVES_MEAN = 11.0        # ASSUMPTION: possessions per team per game (not in our data)
DRIVES_SD = 1.0
STRENGTH_SD = 2.0         # per-trial uncertainty in each team's true scoring (points)
XP_PROB = 0.94            # extra-point success
MAX_OT_POSS = 6           # possession cap in overtime (about 10 minutes)

# ---- Weather effect assumptions (rules of thumb, NOT yet calibrated; applied to both teams) ----
WIND_SUSTAINED_WEIGHT = 0.7   # effective wind = 70% sustained + 30% gust
WIND_START_MPH = 10.0         # no wind penalty below this
WIND_PER_MPH = 0.0035         # scoring reduction per mph above the start
WIND_CAP = 0.06
RAIN_PER_INCH = 0.35          # scoring reduction per inch of rain in the kickoff hour
RAIN_CAP = 0.04
SNOW_PER_INCH = 0.50          # extra reduction per inch of snowfall in the kickoff hour
SNOW_CAP = 0.03
COLD_PEN_32 = 0.010           # below 32 F
COLD_PEN_20 = 0.020           # below 20 F
TOTAL_CAP = 0.10              # weather never cuts scoring by more than 10%
WEATHER_CONSTANTS = {
    "wind_start_mph": WIND_START_MPH, "wind_per_mph": WIND_PER_MPH, "wind_cap": WIND_CAP,
    "rain_per_inch": RAIN_PER_INCH, "rain_cap": RAIN_CAP, "snow_per_inch": SNOW_PER_INCH,
    "snow_cap": SNOW_CAP, "cold_below_32": COLD_PEN_32, "cold_below_20": COLD_PEN_20,
    "total_cap": TOTAL_CAP, "calibrated": False,
}

LATE_FG_TIE_PROB = 0.14   # 2-minute drill tie chance on 1-3 pt margins (~6% OT)
QB_OUT_PEN = 3.8          # starting QB Out / IR point penalty
QB_Q_PEN = 1.1            # starting QB Questionable penalty
NFL_STARTER_OUT_PEN = 0.45
NFL_STARTER_OUT_CAP = 2.25
NFL_STARTER_Q_PEN = 0.15
NFL_STARTER_Q_CAP = 0.75

DATA_GAPS = [
    "QB and starter injury adjustments use heuristic point weights rather than player-level EPA",
    "Rest days / bye weeks / short weeks / travel not yet included",
    "Pass vs. rush matchup and turnover effects not modeled: opponent yardage allowed is "
    "unavailable from this source, so defense is measured by points allowed",
    f"Possessions per team per game assumed at {DRIVES_MEAN:.0f} (not in our data)",
]


def load_rosters():
    path = config.DATA_DIR / "rosters_nfl.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def nfl_injury_adj(rosters, abbr):
    entry = rosters.get(abbr) or {}
    roster = entry.get("players") or entry.get("roster") or []
    qb_out, qb_q, out_other, q_other = [], [], [], []
    for p in roster:
        if not p.get("starter"):
            continue
        st = (p.get("status") or "").strip()
        is_qb = (p.get("pos") or "").upper() == "QB" or (p.get("depth_slot") or "").upper() == "QB"
        name = p.get("name") or "Starter"
        if st in ("Out", "Injured Reserve"):
            (qb_out if is_qb else out_other).append(name)
        elif st in ("Questionable", "Day-To-Day"):
            (qb_q if is_qb else q_other).append(name)
    pen = (
        (QB_OUT_PEN if qb_out else (QB_Q_PEN if qb_q else 0.0))
        + min(NFL_STARTER_OUT_CAP, len(out_other) * NFL_STARTER_OUT_PEN)
        + min(NFL_STARTER_Q_CAP, len(q_other) * NFL_STARTER_Q_PEN)
    )
    return {
        "pts_delta": -round(pen, 2),
        "qb_out": qb_out,
        "qb_q": qb_q,
        "out_starters": out_other,
        "q_starters": q_other,
    }


def load(name: str) -> dict:
    path = config.DATA_DIR / name
    if not path.exists():
        print(f"Missing {path}. Run the ingest script first.")
        sys.exit(1)
    return json.loads(path.read_text())


def pct(arr):
    return {f"p{p}": float(np.percentile(arr, p)) for p in (10, 25, 50, 75, 90)}


def games_played(st):
    return st.get("wins", 0) + st.get("losses", 0) + st.get("ties", 0)


def scoring_mix(abbr, stats, gp):
    """TDs and FGs per game for a team, or None if the stats feed lacks them."""
    sc = None
    for key, cat in (stats.get(abbr) or {}).items():
        if key.endswith("|scoring"):
            sc = cat
    try:
        td = sc["rushingTouchdowns"]["value"] + sc["receivingTouchdowns"]["value"]
        fg = sc["fieldGoals"]["value"]
        if td is None or fg is None:
            return None
        return td / gp, fg / gp
    except (TypeError, KeyError):
        return None


def build_teams(ratings, stats):
    raw, mixes = {}, []
    for abbr, r in ratings.items():
        st = r.get("stats", {})
        gp = games_played(st)
        if gp < 1 or "pointsFor" not in st or "pointsAgainst" not in st:
            continue
        mix = scoring_mix(abbr, stats, gp)
        raw[abbr] = {"pf": st["pointsFor"] / gp, "pa": st["pointsAgainst"] / gp, "gp": gp, "mix": mix}
        if mix:
            mixes.append(mix)
    league_mix = (float(np.mean([m[0] for m in mixes])), float(np.mean([m[1] for m in mixes])))
    teams = {}
    for abbr, t in raw.items():
        td_pg, fg_pg = t["mix"] or league_mix
        teams[abbr] = {"pf": t["pf"], "pa": t["pa"], "gp": t["gp"], "td_pg": td_pg, "fg_pg": fg_pg,
                       "base": td_pg * (6 + XP_PROB) + fg_pg * 3, "mix_estimated": t["mix"] is None}
    league_ppg = float(np.mean([t["pf"] for t in teams.values()]))
    return teams, league_ppg


def expected_points(a, h, L):
    def sh(x):
        return L + (1 - SHRINK) * (x - L)
    exp_a = sh(a["pf"]) + sh(h["pa"]) - L - HOME_ADV_NET / 2
    exp_h = sh(h["pf"]) + sh(a["pa"]) - L + HOME_ADV_NET / 2
    return max(exp_a, 6.0), max(exp_h, 6.0)


def drive_rates(team, exp_pts):
    """Per-drive touchdown and field-goal probabilities giving `exp_pts` on average."""
    k = exp_pts / team["base"]
    ptd = np.clip(team["td_pg"] / DRIVES_MEAN * k, 0.0, 0.60)
    pfg = np.clip(team["fg_pg"] / DRIVES_MEAN * k, 0.0, 0.35)
    return ptd, pfg


def team_points(rng, drives, ptd, pfg):
    td = rng.binomial(drives, ptd)
    pcond = np.clip(pfg / (1 - ptd), 0.0, 1.0)
    fg = rng.binomial(drives - td, pcond)
    return 6 * td + rng.binomial(td, XP_PROB) + 3 * fg


def play_ot(rng, rates, m):
    """Overtime for m tied games. rates = [(p_td, p_fg) away, (p_td, p_fg) home].
    Returns arrays of points added by each team in overtime."""
    u = rng.random((m, MAX_OT_POSS)).tolist()
    away_first = (rng.random(m) < 0.5).tolist()
    add_a, add_h = [0] * m, [0] * m

    def outcome(x, team):
        ptd, pfg = rates[team]
        if x < ptd:
            return 6          # game-ending TD (no extra point played)
        if x < ptd + pfg:
            return 3
        return 0

    for i in range(m):
        t1 = 0 if away_first[i] else 1
        t2 = 1 - t1
        row, pts, done = u[i], [0, 0], False
        o1 = outcome(row[0], t1)
        if o1 == 6:
            pts[t1] += 6
            done = True
        elif o1 == 3:
            pts[t1] += 3
            o2 = outcome(row[1], t2)
            if o2 == 6:
                pts[t2] += 6
                done = True
            elif o2 == 3:
                pts[t2] += 3          # tied: sudden death continues
            else:
                done = True           # first team wins on the field goal
        else:
            o2 = outcome(row[1], t2)
            if o2 > 0:
                pts[t2] += o2
                done = True
        if not done:
            for k in range(2, MAX_OT_POSS):
                team = t1 if k % 2 == 0 else t2
                o = outcome(row[k], team)
                if o > 0:
                    pts[team] += o
                    break
        add_a[i], add_h[i] = pts[0], pts[1]
    return np.array(add_a), np.array(add_h)


def simulate_game(rng, a, h, exp_a, exp_h, n):
    drives = np.clip(np.rint(rng.normal(DRIVES_MEAN, DRIVES_SD, n)), 8, 14).astype(int)
    ea = np.maximum(exp_a + rng.normal(0, STRENGTH_SD, n), 3.0)
    eh = np.maximum(exp_h + rng.normal(0, STRENGTH_SD, n), 3.0)
    ptd_a, pfg_a = drive_rates(a, ea)
    ptd_h, pfg_h = drive_rates(h, eh)

    reg_a = team_points(rng, drives, ptd_a, pfg_a)
    reg_h = team_points(rng, drives, ptd_h, pfg_h)

    # 2-minute drill tie adjustment on 1-3 pt late margins (~6% OT)
    ndiff = np.abs(reg_h - reg_a)
    late_tie = (ndiff >= 1) & (ndiff <= 3) & (rng.random(n) < LATE_FG_TIE_PROB)
    reg_a = np.where(late_tie & (reg_a < reg_h), reg_h, reg_a)
    reg_h = np.where(late_tie & (reg_h < reg_a), reg_a, reg_h)

    tie = reg_a == reg_h
    fin_a, fin_h = reg_a.copy(), reg_h.copy()
    m = int(tie.sum())
    if m:
        rates = [tuple(float(x) for x in drive_rates(a, exp_a)),
                 tuple(float(x) for x in drive_rates(h, exp_h))]
        add_a, add_h = play_ot(rng, rates, m)
        fin_a[tie] += add_a
        fin_h[tie] += add_h
    return reg_a, reg_h, fin_a, fin_h, tie


def top_scores(a, h, n, k=5):
    keys = a * 1000 + h
    uniq, counts = np.unique(keys, return_counts=True)
    order = np.argsort(counts)[::-1][:k]
    return [{"away": int(uniq[i] // 1000), "home": int(uniq[i] % 1000), "prob": float(counts[i] / n)}
            for i in order]


def load_weather():
    path = config.DATA_DIR / "weather_nfl.json"
    if not path.exists():
        print("Note: data/weather_nfl.json not found; running without weather adjustments.")
        return {}
    return json.loads(path.read_text()).get("games", {})


def weather_adjustment(w):
    """Scoring multiplier (applied to both teams) from kickoff weather. 1.0 = no effect."""
    if not w or not w.get("available") or not w.get("affects_model"):
        return {"multiplier": 1.0, "components": {}, "applied": False}
    wind = w.get("wind_mph") or 0.0
    gust = w.get("gust_mph") or 0.0
    eff_wind = WIND_SUSTAINED_WEIGHT * wind + (1 - WIND_SUSTAINED_WEIGHT) * gust
    wind_pen = min(WIND_CAP, WIND_PER_MPH * max(0.0, eff_wind - WIND_START_MPH))
    rain_pen = min(RAIN_CAP, RAIN_PER_INCH * (w.get("precip_in") or 0.0))
    snow_pen = min(SNOW_CAP, SNOW_PER_INCH * (w.get("snow_in") or 0.0))
    temp = w.get("temp_f")
    if temp is None:
        cold_pen = 0.0
    elif temp < 20:
        cold_pen = COLD_PEN_20
    elif temp < 32:
        cold_pen = COLD_PEN_32
    else:
        cold_pen = 0.0
    total = min(TOTAL_CAP, wind_pen + rain_pen + snow_pen + cold_pen)
    return {"multiplier": 1.0 - total, "applied": True,
            "components": {"effective_wind_mph": eff_wind, "wind": wind_pen, "rain": rain_pen,
                           "snow": snow_pen, "cold": cold_pen, "total_reduction": total}}


def weather_block(venue, w, adj):
    if not w or not w.get("available"):
        return weather_stub(venue)
    block = dict(w)
    block["model_adjustment"] = {
        "applied": adj["applied"],
        "scoring_multiplier": adj["multiplier"],
        "components": adj["components"],
        "assumptions": "General football rules of thumb, not yet calibrated against results",
    }
    return block


def weather_stub(venue):
    if venue.get("indoor") is True:
        return {"available": True, "indoor": True,
                "summary": "Indoor or retractable-roof stadium; roof assumed closed, no weather impact modeled"}
    return {"available": False, "indoor": venue.get("indoor"),
            "summary": "Outdoor stadium; weather not yet loaded or applied to this simulation"}


def summarize(game, reg_a, reg_h, fin_a, fin_h, tie, exp_a, exp_h, n, a, h, L, gaps):
    total = fin_a + fin_h
    margin = fin_h - fin_a
    edges = np.arange(0, 111, 10)
    hist, _ = np.histogram(np.minimum(total, 109), bins=edges)
    buckets = [{"range": f"{int(edges[i])}-{int(edges[i + 1] - 1)}", "prob": float(hist[i] / n)}
               for i in range(len(hist)) if hist[i] > 0]
    return {
        "id": game["id"], "sport": "NFL", "start_time": game["start_time"],
        "status": game["status"], "venue": game["venue"], "teams": game["teams"],
        "simulation": {
            "iterations": n,
            "model_basis": "drive_based_points_baseline",
            "win_prob": {"away": float((fin_a > fin_h).mean()), "home": float((fin_h > fin_a).mean()),
                         "tie": float((fin_a == fin_h).mean())},
            "overtime_prob": float(tie.mean()),
            "score_mean": {"away": float(fin_a.mean()), "home": float(fin_h.mean())},
            "score_median": {"away": float(np.median(fin_a)), "home": float(np.median(fin_h))},
            "regulation_score_mean": {"away": float(reg_a.mean()), "home": float(reg_h.mean())},
            "total_mean": float(total.mean()),
            "margin_mean": float(margin.mean()),
            "percentiles": {"away_points": pct(fin_a), "home_points": pct(fin_h),
                            "total_points": pct(total), "margin": pct(margin)},
            "dist": {"margin": dist_util.cdf_block(margin), "total": dist_util.cdf_block(total)},
            "game_script": {
                "one_score_within_8": float((np.abs(margin) <= 8).mean()),
                "multi_score_9_plus": float((np.abs(margin) >= 9).mean()),
                "blowout_14_plus": float((np.abs(margin) >= 14).mean()),
                "blowout_17_plus": float((np.abs(margin) >= 17).mean()),
                "overtime": float(tie.mean()),
            },
            "top_scorelines": top_scores(fin_a, fin_h, n),
            "total_distribution": buckets,
            "inputs": {
                "expected_points_before_noise": {"away": exp_a, "home": exp_h},
                "season_ppg": {"away": a["pf"], "home": h["pf"]},
                "season_papg": {"away": a["pa"], "home": h["pa"]},
                "league_avg_ppg": L,
                "games_played": {"away": a["gp"], "home": h["gp"]},
            },
        },
        "lineups": None,
        "weather": weather_stub(game["venue"]),
        "props": [],
        "news_ids": [],
        "data_gaps": gaps,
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

    ratings = load("ratings_nfl.json")["teams"]
    stats = load("nfl_team_stats_raw.json")["teams"]
    schedule = load("schedule_nfl.json")
    games = schedule["games"]
    if not games:
        empty_out = {
            "meta": {
                "league": "NFL",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "schedule_date_et": schedule.get("meta", {}).get("date_et"),
                "games": 0,
            },
            "games": [],
        }
        (config.DATA_DIR / "sim_nfl.json").write_text(json.dumps(empty_out, indent=2))
        print("The saved NFL schedule has no games; wrote empty sim_nfl.json.")
        sys.exit(0)

    teams, L = build_teams(ratings, stats)

    # Recency: season-long scoring averages treat a September game like last week's. For the
    # NFL the backtest prefers decay-weighted rates (Brier 0.2197 -> 0.2177 over 585 games).
    rates, weighted_avg = form.decayed_rates("NFL", config.DATA_DIR)
    if rates:
        refreshed = 0
        for abbr, (pf, pa) in rates.items():
            if abbr in teams:
                teams[abbr]["pf"], teams[abbr]["pa"] = pf, pa
                refreshed += 1
        if weighted_avg:
            L = weighted_avg
        print(f"Recency: {refreshed} team ratings decay-weighted "
              f"(half-life {form.HALF_LIFE['NFL']:.0f} days, league {L:.1f} pts)")

    if form.MOMENTUM.get("NFL"):
        print(f"Momentum: last-{form.MOMENTUM_WINDOW} win% + streak on "
              f"(walk-forward: +0.0036 sq-err/game, P(better) 1.00)")

    weather_lookup = load_weather()
    rosters = load_rosters()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    t0 = time.time()
    results, skipped = [], []

    for g in games:
        a_abbr, h_abbr = g["teams"]["away"]["abbr"], g["teams"]["home"]["abbr"]
        a, h = teams.get(a_abbr), teams.get(h_abbr)
        if not a or not h:
            skipped.append(f"{a_abbr} @ {h_abbr}")
            continue
        gaps = list(DATA_GAPS)
        for abbr, t in ((a_abbr, a), (h_abbr, h)):
            if t["mix_estimated"]:
                gaps.append(f"No TD/FG detail for {abbr}; used league-average scoring mix")
        exp_a, exp_h = expected_points(a, h, L)
        inj_a, inj_h = nfl_injury_adj(rosters, a_abbr), nfl_injury_adj(rosters, h_abbr)
        exp_a = max(6.0, exp_a + inj_a["pts_delta"])
        exp_h = max(6.0, exp_h + inj_h["pts_delta"])
        # Momentum: last-10 win% and the current streak, split half each way. On by default
        # only for the NFL - engine/backtest_form.py is the reason, and the numbers are in
        # engine/models/form.py next to the flag.
        mom = form.momentum_delta("NFL", config.DATA_DIR, h_abbr, a_abbr)
        if mom:
            exp_a = max(6.0, exp_a - mom / 2)
            exp_h = max(6.0, exp_h + mom / 2)
        wx = weather_lookup.get(g["id"])
        adj = weather_adjustment(wx)
        exp_a, exp_h = exp_a * adj["multiplier"], exp_h * adj["multiplier"]
        rng = config.rng_for_game(g["id"], run_id)
        reg_a, reg_h, fin_a, fin_h, tie = simulate_game(rng, a, h, exp_a, exp_h, n)
        res = summarize(g, reg_a, reg_h, fin_a, fin_h, tie, exp_a, exp_h, n, a, h, L, gaps)
        res["simulation"]["inputs"]["injury_adjustment"] = {"away": inj_a, "home": inj_h}
        if mom:
            res["simulation"]["inputs"]["momentum"] = {
                "home_points": round(mom / 2, 2), "away_points": round(-mom / 2, 2),
                "rule": f"last {form.MOMENTUM_WINDOW} win% + streak, "
                        f"{form.MOMENTUM_K:.2f} sigma per win%, cap 0.5 sigma",
            }
        res["weather"] = weather_block(g["venue"], wx, adj)
        results.append(res)

    out = {
        "meta": {
            "league": "NFL", "run_id": run_id,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "iterations": n, "schedule_date_et": schedule["meta"].get("date_et"),
            "model_basis": "drive_based_points_baseline",
            "constants": {"home_adv_net": HOME_ADV_NET, "shrink": SHRINK, "drives_mean": DRIVES_MEAN,
                          "strength_sd": STRENGTH_SD, "weather": WEATHER_CONSTANTS},
            "league_avg_ppg": L,
            "is_sample": False,
        },
        "games": results,
    }
    path = config.DATA_DIR / "sim_nfl.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"NFL: simulated {len(results)} game(s) x {n:,} trials in {time.time() - t0:.1f}s\n")
    print(f"{'MATCHUP':<12}{'AWAY%':>7}{'HOME%':>8}{'TIE%':>6}{'AVG SCORE':>14}{'TOTAL':>8}{'MARGIN(H)':>11}{'OT%':>6}")
    for r in results:
        s, t = r["simulation"], r["teams"]
        label = f"{t['away']['abbr']} @ {t['home']['abbr']}"
        print(f"{label:<12}{s['win_prob']['away'] * 100:6.1f}%{s['win_prob']['home'] * 100:7.1f}%"
              f"{s['win_prob']['tie'] * 100:6.1f}"
              f"{s['score_mean']['away']:8.1f}-{s['score_mean']['home']:<5.1f}"
              f"{s['total_mean']:8.1f}{s['margin_mean']:+10.1f}{s['overtime_prob'] * 100:6.1f}")
    if skipped:
        print("\nSkipped (missing team data):", ", ".join(skipped))
    print("\nWeather effect on scoring (outdoor games with kickoff weather):")
    for r in results:
        adj = r["weather"].get("model_adjustment")
        if adj and adj["applied"]:
            t = r["teams"]
            c = adj["components"]
            print(f"  {t['away']['abbr']} @ {t['home']['abbr']}: scoring x{adj['scoring_multiplier']:.3f} "
                  f"(wind {c['wind'] * 100:.1f}%, rain {c['rain'] * 100:.1f}%, "
                  f"snow {c['snow'] * 100:.1f}%, cold {c['cold'] * 100:.1f}%)")
    print(f"\nLeague average points per team per game (from standings): {L:.2f}")
    print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
