"""Turn model output + posted lines into a short list of picks.

The model does not know the market; this script puts them side by side:

    model probability  vs  the probability implied by the posted price
    (after removing the book's margin)

Two things keep this honest rather than flattering:

1.  MARKET_WEIGHT. The market is a better forecaster than this simulation
    (engine/backtest.py: Brier 0.218-0.248 for the model, ~0.25 for a coin
    flip, and closing lines beat both). So the model's probability is pulled
    MARKET_WEIGHT of the way toward the market's before any edge is claimed.
    A raw gap of 20 points is reported as ~6.

2.  Strict thresholds and a small daily card. Most games deserve no pick, and
    the output says so.

Usage:
    python engine/picks.py                 # every league that has sim + odds files
    python engine/picks.py --leagues nba
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import dist_util  # noqa: E402

LEAGUES = ["nba", "nhl", "nfl", "ncaab", "ncaaf"]

# edge (blended probability minus de-vigged market probability) -> grade
GRADES = [("PLAY", 0.050), ("LEAN", 0.025), ("WATCH", 0.010)]
DEFAULT_PRICE = -110.0

# How far to trust the model over the market: 0.0 = model only, 1.0 = market only.
MARKET_WEIGHT = 0.70
# Leagues where the model is weaker than the pros model (no strength of schedule,
# no injury feed) get a heavier pull toward the market before anything is graded.
MARKET_WEIGHT_BY_LEAGUE = {"NCAAB": 0.85, "NCAAF": 0.85}


def learned_weights() -> dict:
    """Weights fitted from settled picks, if enough have accumulated.

    engine/calibrate.py writes data/calibration.json once a league has enough
    results to say anything. Defaults above apply until then.
    """
    path = config.DATA_DIR / "calibration.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    out = {}
    for league, block in (data.get("leagues") or {}).items():
        if block.get("source") == "fitted" and isinstance(block.get("market_weight"), (int, float)):
            out[str(league).upper()] = float(block["market_weight"])
    return out


def league_weight(league: str) -> float:
    lg = str(league).upper()
    learned = learned_weights()
    if lg in learned:
        return learned[lg]
    return MARKET_WEIGHT_BY_LEAGUE.get(lg, MARKET_WEIGHT)


MAX_PICKS = 8            # a daily card people can actually read
PRICE_FLOOR = -450.0     # ignore lottery-ticket dogs and unwieldy favourites
PRICE_CEIL = 450.0

# When the model's own number is this far from the posted line, the honest read
# is "the model is missing something", not "the market is wrong". Those markets
# are listed but never graded.
GAP_LIMIT = {
    "NBA":   {"margin": 16.0, "total": 14.0},
    "NCAAB": {"margin": 16.0, "total": 14.0},
    "NFL":   {"margin": 10.0, "total": 9.0},
    "NCAAF": {"margin": 12.0, "total": 10.0},
}
GAP_LIMIT_DEFAULT = {"margin": 12.0, "total": 10.0}


def load(name: str):
    path = config.DATA_DIR / name
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def american_to_prob(ml):
    """Implied probability, book margin still included."""
    if ml is None:
        return None
    ml = float(ml)
    if ml == 0:
        return None
    return (-ml) / ((-ml) + 100.0) if ml < 0 else 100.0 / (ml + 100.0)


def payout_per_unit(ml):
    """Profit on a 1-unit stake at American odds."""
    ml = float(ml)
    return 100.0 / abs(ml) if ml < 0 else ml / 100.0


def ev_per_unit(prob, ml):
    if prob is None or ml is None:
        return None
    return prob * payout_per_unit(ml) - (1.0 - prob)


def devig(p_a, p_b):
    """Two-way market: remove the margin by normalising the implied probs."""
    if p_a is None or p_b is None:
        return None, None
    total = p_a + p_b
    if total <= 0:
        return None, None
    return p_a / total, p_b / total


def grade_for(edge):
    for name, floor in GRADES:
        if edge is not None and edge >= floor:
            return name
    return None


def push_prob(block, line):
    """P(result lands exactly on an integer line)."""
    if not block or abs(float(line) - round(float(line))) > 1e-9:
        return 0.0
    p_le = 1.0 - (dist_util.prob_over(block, line) or 0.0)
    p_lt = 1.0 - (dist_util.prob_over(block, float(line) - 1e-6) or 0.0)
    return max(0.0, p_le - p_lt)


def side_block(model_prob, market_prob, price, push=0.0, price_source="posted", weight=None):
    """Blend the model toward the market and report edge, EV and what it saw."""
    if model_prob is None or market_prob is None or price is None:
        return None
    live = max(1e-9, 1.0 - push)
    model_decided = min(1.0, max(0.0, model_prob / live))
    market_decided = min(1.0, max(0.0, market_prob / live))
    w = MARKET_WEIGHT if weight is None else weight
    blended = (1.0 - w) * model_decided + w * market_decided
    edge = blended - market_decided
    ev = ev_per_unit(blended, price)
    return {
        "model_prob": round(model_prob, 4),
        "blended_prob": round(blended, 4),
        "market_prob": round(market_prob, 4),
        "push_prob": round(push, 4),
        "price": price,
        "price_source": price_source,
        "raw_edge": round(model_decided - market_decided, 4),
        "edge": round(edge, 4),
        "ev_pct": round((ev or 0.0) * 100.0, 2),
    }


def pick_side(blk_a, blk_b, side_a, side_b, label_a, label_b, market, line=None,
              side_line_a=None, side_line_b=None):
    """Choose the better of the two sides of a two-way market.

    side_line_* is the handicap from that side's own point of view: the away
    side of a home -9.5 spread is +9.5. Settlement needs the side's line, not
    the home line, or every away pick settles backwards.
    """
    if not blk_a or not blk_b:
        return None
    if blk_b["edge"] > blk_a["edge"]:
        side, blk, label, side_line = side_b, blk_b, label_b, side_line_b
    else:
        side, blk, label, side_line = side_a, blk_a, label_a, side_line_a
    return {"market": market, "side": side, "line": line, "side_line": side_line,
            "label": label, **blk}


def evaluate_game(sim_game: dict, line: dict) -> dict | None:
    sim = sim_game.get("simulation") or {}
    dist = sim.get("dist") or {}
    margin_block = dist.get("margin")
    total_block = dist.get("total")
    teams = sim_game.get("teams") or {}
    league = str(sim_game.get("sport") or "").upper()
    weight = league_weight(league)
    away = (teams.get("away") or {}).get("abbr") or line.get("away_abbr")
    home = (teams.get("home") or {}).get("abbr") or line.get("home_abbr")

    markets = {}
    graded = []

    # ---- moneyline (real posted prices) ----
    wp = sim.get("win_prob") or {}
    p_home_raw, p_away_raw = wp.get("home"), wp.get("away")
    ml_home, ml_away = line.get("ml_home"), line.get("ml_away")
    if None not in (p_home_raw, p_away_raw, ml_home, ml_away):
        live = (p_home_raw + p_away_raw) or 1.0
        p_home, p_away = p_home_raw / live, p_away_raw / live
        mk_home, mk_away = devig(american_to_prob(ml_home), american_to_prob(ml_away))
        blk_h = side_block(p_home, mk_home, ml_home, weight=weight)
        blk_a = side_block(p_away, mk_away, ml_away, weight=weight)
        priced = PRICE_FLOOR <= float(ml_home) <= PRICE_CEIL and PRICE_FLOOR <= float(ml_away) <= PRICE_CEIL
        markets["moneyline"] = {
            "home": blk_h, "away": blk_a, "line": None,
            "label": f"{home} {ml_home:+.0f} / {away} {ml_away:+.0f}",
        }
        if priced:
            p = pick_side(blk_h, blk_a, "home", "away",
                          f"{home} moneyline {ml_home:+.0f}", f"{away} moneyline {ml_away:+.0f}",
                          "moneyline")
            if p:
                graded.append(p)

    # ---- spread ----
    hs = line.get("home_spread")
    if margin_block and hs is not None:
        margin_line = -float(hs)                 # home covers when margin > this
        p_home_cover = dist_util.prob_over(margin_block, margin_line)
        push = push_prob(margin_block, margin_line)
        p_away_cover = max(0.0, 1.0 - (p_home_cover or 0.0) - push)
        price = DEFAULT_PRICE
        # NBA / NFL / college spreads are quoted at -110 as standard. NHL puck
        # lines are not (-250 / +200 territory) and this feed posts no spread
        # price, so we do not pretend to know it.
        priced = league != "NHL"
        gap = abs(float(sim.get("margin_mean") or 0.0) - (-float(hs)))
        gap_limit = GAP_LIMIT.get(league, GAP_LIMIT_DEFAULT)["margin"]
        if priced and gap > gap_limit:
            priced = False
            spread_note = f"Model margin is {gap:.1f} pts off the line, beyond the {gap_limit:.0f}-pt guard - not graded."
        if priced:
            blk_h = side_block(p_home_cover, 0.5, price, push, "standard -110", weight=weight)
            blk_a = side_block(p_away_cover, 0.5, price, push, "standard -110", weight=weight)
            markets["spread"] = {
                "home": blk_h, "away": blk_a, "line": float(hs), "priced": True,
                "label": f"{home} {float(hs):+.1f} / {away} {-float(hs):+.1f}",
            }
            p = pick_side(blk_h, blk_a, "home", "away",
                          f"{home} {float(hs):+.1f}", f"{away} {-float(hs):+.1f}",
                          "spread", float(hs),
                          side_line_a=float(hs), side_line_b=-float(hs))
            if p:
                graded.append(p)
        else:
            note = ("Puck line: this feed posts no price, so it is not graded."
                    if league == "NHL" else locals().get("spread_note", "Not graded."))
            markets["spread"] = {
                "home": None, "away": None, "line": float(hs), "priced": False,
                "label": f"{home} {float(hs):+.1f} / {away} {-float(hs):+.1f}",
                "note": note,
            }

    # ---- total ----
    tot = line.get("total")
    if total_block and tot is not None:
        total_gap = abs(float(sim.get("total_mean") or 0.0) - float(tot))
        total_gap_limit = GAP_LIMIT.get(league, GAP_LIMIT_DEFAULT)["total"]
        if total_gap > total_gap_limit:
            markets["total"] = {
                "over": None, "under": None, "line": float(tot), "priced": False,
                "label": f"OVER {float(tot):.1f} / UNDER {float(tot):.1f}",
                "note": (f"Model total is {total_gap:.1f} pts off the line, beyond the "
                         f"{total_gap_limit:.0f}-pt guard - not graded."),
            }
            tot = None
    if total_block and tot is not None:
        p_over = dist_util.prob_over(total_block, float(tot))
        push = push_prob(total_block, float(tot))
        p_under = max(0.0, 1.0 - (p_over or 0.0) - push)
        price = DEFAULT_PRICE
        blk_o = side_block(p_over, 0.5, price, push, "standard -110", weight=weight)
        blk_u = side_block(p_under, 0.5, price, push, "standard -110", weight=weight)
        markets["total"] = {
            "over": blk_o, "under": blk_u, "line": float(tot),
            "label": f"OVER {float(tot):.1f} / UNDER {float(tot):.1f}",
        }
        p = pick_side(blk_o, blk_u, "over", "under",
                      f"OVER {float(tot):.1f}", f"UNDER {float(tot):.1f}",
                      "total", float(tot),
                      side_line_a=float(tot), side_line_b=float(tot))
        if p:
            graded.append(p)

    if not graded:
        return None

    graded.sort(key=lambda p: p["edge"], reverse=True)
    top = dict(graded[0])
    top["grade"] = grade_for(top["edge"])

    return {
        "game_id": sim_game.get("id"),
        "sport": sim_game.get("sport") or league,
        "start_time": sim_game.get("start_time"),
        "home": home,
        "away": away,
        "home_name": (teams.get("home") or {}).get("name"),
        "away_name": (teams.get("away") or {}).get("name"),
        "provider": line.get("provider"),
        "model": {
            "home_win_prob": round(float(p_home_raw or 0.0), 4),
            "away_win_prob": round(float(p_away_raw or 0.0), 4),
            "total_mean": round(float(sim.get("total_mean") or 0.0), 2),
            "margin_mean": round(float(sim.get("margin_mean") or 0.0), 2),
        },
        "markets": markets,
        "best": top,
        "edges": graded,
    }


def log_history(picks: list[dict], meta: dict) -> int:
    """Append this run's graded picks to the immutable history file.

    Written before any game is played, and committed by the daily job, so a
    pick's price and edge cannot be revised after the result is known. A pick
    already on file is never overwritten - re-running the pipeline on the same
    slate leaves the original entry alone.
    """
    path = config.DATA_DIR / "pick_history.jsonl"
    seen = set()
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                prev = json.loads(line)
                seen.add((prev.get("game_id"), prev.get("market")))
            except json.JSONDecodeError:
                continue

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for pick in picks:
        best = pick.get("best") or {}
        if not best.get("grade"):
            continue
        key = (pick.get("game_id"), best.get("market"))
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "logged_at": now,
            "game_id": pick.get("game_id"),
            "sport": pick.get("sport"),
            "date_et": None,
            "start_time": pick.get("start_time"),
            "market": best.get("market"),
            "side": best.get("side"),
            "line": best.get("line"),
            "side_line": best.get("side_line"),
            "price": best.get("price"),
            "model_prob": best.get("model_prob"),
            "market_prob": best.get("market_prob"),
            "blended_prob": best.get("blended_prob"),
            "edge": best.get("edge"),
            "raw_edge": best.get("raw_edge"),
            "grade": best.get("grade"),
            "on_card": bool(pick.get("on_card")),
            "label": best.get("label"),
            "provider": pick.get("provider"),
        })

    if not rows:
        return 0
    with path.open("a") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--leagues", nargs="+", default=None, choices=LEAGUES)
    args = parser.parse_args()
    leagues = args.leagues or LEAGUES

    picks = []
    scanned = 0
    for lg in leagues:
        sim = load(f"sim_{lg}.json")
        odds = load(f"odds_{lg}.json")
        if not sim or not odds:
            continue
        lines = odds.get("games") or {}
        for g in sim.get("games") or []:
            line = lines.get(g.get("id"))
            if not line:
                continue
            scanned += 1
            pick = evaluate_game(g, line)
            if pick:
                pick["sport"] = (g.get("sport") or lg.upper())
                picks.append(pick)

    picks.sort(key=lambda p: p["best"]["edge"], reverse=True)
    graded_picks = [p for p in picks if p["best"].get("grade")]
    for i, p in enumerate(graded_picks):
        p["on_card"] = i < MAX_PICKS
    for p in picks:
        p.setdefault("on_card", False)
    picks = graded_picks + [p for p in picks if not p.get("on_card")]

    counts = {name: sum(1 for p in picks if p["best"].get("grade") == name) for name, _ in GRADES}
    counts["CARD"] = sum(1 for p in picks if p.get("on_card"))

    out = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "games_scanned": scanned,
            "games_with_pick": len(graded_picks),
            "grades": counts,
            "thresholds": {name: floor for name, floor in GRADES},
            "market_weight": MARKET_WEIGHT,
            "market_weight_by_league": MARKET_WEIGHT_BY_LEAGUE,
            "max_picks": MAX_PICKS,
            "note": ("Edge = blended probability minus the de-vigged market probability. "
                     "The model is pulled 70% of the way toward the market before grading, "
                     "because the market forecasts better than the simulation. Lines come from "
                     "the ESPN feed (provider shown per pick); spread and total prices are the "
                     "standard -110 unless the feed posts one."),
        },
        "picks": picks,
    }

    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / "picks.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"Scanned {scanned} game(s) with a posted line")
    for name, _ in GRADES:
        print(f"  {name:<6}{counts[name]:>3}")
    print(f"  CARD  {counts['CARD']:>3}")
    print()
    if graded_picks:
        print(f"{'GRADE':<6}{'LEAGUE':<6}{'PICK':<26}{'EDGE':>7}{'RAW':>7}{'EV%':>7}  MARKET")
        for p in graded_picks[:MAX_PICKS]:
            b = p["best"]
            print(f"{b['grade']:<6}{p['sport']:<6}{b['label'][:25]:<26}"
                  f"{b['edge'] * 100:>6.1f}{b['raw_edge'] * 100:>7.1f}{b['ev_pct']:>7.1f}  {b['market']}")
    else:
        print("No play clears the thresholds today. That is a normal outcome.")
    logged = log_history(picks, out["meta"])
    if logged:
        print(f"Logged {logged} graded pick(s) to data/pick_history.jsonl (locked before kickoff)")
    print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
