"""Recency, rest and league-trend features.

The models used to rate a team on its whole season to date: a game in October counted
exactly as much as one last night, and a team playing its third game in four nights was
treated as if it were fresh. This module adds the three things that were missing, in one
place so every league and the backtest agree on the arithmetic:

  * **recency** - exponential decay on game weight (half-life per league, in days)
  * **rest**    - a points/goals penalty for a short turnaround, a small bonus for a long one
  * **trend**   - the league's scoring level, weighted the same way, so a shrinking league
                  is not simulated at October's scoring rate in December

Everything here is pure Python and takes an explicit `as_of` date, so the backtest can ask
"what did we know before this game?" without any chance of leakage.

Units are the model's units: points for NBA/NFL/NCAAB/NCAAF, goals for NHL.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

# ---- constants (visible on purpose) ----
# Half-life in days: how long until a game counts half as much as a game played today.
HALF_LIFE = {"NBA": 18.0, "NHL": 18.0, "NFL": 40.0, "NCAAB": 18.0, "NCAAF": 40.0}

# Penalty by *calendar gap* since the team's previous game. A normal NBA week is 2-3 days
# between games, a normal NFL week is 7. Anything unusual is treated as fatigue.
REST_TABLE = {
    "NBA":   {1: -1.60, 2: -0.40, 3: 0.00, 4: 0.15, 99: 0.30},
    "NCAAB": {1: -1.20, 2: -0.30, 3: 0.00, 4: 0.10, 99: 0.20},
    "NHL":   {1: -0.16, 2: -0.04, 3: 0.00, 4: 0.02, 99: 0.04},
    # NFL/NCAF: 3-5 day gaps are Thursday/short-week games; 13+ is a bye.
    "NFL":   {3: -1.60, 4: -1.60, 5: -1.20, 6: -0.30, 7: 0.00, 8: 0.00, 13: 0.00, 99: 0.60},
    "NCAAF": {3: -1.60, 4: -1.60, 5: -1.20, 6: -0.30, 7: 0.00, 8: 0.00, 13: 0.00, 99: 0.60},
}
MIN_GAP = {"NBA": 1, "NHL": 1, "NCAAB": 1, "NFL": 3, "NCAAF": 3}

# ---- momentum: last-10 win% and the current streak ----
# Tested the same way as recency (engine/backtest_form.py, variants E and ES): variants
# scored on the identical completed games, paired bootstrap on squared error.
#   league  games   Brier A -> E     mean gain/game   P(E better)   verdict
#   NFL      639    0.2208 -> 0.2172     +0.00360         0.99        ON
#   NBA     1895    0.2192 -> 0.2217     -0.00248         0.03        OFF
#   NHL     2131    0.2509 -> 0.2554     -0.00448         0.00        OFF
#   NCAAF    212    0.2117 -> 0.2147     -0.00302         0.19        OFF
# NCAAF is the interesting "no": the point estimate moves around a lot on 212 games and
# the interval straddles zero, which is exactly the sample size that ships noise.
# A week is a real unit of form in football: a team that has won four straight is not the
# team its season average describes, and the market re-prices that faster than a mean does.
# In the NBA and NHL, 82 or 10-game samples wash streaks out and the term is just variance.
MOMENTUM = {"NBA": False, "NFL": True, "NHL": False, "NCAAB": False, "NCAAF": False}
MOMENTUM_K = 0.20      # one full win% of form difference = this much of a league sigma
STREAK_K = 0.01        # each game of the current streak, on top of the win%
MOMENTUM_WINDOW = 10   # "last 10 matches"
SIGMA = {"NBA": 13.0, "NFL": 13.6, "NHL": 2.50, "NCAAB": 13.0, "NCAAF": 14.5}

# Cap on how far the league-trend term may move a single game, in that league's units.
TREND_CAP = {"NBA": 2.5, "NHL": 0.35, "NFL": 2.0, "NCAAB": 2.5, "NCAAF": 2.0}
MIN_GAMES = 3          # a team needs this many games before its rates are used

# Which leagues actually use recency. This is not a taste call: engine/backtest_form.py
# replays ~2,000 games per league and the paired bootstrap decides. The current verdict
# (see data/form_report.json):
#   NFL   recency helps   Brier 0.2197 -> 0.2177, P(better) 0.93   -> ON
#   NBA   recency hurts   Brier 0.2193 -> 0.2207, P(better) 0.12   -> OFF
#   NHL   recency hurts   Brier 0.2512 -> 0.2531, P(better) 0.05   -> OFF
# Flipping a flag is one line, but re-run the backtest first: the earlier 347-game sample
# said the opposite for NBA, which is exactly how noise gets shipped as an improvement.
RECENCY = {"NBA": False, "NFL": True, "NHL": False, "NCAAB": False, "NCAAF": False}


@dataclass
class TeamForm:
    team: str
    points_for: float      # decay-weighted
    points_against: float  # decay-weighted
    games: int             # games in the log
    weight: float          # sum of decayed weights
    last_date: date | None

    def rates(self):
        return self.points_for, self.points_against, self.games


def _parse(d: str) -> date:
    return datetime.strptime(d[:10], "%Y-%m-%d").date()


def season_key(d: date) -> int:
    """NBA/NHL/NFL seasons straddle the new year; a season is named by its start year."""
    return d.year if d.month >= 7 else d.year - 1


def load_games(data_dir: Path, league: str) -> list[dict]:
    """Read data/results_<league>.jsonl (written by engine/ingest/espn_results.py)."""
    path = Path(data_dir) / f"results_{league.lower()}.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    rows.sort(key=lambda r: (r.get("date_et", ""), str(r.get("game_id"))))
    return rows


class FormBook:
    """Point-in-time team form. Only games strictly before `as_of` are used."""

    def __init__(self, league: str, games: list[dict], as_of: date | str | None = None,
                 half_life: float | None = None):
        self.league = league
        self.half_life = half_life if half_life is not None else HALF_LIFE.get(league, 18.0)
        if isinstance(as_of, str):
            as_of = _parse(as_of)
        self.as_of = as_of
        if self.as_of is None and games:
            latest = max(_parse(g.get("date_et") or "1970-01-01") for g in games)
            self.as_of = latest + timedelta(days=1)   # include the most recent game
        self.season = season_key(self.as_of) if self.as_of else None
        self.teams: dict[str, TeamForm] = {}
        self._w_pf = 0.0        # weighted league points for (all teams, both sides)
        self._w_n = 0.0
        self.season_pf = 0.0    # unweighted league total, for the trend term
        self.season_n = 0
        for g in games:
            gd = _parse(g.get("date_et") or "")
            if self.as_of is not None and gd >= self.as_of:
                continue
            if self.season is not None and season_key(gd) != self.season:
                continue                              # last season never rates this one
            self._add(g, gd)

    # -- internals --
    def _blank(self, team: str) -> TeamForm:
        if team not in self.teams:
            self.teams[team] = TeamForm(team, 0.0, 0.0, 0, 0.0, None)
        return self.teams[team]

    def _add(self, g: dict, gd: date) -> None:
        w = 0.5 ** ((self.as_of - gd).days / self.half_life) if self.as_of else 1.0
        hs = float(g.get("home_score") or 0)
        as_ = float(g.get("away_score") or 0)
        if hs <= 0 and as_ <= 0:
            return
        for team, pf, pa in ((g["home"], hs, as_), (g["away"], as_, hs)):
            f = self._blank(team)
            f.points_for += pf * w
            f.points_against += pa * w
            f.games += 1
            f.weight += w
            if f.last_date is None or gd > f.last_date:
                f.last_date = gd
        self._w_pf += (hs + as_) * w
        self._w_n += 2 * w
        self.season_pf += hs + as_
        self.season_n += 2

    # -- public --
    def rates(self, team: str):
        """(points_for, points_against, games) or None when the sample is too thin."""
        f = self.teams.get(team)
        if not f or f.games < MIN_GAMES or f.weight <= 0:
            return None
        return f.points_for / f.weight, f.points_against / f.weight, f.games

    def league_avg(self) -> float | None:
        """Decay-weighted points per team. This is the shrink target, so it follows form."""
        if self._w_n <= 0:
            return None
        return self._w_pf / self._w_n

    def season_avg(self) -> float | None:
        if self.season_n <= 0:
            return None
        return self.season_pf / self.season_n

    def trend(self) -> float:
        """How much the league's scoring level has moved, recent minus season average.

        Capped: a couple of blowouts should not rewrite the totals model.
        """
        w, s = self.league_avg(), self.season_avg()
        if w is None or s is None:
            return 0.0
        cap = TREND_CAP.get(self.league, 2.0)
        return max(-cap, min(cap, w - s))

    def rest_gap(self, team: str) -> int | None:
        """Calendar days since the team's last completed game, as of `as_of`."""
        f = self.teams.get(team)
        if not f or f.last_date is None or self.as_of is None:
            return None
        return (self.as_of - f.last_date).days

    def rest_delta(self, team: str) -> float:
        """Points/goals to add for fatigue or freshness. 0.0 when the gap looks normal."""
        gap = self.rest_gap(team)
        if gap is None:
            return 0.0
        table = REST_TABLE.get(self.league) or {}
        lo = MIN_GAP.get(self.league, 1)
        if gap < lo:
            return table.get(lo, 0.0)
        for edge in sorted(table):
            if gap <= edge:
                return table[edge]
        return 0.0


