/* Death map tab: where deaths happen, drawn over the map.
   Two pictures: players at your rank (from the API's death grid, loads by itself) and your own deaths
   (read from your recent matches on request). Each picture is a smoothed 64 by 64 heat layer on a canvas.
   Nothing from the API is ever written as HTML. */
(() => {
  "use strict";
  const { $, el, icon, getJson, ApiError, fmtInt, clamp } = window.DLC;

  const SIZE = 64;
  const PIXELS = 512;
  const TONES = {
    own: { low: [138, 106, 36], high: [255, 224, 138], sigma: 2, near: 2 },
    rank: { low: [47, 79, 159], high: [188, 208, 255], sigma: 1, near: 1 },
  };
  const GAME_CHOICES = [10, 20, 30];
  const WHY = {
    fetch_failed: "the Deadlock API did not return the match (try again later)",
    deferred: "not read yet, to keep each request small; open the map again to read more",
    not_in_match: "you were not listed in the match record",
    no_paths: "the match record had no position data",
    no_entry_for_player: "the position data had nothing for your slot",
    unexpected_arrays: "the position data was not in a shape we could read",
    no_bounds: "the position data did not say how it maps onto the map",
    parse_error: "the match record was not in a shape we could read",
  };

  const ui = { report: null, mapInfo: null, rank: { token: 0, started: false }, own: { token: 0, games: 10, hero: "", controller: null }, stages: {} };

  /* ------------------------------------------------------------------ small helpers */

  const flipStore = {
    read(key) { try { return localStorage.getItem(`dlc.map.flip.${key}`) === "1"; } catch (_) { return false; } },
    write(key, on) { try { localStorage.setItem(`dlc.map.flip.${key}`, on ? "1" : "0"); } catch (_) { /* private window: just do not remember */ } },
  };
  const plural = (n, one, many) => `${fmtInt(n)} ${n === 1 ? one : many}`;
  const rgb = (c, a = 1) => `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${a})`;
  const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));

  /* ------------------------------------------------------------------ the heat layer */

  /* Spread each count over its neighbours so the picture reads as heat, not as 4096 squares. */
  function smooth(cells, sigma) {
    const raw = new Float32Array(SIZE * SIZE);
    let total = 0;
    for (const cell of cells) {
      const [i, j, w] = cell;
      if (!(i >= 0 && i < SIZE && j >= 0 && j < SIZE && w > 0)) continue;
      raw[j * SIZE + i] += w;
      total += w;
    }
    const r = Math.ceil(sigma * 3);
    const kernel = [];
    let sum = 0;
    for (let d = -r; d <= r; d++) {
      const v = Math.exp(-(d * d) / (2 * sigma * sigma));
      kernel.push(v);
      sum += v;
    }
    for (let n = 0; n < kernel.length; n++) kernel[n] /= sum;
    const pass = (src, horizontal) => {
      const out = new Float32Array(src.length);
      for (let y = 0; y < SIZE; y++) {
        for (let x = 0; x < SIZE; x++) {
          let acc = 0;
          for (let n = -r; n <= r; n++) {
            const xx = horizontal ? x + n : x;
            const yy = horizontal ? y : y + n;
            if (xx < 0 || xx >= SIZE || yy < 0 || yy >= SIZE) continue;
            acc += src[yy * SIZE + xx] * kernel[n + r];
          }
          out[y * SIZE + x] = acc;
        }
      }
      return out;
    };
    const soft = pass(pass(raw, true), false);
    // scale to the 98th percentile of the lit cells, so one extreme square does not wash out the rest
    const lit = Array.from(soft).filter((v) => v > 1e-6).sort((a, b) => a - b);
    const scale = lit.length ? lit[Math.min(lit.length - 1, Math.floor(lit.length * 0.98))] : 1;
    return { raw, soft, scale, total };
  }

  function alphaFor(t) { return 0.12 + 0.8 * Math.pow(t, 0.85); }

  function paint(canvas, field, tone, flip) {
    const small = document.createElement("canvas");
    small.width = small.height = SIZE;
    const sctx = small.getContext("2d");
    const image = sctx.createImageData(SIZE, SIZE);
    for (let n = 0; n < SIZE * SIZE; n++) {
      const t = Math.min(1, field.soft[n] / field.scale);
      const o = n * 4;
      if (t < 0.03) continue; // leave faint tails transparent
      const c = mix(tone.low, tone.high, t);
      image.data[o] = c[0];
      image.data[o + 1] = c[1];
      image.data[o + 2] = c[2];
      image.data[o + 3] = Math.round(255 * alphaFor(t));
    }
    sctx.putImageData(image, 0, 0);
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    if (flip) { ctx.translate(0, canvas.height); ctx.scale(1, -1); }
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
    ctx.restore();
  }

  /* Deaths near a point, counted on the raw squares. */
  function nearby(field, i, j, reach) {
    let sum = 0;
    for (let y = Math.max(0, j - reach); y <= Math.min(SIZE - 1, j + reach); y++) {
      for (let x = Math.max(0, i - reach); x <= Math.min(SIZE - 1, i + reach); x++) sum += field.raw[y * SIZE + x];
    }
    return sum;
  }

  /* Share of deaths in each ninth of the picture, as it appears on screen. */
  function ninths(field, flip) {
    const out = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
    for (let j = 0; j < SIZE; j++) {
      for (let i = 0; i < SIZE; i++) {
        const w = field.raw[j * SIZE + i];
        if (!w) continue;
        const row = Math.min(2, Math.floor(((flip ? SIZE - 1 - j : j) / SIZE) * 3));
        const col = Math.min(2, Math.floor((i / SIZE) * 3));
        out[row][col] += w;
      }
    }
    return field.total ? out.map((r) => r.map((v) => v / field.total)) : out;
  }

  /* ------------------------------------------------------------------ one map picture */

  function legend(tone) {
    const bar = el("span", { class: "dm-ramp", "aria-hidden": "true" });
    const stops = [0.1, 0.35, 0.6, 0.85, 1].map((t) => rgb(mix(tone.low, tone.high, t), alphaFor(t)));
    bar.style.background = `linear-gradient(90deg, ${stops.join(", ")})`;
    return el("div", { class: "dm-legend" }, el("span", { text: "Fewer deaths" }), bar, el("span", { text: "More deaths" }));
  }

  function makeStage(key, { title, aside, tone }) {
    const stage = { key, tone, field: null, flip: flipStore.read(key), mapInfo: null };
    const base = el("img", { class: "dm-base", alt: "", "aria-hidden": "true", decoding: "async", referrerpolicy: "no-referrer" });
    base.hidden = true;
    base.addEventListener("error", () => { base.hidden = true; });
    base.addEventListener("load", () => { base.hidden = false; });
    const canvas = el("canvas", { class: "dm-canvas", width: PIXELS, height: PIXELS, role: "img", "aria-label": `${title} map` });
    const veil = el("div", { class: "dm-veil", role: "status" });
    const tip = el("div", { class: "dm-tip", "aria-hidden": "true" });
    tip.hidden = true;
    const frame = el("div", { class: "dm-frame" }, base, canvas, veil, tip);

    const flipBox = el("input", { type: "checkbox", id: `dm-flip-${key}`, checked: stage.flip });
    flipBox.addEventListener("change", () => {
      stage.flip = flipBox.checked;
      flipStore.write(key, stage.flip);
      redraw();
    });
    const flipLabel = el("label", { class: "ov-check dm-flip", for: `dm-flip-${key}` }, flipBox, el("span", null, "Flip up and down"));

    const summary = el("p", { class: "dm-summary" });
    const body = el("div", { class: "dm-body" });
    const zoneHost = el("div", { class: "dm-zones" });
    const heading = `t-map-${key}`;
    const asideNode = el("span", { class: "tile-aside", text: aside || "" });
    const root = el("section", { class: `tile dm-stage dm-${key}`, "aria-labelledby": heading },
      el("div", { class: "tile-title" }, el("h2", { id: heading }, icon(key === "own" ? "skull" : "users"), title), asideNode),
      frame,
      el("div", { class: "dm-under" }, legend(tone), flipLabel),
      summary, body, zoneHost);

    function say(text) { veil.replaceChildren(...(text ? [el("span", { class: "dm-veil-text", text })] : [])); veil.hidden = !text; }

    function redraw() {
      if (!stage.field) { canvas.getContext("2d").clearRect(0, 0, PIXELS, PIXELS); return; }
      paint(canvas, stage.field, tone, stage.flip);
      drawZones();
    }

    function drawZones() {
      const wasOpen = !!(zoneHost.querySelector("details") || {}).open;
      zoneHost.replaceChildren();
      if (!stage.field || !stage.field.total) return;
      const grid = ninths(stage.field, stage.flip);
      const top = Math.max(...grid.flat());
      const names = ["Top", "Middle", "Bottom"];
      const cols = ["Left", "Centre", "Right"];
      const table = el("table", { class: "dm-table" },
        el("caption", { text: "Share of deaths in each part of the picture, as shown above" }),
        el("thead", null, el("tr", null, el("td"), cols.map((c) => el("th", { scope: "col", text: c })))),
        el("tbody", null, grid.map((row, r) => el("tr", null,
          el("th", { scope: "row", text: names[r] }),
          row.map((v) => el("td", { class: v === top && top > 0 ? "hot" : null, text: `${Math.round(v * 100)}%` }))))));
      zoneHost.append(el("details", { class: "notes dm-details", open: wasOpen }, // keep it open through a flip
        el("summary", null, icon("grid"), el("span", null, "See it as a table")), table));
      const flat = grid.flat();
      const at = flat.indexOf(top);
      const where = at === 4 ? "centre" : `${names[Math.floor(at / 3)].toLowerCase()} ${cols[at % 3].toLowerCase()}`;
      canvas.setAttribute("aria-label", `${title} map. The most deaths are in the ${where} of the picture, about ${Math.round(top * 100)} percent. A table of all nine areas follows.`);
    }

    function setBase(info) {
      stage.mapInfo = info;
      if (info && info.image) base.setAttribute("src", info.image);
    }

    function setLayer(layer) {
      stage.field = layer && layer.cells && layer.cells.length ? smooth(layer.cells, tone.sigma) : null;
      redraw();
    }

    /* hover and touch: how many deaths are near this spot */
    function inspect(event) {
      if (!stage.field || !stage.field.total) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width) return;
      const fx = clamp((event.clientX - rect.left) / rect.width, 0, 0.9999);
      const fy = clamp((event.clientY - rect.top) / rect.height, 0, 0.9999);
      const i = Math.floor(fx * SIZE);
      const j = Math.floor((stage.flip ? 1 - fy : fy) * SIZE);
      const count = nearby(stage.field, i, j, tone.near);
      const share = count / stage.field.total;
      tip.textContent = count > 0
        ? (key === "own"
          ? `${plural(Math.round(count), "death", "deaths")} near here`
          : `${fmtInt(Math.round(count))} deaths near here, ${share < 0.001 ? "under 0.1" : (share * 100).toFixed(share < 0.01 ? 1 : 0)}% of the total`)
        : "No deaths near here";
      tip.hidden = false;
      const x = clamp(fx * rect.width, 60, rect.width - 60);
      tip.style.left = `${x}px`;
      tip.style.top = `${clamp(fy * rect.height - 14, 26, rect.height - 6)}px`;
    }
    canvas.addEventListener("pointermove", inspect);
    canvas.addEventListener("pointerdown", inspect);
    canvas.addEventListener("pointerleave", () => { tip.hidden = true; });

    Object.assign(stage, { root, body, summary, asideNode, say, setBase, setLayer, redraw, canvas, frame });
    return stage;
  }

  /* ------------------------------------------------------------------ players at your rank */

  function note(kind, text, retry) {
    return el("p", { class: `dm-note ${kind || ""}` }, icon(kind === "bad" ? "alert" : "info"), el("span", { text }),
      retry ? el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: retry }, icon("refresh"), "Try again") : null);
  }

  async function loadRank() {
    const stage = ui.stages.rank;
    const report = ui.report;
    if (!stage || !report) return;
    const token = ++ui.rank.token;
    ui.rank.started = true;
    stage.body.replaceChildren();
    stage.say("Loading the map…");
    stage.root.setAttribute("aria-busy", "true");
    try {
      const data = await getJson(`/api/deathmap/rank?tier=${encodeURIComponent(report.player.tier)}&days=30`);
      if (token !== ui.rank.token) return;
      ui.mapInfo = data.map;
      for (const other of Object.values(ui.stages)) other.setBase(data.map); // both pictures sit on the same map
      stage.setLayer(data.layer);
      stage.say("");
      stage.asideNode.textContent = `${data.bracket} players, last ${data.days} days`;
      if (!data.layer) {
        stage.say("No deaths recorded");
        stage.body.append(note("", "The Deadlock API has no death records for this rank in the last 30 days."));
        stage.summary.textContent = "";
      } else {
        stage.summary.textContent = `${fmtInt(data.layer.deaths)} deaths from ${data.bracket} matches, scaled to this picture only.`;
        if (data.layer.domain === "extent") {
          stage.body.append(note("", "The API sent positions outside the range we expected, so the picture is stretched to fit them. It may not line up with the map exactly."));
        }
      }
    } catch (error) {
      if (token !== ui.rank.token) return;
      stage.say("Could not load this map");
      stage.setLayer(null);
      const err = error instanceof ApiError ? error : new ApiError(0, "Could not load this map.");
      stage.body.replaceChildren(note("bad", err.message, () => loadRank()));
      stage.summary.textContent = "";
    } finally {
      if (token === ui.rank.token) stage.root.removeAttribute("aria-busy");
    }
  }

  /* ------------------------------------------------------------------ your deaths */

  function ownControls(report) {
    const stage = ui.stages.own;
    const heroes = (report.heroes || []).filter((h) => h && Number.isInteger(h.hero_id));
    const select = el("select", { id: "dm-hero", class: "dm-select" },
      el("option", { value: "", text: "All heroes" }),
      heroes.map((h) => el("option", { value: String(h.hero_id), text: `${h.name} (${h.games})` })));
    select.value = ui.own.hero;
    select.addEventListener("change", () => { ui.own.hero = select.value; });

    const seg = el("div", { class: "seg", role: "group", "aria-label": "Games to read" });
    const buttons = GAME_CHOICES.map((n) => {
      const b = el("button", { type: "button", class: "seg-btn", "aria-pressed": String(ui.own.games === n), text: String(n) });
      b.addEventListener("click", () => {
        ui.own.games = n;
        buttons.forEach((x, k) => x.setAttribute("aria-pressed", String(GAME_CHOICES[k] === n)));
      });
      return b;
    });
    seg.append(...buttons);

    const go = el("button", { class: "btn btn-primary", type: "button" }, icon("skull"), "Show my deaths");
    go.addEventListener("click", () => loadOwn());
    stage.go = go;

    return el("div", { class: "dm-controls" },
      el("div", { class: "dm-field" }, el("label", { for: "dm-hero", text: "Hero" }), select),
      el("div", { class: "dm-field" }, el("span", { class: "dm-label", id: "dm-games-label", text: "Latest games" }), seg),
      go);
  }

  function readReason(reasons) {
    const known = reasons.map((r) => WHY[r] || "the match record was not in a shape we could read");
    return known.length ? `Why: ${known.join("; ")}.` : "";
  }

  async function loadOwn() {
    const stage = ui.stages.own;
    const report = ui.report;
    if (!stage || !report) return;
    if (ui.own.controller) ui.own.controller.abort();
    const controller = new AbortController();
    ui.own.controller = controller;
    const token = ++ui.own.token;
    const q = new URLSearchParams({ account_id: String(report.player.account_id), games: String(ui.own.games) });
    if (ui.own.hero) q.set("hero_id", ui.own.hero);

    stage.go.disabled = true;
    stage.root.setAttribute("aria-busy", "true");
    stage.say(`Reading your last ${ui.own.games} games…`);
    stage.setLayer(null);
    stage.summary.textContent = "";
    stage.results.replaceChildren();
    try {
      const data = await getJson(`/api/deathmap/yours?${q}`, { signal: controller.signal });
      if (token !== ui.own.token) return;
      stage.setLayer(data.layer);
      stage.say("");
      const lines = [];
      if (data.layer) {
        lines.push(`${plural(data.deaths, "death", "deaths")} from ${plural(data.matches_read, "game", "games")}.`);
      } else if (data.matches_read) {
        lines.push(`${plural(data.matches_read, "game", "games")} read, and none of them had a death with a position.`);
      } else {
        stage.say(data.matches_read ? "No deaths to show" : "Could not read these games");
      }
      stage.summary.textContent = lines.join(" ");
      const extras = [];
      if (data.matches_unreadable) {
        const detail = el("details", { class: "notes dm-details", open: !data.matches_read }, // nothing read: show why straight away
          el("summary", null, icon("info"), el("span", null, `${plural(data.matches_unreadable, "game", "games")} could not be read`)),
          el("p", { text: readReason(data.reasons || []) }),
          data.keys && data.keys.length
            ? el("p", { class: "fine", text: `Fields the API sent for the match: ${data.keys.slice(0, 24).join(", ")}.` })
            : null);
        extras.push(detail);
      }
      if (data.inferred) {
        extras.push(note("", `${plural(data.inferred, "game", "games")} had no recorded death times, so deaths were taken from drops in your health. A revive can count as a death there.`));
      }
      stage.results.append(...extras);
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (token !== ui.own.token) return;
      stage.say("");
      stage.say("Could not read your games");
      const err = error instanceof ApiError ? error : new ApiError(0, "Could not read your games.");
      stage.results.append(note("bad", err.message));
    } finally {
      if (token === ui.own.token) {
        stage.root.removeAttribute("aria-busy");
        if (stage.go) stage.go.disabled = false;
      }
    }
  }

  /* ------------------------------------------------------------------ the tab */

  function aboutTile() {
    return el("details", { class: "tile notes dm-about" },
      el("summary", null, icon("info"), el("span", null, "How these maps are made")),
      el("ul", null,
        el("li", { text: "Brighter means more deaths. Each map is scaled to itself, so compare where the bright areas are, not how bright they are." }),
        el("li", { text: "Players at your rank uses the Deadlock API's count of deaths on a 128 by 128 grid across every match at your rank in the last 30 days." }),
        el("li", { text: "Your deaths reads the position path the API records for each of your recent matches and takes the spot where your health reached zero." }),
        el("li", { text: "How the grid lines up with the map picture is not spelled out in the API's documentation, and neither is the full layout of the position data. If a map looks mirrored, use Flip up and down. If a game cannot be read, the page says so instead of guessing." })));
  }

  function build(report) {
    const rank = makeStage("rank", { title: "Players at your rank", aside: `${report.player.bracket} players`, tone: TONES.rank });
    const own = makeStage("own", { title: "Your deaths", aside: "", tone: TONES.own });
    ui.stages = { rank, own };
    own.say("Your deaths will show here");
    own.results = el("div", { class: "dm-results" });
    own.body.append(
      el("p", { class: "dm-lead", text: "Reads your recent matches from the Deadlock API and marks where you died. Games you have read before are remembered on this computer." }),
      ownControls(report),
      own.results);
    rank.say("Open this tab to load the map");
    return [
      el("div", { class: "dm-intro" }, el("p", { class: "lede", text: "Where deaths happen on the map. Compare your own deaths with the places players at your rank die most." })),
      el("div", { class: "dm-grid" }, own.root, rank.root),
      aboutTile(),
    ];
  }

  function visible() {
    const panel = $("#panel-map");
    return !!panel && !panel.hidden;
  }

  function ensureRank() {
    if (visible() && ui.report && !ui.rank.started) loadRank();
  }

  function draw(report) {
    const panel = $("#panel-map");
    if (ui.own.controller) ui.own.controller.abort();
    ui.rank.token++;
    ui.own.token++;
    ui.rank.started = false;
    ui.mapInfo = null;
    ui.report = report && report.player && report.player.account_id != null && report.player.tier ? report : null;
    if (!ui.report) {
      ui.stages = {};
      panel.replaceChildren();
      return;
    }
    ui.own.hero = "";
    panel.replaceChildren(...build(ui.report));
    ensureRank();
  }

  const panel = $("#panel-map");
  if (panel) new MutationObserver(ensureRank).observe(panel, { attributes: true, attributeFilter: ["hidden"] });

  window.DLC.register("map", { render: draw });
})();
