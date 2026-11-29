"""Simulate player props (50,000 trials per player) for NBA, NHL, and NFL
using real season player stats, roster/injury statuses, and game-model context.
Saves data/props_<league>.json

Usage:
    python engine/props/simulate_props.py
    python engine/props/simulate_props.py --quick
    python engine/props/simulate_props.py nba nfl --quick
"""
import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

HEADERS = {"User-Agent": "sim-app/0.1"}
OUT_STATUSES = {"out", "injured reserve", "suspended", "ir"}
NHL_ABBR = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA"}


def load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text())


def get_json(url: str) -> dict:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()


def is_available(player_roster: dict | None) -> tuple[bool, str, bool]:
    if not player_roster:
        return True, "Healthy", False
    st = (player_roster.get("status") or "Healthy").strip()
    if st.lower() in OUT_STATUSES:
        return False, st, bool(player_roster.get("starter"))
    return True, st, bool(player_roster.get("starter"))


def roster_lookup(rosters_data: dict | None, abbr: str) -> tuple[dict, int]:
    """Return ({id/name -> player_dict}, count_of_out_starters)."""
    team = ((rosters_data or {}).get("teams") or {}).get(abbr) or {}
    players = team.get("players") or []
    idx = {}
    out_starters = 0
    for p in players:
        if p.get("espn_id"):
            idx[f"id:{p['espn_id']}"] = p
        if p.get("name"):
            idx[f"name:{p['name'].lower()}"] = p
        if p.get("starter") and (p.get("status") or "").lower() in OUT_STATUSES:
            out_starters += 1
    return idx, out_starters


def find_roster_player(idx: dict, pid: str | None, name: str) -> dict | None:
    if pid and f"id:{pid}" in idx:
        return idx[f"id:{pid}"]
    return idx.get(f"name:{name.lower()}")


def make_lines(arr: np.ndarray, step: float = 1.0, min_line: float = 0.5, count: int = 3) -> list[dict]:
    med = float(np.median(arr))
    if step >= 5:
        center = round(med / step) * step - 0.5
        raw = [center - step, center, center + step]
    elif step == 1.0 and med < 2.0:
        raw = [0.5, 1.5, 2.5]
    else:
        center = math.floor(med) + 0.5
        raw = [center - step, center, center + step]
    lines = sorted({max(min_line, round(x * 2) / 2) for x in raw})
    return [{"line": l, "over_prob": round(float((arr > l).mean()), 4)} for l in lines[:count]]


def summarize_prop(player: dict, stat: str, label: str, arr: np.ndarray, step: float = 1.0) -> dict:
    return {
        "player": player["name"],
        "team": player["team"],
        "pos": player.get("pos") or "?",
        "starter": bool(player.get("starter")),
        "status": player.get("status") or "Healthy",
        "stat": stat,
        "label": label,
        "mean": round(float(arr.mean()), 2),
        "median": round(float(np.median(arr)), 1),
        "p10": round(float(np.percentile(arr, 10)), 1),
        "p25": round(float(np.percentile(arr, 25)), 1),
        "p75": round(float(np.percentile(arr, 75)), 1),
        "p90": round(float(np.percentile(arr, 90)), 1),
        "lines": make_lines(arr, step=step),
    }


def extract_espn_stats(leader_entry: dict) -> dict[str, float]:
    out = {}
    for cat in leader_entry.get("statistics") or []:
        for st in cat.get("stats") or []:
            nm = st.get("name")
            val = st.get("value")
            if nm and isinstance(val, (int, float)):
                out[nm] = float(val)
    return out


# ---------------- NBA ----------------
def fetch_nba_team_players(tid: str) -> list[dict]:
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{tid}/athletes/statistics"
    d = get_json(url)
    players = []
    for cat in d.get("results") or []:
        if cat.get("name") != "game":
            continue
        for entry in cat.get("leaders") or []:
            ath = entry.get("athlete") or {}
            st = extract_espn_stats(entry)
            gp = st.get("gamesPlayed", 0)
            mins = st.get("avgMinutes", 0)
            if gp < 3 or mins < 14:
                continue
            players.append({
                "espn_id": str(ath.get("id") or ""),
                "name": ath.get("displayName") or "",
                "pos": (ath.get("position") or {}).get("abbreviation") or "?",
                "gp": gp,
                "mpg": mins,
                "ppg": st.get("avgPoints", 0.0),
                "rpg": st.get("avgRebounds", 0.0),
                "apg": st.get("avgAssists", 0.0),
                "tpm": st.get("avgThreePointFieldGoalsMade", 0.0),
            })
    return players


