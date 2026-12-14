/* Build habits.
   Coach tab: does the same thing keep happening across your last games (dying with souls unspent, no Vitality item by
   minute 12, finishing with no Vitality item)? Match page: when you bought each item against when players at your rank
   typically buy it. Every sentence comes from the server with its numbers; this file only lays it out. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, ApiError } = window.DLC;

  const clock = (seconds) => {
    const s = Math.max(0, Math.round(seconds));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const span = (seconds) => {
    const s = Math.abs(Math.round(seconds));
    const minutes = Math.floor(s / 60);
    const rest = s % 60;
    return [minutes ? `${minutes} min` : "", rest || !minutes ? `${rest} s` : ""].filter(Boolean).join(" ");
  };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const message = (error) => (error instanceof ApiError ? error.message : "Could not load this. Try again in a moment.");

  /* ------------------------------------------------------------------ Coach tab: the habits audit */

  const ui = { account: null, data: new Map(), token: 0, loading: null };

  function howNotes(items) {
    return el("details", { class: "notes hb-how" },
      el("summary", null, icon("info"), el("span", null, "How this is worked out")),
      el("ul", null, items.map((text) => el("li", { text }))));
  }

  function foundCard(habit, account) {
    const games = habit.match_ids.slice(0, 3);
    return el("article", { class: "hb-card", "aria-label": habit.headline },
      el("div", { class: "ins-head" },
        el("span", { class: "ic-chip bad" }, icon(habit.icon)),
        el("h3", { text: habit.headline })),
      el("p", { class: "hb-evidence", text: habit.summary }),
      habit.reason ? el("p", { class: "ins-advice" }, icon("bulb"), habit.reason) : null,
      games.length
        ? el("p", { class: "hb-games" }, el("span", { text: "Recent games where it happened:" }),
            games.map((id, i) => el("a", { class: "chip neutral hb-link", href: `#/match/${id}/${account}`,
              "aria-label": `Open game ${i + 1} of ${games.length} where this happened` }, "Open game")))
        : null,
      howNotes(habit.how));
  }

  function quietRow(habit) {
    const checked = habit.status === "clear";
    return el("div", { class: "hb-quiet" },
      el("span", { class: `hb-dot${checked ? " ok" : ""}` }, icon(checked ? "check" : "info")),
      el("div", null, el("b", { text: habit.title }), el("span", { text: habit.summary })));
  }

  function habitsTile(data, account) {
    const found = data.habits.filter((h) => h.status === "found");
    const quiet = data.enough ? data.habits.filter((h) => h.status !== "found") : []; // too few games: the lead says it all
    return el("section", { class: "tile hb-tile", "aria-labelledby": "t-habits" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-habits" }, icon("helm"), "Build habits"),
        data.analysed ? el("span", { class: "tile-aside", text: `Your last ${plural(data.analysed, "game", "games")}` }) : null),
      el("p", { class: "hb-lead", text: data.message || data.summary }),
      found.length ? el("div", { class: "hb-cards" }, found.map((h) => foundCard(h, account))) : null,
      quiet.length ? el("div", { class: "hb-quiets" }, quiet.map(quietRow)) : null,
      data.unreadable
        ? el("p", { class: "hb-note" }, icon("info"),
            data.unreadable === data.requested
              ? `None of your last ${plural(data.requested, "game", "games")} could be read from the API.`
              : `${plural(data.unreadable, "game", "games")} of the last ${data.requested} could not be read from the API and ${data.unreadable === 1 ? "is" : "are"} left out.`)
        : null);
  }

  function statusTile(text, retry) {
    return el("section", { class: "tile hb-tile", "aria-labelledby": "t-habits" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-habits" }, icon("helm"), "Build habits")),
      el("p", { class: "hb-lead", role: "status", text }),
      retry ? el("button", { class: "btn btn-ghost", type: "button", onclick: retry }, icon("refresh"), "Try again") : null);
  }

  function show(node) {
    const slot = $("#coach-habits");
    if (slot) slot.replaceChildren(node);
  }

  async function load(account) {
    const token = ++ui.token;
    ui.loading = account;
    show(statusTile("Looking through your last games. This reads up to 12 match records, so it can take a few seconds."));
    try {
      const data = await getJson(`/api/habits/${account}`);
      if (token !== ui.token) return;
      ui.data.set(account, data);
      show(habitsTile(data, account));
    } catch (error) {
      if (token !== ui.token) return;
      show(statusTile(message(error), () => load(account)));
    } finally {
      if (token === ui.token) ui.loading = null;
    }
  }

  const panel = $("#panel-coach");
  const visible = () => panel && !panel.hidden;

  function render(report) {
    const account = report && report.player && report.player.account_id;
    if (!account) return;
    if (account !== ui.account) { ui.account = account; ui.token++; ui.loading = null; }
    const have = ui.data.get(account);
    if (have) show(habitsTile(have, account));
    else if (visible()) { if (ui.loading !== account) load(account); }
    else show(statusTile("Open this tab and Lodestar reads your last games to look for habits."));
  }

  /* Reading a dozen match records is the expensive part, so it starts when the tab is opened, not on every analysis. */
  if (panel) {
    new MutationObserver(() => {
      if (visible() && ui.account && !ui.data.has(ui.account) && ui.loading !== ui.account) load(ui.account);
    }).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
  }

  window.DLC.register("habits", { render });

  /* ------------------------------------------------------------------ match page: the build check */

  const VERDICT = {
    late: (row) => ({ tone: "bad", text: `${span(row.gap_s)} later` }),
    early: (row) => ({ tone: "neutral", text: `${span(row.gap_s)} earlier` }),
    on_pace: () => ({ tone: "good", text: "About typical" }),
    no_data: (row) => ({ tone: "neutral", text: "Not enough data", title: row.matches ? `Only ${plural(row.matches, "match", "matches")} at your rank` : "No matches at your rank" }),
  };

  function track(row, scale) {
    if (row.typical_s === null) return el("span", { class: "hb-track none", "aria-hidden": "true" });
    const at = (t) => Math.min(97, Math.max(3, (t / scale) * 100));
    const a = at(row.typical_s);
    const b = at(row.bought_s);
    return el("span", { class: "hb-track dumb", "aria-hidden": "true" },
      el("span", { class: "dumb-link", style: `left:${Math.min(a, b)}%;width:${Math.abs(a - b)}%` }),
      el("span", { class: "dumb-then", style: `left:${a}%` }),
      el("span", { class: "dumb-now", style: `left:${b}%` }));
  }

  function checkRow(row, scale) {
    const verdict = VERDICT[row.verdict] ? VERDICT[row.verdict](row) : VERDICT.no_data(row);
    const times = row.typical_s === null
      ? `Bought at ${clock(row.bought_s)}`
      : `Bought at ${clock(row.bought_s)}, typical ${clock(row.typical_s)}`;
    return el("li", { class: `hb-row ${row.verdict}` },
      portrait(row.icon, row.name, row.item_id, "sq"),
      el("span", { class: "hb-name" }, el("b", { text: row.name }), el("small", { text: times })),
      track(row, scale),
      el("span", { class: `chip ${verdict.tone} hb-verdict`, title: verdict.title || null, text: verdict.text }));
  }

  function checkBody(data) {
    if (!data.available) return [el("p", { class: "hb-lead", role: "status", text: data.message })];
    const scale = Math.max(60, ...data.items.flatMap((r) => [r.bought_s, r.typical_s || 0])) * 1.04;
    return [
      el("p", { class: "hb-lead", text: data.summary }),
      el("p", { class: "hb-key" },
        el("span", null, el("i", { class: "k-then" }), `Typical time at ${data.bracket}`),
        el("span", null, el("i", { class: "k-now" }), "When you bought it")),
      el("ul", { class: "hb-rows" }, data.items.map((row) => checkRow(row, scale))),
      howNotes(data.notes),
    ];
  }

  function checkTile(content) {
    return el("section", { class: "tile hb-check", "aria-labelledby": "t-check" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-check" }, icon("clock"), "Build check")),
      content);
  }

  window.DLC.hook("match", (view, _data, ctx) => {
    if (!view || !ctx || !ctx.matchId || !ctx.accountId) return;
    const tile = checkTile(el("p", { class: "hb-lead", role: "status", text: "Comparing your buy times with players at your rank." }));
    const anchor = view.querySelector("#t-items");
    const grid = view.querySelector(".grid");
    const after = anchor && anchor.closest("section");
    if (after) after.after(tile);
    else if (grid) grid.append(tile);
    else return;
    getJson(`/api/buildcheck/${ctx.matchId}?account_id=${ctx.accountId}`).then(
      (data) => { if (tile.isConnected) tile.replaceChildren(tile.firstElementChild, ...checkBody(data)); },
      (error) => { if (tile.isConnected) tile.replaceChildren(tile.firstElementChild, el("p", { class: "hb-lead", role: "status", text: message(error) })); });
  });
})();
