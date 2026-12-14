/* Pace: your souls through a match against what is typical at your rank, and where you start to fall behind.
   Fills the Coach tab's #coach-pace slot. The server decides everything (GET /api/pace/{id}); this file only draws it.
   The curve is fetched when the Coach tab is first opened, not on every analysis, because it costs two API calls.
   Every label goes in through textContent. */
(() => {
  "use strict";
  const { $, el, svg, icon, getJson, ApiError, fmtInt } = window.DLC;

  const slot = $("#coach-pace");
  const panel = $("#panel-coach");
  if (!slot || !panel) return;

  const DAYS = [30, 60, 90];
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const ui = { report: null, base: null, hero: "", days: 30, data: null, loadedKey: null, token: 0, body: null, error: null };

  /* ------------------------------------------------------------------ words and numbers */

  const souls = (n) => fmtInt(Math.round(n));
  const kay = (v) => {
    const a = Math.abs(v);
    if (a < 1000) return String(Math.round(v));
    const k = v / 1000;
    return `${Number.isInteger(k) || a >= 10000 ? Math.round(k) : k.toFixed(1)}k`;
  };
  const gapText = (n) => (n < 0 ? `${souls(-n)} under` : n > 0 ? `${souls(n)} over` : "level");
  const minus = (n) => (n < 0 ? `−${souls(-n)}` : n > 0 ? `+${souls(n)}` : "0");

  function niceTicks(lo, hi, count) {
    const charts = window.DLC.charts;
    if (charts && charts.niceTicks) return charts.niceTicks(lo, hi, count);
    const step = Math.max(1, Math.ceil((hi - lo) / count / 1000) * 1000);
    const out = [];
    for (let v = Math.floor(lo / step) * step; v <= hi + step / 2; v += step) out.push(v);
    return out;
  }

  /* ------------------------------------------------------------------ the chart */

  function chart(data) {
    const pts = data.points;
    const bracket = ui.report && ui.report.compare ? ui.report.compare.bracket : "your rank";
    const plot = el("div", { class: "chart-plot pace-plot" });
    const tip = el("div", { class: "chart-tip", hidden: true });
    const idle = "Hover over the chart, or focus it and use the arrow keys, to read any point.";
    const readout = el("p", { class: "pace-readout", "aria-live": "polite", text: idle });
    let active = -1;

    const figure = el("figure", { class: "chart pace-figure" },
      el("figcaption", { class: "sr-only" }, `Your souls and typical souls at ${bracket} across the match. ${data.sentence}`),
      el("ul", { class: "chart-legend", "aria-label": "Legend" },
        el("li", null, el("i", { class: "pace-key you" }), "You"),
        el("li", null, el("i", { class: "pace-key rank" }), `Typical at ${bracket}`),
        data.fall_behind ? el("li", null, el("i", { class: "pace-key mark" }), "Where you fall behind") : null),
      plot, readout,
      el("details", { class: "chart-table" },
        el("summary", null, "View as a table"),
        el("div", { class: "chart-table-wrap" },
          el("table", null,
            el("caption", { class: "sr-only" }, "Souls by share of the match"),
            el("thead", null, el("tr", null, ["Match played", "You", "Typical", "Gap", "Counts as behind"].map((h) => el("th", { scope: "col" }, h)))),
            el("tbody", null, pts.map((p) => el("tr", null,
              el("th", { scope: "row" }, `${p.pct}%`), el("td", null, souls(p.you)), el("td", null, souls(p.rank)),
              el("td", null, minus(p.gap)), el("td", null, p.behind ? "Yes" : "No"))))))));

    function say(i) {
      const p = pts[i];
      readout.textContent = `At ${p.pct}% of the match you have ${souls(p.you)} souls and typical is ${souls(p.rank)}: ${gapText(p.gap)}${p.behind ? ", which counts as behind" : ""}.`;
    }

    function draw(width) {
      const H = width < 480 ? 236 : 288;
      const m = { l: 46, r: 56, t: 34, b: 50 };  // the right margin holds the line labels
      const xLo = pts[0].pct, xHi = pts[pts.length - 1].pct;
      const values = pts.flatMap((p) => [p.you, p.rank]);
      const low = Math.min(...values);  // souls are never below zero; a tiny dip from averaging must not add a blank band
      const ticks = niceTicks(low < -500 ? low : 0, Math.max(...values), 4);
      const y0 = ticks[0], y1 = ticks[ticks.length - 1];
      const px = (x) => m.l + ((x - xLo) / (xHi - xLo || 1)) * (width - m.l - m.r);
      const py = (y) => H - m.b - ((y - y0) / (y1 - y0 || 1)) * (H - m.t - m.b);

      const root = svg("svg", {
        viewBox: `0 0 ${width} ${H}`, width, height: H, class: "chart-svg pace-svg", role: "img", tabindex: "0",
        "aria-label": `Souls through the match. ${data.sentence} Use the left and right arrow keys to move through the points.`,
      });

      for (const t of ticks) {
        root.append(svg("line", { class: "ch-grid", x1: m.l, x2: width - m.r, y1: py(t), y2: py(t) }),
          svg("text", { class: "ch-tick", x: m.l - 8, y: py(t) + 4, "text-anchor": "end" }, kay(t)));
      }
      const every = width < 420 ? 2 : 1;
      pts.filter((p) => p.pct % 20 === 0).forEach((p, i) => {
        if (i % every) return;
        root.append(svg("text", { class: "ch-tick", x: px(p.pct), y: H - m.b + 18, "text-anchor": "middle" }, `${p.pct}%`));
      });
      root.append(svg("text", { class: "ch-tick pace-axis", x: (m.l + width - m.r) / 2, y: H - 8, "text-anchor": "middle" }, "Share of the match played"));

      // the gap between the two lines: red where you are under typical, green where you are over
      for (let i = 0; i < pts.length - 1; i++) {
        const a = pts[i], b = pts[i + 1];
        const da = a.gap, db = b.gap;
        const x0 = px(a.pct), x1 = px(b.pct);
        const wash = (d, tone) => root.append(svg("path", { class: `ch-wash ${tone}`, d }));
        if (da * db >= 0) {
          wash(`M${x0} ${py(a.you)}L${x1} ${py(b.you)}L${x1} ${py(b.rank)}L${x0} ${py(a.rank)}Z`, da + db < 0 ? "bad" : "good");
        } else {
          const t = da / (da - db);
          const xc = x0 + t * (x1 - x0);
          const yc = py(a.rank + t * (b.rank - a.rank));
          wash(`M${x0} ${py(a.you)}L${xc} ${yc}L${x0} ${py(a.rank)}Z`, da < 0 ? "bad" : "good");
          wash(`M${xc} ${yc}L${x1} ${py(b.you)}L${x1} ${py(b.rank)}Z`, db < 0 ? "bad" : "good");
        }
      }

      const path = (key) => pts.map((p, i) => `${i ? "L" : "M"}${px(p.pct).toFixed(1)} ${py(p[key]).toFixed(1)}`).join("");
      root.append(svg("path", { class: "pace-line rank", d: path("rank") }), svg("path", { class: "pace-line you", d: path("you") }));

      // direct labels to the right of each line's end, pushed apart when the two ends are close
      const last = pts[pts.length - 1];
      let yYou = py(last.you), yRank = py(last.rank);
      if (Math.abs(yYou - yRank) < 16) {
        const push = (16 - Math.abs(yYou - yRank)) / 2;
        if (yYou <= yRank) { yYou -= push; yRank += push; } else { yYou += push; yRank -= push; }
      }
      const lx = px(last.pct) + 10;
      root.append(
        svg("circle", { class: "pace-dot rank", cx: px(last.pct), cy: py(last.rank), r: 4 }),
        svg("circle", { class: "pace-dot you", cx: px(last.pct), cy: py(last.you), r: 4.5 }),
        svg("text", { class: "pace-label you", x: lx, y: yYou + 4, "text-anchor": "start" }, "You"),
        svg("text", { class: "pace-label rank", x: lx, y: yRank + 4, "text-anchor": "start" }, "Typical"));

      // where you fall behind
      const fb = data.fall_behind;
      if (fb) {
        const x = px(fb.pct);
        const right = x > (m.l + width - m.r) * 0.55;
        root.append(
          svg("line", { class: "pace-mark", x1: x, x2: x, y1: m.t - 4, y2: H - m.b }),
          svg("circle", { class: "pace-mark-dot", cx: x, cy: py(fb.you), r: 6 }),
          svg("text", { class: "pace-mark-label", x: x + (right ? -7 : 7), y: m.t - 10, "text-anchor": right ? "end" : "start" },
            fb.pct === 0 ? "Behind from the start" : `Falls behind at ${fb.pct}%`));
      }

      const cross = svg("line", { class: "ch-cross", y1: m.t, y2: H - m.b, visibility: "hidden" });
      const dotYou = svg("circle", { class: "pace-dot you", r: 4.5, visibility: "hidden" });
      const dotRank = svg("circle", { class: "pace-dot rank", r: 4, visibility: "hidden" });
      root.append(cross, dotRank, dotYou);

      function show(index, pointerY) {
        active = Math.max(0, Math.min(pts.length - 1, index));
        const p = pts[active];
        const x = px(p.pct);
        cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
        dotYou.setAttribute("cx", x); dotYou.setAttribute("cy", py(p.you)); dotYou.setAttribute("visibility", "visible");
        dotRank.setAttribute("cx", x); dotRank.setAttribute("cy", py(p.rank)); dotRank.setAttribute("visibility", "visible");
        tip.replaceChildren(
          el("div", { class: "tip-head" }, `${p.pct}% of the match`),
          el("div", { class: "tip-row" }, el("i", { class: "key tone-you" }), el("b", null, souls(p.you)), el("span", null, "You")),
          el("div", { class: "tip-row" }, el("i", { class: "key tone-team" }), el("b", null, souls(p.rank)), el("span", null, "Typical")),
          el("div", { class: "tip-row pace-tip-gap" }, el("b", null, minus(p.gap)), el("span", null, p.behind ? "Behind" : "Gap")));
        tip.hidden = false;
        const room = plot.clientWidth, w = tip.offsetWidth;
        tip.style.left = `${Math.max(4, Math.min(room - w - 4, x + 14 > room - w ? x - w - 14 : x + 14))}px`;
        tip.style.top = `${Math.max(0, (pointerY === undefined ? m.t : pointerY - 24))}px`;
        say(active);
      }
      const hide = () => {
        cross.setAttribute("visibility", "hidden"); dotYou.setAttribute("visibility", "hidden");
        dotRank.setAttribute("visibility", "hidden"); tip.hidden = true;
      };
      const nearest = (clientX) => {
        const at = clientX - root.getBoundingClientRect().left;
        let best = 0;
        pts.forEach((p, i) => { if (Math.abs(px(p.pct) - at) < Math.abs(px(pts[best].pct) - at)) best = i; });
        return best;
      };
      const point = (e) => show(nearest(e.clientX), e.clientY - root.getBoundingClientRect().top);
      root.addEventListener("pointermove", point);
      root.addEventListener("pointerdown", point);
      root.addEventListener("pointerleave", hide);
      root.addEventListener("focus", () => show(active < 0 ? pts.length - 1 : active));
      root.addEventListener("blur", hide);
      root.addEventListener("keydown", (e) => {
        const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : e.key === "Home" ? -1e9 : e.key === "End" ? 1e9 : 0;
        if (step) { e.preventDefault(); show((active < 0 ? pts.length - 1 : active) + step); }
      });

      plot.replaceChildren(root, tip);
    }

    let drawnAt = 0;
    const run = (w) => { if (w > 0 && Math.abs(w - drawnAt) >= 1) { drawnAt = w; draw(w); } };
    if (typeof ResizeObserver === "function") new ResizeObserver((entries) => run(entries[0].contentRect.width)).observe(plot);
    else window.addEventListener("resize", () => run(plot.clientWidth));
    queueMicrotask(() => run(plot.clientWidth));
    return figure;
  }

  /* ------------------------------------------------------------------ what goes under the controls */

  function stateBlock(iconName, title, text, actions) {
    return el("div", { class: "pace-state" },
      el("span", { class: "ic-chip" }, icon(iconName)),
      el("h3", null, title),
      el("p", null, text),
      actions && actions.length ? el("div", { class: "pace-actions" }, actions) : null);
  }

  function moreDays() {
    const next = DAYS.find((d) => d > ui.days);
    return next
      ? [el("button", { class: "btn btn-ghost", type: "button", onclick: () => setDays(next) }, icon("calendar"), `Look back ${next} days`)]
      : [];
  }

  function facts(data) {
    const fb = data.fall_behind;
    if (!fb) return null;
    return el("p", { class: "pace-facts" },
      `At ${fb.pct}% of the match you had ${souls(fb.you)} souls and typical was ${souls(fb.rank)}, which is ${gapText(fb.gap)}. `,
      `The allowance there is ${souls(fb.allowance)}, so that counts as behind.`);
  }

  function notes(data) {
    const lines = [...(data.notes || [])];
    if (data.games != null) lines.push(`Your games in this window: ${data.games}. Matches in the typical curve: ${data.rank_games == null ? "unknown" : fmtInt(data.rank_games)}.`);
    return el("details", { class: "notes pace-notes" },
      el("summary", null, icon("info"), el("span", null, "How this is worked out")),
      el("ul", null, lines.map((line) => el("li", { text: line }))));
  }

  function bodyFor(data) {
    if (data.status === "not_enough_games") {
      const have = data.games == null ? "Too few games" : `${data.games} ${data.games === 1 ? "game" : "games"}`;
      return stateBlock("clock", "Not enough games yet",
        `${have} in this window, and ${data.needed} are needed before a pattern means anything. Look back further, or play more.`, moreDays());
    }
    if (data.status === "no_data" || data.status === "no_baseline" || data.status === "too_few_points") {
      return stateBlock("alert", "Can't draw the pace curve", data.sentence, moreDays());
    }
    const tone = data.status === "behind" ? "behind" : data.status === "keeps_pace" ? "keeps" : "mixed";
    return el("div", { class: "pace-result" },
      el("p", { class: `pace-sentence ${tone}`, text: data.sentence }),
      facts(data),
      chart(data),
      notes(data));
  }

  /* ------------------------------------------------------------------ loading */

  function tierOf(report) {
    const c = report.compare;
    if (c && isNum(c.min_badge)) return Math.floor(c.min_badge / 10);
    return report.player && report.player.tier;
  }

  function setBody(node) {
    if (ui.body) ui.body.replaceChildren(node);
  }

  function visible() { return !panel.hidden; }

  async function load() {
    const report = ui.report;
    if (!report || !report.player) return;
    const tier = tierOf(report);
    const key = `${report.player.account_id}|${tier}|${ui.hero}|${ui.days}`;
    if (key === ui.loadedKey && ui.data) return;
    const token = ++ui.token;
    ui.body.setAttribute("aria-busy", "true");
    setBody(el("p", { class: "pace-loading" }, icon("clock"), "Comparing your souls with your rank. This asks the Deadlock API twice."));
    try {
      const query = `tier=${tier}&days=${ui.days}${ui.hero ? `&hero_id=${encodeURIComponent(ui.hero)}` : ""}`;
      const data = await getJson(`/api/pace/${report.player.account_id}?${query}`);
      if (token !== ui.token) return;
      ui.data = data; ui.loadedKey = key;
      setBody(bodyFor(data));
    } catch (error) {
      if (token !== ui.token) return;
      ui.data = null; ui.loadedKey = null;
      const err = error instanceof ApiError ? error : new ApiError(0, "Could not load the pace curve.");
      setBody(el("p", { class: "pace-error", role: "alert" }, icon("alert"), err.message, " ",
        el("button", { class: "btn btn-ghost", type: "button", onclick: load }, icon("refresh"), "Try again")));
    } finally {
      if (token === ui.token) ui.body.removeAttribute("aria-busy");
    }
  }

  function setDays(days) {
    ui.days = days;
    syncControls();
    load();
  }

  /* ------------------------------------------------------------------ the tile */

  let daysGroup = null;
  function syncControls() {
    if (!daysGroup) return;
    daysGroup.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.days) === ui.days)));
  }

  function frame(report) {
    const heroes = (report.heroes || []).filter((h) => h && h.hero_id);
    const select = el("select", {
      class: "pace-select", "aria-label": "Hero",
      onchange: (event) => { ui.hero = event.target.value; load(); },
    }, el("option", { value: "" }, "All heroes"),
    heroes.map((h) => el("option", { value: String(h.hero_id), selected: String(h.hero_id) === ui.hero }, h.name || `Hero ${h.hero_id}`)));
    daysGroup = el("div", { class: "seg", role: "group", "aria-label": "How far back" },
      DAYS.map((d) => el("button", { type: "button", class: "seg-btn", "data-days": String(d), "aria-pressed": String(d === ui.days), onclick: () => setDays(d) }, `${d} days`)));
    ui.body = el("div", { class: "pace-body" });
    const bracket = report.compare && report.compare.bracket;
    slot.replaceChildren(el("section", { class: "tile pace", "aria-labelledby": "t-pace" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-pace" }, icon("trend"), "Pace"),
        el("span", { class: "tile-aside", text: bracket ? `Souls through a match, against ${bracket}` : "Souls through a match" })),
      el("div", { class: "pace-controls" }, select, daysGroup),
      ui.body));
  }

  function render(report) {
    if (!report || !report.player || !report.player.account_id) return;
    const base = `${report.player.account_id}|${tierOf(report)}`;
    if (base !== ui.base) { ui.base = base; ui.hero = ""; ui.days = 30; ui.data = null; ui.loadedKey = null; ui.token++; }
    ui.report = report;
    frame(report);
    if (ui.data) setBody(bodyFor(ui.data));
    else setBody(el("p", { class: "pace-loading" }, icon("clock"), "Open this tab to compare your souls with your rank."));
    if (visible()) load();
  }

  // fetch only once the Coach tab is on screen
  new MutationObserver(() => { if (visible() && ui.report && !ui.data) load(); }).observe(panel, { attributes: true, attributeFilter: ["hidden"] });

  window.DLC.register("pace", { render });
})();
