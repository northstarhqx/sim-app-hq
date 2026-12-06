/* ==========================================================================
   Apex Sim — Dimensional Arena Transitions, Morphing 3D Sphere & Scroll Motion
   ========================================================================== */
(() => {
  const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const DIMENSIONS = {
    all: {
      sub: "Quantitative Studio",
      kicker: "THE ART OF SIMULATION · FRONTIER SPORTS MODELING",
      lines: [
        "We simulate <em>ambitious</em>",
        "matchup probabilities",
        "with <em>frontier</em> precision.",
      ],
      lead: "Every slate runs 50,000 independent Monte Carlo trials per matchup and player prop—blending live starter injuries, goalie swaps, and stadium weather at 06:00 Athens.",
      p1: ["01 / ENGINE", "50,000 Trials", "Calibrated NBA, NHL & NFL overtime & clutch distributions."],
      p2: ["02 / TELEMETRY", "Live Signals", "Auto-adjusts for QB/starter outs, goalies, wind & rain."],
      cta: "Explore<br/>Slate ↓",
      rgbLight: [244, 243, 239],
      rgbAccent: [139, 124, 255],
      rgbAura1: [230, 232, 255],
      rgbAura2: [124, 108, 255],
      speed: 0.0028,
    },
    NBA: {
      sub: "Hardwood Dimension",
      kicker: "DIMENSION 01 · HARDWOOD PACE & CLUTCH ENGINE",
      lines: [
        "Every possession",
        "<em>calibrated</em> for pace,",
        "spacing &amp; <em>clutch</em> OT.",
      ],
      lead: "Modeling team scoring distributions, shared game tempo, starter injury impacts, and late-game close-margin overtime probabilities across tonight's NBA slate.",
      p1: ["01 / HARDWOOD", "Pace &amp; Rating", "Shrunk team offense & defense with shared tempo variance."],
      p2: ["02 / CLUTCH", "Starter Injuries", "Live Out &amp; Questionable starter deductions baked into lines."],
      cta: "Enter<br/>Court ↓",
      rgbLight: [255, 224, 194],
      rgbAccent: [242, 130, 68],
      rgbAura1: [255, 198, 145],
      rgbAura2: [232, 112, 48],
      speed: 0.0036,
    },
    NHL: {
      sub: "Glacial Rink Dimension",
      kicker: "DIMENSION 02 · SHOT-SAVE &amp; CREASE INTELLIGENCE",
      lines: [
        "Shots, special teams",
        "&amp; <em>goaltending</em> inside",
        "zero-friction <em>ice</em>.",
      ],
      lead: "Poisson shot volumes, PP/PK matchups, Empirical-Bayes goalie save percentages, automatic injured-goalie swaps, and calibrated 6-on-5 extra-attacker OT.",
      p1: ["01 / CREASE", "Goalie Auto-Swap", "Skips injured #1 netminders to healthy backups automatically."],
      p2: ["02 / OVERTIME", "6-on-5 &amp; Shootout", "Calibrated ~22% OT/SO rate with 3-on-3 sudden death."],
      cta: "Drop<br/>Puck ↓",
      rgbLight: [222, 244, 255],
      rgbAccent: [92, 198, 255],
      rgbAura1: [186, 236, 255],
      rgbAura2: [64, 152, 255],
      speed: 0.0041,
    },
    NFL: {
      sub: "Gridiron Dimension",
      kicker: "DIMENSION 03 · DRIVE-BY-DRIVE &amp; STADIUM WEATHER",
      lines: [
        "Field position, <em>QB</em>",
        "availability &amp; live",
        "<em>kickoff</em> conditions.",
      ],
      lead: "Drive-level TD/FG simulation incorporating starting QB &amp; roster injury weights, Open-Meteo wind/rain/snow/cold penalties, and 2-minute drill overtime mechanics.",
      p1: ["01 / QUARTERBACK", "Depth Chart Impact", "Starting QB Out (-3.8) &amp; skill starter deductions applied."],
      p2: ["02 / STADIUMS", "Kickoff Weather", "Hourly wind, gusts, precip &amp; freezing-temp adjustments."],
      cta: "Enter<br/>Field ↓",
      rgbLight: [218, 255, 236],
      rgbAccent: [66, 214, 138],
      rgbAura1: [176, 255, 214],
      rgbAura2: [40, 184, 112],
      speed: 0.0025,
    },
    props: {
      sub: "Player Props Lab",
      kicker: "DIMENSION 04 · 50,000 PLAYER STAT DISTRIBUTIONS",
      lines: [
        "Individual <em>player</em>",
        "lines simulated from",
        "<em>healthy</em> rotations.",
      ],
      lead: "Points, rebounds, assists, shots on goal, passing yards, rushing &amp; receiving distributions with hit probabilities across every active starter and rotation player.",
      p1: ["01 / LINES", "Over / Under Prob", "Three reference lines per stat with p10–p90 ceiling &amp; floor."],
      p2: ["02 / FILTERED", "Injury Clean", "Players listed Out or IR are automatically excluded."],
      cta: "Scan<br/>Props ↓",
      rgbLight: [244, 243, 239],
      rgbAccent: [164, 138, 255],
      rgbAura1: [226, 218, 255],
      rgbAura2: [139, 124, 255],
      speed: 0.0032,
    },
    news: {
      sub: "Intelligence Briefings",
      kicker: "DIMENSION 05 · REAL-TIME TEAM &amp; INJURY WIRE",
      lines: [
        "Curated <em>beat</em> news",
        "linked directly to",
        "tonight's <em>matchups</em>.",
      ],
      lead: "Official ESPN league wires filtered by sport and cross-tagged to active teams on tonight's slate so injury and lineup context sits one click away.",
      p1: ["01 / WIRE", "Team Matched", "Filter between slate-matched stories or full league feeds."],
      p2: ["02 / CONTEXT", "Drawer Synced", "Every matchup drawer carries its own team news stream."],
      cta: "Read<br/>Wire ↓",
      rgbLight: [244, 243, 239],
      rgbAccent: [120, 160, 255],
      rgbAura1: [220, 232, 255],
      rgbAura2: [100, 140, 255],
      speed: 0.0024,
    },
  };

  let activeDim = "all";
  let targetCfg = DIMENSIONS.all;
  const curLight = [...DIMENSIONS.all.rgbLight];
  const curAccent = [...DIMENSIONS.all.rgbAccent];
  const curAura1 = [...DIMENSIONS.all.rgbAura1];
  const curAura2 = [...DIMENSIONS.all.rgbAura2];
  let curSpeed = DIMENSIONS.all.speed;

  // 1. Scroll Progress + Smooth Hero Parallax
  const progressEl = document.getElementById("scroll-progress");
  const heroEl = document.getElementById("aleph-hero");
  let scrollY = window.scrollY || 0;
  let ticking = false;

  function updateScroll() {
    ticking = false;
    const maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const pct = Math.min(1, Math.max(0, scrollY / maxScroll));
    if (progressEl) progressEl.style.transform = `scaleX(${pct})`;
    if (heroEl && !prefersReduced) {
      const heroShift = Math.min(1, scrollY / 520);
      heroEl.style.setProperty("--hero-shift", heroShift.toFixed(4));
    }
  }

  window.addEventListener(
    "scroll",
    () => {
      scrollY = window.scrollY || 0;
      if (!ticking) {
        ticking = true;
        requestAnimationFrame(updateScroll);
      }
    },
    { passive: true }
  );
  updateScroll();

  // 2. Dimensional Shift Controller
  let shiftTimer = null;
  function setDimension(dimKey, withPortal) {
    const key = DIMENSIONS[dimKey] ? dimKey : "all";
    if (key === activeDim && withPortal) return;
    activeDim = key;
    targetCfg = DIMENSIONS[key];
    document.body.setAttribute("data-dimension", key);

    if (withPortal && !prefersReduced) {
      document.body.classList.remove("dimension-shifting");
      void document.body.offsetWidth;
      document.body.classList.add("dimension-shifting");
      clearTimeout(shiftTimer);
      shiftTimer = setTimeout(() => {
        document.body.classList.remove("dimension-shifting");
      }, 650);
    }

    const subEl = document.getElementById("brand-dimension-tag");
    const kickerEl = document.getElementById("hero-kicker-text");
    const displayEl = document.getElementById("hero-display");
    const leadEl = document.getElementById("hero-lead-text");
    const ctaEl = document.getElementById("circle-cta-text");

    if (subEl) subEl.textContent = targetCfg.sub;
    if (kickerEl) kickerEl.innerHTML = targetCfg.kicker;
    if (leadEl) leadEl.innerHTML = targetCfg.lead;
    if (ctaEl) ctaEl.innerHTML = targetCfg.cta;

    const p1 = [
      document.getElementById("pillar-1-idx"),
      document.getElementById("pillar-1-name"),
      document.getElementById("pillar-1-desc"),
    ];
    const p2 = [
      document.getElementById("pillar-2-idx"),
      document.getElementById("pillar-2-name"),
      document.getElementById("pillar-2-desc"),
    ];
    p1.forEach((el, i) => { if (el) el.innerHTML = targetCfg.p1[i]; });
    p2.forEach((el, i) => { if (el) el.innerHTML = targetCfg.p2[i]; });

    if (displayEl) {
      displayEl.innerHTML = targetCfg.lines
        .map((l) => `<span class="reveal-line"><span>${l}</span></span>`)
        .join("");
    }

    updateMarqueeFromCards();
  }

  document.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-view]");
    if (!trigger) return;
    const view = trigger.getAttribute("data-view");
    if (view) setDimension(view, true);
  });

  const nav = document.querySelector(".nav-pills");
  if (nav) {
    new MutationObserver(() => {
      const act = nav.querySelector(".nav-pill.active");
      const v = act && act.getAttribute("data-view");
      if (v && v !== activeDim) setDimension(v, true);
    }).observe(nav, { subtree: true, attributes: true, attributeFilter: ["class"] });
  }

  // 3. Morphing 3D Fibonacci Sphere Canvas (Smooth Color & Speed Lerp)
  const canvas = document.getElementById("aleph-sphere");
  if (canvas) {
    const ctx = canvas.getContext("2d");
    let w = 0;
    let h = 0;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let mx = 0;
    let my = 0;
    let tx = 0;
    let ty = 0;

    const N = 480;
    const pts = [];
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < N; i++) {
      const y = 1 - (i / (N - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      pts.push({ x: Math.cos(theta) * r, y, z: Math.sin(theta) * r });
    }

    function resize() {
      const rect = canvas.parentElement.getBoundingClientRect();
      w = Math.max(260, rect.width);
      h = Math.max(260, rect.height);
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    window.addEventListener("resize", resize);
    window.addEventListener(
      "pointermove",
      (e) => {
        tx = (e.clientX / window.innerWidth - 0.5) * 0.7;
        ty = (e.clientY / window.innerHeight - 0.5) * 0.7;
      },
      { passive: true }
    );
    resize();

    function lerpArr(cur, dst, t) {
      for (let i = 0; i < 3; i++) cur[i] += (dst[i] - cur[i]) * t;
    }

    let angle = 0;
    function render() {
      ctx.clearRect(0, 0, w, h);
      mx += (tx - mx) * 0.05;
      my += (ty - my) * 0.05;
      lerpArr(curLight, targetCfg.rgbLight, 0.06);
      lerpArr(curAccent, targetCfg.rgbAccent, 0.06);
      lerpArr(curAura1, targetCfg.rgbAura1, 0.06);
      lerpArr(curAura2, targetCfg.rgbAura2, 0.06);
      curSpeed += (targetCfg.speed - curSpeed) * 0.06;

      const cx = w * 0.5;
      const cy = h * 0.5;
      const radius = Math.min(w, h) * 0.37;

      const aura = ctx.createRadialGradient(
        cx - radius * 0.25,
        cy - radius * 0.28,
        radius * 0.08,
        cx,
        cy,
        radius * 1.18
      );
      aura.addColorStop(0, `rgba(${curAura1.map(Math.round).join(",")}, 0.24)`);
      aura.addColorStop(0.4, `rgba(${curAura2.map(Math.round).join(",")}, 0.17)`);
      aura.addColorStop(0.75, `rgba(${curAccent.map(Math.round).join(",")}, 0.06)`);
      aura.addColorStop(1, "rgba(7, 7, 9, 0)");
      ctx.fillStyle = aura;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 1.18, 0, Math.PI * 2);
      ctx.fill();

      const rotY = angle + mx + scrollY * 0.0018;
      const rotX = 0.28 + my + scrollY * 0.0008;
      const cosY = Math.cos(rotY);
      const sinY = Math.sin(rotY);
      const cosX = Math.cos(rotX);
      const sinX = Math.sin(rotX);

      const lr = curLight.map(Math.round).join(",");
      const ar = curAccent.map(Math.round).join(",");

      for (let i = 0; i < pts.length; i++) {
        const p = pts[i];
        const x1 = p.x * cosY - p.z * sinY;
        const z1 = p.z * cosY + p.x * sinY;
        const y2 = p.y * cosX - z1 * sinX;
        const z2 = z1 * cosX + p.y * sinX;

        const depth = (z2 + 1) * 0.5;
        const px = cx + x1 * radius;
        const py = cy + y2 * radius;
        const alpha = 0.08 + depth * 0.74;
        const dotR = 0.85 + depth * 1.6;

        ctx.fillStyle =
          depth > 0.66
            ? `rgba(${lr}, ${alpha.toFixed(3)})`
            : `rgba(${ar}, ${(alpha * 0.88).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(px, py, dotR, 0, Math.PI * 2);
        ctx.fill();
      }

      if (!prefersReduced) {
        angle += curSpeed;
        requestAnimationFrame(render);
      }
    }
    render();
  }

  // 4. Scroll-Reveal Choreography for Dynamic Cards & Sections
  const contentRoot = document.getElementById("content-root");
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.05, rootMargin: "0px 0px -20px 0px" }
  );

  function wireReveals() {
    if (!contentRoot) return;
    const targets = contentRoot.querySelectorAll(
      ".section-block, .game-card, .prop-card, .news-card"
    );
    targets.forEach((el, idx) => {
      if (!el.classList.contains("reveal-ready")) {
        el.classList.add("reveal-ready");
        el.style.setProperty("--stagger", `${Math.min((idx % 12) * 45, 360)}ms`);
        observer.observe(el);
      }
    });
    updateMarqueeFromCards();
  }

  // 5. Cursor Spotlight Sheen on Cards
  document.addEventListener(
    "pointermove",
    (e) => {
      const card = e.target.closest(".game-card, .prop-card, .news-card, .pillar-card");
      if (!card) return;
      const r = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`);
      card.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`);
    },
    { passive: true }
  );

  // 6. Dimension-Aware Kinetic Marquee
  let lastMqKey = "";
  function updateMarqueeFromCards() {
    const mq = document.getElementById("studio-marquee");
    if (!mq) return;
    const cards = [...document.querySelectorAll("#content-root .game-card")];
    const filtered =
      activeDim === "NBA" || activeDim === "NHL" || activeDim === "NFL"
        ? cards.filter((c) => (c.querySelector(".sport-badge")?.textContent?.trim() || "") === activeDim)
        : cards;
    if (!filtered.length) return;
    const mqKey = `${activeDim}:${filtered.length}`;
    if (mqKey === lastMqKey) return;

    const items = [];
    filtered.slice(0, 10).forEach((c) => {
      const badge = c.querySelector(".sport-badge")?.textContent?.trim() || "";
      const names = [...c.querySelectorAll(".team-name")].map((n) => n.textContent.trim());
      const pcts = [...c.querySelectorAll(".win-pct")].map((p) => p.textContent.trim());
      if (names.length === 2 && pcts.length === 2) {
        items.push(`${badge} · ${names[0]} ${pcts[0]} / ${names[1]} ${pcts[1]}`);
      }
    });
    if (items.length) {
      const html = items.map((t) => `<span>${t}</span><span class="mq-dot"></span>`).join("");
      mq.innerHTML = html + html;
      lastMqKey = mqKey;
    }
  }

  if (contentRoot) {
    const mo = new MutationObserver(() => {
      requestAnimationFrame(wireReveals);
    });
    mo.observe(contentRoot, { childList: true, subtree: true });
    wireReveals();
  }
})();
