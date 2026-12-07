"""Settle logged picks against real results and keep the running record.

The chain of custody is the point:

    engine/picks.py   writes data/pick_history.jsonl  BEFORE kickoff
                      (committed to git, so a pick cannot be edited later)
    engine/settle_picks.py  reads finished games from ESPN, scores each logged
                      pick, appends to data/pick_results.jsonl, and rebuilds
                      data/pick_record.json
    engine/calibrate.py     uses those results to re-tune how far the model is
                      trusted versus the market

Usage:
    python engine/settle_picks.py             # settle everything it can
    python engine/settle_picks.py --report    # also print the record
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from zoneinfo import ZoneInfo
except Exception:                                    # pragma: no cover
    ZoneInfo = None

LEAGUE_SLUGS = {
    "NBA": ("basketball", "nba"),
    "NHL": ("hockey", "nhl"),
    "NFL": ("football", "nfl"),
    "NCAAB": ("basketball", "mens-college-basketball"),
    "NCAAF": ("football", "college-football"),
}
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"
HISTORY = "pick_history.jsonl"
RESULTS = "pick_results.jsonl"
RECORD = "pick_record.json"


def payout_per_unit(ml):
    ml = float(ml)
    return 100.0 / abs(ml) if ml < 0 else ml / 100.0


def et_date(iso: str) -> str:
    """The US-Eastern date a game belongs to (ESPN groups slates that way)."""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except Exception:
        return ""
    if ZoneInfo is not None:
        dt = dt.astimezone(ZoneInfo("America/New_York"))
    return dt.strftime("%Y%m%d")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def fetch_results(league: str, date_et: str) -> dict:
    """event_id -> {home, away, completed} for one league-day."""
    if league not in LEAGUE_SLUGS:
        return {}
    import requests                       # only needed when actually fetching

    sport, slug = LEAGUE_SLUGS[league]
    try:
        resp = requests.get(
            SCOREBOARD.format(sport=sport, league=slug),
            params={"dates": date_et},
            headers={"User-Agent": "sim-app/0.1"},
            timeout=25,
        )
        resp.raise_for_status()
        raw = resp.json()
    except Exception as exc:
        print(f"  {league} {date_et}: scoreboard fetch failed ({exc})")
        return {}

    out = {}
    for event in raw.get("events", []):
        comp = (event.get("competitions") or [{}])[0]
        status = ((comp.get("status") or {}).get("type") or {})
        if not status.get("completed"):
            continue
        scores = {}
        for c in comp.get("competitors", []):
            side = c.get("homeAway")
            try:
                scores[side] = float(c.get("score"))
            except (TypeError, ValueError):
                pass
        if "home" in scores and "away" in scores:
            out[str(event.get("id"))] = {
                "home": scores["home"], "away": scores["away"], "completed": True,
            }
    return out


def settle_one(entry: dict, game: dict) -> str:
    """'won' | 'lost' | 'push'."""
    home, away = game["home"], game["away"]
    market = entry["market"]
    side = entry["side"]

    if market == "moneyline":
        if home == away:
            return "push"
        winner = "home" if home > away else "away"
        return "won" if side == winner else "lost"

    if market == "spread":
        line = entry.get("side_line")
        if line is None:
            return "push"
        margin = (home - away) if side == "home" else (away - home)
        result = margin + float(line)
        if abs(result) < 1e-9:
            return "push"
        return "won" if result > 0 else "lost"

    if market == "total":
        line = entry.get("side_line", entry.get("line"))
        if line is None:
            return "push"
        total = home + away
        if abs(total - float(line)) < 1e-9:
            return "push"
        return "won" if (total > float(line)) == (side == "over") else "lost"

    return "push"


def blank_bucket() -> dict:
    return {"n": 0, "wins": 0, "losses": 0, "pushes": 0, "staked": 0.0, "profit": 0.0}


def add_to_bucket(bucket: dict, entry: dict, result: str) -> None:
    bucket["n"] += 1
    if result == "push":
        bucket["pushes"] += 1
        return
    bucket["staked"] += 1.0
    if result == "won":
        bucket["wins"] += 1
        bucket["profit"] += payout_per_unit(entry.get("price") or -110)
    else:
        bucket["losses"] += 1
        bucket["profit"] -= 1.0


def finish_bucket(bucket: dict) -> dict:
    decided = bucket["wins"] + bucket["losses"]
    bucket["hit_rate"] = round(bucket["wins"] / decided, 4) if decided else None
    bucket["roi"] = round(bucket["profit"] / bucket["staked"], 4) if bucket["staked"] else None
    bucket["profit"] = round(bucket["profit"], 2)
    bucket["staked"] = round(bucket["staked"], 2)
    return bucket


def settle_parlay(entry: dict, settled_index: dict) -> str | None:
    """A ticket wins when every leg wins. None means a leg is still open.

    Legs are ordinary logged picks, so they are settled by the same code and the
    ticket reads their results rather than re-grading anything.
    """
    legs = entry.get("legs") or []
    if not legs:
        return None
    outcomes = []
    for leg in legs:
        key = (leg.get("game_id"), leg.get("market"), "CONFIDENCE")
        found = settled_index.get(key) or settled_index.get((leg.get("game_id"), leg.get("market"), "VALUE"))
        if not found:
            return None
        outcomes.append(found)
    if any(o == "lost" for o in outcomes):
        return "lost"
    if all(o == "won" for o in outcomes):
        return "won"
    return "push"


def build_record(results: list[dict]) -> dict:
    overall = blank_bucket()
    by_grade, by_league, by_market, by_card, by_lane = {}, {}, {}, {}, {}
    for entry in results:
        result = entry["result"]
        add_to_bucket(overall, entry, result)
        for key, bucket_map in (("grade", by_grade), ("sport", by_league), ("market", by_market)):
            key_name = entry.get(key) or "—"
            bucket_map.setdefault(key_name, blank_bucket())
            add_to_bucket(bucket_map[key_name], entry, result)
        card_key = "on_card" if entry.get("on_card") else "off_card"
        by_card.setdefault(card_key, blank_bucket())
        add_to_bucket(by_card[card_key], entry, result)
        lane_key = entry.get("lane") or "VALUE"
        by_lane.setdefault(lane_key, blank_bucket())
        add_to_bucket(by_lane[lane_key], entry, result)

    for bucket_map in (by_grade, by_league, by_market, by_card, by_lane):
        for bucket in bucket_map.values():
            finish_bucket(bucket)
    finish_bucket(overall)

    recent = [
        {"game_id": e.get("game_id"), "sport": e.get("sport"), "label": e.get("label"),
         "result": e.get("result"), "grade": e.get("grade"), "settled_at": e.get("settled_at")}
        for e in sorted(results, key=lambda e: e.get("settled_at") or "", reverse=True)[:12]
    ]
    return {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settled": len(results),
        "overall": overall,
        "by_grade": by_grade,
        "by_league": by_league,
        "by_market": by_market,
        "by_card": by_card,
        "by_lane": by_lane,
        "recent": recent,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true", help="print the record after settling")
    args = parser.parse_args()

    import config                          # needs numpy; not needed for settlement itself

    history_path = config.DATA_DIR / HISTORY
    results_path = config.DATA_DIR / RESULTS
    if not history_path.exists():
        print("No pick history yet - nothing to settle. (engine/picks.py writes it.)")
        return

    history = read_jsonl(history_path)
    results = read_jsonl(results_path)
    done = {(r.get("game_id"), r.get("market")) for r in results}

    pending = [h for h in history if (h.get("game_id"), h.get("market")) not in done]

    # tickets settle from their legs, never from the scoreboard directly
    parlay_pending = [h for h in pending if h.get("market") == "parlay"]
    pending = [h for h in pending if h.get("market") != "parlay"]
    print(f"History: {len(history)} pick(s) | already settled: {len(results)} | pending: {len(pending)}")
    if not pending:
        print("Nothing new to settle.")
        return

    # one scoreboard call per league-day
    wanted = {}
    for entry in pending:
        league = str(entry.get("sport") or "").upper()
        date = entry.get("date_et") or et_date(entry.get("start_time") or "")
        if not date:
            continue
        wanted.setdefault((league, date), []).append(entry)

    newly = []
    for (league, date), entries in sorted(wanted.items()):
        games = fetch_results(league, date)
        settled_here = 0
        for entry in entries:
            event_id = str(entry.get("game_id", "")).split("-", 1)[-1]
            game = games.get(event_id)
            if not game:
                continue
            result = settle_one(entry, game)
            record = dict(entry)
            record.update({
                "result": result,
                "settled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "home_score": game["home"],
                "away_score": game["away"],
            })
            newly.append(record)
            settled_here += 1
        if settled_here:
            print(f"  {league} {date}: settled {settled_here}")

    if newly:
        with results_path.open("a") as fh:
            for record in newly:
                fh.write(json.dumps(record) + "\n")
        results.extend(newly)

    if parlay_pending:
        index = {(r.get("game_id"), r.get("market"), r.get("lane")): r.get("result")
                 for r in results}
        resolved = []
        for entry in parlay_pending:
            outcome = settle_parlay(entry, index)
            if outcome is None:
                continue
            record = dict(entry)
            record.update({
                "result": outcome,
                "settled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            resolved.append(record)
            pending = [h for h in pending if h is not entry]
        if resolved:
            with results_path.open("a") as fh:
                for record in resolved:
                    fh.write(json.dumps(record) + "\n")
            results.extend(resolved)
            print(f"  tickets: settled {len(resolved)}")

    record_block = build_record(results)
    settled_keys = {(r.get("game_id"), r.get("market")) for r in results}
    record_block["pending"] = sum(
        1 for h in history if (h.get("game_id"), h.get("market")) not in settled_keys
    )
    (config.DATA_DIR / RECORD).write_text(json.dumps(record_block, indent=2))

    # re-tune trust in the model once the sample justifies it
    try:
        import calibrate
        calibrate.main(quiet=True)
    except Exception as exc:                      # never let calibration break the run
        print(f"  calibration skipped ({exc})")

    o = record_block["overall"]
    print(f"Record: {o['wins']}-{o['losses']}-{o['pushes']}"
          f" | ROI {'%+.1f%%' % (o['roi'] * 100) if o['roi'] is not None else 'n/a'}"
          f" | {record_block['pending']} still pending")
    print(f"Saved to: {config.DATA_DIR / RECORD}")

    if args.report:
        print("\nBy grade:")
        for grade, bucket in record_block["by_grade"].items():
            if bucket["n"]:
                roi = f"{bucket['roi'] * 100:+.1f}%" if bucket["roi"] is not None else "n/a"
                print(f"  {grade:<8}{bucket['wins']}-{bucket['losses']}-{bucket['pushes']:<3} ROI {roi:>8}")
        print("By league:")
        for league, bucket in record_block["by_league"].items():
            if bucket["n"]:
                roi = f"{bucket['roi'] * 100:+.1f}%" if bucket["roi"] is not None else "n/a"
                print(f"  {league:<8}{bucket['wins']}-{bucket['losses']}-{bucket['pushes']:<3} ROI {roi:>8}")


if __name__ == "__main__":
    main()
