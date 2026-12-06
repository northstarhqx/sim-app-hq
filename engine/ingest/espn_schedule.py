"""Fetch a day's schedule for NBA / NHL / NFL from ESPN's public scoreboard feed
and save it in our normalized format to data/schedule_<league>.json

Usage:
    python engine/ingest/espn_schedule.py nba
    python engine/ingest/espn_schedule.py nhl 20261130
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

LEAGUES = {
    "nba": ("basketball", "nba"),
    "nhl": ("hockey", "nhl"),
    "nfl": ("football", "nfl"),
    "ncaab": ("basketball", "mens-college-basketball"),
    "ncaaf": ("football", "college-football"),
}
URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"


def us_eastern_today() -> str:
    """ESPN groups games by US Eastern date, so 'today' means that date."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York")).strftime("%Y%m%d")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y%m%d")


def fetch(league: str, date: str) -> dict:
    sport, lg = LEAGUES[league]
    resp = requests.get(
        URL.format(sport=sport, league=lg),
        params={"dates": date},
        headers={"User-Agent": "sim-app/0.1"},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json()


def team_block(competitor: dict) -> dict:
    team = competitor.get("team", {}) or {}
    records = competitor.get("records") or []
    record = records[0].get("summary") if records else None
    return {
        "espn_id": team.get("id"),
        "name": team.get("displayName"),
        "abbr": team.get("abbreviation"),
        "logo": team.get("logo"),
        "record": record,
    }


def normalize(league: str, event: dict) -> dict | None:
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    away = home = None
    for c in comp.get("competitors", []):
        if c.get("homeAway") == "away":
            away = c
        elif c.get("homeAway") == "home":
            home = c
    if not away or not home:
        return None

    venue = comp.get("venue") or {}
    address = venue.get("address") or {}
    status = (event.get("status") or {}).get("type") or {}

    return {
        "id": f"{league}-{event.get('id')}",
        "sport": league.upper(),
        "start_time": event.get("date"),
        "status": status.get("state"),            # pre / in / post
        "status_detail": status.get("description"),
        "neutral": bool(comp.get("neutralSite")),
        "venue": {
            "name": venue.get("fullName"),
            "city": address.get("city"),
            "state": address.get("state"),
            "indoor": venue.get("indoor"),       # may be None: we label it unknown
        },
        "teams": {"away": team_block(away), "home": team_block(home)},
    }


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1].lower() not in LEAGUES:
        print("Usage: python engine/ingest/espn_schedule.py <nba|nhl|nfl|ncaab|ncaaf> [YYYYMMDD]")
        sys.exit(1)

    league = sys.argv[1].lower()
    date = sys.argv[2] if len(sys.argv) > 2 else us_eastern_today()

    try:
        raw = fetch(league, date)
    except Exception as e:
        print(f"FETCH FAILED for {league.upper()} on {date}: {e}")
        sys.exit(1)

    all_games = [g for g in (normalize(league, ev) for ev in raw.get("events", [])) if g]
    now_utc = datetime.now(timezone.utc)
    games = []
    skipped_past = 0
    for g in all_games:
        if g.get("status") == "post":
            skipped_past += 1
            continue
        try:
            st_dt = datetime.fromisoformat((g.get("start_time") or "").replace("Z", "+00:00"))
            if (now_utc - st_dt).total_seconds() > 4.5 * 3600:
                skipped_past += 1
                continue
        except Exception:
            pass
        games.append(g)

    out = {
        "meta": {
            "league": league.upper(),
            "date_et": date,
            "source": "ESPN public scoreboard feed (unofficial)",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "game_count": len(games),
        },
        "games": games,
    }

    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / f"schedule_{league}.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"{league.upper()} slate for {date} (US Eastern date): {len(games)} upcoming/live game(s) (removed {skipped_past} past/final)")
    if not games:
        print("No games on this date. That is normal on off-days. Try another date, e.g. tomorrow.")
    for g in games:
        t = g["teams"]
        print(f"  {t['away']['abbr']} @ {t['home']['abbr']}  |  {g['start_time']}  |  {g['status']}  |  {g['venue']['name']}")
    print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
