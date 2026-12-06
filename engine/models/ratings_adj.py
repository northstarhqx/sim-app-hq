"""Opponent-adjusted ratings: what a team's scoring looks like after you account for who it played.

Raw points-for/points-against cannot tell these apart:

    Team X beats four bad teams 30-10  ->  PF 30, PA 10
    Team Y splits four games against contenders 22-20  ->  PF 22, PA 20

The first looks far stronger. It may not be. This module fits, in one pass over a game log:

    home_score = league_avg + hfa/2 + offense[home] - defense[away]
    away_score = league_avg - hfa/2 + offense[away] - defense[home]

with a ridge penalty that keeps teams with thin records near league average, and the same
home edge estimated from the data rather than assumed. The output is an adjusted
points-for / points-against pair per team, on the same scale the models already consume.

Deliberately boring: one linear fit, no tuning, no per-team knobs. Everything is estimated
from the games and nothing is fitted on the games it is later scored on.
"""
from __future__ import annotations

RIDGE = 6.0          # shrinkage for thin records, in units of games
MIN_GAMES = 4        # a team needs this many games before it gets its own rating


def fit(games: list[dict], ridge: float = RIDGE) -> dict | None:
    """Return {"rates": {team: (pf, pa)}, "league_avg": float, "hfa": float} or None.

    `games` must already be restricted to what is known before the game being predicted.
    """
    try:
        import numpy as np
    except ImportError:                      # the pipeline always has numpy; tests may not
        return None

    counts: dict[str, int] = {}
    for g in games:
        for t in (g["home"], g["away"]):
            counts[t] = counts.get(t, 0) + 1
    teams = sorted(t for t, n in counts.items() if n >= MIN_GAMES)
    if len(teams) < 8 or len(games) < len(teams) + 4:
        return None

    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    usable = [g for g in games if g["home"] in idx and g["away"] in idx]
    if len(usable) < len(teams) + 4:
        return None

    # One rating per team: margin = home_edge + rating[home] - rating[away].
    #
    # An offense/defense split was tried first and abandoned: with the intercept in the
    # design the system is rank-deficient (raising every offense and every defense by the
    # same amount changes no prediction), so lstsq returns the minimum-norm solution and the
    # league's scoring level leaks into the ratings - the best team in the league read +21.8
    # against a raw net of +2.2. Margins identify the net and only the net, so that is what
    # is fitted. Each team keeps its own total profile, which the margin fit cannot distort.
    rows = len(usable)
    A = np.zeros((rows, n + 1))
    b = np.zeros(rows)
    for k, g in enumerate(usable):
        A[k, idx[g["home"]]] = 1.0
        A[k, idx[g["away"]]] = -1.0
        A[k, -1] = 1.0                        # home edge
        b[k] = float(g["home_score"]) - float(g["away_score"])

    pen = np.sqrt(ridge) * np.eye(n + 1)
    pen[-1, -1] = 0.0                         # never shrink the home edge
    sol, *_ = np.linalg.lstsq(np.vstack([A, pen]), np.concatenate([b, np.zeros(n + 1)]),
                              rcond=None)

    ratings = sol[:n]
    hfa = float(sol[-1])
    ratings = ratings - ratings.mean()        # centred: 0 = league average

    totals: dict[str, list[float]] = {}
    for g in usable:
        for t, pf, pa in ((g["home"], float(g["home_score"]), float(g["away_score"])),
                          (g["away"], float(g["away_score"]), float(g["home_score"]))):
            row = totals.setdefault(t, [0.0, 0])
            row[0] += pf + pa
            row[1] += 1
    level = float(np.mean([v[0] / v[1] for v in totals.values()])) / 2.0 if totals else 0.0
    rates = {}
    for t in teams:
        row = totals.get(t)
        if not row or not row[1]:
            continue
        tot = row[0] / row[1]
        net = float(ratings[idx[t]])
        rates[t] = ((tot + net) / 2.0, (tot - net) / 2.0)
    return {"rates": rates, "league_avg": level, "hfa": hfa, "teams": len(teams)}


def adjusted_rates(league: str, data_dir=None, season_only: bool = True) -> dict:
    """Fit on the current season's completed games from data/results_<league>.jsonl."""
    from datetime import datetime
    from pathlib import Path

    from form import load_games, season_key   # same directory

    if data_dir is None:
        try:
            import config
            data_dir = config.DATA_DIR
        except ImportError:
            return {}
    games = load_games(Path(data_dir), league)
    if not games:
        return {}
    if season_only:
        latest = max(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date() for g in games)
        sk = season_key(latest)
        games = [g for g in games
                 if season_key(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date()) == sk]
    out = fit(games)
    return out or {}


def net_corrections(league: str, data_dir=None) -> dict[str, float]:
    """How far opponent adjustment moves each team's net, in that league's units.

    The models already estimate strength from raw scoring rates. This is the *difference*
    between the opponent-adjusted net and the raw net, so a model can correct its own
    expectation by that amount without being refitted from scratch. Positive means the team
    is better than its raw record suggests.

    Empty dict when the league has no log or numpy is unavailable - callers treat a missing
    team as zero correction, so nothing changes.
    """
    from datetime import datetime
    from pathlib import Path

    from form import load_games, season_key

    if data_dir is None:
        try:
            import config
            data_dir = config.DATA_DIR
        except ImportError:
            return {}
    games = load_games(Path(data_dir), league)
    if not games:
        return {}
    latest = max(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date() for g in games)
    sk = season_key(latest)
    games = [g for g in games
             if season_key(datetime.strptime(g["date_et"][:10], "%Y-%m-%d").date()) == sk]
    fitted = fit(games)
    if not fitted:
        return {}

    tot: dict[str, list[float]] = {}
    for g in games:
        for t, diff in ((g["home"], g["home_score"] - g["away_score"]),
                        (g["away"], g["away_score"] - g["home_score"])):
            row = tot.setdefault(t, [0.0, 0])
            row[0] += diff
            row[1] += 1
    out = {}
    for team, (pf, pa) in fitted["rates"].items():
        row = tot.get(team)
        if not row or not row[1]:
            continue
        out[team] = float(round((pf - pa) - (row[0] / row[1]), 4))
    return out
