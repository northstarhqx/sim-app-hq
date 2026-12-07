"""Log every published prop line to git before the game, so results can't be graded in hindsight.

Mirrors how engine/picks.py treats picks: the number, the probability and the moment it was
published are written down first, and only later does anything get scored. Without this, a
prop could be re-simulated after a player had a big night and the record would be worthless.

Output: data/prop_history.jsonl (append-only), one line per (game, player, stat, line):
    {"logged_at","game_id","sport","player","team","stat","line","over_prob","mean"}

Usage:
    python engine/log_props.py            # every props_*.json on disk
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HISTORY = "prop_history.jsonl"

# Which of the published lines are actually picks: the ones a book would deal
# near -110, backed the way the model leans. Same function engine/picks.py uses,
# so the card and the record can never disagree about which line was picked.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import prop_picks
except Exception:                                # pragma: no cover
    prop_picks = None
LEAGUES = {"nba": "NBA", "nfl": "NFL", "nhl": "NHL"}


def data_dir() -> Path:
    """config imports numpy; a stock python3 does not have it. Props do not need it."""
    try:
        import config
        return config.DATA_DIR
    except Exception:
        return Path(__file__).resolve().parent.parent / "data"


def main() -> None:
    dd = data_dir()
    dd.mkdir(exist_ok=True)
    path = dd / HISTORY
    seen = set()
    if path.exists():
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            seen.add((row.get("game_id"), row.get("player"), row.get("stat"), row.get("line")))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    added = 0
    with path.open("a") as fh:
        for slug, label in LEAGUES.items():
            src = dd / f"props_{slug}.json"
            if not src.exists():
                continue
            doc = json.loads(src.read_text())
            for game_id, rows in (doc.get("games") or {}).items():
                picked = set()
                if prop_picks is not None:
                    picked = {prop_picks.key_of(item) for item in prop_picks.select(rows)}
                for row in rows or []:
                    for line_block in row.get("lines") or []:
                        key = (game_id, row.get("player"), row.get("stat"), line_block.get("line"))
                        if key in seen:
                            continue
                        seen.add(key)
                        fh.write(json.dumps({
                            "logged_at": now,
                            "game_id": game_id,
                            "sport": label,
                            "player": row.get("player"),
                            "team": row.get("team"),
                            "stat": row.get("stat"),
                            "line": line_block.get("line"),
                            "over_prob": line_block.get("over_prob"),
                            "mean": row.get("mean"),
                            "pick": (row.get("player"), row.get("stat"), line_block.get("line")) in picked,
                        }) + "\n")
                        added += 1
    total = sum(1 for _ in path.open())
    print(f"Logged {added} new prop line(s); {total} on file ({path})")


if __name__ == "__main__":
    main()
