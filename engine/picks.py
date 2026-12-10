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
import prop_picks  # noqa: E402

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


MAX_PICKS = 20           # the value card: every gradeable side, not an arbitrary eight
MAX_PER_GAME = 2         # a moneyline and a total can both be worth saying
CONF_MIN = 0.62          # confidence lane: the model's own probability on that side
CONF_MAX = 12
PROP_MAX = 12
PARLAY_MAX = 3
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
    for e in graded:
        # every side carries the grade its own edge earns, so a card can print the
        # best moneyline and the best spread without re-deriving the thresholds
        e["grade"] = grade_for(e["edge"])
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


def decimal_odds(price):
    ml = float(price)
    return 1.0 + (100.0 / abs(ml) if ml < 0 else ml / 100.0)


def american_from_decimal(dec: float) -> float:
    if dec <= 1.0:
        return 0.0
    if dec >= 2.0:
        return round((dec - 1.0) * 100.0)
    return round(-100.0 / (dec - 1.0))


def confidence_candidates(picks: list[dict]) -> list[dict]:
    """Every side of every game market the model likes in absolute terms.

    This is the lane that answers "I want the ones that are likely to come in".
    It is deliberately separated from the graded card: probability is not edge,
    and a 75% favourite at -400 is a worse bet than a 45% dog at +250.
    """
    out = []
    for p in picks:
        for e in p.get("edges") or []:
            if e.get("model_prob") is None or e.get("price") is None:
                continue
            if e["model_prob"] < CONF_MIN:
                continue
            price = float(e["price"])
            if not (PRICE_FLOOR <= price <= PRICE_CEIL):
                continue
            out.append({
                "game_id": p.get("game_id"), "sport": p.get("sport"),
                "start_time": p.get("start_time"), "home": p.get("home"), "away": p.get("away"),
                "market": e.get("market"), "side": e.get("side"), "line": e.get("line"),
                "side_line": e.get("side_line"), "label": e.get("label"),
                "price": price, "price_source": e.get("price_source"),
                "model_prob": e.get("model_prob"), "market_prob": e.get("market_prob"),
                "blended_prob": e.get("blended_prob"), "edge": e.get("edge"),
                "ev_pct": e.get("ev_pct"),
                "conf": round(float(e["model_prob"]), 4),
                "kind": "game",
            })
    out.sort(key=lambda c: (c["conf"], c["ev_pct"] or 0.0), reverse=True)
    # one per game, so twelve cards are twelve games and not two teams
    seen, kept = set(), []
    for c in out:
        if c["game_id"] in seen:
            continue
        seen.add(c["game_id"])
        kept.append(c)
    return kept[:CONF_MAX]


def prop_candidates(games: list[dict]) -> list[dict]:
    """Prop lines a book would actually deal, backed the way the model leans."""
    out = []
    for g in games:
        for item in prop_picks.select(g.get("props") or []):
            out.append({
                "game_id": g.get("id"), "sport": g.get("sport"),
                "start_time": g.get("start_time"),
                "home": (g.get("teams") or {}).get("home", {}).get("abbr"),
                "away": (g.get("teams") or {}).get("away", {}).get("abbr"),
                "player": item["player"], "team": item["team"], "pos": item.get("pos"),
                "stat": item["stat"], "stat_label": item["label"],
                "market": "prop", "side": item["side"], "line": item["line"],
                "price": DEFAULT_PRICE, "price_source": "standard -110",
                "model_prob": item["prob"], "market_prob": None, "blended_prob": None,
                "edge": None, "ev_pct": None,
                "conf": item["prob"], "starter": item["starter"], "kind": "prop",
                "label": f'{item["player"]} {item["side"]} {item["line"]:g} {item["label"]}',
            })
    out.sort(key=lambda c: (c["starter"], c["conf"]), reverse=True)
    seen_players, per_stat, kept = set(), {}, []
    for c in out:
        if c["player"] in seen_players:
            continue
        stat = c.get("stat") or "?"
        if per_stat.get(stat, 0) >= prop_picks.MAX_PER_STAT:
            continue
        seen_players.add(c["player"])
        per_stat[stat] = per_stat.get(stat, 0) + 1
        kept.append(c)
    return kept[:PROP_MAX]


