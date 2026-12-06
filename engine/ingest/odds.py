"""Fetch the sportsbook lines ESPN publishes for each league's slate and save
them to data/odds_<league>.json

Why a separate file: the models must stay able to run without any market data
(so a failed fetch never breaks a simulation), and the picks step needs the
lines side by side with the model output rather than mixed into it.

ESPN's scoreboard carries one provider (currently Draft Kings) per event:
    competitions[0].odds[0] = {provider, details, spread, overUnder,
                               homeTeamOdds, awayTeamOdds, moneyline}

Usage:
    python engine/ingest/odds.py nba
    python engine/ingest/odds.py nfl 20261130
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
DEFAULT_PRICE = -110.0


def us_eastern_today() -> str:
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


def to_float(val):
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def close_odds(side_block: dict) -> float | None:
    """American price from moneyline.home/away -> close.odds (fallback: current)."""
    if not isinstance(side_block, dict):
        return None
    for key in ("close", "current", "open"):
        node = side_block.get(key) or {}
        val = to_float(node.get("odds") if isinstance(node, dict) else None)
        if val is not None:
            return val
    return to_float(side_block.get("moneyLine"))


def parse_event(league: str, event: dict) -> dict | None:
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    state = ((comp.get("status") or {}).get("type") or {}).get("state")
    if state != "pre":
        return None                      # only upcoming games can be bet

    odds_list = comp.get("odds") or []
    if not odds_list:
        return None
    book = odds_list[0]

    home = away = None
    for c in comp.get("competitors", []):
        if c.get("homeAway") == "home":
            home = c
        elif c.get("homeAway") == "away":
            away = c
    if not home or not away:
        return None

    home_odds = book.get("homeTeamOdds") or {}
    away_odds = book.get("awayTeamOdds") or {}
    spread_mag = to_float(book.get("spread"))
    favourite = None
    if home_odds.get("favorite") is True:
        favourite = "home"
    elif away_odds.get("favorite") is True:
        favourite = "away"

    home_spread = None
    if spread_mag is not None:
        mag = abs(spread_mag)
        if favourite == "home":
            home_spread = -mag
        elif favourite == "away":
            home_spread = mag
        else:                            # pick'em: trust the raw sign
            home_spread = spread_mag

    ml_home = close_odds((book.get("moneyline") or {}).get("home"))
    ml_away = close_odds((book.get("moneyline") or {}).get("away"))
    if ml_home is None:
        ml_home = to_float(home_odds.get("moneyLine"))
    if ml_away is None:
        ml_away = to_float(away_odds.get("moneyLine"))

    return {
        "id": f"{league}-{event.get('id')}",
        "provider": (book.get("provider") or {}).get("name") or "ESPN feed",
        "details": book.get("details"),
        "home_spread": home_spread,
        "spread_price": to_float(book.get("spreadOdds") or home_odds.get("spreadOdds")) or DEFAULT_PRICE,
        "total": to_float(book.get("overUnder") or book.get("total")),
        "total_price": DEFAULT_PRICE,
        "over_price": to_float(book.get("overOdds")) or DEFAULT_PRICE,
        "under_price": to_float(book.get("underOdds")) or DEFAULT_PRICE,
        "ml_home": ml_home,
        "ml_away": ml_away,
        "favourite": favourite,
        "home_abbr": (home.get("team") or {}).get("abbreviation"),
        "away_abbr": (away.get("team") or {}).get("abbreviation"),
        "start_time": event.get("date"),
    }


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1].lower() not in LEAGUES:
        print("Usage: python engine/ingest/odds.py <nba|nhl|nfl|ncaab|ncaaf> [YYYYMMDD]")
        sys.exit(1)

    league = sys.argv[1].lower()
    date = sys.argv[2] if len(sys.argv) > 2 else us_eastern_today()

    try:
        raw = fetch(league, date)
    except Exception as e:
        print(f"FETCH FAILED for {league.upper()} odds on {date}: {e}")
        sys.exit(1)

    games = {}
    for ev in raw.get("events", []):
        parsed = parse_event(league, ev)
        if parsed:
            games[parsed["id"]] = parsed

    provider = next((g["provider"] for g in games.values()), None)
    out = {
        "meta": {
            "league": league.upper(),
            "date_et": date,
            "source": "ESPN scoreboard odds feed (unofficial)",
            "provider": provider,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "game_count": len(games),
        },
        "games": games,
    }

    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / f"odds_{league}.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"{league.upper()} lines for {date}: {len(games)} game(s) with a posted line"
          f" ({provider or 'no provider'})")
    for g in games.values():
        spread = f"{g['home_abbr']} {g['home_spread']:+.1f}" if g["home_spread"] is not None else "no spread"
        total = f"O/U {g['total']:.1f}" if g["total"] is not None else "no total"
        ml = (f"ML {g['ml_home']:+.0f}/{g['ml_away']:+.0f}"
              if g["ml_home"] is not None and g["ml_away"] is not None else "no ML")
        print(f"  {g['away_abbr']} @ {g['home_abbr']:<5} {spread:<14} {total:<12} {ml}")
    print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
