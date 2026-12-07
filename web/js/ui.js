/* ==========================================================================
   VELO PICKS — ARENA UI
   Presentation only: Athens clock, card reveals, header state, keyboard.
   app.js owns the data, filters and the matchup drawer.
   ========================================================================== */
(() => {
  "use strict";
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ── Athens clock ─────────────────────────────────────────────────────── */
  const clock = document.getElementById("athens-clock");
  function tick() {
    if (!clock) return;
    try {
      const t = new Date().toLocaleTimeString("en-GB", {
        timeZone: "Europe/Athens", hour: "2-digit", minute: "2-digit", hour12: false,
      });
      clock.textContent = `ATHENS ${t}`;
    } catch { /* ignore */ }
  }
  tick();
  setInterval(tick, 20000);

  /* ── header state on scroll ───────────────────────────────────────────── */
  const bar = document.getElementById("topbar");
  let lastY = -1;
  function onScroll() {
    const y = window.scrollY || 0;
    if ((y > 12) !== (lastY > 12)) bar.classList.toggle("is-stuck", y > 12);
    lastY = y;
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* ── card reveals ─────────────────────────────────────────────────────── */
  const io = "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
        entries.forEach((en) => {
          if (!en.isIntersecting) return;
          en.target.classList.add("is-in");
          io.unobserve(en.target);
        });
      }, { threshold: 0.08, rootMargin: "0px 0px -6% 0px" })
    : null;

  const CARD = ".game-card, .prop-card, .news-card, .league-head";
  function decorate(root) {
    (root || document).querySelectorAll(CARD).forEach((el, i) => {
      if (el.dataset.revealed) return;
      el.dataset.revealed = "1";
      if (reduce || !io) return;
      el.classList.add("reveal");
      el.style.transitionDelay = `${Math.min(i % 8, 7) * 40}ms`;
      io.observe(el);
    });
  }

  document.addEventListener("DOMContentLoaded", () => decorate());
  new MutationObserver(() => decorate()).observe(document.body, { childList: true, subtree: true });

  /* ── brand is a button ────────────────────────────────────────────────── */
  const brand = document.querySelector(".brand");
  if (brand) {
    brand.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); brand.click(); }
    });
  }

  /* ── ⌘K / ctrl-K focuses the search field ─────────────────────────────── */
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      document.getElementById("search-input")?.focus();
    }
  });
})();
