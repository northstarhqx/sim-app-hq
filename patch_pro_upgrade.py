"""Step 24 Pro Upgrade:
- Wire real starter injuries & goalie availability into NBA, NHL, and NFL game models
- Calibrate OT / late-game clutch mechanics (~6% NBA/NFL, ~22% NHL)
- Clear stale sim_<lg>.json / props_<lg>.json on 0-game off-days
- Ensure rosters_injuries.py runs before game models in run_update.py
- Add inline SVG favicon to web/index.html
"""
from pathlib import Path

ROOT = Path(".")


def apply_exact(path: Path, edits, marker: str):
    text = path.read_text()
    if marker in text:
        print(f"  [skip] {path} already upgraded.")
        return False
    for old, new in edits:
        n = text.count(old)
        if n != 1:
            raise SystemExit(
                f"PATCH FAILED in {path}: expected 1 match, found {n} for:\n{old[:120]!r}\nNo files changed."
            )
        text = text.replace(old, new)
    path.write_text(text)
    print(f"  [ok]   upgraded {path}")
    return True


# ---------------------------------------------------------------------------
# 1. NBA (engine/models/nba.py)
# ---------------------------------------------------------------------------
NBA_CONST = '''CLUTCH_TIE_PROBS = {1: 0.24, 2: 0.18, 3: 0.11}  # late-game close-margin tie compression
STARTER_OUT_PEN = 1.35             # pts per missing starter (Out / IR)
STARTER_OUT_CAP = 4.50
STARTER_Q_PEN = 0.45               # pts per Questionable / Day-To-Day starter
STARTER_Q_CAP = 1.80

'''

NBA_INJURY_FN = '''def load_rosters():
    path = config.DATA_DIR / "rosters_nba.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def nba_injury_adj(rosters, abbr):
    roster = (rosters.get(abbr) or {}).get("roster", [])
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


'''

NBA_SIM_NEW = '''def simulate_game(rng, exp_away, exp_home, n):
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

    went_ot = away == home'''

NBA_EMPTY = '''    if not games:
        empty_out = {
            "meta": {
                "league": "NBA",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "schedule_date_et": schedule.get("meta", {}).get("date_et"),
                "games": 0,
            },
            "games": [],
        }
        (config.DATA_DIR / "sim_nba.json").write_text(json.dumps(empty_out, indent=2))
        print("The saved NBA schedule has no games; wrote empty sim_nba.json.")
        sys.exit(0)'''

nba_edits = [
    ("DATA_GAPS = [\n    \"Injuries and lineups not yet included\",",
     NBA_CONST + "DATA_GAPS = [\n    \"Starter injury adjustments use per-starter point heuristics rather than player RAPM/BPM\","),
    ("def team_rates(entry):", NBA_INJURY_FN + "def team_rates(entry):"),
    ('''def simulate_game(rng, exp_away, exp_home, n):
    pace = rng.normal(1.0, PACE_SD, n)
    away = np.rint(rng.normal(exp_away * pace, TEAM_SD)).astype(int)
    home = np.rint(rng.normal(exp_home * pace, TEAM_SD)).astype(int)

    went_ot = away == home''', NBA_SIM_NEW),
    ('''    if not games:
        print("The saved NBA schedule has no games. Re-run the schedule script for a day with games.")
        sys.exit(0)''', NBA_EMPTY),
    ('''    usable = [r["stats"]["avgPointsFor"] for r in ratings.values() if "avgPointsFor" in r.get("stats", {})]
    league_avg = float(np.mean(usable))''',
     '''    usable = [r["stats"]["avgPointsFor"] for r in ratings.values() if "avgPointsFor" in r.get("stats", {})]
    league_avg = float(np.mean(usable))
    rosters = load_rosters()'''),
    ('''        exp_a, exp_h = expected_points(a, h, league_avg)
        rng = config.rng_for_game(g["id"], run_id)
        away, home, went_ot, home_win = simulate_game(rng, exp_a, exp_h, n)
        results.append(summarize(g, away, home, went_ot, home_win, exp_a, exp_h, n, a[2], h[2], league_avg))''',
     '''        exp_a, exp_h = expected_points(a, h, league_avg)
        inj_a, inj_h = nba_injury_adj(rosters, a_abbr), nba_injury_adj(rosters, h_abbr)
        exp_a = max(80.0, exp_a + inj_a["pts_delta"])
        exp_h = max(80.0, exp_h + inj_h["pts_delta"])
        rng = config.rng_for_game(g["id"], run_id)
        away, home, went_ot, home_win = simulate_game(rng, exp_a, exp_h, n)
        res = summarize(g, away, home, went_ot, home_win, exp_a, exp_h, n, a[2], h[2], league_avg)
        res["simulation"]["inputs"]["injury_adjustment"] = {"away": inj_a, "home": inj_h}
        results.append(res)'''),
]


