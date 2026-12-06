"""Re-tune how far the model is trusted versus the market, using settled picks.

engine/picks.py blends the model's probability with the market's:

    blended = (1 - w) * model + w * market

`w` starts at a hand-set default (0.70 for the pro leagues, 0.85 for college,
where the model has no strength of schedule). This script fits `w` from the
picks that have actually settled: it tries every value from 0 to 1 and keeps
the one with the lowest Brier score against real outcomes.

So the site does not just keep score - it moves its own weighting toward
whatever has been forecasting better. With a small sample the default stands:
nothing is fitted until a league has MIN_SAMPLE settled picks, and the fitted
weight is clamped to a sane range so one lucky week cannot flip the model.

Usage:
    python engine/calibrate.py
    python engine/calibrate.py --report
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

RESULTS = "pick_results.jsonl"
OUT = "calibration.json"

MIN_SAMPLE = 40          # settled picks per league before anything is fitted
WEIGHT_MIN = 0.40        # never trust the model more than this
WEIGHT_MAX = 0.95        # ... or less than this
DEFAULT_WEIGHT = {"NCAAB": 0.85, "NCAAF": 0.85}
PRO_WEIGHT = 0.70


def data_dir() -> Path:
    import config                          # needs numpy
    return config.DATA_DIR


def read_results() -> list[dict]:
    path = data_dir() / RESULTS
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


def brier(rows, weight: float) -> float:
    total = 0.0
    for row in rows:
        model_p = float(row["model_prob"])
        market_p = float(row["market_prob"])
        blended = (1.0 - weight) * model_p + weight * market_p
        outcome = 1.0 if row["result"] == "won" else 0.0
        total += (blended - outcome) ** 2
    return total / len(rows)


def fit_league(rows: list[dict]) -> dict:
    """Grid-search the blend weight that minimises Brier on settled picks."""
    usable = [r for r in rows if r.get("result") in ("won", "lost") and r.get("model_prob") is not None]
    if len(usable) < MIN_SAMPLE:
        return {
            "source": "default",
            "market_weight": DEFAULT_WEIGHT.get(None, PRO_WEIGHT),
            "n": len(usable),
            "note": f"needs {MIN_SAMPLE} settled picks, has {len(usable)}",
        }

    best_w, best_b = WEIGHT_MIN, None
    w = WEIGHT_MIN
    while w <= WEIGHT_MAX + 1e-9:
        b = brier(usable, w)
        if best_b is None or b < best_b:
            best_w, best_b = round(w, 2), b
        w += 0.05

    b_model = brier(usable, 0.0)
    b_market = brier(usable, 1.0)
    return {
        "source": "fitted",
        "market_weight": best_w,
        "n": len(usable),
        "brier_blended": round(best_b, 4),
        "brier_model_only": round(b_model, 4),
        "brier_market_only": round(b_market, 4),
        "note": ("the market beat the model" if b_market < b_model
                 else "the model beat the market on this sample"),
    }


def main(quiet: bool = False) -> None:
    results = read_results()
    by_league: dict[str, list[dict]] = {}
    for row in results:
        if row.get("result") not in ("won", "lost"):
            continue                       # pushes carry no information
        by_league.setdefault(str(row.get("sport") or "—").upper(), []).append(row)

    leagues = {}
    for league, rows in sorted(by_league.items()):
        fitted = fit_league(rows)
        if fitted["source"] == "default":
            fitted["market_weight"] = DEFAULT_WEIGHT.get(league, PRO_WEIGHT)
        leagues[league] = fitted

    # leagues that have never produced a settled pick still get their default
    for league in ("NBA", "NHL", "NFL", "NCAAB", "NCAAF"):
        leagues.setdefault(league, {
            "source": "default",
            "market_weight": DEFAULT_WEIGHT.get(league, PRO_WEIGHT),
            "n": 0,
            "note": f"needs {MIN_SAMPLE} settled picks, has 0",
        })

    out = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "min_sample": MIN_SAMPLE,
        "weight_range": [WEIGHT_MIN, WEIGHT_MAX],
        "leagues": leagues,
    }
    data_dir().mkdir(exist_ok=True)
    (data_dir() / OUT).write_text(json.dumps(out, indent=2))

    if quiet:
        return
    print(f"Settled picks on file: {len(results)}")
    for league, block in leagues.items():
        w = block["market_weight"]
        tag = "fitted" if block["source"] == "fitted" else "default"
        print(f"  {league:<6} w={w:.2f} ({tag}, n={block['n']}) {block.get('note', '')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    parser.parse_args()
    main()
