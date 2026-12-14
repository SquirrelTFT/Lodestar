/* Lodestar: compare two players (People tab).
   The player you are looking at, set beside a saved friend or pro in the same grade table the report card uses. Each player
   is graded against players at their own rank, exactly as on their own card, so the page says plainly when the ranks differ.
   The server does all the grading; this file lays the two tables side by side. */
(() => {
  "use strict";
  const { $, el, icon, portrait, getJson, ApiError, errorBlock, gradeChip } = window.DLC;

  const GROUPS = [["friend", "Friends"], ["pro", "Pro players"], ["other", "Other"]];
  const ui = { saved: null, pick: "", token: 0, result: null, error: null, loading: false, subject: null };

  const label = (fav) => fav.nickname || fav.name || `Player ${fav.account_id}`;
  const percent = (rate) => (typeof rate === "number" ? `${Math.round(rate * 100)}%` : "No record");
  const games = (n) => (typeof n === "number" ? `${n} ${n === 1 ? "game" : "games"}` : "");

  /* ------------------------------------------------------------------ saved players */

  async function loadSaved() {
    try {
      const body = await getJson("/api/favorites");
      ui.saved = body.favorites || [];
    } catch {
      ui.saved = ui.saved || [];
    }
    if (ui.pick && !ui.saved.some((f) => String(f.account_id) === ui.pick)) ui.pick = "";
    draw();
  }

  /* ------------------------------------------------------------------ pieces */

  function picker(subject) {
    const choices = (ui.saved || []).filter((f) => f.account_id !== subject.account_id);
    const select = el("select", { class: "dm-select pe-pick", id: "pe-pick", "aria-describedby": "pe-pick-hint" },
      el("option", { value: "", text: "Choose a saved player" }),
      GROUPS.map(([group, title]) => {
        const here = choices.filter((f) => f.group === group);
        return here.length ? el("optgroup", { label: title }, here.map((f) => el("option", { value: String(f.account_id), text: label(f) }))) : null;
      }));
    select.value = ui.pick;
    select.addEventListener("change", () => { ui.pick = select.value; if (ui.pick) compare(); else { ui.result = null; ui.error = null; draw(); } });
    return el("div", { class: "dm-controls" },
      el("div", { class: "dm-field" },
        el("label", { for: "pe-pick", text: `Compare ${subject.name || `player ${subject.account_id}`} with` }), select),
      el("button", { class: "btn btn-primary", type: "button", disabled: !ui.pick, onclick: () => compare(), "aria-describedby": "pe-pick-hint" },
        icon("refresh"), "Compare"));
  }

  function who(side) {
    const name = side.name || `Player ${side.account_id}`;
    return el("div", { class: "pe-head" },
      portrait(side.avatar, name, String(side.account_id), "pe-face"),
      el("div", { class: "pe-name" },
        el("strong", { text: name }),
        el("span", { class: "pe-sub", text: side.status === "ok" ? (side.rank || "Rank unknown") : "Not graded" })));
  }

  function overall(side) {
    if (side.status !== "ok") return el("p", { class: "pe-why", text: side.reason });
    const o = side.overall;
    const stats = side.stats || {};
    return el("div", { class: "pe-overall" },
      o ? gradeChip(o.grade, `${side.name || "Player"} overall grade`, `${o.points} of 4 points`, true) : el("span", { class: "pe-nograde", text: "No overall grade" }),
      el("p", { class: "pe-sub" },
        typeof stats.win_rate === "number" ? `${percent(stats.win_rate)} won over ${games(stats.games)}` : games(stats.games)));
  }

  function sideCell(cell, ahead, owner) {
    const tag = el("span", { class: "pe-owner", text: owner });
    if (!cell || !cell.grade) {
      return el("div", { class: "pe-cell none" }, tag, el("span", { class: "pe-val", text: cell && cell.you ? cell.you : "No grade" }),
        el("span", { class: "pe-sub", text: cell && cell.note ? cell.note : "Too few games" }));
    }
    return el("div", { class: `pe-cell${ahead ? " ahead" : ""}` },
      tag,
      gradeChip(cell.grade, "Grade", cell.typical ? `${cell.you}, typical ${cell.typical}` : cell.you),
      el("span", { class: "pe-val", text: cell.you || "" }),
      cell.typical ? el("span", { class: "pe-sub", text: `typical ${cell.typical}` }) : null,
      ahead ? el("span", { class: "sr-only", text: "Further above their own rank on this line." }) : null);
  }

  const rowFor = (nameA, nameB) => (r) => el("li", { class: `pe-crow${r.result ? " result" : ""}` },
    el("span", { class: "pe-stat", text: r.label }),
    sideCell(r.a, r.better === "a", nameA),
    sideCell(r.b, r.better === "b", nameB));

  const heroRowFor = (nameA, nameB) => (h) => {
    const cell = (side, owner) => el("div", { class: "pe-cell" },
      el("span", { class: "pe-owner", text: owner }),
      side.grade ? gradeChip(side.grade, `${h.name} grade`) : null,
      el("span", { class: "pe-val", text: `${percent(side.win_rate)} in ${games(side.games)}` }));
    return el("li", { class: "pe-crow" },
      el("span", { class: "pe-stat pe-hero" }, portrait(h.icon, h.name, String(h.hero_id), "pe-face sm"), el("span", { text: h.name })),
      cell(h.a, nameA), cell(h.b, nameB));
  };

  function resultView(r) {
    const nameA = r.a.name || `Player ${r.a.account_id}`;
    const nameB = r.b.name || `Player ${r.b.account_id}`;
    const parts = [
      el("div", { class: "pe-sides" },
        el("div", { class: "pe-side" }, who(r.a), overall(r.a)),
        el("div", { class: "pe-side" }, who(r.b), overall(r.b)))];
    if (r.rank_note) parts.push(el("p", { class: "pe-ranknote", role: "note" }, icon("info"), r.rank_note));
    if (r.rows) {
      parts.push(
        el("div", { class: "pe-table", role: "group", "aria-label": `Grades for ${nameA} and ${nameB}, line by line` },
          el("div", { class: "pe-colhead", "aria-hidden": "true" }, el("span"), el("span", { text: nameA }), el("span", { text: nameB })),
          el("ol", { class: "pe-rows" }, r.rows.map(rowFor(nameA, nameB)))),
        el("p", { class: "pe-foot", text: "A highlighted cell is further above that player's own rank on the line. Grades say how far above or below typical for the player's rank, not who plays better." }));
    }
    if (r.heroes && r.heroes.length) {
      parts.push(
        el("h3", { class: "pe-sub-title", text: "Heroes you both play" }),
        el("ol", { class: "pe-rows" }, r.heroes.map(heroRowFor(nameA, nameB))));
    } else if (r.rows) {
      parts.push(el("p", { class: "pe-foot", text: "You have no hero in common with enough games to grade." }));
    }
    return el("div", { class: "pe-result" }, parts);
  }

  /* ------------------------------------------------------------------ drawing and loading */

  function draw() {
    const slot = $("#people-compare");
    const report = window.DLC.state.report;
    if (!slot || !report || !report.player) return;
    const subject = { account_id: report.player.account_id, name: report.player.name };
    ui.subject = subject.account_id;

    let body;
    if (ui.saved && !ui.saved.filter((f) => f.account_id !== subject.account_id).length) {
      body = el("div", { class: "state pe-empty" },
        el("span", { class: "ic-chip" }, icon("bookmark")),
        el("h2", { text: "Save a player first" }),
        el("p", { text: "Compare works with players on your saved list. Find a friend or a pro with the search box on the Analyse page, then press the bookmark on their card." }),
        el("div", { class: "state-actions" }, el("a", { class: "btn btn-ghost", href: "#/saved" }, icon("bookmark"), "Open saved players")));
    } else {
      body = el("div", { class: "pe-wrap" },
        picker(subject),
        el("p", { class: "pe-hint", id: "pe-pick-hint", text: "Each player is graded against players at their own rank, with the same 30 days and match lengths as a normal analysis." }),
        ui.loading ? el("p", { class: "quiet", "aria-busy": "true" }, icon("clock"), "Grading both players. This can take a few seconds.")
          : ui.error ? (ui.error.status === 401 || ui.error.status === 403 || ui.error.status === 422
              ? el("p", { class: "quiet" }, icon("info"), ui.error.message)
              : errorBlock(ui.error instanceof ApiError ? ui.error : new ApiError(0, "Could not compare these players."), () => compare()))
          : ui.result ? resultView(ui.result) : null);
    }
    slot.replaceChildren(el("section", { class: "tile pe-tile", "aria-labelledby": "pe-compare-title" },
      el("div", { class: "tile-title" }, el("h2", { id: "pe-compare-title" }, icon("shield"), "Compare with a saved player")),
      body));
  }

  async function compare() {
    const report = window.DLC.state.report;
    if (!report || !report.player || !ui.pick) return;
    const token = ++ui.token;
    ui.loading = true;
    ui.error = null;
    ui.result = null;
    draw();
    try {
      const result = await getJson(`/api/compare?a=${report.player.account_id}&b=${encodeURIComponent(ui.pick)}`);
      if (token !== ui.token) return;
      ui.result = result;
    } catch (error) {
      if (token !== ui.token) return;
      ui.error = error;
    } finally {
      if (token === ui.token) ui.loading = false;
    }
    draw();
    const select = document.getElementById("pe-pick");
    if (select && document.activeElement === document.body) select.focus();
  }

  window.DLC.register("compare", {
    render(report) {
      if (ui.subject !== null && ui.subject !== report.player.account_id) { ui.result = null; ui.error = null; ui.pick = ""; }
      draw();
      loadSaved();
    },
  });
  const tab = document.getElementById("tab-people");
  if (tab) tab.addEventListener("click", loadSaved); // a player saved a moment ago should be in the list
})();