def simulate_nba_game_props(rng, game, team_cache, ratings, rosters, n) -> list[dict]:
    props = []
    sim_in = (game.get("simulation") or {}).get("inputs") or {}
    exp_pts_map = sim_in.get("expected_points_before_noise") or {}

    for side in ("away", "home"):
        t = game["teams"][side]
        abbr, tid = t["abbr"], str(t.get("espn_id") or "")
        if not tid:
            continue
        if abbr not in team_cache:
            team_cache[abbr] = fetch_nba_team_players(tid)
            time.sleep(0.08)
        raw_players = team_cache[abbr]
        r_idx, out_starters = roster_lookup(rosters, abbr)

        team_ppg = ((ratings.get(abbr) or {}).get("stats") or {}).get("avgPointsFor")
        exp_pts = exp_pts_map.get(side)
        env_scale = float(np.clip(exp_pts / team_ppg, 0.88, 1.12)) if (team_ppg and exp_pts) else 1.0
        usage_boost = min(1.16, 1.0 + 0.05 * out_starters)

        eligible = []
        for p in raw_players:
            rp = find_roster_player(r_idx, p["espn_id"], p["name"])
            ok, status, is_st = is_available(rp)
            if not ok:
                continue
            q_mult = 0.94 if ("questionable" in status.lower() or "day-to-day" in status.lower()) else 1.0
            eligible.append({
                **p,
                "team": abbr,
                "pos": (rp or {}).get("pos") or p["pos"],
                "status": status,
                "starter": is_st,
                "mult": env_scale * usage_boost * q_mult,
            })

        eligible.sort(key=lambda x: (x["ppg"] + 0.7 * x["apg"] + 0.5 * x["rpg"]), reverse=True)
        team_flow = np.clip(rng.normal(1.0, 0.075, n), 0.75, 1.30)

        for p in eligible[:7]:
            min_noise = np.clip(rng.normal(1.0, 0.14, n), 0.55, 1.40)
            scale = p["mult"] * team_flow * min_noise

            pts = np.maximum(0, np.rint(rng.normal(p["ppg"] * scale, max(2.2, 0.30 * p["ppg"]), n))).astype(int)
            reb = rng.poisson(np.maximum(0.1, p["rpg"] * scale * np.clip(rng.normal(1.0, 0.18, n), 0.5, 1.6)))
            ast = rng.poisson(np.maximum(0.1, p["apg"] * scale * np.clip(rng.normal(1.0, 0.18, n), 0.5, 1.6)))
            tpm = rng.poisson(np.maximum(0.05, p["tpm"] * scale * np.clip(rng.normal(1.0, 0.22, n), 0.4, 1.7)))

            props.append(summarize_prop(p, "points", "Points", pts, step=2.0))
            if p["rpg"] >= 3.0:
                props.append(summarize_prop(p, "rebounds", "Rebounds", reb, step=1.0))
            if p["apg"] >= 2.5:
                props.append(summarize_prop(p, "assists", "Assists", ast, step=1.0))
            if p["tpm"] >= 1.2:
                props.append(summarize_prop(p, "threes", "3-Pointers Made", tpm, step=1.0))
            props.append(summarize_prop(p, "pra", "PRA (Pts+Reb+Ast)", pts + reb + ast, step=2.0))
            props.append(summarize_prop(p, "pr", "Pts + Reb", pts + reb, step=2.0))
            props.append(summarize_prop(p, "pa", "Pts + Ast", pts + ast, step=2.0))
            if p["rpg"] >= 3.0 and p["apg"] >= 2.5:
                props.append(summarize_prop(p, "ra", "Reb + Ast", reb + ast, step=1.0))
    return props


