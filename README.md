# Apex Sim — NFL, NHL & NBA Monte Carlo Simulation Engine

A zero-cost, full-stack Monte Carlo sports intelligence app covering **NFL, NHL, and NBA**:
- **50,000-100,000 trials per game** using vectorized `numpy` / `scipy` models with unique per-game seeds (`engine/config.py`).
- **Live public data ingestion** (no paid API keys): ESPN schedules, team ratings/stats, depth charts, rosters, injuries, and news; NHL API team/goalie/player stats; and Open-Meteo kickoff weather.
- **Weather-adjusted NFL modeling** (wind, rain, snow, cold penalties) and context-only indoor arena weather for NBA and NHL.
- **Correlated Player Prop simulations** across 50,000 trials per game.
- **Apple-inspired dark-mode UI** (`web/`) with matchup cards, percentile & histogram charts, starters & injury watch, props explorer, and news hub.

## Running Locally on macOS

1. Activate your Python environment:

       cd ~/sim-app
       source .venv/bin/activate

2. Refresh all data, simulations (50,000 trials), props, and `data/data.json`:

       python engine/run_update.py

   Useful options:
   - Fast test run (2,000 trials): `python engine/run_update.py --quick`
   - Maximum precision (100,000 trials): `python engine/run_update.py --iters 100000`
   - Re-simulate using saved files: `python engine/run_update.py --skip-ingest`
   - Specific leagues only: `python engine/run_update.py --leagues nba nfl`

3. Open the web app locally:

       python3 -m http.server 8000

   Then visit `http://localhost:8000/web/` in your browser.

## Free Live Hosting + Daily Auto-Updates (GitHub Pages)

1. Push this `sim-app` folder to a GitHub repository (`main` branch).
2. Go to **Settings -> Pages -> Deploy from a branch**, pick `main` and `/ (root)`, and click **Save**.
3. Go to **Settings -> Actions -> General -> Workflow permissions**, choose **Read and write permissions**, and save.
4. Your live site will be at `https://<your-username>.github.io/<repo-name>/web/`.
