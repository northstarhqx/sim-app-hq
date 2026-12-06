"""Player box scores per league, so player props can be graded against what actually happened.

ESPN's summary endpoint carries one stat row per athlete. Column headings live in `labels`
(with no `names` array, unlike the team-stats feeds), so every value is keyed by its label
rather than by position - the label lists differ per league and per group, and reading by
position silently picks the wrong column the moment ESPN reorders one.

Output: data/box_<league>.jsonl, one athlete per line:
    {"game_id","date_et","team","player","player_id","group","stats":{"PTS":"16",...}}

Usage:
    python engine/ingest/espn_boxscores.py                 # all leagues, last 10 days
    python engine/ingest/espn_boxscores.py nba --days 30
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SPORTS = {"nba": ("basketball", "nba"), "nfl": ("football", "nfl"),
          "nhl": ("hockey", "nhl"), "ncaab": ("basketball", "mens-college-basketball"),
          "ncaaf": ("football", "college-football")}
URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/summary"


def fetch(event_id: str, sport: str, league: str) -> dict:
    import requests
    try:
        resp = requests.get(URL.format(sport=sport, league=league),
                            params={"event": event_id},
                            headers={"User-Agent": "sim-app/0.1"}, timeout=25)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return {}


def athletes_from_summary(summary: dict, game_id: str, date_et: str) -> list[dict]:
    out = []
    box = summary.get("boxscore") or {}
    for team_block in box.get("players") or []:
        team = (team_block.get("team") or {}).get("abbreviation") or "?"
        for group in team_block.get("statistics") or []:
            labels = group.get("labels") or []
            if not labels:
                continue
            gname = group.get("name") or ""
            for row in group.get("athletes") or []:
                athlete = row.get("athlete") or {}
                vals = row.get("stats") or []
                if not vals:
                    continue
                stats = {lab: vals[i] for i, lab in enumerate(labels) if i < len(vals)}
                out.append({
                    "game_id": game_id,
                    "date_et": date_et,
                    "team": team,
                    "player": athlete.get("displayName") or "?",
                    "player_id": str(athlete.get("id") or ""),
                    "group": gname,
                    "stats": stats,
                })
    return out


def data_dir() -> Path:
    """config imports numpy; fetching box scores does not need it."""
    try:
        import config
        return config.DATA_DIR
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data"


def main() -> None:
    import argparse

    dd = data_dir()
    ap = argparse.ArgumentParser()
    ap.add_argument("leagues", nargs="*", default=None, choices=list(SPORTS))
    ap.add_argument("--days", type=int, default=10)
    args = ap.parse_args()

    dd.mkdir(exist_ok=True)
    for league in (args.leagues or list(SPORTS)):
        res_path = dd / f"results_{league}.jsonl"
        if not res_path.exists():
            print(f"  {league:<6} no results log - run engine/ingest/espn_results.py first")
            continue
        games = [json.loads(line) for line in res_path.read_text().splitlines() if line.strip()]
        cutoff = args.days
        done = sorted({g["date_et"] for g in games})[-cutoff:]
        wanted = [g for g in games if g["date_et"] in set(done)]

        path = dd / f"box_{league}.jsonl"
        have = set()
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    try:
                        have.add(json.loads(line)["game_id"])
                    except Exception:
                        continue

        todo = [g for g in wanted if g["game_id"] not in have]
        sport, slug = SPORTS[league]
        rows = []
        if todo:
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = pool.map(
                    lambda g: (g, fetch(str(g["game_id"]).split("-")[-1], sport, slug)), todo)
                for g, summary in results:
                    if summary:
                        rows.extend(athletes_from_summary(summary, g["game_id"], g["date_et"]))

        if rows:
            with path.open("a") as fh:
                for r in rows:
                    fh.write(json.dumps(r) + "\n")
        total_games = len(have) + len(todo)
        print(f"  {league:<6} fetched {len(rows):>5} athlete rows for {len(todo):>3} new games "
              f"({total_games} games on file, {len(done)} day window)")


if __name__ == "__main__":
    main()
