/* Small SVG charts for the feature tabs: a line chart with a hover crosshair and a column chart.
   Specs follow the dataviz rules: 2px lines, 4px rounded column tops, hairline solid grid, dashed reference
   lines, 2px surface rings on markers, a tooltip on hover and keyboard focus, and a table view of the data.
   Every label goes in through textContent. */
(() => {
  "use strict";
  const { el, svg } = window.DLC;

  let uid = 0;
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);

  function niceStep(raw) {
    const power = 10 ** Math.floor(Math.log10(raw));
    const f = raw / power;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * power;
  }

  /** Round tick values that cover [lo, hi]. */
  function niceTicks(lo, hi, count) {
    if (hi === lo) { hi = lo + 1; }
    const step = niceStep((hi - lo) / count);
    const start = Math.floor(lo / step) * step;
    const end = Math.ceil(hi / step) * step;
    const ticks = [];
    for (let v = start; v <= end + step / 2; v += step) ticks.push(Math.round(v / step) * step);
    return ticks;
  }

  /** Call draw(width) once the node has a width, and again whenever that width changes. */
  function onWidth(node, draw) {
    let last = 0;
    const run = (w) => { if (w > 0 && Math.abs(w - last) >= 1) { last = w; draw(w); } };
    if (typeof ResizeObserver === "function") new ResizeObserver((entries) => run(entries[0].contentRect.width)).observe(node);
    else window.addEventListener("resize", () => run(node.clientWidth));
    queueMicrotask(() => run(node.clientWidth));
  }

  function tableView(caption, head, rows) {
    return el("details", { class: "chart-table" },
      el("summary", null, "View as a table"),
      el("div", { class: "chart-table-wrap" },
        el("table", null,
          el("caption", { class: "sr-only" }, caption),
          el("thead", null, el("tr", null, head.map((h) => el("th", { scope: "col" }, h)))),
          el("tbody", null, rows.map((r) => el("tr", null, r.map((c, i) => el(i === 0 ? "th" : "td", i === 0 ? { scope: "row" } : null, c))))))));
  }

  /* You are a solid gold line; everyone else is dashed, so the two read apart even without colour. */
  const keyClass = (s) => `key tone-${s.tone}${s.tone === "you" ? "" : " dash"}`;

  function legend(series) {
    return el("ul", { class: "chart-legend", "aria-label": "Legend" },
      series.map((s) => el("li", null, el("i", { class: keyClass(s) }), s.label)));
  }

  function placeTip(tip, plot, x, y) {
    tip.hidden = false;
    const w = tip.offsetWidth;
    const room = plot.clientWidth;
    tip.style.left = `${Math.max(4, Math.min(room - w - 4, x + 14 > room - w ? x - w - 14 : x + 14))}px`;
    tip.style.top = `${Math.max(0, y)}px`;
  }

  /* ------------------------------------------------------------------ line chart
     options: series [{label, short, tone, points: [{x, y}]}], xTicks [{x, label}], xTip(x), yFormat(v), height,
              area (a gold fade under a single line), diverge (green above zero, red below), zero (force the axis to include 0),
              refs [{y, label}], events [{x, label}], endLabels (name each line where it ends, using its `short`),
              band [toneA, toneB] (shade the gap between two lines), caption, tableHead                              */
  function line(options) {
    const o = { height: 230, zero: true, ...options };
    const series = o.series.filter((s) => s.points.some((p) => isNum(p.y)));
    const xs = [...new Set(series.flatMap((s) => s.points.filter((p) => isNum(p.y)).map((p) => p.x)))].sort((a, b) => a - b);
    const plot = el("div", { class: "chart-plot" });
    const tip = el("div", { class: "chart-tip", hidden: true });
    const wrap = el("figure", { class: "chart" },
      o.caption ? el("figcaption", { class: "sr-only" }, o.caption) : null,
      series.length > 1 ? legend(series) : null,
      plot,
      tableView(o.caption || "Chart data", [o.tableHead || "Time", ...series.map((s) => s.label)],
        xs.map((x) => [o.xTip ? o.xTip(x) : String(x), ...series.map((s) => {
          const p = s.points.find((q) => q.x === x);
          return p && isNum(p.y) ? o.yFormat(p.y) : "";
        })])));
    if (!xs.length) return wrap;

    let active = xs.length - 1;
    let layout = null;

    function draw(width) {
      const H = o.height;
      const endLabels = Boolean(o.endLabels) && series.length > 1 && width >= 520;
      const m = { l: 48, r: endLabels ? 62 : 16, t: 12, b: 28 };
      const ys = series.flatMap((s) => s.points.map((p) => p.y).filter(isNum));
      let lo = Math.min(...ys), hi = Math.max(...ys);
      if (o.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
      if (o.diverge) { const m2 = Math.max(Math.abs(lo), Math.abs(hi)); lo = -m2; hi = m2; }
      const ticks = niceTicks(lo, hi, o.height > 200 ? 4 : 3);
      const y0 = ticks[0], y1 = ticks[ticks.length - 1];
      const xLo = xs[0], xHi = xs[xs.length - 1];
      const px = (x) => m.l + ((x - xLo) / (xHi - xLo || 1)) * (width - m.l - m.r);
      const py = (y) => H - m.b - ((y - y0) / (y1 - y0 || 1)) * (H - m.t - m.b);
      layout = { px, py, m, width, H };

      const root = svg("svg", { viewBox: `0 0 ${width} ${H}`, width, height: H, class: "chart-svg", role: "img", tabindex: "0",
        "aria-label": `${o.caption || "Chart"}. Use the left and right arrow keys to move through the values.` });

      for (const t of ticks) {
        root.append(svg("line", { class: "ch-grid", x1: m.l, x2: width - m.r, y1: py(t), y2: py(t) }),
          svg("text", { class: "ch-tick", x: m.l - 8, y: py(t) + 4, "text-anchor": "end" }, o.yFormat(t)));
      }
      const wanted = o.xTicks || xs.map((x) => ({ x, label: o.xTip ? o.xTip(x) : String(x) }));
      const room = Math.max(1, Math.floor((width - m.l - m.r) / 64));
      const every = Math.ceil(wanted.length / room);
      wanted.filter((_, i) => i % every === 0).forEach((t) => root.append(
        svg("text", { class: "ch-tick", x: px(t.x), y: H - 8, "text-anchor": "middle" }, t.label)));

      for (const ref of o.refs || []) {
        if (!isNum(ref.y)) continue;
        root.append(svg("line", { class: "ch-ref", x1: m.l, x2: width - m.r, y1: py(ref.y), y2: py(ref.y) }),
          svg("text", { class: "ch-ref-label", x: width - m.r, y: py(ref.y) - 6, "text-anchor": "end" }, ref.label));
      }

      if (o.band) {
        const [A, B] = o.band.map((tone) => series.find((q) => q.tone === tone));
        if (A && B) {
          const both = A.points.filter((p) => isNum(p.y) && B.points.some((q) => q.x === p.x && isNum(q.y)));
          if (both.length > 1) {
            const down = both.map((p) => `${px(p.x).toFixed(1)} ${py(p.y).toFixed(1)}`);
            const back = both.slice().reverse().map((p) => `${px(p.x).toFixed(1)} ${py(B.points.find((q) => q.x === p.x).y).toFixed(1)}`);
            root.append(svg("path", { class: "ch-band", d: `M${down.join("L")}L${back.join("L")}Z` }));
          }
        }
      }

      // you are drawn last so your line is never hidden under somebody else's
      const order = [...series.filter((s) => s.tone !== "you"), ...series.filter((s) => s.tone === "you")];
      const ends = [];
      for (const s of order) {
        const pts = s.points.filter((p) => isNum(p.y));
        const d = pts.map((p, i) => `${i ? "L" : "M"}${px(p.x).toFixed(1)} ${py(p.y).toFixed(1)}`).join("");
        if (o.diverge && s === series[0]) {
          const id = `clip${++uid}`;
          const zero = py(0);
          root.append(svg("defs", null,
            svg("clipPath", { id: `${id}a` }, svg("rect", { x: 0, y: 0, width, height: zero })),
            svg("clipPath", { id: `${id}b` }, svg("rect", { x: 0, y: zero, width, height: H - zero }))));
          const fill = `${d}L${px(pts[pts.length - 1].x).toFixed(1)} ${zero}L${px(pts[0].x).toFixed(1)} ${zero}Z`;
          root.append(svg("path", { class: "ch-wash good", d: fill, "clip-path": `url(#${id}a)` }),
            svg("path", { class: "ch-wash bad", d: fill, "clip-path": `url(#${id}b)` }));
        } else if (o.area && series.length === 1) {
          const gid = `fade${++uid}`;
          const base = py(Math.max(y0, 0));
          root.append(svg("defs", null,
            svg("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1, class: `tone-${s.tone}` },
              svg("stop", { offset: "0%", class: "ch-stop top" }), svg("stop", { offset: "100%", class: "ch-stop bottom" }))));
          const area = svg("path", { class: "ch-area", d: `${d}L${px(pts[pts.length - 1].x).toFixed(1)} ${base}L${px(pts[0].x).toFixed(1)} ${base}Z` });
          area.style.fill = `url(#${gid})`;
          root.append(area);
        }
        root.append(svg("path", { class: `ch-line tone-${s.tone}`, d }));
        const last = pts[pts.length - 1];
        root.append(svg("circle", { class: `ch-dot tone-${s.tone}`, cx: px(last.x), cy: py(last.y), r: 4 }));
        ends.push({ s, x: px(last.x), y: py(last.y) });
      }

      if (endLabels) {
        // name each line at its end; lines that finish close together are spread apart, around where they were
        const rows = ends.slice().sort((p, q) => p.y - q.y);
        const was = rows.reduce((t, r) => t + r.y, 0) / rows.length;
        const gap = 15;
        rows.forEach((r, i) => { r.at = i && r.y < rows[i - 1].at + gap ? rows[i - 1].at + gap : r.y; });
        const shift = was - rows.reduce((t, r) => t + r.at, 0) / rows.length;
        const floor = H - m.b - 2, ceil = m.t + 8;
        for (const r of rows) {
          const at = Math.max(ceil, Math.min(floor, r.at + shift));
          root.append(svg("text", { class: `ch-end tone-${r.s.tone}`, x: r.x + 10, y: at + 4 }, r.s.short || r.s.label));
        }
      }

      const cross = svg("line", { class: "ch-cross", y1: m.t, y2: H - m.b, visibility: "hidden" });
      const dots = series.map((s) => svg("circle", { class: `ch-dot tone-${s.tone}`, r: 4, visibility: "hidden" }));
      root.append(cross, ...dots);

      function show(index, pointerY) {
        active = Math.max(0, Math.min(xs.length - 1, index));
        const x = xs[active];
        cross.setAttribute("x1", px(x)); cross.setAttribute("x2", px(x)); cross.setAttribute("visibility", "visible");
        tip.replaceChildren(el("div", { class: "tip-head" }, o.xTip ? o.xTip(x) : String(x)));
        series.forEach((s, i) => {
          const p = s.points.find((q) => q.x === x && isNum(q.y));
          dots[i].setAttribute("visibility", p ? "visible" : "hidden");
          if (!p) return;
          dots[i].setAttribute("cx", px(x)); dots[i].setAttribute("cy", py(p.y));
          tip.append(el("div", { class: "tip-row" }, el("i", { class: keyClass(s) }), el("b", null, o.yFormat(p.y)), el("span", null, s.label)));
        });
        placeTip(tip, plot, px(x), pointerY === undefined ? m.t : Math.max(0, pointerY - 24));
      }
      const hide = () => { cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); tip.hidden = true; };
      const nearest = (clientX) => {
        const box = root.getBoundingClientRect();
        const x = xLo + ((clientX - box.left - m.l) / (width - m.l - m.r || 1)) * (xHi - xLo);
        let best = 0;
        xs.forEach((v, i) => { if (Math.abs(v - x) < Math.abs(xs[best] - x)) best = i; });
        return best;
      };
      root.addEventListener("pointermove", (e) => show(nearest(e.clientX), e.clientY - root.getBoundingClientRect().top));
      root.addEventListener("pointerleave", hide);
      root.addEventListener("focus", () => show(active));
      root.addEventListener("blur", hide);
      root.addEventListener("keydown", (e) => {
        const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : e.key === "Home" ? -1e9 : e.key === "End" ? 1e9 : 0;
        if (step) { e.preventDefault(); show(active + step); }
      });

      // markers for things that happened at a moment (deaths): each has its own roomy hit area
      for (const ev of o.events || []) {
        if (ev.x < xLo || ev.x > xHi) continue;
        const cx = px(ev.x), cy = H - m.b - 7;
        const outline = ev.shape === "diamond" // patches are diamonds, deaths are triangles, so the shape tells them apart
          ? `M${cx} ${cy - 6}L${cx + 6} ${cy}L${cx} ${cy + 6}L${cx - 6} ${cy}Z`
          : `M${cx - 5} ${cy - 5}L${cx + 5} ${cy - 5}L${cx} ${cy + 5}Z`;
        const mark = svg("g", { class: ev.shape === "diamond" ? "ch-event patch" : "ch-event", tabindex: "0", role: "img", "aria-label": ev.label },
          svg("circle", { class: "hit", cx, cy, r: 13 }),
          svg("path", { class: "shape", d: outline }));
        const showEvent = () => { tip.replaceChildren(el("div", { class: "tip-head" }, ev.label)); placeTip(tip, plot, cx, cy - 44); };
        mark.addEventListener("pointerenter", showEvent); mark.addEventListener("focus", showEvent);
        mark.addEventListener("pointerleave", hide); mark.addEventListener("blur", hide);
        root.append(mark);
      }

      plot.replaceChildren(root, tip);
    }
    onWidth(plot, draw);
    return wrap;
  }

  /* ------------------------------------------------------------------ column chart
     options: items [{label, value, tick, tickTone, tip}], refs [{value, label}], yFormat, height, caption     */
  function columns(options) {
    const o = { height: 220, ...options };
    const plot = el("div", { class: "chart-plot" });
    const tip = el("div", { class: "chart-tip", hidden: true });
    const wrap = el("figure", { class: "chart" },
      o.caption ? el("figcaption", { class: "sr-only" }, o.caption) : null,
      plot,
      tableView(o.caption || "Chart data", [o.tableHead || "Game", o.valueLabel || "Value"],
        o.items.map((it) => [it.label, o.yFormat(it.value)])));
    if (!o.items.length) return wrap;

    function draw(width) {
      const H = o.height;
      const m = { l: 44, r: 12, t: 12, b: 30 };
      const refs = (o.refs || []).filter((r) => isNum(r.value));
      const top = Math.max(...o.items.map((i) => i.value), ...refs.map((r) => r.value), 1);
      const ticks = niceTicks(0, top, 4);
      const y1 = ticks[ticks.length - 1];
      const py = (v) => H - m.b - (v / (y1 || 1)) * (H - m.t - m.b);
      const band = (width - m.l - m.r) / o.items.length;
      const bw = Math.min(24, Math.max(4, band - 4));

      const root = svg("svg", { viewBox: `0 0 ${width} ${H}`, width, height: H, class: "chart-svg", role: "img", "aria-label": o.caption || "Chart" });
      for (const t of ticks) {
        root.append(svg("line", { class: "ch-grid", x1: m.l, x2: width - m.r, y1: py(t), y2: py(t) }),
          svg("text", { class: "ch-tick", x: m.l - 8, y: py(t) + 4, "text-anchor": "end" }, o.yFormat(t)));
      }
      for (const ref of refs) {
        root.append(svg("line", { class: "ch-ref", x1: m.l, x2: width - m.r, y1: py(ref.value), y2: py(ref.value) }),
          svg("text", { class: "ch-ref-label", x: width - m.r, y: py(ref.value) - 6, "text-anchor": "end" }, ref.label));
      }
      o.items.forEach((it, i) => {
        const x = m.l + band * i + (band - bw) / 2;
        const yt = py(it.value), yb = py(0);
        const r = Math.min(4, Math.max(0, (yb - yt) / 2), bw / 2);
        const d = yb - yt < 0.5 ? "" : `M${x} ${yb}L${x} ${yt + r}Q${x} ${yt} ${x + r} ${yt}L${x + bw - r} ${yt}Q${x + bw} ${yt} ${x + bw} ${yt + r}L${x + bw} ${yb}Z`;
        const group = svg("g", { class: "ch-col", tabindex: "0", role: "img", "aria-label": it.tip || `${it.label}: ${o.yFormat(it.value)}` },
          svg("rect", { class: "hit", x: m.l + band * i, y: m.t, width: band, height: H - m.t - m.b }),
          d ? svg("path", { class: "bar tone-you", d }) : svg("line", { class: "ch-zero tone-you", x1: x, x2: x + bw, y1: yb - 1, y2: yb - 1 }));
        const showTip = () => {
          tip.replaceChildren(el("div", { class: "tip-head" }, it.label), el("div", { class: "tip-row" }, el("b", null, o.yFormat(it.value)), el("span", null, it.tip || "")));
          placeTip(tip, plot, x + bw / 2, Math.max(0, yt - 52));
        };
        group.addEventListener("pointerenter", showTip); group.addEventListener("focus", showTip);
        group.addEventListener("pointerleave", () => { tip.hidden = true; }); group.addEventListener("blur", () => { tip.hidden = true; });
        root.append(group);
        if (it.tick && band >= 13) {
          root.append(svg("text", { class: `ch-tick ${it.tickTone || ""}`.trim(), x: x + bw / 2, y: H - 10, "text-anchor": "middle" }, it.tick));
        }
      });
      root.append(svg("line", { class: "ch-base", x1: m.l, x2: width - m.r, y1: py(0), y2: py(0) }));
      plot.replaceChildren(root, tip);
    }
    onWidth(plot, draw);
    return wrap;
  }

  window.DLC.charts = { line, columns, niceTicks };
})();
