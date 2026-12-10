"""Assemble league simulations, weather, rosters/injuries, player props,
and news into one data/data.json file for the frontend.

Usage:
    python engine/assemble.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

LEAGUES = ["nba", "nhl", "nfl", "ncaab", "ncaaf"]


def load_optional(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text())


def merge_weather(game: dict, wx_map: dict) -> dict:
    existing = game.get("weather") or {}
    if existing.get("model_adjustment"):
        return existing

    w = wx_map.get(game["id"])
    if not w or not w.get("available"):
        return existing if existing else {
            "available": False,
            "indoor": (game.get("venue") or {}).get("indoor"),
            "notes": ["Weather data not available."],
        }

    block = dict(w)
    if not block.get("model_adjustment"):
        indoor = block.get("indoor")
        block["model_adjustment"] = {
            "applied": False,
            "scoring_multiplier": 1.0,
            "components": {},
            "assumptions": (
                "Indoor arena; weather shown for context only"
                if indoor is True
                else "Weather loaded for context; not applied to this model"
            ),
        }
    return block


def merge_lineups(game: dict, rosters_teams: dict) -> dict | None:
    existing = game.get("lineups") or {}
    if not rosters_teams:
        return existing or None

    out = {}
    for side in ("away", "home"):
        abbr = ((game.get("teams") or {}).get(side) or {}).get("abbr")
        team_roster = rosters_teams.get(abbr)
        if not team_roster:
            out[side] = existing.get(side) or []
            continue

        notes_by_name = {
            (p.get("name") or "").lower(): p.get("note")
            for p in (existing.get(side) or [])
            if p.get("name") and p.get("note")
        }

        players = []
        for p in team_roster.get("players") or []:
            entry = dict(p)
            model_note = notes_by_name.get((entry.get("name") or "").lower())
            if model_note and not entry.get("note"):
                entry["note"] = model_note
            players.append(entry)
        out[side] = players
    return out


def validate_game(g: dict) -> list[str]:
    issues = []
    for key in ("id", "sport", "start_time", "teams", "simulation"):
        if not g.get(key):
            issues.append(f"missing {key}")
    sim = g.get("simulation") or {}
    wp = sim.get("win_prob") or {}
    if wp:
        total_p = (wp.get("away") or 0) + (wp.get("home") or 0) + (wp.get("tie") or 0)
        if not (0.99 <= total_p <= 1.01):
            issues.append(f"win_prob sum={total_p:.4f}")
    return issues


def load_picks_block():
    """engine/picks.py output, keyed by game so it can ride on each game."""
    data = load_optional(config.DATA_DIR / "picks.json") or {}
    picks = data.get("picks") or []
    by_game = {p.get("game_id"): p for p in picks if p.get("game_id")}
    return data.get("meta") or {}, picks, by_game, data


def main() -> None:
    all_games = []
    all_news = []
    seen_news_ids = set()
    news_by_game: dict[str, list[str]] = {}
    league_metas = {}
    odds_meta = {}
    included, missing = [], []
    by_sport = {}
    wx_attached = 0
    lineups_attached = 0
    bad_games = []
    picks_meta, all_picks, picks_by_game, picks_doc = load_picks_block()

    for lg in LEAGUES:
        news_data = load_optional(config.DATA_DIR / f"news_{lg}.json") or {}
        for art in news_data.get("articles") or []:
            aid = art.get("id")
            if aid and aid not in seen_news_ids:
                seen_news_ids.add(aid)
                all_news.append(art)
                for gid in art.get("game_ids") or []:
                    news_by_game.setdefault(gid, []).append(aid)

    all_news.sort(key=lambda a: a.get("published") or "", reverse=True)

    for lg in LEAGUES:
        upper = lg.upper()
        sim_data = load_optional(config.DATA_DIR / f"sim_{lg}.json")
        if sim_data is None:
            missing.append(upper)
            continue

        wx_map = (load_optional(config.DATA_DIR / f"weather_{lg}.json") or {}).get("games") or {}
        rosters_teams = (load_optional(config.DATA_DIR / f"rosters_{lg}.json") or {}).get("teams") or {}
        props_map = (load_optional(config.DATA_DIR / f"props_{lg}.json") or {}).get("games") or {}
        odds_map = (load_optional(config.DATA_DIR / f"odds_{lg}.json") or {}).get("games") or {}

        included.append(upper)
        league_metas[upper] = sim_data.get("meta") or {}
        odds_meta[upper] = (load_optional(config.DATA_DIR / f"odds_{lg}.json") or {}).get("meta") or {}
        games = sim_data.get("games") or []
        by_sport[upper] = len(games)

        for g in games:
            game = dict(g)
            game["weather"] = merge_weather(game, wx_map)
            if game["weather"].get("available") and "temp_f" in game["weather"]:
                wx_attached += 1

            merged_lineups = merge_lineups(game, rosters_teams)
            if merged_lineups:
                game["lineups"] = merged_lineups
                if merged_lineups.get("away") or merged_lineups.get("home"):
                    lineups_attached += 1

            game["props"] = props_map.get(game["id"], game.get("props") or [])
            game["market"] = odds_map.get(game["id"])
            game["pick"] = picks_by_game.get(game["id"])
            # every lane that mentions this game, so the drawer can show the ticket too
            # every lane that mentions this game, so the drawer can show the ticket too.
            # VALUE is the game's own pick; EVERY is the same side again, so both are skipped.
            game["lane_picks"] = [c for c in (picks_doc.get("card") or [])
                                  if c.get("game_id") == game["id"]
                                  and c.get("lane") not in ("VALUE", "EVERY")][:4]
            game["news_ids"] = news_by_game.get(game["id"], [])

            issues = validate_game(game)
            if issues:
                bad_games.append((game.get("id", "?"), issues))
            all_games.append(game)

    if not all_games:
        print("No simulation files found in data/. Run the league models first.")
        sys.exit(1)

    all_games.sort(key=lambda g: (g.get("start_time") or "", g.get("sport") or "", g.get("id") or ""))

    props_count = sum(len(g.get("props") or []) for g in all_games)
    players_count = sum(
        len((g.get("lineups") or {}).get("away") or []) + len((g.get("lineups") or {}).get("home") or [])
        for g in all_games
    )
    games_with_news = sum(1 for g in all_games if g.get("news_ids"))

    bundle = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "is_sample": False,
            "leagues_included": included,
            "missing_leagues": missing,
            "counts": {
                "total_games": len(all_games),
                "by_sport": by_sport,
                "weather_attached": wx_attached,
                "lineups_attached": lineups_attached,
                "players": players_count,
                "props": props_count,
                "news": len(all_news),
                "games_with_news": games_with_news,
                "odds_attached": sum(1 for g in all_games if g.get("market")),
                "picks": sum(1 for g in all_games if g.get("pick")),
                "picks_on_card": sum(1 for g in all_games if (g.get("pick") or {}).get("on_card")),
            },
            "leagues": league_metas,
        },
        "games": all_games,
        "news": all_news,
        "picks": all_picks,
        "picks_card": picks_doc.get("card") or [],
        "confidence": picks_doc.get("confidence") or [],
        "prop_picks": picks_doc.get("props") or [],
        "parlays": picks_doc.get("parlays") or [],
        "picks_meta": picks_meta,
        "pick_record": load_optional(config.DATA_DIR / "pick_record.json") or {},
        "prop_record": load_optional(config.DATA_DIR / "prop_record.json") or {},
        "calibration": load_optional(config.DATA_DIR / "calibration.json") or {},
        "odds_meta": odds_meta,
    }

    out_path = config.DATA_DIR / "data.json"
    out_path.write_text(json.dumps(bundle, indent=2))
    size_kb = out_path.stat().st_size / 1024

    print(f"Assembled {len(all_games)} game(s) into {out_path} ({size_kb:.1f} KB)")
    for upper in included:
        m = league_metas[upper]
        iters = m.get("iterations", "?")
        iters_str = f"{iters:,}" if isinstance(iters, int) else str(iters)
        print(f"  {upper:<4} {by_sport[upper]:>2} game(s) | {iters_str} trials/game | date {m.get('schedule_date_et', '?')}")
    if missing:
        print("  Missing simulation files for:", ", ".join(missing))
    print(f"  Weather: {wx_attached}/{len(all_games)} | Lineups: {lineups_attached}/{len(all_games)} ({players_count:,} player rows)")
    print(f"  Props: {props_count:,} | News: {len(all_news)} articles ({games_with_news}/{len(all_games)} games linked)")
    with_lines = sum(1 for g in all_games if g.get("market"))
    with_pick = sum(1 for g in all_games if (g.get("pick") or {}).get("best", {}).get("grade"))
    on_card = sum(1 for g in all_games if (g.get("pick") or {}).get("on_card"))
    print(f"  Market lines: {with_lines}/{len(all_games)} games | Picks: {with_pick} graded, {on_card} on the card")
    if bad_games:
        print("  Validation warnings:")
        for gid, iss in bad_games:
            print(f"    {gid}: {', '.join(iss)}")
    else:
        print("  Validation: all games passed.")


if __name__ == "__main__":
    main()
