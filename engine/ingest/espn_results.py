"""Build per-league game logs from ESPN's public scoreboard feed.

The models need *when* each game was played, not just season averages, so they can
weight recent form more heavily and know how many days of rest each team had.
ESPN's scoreboard endpoint rejects date ranges, so one request per league-day is
made, concurrently.

Output: data/results_<league>.jsonl, one completed game per line, oldest first:
    {"game_id","sport","date_et","home","away","home_score","away_score","neutral"}

Usage:
    python engine/ingest/espn_results.py                # last 45 days, all leagues
    python engine/ingest/espn_results.py nba --days 20
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"

LEAGUES = {
    "nba": ("basketball", "nba", "NBA"),
    "nhl": ("hockey", "nhl", "NHL"),
    "nfl": ("football", "nfl", "NFL"),
    "ncaab": ("basketball", "mens-college-basketball", "NCAAB"),
    "ncaaf": ("football", "college-football", "NCAAF"),
}

# ESPN sometimes ships no abbreviation for smaller college programs; the id is the
# only stable handle across feeds, so it is kept as a fallback.
def team_key(competitor: dict) -> str:
    team = competitor.get("team") or {}
    return (team.get("abbreviation") or team.get("shortDisplayName")
            or team.get("name") or team.get("id") or "?").strip()


def fetch_day(sport: str, slug: str, date: str) -> list[dict]:
    import requests
    try:
        resp = requests.get(URL.format(sport=sport, league=slug),
                            params={"dates": date, "limit": 1000},
                            headers={"User-Agent": "sim-app/0.1"}, timeout=25)
        resp.raise_for_status()
        return resp.json().get("events") or []
    except Exception as exc:                      # one bad day must not kill the log
        print(f"    ! {date}: {exc}")
        return []


def normalize(event: dict, league: str, sport_label: str) -> dict | None:
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    status = (comp.get("status") or event.get("status") or {}).get("type") or {}
    if not status.get("completed"):
        return None
    home = away = None
    for c in comp.get("competitors") or []:
        if c.get("homeAway") == "home":
            home = c
        elif c.get("homeAway") == "away":
            away = c
    if not home or not away:
        return None
    try:
        hs, as_ = float(home.get("score")), float(away.get("score"))
    except (TypeError, ValueError):
        return None
    if hs <= 0 and as_ <= 0:
        return None                                # postponed / no result
    neutral = bool(comp.get("neutralSite"))
    date_et = (event.get("date") or "")[:10]
    return {
        "game_id": f"{league}-{event.get('id')}",
        "sport": sport_label,
        "date_et": date_et,
        "home": team_key(home),
        "away": team_key(away),
        "home_score": hs,
        "away_score": as_,
        "neutral": neutral,
    }


def build(league: str, days: int, today: str | None = None,
          start: str | None = None, end_override: str | None = None) -> list[dict]:
    sport, slug, label = LEAGUES[league]
    if start:
        end = datetime.strptime(end_override or today
                                or datetime.now(timezone.utc).strftime("%Y%m%d"), "%Y%m%d")
        begin = datetime.strptime(start, "%Y%m%d")
        span = max(1, (end - begin).days + 1)
        dates = [(begin + timedelta(days=i)).strftime("%Y%m%d") for i in range(span)]
    else:
        today = today or datetime.now(timezone.utc).strftime("%Y%m%d")
        end = datetime.strptime(today, "%Y%m%d")
        dates = [(end - timedelta(days=i)).strftime("%Y%m%d") for i in range(days)]
    rows, seen = [], set()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = pool.map(lambda d: (d, fetch_day(sport, slug, d)), dates)
        for _date, events in results:
            for ev in events:
                row = normalize(ev, league, label)
                if row and row["game_id"] not in seen:
                    seen.add(row["game_id"])
                    rows.append(row)
    rows.sort(key=lambda r: (r["date_et"], r["game_id"]))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("leagues", nargs="*", default=None, choices=list(LEAGUES))
    ap.add_argument("--days", type=int, default=45)
    ap.add_argument("--today", default=None, help="YYYYMMDD (default: today, UTC)")
    ap.add_argument("--start", default=None, help="YYYYMMDD - fetch a fixed window (backfill)")
    ap.add_argument("--end", default=None, help="YYYYMMDD - window end with --start")
    ap.add_argument("--merge", action="store_true", help="keep games already on file")
    args = ap.parse_args()

    import config
    config.DATA_DIR.mkdir(exist_ok=True)
    for league in (args.leagues or list(LEAGUES)):
        path = config.DATA_DIR / f"results_{league}.jsonl"
        rows = build(league, args.days, args.today, args.start, args.end)
        if args.merge and path.exists():
            existing = {json.loads(l)["game_id"]: json.loads(l)
                        for l in path.read_text().splitlines() if l.strip()}
            for r in rows:
                existing[r["game_id"]] = r
            rows = sorted(existing.values(), key=lambda r: (r["date_et"], r["game_id"]))
        with path.open("w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        teams = {r["home"] for r in rows} | {r["away"] for r in rows}
        span = f"{rows[0]['date_et']} .. {rows[-1]['date_et']}" if rows else "no games"
        print(f"  {league:<6} {len(rows):>5} games  {len(teams):>4} teams  {span}")


if __name__ == "__main__":
    main()
