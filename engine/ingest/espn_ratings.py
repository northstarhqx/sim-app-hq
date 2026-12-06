"""Fetch team standings/stat lines from ESPN's public feed and save every
numeric stat to data/ratings_<league>.json

Usage:
    python engine/ingest/espn_ratings.py nba
"""
import json
import re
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
# Note: the standings feed lives under /apis/v2/ (not /apis/site/v2/)
URL = "https://site.api.espn.com/apis/v2/sports/{sport}/{league}/standings"


RECORD_RE = re.compile(r"^(\d+)-(\d+)(?:-(\d+))?$")


def find_entries(node, found=None):
    """Standings are nested (conference > division > entries). Collect all 'entries' lists."""
    if found is None:
        found = []
    if isinstance(node, dict):
        for key, val in node.items():
            if key == "entries" and isinstance(val, list):
                found.extend(val)
            else:
                find_entries(val, found)
    elif isinstance(node, list):
        for item in node:
            find_entries(item, found)
    return found


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1].lower() not in LEAGUES:
        print("Usage: python engine/ingest/espn_ratings.py <nba|nhl|nfl|ncaab|ncaaf>")
        sys.exit(1)
    league = sys.argv[1].lower()
    sport, lg = LEAGUES[league]

    try:
        resp = requests.get(
            URL.format(sport=sport, league=lg),
            headers={"User-Agent": "sim-app/0.1"},
            timeout=20,
        )
        resp.raise_for_status()
        raw = resp.json()
    except Exception as e:
        print(f"FETCH FAILED for {league.upper()}: {e}")
        sys.exit(1)

    entries = find_entries(raw)
    teams = {}
    for entry in entries:
        team = entry.get("team") or {}
        abbr = team.get("abbreviation")
        if not abbr:
            continue
        stats = {}
        record = None
        for s in entry.get("stats", []):
            name = s.get("name") or s.get("type")
            typ = str(s.get("type") or "").lower()
            val = s.get("value")
            if not name or not isinstance(val, (int, float)):
                # Some feeds (college football) publish no `losses` number at
                # all; the overall record lives in a section label such as
                # "11-2" instead. Take the first one, which is the overall row.
                dv = str(s.get("displayValue") or "").strip()
                if record is None:
                    record = RECORD_RE.match(dv)
                continue
            # Feeds that split the table into sections emit the same stat name
            # several times (overall, home, road, vs. conference). The split
            # types are prefixed, e.g. "road_avgpointsfor", and they arrive
            # last - which used to overwrite the overall line with zeroes.
            if "_" in typ or typ == "total":
                continue
            stats[name] = val

        if record and "losses" not in stats:
            wins, losses = int(record.group(1)), int(record.group(2))
            ties = int(record.group(3)) if record.group(3) else 0
            stats.setdefault("wins", float(wins))
            stats["losses"] = float(losses)
            if ties:
                stats.setdefault("ties", float(ties))
            stats["gamesPlayed"] = float(wins + losses + ties)

        teams[abbr] = {
            "espn_id": team.get("id"),
            "name": team.get("displayName"),
            "stats": stats,
        }

    out = {
        "meta": {
            "league": league.upper(),
            "source": "ESPN public standings feed (unofficial)",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "team_count": len(teams),
        },
        "teams": teams,
    }
    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / f"ratings_{league}.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"{league.upper()}: found {len(teams)} teams")
    if not teams:
        print("No teams parsed. Paste this message back to me.")
        sys.exit(1)

    # Show which stat names exist, so we build the model on confirmed fields
    first = next(iter(teams.values()))
    print("\nStat names available for each team:")
    print(", ".join(sorted(first["stats"].keys())))

    # Quick table with the fields we expect to use
    print(f"\n{'TEAM':<6}{'GP':>5}{'PTS FOR':>10}{'PTS AGN':>10}{'DIFF':>8}")
    for abbr, t in sorted(teams.items()):
        s = t["stats"]
        def f(key):
            return f"{s[key]:.1f}" if key in s else "?"
        print(f"{abbr:<6}{f('gamesPlayed'):>5}{f('avgPointsFor'):>10}{f('avgPointsAgainst'):>10}{f('pointDifferential'):>8}")
    print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