# ---------------------------------------------------------------------------
# 2. NHL (engine/models/nhl.py)
# ---------------------------------------------------------------------------
NHL_CONST = '''OT_TIE_ONE_GOAL = 0.15     # 6-on-5 extra-attacker tie rate on 1-goal finishes (~22% OT/SO)
SKATER_OUT_PEN = 0.11       # expected goals reduction per missing top-line starter
SKATER_OUT_CAP = 0.33
SKATER_Q_PEN = 0.04
SKATER_Q_CAP = 0.12

'''

NHL_HELPERS = '''def load_rosters():
    path = config.DATA_DIR / "rosters_nhl.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def nhl_skater_injury_adj(rosters, abbr):
    roster = (rosters.get(abbr) or {}).get("roster", [])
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


'''

NHL_PICK_GOALIE = '''def pick_goalie(goalie_by_team, abbr, league, rosters=None):
    rows = goalie_by_team.get(NHL_ABBR.get(abbr, abbr)) or []
    if not rows:
        return {"name": None, "sv_raw": None, "sv": league.sv, "sa": 0, "gs": 0, "skipped_injured": []}
    roster = ((rosters or {}).get(abbr) or {}).get("roster", [])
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
            "gs": g.get("gamesStarted"), "skipped_injured": skipped}'''

NHL_SIM_NEW = '''def simulate_game(rng, shots_a, shots_h, p_a, p_h, n):
    pace = rng.normal(1.0, PACE_SD, n)
    sh_a = rng.poisson(shots_a * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    sh_h = rng.poisson(shots_h * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    reg_a = rng.binomial(sh_a, p_a)
    reg_h = rng.binomial(sh_h, p_h)

    # 6-on-5 extra-attacker late-tie adjustment on 1-goal regulation games
    tie_6v5 = (np.abs(reg_h - reg_a) == 1) & (rng.random(n) < OT_TIE_ONE_GOAL)
    reg_a = np.where(tie_6v5 & (reg_a < reg_h), reg_h, reg_a)
    reg_h = np.where(tie_6v5 & (reg_h < reg_a), reg_a, reg_h)

    tie = reg_a == reg_h'''

NHL_EMPTY = '''    if not games:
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
        sys.exit(0)'''

nhl_edits = [
    ("import json\n", "import json\nimport re\n"),
    ('NHL_ABBR = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL"}',
     NHL_CONST + 'NHL_ABBR = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA"}'),
    ("def load(name: str) -> dict:", NHL_HELPERS + "def load(name: str) -> dict:"),
    ('''def pick_goalie(goalie_by_team, abbr, league):
    rows = goalie_by_team.get(NHL_ABBR.get(abbr, abbr)) or []
    if not rows:
        return {"name": None, "sv_raw": None, "sv": league.sv, "sa": 0, "gs": 0}
    g = rows[0]                                      # most games started
    sa = g.get("shotsAgainst") or 0
    sv_raw = g.get("savePct")
    if sv_raw is None or sa == 0:
        return {"name": g.get("goalieFullName"), "sv_raw": None, "sv": league.sv, "sa": sa,
                "gs": g.get("gamesStarted")}
    w = sa / (sa + GOALIE_K)
    return {"name": g.get("goalieFullName"), "sv_raw": sv_raw,
            "sv": league.sv + w * (sv_raw - league.sv), "sa": sa, "gs": g.get("gamesStarted")}''',
     NHL_PICK_GOALIE),
    ('''def simulate_game(rng, shots_a, shots_h, p_a, p_h, n):
    pace = rng.normal(1.0, PACE_SD, n)
    sh_a = rng.poisson(shots_a * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    sh_h = rng.poisson(shots_h * pace * np.exp(rng.normal(0, SHOT_NOISE_SD, n)))
    reg_a = rng.binomial(sh_a, p_a)
    reg_h = rng.binomial(sh_h, p_h)

    tie = reg_a == reg_h''', NHL_SIM_NEW),
    ('''    if not games:
        print("The saved NHL schedule has no games. Re-run the schedule script for a day with games.")
        sys.exit(0)''', NHL_EMPTY),
    ("    league = League(teams, goalie_by_team)",
     "    league = League(teams, goalie_by_team)\n    rosters = load_rosters()"),
    ('''        g_a = pick_goalie(goalie_by_team, a_abbr, league)
        g_h = pick_goalie(goalie_by_team, h_abbr, league)
        gaps = [
            "Starting goalie is a projection (most games started), not confirmed",
            "Injuries and lineups not yet included",''',
     '''        g_a = pick_goalie(goalie_by_team, a_abbr, league, rosters)
        g_h = pick_goalie(goalie_by_team, h_abbr, league, rosters)
        inj_a, inj_h = nhl_skater_injury_adj(rosters, a_abbr), nhl_skater_injury_adj(rosters, h_abbr)
        gaps = [
            "Starting goalie is a projection (most games started among healthy goalies), not confirmed",
            "Top-line skater injury penalties use per-starter goal heuristics rather than player GAR/WAR",'''),
    ('''        shots_a, shots_h, p_a, p_h, st_a, st_h = matchup_inputs(away, home, g_a, g_h, league)
        rng = config.rng_for_game(g["id"], run_id)
        s = simulate_game(rng, shots_a, shots_h, p_a, p_h, n)
        results.append(summarize(g, s, n, shots_a, shots_h, p_a, p_h, st_a, st_h, g_a, g_h, league, gaps))''',
     '''        shots_a, shots_h, p_a, p_h, st_a, st_h = matchup_inputs(away, home, g_a, g_h, league)
        p_a = float(np.clip(p_a + inj_a["goals_delta"] / max(shots_a, 1.0), 0.03, 0.30))
        p_h = float(np.clip(p_h + inj_h["goals_delta"] / max(shots_h, 1.0), 0.03, 0.30))
        rng = config.rng_for_game(g["id"], run_id)
        s = simulate_game(rng, shots_a, shots_h, p_a, p_h, n)
        res = summarize(g, s, n, shots_a, shots_h, p_a, p_h, st_a, st_h, g_a, g_h, league, gaps)
        res["simulation"]["inputs"]["injury_adjustment"] = {
            "away": {**inj_a, "skipped_injured_goalies": g_a.get("skipped_injured", [])},
            "home": {**inj_h, "skipped_injured_goalies": g_h.get("skipped_injured", [])},
        }
        results.append(res)'''),
]


