"""One-command pipeline runner: fetches schedules, stats, weather, news,
rosters/injuries, runs Monte Carlo game & player prop simulations,
and builds data/data.json.

Usage:
    python engine/run_update.py
    python engine/run_update.py --quick
    python engine/run_update.py --iters 100000
    python engine/run_update.py --skip-ingest
    python engine/run_update.py --leagues nba nhl
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


PRO_LEAGUES = ("nba", "nhl", "nfl")

# Steps whose failure must not stop the night's build.
SOFT_STEPS = ("Market lines", "Market picks", "Settle logged picks",
              "Game log (recency & rest)", "Form backtest", "Probability calibration",
              "Player box scores", "Log prop lines", "Settle props")


def run_step(label: str, cmd: list[str]) -> bool:
    print(f"\n>>> {label}")
    print("   ", " ".join(cmd[1:]))
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=ROOT)
    dt = time.time() - t0
    if proc.returncode != 0:
        print(f"!!! FAILED ({dt:.1f}s): {label} (exit {proc.returncode})")
        return False
    print(f"    OK ({dt:.1f}s)")
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="Run 2,000 trials instead of 50,000")
    parser.add_argument("--iters", type=int, help="Trial count between 50,000 and 100,000")
    parser.add_argument("--skip-ingest", action="store_true", help="Reuse saved data/ files without fetching")
    parser.add_argument("--date", help="Optional US Eastern date YYYYMMDD for schedules")
    parser.add_argument("--leagues", nargs="+", default=["nba", "nhl", "nfl", "ncaab", "ncaaf"],
                        choices=["nba", "nhl", "nfl", "ncaab", "ncaaf"],
                        help="Which leagues to run")
    args = parser.parse_args()

    if args.iters is not None and not (50_000 <= args.iters <= 100_000):
        print("--iters must be between 50,000 and 100,000 (use --quick for fast tests).")
        sys.exit(1)

    leagues = list(dict.fromkeys(args.leagues))
    # Props and news feeds only exist for the pro leagues; college slates still
    # get schedules, ratings, weather, rosters, simulations and picks.
    pro_leagues = [lg for lg in leagues if lg in PRO_LEAGUES]
    sim_flags = ["--quick"] if args.quick else (["--iters", str(args.iters)] if args.iters else [])

    steps: list[tuple[str, list[str]]] = []

    if not args.skip_ingest:
        for lg in leagues:
            cmd = [PY, "engine/ingest/espn_schedule.py", lg]
            if args.date:
                cmd.append(args.date)
            steps.append((f"Schedule ({lg.upper()})", cmd))

        for lg in leagues:
            steps.append((f"Standings/Ratings ({lg.upper()})", [PY, "engine/ingest/espn_ratings.py", lg]))

        # Game logs: scores with dates, which is what recency and rest are built from.
        # Cheap (one concurrent sweep per league) and every model reads it.
        steps.append(("Game log (recency & rest)", [PY, "engine/ingest/espn_results.py", *leagues,
                                                   "--days", "120", "--merge"]))

        if "nhl" in leagues:
            steps.append(("NHL Team & Goalie Stats", [PY, "engine/ingest/nhl_stats.py"]))
        if "nfl" in leagues:
            steps.append(("NFL Team Stats", [PY, "engine/ingest/espn_nfl_stats.py"]))

        steps.append(("Kickoff Weather (Open-Meteo)", [PY, "engine/ingest/weather.py", *leagues]))
        steps.append(("Rosters, Starters & Injuries", [PY, "engine/ingest/rosters_injuries.py", *leagues]))
        if pro_leagues:
            steps.append(("League News Feeds", [PY, "engine/ingest/espn_news.py", *pro_leagues]))

        # Posted lines. Optional on purpose: if ESPN has no prices for a slate the
        # simulations still run, the picks tab simply has nothing to grade.
        for lg in leagues:
            cmd = [PY, "engine/ingest/odds.py", lg]
            if args.date:
                cmd.append(args.date)
            steps.append((f"Market lines ({lg.upper()})", cmd))

    for lg in leagues:
        steps.append((f"{lg.upper()} Game Simulation", [PY, f"engine/models/{lg}.py", *sim_flags]))

    if pro_leagues:
        steps.append(("Player Props Simulation", [PY, "engine/props/simulate_props.py", *pro_leagues, *sim_flags]))
        # Props are logged before kickoff exactly like picks: the line and the probability go
        # into git first, so nothing can be re-simulated after the player has played.
        steps.append(("Log prop lines", [PY, "engine/log_props.py"]))
    # Settle yesterday's card first: the record feeds engine/calibrate.py, and the
    # fitted weights are what today's picks are graded with.
    steps.append(("Settle logged picks", [PY, "engine/settle_picks.py"]))
    steps.append(("Player box scores", [PY, "engine/ingest/espn_boxscores.py", *leagues, "--days", "7"]))
    steps.append(("Settle props", [PY, "engine/settle_props.py"]))
    steps.append(("Market picks (model vs posted line)", [PY, "engine/picks.py", "--leagues", *leagues]))
    # Keeps the answer to "does this feature actually help?" current, next to the data.
    steps.append(("Form backtest", [PY, "engine/backtest_form.py"]))
    # Re-measures how certain each model should be. Writes data/prob_calibration.json, which
    # the models read at import: a change only takes effect once it beats the constant on a
    # paired bootstrap.
    steps.append(("Probability calibration", [PY, "engine/calibrate_probs.py"]))
    steps.append(("Assemble data/data.json", [PY, "engine/assemble.py"]))

    t_start = time.time()
    failures = []
    for label, cmd in steps:
        ok = run_step(label, cmd)
        if not ok:
            if label.startswith(SOFT_STEPS):
                print("    (optional step - continuing without it)")
            else:
                failures.append(label)

    print("\n" + "=" * 60)
    print(f"Pipeline finished in {time.time() - t_start:.1f}s")
    if failures:
        print("Steps with errors:", ", ".join(failures))
        sys.exit(1)
    print("All steps succeeded. Ready: data/data.json")


if __name__ == "__main__":
    main()
