"""Fetch recent NBA / NHL / NFL news from ESPN's public news feed
and match headlines to today's scheduled games.
Saves data/news_<league>.json

Usage:
    python engine/ingest/espn_news.py
    python engine/ingest/espn_news.py nba nfl
"""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

LEAGUES = {
    "nba": ("basketball", "nba", 46),
    "nhl": ("hockey", "nhl", 90),
    "nfl": ("football", "nfl", 28),
}
URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/news"


def fetch_news(league: str, limit: int = 35) -> list[dict]:
    sport, lg, _ = LEAGUES[league]
    resp = requests.get(
        URL.format(sport=sport, league=lg),
        params={"limit": limit},
        headers={"User-Agent": "sim-app/0.1"},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("articles") or []


def load_schedule_index(league: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Map team espn_id -> [game_id] and team abbr -> [game_id] from saved schedule."""
    path = config.DATA_DIR / f"schedule_{league}.json"
    by_id: dict[str, list[str]] = {}
    by_abbr: dict[str, list[str]] = {}
    if not path.exists():
        return by_id, by_abbr
    games = json.loads(path.read_text()).get("games") or []
    for g in games:
        gid = g.get("id")
        if not gid:
            continue
        for side in ("away", "home"):
            t = (g.get("teams") or {}).get(side) or {}
            tid = str(t.get("espn_id") or "").strip()
            abbr = (t.get("abbr") or "").upper().strip()
            if tid:
                by_id.setdefault(tid, []).append(gid)
            if abbr:
                by_abbr.setdefault(abbr, []).append(gid)
    return by_id, by_abbr


def normalize_article(league: str, raw: dict, by_id: dict, by_abbr: dict) -> dict | None:
    _, _, expected_sport_id = LEAGUES[league]
    headline = (raw.get("headline") or "").strip()
    if not headline:
        return None

    teams, seen_teams = [], set()
    players, seen_players = [], set()
    matched_games, seen_games = [], set()

    for cat in raw.get("categories") or []:
        ctype = cat.get("type")
        if ctype == "team" and cat.get("sportId") == expected_sport_id:
            t_info = cat.get("team") or {}
            tid = str(cat.get("teamId") or t_info.get("id") or "").strip()
            abbr = (t_info.get("abbreviation") or "").upper().strip()
            name = (cat.get("description") or t_info.get("description") or "").strip()
            key = tid or abbr
            if key and key not in seen_teams:
                seen_teams.add(key)
                teams.append({"espn_id": tid or None, "abbr": abbr or None, "name": name or None})
            for gid in by_id.get(tid, []) or by_abbr.get(abbr, []):
                if gid not in seen_games:
                    seen_games.add(gid)
                    matched_games.append(gid)
        elif ctype == "athlete" and cat.get("sportId") == expected_sport_id:
            pname = (cat.get("description") or (cat.get("athlete") or {}).get("description") or "").strip()
            if pname and pname not in seen_players:
                seen_players.add(pname)
                players.append(pname)

    links = raw.get("links") or {}
    web_url = (links.get("web") or {}).get("href") or (links.get("mobile") or {}).get("href")
    images = raw.get("images") or []
    img_url = images[0].get("url") if images else None

    return {
        "id": f"{league}-{raw.get('id')}",
        "sport": league.upper(),
        "headline": headline,
        "summary": (raw.get("description") or "").strip(),
        "published": raw.get("published"),
        "byline": raw.get("byline"),
        "url": web_url,
        "image": img_url,
        "premium": bool(raw.get("premium", False)),
        "source": "ESPN",
        "teams": teams,
        "players": players,
        "game_ids": matched_games,
    }


def main() -> None:
    leagues = [a.lower() for a in sys.argv[1:]] or ["nba", "nhl", "nfl"]
    bad = [x for x in leagues if x not in LEAGUES]
    if bad:
        print("Usage: python engine/ingest/espn_news.py [nba] [nhl] [nfl]")
        sys.exit(1)

    for lg in leagues:
        by_id, by_abbr = load_schedule_index(lg)
        try:
            raw_articles = fetch_news(lg)
        except Exception as e:
            print(f"{lg.upper()}: news fetch failed: {e}")
            continue

        articles = []
        for raw in raw_articles:
            item = normalize_article(lg, raw, by_id, by_abbr)
            if item:
                articles.append(item)

        articles.sort(key=lambda a: a.get("published") or "", reverse=True)
        matched_count = sum(1 for a in articles if a["game_ids"])

        out = {
            "meta": {
                "league": lg.upper(),
                "source": "ESPN public news feed",
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "count": len(articles),
                "matched_to_schedule": matched_count,
            },
            "articles": articles,
        }
        path = config.DATA_DIR / f"news_{lg}.json"
        path.write_text(json.dumps(out, indent=2))

        print(f"\n=== {lg.upper()}: {len(articles)} articles ({matched_count} matched to saved games) ===")
        for a in articles[:4]:
            tag = f" -> {', '.join(a['game_ids'])}" if a["game_ids"] else ""
            print(f"  - {a['headline']}{tag}")
        print(f"Saved to: {path}")
        time.sleep(0.15)


if __name__ == "__main__":
    main()
