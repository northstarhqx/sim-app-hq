"""Fetch kickoff-time weather for each game from Open-Meteo (free, no API key).
Saves data/weather_<league>.json

Usage:
    python engine/ingest/weather.py nfl
    python engine/ingest/weather.py nfl nhl nba
"""
import json
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FC_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_PATH = config.DATA_DIR / "geocode_cache.json"
INDOOR_DEFAULT = {"NBA": True, "NHL": True, "NCAAB": True}   # arenas are indoors
MAX_HOURS_FROM_KICKOFF = 3

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "ON": "Ontario", "MB": "Manitoba", "BC": "British Columbia", "AB": "Alberta", "QC": "Quebec",
}
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def condition_text(code):
    if code is None:
        return "Unknown"
    code = int(code)
    if code == 0:
        return "Clear"
    if code in (1, 2):
        return "Partly cloudy"
    if code == 3:
        return "Overcast"
    if code in (45, 48):
        return "Fog"
    if 51 <= code <= 57:
        return "Drizzle"
    if 61 <= code <= 67:
        return "Rain"
    if 71 <= code <= 77:
        return "Snow"
    if 80 <= code <= 82:
        return "Rain showers"
    if 85 <= code <= 86:
        return "Snow showers"
    if code >= 95:
        return "Thunderstorm"
    return "Cloudy"


def geocode(city, state, cache):
    key = f"{city}|{state}"
    if key in cache:
        return cache[key]
    resp = requests.get(GEO_URL, params={"name": city, "count": 10, "language": "en", "format": "json"},
                        timeout=20)
    resp.raise_for_status()
    results = resp.json().get("results") or []
    want = US_STATES.get(state)
    chosen, exact = None, False
    for r in results:
        if want and norm(r.get("admin1")) == norm(want):
            chosen, exact = r, True
            break
    if chosen is None and results:
        chosen = results[0]
    if chosen is None:
        return None
    out = {"lat": chosen["latitude"], "lon": chosen["longitude"], "state_match": exact,
           "matched": f"{chosen.get('name')}, {chosen.get('admin1')}, {chosen.get('country_code')}"}
    cache[key] = out
    return out


def forecast_at(lat, lon, kickoff):
    resp = requests.get(FC_URL, params={
        "latitude": lat, "longitude": lon,
        "hourly": ("temperature_2m,apparent_temperature,precipitation_probability,precipitation,"
                   "snowfall,weather_code,wind_speed_10m,wind_gusts_10m,wind_direction_10m"),
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "GMT", "past_days": 1, "forecast_days": 7,
    }, timeout=20)
    resp.raise_for_status()
    h = resp.json()["hourly"]
    times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in h["time"]]
    i = min(range(len(times)), key=lambda k: abs((times[k] - kickoff).total_seconds()))
    gap_hours = abs((times[i] - kickoff).total_seconds()) / 3600
    row = {k: (v[i] if k != "time" else v[i]) for k, v in h.items()}
    return row, gap_hours


def notes_for(roof, w):
    if roof == "indoor":
        return ["Indoor or retractable-roof venue (roof assumed closed): weather does not affect play. "
                "Shown for travel context only."]
    notes = []
    if roof == "unknown":
        notes.append("Roof status unknown: treated as outdoor.")
    wind, gust = w.get("wind_mph") or 0, w.get("gust_mph") or 0
    if 0.7 * wind + 0.3 * gust >= 14:
        notes.append(f"Breezy or gusty ({wind:.0f} mph, gusts {gust:.0f}): can hurt deep passing and kicking.")
    if w.get("temp_f") is not None and w["temp_f"] <= 32:
        notes.append(f"Freezing ({w['temp_f']:.0f} F): can affect ball handling and kicking.")
    if (w.get("precip_in") or 0) >= 0.03 or (w.get("snow_in") or 0) >= 0.05:
        notes.append("Rain or snow around kickoff: typically favors the run and raises turnover risk.")
    if not notes or (roof == "unknown" and len(notes) == 1):
        notes.append("Mild conditions: no meaningful weather penalty expected.")
    return notes


