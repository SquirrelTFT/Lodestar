/* Progress tab: the goal you are working on, how it is going, and your history over time.
   Everything comes from report.tracking (the server's local database); starting or ending a goal
   returns a fresh copy of it. */
(() => {
  "use strict";
  const { $, el, icon, pct, getJson, charts, metricIcon, rail, clamp } = window.DLC;

  const ui = { tracking: null, report: null, picked: null, length: 10, openPicker: false, trendKey: "win_rate", error: null, busy: false };

  const LENGTHS = [5, 10, 20];
  const VERDICT_CHIP = {
    improved: { cls: "good", text: "Improved" },
    worse: { cls: "bad", text: "Got worse" },
    flat: { cls: "neutral", text: "No real change" },
    "stopped early": { cls: "neutral", text: "Stopped early" },
    dropped: { cls: "neutral", text: "Dropped" },
  };

  const day = (unix) => (unix ? new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "");

  function formatValue(kind, value) {
    if (value === null || value === undefined) return "";
    if (kind === "pct") return pct(value, 0);
    if (kind === "souls") return Math.round(value).toLocaleString();
    return value.toFixed(1);
  }

  const optionByKey = (key) => (ui.tracking.options || []).find((o) => o.key === key);
  const reportMetric = (key) => ((ui.report && ui.report.metrics) || []).find((m) => m.key === key);
  const account = () => ui.report && ui.report.player && ui.report.player.account_id;

  /* ------------------------------------------------------------------ talking to the server */

  async function send(method, url, body) {
    ui.busy = true;
    ui.error = null;
    draw();
    try {
      const options = { method };
      if (body) { options.headers = { "Content-Type": "application/json" }; options.body = JSON.stringify(body); }
      const result = await getJson(url, options);
      ui.tracking = result.tracking;
      ui.openPicker = false;
    } catch (error) {
      ui.error = error.message;
    } finally {
      ui.busy = false;
      draw();
    }
  }

  function startGoal() {
    const win = ui.report.window;
    send("POST", "/api/focus", {
      account_id: account(), metric: ui.picked, target_games: ui.length,
      min_minutes: win.min_minutes, max_minutes: win.max_minutes,
    });
  }

  const endGoal = () => send("DELETE", `/api/focus/${account()}`);

  /* ------------------------------------------------------------------ choosing a goal */

  function standing(key) {
    const m = reportMetric(key);
    if (!m) return null;
    if (m.status === "par") return el("span", { class: "chip neutral" }, "On par");
    const better = m.delta_pct > 0;
    return el("span", { class: `chip ${better ? "good" : "bad"}` }, `${Math.round(Math.abs(m.delta_pct) * 100)}% ${better ? "better" : "worse"}`);
  }

  function picker() {
    const options = ui.tracking.options || [];
    const top = ((ui.report.focus || [])[0] || {}).key;
    if (!ui.picked || !options.some((o) => o.key === ui.picked)) {
      ui.picked = options.some((o) => o.key === top) ? top : (options.find((o) => ["major", "gap"].includes(o.status)) || options[0] || {}).key;
    }
    const name = `goal-metric-${Math.random().toString(36).slice(2, 7)}`;
    return el("div", { class: "goal-picker" },
      el("fieldset", { class: "picks" },
        el("legend", null, "What do you want to work on?"),
        options.map((o) => el("label", { class: "pick" },
          el("input", { type: "radio", name, value: o.key, checked: o.key === ui.picked, class: "sr-only", dataset: { fk: `pick-${o.key}` },
            onchange: () => { ui.picked = o.key; draw(); } }),
          el("span", { class: "pick-body" },
            el("span", { class: "ic-chip" }, icon(metricIcon[o.key] || "pulse")),
            el("span", { class: "pick-text" },
              el("b", null, o.label),
              el("small", null, o.you_fmt ? `You ${o.you_fmt}, typical ${o.expected_fmt}` : "No recent data"),
              el("span", { class: "pick-chips" }, o.key === top ? el("span", { class: "chip gold-chip" }, "Top priority") : null, standing(o.key))))))),
      el("div", { class: "goal-length" },
        el("span", { id: "goal-length-label" }, "For the next"),
        el("div", { class: "seg", role: "group", "aria-labelledby": "goal-length-label" },
          LENGTHS.map((n) => el("button", { type: "button", class: "seg-btn", "aria-pressed": String(ui.length === n), dataset: { fk: `len-${n}` },
            onclick: () => { ui.length = n; draw(); } }, `${n} games`))),
        el("button", { class: "btn btn-primary", type: "button", disabled: ui.busy || !ui.picked, onclick: startGoal }, icon("flag"), "Start goal")));
  }

  /* ------------------------------------------------------------------ the goal in progress */

  function sentence(f) {
    const left = f.target_games - f.games_done;
    if (f.verdict === "waiting") return "Play your next game. Every game you play from now on counts towards this goal.";
    if (f.verdict === "collecting") return `${f.games_done} of ${f.target_games} played, averaging ${f.current_fmt}. ${left} more to go.`;
    const amount = Math.abs(Math.round((f.change_pct || 0) * 100));
    const luck = f.likely_real ? "That is unlikely to be luck." : "That could still be luck, because a few games is a small sample.";
    if (f.verdict === "improved") return `${amount}% better than where you started: ${f.current_fmt} against ${f.baseline_fmt}. ${luck}`;
    if (f.verdict === "worse") return `${amount}% worse than where you started: ${f.current_fmt} against ${f.baseline_fmt}. ${luck}`;
    return `About the same as where you started: ${f.current_fmt} against ${f.baseline_fmt}.`;
  }

  function headline(f) {
    return f.lower_is_better ? `Cut your ${f.label.toLowerCase()}` : `Raise your ${f.label.toLowerCase()}`;
  }

  function changeChip(f) {
    if (f.change_pct === null || f.change_pct === undefined) return null;
    const amount = Math.round(Math.abs(f.change_pct) * 100);
    if (amount < 5) return el("span", { class: "chip neutral" }, "About the same");
    return el("span", { class: `chip ${f.change_pct > 0 ? "good" : "bad"}` }, icon(f.change_pct > 0 ? "up" : "down"), `${amount}% ${f.change_pct > 0 ? "better" : "worse"}`);
  }

  function activeGoal(f) {
    const refs = [{ value: f.baseline, label: `Start ${f.baseline_fmt}` }];
    if (f.expected) refs.push({ value: f.expected, label: `Typical ${f.expected_fmt}` });
    const games = f.series.map((s, i) => ({
      label: `Game ${i + 1}${i >= f.target_games ? " (after the goal)" : ""}`,
      value: s.value,
      tick: s.win ? "W" : "L",
      tickTone: s.win ? "w" : "l",
      tip: s.win ? "Win" : "Loss",
    }));
    const chip = VERDICT_CHIP[f.verdict];
    return el("div", { class: "goal-active" },
      el("div", { class: "goal-numbers" },
        el("div", { class: "goal-pair" },
          el("div", null, el("small", null, "You started at"), el("b", { class: "num", text: f.baseline_fmt })),
          el("div", { class: "goal-arrow", "aria-hidden": "true" }, icon("trend")),
          el("div", null, el("small", null, f.done ? "Final average" : "Average so far"), el("b", { class: "num you", text: f.current_fmt || "none yet" }))),
        el("div", { class: "goal-verdict" }, changeChip(f), f.reached_typical === true ? el("span", { class: "chip good metric-chip" }, icon("trophy"), "At or past typical") : null,
          chip && f.done ? el("span", { class: `chip ${chip.cls}` }, chip.text) : null),
        el("p", { class: "goal-sentence", text: sentence(f) }),
        !f.done ? el("p", { class: "goal-tip" }, icon("info"), f.tip) : null),
      games.length
        ? charts.columns({
            items: games, refs, yFormat: (v) => formatValue(f.kind, v), height: 210,
            caption: `${f.label} in each game since you set the goal`, tableHead: "Game", valueLabel: f.label,
          })
        : el("div", { class: "goal-empty" }, el("span", { class: "ic-chip" }, icon(metricIcon[f.metric] || "pulse")),
            el("p", null, "No games yet. Play, then analyse this player again to see them here.")));
  }

  function goalTile() {
    const f = ui.tracking.focus;
    const head = el("div", { class: "tile-title" },
      el("h2", { id: "t-goal" }, icon("flag"), f ? headline(f) : "Pick a goal"),
      f ? el("span", { class: "tile-aside" }, f.done ? "Goal complete" : `Game ${Math.min(f.games_done + 1, f.target_games)} of ${f.target_games}`) : null);
    if (!f) {
      return el("section", { class: "tile goal", "aria-labelledby": "t-goal" }, head,
        el("p", { class: "lede" }, "Work on one thing for your next few games. We measure those games against where you are now, and say plainly whether the change is real."),
        picker(), ui.error ? el("p", { class: "form-error", role: "alert", text: ui.error }) : null);
    }
    return el("section", { class: "tile goal", "aria-labelledby": "t-goal" }, head,
      activeGoal(f),
      ui.error ? el("p", { class: "form-error", role: "alert", text: ui.error }) : null,
      el("div", { class: "goal-actions" },
        el("button", { class: f.done ? "btn btn-primary" : "btn btn-ghost", type: "button", disabled: ui.busy, onclick: endGoal },
          icon("check"), f.done ? "Save result and finish" : "Finish early")),
      el("details", { class: "goal-switch", open: ui.openPicker },
        el("summary", null, icon("chevron", "chev"), "Choose a different goal"),
        picker()));
  }

  /* ------------------------------------------------------------------ trend over time */

  function trendTile() {
    const blocks = ui.tracking.trend || [];
    const options = [{ key: "win_rate", label: "Win rate", kind: "pct" }, ...(ui.tracking.options || [])];
    if (!options.some((o) => o.key === ui.trendKey)) ui.trendKey = "win_rate";
    const chosen = options.find((o) => o.key === ui.trendKey);
    const title = el("div", { class: "tile-title" }, el("h2", { id: "t-trend" }, icon("trend"), "Trend"),
      el("span", { class: "tile-aside" }, blocks.length ? `Blocks of 10 games, ${blocks.length} so far` : null));
    if (blocks.length < 2) {
      return el("section", { class: "tile", "aria-labelledby": "t-trend" }, title,
        el("div", { class: "empty" }, el("span", { class: "ic-chip" }, icon("trend")),
          el("strong", null, "A trend needs 20 saved games"),
          el("p", null, `You have ${ui.tracking.saved_games} saved. Every time you analyse, the games the API returns are kept here, so this fills up as you play.`)));
    }
    const typical = chosen.key === "win_rate" ? ui.report.overview.expected_win_rate : (reportMetric(chosen.key) || {}).expected;
    const refs = typical ? [{ y: typical, label: `Typical ${formatValue(chosen.kind, typical)}` }] : [];
    const points = blocks.map((b, i) => ({ x: i + 1, y: b[chosen.key] }));
    const marks = patchEvents(blocks);
    return el("section", { class: "tile", "aria-labelledby": "t-trend" }, title,
      el("div", { class: "seg trend-seg", role: "group", "aria-label": "Measure" },
        options.map((o) => el("button", { type: "button", class: "seg-btn", "aria-pressed": String(o.key === ui.trendKey), dataset: { fk: `trend-${o.key}` },
          onclick: () => { ui.trendKey = o.key; draw(); } }, o.label))),
      charts.line({
        series: [{ label: chosen.label, tone: "you", points }],
        xTicks: blocks.map((b, i) => ({ x: i + 1, label: day(b.ended) })),
        xTip: (x) => `Ten games up to ${day(blocks[x - 1].ended)}`,
        yFormat: (v) => formatValue(chosen.kind, v), refs, area: true, zero: chosen.key !== "net_worth",
        events: marks,
        height: 220, caption: `${chosen.label}, ten-game blocks, oldest to newest`, tableHead: "Block",
      }),
      marks.length ? el("p", { class: "fine patch-key" }, el("i", { class: "key-patch", "aria-hidden": "true" }),
        "Diamonds mark game patches. Hover or tab to one to read its name.") : null);
  }

  /* Patch dates (from the Coach tab's patch feed) as markers on the trend. Blocks are ten games, so a patch sits between the
     two blocks whose end dates surround it; one before the first block or after the last has nowhere to go and is left off. */
  function patchEvents(blocks) {
    const known = window.DLC.patchMarks;
    if (!known || known.accountId !== account() || !Array.isArray(known.items)) return [];
    const ends = blocks.map((b) => b.ended);
    const events = [];
    for (const patch of known.items) {
      for (let i = 0; i < ends.length - 1; i++) {
        if (patch.unix >= ends[i] && patch.unix <= ends[i + 1]) {
          const span = ends[i + 1] - ends[i];
          events.push({ x: i + 1 + (span > 0 ? (patch.unix - ends[i]) / span : 0), shape: "diamond", label: `Patch on ${day(patch.unix)}: ${patch.title}` });
          break;
        }
      }
    }
    return events;
  }

  /* ------------------------------------------------------------------ gaps against your rank */

  function dumbbell(change) {
    const spot = (delta) => clamp(0.5 + delta * 0.9, 0.06, 0.94) * 100;
    const a = spot(change.then), b = spot(change.now);
    return el("div", { class: "dumb", role: "img",
      "aria-label": `${change.label}: ${Math.round(Math.abs(change.then) * 100)}% ${change.then >= 0 ? "better" : "worse"} than typical at first, ${Math.round(Math.abs(change.now) * 100)}% ${change.now >= 0 ? "better" : "worse"} now` },
      el("span", { class: "dumb-mid" }),
      el("span", { class: "dumb-link", style: `left:${Math.min(a, b)}%;width:${Math.abs(a - b)}%` }),
      el("span", { class: "dumb-then", style: `left:${a}%` }),
      el("span", { class: "dumb-now", style: `left:${b}%` }));
  }

  function gapsTile() {
    const changes = ui.tracking.gap_changes || [];
    const title = el("div", { class: "tile-title" }, el("h2", { id: "t-gaps" }, icon("target"), "Gaps to your rank"),
      changes.length ? el("span", { class: "tile-aside" }, `${ui.tracking.analyses} analyses saved`) : null);
    if (!changes.length) {
      return el("section", { class: "tile", "aria-labelledby": "t-gaps" }, title,
        el("div", { class: "empty" }, el("span", { class: "ic-chip" }, icon("target")),
          el("strong", null, "Come back after your next session"),
          el("p", null, "Each analysis with new games saves how you compared with your rank. Two of them are enough to show which gaps are closing.")));
    }
    return el("section", { class: "tile gaps", "aria-labelledby": "t-gaps" }, title,
      el("div", { class: "gap-key", "aria-hidden": "true" },
        el("span", null, el("i", { class: "k-then" }), "First analysis"), el("span", null, el("i", { class: "k-now" }), "Latest"),
        el("span", null, el("i", { class: "k-typ" }), "Typical at your rank")),
      changes.map((c) => {
        const closing = c.change > 0.02, widening = c.change < -0.02;
        return el("div", { class: "gap-row" },
          el("span", { class: "ic-chip" }, icon(metricIcon[c.key] || "pulse")),
          el("span", { class: "gap-name", text: c.label }),
          dumbbell(c),
          el("span", { class: `chip ${closing ? "good" : widening ? "bad" : "neutral"}` },
            closing ? "Closing" : widening ? "Widening" : "Steady"));
      }),
      el("p", { class: "fine" }, "Right of the blue tick means better than typical. Moving right is progress."));
  }

  /* ------------------------------------------------------------------ past goals */

  function pastTile() {
    const past = ui.tracking.past || [];
    if (!past.length) return null;
    return el("section", { class: "tile", "aria-labelledby": "t-past" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-past" }, icon("list"), "Past goals")),
      el("ul", { class: "past" }, past.map((p) => {
        const chip = VERDICT_CHIP[p.status] || VERDICT_CHIP.dropped;
        return el("li", null,
          el("span", { class: "ic-chip" }, icon(metricIcon[p.metric] || "flag")),
          el("span", { class: "past-name" }, el("b", { text: p.label }),
            el("small", null, p.final_fmt ? `${p.baseline_fmt} to ${p.final_fmt} over ${p.games_done} of ${p.target_games} games` : "No games played")),
          el("span", { class: `chip ${chip.cls}` }, chip.text),
          el("span", { class: "past-date", text: day(p.ended_at) }));
      })));
  }

  /* ------------------------------------------------------------------ the tab */

  function draw() {
    const panel = $("#panel-progress");
    if (!ui.report) return;
    const keep = document.activeElement && panel.contains(document.activeElement) ? document.activeElement.dataset.fk : null;
    if (!ui.tracking) {
      panel.replaceChildren(el("div", { class: "state" }, el("span", { class: "ic-chip bad" }, icon("alert")),
        el("h2", null, "History isn't available"),
        el("p", null, "The app couldn't open its saved history on this computer, so goals and trends are switched off. The rest of the analysis still works.")));
      return;
    }
    const first = ui.tracking.saved_since;
    panel.replaceChildren(el("div", { class: "grid" },
      goalTile(),
      el("div", { class: "pair-a" }, trendTile(), gapsTile()),
      pastTile(),
      el("p", { class: "saved-note" }, icon("info"),
        `${ui.tracking.saved_games} games saved on this computer${first ? ` since ${day(first)}` : ""}. They stay here between visits.`)));
    window.DLC.animateIn("#panel-progress");
    if (keep) {
      const again = Array.from(panel.querySelectorAll("[data-fk]")).find((n) => n.dataset.fk === keep);
      if (again) again.focus();
    }
  }

  window.DLC.register("progress", {
    render(report) {
      ui.report = report;
      ui.tracking = report.tracking || null;
      ui.error = null;
      draw();
    },
    /** The Coach tab's patch list arrived or changed: draw the trend again with its markers. */
    redraw() {
      if (ui.report && ui.tracking) draw();
    },
    /** From the Overview: make this metric the goal. It opens the picker with the metric selected. */
    start(key) {
      if (!ui.report) return;
      ui.picked = key;
      ui.openPicker = true;
      draw();
      window.DLC.setTab("progress");
    },
  });
})();
