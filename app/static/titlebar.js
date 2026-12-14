/* Lodestar: the custom title bar.

   Shown only inside Lodestar's own window (app/shell.py), which has no frame of its own. In a browser tab or the
   Edge or Chrome app window nothing here runs and nothing moves. The window asks for it with ?shell=1 in its
   address; that is remembered for the rest of the visit in sessionStorage so a reload or a trip to /?splash=1
   keeps the bar.

   This file loads first, before anything is painted, so the page already has its 40px of room at the top and
   nothing jumps. The buttons talk to the window through pywebview's small bridge (window.pywebview.api), which
   offers only: minimize, toggle_maximize, is_maximized, close, bounds, set_bounds and open_external.

   A frameless window cannot be resized from its edges, so thin handles around the page do it: they read the
   window's size when a drag starts and then ask for a new size and position as the pointer moves. */
(() => {
  "use strict";

  const KEY = "lodestar.shell";
  const MIN_WIDTH = 960;   // keep in step with MIN_SIZE in app/shell.py
  const MIN_HEIGHT = 640;
  const root = document.documentElement;

  let inShell = /[?&]shell=1(&|$)/.test(location.search);
  try {
    if (inShell) sessionStorage.setItem(KEY, "1");
    else inShell = sessionStorage.getItem(KEY) === "1";
  } catch (_) { /* storage blocked: the address flag alone decides */ }
  if (!inShell) return;

  root.classList.add("has-titlebar");

  /* ------------------------------------------------------------------ the bridge */

  let apiPromise = null;
  function whenApi() {
    if (!apiPromise) {
      apiPromise = new Promise((resolve) => {
        const have = () => (window.pywebview && window.pywebview.api ? window.pywebview.api : null);
        const now = have();
        if (now) { resolve(now); return; }
        window.addEventListener("pywebviewready", () => resolve(have()), { once: true });
      });
    }
    return apiPromise;
  }
  const ask = (name, ...args) => whenApi().then((api) => (api && typeof api[name] === "function" ? api[name](...args) : null))
    .catch((error) => { console.error(`window ${name} failed`, error); return null; });

  /* ------------------------------------------------------------------ links to other sites */

  function openOutside(href) {
    let url;
    try { url = new URL(href, location.href); } catch (_) { return false; }
    if ((url.protocol !== "https:" && url.protocol !== "http:") || url.origin === location.origin) return false;
    ask("open_external", url.href);
    return true;
  }

  /* A page of another site must never load in this window: the bridge would come along with it. */
  document.addEventListener("click", (event) => {
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (link && openOutside(link.href)) event.preventDefault();
  }, true);
  document.addEventListener("auxclick", (event) => {
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (link && openOutside(link.href)) event.preventDefault();
  }, true);
  window.open = (target) => { if (typeof target === "string" || target instanceof URL) openOutside(String(target)); return null; };

  /* ------------------------------------------------------------------ state */

  function setMaximized(on) {
    root.classList.toggle("tb-maximized", !!on);
    const button = document.getElementById("tb-max");
    if (button) {
      button.setAttribute("aria-label", on ? "Restore" : "Maximize");
      button.dataset.state = on ? "maximized" : "normal";
    }
  }

  const later = (fn, ms) => { let timer = 0; return () => { clearTimeout(timer); timer = setTimeout(fn, ms); }; };
  const refreshMaximized = () => ask("is_maximized").then((on) => { if (typeof on === "boolean") setMaximized(on); });

  function toggleMaximized() {
    return ask("toggle_maximize").then((on) => { if (typeof on === "boolean") setMaximized(on); });
  }

  /* ------------------------------------------------------------------ the bar */

  function syncTitle() {
    const parts = document.title.split(" - ");
    const name = document.getElementById("tb-name");
    const page = document.getElementById("tb-page");
    if (name) name.textContent = parts[parts.length - 1] || "Lodestar";
    if (page) page.textContent = parts.length > 1 ? parts.slice(0, -1).join(" - ") : "";
  }

  function wireBar() {
    const on = (id, fn) => { const node = document.getElementById(id); if (node) node.addEventListener("click", fn); };
    on("tb-min", () => ask("minimize"));
    on("tb-max", toggleMaximized);
    on("tb-close", () => ask("close"));

    const drag = document.querySelector("#titlebar .tb-drag");
    if (drag) drag.addEventListener("dblclick", toggleMaximized);

    syncTitle();
    const title = document.querySelector("title");
    if (title) new MutationObserver(syncTitle).observe(title, { childList: true, characterData: true, subtree: true });

    window.addEventListener("resize", later(refreshMaximized, 200));
    refreshMaximized();
  }

  /* ------------------------------------------------------------------ resize handles */

  const EDGES = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

  function newBounds(edge, start, dx, dy) {
    let { x, y, width, height } = start;
    if (edge.includes("e")) width = start.width + dx;
    if (edge.includes("s")) height = start.height + dy;
    if (edge.includes("w")) { width = start.width - dx; }
    if (edge.includes("n")) { height = start.height - dy; }
    width = Math.max(MIN_WIDTH, width);
    height = Math.max(MIN_HEIGHT, height);
    // The edge being dragged moves; the opposite one stays where it was.
    if (edge.includes("w")) x = start.x + start.width - width;
    if (edge.includes("n")) y = start.y + start.height - height;
    return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) };
  }

  function makeGrip(edge) {
    const grip = document.createElement("div");
    grip.className = `tb-grip tb-grip-${edge}`;
    grip.dataset.edge = edge;
    grip.setAttribute("aria-hidden", "true");

    let drag = null;
    let wanted = null;
    let sending = false;

    function flush() {
      if (sending || !wanted) return;
      const next = wanted;
      wanted = null;
      sending = true;
      ask("set_bounds", next.x, next.y, next.width, next.height).finally(() => { sending = false; flush(); });
    }

    grip.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || root.classList.contains("tb-maximized")) return;
      event.preventDefault();
      try { grip.setPointerCapture(event.pointerId); } catch (_) { /* the pointer is gone already */ }
      const mine = { id: event.pointerId, sx: event.screenX, sy: event.screenY, start: null, scale: 1 };
      drag = mine;
      ask("bounds").then((bounds) => {
        if (drag !== mine || !bounds || !bounds.width) return;
        // The window may count in device pixels while the page counts in CSS pixels; their ratio says which.
        mine.scale = Math.min(4, Math.max(0.5, bounds.width / Math.max(1, window.innerWidth))) || 1;
        mine.start = bounds;
      });
    });
    grip.addEventListener("pointermove", (event) => {
      if (!drag || drag.id !== event.pointerId || !drag.start) return;
      wanted = newBounds(edge, drag.start, (event.screenX - drag.sx) * drag.scale, (event.screenY - drag.sy) * drag.scale);
      flush();
    });
    const stop = (event) => {
      if (drag && drag.id === event.pointerId) drag = null;
    };
    grip.addEventListener("pointerup", stop);
    grip.addEventListener("pointercancel", stop);
    return grip;
  }

  function addGrips() {
    const holder = document.createDocumentFragment();
    for (const edge of EDGES) holder.appendChild(makeGrip(edge));
    document.body.appendChild(holder);
  }

  function start() {
    wireBar();
    addGrips();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, { once: true });
  else start();
})();
