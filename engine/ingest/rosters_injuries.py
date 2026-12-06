"""Fetch team rosters, depth-chart starters, and injury reports from ESPN
for all teams on the saved NBA / NHL / NFL schedules.
Saves data/rosters_<league>.json

Usage:
    python engine/ingest/rosters_injuries.py
    python engine/ingest/rosters_injuries.py nba nhl
"""
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import requests  # noqa: E402

LEAGUES = {
    "nba": ("basketball", "nba"),
    "nhl": ("hockey", "nhl"),
    "nfl": ("football", "nfl"),
    # College feeds expose rosters but no reliable injury statuses; the model
    # treats an empty status as "no adjustment" rather than guessing.
    "ncaab": ("basketball", "mens-college-basketball"),
    "ncaaf": ("football", "college-football"),
}
BASE = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}"
HEADERS = {"User-Agent": "sim-app/0.1"}


def get_json(url: str) -> dict:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()


def extract_athlete_id(athlete_obj: dict) -> str | None:
    if athlete_obj.get("id"):
        return str(athlete_obj["id"])
    for lnk in athlete_obj.get("links") or []:
        m = re.search(r"/id/(\d+)", lnk.get("href") or "")
        if m:
            return m.group(1)
    return None


def fetch_injuries(league: str) -> dict[str, dict]:
    """Return {team_espn_id: {athlete_key: injury_dict}}."""
    sport, lg = LEAGUES[league]
    data = get_json(BASE.format(sport=sport, league=lg) + "/injuries")
    by_team: dict[str, dict] = {}
    for team_block in data.get("injuries") or []:
        tid = str(team_block.get("id") or "")
        tmap: dict[str, dict] = {}
        for inj in team_block.get("injuries") or []:
            ath = inj.get("athlete") or {}
            aid = extract_athlete_id(ath)
            name = (ath.get("displayName") or "").strip()
            status = (inj.get("status") or "").strip() or "Questionable"
            entry = {
                "status": "Healthy" if status.lower() == "active" else status,
                "raw_status": status,
                "note": (inj.get("shortComment") or inj.get("longComment") or "").strip() or None,
                "updated": inj.get("date"),
                "name": name,
                "pos": (ath.get("position") or {}).get("abbreviation"),
            }
            if aid:
                tmap[f"id:{aid}"] = entry
            if name:
                tmap[f"name:{name.lower()}"] = entry
        if tid:
            by_team[tid] = tmap
    return by_team


def parse_roster(raw: dict) -> list[dict]:
    athletes_raw = raw.get("athletes") or []
    flat = []
    for item in athletes_raw:
        if "items" in item:
            for sub in item.get("items") or []:
                flat.append(sub)
        else:
            flat.append(item)

    players = []
    for a in flat:
        aid = str(a.get("id") or "")
        name = (a.get("displayName") or a.get("fullName") or "").strip()
        if not name:
            continue
        pos = (a.get("position") or {}).get("abbreviation") or "?"
        hs = a.get("headshot")
        headshot = hs.get("href") if isinstance(hs, dict) else (hs if isinstance(hs, str) else None)
        inj_list = a.get("injuries") or []
        inline_inj = inj_list[0] if inj_list else None
        players.append({
            "espn_id": aid or None,
            "name": name,
            "short_name": a.get("shortName") or name,
            "jersey": str(a.get("jersey")) if a.get("jersey") not in (None, "") else None,
            "pos": pos,
            "headshot": headshot,
            "starter": False,
            "depth_slot": None,
            "depth_rank": None,
            "pp_unit": None,
            "status": (inline_inj.get("status") if inline_inj else None) or "Healthy",
            "note": (inline_inj.get("shortComment") if inline_inj else None),
        })
    return players


def parse_depthchart(league: str, raw: dict) -> tuple[dict[str, dict], dict[str, str]]:
    """Return ({athlete_key: {slot, rank, starter}}, {athlete_key: pp_unit})."""
    depth: dict[str, dict] = {}
    pp_units: dict[str, str] = {}
    groups = raw.get("depthchart") or []

    for grp in groups:
        gname = (grp.get("name") or "").lower()
        if league == "nhl" and "power play" in gname:
            for pval in (grp.get("positions") or {}).values():
                for idx, a in enumerate(pval.get("athletes") or []):
                    rank = a.get("rank") or (idx + 1)
                    if rank <= 2:
                        aid = str(a.get("id") or "")
                        nm = (a.get("displayName") or "").strip().lower()
                        unit = f"PP{rank}"
                        if aid:
                            pp_units[f"id:{aid}"] = unit
                        if nm:
                            pp_units[f"name:{nm}"] = unit
            continue

        if league == "nhl" and "penalty kill" in gname:
            continue
        if league == "nba" and "depth" not in gname and len(groups) > 1:
            continue

        for slot_key, pval in (grp.get("positions") or {}).items():
            ath_list = pval.get("athletes") or []
            slot_label = (pval.get("position") or {}).get("abbreviation") or slot_key.upper()
            if league == "nfl":
                slot_label = slot_key.upper()
            for idx, a in enumerate(ath_list):
                rank = int(a.get("rank") or (idx + 1))
                is_starter = (idx == 0) or (league == "nhl" and rank == 1)
                if idx < 2 or rank <= 2:
                    aid = str(a.get("id") or "")
                    nm = (a.get("displayName") or "").strip().lower()
                    info = {"slot": slot_label, "rank": rank, "starter": is_starter}
                    for key in ([f"id:{aid}"] if aid else []) + ([f"name:{nm}"] if nm else []):
                        prev = depth.get(key)
                        if prev is None or (is_starter and not prev["starter"]) or rank < prev["rank"]:
                            depth[key] = info
    return depth, pp_units