# ---------------------------------------------------------------------------
# 3. NFL (engine/models/nfl.py)
# ---------------------------------------------------------------------------
NFL_CONST = '''LATE_FG_TIE_PROB = 0.14   # 2-minute drill tie chance on 1-3 pt margins (~6% OT)
QB_OUT_PEN = 3.8          # starting QB Out / IR point penalty
QB_Q_PEN = 1.1            # starting QB Questionable penalty
NFL_STARTER_OUT_PEN = 0.45
NFL_STARTER_OUT_CAP = 2.25
NFL_STARTER_Q_PEN = 0.15
NFL_STARTER_Q_CAP = 0.75

'''

NFL_HELPERS = '''def load_rosters():
    path = config.DATA_DIR / "rosters_nfl.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("teams", {})


def nfl_injury_adj(rosters, abbr):
    roster = (rosters.get(abbr) or {}).get("roster", [])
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


'''

NFL_SIM_NEW = '''    reg_a = team_points(rng, drives, ptd_a, pfg_a)
    reg_h = team_points(rng, drives, ptd_h, pfg_h)

    # 2-minute drill tie adjustment on 1-3 pt late margins (~6% OT)
    ndiff = np.abs(reg_h - reg_a)
    late_tie = (ndiff >= 1) & (ndiff <= 3) & (rng.random(n) < LATE_FG_TIE_PROB)
    reg_a = np.where(late_tie & (reg_a < reg_h), reg_h, reg_a)
    reg_h = np.where(late_tie & (reg_h < reg_a), reg_a, reg_h)

    tie = reg_a == reg_h'''

NFL_EMPTY = '''    if not games:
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
        sys.exit(0)'''