def build_parlays(legs: list[dict]) -> list[dict]:
    """Tickets from the most confident legs, across different games.

    Built to answer the question people actually ask ("what would a safe-looking
    ticket pay?"), with the combined probability and EV shown rather than implied.
    If the legs are priced out of value, the number says so.
    """
    pool = [l for l in legs if l.get("price") is not None]
    pool.sort(key=lambda l: l["conf"], reverse=True)
    tickets = []
    used_keys = set()
    def leg_key(l):
        return (l.get("game_id"), l.get("market"))
    for size in (3, 2):
        # a second ticket that repeats the first one's legs is the same ticket
        pool.sort(key=lambda l: (leg_key(l) in used_keys, -l["conf"]))
        chosen, used_games, used_sports = [], set(), set()
        for leg in pool:
            if len(chosen) == size:
                break
            if leg["game_id"] in used_games:
                continue
            # spread the ticket across sports rather than stacking one game's story
            if leg["sport"] in used_sports and len(chosen) < size - 1:
                continue
            chosen.append(leg)
            used_games.add(leg["game_id"])
            used_sports.add(leg["sport"])
        if len(chosen) < size:
            continue
        for l in chosen:
            used_keys.add(leg_key(l))
        prob = 1.0
        dec = 1.0
        for leg in chosen:
            # blended, not raw: the raw model probability is the number the market
            # has already been allowed to correct, so compounding it would invent edge
            prob *= float(leg.get("blended_prob") or leg.get("model_prob") or leg["conf"])
            dec *= decimal_odds(leg["price"])
        price = american_from_decimal(dec)
        ev = prob * (dec - 1.0) - (1.0 - prob)
        tickets.append({
            "game_id": f'parlay-{size}-{(chosen[0].get("game_id") or "")[:8]}',
            "sport": " / ".join(sorted({l["sport"] for l in chosen})),
            "start_time": min((l.get("start_time") or "") for l in chosen) or None,
            "home": None, "away": None,
            "legs": [{"label": l.get("label"), "sport": l.get("sport"), "price": l.get("price"),
                      "model_prob": l.get("model_prob"), "conf": l.get("conf"),
                      "game_id": l.get("game_id"), "market": l.get("market"),
                      "side": l.get("side"), "side_line": l.get("side_line"),
                      "line": l.get("line"), "player": l.get("player"),
                      "price_source": l.get("price_source")} for l in chosen],
            "best": {
                "market": "parlay", "side": "multi", "label": f"{size}-leg ticket",
                "price": price, "price_source": "combined",
                "model_prob": round(prob, 4), "market_prob": None,
                "blended_prob": round(prob, 4), "edge": None,
                "ev_pct": round(ev * 100.0, 2), "conf": round(prob, 4), "legs": size,
            },
            "kind": "parlay", "legs_count": size,
        })
    for t in tickets:
        t["conf"] = t["best"]["conf"]
    return tickets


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
                seen.add((prev.get("game_id"), prev.get("market"), prev.get("lane")))
            except json.JSONDecodeError:
                continue

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for pick in picks:
        best = pick.get("best") or {}
        if not (best.get("grade") or pick.get("lane") in ("CONFIDENCE", "PARLAY")):
            continue
        key = (pick.get("game_id"), best.get("market"), pick.get("lane"))
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "logged_at": now,
            "game_id": pick.get("game_id"),
            "sport": pick.get("sport"),
            "date_et": None,
            "start_time": pick.get("start_time"),
            "lane": pick.get("lane") or "VALUE",
            "market": best.get("market"),
            "player": best.get("player"),
            "stat": best.get("stat"),
            "conf": best.get("conf"),
            "ev_pct": best.get("ev_pct"),
            "legs": best.get("legs"),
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
    all_games = []
    scanned = 0
    for lg in leagues:
        sim = load(f"sim_{lg}.json")
        odds = load(f"odds_{lg}.json")
        if not sim or not odds:
            continue
        lines = odds.get("games") or {}
        for g in sim.get("games") or []:
            all_games.append(g)
            line = lines.get(g.get("id"))
            if not line:
                continue
            scanned += 1
            pick = evaluate_game(g, line)
            if pick:
                pick["sport"] = (g.get("sport") or lg.upper())
                picks.append(pick)

    # ---- VALUE: every graded side, two per game at most, in edge order ----
    picks.sort(key=lambda p: p["best"]["edge"], reverse=True)
    value = []
    per_game = {}
    for p in picks:
        gid = p.get("game_id")
        if per_game.get(gid, 0) >= MAX_PER_GAME:
            continue
        per_game[gid] = per_game.get(gid, 0) + 1
        if not p["best"].get("grade"):
            continue
        p["lane"] = "VALUE"
        value.append(p)
    value = value[:MAX_PICKS]
    on_card_ids = {id(v) for v in value}
    for p in picks:
        p.setdefault("lane", "VALUE")
        p["on_card"] = id(p) in on_card_ids

    # ---- CONFIDENCE: the sides most likely to come in, price and EV beside them ----
    conf = confidence_candidates(picks)
    for c in conf:
        c["lane"] = "CONFIDENCE"

    # ---- PROPS: the lines a book would deal, backed the way the model leans ----
    props = prop_candidates(all_games)
    for pr in props:
        pr["lane"] = "PROP"

    # ---- EVERY GAME: one card for every matchup that has a posted line ----
    # The value lane only shows sides that cleared a threshold, which on a quiet slate
    # leaves the page looking like the model has no opinion on half the board. This lane
    # is coverage, not recommendation: every game gets its best side, its edge and the
    # grade that edge earns, even when that grade is NO EDGE. Nothing here is logged,
    # settled or counted in any record - it is a view of the whole slate.
    every = []
    for p in picks:
        item = dict(p)
        item["lane"] = "EVERY"
        item["best"] = dict(p["best"])
        item["best"]["grade"] = p["best"].get("grade") or "NO EDGE"
        every.append(item)
    every.sort(key=lambda p: ((p.get("start_time") or ""), (p.get("sport") or "")))

    # ---- PARLAYS: built from the most confident legs, legs listed ----
    parlays = build_parlays([c for c in conf])
    for t in parlays:
        t["lane"] = "PARLAY"

    counts = {name: sum(1 for p in value if p["best"].get("grade") == name) for name, _ in GRADES}
    counts["CARD"] = len(value)

    def card_item(obj):
        """One shape for the four lanes, so the page renders one card component."""
        # value picks carry a nested "best"; confidence/prop rows are already flat
        best = obj.get("best") or obj
        return {
            "lane": obj.get("lane"), "game_id": obj.get("game_id"), "sport": obj.get("sport"),
            "start_time": obj.get("start_time"), "home": obj.get("home"), "away": obj.get("away"),
            "player": obj.get("player"), "team": obj.get("team"), "stat": obj.get("stat"),
            "stat_label": obj.get("stat_label"), "starter": obj.get("starter"),
            "legs": obj.get("legs") or [],
            "best": {
                "label": best.get("label"), "market": best.get("market"),
                "side": best.get("side"), "line": best.get("line"),
                "side_line": best.get("side_line"), "price": best.get("price"),
                "price_source": best.get("price_source"), "grade": best.get("grade"),
                "model_prob": best.get("model_prob"), "market_prob": best.get("market_prob"),
                "blended_prob": best.get("blended_prob"), "edge": best.get("edge"),
                "ev_pct": best.get("ev_pct"), "conf": best.get("conf"),
                "player": obj.get("player"), "stat": obj.get("stat"),
                "legs": best.get("legs"),
            },
        }

    card = [card_item(p) for p in value]
    card += [card_item(c) for c in conf]
    card += [card_item(pr) for pr in props]
    card += [card_item(t) for t in parlays]
    card += [card_item(e) for e in every]

    out = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "games_scanned": scanned,
            "games_with_pick": len({p["game_id"] for p in value}),
            "grades": counts,
            "thresholds": {name: floor for name, floor in GRADES},
            "market_weight": MARKET_WEIGHT,
            "market_weight_by_league": MARKET_WEIGHT_BY_LEAGUE,
            "max_picks": MAX_PICKS,
            "lanes": {
                "VALUE": len(value), "CONFIDENCE": len(conf),
                "PROP": len(props), "PARLAY": len(parlays), "EVERY": len(every),
            },
            "lane_rules": {
                "VALUE": f"edge >= {min(floor for _, floor in GRADES) * 100:.0f}%, two per game at most",
                "CONFIDENCE": f"model probability >= {CONF_MIN * 100:.0f}%, one per game",
                "PROP": f"nearest line, model side {prop_picks.PROB_MIN * 100:.0f}-{prop_picks.PROB_MAX * 100:.0f}% (what a -110 price looks like)",
                "PARLAY": "3-leg and 2-leg tickets from the most confident legs, different games",
                "EVERY": "one card per game with a posted line, best side only, NO EDGE included",
            },
            "note": ("Edge = blended probability minus the de-vigged market probability. "
                     "The model is pulled 70% of the way toward the market before grading, "
                     "because the market forecasts better than the simulation. Lines come from "
                     "the ESPN feed; spread and total prices are the standard -110 unless the "
                     "feed posts one. Prop markets post no price, so their ROI is graded at -110."),
        },
        "picks": value,
        "confidence": conf,
        "props": props,
        "parlays": parlays,
        "card": card,
        "every": every,
    }

    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / "picks.json"
    path.write_text(json.dumps(out, indent=2))

    print(f"Scanned {scanned} game(s) with a posted line")
    for name, _ in GRADES:
        print(f"  {name:<6}{counts[name]:>3}")
    print(f"  CARD  {counts['CARD']:>3}")
    print(f"Confidence lane: {len(conf)} | props: {len(props)} | parlays: {len(parlays)}"
          f" | every game: {len(every)}")
    print()
    if value:
        print(f"{'GRADE':<6}{'LEAGUE':<6}{'PICK':<26}{'EDGE':>7}{'RAW':>7}{'EV%':>7}  MARKET")
        for p in value:
            b = p["best"]
            print(f"{b['grade']:<6}{p['sport']:<6}{b['label'][:25]:<26}"
                  f"{b['edge'] * 100:>6.1f}{b['raw_edge'] * 100:>7.1f}{b['ev_pct']:>7.1f}  {b['market']}")
    else:
        print("No play clears the thresholds today. That is a normal outcome.")
    if conf:
        print("\nConfidence lane (probability, then what the price pays):")
        for c in conf[:6]:
            print(f"  {c['sport']:<6}{c['label'][:26]:<28}{c['conf'] * 100:>5.1f}%"
                  f"  price {c['price']:+.0f}  EV {c['ev_pct']:>6.1f}%")
    if parlays:
        print("\nTickets:")
        for t in parlays:
            print(f"  {t['legs_count']}-leg  {t['best']['model_prob'] * 100:>5.1f}%"
                  f"  price {t['best']['price']:+.0f}  EV {t['best']['ev_pct']:>6.1f}%")

    logged = log_history(card, out["meta"])
    if logged:
        print(f"Logged {logged} graded pick(s) to data/pick_history.jsonl (locked before kickoff)")
    print(f"\nSaved to: {path}")


if __name__ == "__main__":
    main()