def build_team_roster(league: str, tid: str, abbr: str, team_name: str, inj_map: dict) -> dict:
    sport, lg = LEAGUES[league]
    base_team = BASE.format(sport=sport, league=lg) + f"/teams/{tid}"
    roster_raw = get_json(base_team + "/roster")
    players = parse_roster(roster_raw)

    try:
        dc_raw = get_json(base_team + "/depthcharts")
        depth, pp_units = parse_depthchart(league, dc_raw)
    except Exception:
        depth, pp_units = {}, {}

    seen_keys = set()
    for p in players:
        id_k = f"id:{p['espn_id']}" if p.get("espn_id") else None
        nm_k = f"name:{p['name'].lower()}"
        if id_k:
            seen_keys.add(id_k)
        seen_keys.add(nm_k)

        st_info = (depth.get(id_k) if id_k else None) or depth.get(nm_k)
        if st_info:
            p["starter"] = st_info["starter"]
            p["depth_slot"] = st_info["slot"]
            p["depth_rank"] = st_info["rank"]

        pp = (pp_units.get(id_k) if id_k else None) or pp_units.get(nm_k)
        if pp:
            p["pp_unit"] = pp

        inj = (inj_map.get(id_k) if id_k else None) or inj_map.get(nm_k)
        if inj:
            p["status"] = inj["status"]
            if inj.get("note"):
                p["note"] = inj["note"]
        elif p["status"].lower() == "active":
            p["status"] = "Healthy"

    added_names = set()
    for k, inj in inj_map.items():
        if k in seen_keys:
            continue
        nm = (inj.get("name") or "").strip()
        if not nm or nm.lower() in added_names or f"name:{nm.lower()}" in seen_keys:
            continue
        added_names.add(nm.lower())
        aid = k.split(":", 1)[1] if k.startswith("id:") else None
        players.append({
            "espn_id": aid,
            "name": nm,
            "short_name": nm,
            "jersey": None,
            "pos": inj.get("pos") or "?",
            "headshot": None,
            "starter": False,
            "depth_slot": None,
            "depth_rank": None,
            "pp_unit": None,
            "status": inj["status"],
            "note": inj.get("note"),
        })

    players.sort(key=lambda x: (
        0 if x["starter"] else 1,
        0 if x["status"] != "Healthy" else 1,
        x["name"],
    ))

    starters_list = [p for p in players if p["starter"]]
    injured_list = [p for p in players if p["status"] != "Healthy"]
    return {
        "espn_id": tid,
        "abbr": abbr,
        "name": team_name,
        "counts": {
            "total": len(players),
            "starters": len(starters_list),
            "injured_or_flagged": len(injured_list),
        },
        "players": players,
    }


def main() -> None:
    leagues = [a.lower() for a in sys.argv[1:]] or ["nba", "nhl", "nfl"]
    bad = [x for x in leagues if x not in LEAGUES]
    if bad:
        print("Usage: python engine/ingest/rosters_injuries.py [nba] [nhl] [nfl]")
        sys.exit(1)

    for lg in leagues:
        sched_path = config.DATA_DIR / f"schedule_{lg}.json"
        if not sched_path.exists():
            print(f"{lg.upper()}: no schedule file found; skipping.")
            continue
        games = json.loads(sched_path.read_text()).get("games") or []
        teams_needed: dict[str, dict] = {}
        for g in games:
            for side in ("away", "home"):
                t = (g.get("teams") or {}).get(side) or {}
                tid = str(t.get("espn_id") or "").strip()
                abbr = (t.get("abbr") or "").strip()
                if tid and abbr and abbr not in teams_needed:
                    teams_needed[abbr] = {"espn_id": tid, "abbr": abbr, "name": t.get("name") or abbr}

        try:
            inj_by_team = fetch_injuries(lg)
        except Exception as e:
            print(f"{lg.upper()}: league injuries fetch failed ({e}); continuing with roster data.")
            inj_by_team = {}

        teams_out = {}
        failed = []
        for abbr in sorted(teams_needed):
            info = teams_needed[abbr]
            try:
                teams_out[abbr] = build_team_roster(
                    lg, info["espn_id"], abbr, info["name"], inj_by_team.get(info["espn_id"], {})
                )
            except Exception as e:
                failed.append(f"{abbr} ({e})")
            time.sleep(0.1)

        out = {
            "meta": {
                "league": lg.upper(),
                "source": "ESPN public roster, depthchart & injuries feeds",
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "teams": len(teams_out),
            },
            "teams": teams_out,
        }
        path = config.DATA_DIR / f"rosters_{lg}.json"
        path.write_text(json.dumps(out, indent=2))

        total_p = sum(t["counts"]["total"] for t in teams_out.values())
        total_st = sum(t["counts"]["starters"] for t in teams_out.values())
        total_inj = sum(t["counts"]["injured_or_flagged"] for t in teams_out.values())
        print(f"\n=== {lg.upper()}: {len(teams_out)} teams | {total_p} players | {total_st} starters | {total_inj} flagged injuries ===")
        sample_inj = []
        for abbr, t in teams_out.items():
            for p in t["players"]:
                if p["status"] != "Healthy":
                    st_tag = " [STARTER]" if p["starter"] else ""
                    sample_inj.append(f"  {abbr:<4} {p['name']} ({p['pos']}){st_tag}: {p['status']}")
        for line in sample_inj[:5]:
            print(line)
        if failed:
            print("  Failed teams:", ", ".join(failed))
        print(f"Saved to: {path}")


if __name__ == "__main__":
    main()
