/* Lodestar: duos and nemeses (People tab).
   Who you win with, set against how you do without them, and the opponents who have beaten you in most of your games
   against them. The rules and the arithmetic are on the server (app/people.py); this file only words and draws them. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, ApiError, errorBlock } = window.DLC;

  const ui = { token: 0, account: null, party: true, data: null, error: null, loading: false };

  const nameOf = (person) => person.name || `Player ${person.account_id}`;
  const games = (n) => `${n} ${n === 1 ? "game" : "games"}`;
  const percent = (rate) => `${Math.round(rate * 100)}%`;

  /* A bar for a win rate with a tick for the rate without them. Drawn with style properties, never markup. */
  function rateBar(rate, solo, label) {
    const bar = el("div", { class: "pe-bar", role: "img", "aria-label": label });
    const fill = el("span", { class: "pe-fill" });
    fill.style.setProperty("--w", String(Math.max(0, Math.min(1, rate))));
    bar.append(fill);
    if (solo !== null && solo !== undefined) {
      const tick = el("span", { class: "pe-tick" });
      tick.style.setProperty("--at", String(Math.max(0, Math.min(1, solo))));
      bar.append(tick);
    }
    return bar;
  }

  function who(person, extra) {
    const name = nameOf(person);
    return el("div", { class: "pe-who" },
      portrait(person.avatar, name, String(person.account_id), "pe-face"),
      el("div", { class: "pe-name" },
        el("strong", { text: name }),
        person.saved ? el("span", { class: "pe-saved" }, icon("bookmark"), person.saved.group === "pro" ? "Saved pro" : person.saved.group === "friend" ? "Saved friend" : "Saved") : null,
        extra || null));
  }

  function openButton(person) {
    return el("button", {
      class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Analyse ${nameOf(person)}`,
      onclick: () => window.DLC.analysePlayer(String(person.account_id)),
    }, icon("search"), "Analyse");
  }

  function sampleNote(person) {
    return person.small_sample
      ? el("span", { class: "pe-small", text: `Small sample, ${games(person.games)}` })
      : null;
  }

  function verdict(duo) {
    if (duo.clear === null || duo.gap_points === null) {
      return duo.basis === "totals"
        ? "No record without them to set this against."
        : "Not enough games without them to set this against.";
    }
    const gap = Math.abs(duo.gap_points);
    const size = duo.gap_points === 0
      ? "Your win rate is the same with and without them."
      : `Your win rate is ${gap} ${gap === 1 ? "point" : "points"} ${duo.gap_points > 0 ? "higher" : "lower"} with them.`;
    return duo.clear
      ? `${size} That is bigger than chance usually explains.`
      : `${size} That could be chance at this many games.`;
  }

  function duoRow(duo) {
    const name = nameOf(duo);
    const together = `${percent(duo.win_rate)} over ${games(duo.games)}`;
    const apart = duo.solo_win_rate === null || duo.solo_win_rate === undefined
      ? null : `${percent(duo.solo_win_rate)} over ${games(duo.solo_games)}`;
    const label = `With ${name}: ${together}.${apart ? ` Without them: ${apart}.` : ""}`;
    return el("li", { class: "pe-row" },
      who(duo, sampleNote(duo)),
      el("div", { class: "pe-body" },
        el("p", { class: "pe-line" },
          el("span", { class: "pe-pair" }, el("span", { class: "pe-key", text: "With them" }), el("b", { text: together })),
          apart ? el("span", { class: "pe-pair" }, el("span", { class: "pe-key", text: "Without" }), el("b", { class: "pe-solo", text: apart })) : null),
        rateBar(duo.win_rate, duo.solo_win_rate, label),
        el("p", { class: "pe-verdict", text: verdict(duo) })),
      openButton(duo));
  }

  function nemesisRow(enemy) {
    const name = nameOf(enemy);
    const sentence = `You have lost ${enemy.losses} of ${games(enemy.games)} against ${name}.`;
    return el("li", { class: "pe-row" },
      who(enemy, sampleNote(enemy)),
      el("div", { class: "pe-body" },
        el("p", { class: "pe-sentence", text: sentence }),
        rateBar(enemy.win_rate, null, `${sentence} You won ${enemy.wins}.`),
        el("p", { class: "pe-verdict", text: `Your record: ${enemy.wins} ${enemy.wins === 1 ? "win" : "wins"}, ${enemy.losses} ${enemy.losses === 1 ? "loss" : "losses"}.` })),
      openButton(enemy));
  }

  function partySwitch() {
    const button = (value, text) => el("button", {
      class: "seg-btn", type: "button", "aria-pressed": String(ui.party === value), text,
      onclick: () => { if (ui.party !== value) { ui.party = value; load(true); } },
    });
    return el("div", { class: "seg pe-seg", role: "group", "aria-label": "Which teammates" },
      button(true, "Queued with me"), button(false, "Anyone on my team"));
  }

  function emptyDuos(data) {
    const need = data.rules.min_duo_games;
    return el("p", { class: "quiet" }, icon("info"),
      data.party
        ? `No one yet. A duo needs at least ${need} games together while queued as a party. Try "Anyone on my team" to include random teammates.`
        : `No one yet. A teammate needs at least ${need} games with you to be listed.`);
  }

  function duosTile(data) {
    const body = data.duos === null
      ? el("p", { class: "quiet" }, icon("alert"), data.duos_unavailable || "Teammate records aren't available right now.")
      : data.duos.length
        ? el("ol", { class: "pe-list" }, data.duos.map(duoRow))
        : emptyDuos(data);
    const overall = data.overall && data.overall.games
      ? `Your own record in these games: ${percent(data.overall.win_rate)} over ${games(data.overall.games)}. The tick on each bar marks your rate without that teammate.`
      : "The tick on each bar marks your rate without that teammate.";
    return el("section", { class: "tile pe-tile", "aria-labelledby": "pe-duo-title" },
      el("div", { class: "tile-title" },
        el("h2", { id: "pe-duo-title" }, icon("users"), "Your duos"),
        partySwitch()),
      el("p", { class: "pe-intro", text: overall }),
      body,
      data.more_duos ? el("p", { class: "pe-more", text: `${data.more_duos} more with ${data.rules.min_duo_games} or more games are not shown.` }) : null,
      data.history_seen === false && data.duos && data.duos.length
        ? el("p", { class: "pe-more", text: "Your match history could not be read, so these use the totals the API gives and there is no record without them." })
        : null);
  }

  function nemesesTile(data) {
    const rules = data.rules;
    const body = data.nemeses === null
      ? el("p", { class: "quiet" }, icon("alert"), data.nemeses_unavailable || "Opponent records aren't available right now.")
      : data.nemeses.length
        ? el("ol", { class: "pe-list" }, data.nemeses.map(nemesisRow))
        : el("p", { class: "quiet" }, icon("check"),
            `No one stands out. An opponent is listed after ${rules.min_nemesis_games} games against them when you have won fewer than ${Math.round(rules.nemesis_max_win_rate * 100)}% of them.`);
    return el("section", { class: "tile pe-tile", "aria-labelledby": "pe-nem-title" },
      el("div", { class: "tile-title" },
        el("h2", { id: "pe-nem-title" }, icon("swords"), "Opponents you have lost to"),
        el("span", { class: "tile-aside", text: "Records, not rankings of people." })),
      body,
      data.more_nemeses ? el("p", { class: "pe-more", text: `${data.more_nemeses} more meet the same rule and are not shown.` }) : null);
  }

  function draw() {
    const slot = $("#people-duo");
    if (!slot) return;
    if (ui.error && (ui.error.status === 401 || ui.error.status === 403)) { // not allowed to see this one: say why, no retry
      slot.replaceChildren(el("section", { class: "tile pe-tile" }, el("p", { class: "quiet" }, icon("info"), ui.error.message)));
      return;
    }
    if (ui.error) {
      slot.replaceChildren(el("section", { class: "tile pe-tile" },
        errorBlock(ui.error instanceof ApiError ? ui.error : new ApiError(0, "Could not load duos and opponents."), () => load(true))));
      return;
    }
    if (!ui.data) {
      slot.replaceChildren(el("section", { class: "tile pe-tile", "aria-busy": "true" },
        el("p", { class: "quiet" }, icon("clock"), "Looking up your teammates and opponents.")));
      return;
    }
    slot.replaceChildren(duosTile(ui.data), nemesesTile(ui.data));
  }

  async function load(force) {
    const report = window.DLC.state.report;
    const account = report && report.player ? report.player.account_id : null;
    if (!account) return;
    if (!force && account === ui.account && (ui.data || ui.loading)) return;
    const token = ++ui.token;
    ui.account = account;
    ui.loading = true;
    ui.error = null;
    if (account !== (ui.data && ui.data.account_id)) ui.data = null;
    draw();
    try {
      const data = await getJson(`/api/people/${account}?party=${ui.party}`);
      if (token !== ui.token) return;
      ui.data = data;
    } catch (error) {
      if (token !== ui.token) return;
      ui.error = error;
    } finally {
      if (token === ui.token) ui.loading = false;
    }
    draw();
  }

  window.DLC.register("duo", { render: () => load(false) });
})();