def blend_rates(book: FormBook, team: str, fallback, shrink: float):
    """Decay-weighted rates if available, else the season-average fallback, shrunk to league."""
    league = book.league_avg()
    if league is None:
        league = fallback[2] if fallback else 0.0
    rates = book.rates(team) or fallback
    if not rates:
        return None, league
    pf, pa, _gp = rates

    def sh(x):
        return league + (1 - shrink) * (x - league)

    return (sh(pf), sh(pa)), league


def _window(rows: list[dict], team: str, n: int) -> list[dict]:
    mine = [g for g in rows if g.get("home") == team or g.get("away") == team]
    return mine[-n:]


def team_momentum(rows: list[dict], team: str, n: int = MOMENTUM_WINDOW):
    """(win% over the team's last n games, signed length of the current streak).

    A tie counts half a win and ends a streak. Returns None until five games exist,
    because three games of "form" is noise pretending to be a signal.
    """
    mine = [g for g in rows if g.get("home") == team or g.get("away") == team]
    if len(mine) < 5:
        return None
    window = mine[-n:]
    wins = 0.0
    for g in window:
        hs, as_ = float(g.get("home_score") or 0), float(g.get("away_score") or 0)
        mine_s, theirs = (hs, as_) if g.get("home") == team else (as_, hs)
        wins += 1.0 if mine_s > theirs else (0.5 if mine_s == theirs else 0.0)
    streak = 0.0
    for g in reversed(mine):
        hs, as_ = float(g.get("home_score") or 0), float(g.get("away_score") or 0)
        mine_s, theirs = (hs, as_) if g.get("home") == team else (as_, hs)
        res = 1.0 if mine_s > theirs else (-1.0 if mine_s < theirs else 0.0)
        if res == 0.0 or (streak and (streak > 0) != (res > 0)):
            break
        streak += res
    return wins / len(window), streak


