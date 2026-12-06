"""Compact score distributions.

The models already report a mean and a few percentiles, which is enough to draw
a chart but not enough to answer a question like "what is the chance this game
goes over 6.5 goals?" for a line that is not in the output.

This helper turns the full set of simulated scores into a small cumulative
distribution table: a start value `lo`, a `step`, and a list of cumulative
probabilities. Entry i is P(result <= lo + i*step). Any line can then be looked
up by interpolation, on the server or in the browser.

Kept deliberately tiny: at most ~1200 points per array, usually ~100.
"""
from __future__ import annotations

import numpy as np

MAX_POINTS = 1200


def cdf_block(values, step: float = 1.0) -> dict | None:
    """Build a {"step", "lo", "n", "cdf"} table for a set of simulated results."""
    v = np.asarray(values, dtype=float)
    if v.size == 0:
        return None

    lo = float(np.floor(v.min() / step) * step) - step
    hi = float(np.ceil(v.max() / step) * step) + step
    n = int(round((hi - lo) / step)) + 1
    if n > MAX_POINTS:                       # very wide spread: coarsen the grid
        step = (hi - lo) / (MAX_POINTS - 1)
        n = int(round((hi - lo) / step)) + 1

    grid = lo + step * np.arange(n)
    ordered = np.sort(v)
    cdf = np.searchsorted(ordered, grid, side="right") / v.size
    return {
        "step": round(float(step), 4),
        "lo": round(lo, 3),
        "n": int(n),
        "cdf": [round(float(x), 5) for x in cdf],
    }


def prob_over(block: dict | None, line: float) -> float | None:
    """P(result > line) for a block built by cdf_block()."""
    if not block:
        return None
    step = float(block["step"])
    lo = float(block["lo"])
    cdf = block["cdf"]
    if not cdf:
        return None
    # P(result <= line): the cdf is a step function on [lo, lo + (n-1)*step]
    idx = int(np.floor((float(line) - lo) / step))
    if idx < 0:
        p_le = 0.0
    elif idx >= len(cdf):
        p_le = 1.0
    else:
        p_le = float(cdf[idx])
    return max(0.0, min(1.0, 1.0 - p_le))


def prob_under(block: dict | None, line: float) -> float | None:
    p = prob_over(block, line)
    return None if p is None else 1.0 - p
