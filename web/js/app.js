(() => {
  "use strict";

  const state = {
    data: null,
    view: "all",          // all | NBA | NHL | NFL | picks | props | news
    search: "",
    activeGameId: null,
    drawerTab: "sim",     // sim | lineups | weather | props | news
    drawerPropsTeam: "ALL",
    propsSport: "ALL",
    propsStat: "ALL",
    propsStartersOnly: false,
    propsSort: "flip",    // flip | mean | name
    propsLimit: 36,
    newsSport: "ALL",
    newsMatchedOnly: false,
    picksGrade: "ALL",    // ALL | PLAY | LEAN | WATCH
    picksSport: "ALL",
    picksCardOnly: true,
  };

  const els = {
    navPills: document.querySelectorAll(".nav-pill"),
    brand: document.querySelector(".brand"),
    search: document.getElementById("search-input"),
    statusCard: document.getElementById("status-card"),
    statusMsg: document.getElementById("status-message"),
    statusTrials: document.getElementById("status-trials"),
    statusUpdated: document.getElementById("status-updated"),
    telemetryStats: document.getElementById("telemetry-stats"),
    tickerTrack: document.getElementById("ticker-track"),
    subToolbar: document.getElementById("sub-toolbar"),
    content: document.getElementById("content-root"),
    backdrop: document.getElementById("drawer-backdrop"),
    drawer: document.getElementById("detail-drawer"),
    drawerClose: document.getElementById("drawer-close"),
    drawerSport: document.getElementById("drawer-sport-badge"),
    drawerTime: document.getElementById("drawer-meta-time"),
    drawerScoreboard: document.getElementById("drawer-scoreboard"),
    drawerTabs: document.querySelectorAll(".drawer-tab"),
    drawerBody: document.getElementById("drawer-body"),
  };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    try {
      const u = new URL(String(url));
      return (u.protocol === "https:" || u.protocol === "http:") ? u.href : "#";
    } catch {
      return "#";
    }
  }

  function fmtPct(p, digits = 1) {
    if (typeof p !== "number" || Number.isNaN(p)) return "--";
    return `${(p * 100).toFixed(digits)}%`;
  }

  function fmtNum(n, digits = 1) {
    if (typeof n !== "number" || Number.isNaN(n)) return "--";
    return n.toFixed(digits);
  }

  function fmtTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    try {
      return d.toLocaleString("en-GB", {
        timeZone: "Europe/Athens",
        month: "short", day: "numeric",
        hour: "2-digit", minute: "2-digit", hour12: false,
      }).replace(",", " ·") + " ATH";
    } catch {
      return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    }
  }

  function labelize(key) {
    const map = {
      close_within_5: "Close (within 5 pts)",
      blowout_12_plus: "Blowout (12+ pts)",
      blowout_15_plus: "Blowout (15+ pts)",
      one_goal_game: "1-Goal Game",
      two_plus_goal_win: "2+ Goal Margin",
      three_plus_goal_win: "3+ Goal Margin",
      one_score_within_8: "One-Score (<= 8 pts)",
      multi_score_9_plus: "Multi-Score (9+ pts)",
      blowout_14_plus: "Blowout (14+ pts)",
      blowout_17_plus: "Blowout (17+ pts)",
      overtime: "Overtime",
    };
    return map[key] || key.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
  }

  function statusBadgeClass(status) {
    const s = (status || "Healthy").toLowerCase();
    if (s === "healthy" || s === "active") return "status-healthy";
    if (s.includes("out") || s.includes("reserve") || s.includes("suspend")) return "status-out";
    return "status-q";
  }

  function teamLogoHtml(team, cls = "team-logo") {
    if (team && team.logo) {
      return `<img class="${cls}" src="${esc(team.logo)}" alt="${esc(team.abbr || "")}" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='grid';" /><div class="team-logo-fallback" style="display:none">${esc(team.abbr || "?")}</div>`;
    }
    return `<div class="team-logo-fallback">${esc((team && team.abbr) || "?")}</div>`;
  }

  async function loadBundle() {
    const candidates = ["../data/data.json", "data/data.json", "/data/data.json"];
    let lastErr = null;
    for (const url of candidates) {
      try {
        const res = await fetch(url, { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        state.bundleUrl = url;   // remembered so the 90s refresh re-reads the same path
        return await res.json();
      } catch (err) {
        lastErr = err;
      }
    }
    throw lastErr || new Error("Could not load data.json");
  }

  function updateCountsAndTelemetry() {
    const meta = state.data.meta || {};
    const counts = meta.counts || {};
    const bySport = counts.by_sport || {};
    document.getElementById("count-all").textContent = counts.total_games ?? state.data.games.length;
    document.getElementById("count-nba").textContent = bySport.NBA ?? 0;
    document.getElementById("count-nhl").textContent = bySport.NHL ?? 0;
    document.getElementById("count-nfl").textContent = bySport.NFL ?? 0;
    const ncaabCount = document.getElementById("count-ncaab");
    if (ncaabCount) ncaabCount.textContent = bySport.NCAAB ?? 0;
    const ncaafCount = document.getElementById("count-ncaaf");
    if (ncaafCount) ncaafCount.textContent = bySport.NCAAF ?? 0;
    const picksCount = document.getElementById("count-picks");
    if (picksCount) picksCount.textContent = counts.picks_on_card ?? 0;
    document.getElementById("count-props").textContent = (counts.props ?? 0).toLocaleString();
    document.getElementById("count-news").textContent = counts.news ?? (state.data.news || []).length;

    const leagueVals = Object.values(meta.leagues || {});
    const iters = leagueVals.length ? (leagueVals[0].iterations || 50000) : 50000;
    els.statusTrials.textContent = `${counts.total_games || 0} Games · ${Number(iters).toLocaleString()} Trials / Game`;
    els.statusUpdated.textContent = `Updated ${fmtTime(meta.generated_at)}`;

    els.telemetryStats.innerHTML = [
      `<span class="telemetry-pill">${counts.weather_attached || 0} Weather Forecasts</span>`,
      `<span class="telemetry-pill">${(counts.players || 0).toLocaleString()} Roster Players</span>`,
      `<span class="telemetry-pill">${(counts.props || 0).toLocaleString()} Simulated Props</span>`,
      `<span class="telemetry-pill">${counts.news || 0} News Stories</span>`,
    ].join("");
  }

  function wxSummaryPill(g) {
    const w = g.weather || {};
    if (!w.available || typeof w.temp_f !== "number") {
      return `<span class="wx-pill">${w.indoor ? "Indoor" : "Weather N/A"}</span>`;
    }
    const applied = w.model_adjustment && w.model_adjustment.applied;
    const tag = w.indoor ? "Indoor" : `${Math.round(w.wind_mph || 0)} mph`;
    const cls = applied ? "wx-pill applied" : "wx-pill";
    const mult = applied ? ` · x${Number(w.model_adjustment.scoring_multiplier).toFixed(2)}` : "";
    return `<span class="${cls}">${Math.round(w.temp_f)}°F · ${esc(tag)}${mult}</span>`;
  }

  function renderGameCard(g, index) {
    const sim = g.simulation || {};
    const away = g.teams.away;
    const home = g.teams.home;
    const wpA = sim.win_prob?.away ?? 0.5;
    const wpH = sim.win_prob?.home ?? 0.5;
    const dec = g.sport === "NHL" ? 2 : 1;
    const scA = fmtNum(sim.score_mean?.away, dec);
    const scH = fmtNum(sim.score_mean?.home, dec);
    const total = fmtNum(sim.total_mean, dec);
    const margin = sim.margin_mean ?? 0;
    const favLabel = margin >= 0 ? `${home.abbr} -${Math.abs(margin).toFixed(1)}` : `${away.abbr} -${Math.abs(margin).toFixed(1)}`;
    const otPct = fmtPct(sim.overtime_prob, 1);
    const propsCount = (g.props || []).length;
    const newsCount = (g.news_ids || []).length;
    const stateTag = g.status === "in" ? " · LIVE" : g.status === "post" ? " · FINAL" : "";

    return `
      <article class="game-card" data-sport="${esc(g.sport)}" data-game-id="${esc(g.id)}" style="animation-delay:${Math.min(index, 12) * 28}ms" tabindex="0" aria-label="${esc(away.name)} at ${esc(home.name)}">
        <div class="gc-top">
          <span class="sport-badge" data-sport="${esc(g.sport)}">${esc(g.sport)}</span>
          <span class="gc-time">${esc(fmtTime(g.start_time))}${esc(stateTag)}</span>
          <span class="gc-dot">·</span>
          <span class="gc-venue">${esc(g.venue?.name || "")}</span>
          <span class="gc-spacer"></span>
          ${wxSummaryPill(g)}
        </div>

        <div class="gc-teams">
          <div class="gc-team">
            ${teamLogoHtml(away, "team-logo")}
            <div class="gc-id"><b>${esc(away.name)}</b><span>${esc(away.record || "—")} · AWAY</span></div>
            <div class="gc-score">${scA}</div>
          </div>
          <div class="gc-team">
            ${teamLogoHtml(home, "team-logo")}
            <div class="gc-id"><b>${esc(home.name)}</b><span>${esc(home.record || "—")} · HOME</span></div>
            <div class="gc-score">${scH}</div>
          </div>
        </div>

        <div class="gc-split" aria-label="Win probability split"><i style="width:${(wpA * 100).toFixed(1)}%"></i></div>
        <div class="gc-pcts">
          <span>${fmtPct(wpA, 0)}</span>
          <span class="dim">win probability</span>
          <span>${fmtPct(wpH, 0)}</span>
        </div>

        <div class="gc-foot">
          <div class="gc-chips">
          <span class="chip chip-model" title="Model projection: mean total from the simulation">MODEL ${total}</span>
          <span class="chip" title="Model margin">${esc(favLabel)}</span>
          <span class="chip" title="Probability the game needs overtime">OT ${otPct}</span>
          ${propsCount ? `<span class="chip">${propsCount} props</span>` : ""}
          ${g.pick && g.pick.on_card ? `<span class="chip chip-pick ${esc(String(g.pick.best.grade || "").toLowerCase())}" title="Model vs posted line">${esc(g.pick.best.label)} · ${esc(g.pick.best.grade)}</span>` : ""}
          ${g.market ? `<span class="chip chip-line" title="Line as posted in the ESPN feed">${esc(g.market.details || "line")}${g.market.total != null ? ` · ${Number(g.market.total).toFixed(1)}` : ""}</span>` : ""}
          </div>
          <span class="card-cta">Open model →</span>
        </div>
      </article>
    `;
  }

  function matchesSearch(g, q) {
    if (!q) return true;
    const hay = [
      g.sport,
      g.venue?.name,
      g.venue?.city,
      g.teams?.away?.name,
      g.teams?.away?.abbr,
      g.teams?.home?.name,
      g.teams?.home?.abbr,
      ...(g.props || []).slice(0, 30).map(p => p.player),
    ].join(" ").toLowerCase();
    return hay.includes(q);
  }

  function renderGamesView() {
    els.subToolbar.classList.add("hidden");
    const q = state.search.trim().toLowerCase();
    const sportsOrder = state.view === "all" ? LEAGUE_ORDER : [state.view];
    const htmlParts = [];

    for (const sp of sportsOrder) {
      const list = (state.data.games || []).filter(g => g.sport === sp && matchesSearch(g, q));
      if (!list.length) continue;
      htmlParts.push(`
        <section class="section-block" data-league="${sp}">
          <div class="league-head">
            <span class="league-bar"></span>
            <h2 class="league-title">${sp} <em>matchups</em></h2>
            <span class="league-count">${list.length} game${list.length === 1 ? "" : "s"}</span>
            <span style="flex:1;height:1px;background:linear-gradient(90deg,var(--line-2),transparent);"></span>
          </div>
          <div class="games-grid">
            ${list.map((g, idx) => renderGameCard(g, idx)).join("")}
          </div>
        </section>
      `);
    }

    if (!htmlParts.length) {
      const league = state.view !== "all" ? state.view : null;
      const onSlate = (state.data.meta?.counts?.by_sport?.[league] ?? 0);
      if (league && !onSlate) {
        const why = {
          NCAAF: "College football plays on Saturdays (plus bowls). This board fills on the morning of a game day.",
          NCAAB: "College basketball has no games on this slate — the board fills on game days.",
          NFL: "No NFL games on this slate. Most weeks they are Sunday, Monday and Thursday.",
          NBA: "No NBA games scheduled for this slate.",
          NHL: "No NHL games scheduled for this slate.",
        }[league] || "No games scheduled for this slate.";
        els.content.innerHTML = `
          <div class="status-card empty-league">
            <p><b>No ${esc(league)} games right now.</b></p>
            <p>${esc(why)}</p>
            <p class="dim">The next scheduled slate is picked up automatically by the daily build — nothing to do on your side.</p>
          </div>`;
        return;
      }
      els.content.innerHTML = `<div class="status-card"><p>No matchups match that search. Try a team, a player or a venue.</p></div>`;
      return;
    }
    els.content.innerHTML = htmlParts.join("");
  }

  function allPropsList() {
    const out = [];
    for (const g of state.data.games || []) {
      const label = `${g.teams.away.abbr} @ ${g.teams.home.abbr}`;
      for (const p of g.props || []) {
        out.push({ ...p, sport: g.sport, game_id: g.id, matchup: label });
      }
    }
    return out;
  }


  function nearestLine(p) {
    const ls = p.lines || [];
    if (!ls.length) return null;
    return ls.reduce((a, b) =>
      Math.abs((b.over_prob ?? 0.5) - 0.5) < Math.abs((a.over_prob ?? 0.5) - 0.5) ? b : a);
  }

  function flipDistance(p) {
    const l = nearestLine(p);
    return l ? Math.abs((l.over_prob ?? 0.5) - 0.5) : 1;
  }

  function groupByPlayer(list) {
    const map = new Map();
    for (const p of list) {
      const key = `${p.player}|${p.team}|${p.game_id}`;
      let grp = map.get(key);
      if (!grp) {
        grp = {
          player: p.player, team: p.team, pos: p.pos, sport: p.sport,
          matchup: p.matchup, game_id: p.game_id, starter: false, status: "Healthy",
          markets: [],
        };
        map.set(key, grp);
      }
      if (p.starter) grp.starter = true;
      if (p.status && p.status !== "Healthy") grp.status = p.status;
      grp.markets.push(p);
    }
    for (const grp of map.values()) {
      grp.markets.sort((a, b) => flipDistance(a) - flipDistance(b));
      grp.flip = flipDistance(grp.markets[0]);
      grp.mean = Math.max(0, ...grp.markets.map(m => m.mean || 0));
    }
    return Array.from(map.values());
  }

  function propBar(p, line) {
    const lo = p.p10 ?? 0, hi = p.p90 ?? 1;
    const span = Math.max(1e-6, hi - lo);
    const pos = line ? Math.max(0, Math.min(1, (line.line - lo) / span)) : 0.5;
    return `<div class="pm-bar" aria-hidden="true">
        <i class="pm-fill" style="width:${(pos * 100).toFixed(1)}%"></i>
        <i class="pm-tick" style="left:${(pos * 100).toFixed(1)}%"></i>
      </div>`;
  }

  function renderPlayerCard(grp, showMatchup = true) {
    const stCls = statusBadgeClass(grp.status);
    const CAP = 4;
    const rows = grp.markets.map((p, mi) => {
      const line = nearestLine(p);
      const dist = line ? Math.abs((line.over_prob ?? 0.5) - 0.5) : 1;
      const heat = dist <= 0.05 ? "split" : dist <= 0.11 ? "lean" : "";
      const pills = (p.lines || []).map(x => {
        const isNear = line && x.line === line.line;
        const hot = (x.over_prob || 0) >= 0.55 ? "hot" : "";
        return `<span class="line-pill ${isNear ? "near" : ""}">Over ${x.line} <b class="${hot}">${fmtPct(x.over_prob, 1)}</b></span>`;
      }).join("");
      return `
        <div class="pm-row ${mi >= CAP ? "extra" : ""}">
          <div class="pm-top">
            <span class="pm-label">${esc(p.label)}</span>
            <span class="pm-mean">${fmtNum(p.mean, 2)}</span>
          </div>
          ${propBar(p, line)}
          <div class="pm-meta">
            <span class="pm-line ${heat}">${line ? `Over ${line.line} · <b>${fmtPct(line.over_prob, 1)}</b>` : "—"}</span>
            <span class="pm-range">P10 ${p.p10 ?? "—"} – P90 ${p.p90 ?? "—"}</span>
          </div>
          <div class="prop-lines">${pills}</div>
        </div>`;
    }).join("");

    return `
      <article class="prop-card">
        <div class="prop-head">
          <div>
            <div class="prop-player">${esc(grp.player)} <span class="pm-team">· ${esc(grp.team)} ${esc(grp.pos)}</span></div>
            <div class="prop-stat">${grp.markets.length} market${grp.markets.length === 1 ? "" : "s"}${showMatchup && grp.matchup ? ` · ${esc(grp.sport)} (${esc(grp.matchup)})` : ""}</div>
          </div>
          <div class="player-badges">
            ${grp.starter ? `<span class="starter-badge">STARTER</span>` : ""}
            ${grp.status && grp.status !== "Healthy" ? `<span class="status-badge ${stCls}">${esc(grp.status)}</span>` : ""}
          </div>
        </div>
        <div class="pm-list">${rows}</div>
        ${grp.markets.length > CAP
          ? `<button class="pm-more" data-unfold="1" data-more="${grp.markets.length - CAP}" type="button">+${grp.markets.length - CAP} more market${grp.markets.length - CAP === 1 ? "" : "s"}</button>`
          : ""}
      </article>`;
  }

  function renderPropCard(p, showMatchup = true) {
    const nearL = nearestLine(p);
    const lines = (p.lines || []).map(l => {
      const hot = (l.over_prob || 0) >= 0.55 ? "hot" : "";
      const isNear = nearL && l.line === nearL.line;
      return `
        <div class="line-pill ${isNear ? "near" : ""}">
          <span>Over ${l.line}</span>
          <span class="over-prob ${hot}">${fmtPct(l.over_prob, 1)}</span>
        </div>
      `;
    }).join("");
    const stCls = statusBadgeClass(p.status);
    return `
      <article class="prop-card">
        <div class="prop-head">
          <div>
            <div class="prop-player">${esc(p.player)} <span style="color:var(--text-muted);font-weight:500;">· ${esc(p.team)} ${esc(p.pos)}</span></div>
            <div class="prop-stat">${esc(p.label)}${showMatchup && p.matchup ? ` · ${esc(p.sport)} (${esc(p.matchup)})` : ""}</div>
          </div>
          <div class="player-badges">
            ${p.starter ? `<span class="starter-badge">STARTER</span>` : ""}
            ${p.status && p.status !== "Healthy" ? `<span class="status-badge ${stCls}">${esc(p.status)}</span>` : ""}
          </div>
        </div>
        <div class="prop-nums">
          <div>
            <span class="prop-mean">${fmtNum(p.mean, 2)}</span>
            <span style="font-size:11.5px;color:var(--text-muted);margin-left:5px;">proj mean (med ${fmtNum(p.median, 1)})</span>
          </div>
          <span class="prop-range">P10 ${p.p10} – P90 ${p.p90}</span>
        </div>
        <div class="prop-lines">${lines}</div>
      </article>
    `;
  }


  // ── Prop record ────────────────────────────────────────────────────────
  function renderPropRecord() {
    const rec = state.data.prop_record || {};
    const graded = rec.graded || 0;
    if (!graded) {
      const live = rec.pending_live || 0;
      const pre = rec.pending_not_started || 0;
      const liveGames = rec.pending_games_live || 0;
      const preGames = rec.pending_games_not_started || 0;
      const waiting = live
        ? `<b>${live.toLocaleString()}</b> line(s) on <b>${liveGames}</b> game(s) in progress`
          + (pre ? ` and <b>${pre.toLocaleString()}</b> on <b>${preGames}</b> not started.` : ".")
        : (pre ? `<b>${pre.toLocaleString()}</b> line(s) on <b>${preGames}</b> game(s) not started yet.` : "");
      return `
        <div class="record-strip empty">
          <span class="rec-title">Prop record</span>
          <span class="rec-body">${waiting || "Nothing graded yet."}
          Every prop line is written to the repo before kickoff; once the games finish, each one is
          scored against what the player actually did.</span>
        </div>`;
    }
    const o = rec.overall || {};
    const pct = v => (typeof v === "number" ? `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%` : "—");
    return `
      <div class="record-strip">
        <span class="rec-title">Prop record</span>
        <span class="rec-num">${o.wins ?? 0}–${o.losses ?? 0}${o.pushes ? `–${o.pushes}` : ""}</span>
        <span class="rec-item"><em>ROI</em><b class="${(o.roi ?? 0) >= 0 ? "pos" : "neg"}">${pct(o.roi)}</b></span>
        <span class="rec-item"><em>Brier</em><b>${o.brier != null ? o.brier.toFixed(4) : "—"}</b></span>
        <span class="rec-item"><em>Graded</em><b>${graded.toLocaleString()}</b></span>
        ${rec.pending ? `<span class="rec-item"><em>Pending</em><b>${rec.pending.toLocaleString()}</b></span>` : ""}
      </div>`;
  }

  function renderPropsView() {
    const all = allPropsList();
    const q = state.search.trim().toLowerCase();

    const bySport = all.filter(p => state.propsSport === "ALL" || p.sport === state.propsSport);
    const statLabels = new Map();
    for (const p of bySport) {
      if (!statLabels.has(p.stat)) statLabels.set(p.stat, p.label);
    }

    els.subToolbar.classList.remove("hidden");
    els.subToolbar.innerHTML = `
      <div class="toolbar-group">
        ${["ALL", "NBA", "NHL", "NFL"].map(sp => `
          <button class="filter-chip ${state.propsSport === sp ? "active" : ""}" data-psport="${sp}">${sp === "ALL" ? "All Sports" : sp}</button>
        `).join("")}
      </div>
      <select class="toolbar-select" id="props-stat-select" aria-label="Filter by stat">
        <option value="ALL">All Stat Categories</option>
        ${Array.from(statLabels.entries()).map(([k, v]) => `
          <option value="${esc(k)}" ${state.propsStat === k ? "selected" : ""}>${esc(v)}</option>
        `).join("")}
      </select>
      <button class="filter-chip ${state.propsStartersOnly ? "active" : ""}" id="props-starters-btn">Starters Only</button>
      <select class="toolbar-select" id="props-sort-select" aria-label="Sort props">
        <option value="flip" ${state.propsSort === "flip" ? "selected" : ""}>Sort: Closest to 50/50</option>
        <option value="mean" ${state.propsSort === "mean" ? "selected" : ""}>Sort: Highest Projection</option>
        <option value="name" ${state.propsSort === "name" ? "selected" : ""}>Sort: Player Name</option>
      </select>
    `;

    let filtered = bySport.filter(p => {
      if (state.propsStat !== "ALL" && p.stat !== state.propsStat) return false;
      if (state.propsStartersOnly && !p.starter) return false;
      if (q) {
        const hay = `${p.player} ${p.team} ${p.label} ${p.matchup} ${p.sport}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const players = groupByPlayer(filtered);
    if (state.propsSort === "flip") players.sort((a, b) => a.flip - b.flip || b.mean - a.mean);
    else if (state.propsSort === "mean") players.sort((a, b) => b.mean - a.mean);
    else players.sort((a, b) => a.player.localeCompare(b.player));

    const visible = players.slice(0, state.propsLimit);
    const shownMarkets = visible.reduce((n, g) => n + g.markets.length, 0);

    els.content.innerHTML = `
      <section class="section-block">
        <div class="section-head">
          <h2 class="section-title">Player props</h2>
          <span class="section-count">${visible.length.toLocaleString()} of ${players.length.toLocaleString()} players · ${shownMarkets.toLocaleString()} of ${filtered.length.toLocaleString()} markets</span>
        </div>
        ${renderPropRecord()}
        ${visible.length
          ? `<div class="props-grid">${visible.map(g => renderPlayerCard(g, true)).join("")}</div>`
          : `<div class="status-card"><p>No player props match your filter.</p></div>`}
        ${players.length > visible.length
          ? `<div style="margin-top:18px;text-align:center;"><button class="filter-chip active" id="props-load-more">Show 36 More Players</button></div>`
          : ""}
      </section>
    `;
  }

  function renderNewsCard(a) {
    const teamTags = (a.teams || []).map(t => `<span class="tag-pill">${esc(t.abbr || t.name)}</span>`).join("");
    const playerTags = (a.players || []).slice(0, 2).map(pl => `<span class="tag-pill">${esc(pl)}</span>`).join("");
    const matchTag = (a.game_ids || []).length
      ? `<span class="tag-pill" style="color:var(--ok);">Slate Match (${a.game_ids.length})</span>`
      : "";
    return `
      <article class="news-card">
        ${a.image ? `<img class="news-thumb" src="${esc(a.image)}" alt="" loading="lazy" onerror="this.style.display='none'" />` : ""}
        <div class="news-body">
          <div class="news-meta">
            <span class="sport-badge" data-sport="${esc(a.sport)}">${esc(a.sport)}</span>
            <span>${esc(fmtTime(a.published))}</span>
          </div>
          <h3 class="news-headline">${esc(a.headline)}</h3>
          ${a.summary ? `<p class="news-summary">${esc(a.summary)}</p>` : ""}
          <div class="news-tags">${matchTag}${teamTags}${playerTags}</div>
          ${a.url ? `<a class="news-link" href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">Read full story on ESPN →</a>` : ""}
        </div>
      </article>
    `;
  }

  function renderNewsView() {
    const q = state.search.trim().toLowerCase();
    els.subToolbar.classList.remove("hidden");
    els.subToolbar.innerHTML = `
      <div class="toolbar-group">
        ${["ALL", "NBA", "NHL", "NFL"].map(sp => `
          <button class="filter-chip ${state.newsSport === sp ? "active" : ""}" data-nsport="${sp}">${sp === "ALL" ? "All Sports" : sp}</button>
        `).join("")}
      </div>
      <button class="filter-chip ${state.newsMatchedOnly ? "active" : ""}" id="news-matched-btn">Matched to Today's Slate Only</button>
    `;

    const articles = (state.data.news || []).filter(a => {
      if (state.newsSport !== "ALL" && a.sport !== state.newsSport) return false;
      if (state.newsMatchedOnly && !(a.game_ids || []).length) return false;
      if (q) {
        const hay = [
          a.headline, a.summary, a.sport,
          ...(a.teams || []).map(t => `${t.abbr} ${t.name}`),
          ...(a.players || []),
        ].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    els.content.innerHTML = `
      <section class="section-block">
        <div class="section-head">
          <h2 class="section-title">The wire</h2>
          <span class="section-count">${articles.length} headline${articles.length === 1 ? "" : "s"}</span>
        </div>
        ${articles.length
          ? `<div class="news-grid">${articles.map(renderNewsCard).join("")}</div>`
          : `<div class="status-card"><p>No news headlines match your filter.</p></div>`}
      </section>
    `;
  }


  // ── Market & picks ──────────────────────────────────────────────────────
  const GRADE_ORDER = ["PLAY", "LEAN", "WATCH"];
  const LEAGUE_ORDER = ["NBA", "NHL", "NFL", "NCAAB", "NCAAF"];

  function fmtOdds(price) {
    if (typeof price !== "number" || Number.isNaN(price)) return "--";
    return price > 0 ? `+${price.toFixed(0)}` : `${price.toFixed(0)}`;
  }

  function fmtSignedEdge(edge) {
    if (typeof edge !== "number" || Number.isNaN(edge)) return "--";
    const v = edge * 100;
    return `${v >= 0 ? "+" : ""}${v.toFixed(1)}`;
  }

  function pickSportList() {
    const set = new Set((state.data.picks || []).map(p => p.sport).filter(Boolean));
    return ["ALL", ...["NBA", "NHL", "NFL", "NCAAB", "NCAAF"].filter(sp => set.has(sp))];
  }

  function pickCandidates() {
    const q = state.search.trim().toLowerCase();
    return (state.data.picks || []).filter(p => p.best && p.best.grade).filter(p => {
      if (state.picksCardOnly && !p.on_card) return false;
      if (state.picksGrade !== "ALL" && p.best.grade !== state.picksGrade) return false;
      if (state.picksSport !== "ALL" && p.sport !== state.picksSport) return false;
      if (q) {
        const hay = `${p.away} ${p.home} ${p.away_name || ""} ${p.home_name || ""} ${p.sport} ${p.best.label}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderEdgeBar(modelProb, marketProb) {
    const m = Math.max(0, Math.min(1, modelProb || 0));
    const k = Math.max(0, Math.min(1, marketProb || 0));
    return `
      <div class="edge-rows">
        <div class="edge-row">
          <span class="edge-key">Model</span>
          <div class="edge-track"><i class="edge-fill model" style="width:${(m * 100).toFixed(1)}%"></i></div>
          <span class="edge-val">${fmtPct(m, 1)}</span>
        </div>
        <div class="edge-row">
          <span class="edge-key">Market</span>
          <div class="edge-track"><i class="edge-fill market" style="width:${(k * 100).toFixed(1)}%"></i></div>
          <span class="edge-val">${fmtPct(k, 1)}</span>
        </div>
      </div>
    `;
  }

  function renderPickCard(p) {
    const b = p.best || {};
    const grade = String(b.grade || "").toLowerCase();
    const priceTag = b.price_source === "posted" ? fmtOdds(b.price) : `${fmtOdds(b.price)} <em>std</em>`;
    return `
      <article class="pick-card grade-${esc(grade)}" data-game-id="${esc(p.game_id)}" tabindex="0"
               aria-label="${esc(p.away)} at ${esc(p.home)} — ${esc(b.label)}">
        <div class="pk-head">
          <span class="sport-badge" data-sport="${esc(p.sport)}">${esc(p.sport)}</span>
          <span class="pk-match">${esc(p.away)} @ ${esc(p.home)}</span>
          <span class="pk-grade ${esc(grade)}">${esc(b.grade)}</span>
        </div>
        <div class="pk-label">${esc(b.label)}</div>
        <div class="pk-sub">${esc((b.market || "").toUpperCase())} · ${esc(p.provider || "line source")} · ${esc(fmtTime(p.start_time))}</div>
        ${renderEdgeBar(b.model_prob, b.market_prob)}
        <div class="pk-foot">
          <span class="pk-stat"><em>Edge</em><b>${fmtSignedEdge(b.edge)}</b></span>
          <span class="pk-stat"><em>EV</em><b>${typeof b.ev_pct === "number" ? `${b.ev_pct >= 0 ? "+" : ""}${b.ev_pct.toFixed(1)}%` : "--"}</b></span>
          <span class="pk-stat"><em>Price</em><b>${priceTag}</b></span>
        </div>
        <div class="pk-why">Blended ${fmtPct(b.blended_prob, 1)} vs market ${fmtPct(b.market_prob, 1)} (model pulled 70% toward the line)</div>
      </article>
    `;
  }


  // ── Record & learning ──────────────────────────────────────────────────
  function renderRecordStrip() {
    const rec = state.data.pick_record || {};
    const overall = rec.overall || {};
    const settled = rec.settled || 0;
    const calibration = state.data.calibration || {};
    const fitted = Object.entries(calibration.leagues || {})
      .filter(([, b]) => b && b.source === "fitted");

    if (!settled) {
      return `
        <div class="record-strip empty">
          <span class="rec-title">Record</span>
          <span class="rec-body">No settled picks yet. Every pick is written to the repo before kickoff,
          so when results land they are scored against a card that could not have been edited afterwards.</span>
        </div>`;
    }

    const pct = v => (typeof v === "number" ? `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%` : "—");
    const last = (rec.recent || []).slice(0, 12).map(r =>
      `<i class="rec-dot ${r.result === "won" ? "won" : r.result === "lost" ? "lost" : "push"}"
          title="${esc(r.label || "")} — ${esc(r.result || "")}"></i>`).join("");

    return `
      <div class="record-strip">
        <span class="rec-title">Record</span>
        <span class="rec-num">${overall.wins ?? 0}–${overall.losses ?? 0}${overall.pushes ? `–${overall.pushes}` : ""}</span>
        <span class="rec-item"><em>ROI</em><b class="${(overall.roi ?? 0) >= 0 ? "pos" : "neg"}">${pct(overall.roi)}</b></span>
        <span class="rec-item"><em>Hit rate</em><b>${overall.hit_rate != null ? `${(overall.hit_rate * 100).toFixed(1)}%` : "—"}</b></span>
        <span class="rec-item"><em>Settled</em><b>${settled}</b></span>
        ${rec.pending ? `<span class="rec-item"><em>Pending</em><b>${rec.pending}</b></span>` : ""}
        <span class="rec-dots">${last}</span>
        ${fitted.length ? `<span class="rec-learn">trust tuned from results:
          ${fitted.map(([lg, b]) => `${esc(lg)} ${Number(b.market_weight).toFixed(2)}`).join(" · ")}</span>` : ""}
      </div>`;
  }

  function renderPicksView() {
    const meta = state.data.picks_meta || {};
    const all = state.data.picks || [];
    const candidates = pickCandidates();

    els.subToolbar.classList.remove("hidden");
    els.subToolbar.innerHTML = `
      <div class="toolbar-group">
        ${["ALL", ...GRADE_ORDER].map(g => `
          <button class="filter-chip ${state.picksGrade === g ? "active" : ""}" data-pgrade="${g}">${g === "ALL" ? "All Grades" : g}</button>
        `).join("")}
      </div>
      <div class="toolbar-group">
        ${pickSportList().map(sp => `
          <button class="filter-chip ${state.picksSport === sp ? "active" : ""}" data-pksport="${sp}">${sp === "ALL" ? "All Leagues" : sp}</button>
        `).join("")}
      </div>
      <button class="filter-chip ${state.picksCardOnly ? "active" : ""}" id="picks-cardonly-btn">Card Only</button>
    `;

    const grades = meta.grades || {};
    const header = `
      <section class="section-block">
        <div class="section-head picks-head">
          <div>
            <h2 class="section-title">Today's card</h2>
            <p class="picks-lede">
              Model probabilities against the posted line, from
              <b>${esc((state.data.odds_meta?.NBA?.provider) || "the ESPN feed")}</b>.
              Every pick is pulled 70% of the way toward the market before it is graded — the market
              forecasts better than this simulation, so a raw model edge is not the number shown.
            </p>
          </div>
          <div class="picks-summary">
            <span class="pk-pill play">${grades.PLAY ?? 0} PLAY</span>
            <span class="pk-pill lean">${grades.LEAN ?? 0} LEAN</span>
            <span class="pk-pill watch">${grades.WATCH ?? 0} WATCH</span>
            <span class="pk-pill">${meta.games_scanned ?? 0} lined games</span>
          </div>
        </div>
        ${renderRecordStrip()}
        ${candidates.length
          ? `<div class="picks-grid">${candidates.map(renderPickCard).join("")}</div>`
          : `<div class="status-card"><p>No pick meets the bar with this filter. On a thin slate that is the correct answer — the model does not force a play every day.</p></div>`}
        <p class="picks-foot">
          Grading thresholds: edge ≥ ${((meta.thresholds?.PLAY ?? 0.05) * 100).toFixed(1)} pts = PLAY,
          ≥ ${((meta.thresholds?.LEAN ?? 0.025) * 100).toFixed(1)} = LEAN,
          ≥ ${((meta.thresholds?.WATCH ?? 0.01) * 100).toFixed(1)} = WATCH.
          Spreads and totals are priced at the standard −110 where the feed posts no price (${esc(String(all.length))} games evaluated).
          Nothing here is a guarantee, and nothing here is advice.
        </p>
      </section>
    `;
    els.content.innerHTML = header;
  }

  function renderMarketPanel(g) {
    const mkt = g.market;
    const pick = g.pick;
    if (!mkt) return "";
    const best = pick && pick.best;
    const lineBits = [];
    if (mkt.home_spread != null) lineBits.push(`${esc(g.teams.home.abbr)} ${mkt.home_spread > 0 ? "+" : ""}${Number(mkt.home_spread).toFixed(1)}`);
    if (mkt.total != null) lineBits.push(`O/U ${Number(mkt.total).toFixed(1)}`);
    if (mkt.ml_home != null && mkt.ml_away != null) lineBits.push(`ML ${fmtOdds(mkt.ml_home)} / ${fmtOdds(mkt.ml_away)}`);
    return `
      <div class="panel-card market-panel">
        <h3 class="panel-title">Market &amp; Model Edge</h3>
        <div class="market-line">${lineBits.join("  ·  ")}</div>
        <div class="market-src">Posted by ${esc(mkt.provider || "the feed")} · ${esc(mkt.details || "")}</div>
        ${best ? `
          <div class="market-pick grade-${esc(String(best.grade || "").toLowerCase())}">
            <span class="mp-label">${esc(best.label)}</span>
            <span class="mp-grade">${esc(best.grade || "NO PLAY")}</span>
          </div>
          ${renderEdgeBar(best.model_prob, best.market_prob)}
          <div class="pk-foot">
            <span class="pk-stat"><em>Edge</em><b>${fmtSignedEdge(best.edge)}</b></span>
            <span class="pk-stat"><em>EV</em><b>${best.ev_pct >= 0 ? "+" : ""}${Number(best.ev_pct).toFixed(1)}%</b></span>
            <span class="pk-stat"><em>Price</em><b>${fmtOdds(best.price)}</b></span>
          </div>
        ` : `<p class="market-none">Model and market agree, or the market has no posted line. No pick on this game.</p>`}
      </div>
    `;
  }

  // ---- data motion -------------------------------------------------------
  // The board is the only thing that moves: a ticker of the slate, numbers that
  // roll to their value once, countdowns that keep ticking, and a background
  // refresh that swaps the page when the next build lands.

  const REDUCE = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function countUpNodes(root, selector, dur = 620) {
    if (!root || REDUCE) return;
    root.querySelectorAll(selector).forEach(el => {
      const raw = el.textContent.trim();
      const m = raw.match(/^(-?[\d,]+(?:\.\d+)?)(.*)$/);
      if (!m) return;
      const target = parseFloat(m[1].replace(/,/g, ""));
      if (!isFinite(target) || Math.abs(target) > 1e7) return;
      const suffix = m[2] || "";
      const dec = (m[1].split(".")[1] || "").length;
      const t0 = performance.now();
      const step = now => {
        const k = Math.min(1, (now - t0) / dur);
        const eased = 1 - Math.pow(1 - k, 3);
        el.textContent = (target * eased).toFixed(dec) + suffix;
        if (k < 1) requestAnimationFrame(step);
        else el.textContent = raw;
      };
      requestAnimationFrame(step);
    });
  }

  function startIn(iso) {
    const t = Date.parse(iso || "");
    if (!isFinite(t)) return "";
    const mins = Math.round((t - Date.now()) / 60000);
    if (mins <= 0) return "";   // already under way; the card carries the time
    if (mins < 60) return `in ${mins}m`;
    const h = Math.floor(mins / 60), mm = mins % 60;
    return mm ? `in ${h}h ${mm}m` : `in ${h}h`;
  }

  function tickerItems(games) {
    const out = [];
    games.slice().sort((a, b) => (Date.parse(a.start_time || 0) || 0) - (Date.parse(b.start_time || 0) || 0))
      .forEach(g => {
        const wp = g.simulation?.win_prob || {};
        const home = g.teams?.home || {}, away = g.teams?.away || {};
        const fav = (wp.home || 0) >= (wp.away || 0) ? home : away;
        const favPct = Math.round(Math.max(wp.home || 0, wp.away || 0) * 100);
        const pick = g.pick && g.pick.on_card ? g.pick.best : null;
        out.push(`<span class="tk">
          <span class="tk-sport">${esc(g.sport || "")}</span>
          <span class="tk-team">${esc(away.abbr || "")} @ ${esc(home.abbr || "")}</span>
          <span class="tk-pct">${esc(fav.abbr || "")} ${favPct}%</span>
          <span class="tk-count" data-start="${esc(g.start_time || "")}">${esc(startIn(g.start_time))}</span>
          ${pick ? `<span class="tk-pick">${esc(pick.label || "")}</span>` : ""}
          ${pick && pick.grade ? `<span class="tk-grade">${esc(pick.grade)}</span>` : ""}
          <span class="tk-sep">/</span>
        </span>`);
      });
    return out;
  }

  function renderTicker() {
    if (!els.tickerTrack || !state.data) return;
    const games = state.data.games || [];
    const items = tickerItems(games);
    if (!items.length) { els.tickerTrack.innerHTML = ""; return; }
    // two copies, so the -50% translate loops seamlessly
    els.tickerTrack.innerHTML = items.join("") + items.join("");
    document.querySelectorAll(".tk-count").forEach(el => {
      const t = startIn(el.dataset.start);
      if (t) el.textContent = t;
    });
  }

  function refreshCountdowns() {
    document.querySelectorAll(".tk-count").forEach(el => {
      const t = startIn(el.dataset.start);
      if (t) el.textContent = t;
    });
  }

  function flash(el) {
    if (!el || REDUCE) return;
    el.classList.remove("flash");
    void el.offsetWidth;
    el.classList.add("flash");
  }

  function watchForNewBuild() {
    // every 90s: if the Action has written a newer data.json, swap it in without a reload
    const seen = state.data?.meta?.generated_at;
    setInterval(async () => {
      try {
        const url = state.bundleUrl || "../data/data.json";
        const res = await fetch(`${url}?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) return;
        const next = await res.json();
        if (!next?.meta?.generated_at || next.meta.generated_at === seen) return;
        state.data = next;
        updateCountsAndTelemetry();
        renderMain();
        renderTicker();
        flash(els.statusUpdated);
      } catch { /* offline or between builds: keep what we have */ }
    }, 90000);
  }

  function renderMain() {
    if (!state.data) return;
    document.body.dataset.view = state.view;   // the masthead compresses away from the board
    if (state.view === "picks") renderPicksView();
    else if (state.view === "props") renderPropsView();
    else if (state.view === "news") renderNewsView();
    else renderGamesView();
    countUpNodes(els.content, ".gc-score");
  }

  // ---- Detail Drawer ----
  function openDrawer(gameId, opts = {}) {
    state.activeGameId = gameId;
    if (!opts.keepTab) state.drawerTab = "sim";
    state.drawerPropsTeam = "ALL";
    renderDrawer();
    els.backdrop.classList.add("open");
    els.drawer.classList.add("open");
    els.backdrop.setAttribute("aria-hidden", "false");
    els.drawer.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
  }

  function closeDrawer() {
    state.activeGameId = null;
    els.backdrop.classList.remove("open");
    els.drawer.classList.remove("open");
    els.backdrop.setAttribute("aria-hidden", "true");
    els.drawer.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
  }

  function renderPctRow(label, pObj, minBound, maxBound) {
    if (!pObj) return "";
    const span = Math.max(1, maxBound - minBound);
    const left = Math.max(0, Math.min(100, ((pObj.p10 - minBound) / span) * 100));
    const right = Math.max(0, Math.min(100, ((pObj.p90 - minBound) / span) * 100));
    const med = Math.max(0, Math.min(100, ((pObj.p50 - minBound) / span) * 100));
    return `
      <div class="pct-row">
        <span class="pct-label">${esc(label)}</span>
        <div class="pct-track">
          <div class="pct-range" style="left:${left.toFixed(1)}%;width:${Math.max(3, right - left).toFixed(1)}%;"></div>
          <div class="pct-median-dot" style="left:${med.toFixed(1)}%;"></div>
        </div>
        <span class="pct-nums">${pObj.p10} / <strong>${pObj.p50}</strong> / ${pObj.p90}</span>
      </div>
    `;
  }

  function renderDrawerSim(g) {
    const sim = g.simulation || {};
    const dec = g.sport === "NHL" ? 2 : 1;
    const away = g.teams.away;
    const home = g.teams.home;
    const pcts = sim.percentiles || {};
    const aPct = pcts.away_points || pcts.away_goals;
    const hPct = pcts.home_points || pcts.home_goals;
    const tPct = pcts.total_points || pcts.total_goals;

    const SCALES = {
      NHL:   { team: [0, 8],   total: [1, 12] },
      NFL:   { team: [3, 48],  total: [20, 75] },
      NCAAB: { team: [35, 110], total: [85, 200] },
      NCAAF: { team: [3, 52],  total: [20, 80] },
      NBA:   { team: [80, 145], total: [175, 275] },
    };
    const scale = SCALES[g.sport] || SCALES.NBA;
    const teamMin = scale.team[0], teamMax = scale.team[1];
    const totMin = scale.total[0], totMax = scale.total[1];

    const scorelines = sim.top_scorelines || sim.top_scorelines_final || [];
    const dist = sim.total_distribution || sim.total_goals_distribution || [];
    const maxProb = Math.max(0.01, ...dist.map(d => d.prob || 0));

    const scriptEntries = Object.entries(sim.game_script || {});
    if (sim.puck_line) {
      scriptEntries.push(["home_-1.5_puck_line", sim.puck_line.home_minus_1_5]);
      scriptEntries.push(["away_-1.5_puck_line", sim.puck_line.away_minus_1_5]);
    }

    return `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">${esc(away.abbr)} Win Prob</div>
          <div class="kpi-value">${fmtPct(sim.win_prob?.away)}</div>
          <div class="kpi-sub">Mean ${fmtNum(sim.score_mean?.away, dec)} · Med ${fmtNum(sim.score_median?.away, dec)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">${esc(home.abbr)} Win Prob</div>
          <div class="kpi-value">${fmtPct(sim.win_prob?.home)}</div>
          <div class="kpi-sub">Mean ${fmtNum(sim.score_mean?.home, dec)} · Med ${fmtNum(sim.score_median?.home, dec)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Model Total</div>
          <div class="kpi-value">${fmtNum(sim.total_mean, dec)}</div>
          <div class="kpi-sub">Margin (${esc(home.abbr)}): ${sim.margin_mean >= 0 ? "+" : ""}${fmtNum(sim.margin_mean, dec)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Overtime ${g.sport === "NHL" ? "/ SO" : ""}</div>
          <div class="kpi-value">${fmtPct(sim.overtime_prob)}</div>
          <div class="kpi-sub">${(sim.iterations || 50000).toLocaleString()} independent trials</div>
        </div>
      </div>

      <div class="panel-card">
        <h3 class="panel-title">10th – 50th – 90th Percentile Outcomes</h3>
        <div class="pct-list">
          ${renderPctRow(away.abbr, aPct, teamMin, teamMax)}
          ${renderPctRow(home.abbr, hPct, teamMin, teamMax)}
          ${renderPctRow("Total", tPct, totMin, totMax)}
        </div>
      </div>

      <div class="panel-card">
        <h3 class="panel-title">Game Script Probabilities</h3>
        <div class="script-grid">
          ${scriptEntries.map(([k, v]) => `
            <div class="script-item">
              <span style="color:var(--text-muted);">${esc(labelize(k))}</span>
              <strong>${fmtPct(v)}</strong>
            </div>
          `).join("")}
        </div>
      </div>

      ${scorelines.length ? `
        <div class="panel-card">
          <h3 class="panel-title">Most Frequent Simulated Final Scorelines</h3>
          <div class="scorelines-list">
            ${scorelines.map(s => `
              <span class="scoreline-pill">${esc(away.abbr)} <strong>${s.away}</strong> – ${esc(home.abbr)} <strong>${s.home}</strong> <span style="color:var(--text-dim);">(${fmtPct(s.prob, 2)})</span></span>
            `).join("")}
          </div>
        </div>
      ` : ""}

      ${dist.length ? `
        <div class="panel-card">
          <h3 class="panel-title">Total ${g.sport === "NHL" ? "Goals" : "Points"} Distribution</h3>
          <div class="hist-bars">
            ${dist.map(d => {
              const h = Math.max(4, Math.round(((d.prob || 0) / maxProb) * 100));
              const lbl = d.range || d.goals;
              return `
                <div class="hist-col">
                  <span class="hist-prob">${fmtPct(d.prob, 0)}</span>
                  <div class="hist-fill" style="height:${h}%"></div>
                  <span class="hist-label">${esc(lbl)}</span>
                </div>
              `;
            }).join("")}
          </div>
        </div>
      ` : ""}

      ${(g.data_gaps || []).length ? `
        <div class="panel-card">
          <h3 class="panel-title">Model Transparency &amp; Known Data Gaps</h3>
          <ul class="gaps-list">
            ${g.data_gaps.map(gap => `<li>${esc(gap)}</li>`).join("")}
          </ul>
        </div>
      ` : ""}

      <details class="panel-card sim-notes">
        <summary class="panel-title">How these numbers are computed</summary>
        <ul class="gaps-list">
          <li><b>${(sim.iterations || 50000).toLocaleString()}</b> independent Monte Carlo trials for this matchup, re-seeded deterministically each build.</li>
          <li>Scoring basis: <b>${esc(String(sim.model_basis || "drive-based points baseline").replace(/_/g, " "))}</b> — built from team ratings, confirmed starters, goalie assignments, injury status and kickoff weather.</li>
          <li>The simulation itself never sees a line. Lines appear only in the <b>Market &amp; Model Edge</b> panel and on the <b>Picks</b> tab, where the model's probability is compared with the posted price.</li>
          <li>Spread and total show the model's mean margin and mean total; percentiles come from the same ${(sim.iterations || 50000).toLocaleString()}-trial sample.</li>
        </ul>
      </details>
    `;
  }

  function renderPlayerRow(p) {
    const stCls = statusBadgeClass(p.status);
    const slot = p.depth_slot ? `${p.depth_slot}` : p.pos;
    return `
      <div class="player-row">
        ${p.headshot
          ? `<img class="player-avatar" src="${esc(p.headshot)}" alt="" loading="lazy" onerror="this.style.display='none'" />`
          : `<div class="player-avatar" style="display:grid;place-items:center;font-size:11px;color:var(--text-muted);">${esc(p.jersey || p.pos)}</div>`}
        <div class="player-main">
          <div class="player-name">${esc(p.name)} ${p.jersey ? `<span style="color:var(--text-dim);font-weight:400;">#${esc(p.jersey)}</span>` : ""}</div>
          <div class="player-sub">${esc(slot)}${p.pp_unit ? ` · ${esc(p.pp_unit)}` : ""}</div>
          ${p.note ? `<div class="player-note">${esc(p.note)}</div>` : ""}
        </div>
        <div class="player-badges">
          ${p.starter ? `<span class="starter-badge">STARTER</span>` : ""}
          <span class="status-badge ${stCls}">${esc(p.status || "Healthy")}</span>
        </div>
      </div>
    `;
  }

  function renderDrawerLineups(g) {
    const lineups = g.lineups || {};
    const sides = [
      { key: "away", team: g.teams.away },
      { key: "home", team: g.teams.home },
    ];
    return `
      <div class="lineups-split">
        ${sides.map(({ key, team }) => {
          const all = lineups[key] || [];
          const starters = all.filter(p => p.starter);
          const injured = all.filter(p => (p.status || "Healthy") !== "Healthy" && !p.starter);
          const bench = all.filter(p => !p.starter && (p.status || "Healthy") === "Healthy");
          return `
            <div class="team-col panel-card">
              <div class="team-col-head">
                <span>${esc(team.name)}</span>
                <span style="font-size:11.5px;color:var(--text-muted);">${all.length} players</span>
              </div>
              <div class="sub-group-title">Projected Starters (${starters.length})</div>
              ${starters.length ? starters.map(renderPlayerRow).join("") : `<div class="player-sub">Starter data unavailable</div>`}
              ${injured.length ? `
                <div class="sub-group-title" style="margin-top:8px;">Injury Watch (${injured.length})</div>
                ${injured.map(renderPlayerRow).join("")}
              ` : ""}
              ${bench.length ? `
                <details style="margin-top:8px;">
                  <summary style="cursor:pointer;font-size:12px;color:var(--text-muted);">Show full healthy bench / depth (${bench.length})</summary>
                  <div style="display:flex;flex-direction:column;gap:6px;margin-top:8px;">
                    ${bench.map(renderPlayerRow).join("")}
                  </div>
                </details>
              ` : ""}
            </div>
          `;
        }).join("")}
      </div>
    `;
  }

  function renderDrawerWeather(g) {
    const w = g.weather || {};
    const adj = w.model_adjustment || {};
    const comp = adj.components || {};
    if (!w.available) {
      return `<div class="panel-card"><p style="margin:0;color:var(--text-muted);">${esc((w.notes && w.notes[0]) || w.summary || "Weather data not available for this venue.")}</p></div>`;
    }
    return `
      <div class="panel-card">
        <div class="wx-hero">
          <div>
            <div style="font-size:12px;color:var(--text-muted);">${esc(w.venue || g.venue?.name || "")} · ${esc(w.city || "")}${w.state ? `, ${esc(w.state)}` : ""}</div>
            <div class="wx-temp-big">${typeof w.temp_f === "number" ? `${Math.round(w.temp_f)}°F` : "--"} <span style="font-size:18px;font-weight:500;color:var(--text-muted);">${esc(w.condition || "")}</span></div>
          </div>
          <span class="wx-pill ${adj.applied ? "applied" : ""}">${w.indoor ? "Indoor / Dome" : "Outdoor Stadium"}</span>
        </div>

        <div class="wx-grid">
          <div class="wx-metric"><div class="kpi-label">Feels Like</div><div class="kpi-value" style="font-size:16px;">${typeof w.feels_like_f === "number" ? `${Math.round(w.feels_like_f)}°F` : "--"}</div></div>
          <div class="wx-metric"><div class="kpi-label">Wind / Gusts</div><div class="kpi-value" style="font-size:16px;">${Math.round(w.wind_mph || 0)} / ${Math.round(w.gust_mph || 0)} mph ${esc(w.wind_dir || "")}</div></div>
          <div class="wx-metric"><div class="kpi-label">Precip (1h)</div><div class="kpi-value" style="font-size:16px;">${Number(w.precip_in || 0).toFixed(2)} in (${w.precip_prob_pct ?? 0}%)</div></div>
          <div class="wx-metric"><div class="kpi-label">Model Multiplier</div><div class="kpi-value" style="font-size:16px;">x${Number(adj.scoring_multiplier || 1).toFixed(3)}</div></div>
        </div>

        ${adj.applied ? `
          <div class="wx-grid" style="margin-top:10px;">
            <div class="wx-metric"><div class="kpi-label">Wind Penalty</div><div class="kpi-value" style="font-size:14px;">-${fmtPct(comp.wind)}</div></div>
            <div class="wx-metric"><div class="kpi-label">Rain Penalty</div><div class="kpi-value" style="font-size:14px;">-${fmtPct(comp.rain)}</div></div>
            <div class="wx-metric"><div class="kpi-label">Snow Penalty</div><div class="kpi-value" style="font-size:14px;">-${fmtPct(comp.snow)}</div></div>
            <div class="wx-metric"><div class="kpi-label">Cold Penalty</div><div class="kpi-value" style="font-size:14px;">-${fmtPct(comp.cold)}</div></div>
          </div>
        ` : ""}

        ${(w.notes || []).length ? `<ul class="wx-notes">${w.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      </div>
    `;
  }

  function renderDrawerProps(g) {
    const props = g.props || [];
    if (!props.length) {
      return `<div class="panel-card"><p style="margin:0;color:var(--text-muted);">No player props simulated for this matchup yet.</p></div>`;
    }
    const awayAbbr = g.teams.away.abbr;
    const homeAbbr = g.teams.home.abbr;
    const filtered = state.drawerPropsTeam === "ALL"
      ? props
      : props.filter(p => p.team === state.drawerPropsTeam);
    return `
      <div class="toolbar-group">
        ${["ALL", awayAbbr, homeAbbr].map(tm => `
          <button class="filter-chip ${state.drawerPropsTeam === tm ? "active" : ""}" data-dpteam="${esc(tm)}">${tm === "ALL" ? `All Players (${props.length})` : esc(tm)}</button>
        `).join("")}
      </div>
      <div class="props-grid">${filtered.map(p => renderPropCard(p, false)).join("")}</div>
    `;
  }

  function renderDrawerNews(g) {
    const ids = new Set(g.news_ids || []);
    const matched = (state.data.news || []).filter(a => ids.has(a.id));
    if (!matched.length) {
      return `<div class="panel-card"><p style="margin:0;color:var(--text-muted);">No recent ESPN headlines directly tagged either team on this slate.</p></div>`;
    }
    return `<div class="news-grid">${matched.map(renderNewsCard).join("")}</div>`;
  }


  /* ── Stepping through the slate without closing the drawer ─────────────── */
  function navOrderIds() {
    const q = state.search.trim().toLowerCase();
    const order = LEAGUE_ORDER.includes(state.view) ? [state.view] : LEAGUE_ORDER;
    const ids = [];
    for (const sp of order) {
      for (const g of state.data.games || []) {
        if (g.sport === sp && matchesSearch(g, q)) ids.push(g.id);
      }
    }
    return ids;
  }

  function drawerStep(dir) {
    const ids = navOrderIds();
    if (!ids.length || !state.activeGameId) return;
    const i = ids.indexOf(state.activeGameId);
    if (i === -1) return;
    openDrawer(ids[(i + dir + ids.length) % ids.length], { keepTab: true });
  }

  function cardStep(dir) {
    const cards = Array.from(document.querySelectorAll(".game-card"));
    if (!cards.length) return;
    const active = document.activeElement && document.activeElement.closest
      ? document.activeElement.closest(".game-card, .pick-card") : null;
    const i = active ? cards.indexOf(active) : -1;
    const next = cards[(i + dir + cards.length) % cards.length];
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  function renderDrawer() {
    const g = (state.data.games || []).find(x => x.id === state.activeGameId);
    if (!g) return;
    const sim = g.simulation || {};
    const dec = g.sport === "NHL" ? 2 : 1;
    const away = g.teams.away;
    const home = g.teams.home;

    els.drawerSport.textContent = g.sport;
    els.drawerSport.setAttribute("data-sport", g.sport);
    els.drawerTime.textContent = `${fmtTime(g.start_time)} · ${g.venue?.name || ""}`;

    const ids = navOrderIds();
    const pos = document.getElementById("drawer-pos");
    if (pos) pos.textContent = ids.length ? `${ids.indexOf(g.id) + 1} / ${ids.length}` : "—";

    els.drawerScoreboard.innerHTML = `
      <div class="sb-team">
        ${teamLogoHtml(away, "sb-logo")}
        <div>
          <div class="sb-abbr">${esc(away.abbr)} <span style="font-size:13px;font-weight:500;color:var(--text-muted);">${fmtPct(sim.win_prob?.away)}</span></div>
          <div class="sb-record">${esc(away.name)} (${esc(away.record || "--")})</div>
        </div>
      </div>
      <div class="sb-center">
        <div class="sb-score-line">${fmtNum(sim.score_mean?.away, dec)} – ${fmtNum(sim.score_mean?.home, dec)}</div>
        <div class="sb-vs">Model total ${fmtNum(sim.total_mean, dec)}${sim.iterations ? ` · ${(sim.iterations / 1000).toFixed(0)}k trials` : ""}</div>
      </div>
      <div class="sb-team home">
        <div>
          <div class="sb-abbr"><span style="font-size:13px;font-weight:500;color:var(--text-muted);">${fmtPct(sim.win_prob?.home)}</span> ${esc(home.abbr)}</div>
          <div class="sb-record">${esc(home.name)} (${esc(home.record || "--")})</div>
        </div>
        ${teamLogoHtml(home, "sb-logo")}
      </div>
    `;

    els.drawerTabs.forEach(btn => {
      btn.classList.toggle("active", btn.dataset.dtab === state.drawerTab);
    });

    if (state.drawerTab === "sim") els.drawerBody.innerHTML = renderMarketPanel(g) + renderDrawerSim(g);
    else if (state.drawerTab === "lineups") els.drawerBody.innerHTML = renderDrawerLineups(g);
    else if (state.drawerTab === "weather") els.drawerBody.innerHTML = renderDrawerWeather(g);
    else if (state.drawerTab === "props") els.drawerBody.innerHTML = renderDrawerProps(g);
    else if (state.drawerTab === "news") els.drawerBody.innerHTML = renderDrawerNews(g);

    // the drawer's headline numbers roll once, like the board
    countUpNodes(els.drawerBody, ".kpi-value");
    countUpNodes(els.drawerScoreboard, ".sb-score");
  }

  function bindEvents() {
    els.navPills.forEach(btn => {
      btn.addEventListener("click", () => {
        state.view = btn.dataset.view;
        els.navPills.forEach(b => b.classList.toggle("active", b === btn));
        renderMain();
      });
    });

    els.brand.addEventListener("click", () => {
      state.view = "all";
      els.navPills.forEach(b => b.classList.toggle("active", b.dataset.view === "all"));
      renderMain();
    });

    els.search.addEventListener("input", e => {
      state.search = e.target.value;
      state.propsLimit = 36;
      renderMain();
    });

    document.addEventListener("keydown", e => {
      const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || "");
      if (e.key === "/" && document.activeElement !== els.search && !typing) {
        e.preventDefault();
        els.search.focus();
      } else if (e.key === "Escape") {
        closeDrawer();
      } else if (state.activeGameId && e.key === "ArrowRight") {
        e.preventDefault(); drawerStep(1);
      } else if (state.activeGameId && e.key === "ArrowLeft") {
        e.preventDefault(); drawerStep(-1);
      } else if (!state.activeGameId && !typing && (e.key === "j" || e.key === "k")) {
        e.preventDefault(); cardStep(e.key === "j" ? 1 : -1);
      }
    });

    els.content.addEventListener("click", e => {
      const card = e.target.closest(".game-card, .pick-card");
      if (card) {
        openDrawer(card.dataset.gameId);
        return;
      }
      const unfold = e.target.closest("[data-unfold]");
      if (unfold) {
        const card = unfold.closest(".prop-card");
        const open = card.classList.toggle("open");
        unfold.textContent = open ? "Show fewer markets" : `+${unfold.dataset.more} more market${unfold.dataset.more === "1" ? "" : "s"}`;
        return;
      }
      if (e.target.id === "props-load-more") {
        state.propsLimit += 36;
        renderMain();
      }
    });

    els.content.addEventListener("keydown", e => {
      if (e.key === "Enter" || e.key === " ") {
        const card = e.target.closest(".game-card, .pick-card");
        if (card) {
          e.preventDefault();
          openDrawer(card.dataset.gameId);
        }
      }
    });

    els.subToolbar.addEventListener("click", e => {
      const ps = e.target.closest("[data-psport]");
      if (ps) {
        state.propsSport = ps.dataset.psport;
        state.propsStat = "ALL";
        state.propsLimit = 36;
        renderMain();
        return;
      }
      if (e.target.id === "props-starters-btn") {
        state.propsStartersOnly = !state.propsStartersOnly;
        renderMain();
        return;
      }
      const pg = e.target.closest("[data-pgrade]");
      if (pg) {
        state.picksGrade = pg.dataset.pgrade;
        renderMain();
        return;
      }
      const pk = e.target.closest("[data-pksport]");
      if (pk) {
        state.picksSport = pk.dataset.pksport;
        renderMain();
        return;
      }
      if (e.target.id === "picks-cardonly-btn") {
        state.picksCardOnly = !state.picksCardOnly;
        renderMain();
        return;
      }
      const ns = e.target.closest("[data-nsport]");
      if (ns) {
        state.newsSport = ns.dataset.nsport;
        renderMain();
        return;
      }
      if (e.target.id === "news-matched-btn") {
        state.newsMatchedOnly = !state.newsMatchedOnly;
        renderMain();
      }
    });

    els.subToolbar.addEventListener("change", e => {
      if (e.target.id === "props-stat-select") {
        state.propsStat = e.target.value;
        state.propsLimit = 36;
        renderMain();
      } else if (e.target.id === "props-sort-select") {
        state.propsSort = e.target.value;
        renderMain();
      }
    });

    const prevBtn = document.getElementById("drawer-prev");
    const nextBtn = document.getElementById("drawer-next");
    if (prevBtn) prevBtn.addEventListener("click", () => drawerStep(-1));
    if (nextBtn) nextBtn.addEventListener("click", () => drawerStep(1));

    els.drawerClose.addEventListener("click", closeDrawer);
    els.backdrop.addEventListener("click", closeDrawer);
    els.drawerTabs.forEach(btn => {
      btn.addEventListener("click", () => {
        state.drawerTab = btn.dataset.dtab;
        renderDrawer();
      });
    });

    els.drawerBody.addEventListener("click", e => {
      const btn = e.target.closest("[data-dpteam]");
      if (btn) {
        state.drawerPropsTeam = btn.dataset.dpteam;
        renderDrawer();
      }
    });
  }

  async function init() {
    bindEvents();
    try {
      state.data = await loadBundle();
      els.statusCard.classList.add("hidden");
      updateCountsAndTelemetry();
      renderMain();
      renderTicker();
      countUpNodes(els.content, ".gc-score");
      setInterval(refreshCountdowns, 30000);
      watchForNewBuild();
    } catch (err) {
      els.statusCard.querySelector(".spinner").style.display = "none";
      const fileHint = window.location.protocol === "file:"
        ? " You opened index.html directly as a file—browsers block loading JSON from file://. Start a local server in Terminal with: python -m http.server 8000 and open http://localhost:8000/web/"
        : ` (${err.message})`;
      els.statusMsg.textContent = `Could not load data/data.json.${fileHint}`;
    }
  }

  init();
})();
