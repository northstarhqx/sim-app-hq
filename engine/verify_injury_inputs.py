"""Verify that the injury model actually receives player data.

Run after a pipeline build (locally or in Actions):

    python engine/verify_injury_inputs.py data/data.json

It fails loudly if the injury adjustments are silently zero — the exact symptom of the
`roster` / `players` key mismatch in engine/models/*.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "data/data.json")
    if not path.exists():
        sys.exit(f"missing {path} — run engine/run_update.py first")

    bundle = json.loads(path.read_text())
    games = bundle.get("games") or []
    if not games:
        sys.exit("bundle has no games")

    have_block = 0
    with_injury = 0
    total_penalty = 0.0
    per_league: dict[str, dict[str, int]] = {}

    for g in games:
        lg = g.get("sport") or "?"
        adj = ((g.get("simulation") or {}).get("inputs") or {}).get("injury_adjustment")
        stats = per_league.setdefault(lg, {"games": 0, "with_injury": 0})
        stats["games"] += 1
        if not adj:
            continue
        have_block += 1
        named = 0
        for side in ("away", "home"):
            s = adj.get(side) or {}
            named += len(s.get("out_starters") or []) + len(s.get("q_starters") or [])
            total_penalty += abs(float(s.get("pts_delta") or s.get("goals_delta") or 0.0))
        if named:
            with_injury += 1
            stats["with_injury"] += 1

    print(f"games in bundle: {len(games)}")
    print(f"games with an injury_adjustment block: {have_block}")
    print(f"games with at least one named injury: {with_injury}")
    print(f"total absolute adjustment applied: {total_penalty:.2f} points/goals")
    for lg, s in sorted(per_league.items()):
        print(f"  {lg}: {s['with_injury']}/{s['games']} games adjusted")

    if have_block == 0:
        sys.exit("FAIL: no injury_adjustment blocks at all — models are not writing them")
    if with_injury == 0 and len(games) >= 8:
        sys.exit(
            "FAIL: every injury adjustment is empty.\n"
            "      This is the `roster` vs `players` key mismatch in engine/models/*.py.\n"
            "      Apply engine/keyfix.patch, rebuild, and run this again."
        )
    print("\nOK: the injury model is receiving player statuses.")


if __name__ == "__main__":
    main()