# ---------------- NHL ----------------
def fetch_nhl_team_players(abbr: str) -> dict:
    nhl_code = NHL_ABBR.get(abbr, abbr)
    d = get_json(f"https://api-web.nhle.com/v1/club-stats/{nhl_code}/now")
    skaters, goalies = [], []
    for s in d.get("skaters") or []:
        gp = s.get("gamesPlayed") or 0
        if gp < 3:
            continue
        nm = f"{(s.get('firstName') or {}).get('default', '')} {(s.get('lastName') or {}).get('default', '')}".strip()
        skaters.append({
            "name": nm,
            "pos": s.get("positionCode") or "F",
            "gp": gp,
            "gpg": (s.get("goals") or 0) / gp,
            "apg": (s.get("assists") or 0) / gp,
            "ppg": (s.get("points") or 0) / gp,
            "spg": (s.get("shots") or 0) / gp,
        })
    for g in d.get("goalies") or []:
        gp = g.get("gamesPlayed") or 0
        if gp < 1:
            continue
        nm = f"{(g.get('firstName') or {}).get('default', '')} {(g.get('lastName') or {}).get('default', '')}".strip()
        goalies.append({
            "name": nm,
            "pos": "G",
            "gp": gp,
            "gs": g.get("gamesStarted") or gp,
            "sv_pct": g.get("savePercentage") or 0.900,
            "sa_pg": (g.get("shotsAgainst") or 0) / gp,
        })
    return {"skaters": skaters, "goalies": goalies}


def simulate_nhl_game_props(rng, game, team_cache, rosters, n) -> list[dict]:
    props = []
    sim_in = (game.get("simulation") or {}).get("inputs") or {}
    exp_g_map = sim_in.get("expected_goals") or {}
    exp_s_map = sim_in.get("expected_shots") or {}
    g_info_map = sim_in.get("goalies") or {}

    for side in ("away", "home"):
        opp = "home" if side == "away" else "away"
        abbr = game["teams"][side]["abbr"]
        if abbr not in team_cache:
            team_cache[abbr] = fetch_nhl_team_players(abbr)
            time.sleep(0.08)
        cdata = team_cache[abbr]
        r_idx, _ = roster_lookup(rosters, abbr)

        exp_goals = exp_g_map.get(side)
        exp_shots = exp_s_map.get(side)
        shot_scale = float(np.clip(exp_shots / 29.0, 0.85, 1.18)) if exp_shots else 1.0
        goal_scale = float(np.clip(exp_goals / 3.0, 0.82, 1.20)) if exp_goals else 1.0

        skaters = []
        for s in cdata["skaters"]:
            rp = find_roster_player(r_idx, None, s["name"])
            ok, status, is_st = is_available(rp)
            if not ok:
                continue
            pp_boost = 1.06 if (rp or {}).get("pp_unit") == "PP1" else 1.0
            skaters.append({**s, "team": abbr, "status": status, "starter": is_st, "pp_boost": pp_boost})
        skaters.sort(key=lambda x: (x["ppg"] * 2 + x["spg"] * 0.4), reverse=True)

        team_pace = np.clip(rng.normal(1.0, 0.10, n), 0.70, 1.35)
        for s in skaters[:7]:
            sog_rate = max(0.2, s["spg"] * shot_scale * s["pp_boost"])
            g_rate = max(0.02, s["gpg"] * goal_scale * s["pp_boost"])
            a_rate = max(0.03, s["apg"] * goal_scale * s["pp_boost"])

            sog = rng.poisson(sog_rate * team_pace * rng.gamma(8.0, 1 / 8.0, n))
            goals = rng.poisson(g_rate * team_pace * rng.gamma(6.0, 1 / 6.0, n))
            assists = rng.poisson(a_rate * team_pace * rng.gamma(6.0, 1 / 6.0, n))

            props.append(summarize_prop(s, "sog", "Shots on Goal", sog, step=1.0))
            props.append(summarize_prop(s, "points", "Points (G+A)", goals + assists, step=1.0))
            if s["gpg"] >= 0.22:
                props.append(summarize_prop(s, "goals", "Goals", goals, step=1.0))
            if s["apg"] >= 0.30:
                props.append(summarize_prop(s, "assists", "Assists", assists, step=1.0))

        proj_g_name = (g_info_map.get(side) or {}).get("name")
        proj_sv = (g_info_map.get(side) or {}).get("save_pct_used")
        goalie_pool = cdata["goalies"]
        chosen_g = None
        if proj_g_name:
            chosen_g = next((g for g in goalie_pool if g["name"].lower() == proj_g_name.lower()), None)
        if chosen_g is None and goalie_pool:
            chosen_g = max(goalie_pool, key=lambda x: x["gs"])
        if chosen_g:
            rp = find_roster_player(r_idx, None, chosen_g["name"])
            ok, status, _ = is_available(rp)
            if ok:
                opp_shots_exp = exp_s_map.get(opp) or chosen_g["sa_pg"] or 28.5
                sv_p = float(np.clip(proj_sv or chosen_g["sv_pct"] or 0.902, 0.85, 0.94))
                shots_against = rng.poisson(opp_shots_exp * rng.gamma(25.0, 1 / 25.0, n))
                ga = rng.binomial(shots_against, 1.0 - sv_p)
                saves = shots_against - ga
                g_meta = {"name": chosen_g["name"], "team": abbr, "pos": "G", "starter": True, "status": status}
                props.append(summarize_prop(g_meta, "saves", "Goalie Saves", saves, step=2.0))
                props.append(summarize_prop(g_meta, "goals_allowed", "Goals Allowed", ga, step=1.0))
    return props