def weather_for_game(game, league, cache):
    venue = game["venue"]
    indoor = venue.get("indoor")
    if indoor is None:
        indoor = INDOOR_DEFAULT.get(league)
    roof = "indoor" if indoor is True else "outdoor" if indoor is False else "unknown"
    base = {"game_id": game["id"], "venue": venue.get("name"), "city": venue.get("city"),
            "state": venue.get("state"), "roof": roof, "indoor": indoor, "source": "Open-Meteo"}
    if not venue.get("city"):
        return {**base, "available": False, "notes": ["No city in schedule data."]}

    loc = geocode(venue["city"], venue.get("state"), cache)
    if not loc:
        return {**base, "available": False, "notes": [f"Could not find {venue['city']} in geocoder."]}

    kickoff = datetime.fromisoformat(game["start_time"].replace("Z", "+00:00"))
    row, gap = forecast_at(loc["lat"], loc["lon"], kickoff)
    if gap > MAX_HOURS_FROM_KICKOFF:
        return {**base, "available": False, "location_match": loc,
                "notes": ["Forecast data does not cover kickoff time."]}

    deg = row.get("wind_direction_10m")
    w = {
        "temp_f": row.get("temperature_2m"), "feels_like_f": row.get("apparent_temperature"),
        "wind_mph": row.get("wind_speed_10m"), "gust_mph": row.get("wind_gusts_10m"),
        "wind_dir_deg": deg, "wind_dir": COMPASS[int(deg / 22.5 + 0.5) % 16] if deg is not None else None,
        "precip_prob_pct": row.get("precipitation_probability"),
        "precip_in": row.get("precipitation"), "snow_in": row.get("snowfall"),
        "condition": condition_text(row.get("weather_code")),
    }
    return {**base, "available": True, "affects_model": roof != "indoor",
            "forecast_hour_utc": row["time"], "location_match": loc, **w,
            "notes": notes_for(roof, w),
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def f(v, nd=0):
    return f"{v:.{nd}f}" if isinstance(v, (int, float)) else "?"


def main():
    leagues = [a.upper() for a in sys.argv[1:]] or ["NFL"]
    bad = [x for x in leagues if x not in ("NFL", "NHL", "NBA", "NCAAB", "NCAAF")]
    if bad:
        print("Usage: python engine/ingest/weather.py <nfl|nhl|nba|ncaab|ncaaf> [more leagues]")
        sys.exit(1)

    cache = json.loads(CACHE_PATH.read_text()) if CACHE_PATH.exists() else {}
    for league in leagues:
        sched_path = config.DATA_DIR / f"schedule_{league.lower()}.json"
        if not sched_path.exists():
            print(f"No schedule file for {league}. Run the schedule script first.")
            continue
        games = json.loads(sched_path.read_text())["games"]
        out, approx = {}, []
        print(f"\n=== {league}: {len(games)} game(s) ===")
        print(f"{'MATCHUP':<12}{'CITY':<16}{'ROOF':<9}{'TEMP':>5}{'FEELS':>6}{'WIND/GUST':>11}"
              f"{'PRECIP':>8}  CONDITION")
        for g in games:
            t = g["teams"]
            label = f"{t['away']['abbr']} @ {t['home']['abbr']}"
            try:
                w = weather_for_game(g, league, cache)
            except Exception as e:
                w = {"game_id": g["id"], "available": False, "roof": "unknown",
                     "notes": [f"Weather fetch failed: {e}"]}
            out[g["id"]] = w
            if w.get("available"):
                if not w["location_match"].get("state_match"):
                    approx.append(f"{label} ({w['city']}) -> {w['location_match']['matched']}")
                wg = f"{f(w['wind_mph'])}/{f(w['gust_mph'])} {w['wind_dir'] or ''}"
                print(f"{label:<12}{(w['city'] or '?')[:15]:<16}{w['roof']:<9}{f(w['temp_f']):>5}"
                      f"{f(w['feels_like_f']):>6}{wg:>11}{f(w['precip_in'], 2):>8}  {w['condition']}")
            else:
                print(f"{label:<12}{(w.get('city') or '?')[:15]:<16}{w['roof']:<9}  NOT AVAILABLE: {w['notes'][0]}")
            time.sleep(0.15)
        for label, w in out.items():
            pass
        path = config.DATA_DIR / f"weather_{league.lower()}.json"
        path.write_text(json.dumps({"meta": {"league": league, "source": "Open-Meteo (free, no key)",
                                             "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                                    "games": out}, indent=2))
        if approx:
            print("\nApproximate location matches (state did not match exactly):")
            for a in approx:
                print("  ", a)
        outdoor = [w for w in out.values() if w.get("available") and w.get("affects_model")]
        for w in outdoor:
            print(f"\n{w['venue']}: " + " ".join(w["notes"]))
        print(f"\nSaved to: {path}")

    CACHE_PATH.write_text(json.dumps(cache, indent=1))


if __name__ == "__main__":
    main()
