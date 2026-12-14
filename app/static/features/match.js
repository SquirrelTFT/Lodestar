/* Match page: one finished game, from your point of view.
   Souls over time, who was ahead, your deaths, what you bought, and both scoreboards. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, ApiError, errorBlock, timeAgo, fmtInt, gradeChip, gradeWork } = window.DLC;
  const charts = window.DLC.charts;

  const ui = { token: 0, key: null, view: "grades" };

  const clock = (seconds) => {
    const s = Math.max(0, Math.round(seconds));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const souls = (v) => {
    const a = Math.abs(v);
    return a >= 10000 ? `${Math.round(a / 1000)}k` : a >= 1000 ? `${(a / 1000).toFixed(1).replace(/\.0$/, "")}k` : String(Math.round(a));
  };
  const signedSouls = (v) => (Math.abs(v) < 1 ? "0" : `${v < 0 ? "-" : "+"}${souls(v)}`);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  /* ------------------------------------------------------------------ header */

  function fact(label, value) {
    return el("div", { class: "fact" }, el("b", { class: "num", text: value }), el("small", { text: label }));
  }

  function header(d) {
    const y = d.you;
    const result = d.won === null ? null : el("span", { class: `wl ${d.won ? "win" : "loss"}` }, d.won ? "Win" : "Loss");
    return el("section", { class: "tile match-head", "aria-labelledby": "t-match" },
      el("div", { class: "mh-who" },
        portrait(y.icon, y.hero, y.hero_id, "sq lg"),
        el("div", null,
          el("div", { class: "mh-title" }, el("h2", { id: "t-match", text: y.hero }), result,
            y.grade && y.grade.grade ? gradeChip(y.grade.grade, "Your match grade", "", true) : null),
          el("p", { class: "mh-meta" },
            d.duration_s ? el("span", { class: "match-meta" }, icon("clock"), `${clock(d.duration_s)} long`) : null,
            d.start_time ? el("span", { class: "match-meta" }, timeAgo(d.start_time)) : null,
            d.left_early_at ? el("span", { class: "chip bad" }, `You left at ${clock(d.left_early_at)}`) : null))),
      el("div", { class: "facts" },
        fact("Kills / deaths / assists", `${y.kills} / ${y.deaths} / ${y.assists}`),
        fact("Final souls", fmtInt(y.net_worth)),
        fact("Last hits", fmtInt(y.last_hits)),
        fact("Denies", fmtInt(y.denies))));
  }

  /* ------------------------------------------------------------------ grades */

  const SKILL_HEADS = [["deaths", "Deaths"], ["net_worth", "Souls"], ["last_hits", "Last hits"], ["kills", "Kills"], ["assists", "Assists"], ["denies", "Denies"]];
  const REASONS = {
    left_early: "Left early, so no grade",
    no_baseline: "No data for this hero at this rank",
  };

  function skillDetail(skill) {
    return `${skill.you_fmt} against ${skill.expected_fmt} typical`;
  }

  function yourGrade(d) {
    const g = d.you.grade;
    if (!g || !g.grade) {
      return noteBlock(g && REASONS[g.reason] ? `${REASONS[g.reason]}. Everyone else is graded below.` : "There is no grade for you in this match.");
    }
    const model = gradeWork.fromMatch(g);
    const sum = g.result
      ? `${g.result === "win" ? "The win" : "The loss"} counts for a quarter of this grade. On skills alone it would be a ${g.skills_grade}.`
      : "The result of this match isn't known, so this grade is from your skills alone.";
    return el("div", { class: "mg-you" },
      el("div", { class: "mg-top" },
        el("div", { class: "mg-letter" }, el("b", { class: "num", text: g.grade }), el("small", { text: "Your grade" })),
        el("div", null,
          el("p", { class: "mg-points", text: `${g.points.toFixed(2)} of 4 points` }),
          gradeWork.headline(model),
          el("p", { class: "mg-sum", text: sum }))),
      el("details", { class: "mg-lines" },
        el("summary", null, icon("chevron", "chev"), el("span", null, "Show every line of your grade")),
        gradeWork.table(model)));
  }

  /* One table for the whole match. The switch above it changes the columns: grades for each skill, or the plain numbers.
     The overall grade stays in both so you can keep your eye on one column. */
  const NUM_HEADS = [["kda", "K / D / A"], ["net_worth", "Souls"], ["last_hits", "Last hits"], ["denies", "Denies"]];

  function heroCell(p) {
    return el("th", { scope: "row" }, el("span", { class: "mg-hero" }, portrait(p.icon, p.hero, p.hero_id, "sq sm"),
      el("span", { class: "sb-name" }, el("span", { text: p.hero }),
        p.you ? el("span", { class: "chip gold-chip", text: "You" }) : null,
        p.left_early ? el("span", { class: "chip bad", text: "Left" }) : null)));
  }

  function gradeCells(p, graded, view) {
    const g = p.grade || {};
    const cols = view === "grades" ? SKILL_HEADS.length : NUM_HEADS.length;
    if (!graded) return [];
    if (!g.grade) {
      const why = REASONS[g.reason] || "No grade";
      return view === "grades"
        ? [el("td", { class: "mg-none", colspan: String(1 + cols), text: why })]
        : [el("td", { class: "mg-none", title: why }, el("span", { text: "-" }), el("span", { class: "sr-only", text: why }))];
    }
    const overall = el("td", null, gradeChip(g.grade, "Overall grade", g.result ? `${g.result === "win" ? "won" : "lost"}, skills alone ${g.skills_grade}` : "", true));
    if (view === "numbers") return [overall];
    return [overall, ...SKILL_HEADS.map(([key, label]) => {
      const sk = g.skills.find((x) => x.key === key);
      return el("td", null, sk ? gradeChip(sk.grade, label, skillDetail(sk)) : el("span", { class: "mg-none", text: "-" }));
    })];
  }

  function numberCells(p) {
    return [
      el("td", { text: `${p.kills} / ${p.deaths} / ${p.assists}` }),
      el("td", { text: fmtInt(p.net_worth) }),
      el("td", { text: fmtInt(p.last_hits) }),
      el("td", { text: fmtInt(p.denies) }),
    ];
  }

  function everyoneTable(d, view, graded) {
    const heads = view === "grades" ? SKILL_HEADS : NUM_HEADS;
    const span = 1 + (graded ? 1 : 0) + heads.length;
    const group = (side, title) => {
      const rows = d.scoreboard.filter((p) => (side === "mine" ? p.team === d.you.team : p.team !== d.you.team));
      if (!rows.length) return null;
      const won = side === "mine" ? d.won : d.won === null ? null : !d.won;
      return el("tbody", null,
        el("tr", { class: "mx-team" }, el("th", { scope: "colgroup", colspan: String(span) },
          el("span", null, title, won === null ? null : el("span", { class: `wl ${won ? "win" : "loss"}`, text: won ? "Won" : "Lost" })))),
        rows.map((p) => el("tr", { class: p.you ? "me" : "" }, heroCell(p), ...gradeCells(p, graded, view), ...(view === "numbers" ? numberCells(p) : []))));
    };
    return el("table", { class: `mx mx-${view}` },
      el("caption", { class: "sr-only", text: view === "grades" ? "Everyone in the match: a grade for each skill" : "Everyone in the match: kills, deaths, assists, souls and last hits" }),
      el("thead", null, el("tr", null,
        el("th", { scope: "col", text: "Hero" }),
        graded ? el("th", { scope: "col", text: "Grade" }) : null,
        heads.map(([, label]) => el("th", { scope: "col", text: label })))),
      group("mine", "Your team"), group("theirs", "Enemy team"));
  }

  function everyoneTile(d) {
    const graded = !!(d.grading && d.grading.available);
    const body = el("div", { class: "mg-wrap", role: "region", tabindex: "0", "aria-label": "Everyone in the match" });
    const aside = el("div", { class: "seg mx-seg", role: "group", "aria-label": "What to show" });
    const draw = () => {
      const view = graded ? ui.view : "numbers";
      body.replaceChildren(everyoneTable(d, view, graded));
      for (const b of aside.children) b.setAttribute("aria-pressed", String(b.dataset.view === view));
    };
    if (graded) {
      for (const [view, label] of [["grades", "Grades"], ["numbers", "Numbers"]]) {
        aside.append(el("button", { type: "button", class: "seg-btn", dataset: { view }, onclick: () => { ui.view = view; draw(); } }, label));
      }
    }
    draw();
    return el("section", { class: "tile match-everyone", "aria-labelledby": "t-score" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-score" }, icon("users"), "Everyone in the match"), graded ? aside : null),
      body,
      el("p", { class: "mx-hint", text: "Swipe sideways to see every column." }));
  }

  const MATCH_NOTES = [
    "Each skill is compared with the average for players of the same rank on the same hero, in matches of about the same length, because longer matches mean more of everything.",
    "One match swings a lot more than an average over many, so the lines are wider than on the report cards. Even a strong player has the odd D.",
    "Players who left early get no grade, and accuracy isn't in match records, so it isn't graded here.",
  ];

  function gradesTile(d) {
    const g = d.grading;
    if (!g) return null; // an older saved copy of the page's data
    const head = (aside) => el("div", { class: "tile-title" }, el("h2", { id: "t-grades" }, icon("trophy"), "Match grade"), aside);
    if (!g.available) {
      return el("section", { class: "tile match-grades", "aria-labelledby": "t-grades" }, head(null), noteBlock(g.message || "This match could not be graded."));
    }
    const w = g.window;
    const total = d.scoreboard.length;
    const who = g.graded === total ? `All ${total} players are` : `${g.graded} of ${total} players are`;
    const fromLobby = g.bracket_from === "lobby";
    const rankNote = fromLobby
      ? `${g.bracket} is the average rank of the players in this match.`
      : `This record doesn't say what rank the lobby was, so your rank (${g.bracket}) is used.`;
    return el("section", { class: "tile match-grades", "aria-labelledby": "t-grades" },
      head(el("span", { class: "tile-aside", text: fromLobby ? `Lobby average: ${g.bracket}` : `Your rank: ${g.bracket}` })),
      el("p", { class: "lede" },
        `${who} graded against ${g.bracket} players on the same hero, in matches ${w.min_minutes} to ${w.max_minutes} minutes long from the last ${w.days} days. ${rankNote} Typical earns a C.`),
      yourGrade(d),
      howGradesWork(d));
  }

  /* One disclosure for everything about how the grades are worked out: this page's rules, then the points. */
  function howGradesWork(d) {
    const g = d.you.grade;
    if (g && g.grade) return gradeWork.notes(gradeWork.fromMatch(g), MATCH_NOTES, "How match grades work");
    return el("details", { class: "notes" },
      el("summary", null, icon("info"), el("span", null, "How match grades work")),
      el("ul", null, MATCH_NOTES.map((text) => el("li", { text }))));
  }

  /* ------------------------------------------------------------------ souls charts */

  function noteBlock(text) {
    return el("p", { class: "match-note" }, icon("info"), el("span", { text }));
  }

  function soulsTile(d) {
    const head = el("div", { class: "tile-title" }, el("h2", { id: "t-souls" }, icon("gem"), "Souls over time"),
      el("span", { class: "tile-aside", text: "Average per player on each side" }));
    if (!d.souls) {
      return el("section", { class: "tile", "aria-labelledby": "t-souls" }, head, noteBlock("The API did not include souls over time for this match, so there is no graph."));
    }
    const s = d.souls;
    const line = (key) => s.times.map((t, i) => ({ x: t, y: s[key][i] }));
    const last = s.times[s.times.length - 1];
    const deaths = d.deaths || [];
    const marked = deaths.filter((t) => t <= last);
    const missed = deaths.length - marked.length;
    const step = last > 40 * 60 ? 10 * 60 : 5 * 60;
    const ticks = [];
    for (let t = 0; t <= last; t += step) ticks.push({ x: t, label: `${t / 60} min` });
    return el("section", { class: "tile", "aria-labelledby": "t-souls" }, head,
      charts.line({
        series: [
          { label: "You", short: "You", tone: "you", points: line("you") },
          { label: "Teammates (average)", short: "Team", tone: "team", points: line("team") },
          { label: "Enemies (average)", short: "Enemy", tone: "enemy", points: line("enemy") },
        ],
        xTicks: ticks, xTip: (x) => clock(x), yFormat: souls, height: 280, zero: true, endLabels: true, band: ["you", "team"],
        events: marked.map((t) => ({ x: t, label: `You died at ${clock(t)}` })),
        caption: "Souls over time for you, your teammates and the enemy team", tableHead: "Time",
      }),
      el("p", { class: "chart-foot" }, el("i", { class: "band-key", "aria-hidden": "true" }), "The shaded gap is how far you were ahead of or behind your teammates' average."),
      marked.length ? el("p", { class: "chart-foot" }, el("i", { class: "death-key", "aria-hidden": "true" }), `Triangles mark your ${plural(marked.length, "death", "deaths")}.`) : null,
      missed > 0 ? el("p", { class: "chart-foot" }, `${plural(missed, "death", "deaths")} came after the last souls reading and ${missed === 1 ? "is" : "are"} not marked.`) : null,
      d.deaths === null && d.you.deaths > 0 ? noteBlock("The API did not say when you died in this match, so the graph has no death markers.") : null);
  }

  function leadTile(d) {
    if (!d.souls || !d.souls.lead.some((v) => v !== null)) return null;
    const s = d.souls;
    const points = s.times.map((t, i) => ({ x: t, y: s.lead[i] }));
    const end = s.lead.filter((v) => v !== null).pop();
    const last = s.times[s.times.length - 1];
    const ticks = [];
    for (let t = 0; t <= last; t += last > 40 * 60 ? 10 * 60 : 5 * 60) ticks.push({ x: t, label: `${t / 60} min` });
    return el("section", { class: "tile", "aria-labelledby": "t-lead" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-lead" }, icon("trend"), "Which team was ahead"),
        el("span", { class: `chip ${end >= 0 ? "good" : "bad"}`, text: end === 0 ? "Level at the end" : `${souls(Math.abs(end))} souls ${end > 0 ? "ahead" : "behind"} at the end` })),
      el("p", { class: "lede" }, "Souls across your whole team minus the enemy team's. Above the line your team was ahead."),
      charts.line({
        series: [{ label: "Your team's lead", tone: "you", points }],
        xTicks: ticks, xTip: (x) => clock(x), yFormat: signedSouls, height: 220, diverge: true,
        caption: "Your team's souls lead over time", tableHead: "Time",
      }));
  }

  /* ------------------------------------------------------------------ items */

  const PHASES = [
    ["First 10 minutes", 0, 600],
    ["10 to 20 minutes", 600, 1200],
    ["After 20 minutes", 1200, Infinity],
  ];

  function itemRow(item) {
    return el("li", { class: "buy" },
      el("span", { class: "buy-time", text: clock(item.t) }),
      portrait(item.icon, item.name, item.item_id, "sq"),
      el("span", { class: "buy-name" }, el("b", { text: item.name }),
        item.sold_t ? el("small", { text: `Sold at ${clock(item.sold_t)}` }) : null),
      item.tier ? el("span", { class: "chip neutral", title: `Tier ${item.tier}`, text: `Tier ${item.tier}` }) : null);
  }

  function itemsTile(d) {
    const head = el("div", { class: "tile-title" }, el("h2", { id: "t-items" }, icon("helm"), "What you bought"),
      d.items.length ? el("span", { class: "tile-aside", text: plural(d.items.length, "purchase", "purchases") }) : null);
    if (!d.items.length) {
      return el("section", { class: "tile", "aria-labelledby": "t-items" }, head,
        noteBlock(d.items_unnamed ? `${plural(d.items_unnamed, "purchase", "purchases")} could not be matched to an item name, so none are shown.` : "No item purchases are available for this match."));
    }
    return el("section", { class: "tile", "aria-labelledby": "t-items" }, head,
      el("div", { class: "phases" }, PHASES.map(([label, from, to]) => {
        const rows = d.items.filter((i) => i.t >= from && i.t < to);
        return rows.length ? el("div", { class: "phase" }, el("h3", { text: label }), el("ul", { class: "buys" }, rows.map(itemRow))) : null;
      })),
      d.items_unnamed ? noteBlock(`${plural(d.items_unnamed, "purchase", "purchases")} could not be matched to an item name and ${d.items_unnamed === 1 ? "is" : "are"} left out.`) : null);
  }

  /* ------------------------------------------------------------------ page */

  function draw(d, ctx) {
    const view = $("#match-view");
    document.title = `${d.you.hero}${d.won === null ? "" : d.won ? " win" : " loss"} - ${window.DLC.brand.name}`;
    view.replaceChildren(el("div", { class: "grid" }, header(d), gradesTile(d), everyoneTile(d), soulsTile(d), leadTile(d), itemsTile(d)));
    window.DLC.animateIn("#match-view");
    window.DLC.runHooks("match", view, d, ctx || {});
  }

  /* A grey outline of the page while it loads: the same blocks in the same places, so nothing jumps when the data arrives. */
  function skeleton() {
    const bone = (cls) => el("span", { class: `mskel ${cls}` });
    const tile = (cls, ...kids) => el("div", { class: `tile mskel-tile ${cls}` }, ...kids);
    return el("div", { class: "grid match-skeleton", role: "status", "aria-label": "Loading the match" },
      tile("head", bone("sq"), el("div", { class: "grow" }, bone("title"), bone("line short")), bone("facts")),
      tile("grade", bone("letter"), el("div", { class: "grow" }, bone("line"), bone("line"), bone("line short"))),
      tile("rows", bone("line short"), ...[0, 1, 2, 3, 4, 5].map(() => bone("row"))),
      tile("chart", bone("line short"), bone("plot")),
      el("span", { class: "sr-only", text: "Loading the match from the Deadlock API." }));
  }

  function loading() {
    $("#match-view").replaceChildren(skeleton());
  }

  async function load(matchId, accountId) {
    const token = ++ui.token;
    const view = $("#match-view");
    if (!accountId) {
      view.replaceChildren(el("div", { class: "state" }, el("span", { class: "ic-chip bad" }, icon("alert")),
        el("h2", null, "Which player?"), el("p", null, "Open a match from a player's Matches tab so we know whose view to show.")));
      return;
    }
    loading();
    try {
      const data = await getJson(`/api/match/${matchId}?account_id=${accountId}`);
      if (token !== ui.token) return;
      draw(data, { matchId, accountId });
    } catch (error) {
      if (token !== ui.token) return;
      document.title = `Match - ${window.DLC.brand.name}`;
      view.replaceChildren(errorBlock(error instanceof ApiError ? error : new ApiError(0, "Could not load this match."), () => load(matchId, accountId)));
    }
  }

  function onRoute(route) {
    if (route.page !== "match") {
      ui.token++; // drop anything still loading
      ui.key = null;
      return;
    }
    const key = `${route.matchId}/${route.accountId}`;
    if (key === ui.key) return;
    ui.key = key;
    load(route.matchId, route.accountId);
  }

  const back = document.querySelector(".page-match .back");
  if (back) back.addEventListener("click", () => window.DLC.setTab("matches"));

  window.DLC.register("match", { onRoute });
})();
