/* Coach tab: hero-pool advice. Which heroes to keep, which to drop, which to try, with the numbers behind each line.
   Everything comes from GET /api/pool/<account>; the rules are written out under the lists. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, ApiError } = window.DLC;

  const ui = { key: null, data: null, error: null, busy: false, token: 0 };

  const percent = (v) => `${Math.round(v * 100)}%`;
  const slot = () => $("#coach-pool");

  const GROUPS = [
    {
      key: "keep", icon: "check", title: "Keep playing", tone: "good",
      empty: "No hero stands clearly above typical yet. Heroes need 10 games before they can show up here.",
    },
    {
      key: "drop", icon: "down", title: "Rest for now", tone: "bad",
      empty: "No hero is clearly holding you back. A hero needs 12 games and a gap of 6 points before it shows up here.",
    },
    {
      key: "try", icon: "star", title: "Worth a try", tone: "gold",
      empty: "No hero you rarely play stands out at your rank right now.",
    },
  ];

  function chips(group, row) {
    if (group.key === "try") {
      return el("span", { class: "chip neutral" }, `${percent(row.rank_win_rate)} at your rank`);
    }
    const better = row.gap > 0;
    return [
      el("span", { class: `chip ${better ? "good" : "bad"}` }, `${percent(row.win_rate)} won`),
      el("span", { class: "chip neutral" }, `${percent(row.expected_win_rate)} typical`),
      el("span", { class: "chip neutral" }, row.clear ? "Clear gap" : "A lean"),
    ];
  }

  function line(group, row) {
    return el("li", { class: "pool-row" },
      portrait(row.icon, row.name, row.hero_id),
      el("div", { class: "pool-body" },
        el("div", { class: "pool-head" },
          el("b", { class: "pool-name", text: row.name }),
          el("span", { class: "pool-chips" }, chips(group, row))),
        el("p", { class: "pool-text", text: row.text })));
  }

  function groupBlock(data, group) {
    const rows = data[group.key] || [];
    return el("section", { class: `pool-group pool-${group.key}`, "aria-label": group.title },
      el("h3", { class: "pool-h" }, icon(group.icon), group.title),
      rows.length
        ? el("ul", { class: "pool-list" }, rows.map((row) => line(group, row)))
        : el("p", { class: "pool-none", text: group.empty }));
  }

  function titleRow(aside) {
    return el("div", { class: "tile-title" },
      el("h2", { id: "t-pool" }, icon("hero"), "Hero pool"),
      aside ? el("span", { class: "tile-aside", text: aside }) : null);
  }

  function note(iconName, heading, text, action) {
    return el("div", { class: "empty" },
      el("span", { class: "ic-chip" }, icon(iconName)),
      el("strong", { text: heading }),
      el("p", { text: text }),
      action || null);
  }

  function body() {
    const data = ui.data;
    if (ui.busy && !data) return note("clock", "Looking at your heroes", "Comparing your win rate on each hero with players at your rank.");
    if (ui.error) {
      return note("alert", "Hero advice isn't available", ui.error,
        el("button", { class: "btn btn-ghost", type: "button", onclick: () => load(true) }, icon("refresh"), "Try again"));
    }
    if (!data) return null;
    if (!data.available) {
      return note("info", "Your rank isn't known yet",
        "Hero advice compares you with players at your rank. Choose a rank in Filters, or play a ranked game so one shows up.");
    }
    if (!data.enough) {
      const left = Math.max(0, data.needed - data.games);
      return note("hero", `Hero advice needs ${data.needed} games`,
        `You have ${data.games} counted games, so ${left} more. Unranked and ranked games count; abandoned ones and other modes do not.`);
    }
    if (!data.baseline) {
      return note("info", "No rank numbers to compare with",
        "The API has too few games from your rank to say what a typical win rate is for each hero. Try again later or pick another rank.");
    }
    return el("div", null,
      el("p", { class: "lede" }, `Measured against players at ${data.bracket || "your rank"}, over the games the API still lists for you.`),
      el("div", { class: "pool-groups" }, GROUPS.map((g) => groupBlock(data, g))),
      data.steady ? el("p", { class: "fine pool-steady", text: `${data.steady} more ${data.steady === 1 ? "hero is" : "heroes are"} close to typical, so nothing to change there.` }) : null,
      el("details", { class: "notes pool-notes" },
        el("summary", null, icon("info"), el("span", null, "How these are worked out")),
        el("ul", null, (data.rules || []).map((r) => el("li", { text: r })))));
  }

  function draw() {
    const node = slot();
    if (!node) return;
    const data = ui.data;
    const aside = data && data.enough ? `${data.games} games` : null;
    const content = body();
    node.replaceChildren(el("section", { class: "tile pool", "aria-labelledby": "t-pool" }, titleRow(aside), content));
  }

  async function load(force) {
    const report = window.DLC.state.report;
    const player = report && report.player;
    if (!player || !player.account_id) return;
    const key = `${player.account_id}/${player.tier || ""}`;
    if (!force && key === ui.key && (ui.data || ui.busy)) { draw(); return; }
    ui.key = key;
    const token = ++ui.token;
    ui.busy = true;
    ui.error = null;
    ui.data = null;
    draw();
    try {
      const query = player.tier ? `?tier=${encodeURIComponent(player.tier)}` : "";
      const data = await getJson(`/api/pool/${player.account_id}${query}`);
      if (token !== ui.token) return;
      ui.data = data;
    } catch (error) {
      if (token !== ui.token) return;
      ui.error = error instanceof ApiError ? error.message : "Something went wrong while working out your hero pool.";
    } finally {
      if (token === ui.token) { ui.busy = false; draw(); }
    }
  }

  window.DLC.register("pool", { render: () => load(false) });
})();
