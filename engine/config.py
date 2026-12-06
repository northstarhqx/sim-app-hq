"""Central settings for the simulation engine."""
from pathlib import Path
import hashlib

import numpy as np

# ---- Paths (relative to the project root, wherever it lives) ----
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# ---- Simulation size ----
# Set QUICK_TEST = True while developing; False for real runs.
QUICK_TEST = False
ITERATIONS_FULL = 50_000          # allowed range: 50,000 to 100,000
ITERATIONS_QUICK = 2_000

def iterations() -> int:
    return ITERATIONS_QUICK if QUICK_TEST else ITERATIONS_FULL

# ---- Sports ----
SPORTS = ["NFL", "NHL", "NBA", "NCAAB", "NCAAF"]

# ---- Random numbers: unique stream for every game ----
def rng_for_game(game_id: str, run_id: str) -> np.random.Generator:
    """
    Builds a random generator that is different for every game and every run.
    Same game_id + same run_id always reproduces the same results (useful
    for debugging); a new run_id gives fresh draws.
    """
    digest = hashlib.sha256(f"{game_id}|{run_id}".encode()).digest()
    seed = int.from_bytes(digest[:8], "big")
    return np.random.default_rng(np.random.SeedSequence(seed))