nfl_edits = [
    ('DATA_GAPS = [\n    "Injuries, QB status and depth charts not yet included",',
     NFL_CONST + 'DATA_GAPS = [\n    "QB and starter injury adjustments use heuristic point weights rather than player-level EPA",'),
    ("def load(name: str) -> dict:", NFL_HELPERS + "def load(name: str) -> dict:"),
    ('''    reg_a = team_points(rng, drives, ptd_a, pfg_a)
    reg_h = team_points(rng, drives, ptd_h, pfg_h)

    tie = reg_a == reg_h''', NFL_SIM_NEW),
    ('''    if not games:
        print("The saved NFL schedule has no games. Re-run the schedule script for a day with games.")
        sys.exit(0)''', NFL_EMPTY),
    ("    weather_lookup = load_weather()",
     "    weather_lookup = load_weather()\n    rosters = load_rosters()"),
    ('''        exp_a, exp_h = expected_points(a, h, L)
        wx = weather_lookup.get(g["id"])
        adj = weather_adjustment(wx)
        exp_a, exp_h = exp_a * adj["multiplier"], exp_h * adj["multiplier"]
        rng = config.rng_for_game(g["id"], run_id)
        reg_a, reg_h, fin_a, fin_h, tie = simulate_game(rng, a, h, exp_a, exp_h, n)
        res = summarize(g, reg_a, reg_h, fin_a, fin_h, tie, exp_a, exp_h, n, a, h, L, gaps)
        res["weather"] = weather_block(g["venue"], wx, adj)
        results.append(res)''',
     '''        exp_a, exp_h = expected_points(a, h, L)
        inj_a, inj_h = nfl_injury_adj(rosters, a_abbr), nfl_injury_adj(rosters, h_abbr)
        exp_a = max(6.0, exp_a + inj_a["pts_delta"])
        exp_h = max(6.0, exp_h + inj_h["pts_delta"])
        wx = weather_lookup.get(g["id"])
        adj = weather_adjustment(wx)
        exp_a, exp_h = exp_a * adj["multiplier"], exp_h * adj["multiplier"]
        rng = config.rng_for_game(g["id"], run_id)
        reg_a, reg_h, fin_a, fin_h, tie = simulate_game(rng, a, h, exp_a, exp_h, n)
        res = summarize(g, reg_a, reg_h, fin_a, fin_h, tie, exp_a, exp_h, n, a, h, L, gaps)
        res["simulation"]["inputs"]["injury_adjustment"] = {"away": inj_a, "home": inj_h}
        res["weather"] = weather_block(g["venue"], wx, adj)
        results.append(res)'''),
]


def main():
    print("Applying Step 24 Pro Upgrade...")
    apply_exact(ROOT / "engine/models/nba.py", nba_edits, "CLUTCH_TIE_PROBS")
    apply_exact(ROOT / "engine/models/nhl.py", nhl_edits, "OT_TIE_ONE_GOAL")
    apply_exact(ROOT / "engine/models/nfl.py", nfl_edits, "LATE_FG_TIE_PROB")

    # 4. Ensure simulate_props.py clears props_<lg>.json on 0-game off-days
    props_path = ROOT / "engine/props/simulate_props.py"
    if props_path.exists():
        pt = props_path.read_text()
        if "wrote empty props_" not in pt and "if not sim_games:" in pt:
            pt = pt.replace(
                'if not sim_games:\n            print(f"{lg.upper()}: no simulated games; skipping.")\n            continue',
                'if not sim_games:\n'
                '            empty_p = {"meta": {"league": lg.upper(), "games": 0, "players": 0}, "games": {}}\n'
                '            (config.DATA_DIR / f"props_{lg}.json").write_text(json.dumps(empty_p, indent=2))\n'
                '            print(f"{lg.upper()}: no simulated games; wrote empty props_{lg}.json.")\n'
                '            continue',
            )
            props_path.write_text(pt)
            print("  [ok]   upgraded engine/props/simulate_props.py (off-day clear)")

    # 5. Ensure rosters_injuries.py runs BEFORE game models in engine/run_update.py
    ru_path = ROOT / "engine/run_update.py"
    if ru_path.exists():
        lines = ru_path.read_text().splitlines()
        idx_ros = next((i for i, l in enumerate(lines) if "rosters_injuries.py" in l), None)
        idx_nba = next((i for i, l in enumerate(lines) if "models/nba.py" in l), None)
        if idx_ros is not None and idx_nba is not None and idx_ros > idx_nba:
            line = lines.pop(idx_ros)
            lines.insert(idx_nba, line)
            ru_path.write_text("\n".join(lines) + "\n")
            print("  [ok]   reordered rosters_injuries.py before models in engine/run_update.py")
        else:
            print("  [ok]   engine/run_update.py step order already ready.")

    # 6. Inline SVG favicon in web/index.html
    html_path = ROOT / "web/index.html"
    if html_path.exists():
        ht = html_path.read_text()
        if 'rel="icon"' not in ht and "</title>" in ht:
            fav = (
                '  <link rel="icon" type="image/svg+xml" '
                'href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 64 64%27%3E'
                '%3Crect width=%2764%27 height=%2764%27 rx=%2716%27 fill=%27%230A84FF%27/%3E'
                '%3Cpath d=%27M32 14L48 48H39L32 32L25 48H16L32 14Z%27 fill=%27white%27/%3E%3C/svg%3E">\n'
            )
            ht = ht.replace("</title>\n", "</title>\n" + fav, 1)
            html_path.write_text(ht)
            print("  [ok]   added inline SVG favicon to web/index.html")

    print("Done! All upgrades applied cleanly.")


if __name__ == "__main__":
    main()
