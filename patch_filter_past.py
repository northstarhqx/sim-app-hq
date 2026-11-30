from pathlib import Path

path = Path("engine/ingest/espn_schedule.py")
text = path.read_text()

if "skipped_past" in text:
    print("Already patched.")
    raise SystemExit(0)

old_block = "    games = [g for g in (normalize(league, ev) for ev in raw.get(\"events\", [])) if g]"
new_block = '''    all_games = [g for g in (normalize(league, ev) for ev in raw.get("events", [])) if g]
    now_utc = datetime.now(timezone.utc)
    games = []
    skipped_past = 0
    for g in all_games:
        if g.get("status") == "post":
            skipped_past += 1
            continue
        try:
            st_dt = datetime.fromisoformat((g.get("start_time") or "").replace("Z", "+00:00"))
            if (now_utc - st_dt).total_seconds() > 4.5 * 3600:
                skipped_past += 1
                continue
        except Exception:
            pass
        games.append(g)'''

old_print = 'print(f"{league.upper()} slate for {date} (US Eastern date): {len(games)} game(s)")'
new_print = 'print(f"{league.upper()} slate for {date} (US Eastern date): {len(games)} upcoming/live game(s) (removed {skipped_past} past/final)")'

assert text.count(old_block) == 1, "Could not find games list in espn_schedule.py"
assert text.count(old_print) == 1, "Could not find print line in espn_schedule.py"

text = text.replace(old_block, new_block).replace(old_print, new_print)
path.write_text(text)
print("Patched engine/ingest/espn_schedule.py to exclude past/final matches.")
