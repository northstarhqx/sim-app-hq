import sys
import time

print("Python version:", sys.version.split()[0])

try:
    import numpy as np
    import scipy
    import requests
    print("numpy:", np.__version__)
    print("scipy:", scipy.__version__)
    print("requests:", requests.__version__)
except ImportError as e:
    print("MISSING PACKAGE:", e)
    sys.exit(1)

# Speed test: 100,000 simulated games' worth of random draws
rng = np.random.default_rng()
start = time.time()
home = rng.poisson(3.1, 100_000)
away = rng.poisson(2.8, 100_000)
elapsed = time.time() - start
print(f"Simulated 100,000 trials in {elapsed:.4f} seconds")
print(f"Home win share (toy example): {(home > away).mean():.3f}")

# Internet check (needed for free data sources later)
try:
    r = requests.get("https://api.open-meteo.com/v1/forecast?latitude=38.9&longitude=22.4&current=temperature_2m", timeout=10)
    print("Internet / Open-Meteo weather API: OK (status", r.status_code, ")")
except Exception as e:
    print("Internet check FAILED:", e)

print("All checks finished.")
