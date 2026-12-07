"""Grade the props the model published, against the box scores of the games they were about.

The model prints an over/under probability at three lines for each player-stat. This joins
those locked-in numbers (data/prop_history.jsonl) to what the player actually did
(data/box_<league>.jsonl) and writes an honest record.

Two questions are answered separately, because they are different questions:

  * **Is the probability right?**  Brier score and a calibration table by probability bucket.
    A model that says 60% and is right 60% of the time has this part right.
  * **Would betting it have made money?**  Take the side the model favours at -110 and count
    units. This is the part the market grades, and it needs a far bigger sample than the
    first one does.

Props whose player has no box-score row (did not play) are excluded and counted, never
silently graded as a zero.

Usage:
    python engine/settle_props.py
    python engine/settle_props.py --report
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HISTORY = "prop_history.jsonl"
STATUS_CACHE = "game_status.json"
RECORD = "prop_record.json"
PRICE = -110.0                       # paid on both sides; props are not de-vigged here
MIN_SAMPLE = 150


SPORTS = {"nba": ("basketball", "nba"), "nfl": ("football", "nfl"),
          "nhl": ("hockey", "nhl"), "ncaab": ("basketball", "mens-college-basketball"),
          "ncaaf": ("football", "college-football")}


def game_states(game_ids, cache_path) -> dict:
    """{game_id: "pre" | "in" | "post"} straight from ESPN, cached on disk.

    Settlement itself is offline; this is only used to explain what a pending prop is
    waiting for, so a failure here degrades the wording rather than the record.
    """
    import json
    states = {}
    if cache_path.exists():
        try:
            states = {k: v for k, v in json.loads(cache_path.read_text()).items()}
        except Exception:
            states = {}
    todo = [g for g in game_ids if g not in states or states[g] != "post"]
    if todo:
        import requests
        from concurrent.futures import ThreadPoolExecutor

        def one(gid):
            league = str(gid).split("-")[0]
            if league not in SPORTS:
                return gid, None
            sport, slug = SPORTS[league]
            event = str(gid).split("-")[-1]
            try:
                j = requests.get(
                    f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{slug}/summary",
                    params={"event": event}, headers={"User-Agent": "sim-app/0.1"},
                    timeout=15).json()
                comp = ((j.get("header") or {}).get("competitions") or [{}])[0]
                st = (comp.get("status") or {}).get("type") or {}
                if st.get("completed"):
                    return gid, "post"
                return gid, st.get("state")
            except Exception:
                return gid, None

        with ThreadPoolExecutor(max_workers=8) as pool:
            for gid, state in pool.map(one, todo):
                if state:
                    states[gid] = state
        try:
            cache_path.write_text(json.dumps(states, indent=1))
        except Exception:
            pass
    return states


def payout(price: float) -> float:
    """Profit on a 1-unit win at American odds."""
    return 100.0 / abs(price) if price < 0 else price / 100.0


def _num(value) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _made(value) -> float | None:
    """'8-18' -> 8, '2/2' -> 2; plain numbers pass through."""
    if value is None:
        return None
    text = str(value)
    for sep in ("-", "/"):
        if sep in text:
            head = text.split(sep)[0]
            return _num(head)
    return _num(text)


def _norm(name: str) -> str:
    """Player names differ between feeds: accents, punctuation and suffixes all drift."""
    import unicodedata
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace(".", "").replace("'", "").replace("-", " ")
    for suffix in (" jr", " sr", " ii", " iii", " iv", " v"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return " ".join(text.split())


def stat_value(stat: str, rows: list[dict]) -> float | None:
    """The player's actual number for one prop stat, from their box-score rows.

    A player can have several rows (NFL passing + rushing + receiving), so all of them are
    available; the right group is chosen per stat.
    """
    def get(group_names, label):
        for r in rows:
            if group_names and r.get("group") not in group_names:
                continue
            v = _num((r.get("stats") or {}).get(label))
            if v is not None:
                return v
        return None

    def total(group_names, label):
        vals = [_num((r.get("stats") or {}).get(label)) for r in rows
                if not group_names or r.get("group") in group_names]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None

    if stat == "points" and any(r.get("group") in ("forwards", "defenses", "skaters") for r in rows):
        g, a = total(None, "G"), total(None, "A")
        return None if g is None or a is None else g + a

    simple = {
        "points": "PTS", "rebounds": "REB", "assists": None,     # assists is league dependent
        "sog": "SOG", "saves": "SV", "goals_allowed": "GA",
    }
    if stat == "assists":
        if any(r.get("group") in ("forwards", "defenses", "skaters") for r in rows):
            return total(None, "A")
        return total(None, "AST")
    if stat == "threes":
        for r in rows:
            v = _made((r.get("stats") or {}).get("3PT"))
            if v is not None:
                return v
        return None
    if stat == "goals":
        return total(None, "G")
    if stat in simple and simple[stat]:
        return total(None, simple[stat])

    combos = {"pra": ("PTS", "REB", "AST"), "pr": ("PTS", "REB"),
              "pa": ("PTS", "AST"), "ra": ("REB", "AST")}
    if stat in combos:
        vals = [total(None, lab) for lab in combos[stat]]
        return None if any(v is None for v in vals) else sum(vals)

    nfl = {
        "passing_yards": (("passing",), "YDS"),
        "passing_tds": (("passing",), "TD"),
        "interceptions": (("passing",), "INT"),
        "rushing_yards": (("rushing",), "YDS"),
        "rush_attempts": (("rushing",), "CAR"),
        "receptions": (("receiving",), "REC"),
        "receiving_yards": (("receiving",), "YDS"),
        "targets": (("receiving",), "TGTS"),
        "kicking_points": (("kicking",), "PTS"),
    }
    if stat in nfl:
        groups, label = nfl[stat]
        return get(groups, label)
    if stat == "completions":
        for r in rows:
            if r.get("group") == "passing":
                return _made((r.get("stats") or {}).get("C/ATT"))
        return None
    if stat == "fg_made":
        for r in rows:
            if r.get("group") == "kicking":
                return _made((r.get("stats") or {}).get("FG"))
        return None
    if stat == "rush_rec_yards":
        a, b = get(("rushing",), "YDS"), get(("receiving",), "YDS")
        return (a or 0.0) + (b or 0.0)
    if stat == "anytime_td":
        td = 0.0
        for r in rows:
            if r.get("group") in ("rushing", "receiving"):
                v = _num((r.get("stats") or {}).get("TD"))
                td += v or 0.0
        return td
    return None


def grade(row: dict, actual: float) -> str:
    """over/under/push for one logged line. Props are published on half-point lines."""
    line = float(row["line"])
    over_wins = actual > line
    side = "over" if (row.get("over_prob") or 0.5) >= 0.5 else "under"
    if actual == line:
        return "push"
    won = over_wins if side == "over" else not over_wins
    return "won" if won else "lost"


def bucket(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"n": 0, "wins": 0, "losses": 0, "pushes": 0, "staked": 0.0,
                "profit": 0.0, "hit_rate": None, "roi": None, "brier": None}
    wins = sum(1 for r in rows if r["result"] == "won")
    losses = sum(1 for r in rows if r["result"] == "lost")
    pushes = sum(1 for r in rows if r["result"] == "push")
    staked = float(wins + losses)
    profit = wins * payout(PRICE) - losses * 1.0
    # Brier on the *over* probability, graded whether the prop went over or not
    sq = sum((r["over_prob"] - r["went_over"]) ** 2 for r in rows)
    return {
        "n": n, "wins": wins, "losses": losses, "pushes": pushes,
        "staked": round(staked, 2), "profit": round(profit, 2),
        "hit_rate": round(wins / staked, 4) if staked else None,
        "roi": round(profit / staked, 4) if staked else None,
        "brier": round(sq / n, 4),
    }


def calibration(rows: list[dict]) -> list[dict]:
    edges = [0.0, 0.4, 0.5, 0.6, 0.7, 1.0]
    out = []
    for lo, hi in zip(edges, edges[1:]):
        sel = [r for r in rows if lo <= r["over_prob"] < hi]
        if len(sel) < 20:
            continue
        out.append({
            "bucket": f"{lo:.1f}-{hi:.1f}",
            "n": len(sel),
            "predicted": round(sum(r["over_prob"] for r in sel) / len(sel), 4),
            "realised": round(sum(r["went_over"] for r in sel) / len(sel), 4),
        })
    return out


def data_dir() -> Path:
    """config imports numpy; a stock python3 does not have it. Props do not need it."""
    try:
        import config
        return config.DATA_DIR
    except Exception:
        return Path(__file__).resolve().parent.parent / "data"


def main() -> None:
    dd = data_dir()
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true", help="print and exit without writing")
    args = ap.parse_args()

    hist_path = dd / HISTORY
    if not hist_path.exists():
        print("No prop history yet - engine/log_props.py runs before kickoff each night.")
        return
    history = [json.loads(line) for line in hist_path.read_text().splitlines() if line.strip()]

    # index box scores by (game, player)
    boxes: dict[tuple, list[dict]] = {}
    for league in ("nba", "nfl", "nhl"):
        path = dd / f"box_{league}.jsonl"
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            boxes.setdefault((row["game_id"], _norm(row["player"])), []).append(row)

    graded = []
    # Rows that cannot be graded yet are classified, never silently dropped:
    #   waiting_pre   - the game has not started
    #   waiting_live  - the game is being played right now
    #   no_box_row    - the game is over but the player has no box score (did not play)
    #   no_stat       - the player played but that stat is not readable from the feed
    waiting = {"pre": [], "in": []}
    no_box_row, no_stat, unknown = [], [], []
    rows_by_game: dict[str, list[dict]] = {}
    for row in history:
        rows_by_game.setdefault(row.get("game_id"), []).append(row)

    game_ids = [g for g, rows in rows_by_game.items()
                if any((g, _norm(r.get("player"))) not in boxes for r in rows)]
    states = game_states(game_ids, dd / STATUS_CACHE) if game_ids else {}

    for row in history:
        key = (row.get("game_id"), _norm(row.get("player")))
        rows = boxes.get(key)
        if not rows:
            state = states.get(row.get("game_id"))
            if state in ("pre", "in"):
                waiting[state].append(row)
            elif state == "post":
                no_box_row.append(row)      # game over, player genuinely has no box row
            else:
                unknown.append(row)         # status unavailable: say so, do not assume
            continue
        value = stat_value(row.get("stat"), rows)
        if value is None:
            no_stat.append(row)
            continue
        line = float(row["line"])
        graded.append({
            **row,
            "actual": value,
            "went_over": 1.0 if value > line else 0.0,
            "result": grade(row, value),
        })

    still_pending = len(waiting["pre"]) + len(waiting["in"])

    record = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "graded": len(graded),
        "pending": still_pending,
        "pending_live": len(waiting["in"]),
        "pending_not_started": len(waiting["pre"]),
        "pending_games_live": len({r.get("game_id") for r in waiting["in"]}),
        "pending_games_not_started": len({r.get("game_id") for r in waiting["pre"]}),
        "unmatched_player": len(no_box_row),
        "unmatched_stat": len(no_stat),
        "status_unknown": len(unknown),
        "overall": bucket(graded),
        "by_league": {},
        "by_stat": {},
        "picks": bucket([r for r in graded if r.get("pick")]),
        "calibration": calibration(graded),
        "recent": [
            {"player": r["player"], "stat": r["stat"], "line": r["line"],
             "actual": r["actual"], "result": r["result"], "over_prob": r["over_prob"]}
            for r in graded[-12:]
        ],
    }
    for field, target in (("sport", "by_league"), ("stat", "by_stat")):
        groups: dict[str, list[dict]] = {}
        for r in graded:
            groups.setdefault(r.get(field) or "?", []).append(r)
        record[target] = {k: bucket(v) for k, v in sorted(groups.items()) if len(v) >= 10}

    if not args.report:
        (dd / RECORD).write_text(json.dumps(record, indent=2))

    o = record["overall"]
    if record["graded"]:
        print(f"Graded props: {record['graded']}  ({record['pending']} still waiting, "
              f"{record['unmatched_player']} players not in a box score, "
              f"{record['unmatched_stat']} stats unreadable)")
    else:
        print("Graded props: 0 - nothing is finished yet.")
    live, pre = record["pending_live"], record["pending_not_started"]
    if live or pre:
        bits = []
        if live:
            bits.append(f"{live:,} line(s) on {record['pending_games_live']} game(s) in progress")
        if pre:
            bits.append(f"{pre:,} line(s) on {record['pending_games_not_started']} game(s) not started")
        print("  waiting: " + "; ".join(bits))
    if record["status_unknown"]:
        print(f"  status unavailable for {record['status_unknown']:,} line(s) - ESPN did not answer")
    if o["n"]:
        print(f"  record {o['wins']}-{o['losses']}-{o['pushes']} | ROI {o['roi']:+.1%} "
              f"| Brier {o['brier']:.4f} (coin flip 0.25)")
        for stat, b in list(record["by_stat"].items())[:6]:
            if b["roi"] is not None:
                print(f"    {stat:<16} {b['wins']}-{b['losses']}-{b['pushes']:<3} "
                      f"ROI {b['roi']:+.1%}  Brier {b['brier']:.4f}")
    else:
        print("  Nothing gradeable yet: props are logged before kickoff and graded once the "
              "box scores land.")


if __name__ == "__main__":
    main()
