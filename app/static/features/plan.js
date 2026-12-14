/* Coach tab: the practice plan. Pick the weakest stat on the report card and work on it for ten games.
   Everything is worked out on the server (app/practice.py) from the report card's own numbers and the games it has saved;
   this file only asks for it and words it. The page never sends a target: the server picks the stat and the number. */
(() => {
  "use strict";
  const { $, el, icon, getJson, ApiError, gradeChip, metricIcon } = window.DLC;

  const ui = { account: null, data: null, failure: null, error: null, busy: false, token: 0 };

  const STATUS_CHIP = {
    met: { cls: "good", text: "Met" },
    not_met: { cls: "bad", text: "Not met" },
    "stopped early": { cls: "neutral", text: "Stopped early" },
  };

  const day = (unix) => (unix ? new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "");
  const lower = (s) => String(s || "").toLowerCase();

  /* ------------------------------------------------------------------ talking to the server */

  async function load(account) {
    const token = ++ui.token;
    if (ui.account !== account) { ui.data = null; ui.error = null; } // another player: never show the last player's plan
    ui.account = account;
    ui.failure = null;
    draw();
    try {
      const data = await getJson(`/api/plan/${account}`);
      if (token !== ui.token) return;
      ui.data = data;
    } catch (error) {
      if (token !== ui.token) return;
      ui.failure = error instanceof ApiError ? error : new ApiError(0, "Could not load the practice plan.");
    }
    draw();
  }

  async function send(method, url, body) {
    ui.busy = true;
    ui.error = null;
    draw();
    try {
      const options = { method };
      if (body) { options.headers = { "Content-Type": "application/json" }; options.body = JSON.stringify(body); }
      ui.data = await getJson(url, options);
      ui.failure = null;
    } catch (error) {
      ui.error = error instanceof ApiError ? error.message : "That did not work. Try again.";
      if (error instanceof ApiError && error.status === 409) load(ui.account); // the report moved on: show the new one
    } finally {
      ui.busy = false;
      draw();
    }
  }

  const startPlan = (stat) => send("POST", "/api/plan", { account_id: ui.account, metric: stat.key });
  const dropPlan = () => send("DELETE", `/api/plan/${ui.account}`);

  /* ------------------------------------------------------------------ small pieces */

  const headline = (x) => (x.lower_is_better ? `Cut your ${lower(x.label)}` : `Raise your ${lower(x.label)}`);
  const orMore = (x) => (x.lower_is_better ? "or fewer" : "or more");
  const iconFor = (key) => icon(metricIcon[key] || "target");

  function dotText(item, kind) {
    const v = item.value;
    if (kind === "souls") return v >= 10000 ? `${Math.round(v / 1000)}k` : String(Math.round(v));
    return Number.isInteger(v) ? String(v) : item.value_fmt;
  }

  function titleRow(h2, aside) {
    return el("div", { class: "tile-title" }, h2, aside ? el("span", { class: "tile-aside", text: aside }) : null);
  }

  function note(iconName, text, cls) {
    return el("p", { class: `plan-note${cls ? ` ${cls}` : ""}` }, icon(iconName), el("span", { text }));
  }

  function numbers(left, middle, right) {
    return el("div", { class: "goal-pair plan-pair" },
      el("div", null, el("small", { text: left.label }), el("b", { class: "num", text: left.value })),
      el("div", { class: "goal-arrow", "aria-hidden": "true" }, icon("trend")),
      el("div", null, el("small", { text: middle.label }), el("b", { class: `num${middle.you ? " you" : ""}`, text: middle.value })),
      right ? el("div", { class: "plan-target" }, el("small", { text: right.label }), el("b", { class: "num", text: right.value }), el("span", { text: right.sub })) : null);
  }

  function fineLine(win, bracket) {
    const where = win ? `in matches of ${win.min_minutes} to ${win.max_minutes} minutes` : "in the matches the report card uses";
    return el("p", { class: "fine" },
      `Counted per game, ${where}${bracket ? `, against players at ${bracket}` : ""}. Games count after you play and analyse again.`);
  }

  /* ------------------------------------------------------------------ what a new plan would be */

  function offer(data) {
    const s = data.suggestion;
    const stat = s.stat;
    const startLabel = data.goal_overlap ? "Start the plan anyway" : "Start the 10-game plan";
    return el("section", { class: "tile plan", "aria-labelledby": "t-plan" },
      titleRow(el("h2", { id: "t-plan" }, icon("target"), "Practice plan"), stat ? "Ten games" : null),
      stat ? el("div", { class: "plan-offer" },
        el("div", { class: "plan-left" },
          numbers({ label: "You average", value: stat.you_fmt }, { label: "Target", value: stat.target_fmt, you: true }, null),
          el("div", { class: "plan-grade" }, gradeChip(stat.grade, stat.label, `${Math.round(stat.gap_pct * 100)}% worse than typical`, true),
            el("span", { text: stat.label }))),
        el("div", { class: "plan-right" },
          el("p", { class: "plan-lede", text: s.message }),
          el("p", { class: "plan-rule" }, el("b", { text: "The plan: " }),
            `your next 10 games, averaging ${stat.target_fmt} ${orMore(stat)} a game.`),
          s.state === "minor" ? note("info", "This one is optional. The gap is small, so it may not be a real weakness.") : null,
          s.skipped ? note("info", `${s.skipped.label} is your weakest stat overall, but it can't be counted game by game, so the plan uses ${stat.label}.`) : null,
          data.goal_overlap ? note("flag", `You already have a goal on ${data.goal_overlap.label} in the Progress tab. This plan measures the same stat against the typical value at your rank, so you may not need both.`) : null,
          el("p", { class: "plan-tip" }, icon("bulb"), el("span", { text: stat.tip })),
          ui.error ? el("p", { class: "form-error", role: "alert", text: ui.error }) : null,
          el("div", { class: "plan-actions" },
            el("button", { class: "btn btn-primary", type: "button", disabled: ui.busy, dataset: { fk: "plan-start" }, onclick: () => startPlan(stat),
              "aria-label": `${startLabel}: ${headline(stat)}` }, icon("flag"), startLabel)),
          fineLine(null, data.compare && data.compare.bracket)))
      : el("div", { class: "empty" },
          el("span", { class: "ic-chip" }, icon(s.state === "none" ? "check" : "target")),
          el("strong", { text: s.state === "none" ? "No weak spot to plan around" : "Analyse first" }),
          el("p", { text: s.message })));
  }

  /* ------------------------------------------------------------------ a plan in progress or finished */

  function dots(plan) {
    const items = [];
    for (let i = 0; i < plan.target_games; i += 1) {
      const g = plan.series[i];
      const cls = g ? (g.met ? "met" : "missed") : i === plan.games_done ? "next" : "empty";
      const label = g ? `Game ${i + 1}: ${plan.label} ${g.value_fmt}, ${g.met ? "met" : "missed"} the target, average so far ${g.running_fmt}`
        : `Game ${i + 1}: not played yet`;
      items.push(el("li", { class: `plan-dot ${cls}`, title: g ? `Average so far ${g.running_fmt}` : "", "aria-label": label },
        g ? el("span", { "aria-hidden": "true", text: dotText(g, plan.kind) }) : null));
    }
    return el("ol", { class: "plan-dots", "aria-label": `Games counted towards the plan, ${plan.games_done} of ${plan.target_games}` }, items);
  }

  function paceChip(plan) {
    if (!plan.pace || plan.done) return null;
    if (plan.pace.state === "out_of_reach") return el("span", { class: "chip bad" }, "Out of reach");
    if (plan.pace.state === "secured") return el("span", { class: "chip good" }, "Secured");
    return el("span", { class: "chip neutral" }, "Still open");
  }

  function active(data) {
    const plan = data.plan;
    const finished = plan.done;
    const chip = finished ? STATUS_CHIP[plan.verdict] : null;
    const pct = Math.round((plan.games_done / plan.target_games) * 100);
    return el("section", { class: "tile plan", "aria-labelledby": "t-plan" },
      titleRow(el("h2", { id: "t-plan" }, icon("flag"), headline(plan)),
        finished ? "Plan complete" : `Game ${Math.min(plan.games_done + 1, plan.target_games)} of ${plan.target_games}`),
      el("div", { class: "plan-active" },
        el("div", { class: "plan-left" },
          numbers({ label: "You started at", value: plan.start_fmt },
            { label: finished ? "Final average" : "Average so far", value: plan.average_fmt || "none yet", you: true },
            { label: "Target", value: plan.target_fmt, sub: orMore(plan) }),
          el("div", { class: "plan-verdict" },
            chip ? el("span", { class: `chip ${chip.cls}` }, chip.text) : null, paceChip(plan),
            plan.optional ? el("span", { class: "chip neutral" }, "Optional") : null)),
        el("div", { class: "plan-right" },
          el("p", { class: "plan-sentence", text: plan.sentence }),
          el("div", { class: "plan-bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(plan.target_games),
            "aria-valuenow": String(plan.games_done), "aria-label": "Games counted" }, el("i", { style: `--p:${pct / 100}` })),
          dots(plan),
          el("p", { class: "plan-key" }, el("span", { class: "k-met" }, "Met the target"), el("span", { class: "k-missed" }, "Missed it")),
          data.goal_overlap ? note("flag", `You also have a goal on ${data.goal_overlap.label} in the Progress tab.`) : null,
          plan.extra_games ? note("info", `${plan.extra_games} more ${plan.extra_games === 1 ? "game was" : "games were"} played after these ten. They are not counted.`) : null,
          ui.error ? el("p", { class: "form-error", role: "alert", text: ui.error }) : null,
          el("div", { class: "plan-actions" },
            finished
              ? el("button", { class: "btn btn-primary", type: "button", disabled: ui.busy, dataset: { fk: "plan-save" }, onclick: dropPlan,
                  "aria-label": `Save the result of the ${lower(plan.label)} plan` }, icon("check"), "Save the result")
              : el("button", { class: "btn btn-ghost", type: "button", disabled: ui.busy, dataset: { fk: "plan-drop" }, onclick: dropPlan,
                  "aria-label": `Drop the plan on ${lower(plan.label)}` }, icon("close"), "Drop the plan"),
            finished && data.suggestion && data.suggestion.stat
              ? el("button", { class: "btn btn-ghost", type: "button", disabled: ui.busy, dataset: { fk: "plan-next" },
                  onclick: () => startPlan(data.suggestion.stat), "aria-label": `Start a new plan: ${headline(data.suggestion.stat)}` }, icon("flag"), "Start a new plan")
              : null),
          fineLine(plan.window, plan.bracket))));
  }

  /* ------------------------------------------------------------------ finished plans */

  function past(history) {
    if (!history.length) return null;
    return el("section", { class: "tile plan-history", "aria-labelledby": "t-plan-past" },
      titleRow(el("h2", { id: "t-plan-past" }, icon("list"), "Finished plans")),
      el("ul", { class: "past" }, history.map((p) => {
        const chip = STATUS_CHIP[p.status] || STATUS_CHIP["stopped early"];
        return el("li", null,
          el("span", { class: "ic-chip" }, iconFor(p.metric)),
          el("span", { class: "past-name" }, el("b", { text: p.label }),
            el("small", { text: `${p.start_fmt} to ${p.average_fmt} over ${p.games_done} of ${p.target_games} games, target ${p.direction} ${p.target_fmt}` })),
          el("span", { class: `chip ${chip.cls}` }, chip.text),
          el("span", { class: "past-date", text: day(p.ended_at) }));
      })));
  }

  /* ------------------------------------------------------------------ the tile */

  function failed(error) {
    return el("section", { class: "tile plan", "aria-labelledby": "t-plan" },
      titleRow(el("h2", { id: "t-plan" }, icon("target"), "Practice plan")),
      el("div", { class: "empty" }, el("span", { class: "ic-chip bad" }, icon("alert")),
        el("strong", { text: "The practice plan isn't available" }),
        el("p", { text: error.message }),
        el("button", { class: "btn btn-ghost btn-sm", type: "button", dataset: { fk: "plan-retry" }, onclick: () => load(ui.account) }, icon("refresh"), "Try again")));
  }

  function loading() {
    return el("section", { class: "tile plan plan-loading", "aria-labelledby": "t-plan", "aria-busy": "true" },
      titleRow(el("h2", { id: "t-plan" }, icon("target"), "Practice plan")),
      el("p", { class: "quiet-line" }, icon("clock"), "Loading your plan"));
  }

  function restricted(text) {
    return el("section", { class: "tile plan", "aria-labelledby": "t-plan" },
      titleRow(el("h2", { id: "t-plan" }, icon("target"), "Practice plan")),
      el("div", { class: "empty" }, el("span", { class: "ic-chip" }, icon("login")), el("strong", { text: "Sign in to plan" }), el("p", { text })));
  }

  function draw() {
    const slot = $("#coach-plan");
    if (!slot) return;
    const keep = document.activeElement && slot.contains(document.activeElement) ? document.activeElement.dataset.fk : null;
    let body;
    if (!ui.account) body = [];
    else if (ui.failure && !ui.data) body = [failed(ui.failure)];
    else if (!ui.data) body = [loading()];
    else if (ui.data.restricted) body = [restricted(ui.data.restricted)];
    else body = [ui.data.plan ? active(ui.data) : offer(ui.data), past(ui.data.history || [])];
    slot.replaceChildren(...body.filter(Boolean));
    if (keep) {
      const again = Array.from(slot.querySelectorAll("[data-fk]")).find((n) => n.dataset.fk === keep);
      if (again) again.focus();
    }
  }

  window.DLC.register("plan", {
    render(report) {
      const account = report && report.player && report.player.account_id;
      if (!account) return;
      load(account);
    },
  });
})();
