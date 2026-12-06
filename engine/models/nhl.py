"""NHL Monte Carlo simulation (shot-and-save model).

Usage:
    python engine/models/nhl.py             # full run (50,000 trials per game)
    python engine/models/nhl.py --quick     # 2,000 trials, for testing
    python engine/models/nhl.py --iters 100000
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import dist_util  # noqa: E402
import ratings_adj  # noqa: E402
import numpy as np  # noqa: E402

# ---- Tunable model constants (visible on purpose) ----
HOME_SHOT_BOOST = 0.025     # home team shots x1.025, away x0.975
SHOT_SHRINK = 0.20          # pull shot rates 20% toward league average
FINISH_SHRINK = 0.60        # pull team shooting% 60% toward average (very noisy)
ST_SHRINK = 0.50            # pull PP% / PK% 50% toward average
ST_WEIGHT = 0.50            # weight of the power-play vs penalty-kill matchup term
PP_OPPS = 2.9               # ASSUMPTION: power plays per team per game (not in our data)
GOALIE_K = 1200.0           # shots-faced "prior" for goalie save% shrinkage
SHOT_NOISE_SD = 0.10        # game-to-game variation in shots (per team)
PACE_SD = 0.04              # shared game-tempo variation
OT_GOAL_RATE = 0.92         # expected total goals in a 5-min 3-on-3 OT (~60% end in OT)
SHOOTOUT_HOME_PROB = 0.50   # shootouts are close to a coin flip

# NHL API abbreviations that differ from ESPN's
OT_TIE_ONE_GOAL = 0.15     # 6-on-5 extra-attacker tie rate on 1-goal finishes (~22% OT/SO)
SKATER_OUT_PEN = 0.11       # expected goals reduction per missing top-line starter
SKATER_OUT_CAP = 0.33
SKATER_Q_PEN = 0.04
SKATER_Q_CAP = 0.12

NHL_ABBR = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA"}


def load_rosters():
    path = config.DATA_DIR / "rosters_nhl.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def nhl_skater_injury_adj(rosters, abbr):
    entry = rosters.get(abbr) or {}
    roster = entry.get("players") or entry.get("roster") or []
    out_names, q_names = [], []
    for p in roster:
        if not p.get("starter") or (p.get("pos") or "").upper() == "G":
            continue
        st = (p.get("status") or "").strip()
        if st in ("Out", "Injured Reserve"):
            out_names.append(p.get("name") or "Starter")
        elif st in ("Questionable", "Day-To-Day"):
            q_names.append(p.get("name") or "Starter")
    pen = min(SKATER_OUT_CAP, len(out_names) * SKATER_OUT_PEN) + min(SKATER_Q_CAP, len(q_names) * SKATER_Q_PEN)
    return {"goals_delta": -round(pen, 3), "out_starters": out_names, "q_starters": q_names}


def load(name: str) -> dict:
    path = config.DATA_DIR / name
    if not path.exists():
        print(f"Missing {path}. Run the ingest script first.")
        sys.exit(1)
    return json.loads(path.read_text())


def shrink(x, league, s):
    return league + (1 - s) * (x - league)


def pct(arr):
    return {f"p{p}": float(np.percentile(arr, p)) for p in (10, 25, 50, 75, 90)}


class League:
    """League-wide averages computed from the real data we fetched."""

    def __init__(self, teams, goalie_by_team):
        rows = list(teams.values())
        self.sf = float(np.mean([t["shotsForPerGame"] for t in rows]))
        self.gf = float(np.mean([t["goalsForPerGame"] for t in rows]))
        self.pp = float(np.mean([t["powerPlayPct"] for t in rows]))
        self.pk = float(np.mean([t["penaltyKillPct"] for t in rows]))
        self.team_sh = self.gf / self.sf            # league goals per shot (team view)

        seen = {}
        for glist in goalie_by_team.values():
            for g in glist:
                seen[g["playerId"]] = g
        sa = sum(g.get("shotsAgainst") or 0 for g in seen.values())
        sv = sum(g.get("saves") or 0 for g in seen.values())
        self.sv = sv / sa                           # league save percentage
        # Calibration so an average team vs an average goalie scores the league average
        # (covers empty-net goals, which are not "shots on goal")
        self.scale = self.gf / (self.sf * (1 - self.sv))


def pick_goalie(goalie_by_team, abbr, league, rosters=None):
    rows = goalie_by_team.get(NHL_ABBR.get(abbr, abbr)) or []
    if not rows:
        return {"name": None, "sv_raw": None, "sv": league.sv, "sa": 0, "gs": 0, "skipped_injured": []}
    entry = (rosters or {}).get(abbr) or {}
    roster = entry.get("players") or entry.get("roster") or []
    injured_g = {
        _norm_name(p.get("name"))
        for p in roster
        if (p.get("pos") or "").upper() == "G" and (p.get("status") or "").strip() in ("Out", "Injured Reserve")
    }
    skipped = []
    chosen = rows[0]
    for g in rows:
        nm = _norm_name(g.get("goalieFullName") or "")
        if nm and nm in injured_g:
            skipped.append(g.get("goalieFullName"))
            continue
        chosen = g
        break
    g = chosen
    sa = g.get("shotsAgainst") or 0
    sv_raw = g.get("savePct")
    if sv_raw is None or sa == 0:
        return {"name": g.get("goalieFullName"), "sv_raw": None, "sv": league.sv, "sa": sa,
                "gs": g.get("gamesStarted"), "skipped_injured": skipped}
    w = sa / (sa + GOALIE_K)
    return {"name": g.get("goalieFullName"), "sv_raw": sv_raw,
            "sv": league.sv + w * (sv_raw - league.sv), "sa": sa,
            "gs": g.get("gamesStarted"), "skipped_injured": skipped}


def st_edge(att, dfn, league):
    """Goals per game gained from attacker's power play vs defender's penalty kill."""
    pp = shrink(att["powerPlayPct"], league.pp, ST_SHRINK)
    pk_fail = shrink(1 - dfn["penaltyKillPct"], 1 - league.pk, ST_SHRINK)
    return PP_OPPS * ((pp - league.pp) + (pk_fail - (1 - league.pk))) * ST_WEIGHT


def matchup_inputs(away, home, g_away, g_home, league):
    sf_a = shrink(away["shotsForPerGame"], league.sf, SHOT_SHRINK)
    sa_a = shrink(away["shotsAgainstPerGame"], league.sf, SHOT_SHRINK)
    sf_h = shrink(home["shotsForPerGame"], league.sf, SHOT_SHRINK)
    sa_h = shrink(home["shotsAgainstPerGame"], league.sf, SHOT_SHRINK)

    shots_a = (sf_a + sa_h - league.sf) * (1 - HOME_SHOT_BOOST)
    shots_h = (sf_h + sa_a - league.sf) * (1 + HOME_SHOT_BOOST)

    f_a = 1 + (1 - FINISH_SHRINK) * ((away["goalsForPerGame"] / away["shotsForPerGame"]) / league.team_sh - 1)
    f_h = 1 + (1 - FINISH_SHRINK) * ((home["goalsForPerGame"] / home["shotsForPerGame"]) / league.team_sh - 1)

    st_a = st_edge(away, home, league)
    st_h = st_edge(home, away, league)

    p_a = league.scale * f_a * (1 - g_home["sv"]) + st_a / shots_a
    p_h = league.scale * f_h * (1 - g_away["sv"]) + st_h / shots_h
    p_a, p_h = float(np.clip(p_a, 0.03, 0.30)), float(np.clip(p_h, 0.03, 0.30))
    return shots_a, shots_h, p_a, p_h, st_a, st_h


def simulate_game(rng, shots_a, shots_h, p_a, p_h, n):
    pace = rng.normal(1.0, PACE_SD, n)
    sh_a = rng.poisson(shots_a * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    sh_h = rng.poisson(shots_h * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    reg_a = rng.binomial(sh_a, p_a)
    reg_h = rng.binomial(sh_h, p_h)

    # 6-on-5 extra-attacker late-tie adjustment on 1-goal regulation games
    tie_6v5 = (np.abs(reg_h - reg_a) == 1) & (rng.random(n) < OT_TIE_ONE_GOAL)
    reg_a = np.where(tie_6v5 & (reg_a < reg_h), reg_h, reg_a)
    reg_h = np.where(tie_6v5 & (reg_h < reg_a), reg_a, reg_h)

    tie = reg_a == reg_h
    eg_a, eg_h = shots_a * p_a, shots_h * p_h
    lam_a = OT_GOAL_RATE * eg_a / (eg_a + eg_h)
    lam_h = OT_GOAL_RATE - lam_a
    t_a = rng.exponential(1 / lam_a, n)             # time to first OT goal (OT length = 1.0)
    t_h = rng.exponential(1 / lam_h, n)
    ot_goal = tie & (np.minimum(t_a, t_h) <= 1.0)
    away_ot = ot_goal & (t_a < t_h)
    home_ot = ot_goal & (t_h <= t_a)
    shootout = tie & ~ot_goal
    so_home = rng.random(n) < SHOOTOUT_HOME_PROB
    home_so = shootout & so_home
    away_so = shootout & ~so_home

    fin_a = reg_a + (away_ot | away_so).astype(int)
    fin_h = reg_h + (home_ot | home_so).astype(int)
    home_win = (reg_h > reg_a) | home_ot | home_so
    return {"reg_a": reg_a, "reg_h": reg_h, "fin_a": fin_a, "fin_h": fin_h, "tie": tie,
            "ot_goal": ot_goal, "shootout": shootout, "home_win": home_win,
            "sh_a": sh_a, "sh_h": sh_h}


def top_scores(a, h, n, k=5):
    keys = a * 100 + h
    uniq, counts = np.unique(keys, return_counts=True)
    order = np.argsort(counts)[::-1][:k]
    return [{"away": int(uniq[i] // 100), "home": int(uniq[i] % 100), "prob": float(counts[i] / n)}
            for i in order]


def summarize(game, s, n, shots_a, shots_h, p_a, p_h, st_a, st_h, g_a, g_h, league, gaps):
    fa, fh = s["fin_a"], s["fin_h"]
    total = fa + fh
    margin = fh - fa
    p_home = float(s["home_win"].mean())

    counts = np.bincount(np.minimum(total, 12), minlength=13) / n
    dist = [{"goals": (str(i) if i < 12 else "12+"), "prob": float(counts[i])} for i in range(13)]

    def goalie_line(g):
        if g["name"] is None:
            return None
        return {"name": g["name"], "pos": "G", "starter": True, "status": "unconfirmed",
                "note": f"Projected: most games started ({g['gs']}). Save% {g['sv_raw']}"}

    lineups = None
    if g_a["name"] or g_h["name"]:
        lineups = {"away": [x for x in [goalie_line(g_a)] if x],
                   "home": [x for x in [goalie_line(g_h)] if x]}

    return {
        "id": game["id"], "sport": "NHL", "start_time": game["start_time"],
        "status": game["status"], "venue": game["venue"], "teams": game["teams"],
        "simulation": {
            "iterations": n,
            "model_basis": "shots_and_saves",
            "win_prob": {"away": 1 - p_home, "home": p_home, "tie": 0.0},
            "regulation": {
                "away_win": float((s["reg_a"] > s["reg_h"]).mean()),
                "home_win": float((s["reg_h"] > s["reg_a"]).mean()),
                "tie_going_to_ot": float(s["tie"].mean()),
            },
            "overtime_prob": float(s["tie"].mean()),
            "decided_in_ot_prob": float(s["ot_goal"].mean()),
            "shootout_prob": float(s["shootout"].mean()),
            "score_mean": {"away": float(fa.mean()), "home": float(fh.mean())},
            "score_median": {"away": float(np.median(fa)), "home": float(np.median(fh))},
            "regulation_score_mean": {"away": float(s["reg_a"].mean()), "home": float(s["reg_h"].mean())},
            "total_mean": float(total.mean()),
            "margin_mean": float(margin.mean()),
            "percentiles": {
                "away_goals": pct(fa), "home_goals": pct(fh),
                "total_goals": pct(total), "margin": pct(margin),
            },
            "dist": {"margin": dist_util.cdf_block(margin), "total": dist_util.cdf_block(total)},
            "puck_line": {
                "home_minus_1_5": float((margin >= 2).mean()),
                "away_minus_1_5": float((margin <= -2).mean()),
            },
            "game_script": {
                "one_goal_game": float((np.abs(margin) == 1).mean()),
                "two_plus_goal_win": float((np.abs(margin) >= 2).mean()),
                "three_plus_goal_win": float((np.abs(margin) >= 3).mean()),
                "overtime": float(s["tie"].mean()),
            },
            "top_scorelines_final": top_scores(fa, fh, n),
            "top_scorelines_regulation": top_scores(s["reg_a"], s["reg_h"], n),
            "total_goals_distribution": dist,
            "inputs": {
                "expected_shots": {"away": shots_a, "home": shots_h},
                "goal_prob_per_shot": {"away": p_a, "home": p_h},
                "special_teams_edge_goals": {"away": st_a, "home": st_h},
                "goalies": {
                    "away": {"name": g_a["name"], "save_pct_raw": g_a["sv_raw"], "save_pct_used": g_a["sv"]},
                    "home": {"name": g_h["name"], "save_pct_raw": g_h["sv_raw"], "save_pct_used": g_h["sv"]},
                },
            },
        },
        "lineups": lineups,
        "weather": {"available": True, "indoor": True,
                    "summary": "Indoor arena; weather has no model impact"},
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

    teams = load("nhl_team_stats.json")["teams"]
    goalie_by_team = load("nhl_goalies.json")["goalies_by_team"]
    schedule = load("schedule_nhl.json")
    games = schedule["games"]
    if not games:
        empty_out = {
            "meta": {
                "league": "NHL",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "schedule_date_et": schedule.get("meta", {}).get("date_et"),
                "games": 0,
            },
            "games": [],
        }
        (config.DATA_DIR / "sim_nhl.json").write_text(json.dumps(empty_out, indent=2))
        print("The saved NHL schedule has no games; wrote empty sim_nhl.json.")
        sys.exit(0)

    league = League(teams, goalie_by_team)
    rosters = load_rosters()
    # Opponent-adjusted strength corrections (engine/models/ratings_adj.py). Hockey only:
    # the backtest prefers it here and rejects it for the NFL and NBA.
    ADJ_CORR = ratings_adj.net_corrections("NHL", config.DATA_DIR)
    if ADJ_CORR:
        moved = sum(1 for v in ADJ_CORR.values() if abs(v) >= 0.05)
        print(f"Opponent adjustment: {len(ADJ_CORR)} teams rated, "
              f"{moved} moved by 0.05 goals or more")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    t0 = time.time()
    results, skipped, labels = [], [], []

    for g in games:
        a_abbr, h_abbr = g["teams"]["away"]["abbr"], g["teams"]["home"]["abbr"]
        away, home = teams.get(a_abbr), teams.get(h_abbr)
        if not away or not home:
            skipped.append(f"{a_abbr} @ {h_abbr}")
            continue
        g_a = pick_goalie(goalie_by_team, a_abbr, league, rosters)
        g_h = pick_goalie(goalie_by_team, h_abbr, league, rosters)
        inj_a, inj_h = nhl_skater_injury_adj(rosters, a_abbr), nhl_skater_injury_adj(rosters, h_abbr)
        gaps = [
            "Starting goalie is a projection (most games started among healthy goalies), not confirmed",
            "Top-line skater injury penalties use per-starter goal heuristics rather than player GAR/WAR",
            "Rest days / back-to-backs / travel not yet included",
            f"Penalties per game not available from this source; assumed {PP_OPPS} per team",
            "Empty-net goals folded into a league-wide calibration factor",
        ]
        for abbr, gl in ((a_abbr, g_a), (h_abbr, g_h)):
            if gl["name"] is None:
                gaps.append(f"No goalie data for {abbr}; used a league-average goalie")

        shots_a, shots_h, p_a, p_h, st_a, st_h = matchup_inputs(away, home, g_a, g_h, league)

        # Opponent adjustment, hockey only: over 2,074 games this beat the raw-goals rating
        # by 0.0044 Brier with P(better)=1.00. The correction nudges each side's expected
        # goals by half the difference in adjusted strength, so the total is untouched and
        # only the margin moves.
        if ADJ_CORR:
            d = (ADJ_CORR.get(h_abbr, 0.0) - ADJ_CORR.get(a_abbr, 0.0)) / 2.0
            if d:
                p_h = float(np.clip(p_h + d / shots_h, 0.03, 0.30))
                p_a = float(np.clip(p_a - d / shots_a, 0.03, 0.30))
        p_a = float(np.clip(p_a + inj_a["goals_delta"] / max(shots_a, 1.0), 0.03, 0.30))
        p_h = float(np.clip(p_h + inj_h["goals_delta"] / max(shots_h, 1.0), 0.03, 0.30))
        rng = config.rng_for_game(g["id"], run_id)
        s = simulate_game(rng, shots_a, shots_h, p_a, p_h, n)
        res = summarize(g, s, n, shots_a, shots_h, p_a, p_h, st_a, st_h, g_a, g_h, league, gaps)
        res["simulation"]["inputs"]["injury_adjustment"] = {
            "away": {**inj_a, "skipped_injured_goalies": g_a.get("skipped_injured", [])},
            "home": {**inj_h, "skipped_injured_goalies": g_h.get("skipped_injured", [])},
        }
        results.append(res)
        labels.append((g_a["name"] or "league avg", g_h["name"] or "league avg"))

    out = {
        "meta": {
            "league": "NHL", "run_id": run_id,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "iterations": n, "schedule_date_et": schedule["meta"].get("date_et"),
            "model_basis": "shots_and_saves",
            "constants": {"home_shot_boost": HOME_SHOT_BOOST, "shot_shrink": SHOT_SHRINK,
                          "finish_shrink": FINISH_SHRINK, "st_weight": ST_WEIGHT,
                          "pp_opps_assumed": PP_OPPS, "goalie_k": GOALIE_K},
            "league_avgs": {"goals_per_game": league.gf, "shots_per_game": league.sf,
                            "save_pct": league.sv},
            "is_sample": False,
        },
        "games": results,
    }
    path = config.DATA_DIR / "sim_nhl.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"NHL: simulated {len(results)} game(s) x {n:,} trials in {time.time() - t0:.1f}s\n")
    print(f"{'MATCHUP':<12}{'AWAY%':>7}{'HOME%':>8}{'AVG GOALS':>12}{'TOTAL':>7}{'OT/SO%':>8}   GOALIES (away / home)")
    for r, (ga, gh) in zip(results, labels):
        s_, t = r["simulation"], r["teams"]
        label = f"{t['away']['abbr']} @ {t['home']['abbr']}"
        print(f"{label:<12}{s_['win_prob']['away'] * 100:6.1f}%{s_['win_prob']['home'] * 100:7.1f}%"
              f"{s_['score_mean']['away']:7.2f}-{s_['score_mean']['home']:<5.2f}"
              f"{s_['total_mean']:6.2f}{s_['overtime_prob'] * 100:8.1f}   {ga} / {gh}")
    if skipped:
        print("\nSkipped (missing team data):", ", ".join(skipped))

    # Calibration check: league-average team vs league-average goalie
    rng = config.rng_for_game("calibration-check", run_id)
    pace = rng.normal(1.0, PACE_SD, 200_000)
    shots = rng.poisson(league.sf * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, 200_000)))
    goals = rng.binomial(shots, league.scale * (1 - league.sv))
    print(f"\nCalibration check: simulated avg goals per team = {goals.mean():.3f} "
          f"vs real league avg = {league.gf:.3f}")
    print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