# ---------------- NFL ----------------
def fetch_nfl_team_players(tid: str) -> dict:
    url = f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{tid}/athletes/statistics"
    d = get_json(url)
    by_id: dict[str, dict] = {}
    for cat in d.get("results") or []:
        if cat.get("name") in ("passing", "rushing", "receiving", "kicking"):
            for entry in cat.get("leaders") or []:
                ath = entry.get("athlete") or {}
                aid = str(ath.get("id") or "")
                if not aid:
                    continue
                if aid not in by_id:
                    by_id[aid] = {
                        "espn_id": aid,
                        "name": ath.get("displayName") or "",
                        "pos": (ath.get("position") or {}).get("abbreviation") or "?",
                        "stats": {},
                    }
                by_id[aid]["stats"].update(extract_espn_stats(entry))
    return by_id


def simulate_nfl_game_props(rng, game, team_cache, ratings, rosters, n) -> list[dict]:
    props = []
    sim_in = (game.get("simulation") or {}).get("inputs") or {}
    exp_pts_map = sim_in.get("expected_points_before_noise") or {}
    wx_adj = ((game.get("weather") or {}).get("model_adjustment") or {})
    wx_mult = float(wx_adj.get("scoring_multiplier") or 1.0)
    pass_wx = wx_mult ** 1.25
    rush_wx = 1.0 + 0.30 * (1.0 - wx_mult)

    for side in ("away", "home"):
        t = game["teams"][side]
        abbr, tid = t["abbr"], str(t.get("espn_id") or "")
        if not tid:
            continue
        if abbr not in team_cache:
            team_cache[abbr] = fetch_nfl_team_players(tid)
            time.sleep(0.08)
        players_map = team_cache[abbr]
        r_idx, _ = roster_lookup(rosters, abbr)

        r_stats = (ratings.get(abbr) or {}).get("stats") or {}
        gp_team = (r_stats.get("wins", 0) + r_stats.get("losses", 0) + r_stats.get("ties", 0)) or 10
        team_ppg = (r_stats.get("pointsFor") / gp_team) if "pointsFor" in r_stats else None
        exp_pts = exp_pts_map.get(side)
        env_scale = float(np.clip(exp_pts / team_ppg, 0.82, 1.18)) if (team_ppg and exp_pts) else 1.0

        team_flow = np.clip(rng.normal(1.0, 0.11, n), 0.65, 1.40)

        qbs, rbs, wrs, ks = [], [], [], []
        for p in players_map.values():
            st = p["stats"]
            gp = max(1.0, st.get("gamesPlayed") or st.get("teamGamesPlayed") or 1.0)
            if gp < 2:
                continue
            rp = find_roster_player(r_idx, p["espn_id"], p["name"])
            ok, status, is_st = is_available(rp)
            if not ok:
                continue
            pos = (rp or {}).get("pos") or p["pos"]
            rec = {**p, "team": abbr, "pos": pos, "status": status, "starter": is_st, "gp": gp}
            pass_att_pg = (st.get("passingAttempts") or 0.0) / gp
            rush_att_pg = (st.get("rushingAttempts") or 0.0) / gp
            rec_pg = (st.get("receptions") or 0.0) / gp
            fg_att_pg = (st.get("fieldGoalAttempts") or 0.0) / gp

            if pass_att_pg >= 6.0 or (st.get("passingAttempts") or 0) >= 20:
                qbs.append(rec)
            elif (pos == "RB" or rush_att_pg >= 5.0) and rush_att_pg >= 3.0:
                rbs.append(rec)
            if (pos in ("WR", "TE") or rec_pg >= 2.0) and rec_pg >= 1.5 and pass_att_pg < 5:
                wrs.append(rec)
            if fg_att_pg >= 0.8:
                ks.append(rec)

        qbs.sort(key=lambda x: x["stats"].get("passingAttempts", 0) / x["gp"], reverse=True)
        rbs.sort(key=lambda x: x["stats"].get("rushingAttempts", 0) / x["gp"], reverse=True)
        wrs.sort(key=lambda x: x["stats"].get("receivingYards", 0) / x["gp"], reverse=True)
        ks.sort(key=lambda x: x["stats"].get("fieldGoalAttempts", 0) / x["gp"], reverse=True)

        for qb in qbs[:1]:
            st, gp = qb["stats"], qb["gp"]
            py_pg = (st.get("passingYards") or 0) / gp * env_scale * pass_wx
            ptd_pg = (st.get("passingTouchdowns") or 0) / gp * env_scale * pass_wx
            comp_pg = (st.get("completions") or 0) / gp * env_scale * pass_wx
            int_pg = (st.get("interceptions") or 0) / gp
            ry_pg = (st.get("rushingYards") or 0) / gp * rush_wx

            py = np.maximum(0, np.rint(rng.normal(py_pg * team_flow, max(45.0, 0.24 * py_pg), n))).astype(int)
            ptd = rng.poisson(np.maximum(0.2, ptd_pg * team_flow))
            comp = rng.poisson(np.maximum(1.0, comp_pg * np.clip(rng.normal(1.0, 0.12, n), 0.6, 1.4)))
            ints = rng.poisson(np.maximum(0.1, int_pg * np.clip(rng.normal(1.0, 0.2, n), 0.5, 1.6)))
            ry = np.maximum(0, np.rint(rng.gamma(2.2, max(2.0, ry_pg / 2.2), n))).astype(int)

            props.append(summarize_prop(qb, "passing_yards", "Passing Yards", py, step=15.0))
            props.append(summarize_prop(qb, "passing_tds", "Passing TDs", ptd, step=1.0))
            props.append(summarize_prop(qb, "completions", "Completions", comp, step=2.0))
            props.append(summarize_prop(qb, "interceptions", "Interceptions", ints, step=1.0))
            if ry_pg >= 10.0:
                props.append(summarize_prop(qb, "rushing_yards", "Rushing Yards", ry, step=5.0))

        for rb in rbs[:2]:
            st, gp = rb["stats"], rb["gp"]
            ry_pg = (st.get("rushingYards") or 0) / gp * env_scale * rush_wx
            ra_pg = (st.get("rushingAttempts") or 0) / gp * rush_wx
            rtd_pg = (st.get("rushingTouchdowns") or 0) / gp * env_scale
            rec_pg = (st.get("receptions") or 0) / gp
            recy_pg = (st.get("receivingYards") or 0) / gp * pass_wx

            ry = np.maximum(0, np.rint(rng.gamma(3.2, max(3.0, ry_pg / 3.2), n) * team_flow)).astype(int)
            ra = rng.poisson(np.maximum(1.0, ra_pg * team_flow))
            rec = rng.poisson(np.maximum(0.2, rec_pg * np.clip(rng.normal(1.0, 0.15, n), 0.5, 1.5)))
            recy = np.maximum(0, np.rint(rng.gamma(2.0, max(2.0, recy_pg / 2.0), n))).astype(int) if recy_pg >= 5 else np.zeros(n, dtype=int)
            rtd = rng.poisson(np.maximum(0.05, (rtd_pg + (st.get("receivingTouchdowns") or 0) / gp) * team_flow))

            props.append(summarize_prop(rb, "rushing_yards", "Rushing Yards", ry, step=10.0))
            props.append(summarize_prop(rb, "rush_attempts", "Rush Attempts", ra, step=2.0))
            if rec_pg >= 1.5:
                props.append(summarize_prop(rb, "receptions", "Receptions", rec, step=1.0))
                props.append(summarize_prop(rb, "receiving_yards", "Receiving Yards", recy, step=5.0))
            props.append(summarize_prop(rb, "rush_rec_yards", "Rush + Rec Yards", ry + recy, step=10.0))
            props.append(summarize_prop(rb, "anytime_td", "Anytime TD (Total TDs)", rtd, step=1.0))

        for wr in wrs[:3]:
            st, gp = wr["stats"], wr["gp"]
            rec_pg = (st.get("receptions") or 0) / gp * env_scale * pass_wx
            recy_pg = (st.get("receivingYards") or 0) / gp * env_scale * pass_wx
            tgt_pg = (st.get("receivingTargets") or 0) / gp * pass_wx
            td_pg = (st.get("receivingTouchdowns") or 0) / gp * env_scale * pass_wx

            rec = rng.poisson(np.maximum(0.5, rec_pg * team_flow * np.clip(rng.normal(1.0, 0.14, n), 0.5, 1.5)))
            recy = np.maximum(0, np.rint(rng.gamma(2.8, max(3.0, recy_pg / 2.8), n) * team_flow)).astype(int)
            tgt = rng.poisson(np.maximum(1.0, tgt_pg * team_flow))
            td = rng.poisson(np.maximum(0.05, td_pg * team_flow))

            props.append(summarize_prop(wr, "receiving_yards", "Receiving Yards", recy, step=10.0))
            props.append(summarize_prop(wr, "receptions", "Receptions", rec, step=1.0))
            if tgt_pg >= 3.0:
                props.append(summarize_prop(wr, "targets", "Targets", tgt, step=1.0))
            props.append(summarize_prop(wr, "anytime_td", "Receiving TDs", td, step=1.0))

        for k in ks[:1]:
            st, gp = k["stats"], k["gp"]
            fg_pg = (st.get("fieldGoalsMade") or 0) / gp * env_scale * wx_mult
            kpts_pg = (st.get("totalKickingPoints") or 0) / gp * env_scale * wx_mult
            fg = rng.poisson(np.maximum(0.3, fg_pg * team_flow))
            xp = rng.poisson(np.maximum(0.5, max(0.0, kpts_pg - 3 * fg_pg) * team_flow))
            kpts = 3 * fg + xp
            props.append(summarize_prop(k, "fg_made", "Field Goals Made", fg, step=1.0))
            props.append(summarize_prop(k, "kicking_points", "Kicking Points", kpts, step=1.0))

    return props


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("leagues", nargs="*", default=["nba", "nhl", "nfl"])
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--iters", type=int)
    args = parser.parse_args()

    leagues = [x.lower() for x in args.leagues]
    bad = [x for x in leagues if x not in ("nba", "nhl", "nfl")]
    if bad:
        print("Usage: python engine/props/simulate_props.py [nba] [nhl] [nfl] [--quick] [--iters N]")
        sys.exit(1)

    if args.quick:
        n = config.ITERATIONS_QUICK
    elif args.iters is not None:
        if not 50_000 <= args.iters <= 100_000:
            print("--iters must be between 50,000 and 100,000 (use --quick for small tests).")
            sys.exit(1)
        n = args.iters
    else:
        n = config.iterations()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    for lg in leagues:
        sim_data = load_json(config.DATA_DIR / f"sim_{lg}.json")
        if not sim_data or not sim_data.get("games"):
            print(f"{lg.upper()}: missing data/sim_{lg}.json; skipping.")
            continue
        rosters = load_json(config.DATA_DIR / f"rosters_{lg}.json")
        ratings = (load_json(config.DATA_DIR / f"ratings_{lg}.json") or {}).get("teams") or {}

        t0 = time.time()
        team_cache = {}
        games_props = {}
        total_props = 0

        for g in sim_data["games"]:
            rng = config.rng_for_game(f"props|{g['id']}", run_id)
            if lg == "nba":
                plist = simulate_nba_game_props(rng, g, team_cache, ratings, rosters, n)
            elif lg == "nhl":
                plist = simulate_nhl_game_props(rng, g, team_cache, rosters, n)
            else:
                plist = simulate_nfl_game_props(rng, g, team_cache, ratings, rosters, n)
            games_props[g["id"]] = plist
            total_props += len(plist)

        out = {
            "meta": {
                "league": lg.upper(),
                "run_id": run_id,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "iterations": n,
                "games": len(games_props),
                "total_props": total_props,
            },
            "games": games_props,
        }
        path = config.DATA_DIR / f"props_{lg}.json"
        path.write_text(json.dumps(out, indent=2))

        print(f"\n=== {lg.upper()}: {total_props} props across {len(games_props)} game(s) x {n:,} trials in {time.time() - t0:.1f}s ===")
        first_gid = next(iter(games_props))
        for pr in games_props[first_gid][:4]:
            l0 = pr["lines"][0] if pr["lines"] else {}
            print(f"  {pr['team']} {pr['player']} ({pr['pos']}) | {pr['label']}: "
                  f"mean {pr['mean']} (p10 {pr['p10']} - p90 {pr['p90']}) | "
                  f"Over {l0.get('line')}: {l0.get('over_prob', 0) * 100:.1f}%")
        print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
