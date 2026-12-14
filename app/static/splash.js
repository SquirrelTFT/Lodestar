/* Lodestar: the intro.
   The compass spins and zooms in on its maroon centre until that dot fills the screen, then the maroon fades
   away into the home page. It plays once each time the app opens (index.html decides that before the first paint,
   from the page address, the reduced-motion setting and sessionStorage), and any click, tap or key skips it. */
(() => {
  "use strict";

  const SEEN = "lodestar.splash";
  const FADE_IN_MS = 450;     // the star appears, drifting slowly
  const ZOOM_MS = 1750;       // the spin and the zoom
  const FADE_OUT_MS = 480;    // the maroon dissolves into the page
  const SKIP_FADE_MS = 220;
  const SPIN_DEGREES = 540;
  const FAILSAFE_MS = 6500;   // if frames never arrive (a hidden window), the screen must still clear

  const splash = document.getElementById("splash");
  if (!splash) return;

  const root = document.documentElement;
  const star = document.getElementById("splash-star");
  const dot = document.getElementById("splash-dot");
  const mark = document.getElementById("splash-mark");

  function finish() {
    splash.remove();
    window.removeEventListener("keydown", skip, true);
  }

  if (root.classList.contains("no-splash") || !star || !dot || !mark || !window.requestAnimationFrame) {
    finish();
    return;
  }
  try { sessionStorage.setItem(SEEN, "1"); } catch { /* blocked: it plays again next load, which is fine */ }

  const clamp01 = (x) => Math.min(1, Math.max(0, x));
  const easeOut = (x) => 1 - (1 - x) ** 3;
  const easeInOut = (x) => 0.5 - Math.cos(Math.PI * x) / 2;

  /* How far to scale so the dot, however big the window, covers every corner. The zoom is exponential, so it
     feels steady instead of racing at the end. */
  function zoomDepth() {
    const unit = mark.getBoundingClientRect().width / 64;
    const dotPixels = Number(dot.getAttribute("r")) * unit;
    const reach = Math.hypot(window.innerWidth, window.innerHeight) / 2 + 48;
    return Math.log(Math.max(reach / dotPixels, 2));
  }

  const depth = zoomDepth();
  const spinMs = FADE_IN_MS + ZOOM_MS;
  let begun = null;
  let skippedAt = null;
  let opacityAtSkip = 1;

  function draw(elapsed) {
    const rise = easeOut(clamp01(elapsed / FADE_IN_MS));
    const zoom = clamp01((elapsed - FADE_IN_MS * 0.55) / ZOOM_MS);
    const scale = (0.86 + 0.14 * rise) * Math.exp(depth * zoom ** 1.9);
    const turn = SPIN_DEGREES * easeInOut(clamp01(elapsed / spinMs));
    star.setAttribute("transform", `translate(32 32) rotate(${turn.toFixed(2)}) scale(${scale.toFixed(4)}) translate(-32 -32)`);
    mark.style.opacity = String(rise);
  }

  function frame(now) {
    if (begun === null) begun = now;
    const elapsed = now - begun;

    if (skippedAt !== null) {
      const q = clamp01((now - skippedAt) / SKIP_FADE_MS);
      splash.style.opacity = String(opacityAtSkip * (1 - q));
      if (q >= 1) return finish();
    } else if (elapsed < spinMs) {
      draw(elapsed);
    } else {
      draw(spinMs);
      const q = clamp01((elapsed - spinMs) / FADE_OUT_MS);
      splash.style.background = "#8c2234"; // exactly the dot's colour, so there is no seam as it dissolves
      splash.style.opacity = String(1 - easeOut(q));
      if (q >= 1) return finish();
    }
    requestAnimationFrame(frame);
  }

  function skip() {
    if (skippedAt !== null) return;
    skippedAt = performance.now();
    opacityAtSkip = Number(splash.style.opacity || 1);
  }

  splash.addEventListener("pointerdown", skip);
  window.addEventListener("keydown", skip, true);
  setTimeout(finish, FAILSAFE_MS);
  draw(0);
  requestAnimationFrame(frame);
})();
