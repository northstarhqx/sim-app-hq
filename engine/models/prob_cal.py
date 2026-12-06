"""Read the fitted noise term for a league, if the evidence earned it.

engine/calibrate_probs.py replays every completed game and asks: is this model as
uncertain as it should be? It writes data/prob_calibration.json with `source: "fitted"`
only when the fitted noise term beats the constant the model ships with, on a paired
bootstrap, by a margin that is not noise.

Models call `team_sd()` at import time. When the file says "default" - or is missing, or
the league has too few games - the model keeps its own constant and nothing changes. So the
day the evidence arrives, the certainty the site publishes tightens on its own.

    import prob_cal
    TEAM_SD = prob_cal.team_sd("NBA", TEAM_SD)     # fitted if earned, constant if not
"""
from __future__ import annotations

import json
import math
from pathlib import Path

_CACHE: dict | None = None
_FILE = "prob_calibration.json"


def _path() -> Path:
    try:
        import config
        return config.DATA_DIR / _FILE
    except Exception:
        return Path(__file__).resolve().parents[2] / "data" / _FILE


def _load() -> dict:
    """Read once per process. Malformed or missing file is treated as 'no fit'."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        _CACHE = json.loads(_path().read_text())
    except Exception:
        _CACHE = {}
    return _CACHE


def fit_for(league: str) -> dict | None:
    entry = (_load().get("leagues") or {}).get(league)
    if entry and entry.get("source") == "fitted" and entry.get("sigma_fitted"):
        return entry
    return None


def margin_sd(league: str, default: float) -> float:
    """Standard deviation of the simulated game margin."""
    fit = fit_for(league)
    if not fit:
        return default
    try:
        return float(fit["sigma_fitted"])
    except (TypeError, ValueError):
        return default


def team_sd(league: str, default_team_sd: float) -> float:
    """Per-team scoring noise. Two independent team scores give a margin SD of sd*sqrt(2)."""
    fit = fit_for(league)
    if not fit:
        return default_team_sd
    try:
        return float(fit["sigma_fitted"]) / math.sqrt(2)
    except (TypeError, ValueError):
        return default_team_sd


def describe(league: str) -> str:
    """One line for the run log: what was used and why."""
    entry = (_load().get("leagues") or {}).get(league)
    if not entry:
        return f"{league}: no calibration on file, using the model constant"
    if entry.get("source") == "fitted":
        return (f"{league}: noise fitted from {entry.get('n')} games "
                f"({entry.get('sigma_fitted')} vs constant {entry.get('sigma_current')})")
    return f"{league}: {entry.get('rejected') or 'kept the model constant'}"
