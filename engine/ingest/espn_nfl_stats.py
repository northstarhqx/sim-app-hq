"""Fetch NFL team season stats from ESPN's public team-statistics feed.
Saves a flattened copy to data/nfl_team_stats_raw.json

Usage:
    python engine/ingest/espn_nfl_stats.py
"""
import json
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{id}/statistics"


def find_categories(node, path=(), found=None):
    """Find every 'categories' list anywhere in the response, remembering where it was."""
    if found is None:
        found = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "categories" and isinstance(v, list):
                for cat in v:
                    found.append((".".join(path), cat))
            else:
                find_categories(v, path + (str(k),), found)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            find_categories(item, path + (str(i),), found)
    return found


def flatten(raw: dict) -> dict:
    out = {}
    for path, cat in find_categories(raw):
        cname = cat.get("name") or cat.get("displayName") or "unknown"
        key = f"{path}|{cname}" if path else cname
        stats = {}
        for s in cat.get("stats", []):
            name = s.get("name")
            if name is None:
                continue
            entry = {"value": s.get("value")}
            if "perGameValue" in s:
                entry["perGame"] = s["perGameValue"]
            stats[name] = entry
        out[key] = stats
    return out


def fmt(entry: dict) -> str:
    v = entry.get("value")
    txt = f"{v:.2f}" if isinstance(v, (int, float)) else str(v)
    if "perGame" in entry and isinstance(entry["perGame"], (int, float)):
        txt += f" (pg {entry['perGame']:.2f})"
    return txt


def main() -> None:
    ratings = json.loads((config.DATA_DIR / "ratings_nfl.json").read_text())["teams"]
    session = requests.Session()
    session.headers["User-Agent"] = "sim-app/0.1"

    result, failed, empty = {}, [], []
    for abbr, t in sorted(ratings.items()):
        try:
            resp = session.get(URL.format(id=t["espn_id"]), timeout=20)
            resp.raise_for_status()
            raw = resp.json()
        except Exception as e:
            failed.append(f"{abbr}: {e}")
            continue
        flat = flatten(raw)
        if not flat:
            empty.append(abbr)
            if not result and not empty[1:]:
                print(f"No stat categories found for {abbr}. Top-level keys in the response:")
                print(list(raw.keys()))
            continue
        result[abbr] = flat
        time.sleep(0.2)          # be polite to the free feed

    print(f"Fetched stats for {len(result)} of {len(ratings)} teams.")
    if failed:
        print("FAILED:", failed[:5])
    if empty:
        print("No categories parsed for:", empty[:10])
    if not result:
        print("Nothing parsed. Paste this output to me.")
        sys.exit(1)

    out = {
        "meta": {"source": "ESPN public team-statistics feed (unofficial)",
                 "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "team_count": len(result)},
        "teams": result,
    }
    path = config.DATA_DIR / "nfl_team_stats_raw.json"
    path.write_text(json.dumps(out, indent=1))

    first = next(iter(result))
    print(f"\n=== All stats for one team ({first}), grouped by category ===")
    for cat, stats in result[first].items():
        print(f"\n[{cat}]  ({len(stats)} stats)")
        line = ", ".join(f"{n}={fmt(e)}" for n, e in stats.items())
        print(textwrap.fill(line, width=110, initial_indent="  ", subsequent_indent="  "))

    # Venue check: does our saved NFL schedule say which stadiums are indoors?
    sched_path = config.DATA_DIR / "schedule_nfl.json"
    if sched_path.exists():
        print("\n=== Venue check (from saved NFL schedule) ===")
        for g in json.loads(sched_path.read_text())["games"]:
            v, t = g["venue"], g["teams"]
            print(f"  {t['away']['abbr']} @ {t['home']['abbr']} | {v['name']} | "
                  f"{v['city']}, {v['state']} | indoor={v['indoor']}")

    print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
