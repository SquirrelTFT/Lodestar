/* Overview tab: "since you last opened". What happened in the games you hadn't seen yet. It is drawn on top of the
   Overview, remembers the visit only when you dismiss it or leave the page (never just by looking), and says nothing it
   cannot count: a first visit is a neutral line, not a made-up greeting. Comes from GET /api/recap/<account>. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, pct } = window.DLC;

  const cache = new Map(); // account id -> the recap fetched when this page opened it
  const dismissed = new Set();
  const unseen = new Set(); // accounts whose tile was shown and whose visit has not been sent yet

  const day = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const times = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  function markSeen(account, useBeacon) {
    if (!unseen.delete(account)) return;
    const body = JSON.stringify({ account_id: account });
    if (useBeacon && navigator.sendBeacon) {
      navigator.sendBeacon("/api/recap/seen", new Blob([body], { type: "application/json" }));
      return;
    }
    fetch("/api/recap/seen", { method: "POST", headers: { "Content-Type": "application/json" }, body }).catch(() => {});
  }

  /** The goal line comes from what the Progress tab already has. The practice plan line is read from /api/plan if that exists. */
  function goalLines(report, plan) {
    const lines = [];
    const focus = report.tracking && report.tracking.focus;
    if (focus && focus.label) {
      lines.push(focus.done
        ? `Your goal on ${focus.label.toLowerCase()} is complete. Open Progress to save the result.`
        : `Your goal on ${focus.label.toLowerCase()}: ${focus.games_done} of ${focus.target_games} games played.`);
    }
    if (plan) lines.push(plan);
    return lines;
  }

  function planLine(body) {
    const plan = body && (body.plan || body);
    if (!plan || typeof plan !== "object") return null;
    const label = plan.label || plan.stat_label || plan.metric_label;
    const done = [plan.games_done, plan.done, plan.played].find((v) => Number.isFinite(v));
    const target = [plan.target_games, plan.games, plan.window].find((v) => Number.isFinite(v));
    if (typeof label !== "string" || done === undefined || target === undefined) return null;
    return `Your practice plan on ${label.toLowerCase()}: ${done} of ${target} games played.`;
  }

  async function readPlan(account) {
    try {
      const response = await fetch(`/api/plan/${account}`);
      if (!response.ok) return null;
      return planLine(await response.json());
    } catch {
      return null;
    }
  }

  function numbers(data) {
    const cell = (value, label, tone) => el("div", { class: `recap-num ${tone || ""}`.trim() },
      el("b", { class: "num", text: String(value) }), el("span", { text: label }));
    return el("div", { class: "recap-nums" },
      cell(data.games, data.games === 1 ? "game" : "games"),
      cell(data.wins, "won", "good"),
      cell(data.losses, "lost", data.losses ? "bad" : ""),
      cell(pct(data.win_rate, 0), "win rate"));
  }

  function bestHero(hero) {
    if (!hero) return null;
    return el("p", { class: "recap-best" },
      portrait(hero.icon, hero.name, hero.hero_id),
      el("span", null, "Best hero of these games: ", el("b", { text: hero.name }), `, ${hero.wins} of ${times(hero.games, "game")} won.`));
  }

  function tile(account, data, report, plan) {
    let lede;
    let rest = [];
    if (data.state === "first_visit") {
      lede = "No earlier visit to this player is on record, so there is nothing to compare yet. From now on this spot shows what happened after each visit.";
    } else if (data.state === "quiet") {
      lede = `No new games since ${day(data.since)}${data.away_days ? `, ${times(data.away_days, "day")} ago` : ""}.`;
      rest = goalLines(report, plan);
    } else {
      lede = `${times(data.games, "game")} since you last looked on ${day(data.since)}.`;
      rest = goalLines(report, plan);
    }
    return el("section", { class: "tile recap", id: "recap-tile", "aria-labelledby": "t-recap" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-recap" }, icon("clock"), "Since you last opened"),
        el("button", { class: "btn btn-ghost btn-sm recap-close", type: "button", "aria-label": "Dismiss this summary", onclick: () => dismiss(account) },
          icon("close"), "Dismiss")),
      el("p", { class: "recap-lede", text: lede }),
      data.state === "games" ? numbers(data) : null,
      data.state === "games" ? bestHero(data.best_hero) : null,
      rest.length ? el("ul", { class: "recap-lines" }, rest.map((t) => el("li", null, icon("flag"), t))) : null);
  }

  function dismiss(account) {
    dismissed.add(account);
    markSeen(account, false);
    remove();
  }

  function remove() {
    const old = $("#panel-overview") && $("#panel-overview").querySelector("#recap-tile");
    if (old) old.remove();
  }

  function mount(account, data, report, plan) {
    const panel = $("#panel-overview");
    if (!panel) return;
    remove();
    if (dismissed.has(account) || !data || !data.available) return;
    const grid = panel.querySelector(":scope > .grid") || panel;
    grid.prepend(tile(account, data, report, plan));
    unseen.add(account);
    if (data.state === "first_visit") markSeen(account, false); // nothing to read yet, so this visit becomes the starting point
  }

  async function render(report) {
    const account = report && report.player && report.player.account_id;
    if (!account) return;
    if (!cache.has(account)) {
      try {
        cache.set(account, { data: await getJson(`/api/recap/${account}`), plan: await readPlan(account) });
      } catch {
        cache.set(account, { data: null, plan: null });
      }
    }
    const current = window.DLC.state.report;
    if (!current || !current.player || current.player.account_id !== account) return; // another player was opened meanwhile
    const { data, plan } = cache.get(account);
    mount(account, data, current, plan);
  }

  window.addEventListener("pagehide", () => { for (const account of Array.from(unseen)) markSeen(account, true); });
  window.DLC.register("recap", { render });
})();