def momentum_delta(league: str, data_dir: Path | None = None, home: str = "", away: str = "",
                   n: int = MOMENTUM_WINDOW) -> float:
    """Points to add to the home side from form alone (negative favours the away team).

    Zero for every league the backtest has not cleared, and zero until both teams have
    a usable window. The value is split half each way by the caller.
    """
    if not MOMENTUM.get(league) or not home or not away:
        return 0.0
    data_dir = Path(data_dir) if data_dir is not None else Path(__file__).resolve().parents[2] / "data"
    rows = load_games(data_dir, league.lower())
    if len(rows) < 20:
        return 0.0
    hm = team_momentum(rows, home, n)
    aw = team_momentum(rows, away, n)
    if not hm or not aw:
        return 0.0
    sigma = SIGMA.get(league, 13.0)
    delta = MOMENTUM_K * sigma * (hm[0] - aw[0])
    delta += STREAK_K * sigma * max(-6.0, min(6.0, hm[1] - aw[1]))
    cap = 0.5 * sigma
    return max(-cap, min(cap, delta))


def decayed_rates(league: str, data_dir: Path | None = None) -> tuple[dict, float | None]:
    """{team: (points_for, points_against)} decay-weighted over this season's games only.

    Returns ({}, None) when the log is missing or the league is not enabled, so callers can
    always apply the result without branching on availability.
    """
    if not RECENCY.get(league):
        return {}, None
    if data_dir is None:
        try:
            import config
            data_dir = config.DATA_DIR
        except ImportError:
            return {}, None
    games = load_games(data_dir, league)
    if not games:
        return {}, None
    book = FormBook(league, games)
    rates = {}
    for team in book.teams:
        r = book.rates(team)
        if r:
            rates[team] = (r[0], r[1])
    return rates, book.league_avg()
