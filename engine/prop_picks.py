"""Which published prop lines are worth putting on a card.

A prop market has no posted price in this feed, only three simulated lines per
player-stat. So the only honest way to pick one is to take the line a book
would price closest to even money - the one nearest the middle of the player's
own distribution - and back the side the simulation leans to there.

The rule deliberately refuses the tempting thing:

    "UNDER 2.5 receiving TDs - 99.9% confident"

is true and worthless. A book prices it around -3000; there is no edge in it,
and publishing it as a confident pick would be theatre. So a candidate has to
sit on a line that a market would actually deal, which means between P25 and
P75 of the simulation's own distribution, with at least two alternative lines
published (a single line means nobody is arguing about it).

Used by engine/log_props.py (to mark which logged lines are picks) and
engine/picks.py (to display them). Same function, same inputs, so the number
on the card is the number that gets graded.
"""
from __future__ import annotations

# A -110 line is a coin flip with a margin on it. That means the model's side sits
# in a narrow band around 50%: below the band the book has already priced it up
# (-150 or worse) and above it the book is taking the other side. Publishing a
# 75% "UNDER 0.5 goals" as a -110 pick would be inventing a price that does not
# exist, so the band is a hard limit rather than a preference.
PROB_MIN = 0.545
PROB_MAX = 0.645
MIN_LINES = 2            # a market with one line is not a market
MAX_PER_STAT = 3         # twelve versions of "he does nothing" is one pick, twelve times


def _nearest(lines: list[dict]) -> dict | None:
    best, best_gap = None, 9.0
    for block in lines or []:
        prob = block.get("over_prob")
        if prob is None:
            continue
        gap = abs(float(prob) - 0.5)
        if gap < best_gap:
            best, best_gap = block, gap
    return best


def _priceable(row: dict, line: float) -> bool:
    """Is this a line a market would deal near -110?"""
    lo, hi = row.get("p25"), row.get("p75")
    if lo is None or hi is None:
        return True                      # no distribution, no reason to refuse
    return float(lo) <= float(line) <= float(hi)


def select(rows: list[dict]) -> list[dict]:
    """Prop picks from one game's prop rows.

    rows: the shape engine/props writes - player, team, stat, label, starter,
          status, mean, median, p25, p75, lines[{line, over_prob}]
    """
    out = []
    for row in rows or []:
        if row.get("status") and row["status"] not in ("Healthy", "Questionable", "Probable"):
            continue
        lines = row.get("lines") or []
        if len(lines) < MIN_LINES:
            continue
        near = _nearest(lines)
        if not near:
            continue
        line = float(near["line"])
        if not _priceable(row, line):
            continue
        over = float(near.get("over_prob") or 0.0)
        side = "OVER" if over >= 0.5 else "UNDER"
        prob = over if side == "OVER" else 1.0 - over
        if not (PROB_MIN <= prob <= PROB_MAX):
            continue
        out.append({
            "player": row.get("player"),
            "team": row.get("team"),
            "pos": row.get("pos"),
            "stat": row.get("stat"),
            "label": row.get("label"),
            "line": line,
            "side": side,
            "over_prob": round(over, 4),
            "prob": round(prob, 4),
            "starter": bool(row.get("starter")),
            "mean": row.get("mean"),
        })
    return out


def key_of(item: dict) -> tuple:
    """Identity of a prop line, matching engine/log_props.py's history key."""
    return (item.get("player"), item.get("stat"), item.get("line"))
