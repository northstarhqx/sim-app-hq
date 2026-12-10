# Stage 24 — the eye is gone

The top bar is now the word alone. No mark, no blink animation, no glow behind it — `amphibian`
in the same white bold face as the rest of the page, with the league trigger sitting right after it.

## The icon set

The eye was also the favicon, both PWA icons, the Apple touch icon and `og.png`. All five are
replaced with a single mark: a violet tile and a geometric lowercase `a`.

* **Tile** `#8f88f7 → #5b53dd` vertical, with a top sheen — same idea as the frosted cards, one
  step brighter so it survives a tab strip at 16px.
* **Glyph** a drawn monogram, not type: a bowl circle plus a right stem, 10.2% stroke, rounded caps.
  It stays legible at 16px and still reads at 512.
* **Favicon** is the same shape inline as a data URI — no extra request, no cache-busting file.
  Rounded 23% because tabs don't mask; the PNG icons are full-bleed squares because iOS and
  Android both mask them, and the artwork stays inside the 80% maskable safe circle.
* **`og.png`** is rebuilt at 1200×630: mark, wordmark, one line of copy, the five leagues and the
  settle time. No counts in it, so it never goes stale.

`theme-color` and the manifest's `theme_color` / `background_color` move from `#05050a` to
`#26262c` to match the graphite page, so the browser chrome and the installed app frame stop
showing a black band.

## What is untouched

Structure, ids and behaviour are identical: `league-trigger`, `count-*`, `search-input`,
`content-root`, the drawer, the strip on the card face. The only markup change is the removal of the
`brand-mark` span. The old `.eye-*` rules are hidden by the appended block rather than deleted from
the base sheet, so nothing that still references them can break.

## Install

```bash
cd ~/sim-app
tar -xzf ~/Downloads/stage24-sim.tar.gz
bash stage24/install-stage24.sh
```

Six files copied (all backed up to `.stage24-backup/<stamp>/`) plus a 3-line CSS append, then 15
checks: no `eye` and no `brand-mark` left in the markup, the dropdown and every count still present,
the new favicon and theme colour in place, and each PNG confirmed at its exact pixel size with
`file`. Re-running appends nothing.

Verified on a replica of the repo at stage 23: all checks pass, page renders with zero errors, the
mark is absent from the DOM and the menu still opens.

**No workflow run needed.** This is markup, CSS and images — push it and Pages redeploys on its own.
