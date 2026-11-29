"""Fetch NHL team and goalie season stats from the NHL's public stats API.
Saves data/nhl_team_stats.json and data/nhl_goalies.json

Usage:
    python engine/ingest/nhl_stats.py
"""
import json
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

BASE = "https://api.nhle.com/stats/rest/en"


def season_id() -> str:
    now = datetime.now(timezone.utc)
    start = now.year if now.month >= 9 else now.year - 1
    return f"{start}{start + 1}"


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def get_rows(endpoint: str, season: str) -> list:
    resp = requests.get(
        f"{BASE}/{endpoint}",
        params={
            "limit": -1,
            "cayenneExp": f"seasonId={season} and gameTypeId=2",
        },
        headers={"User-Agent": "sim-app/0.1"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def main() -> None:
    season = season_id()
    print(f"Season id: {season}")

    try:
        team_rows = get_rows("team/summary", season)
        goalie_rows = get_rows("goalie/summary", season)
    except Exception as e:
        print("FETCH FAILED:", e)
        sys.exit(1)

    print(f"Team rows: {len(team_rows)} | Goalie rows: {len(goalie_rows)}")
    if not team_rows:
        print("No team rows came back. Paste this output to me.")
        sys.exit(1)

    print("\nTEAM stat names:")
    print(", ".join(sorted(team_rows[0].keys())))
    if goalie_rows:
        print("\nGOALIE stat names:")
        print(", ".join(sorted(goalie_rows[0].keys())))

    # Map NHL full team names to the abbreviations we already use (from ESPN ratings)
    espn = json.loads((config.DATA_DIR / "ratings_nhl.json").read_text())["teams"]
    name_to_abbr = {norm(t["name"]): abbr for abbr, t in espn.items()}

    teams, unmatched = {}, []
    for row in team_rows:
        abbr = name_to_abbr.get(norm(row.get("teamFullName")))
        if not abbr:
            unmatched.append(row.get("teamFullName"))
            continue
        teams[abbr] = row

    # Projected starter = goalie with the most games started for that team
    goalies = {}
    for row in goalie_rows:
        for abbr in (row.get("teamAbbrevs") or "").split(","):
            abbr = abbr.strip()
            if not abbr:
                continue
            goalies.setdefault(abbr, []).append(row)
    for abbr in goalies:
        goalies[abbr].sort(key=lambda r: r.get("gamesStarted") or 0, reverse=True)

    meta = {
        "source": "NHL public stats API (api.nhle.com)",
        "season_id": season,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    (config.DATA_DIR / "nhl_team_stats.json").write_text(
        json.dumps({"meta": {**meta, "team_count": len(teams)}, "teams": teams}, indent=2))
    (config.DATA_DIR / "nhl_goalies.json").write_text(
        json.dumps({"meta": {**meta, "note": "Starter = most games started. Projection only, not confirmed."},
                    "goalies_by_team": goalies}, indent=2))

    def f(row, key, mult=1.0, nd=2):
        v = row.get(key)
        return f"{v * mult:.{nd}f}" if isinstance(v, (int, float)) else "?"

    print(f"\nMatched {len(teams)} teams to ESPN abbreviations.")
    if unmatched:
        print("UNMATCHED team names:", unmatched)

    print(f"\n{'TEAM':<6}{'GP':>4}{'GF/G':>7}{'GA/G':>7}{'SF/G':>7}{'SA/G':>7}{'PP':>8}{'PK':>8}   PROJECTED STARTER (SV%, GS)")
    for abbr, r in sorted(teams.items()):
        g = (goalies.get(abbr) or [None])[0]
        gtxt = f"{g.get('goalieFullName')} ({f(g, 'savePct', 1, 3)}, {g.get('gamesStarted')})" if g else "?"
        print(f"{abbr:<6}{f(r, 'gamesPlayed', 1, 0):>4}{f(r, 'goalsForPerGame'):>7}{f(r, 'goalsAgainstPerGame'):>7}"
              f"{f(r, 'shotsForPerGame', 1, 1):>7}{f(r, 'shotsAgainstPerGame', 1, 1):>7}"
              f"{f(r, 'powerPlayPct'):>8}{f(r, 'penaltyKillPct'):>8}   {gtxt}")
    print("\nSaved: data/nhl_team_stats.json and data/nhl_goalies.json")


if __name__ == "__main__":
    main()
