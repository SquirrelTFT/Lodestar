/* Insights tab: win conditions and tilt, from the games saved for this player. */
(() => {
  "use strict";
  const { $, el, icon, pct, animateIn } = window.DLC;

  const ICON = {
    deaths: "skull", fights: "swords", length: "clock",
    after_loss: "pulse", streak: "alert", fatigue: "clock", time_of_day: "calendar",
  };
  const EVIDENCE = {
    strong: { bars: 3, text: "Strong evidence" },
    moderate: { bars: 2, text: "Some evidence" },
  };

  const bars = (level) => el("span", { class: "bars", role: "img", "aria-label": EVIDENCE[level].text, title: EVIDENCE[level].text },
    [1, 2, 3].map((n) => el("i", { class: n <= EVIDENCE[level].bars ? "on" : "" })));

  /** One group of games and its win rate: a label, a bar from 0 to 100%, and the number. */
  function winBar(group, best) {
    return el("div", { class: `wbar${best ? " best" : ""}` },
      el("div", { class: "wbar-who" }, el("span", { class: "wbar-label", text: group.label }), el("small", { text: `${group.games} games` })),
      el("span", { class: "wbar-track", "aria-hidden": "true" },
        el("span", { class: "gw", dataset: { w: `${(group.win_rate * 100).toFixed(1)}%` } }),
        el("i", { class: "wbar-mid" })),
      el("b", { class: "wbar-value", text: pct(group.win_rate) }));
  }

  function card(item, wide) {
    const groups = item.bars || [item.a, item.b];
    const top = Math.max(...groups.map((g) => g.win_rate));
    const points = Math.round(item.gap * 100);
    return el("article", { class: `tile insight${wide ? " wide" : ""}`, "aria-label": item.headline },
      el("div", { class: "ins-head" },
        el("span", { class: "ic-chip" }, icon(ICON[item.key] || "pulse")),
        el("h3", { text: item.headline })),
      el("div", { class: "wbars", role: "group", "aria-label": "Win rate in each group of games" },
        groups.map((g) => winBar(g, g.win_rate === top))),
      el("div", { class: "ins-foot" },
        el("span", { class: "chip gold-chip", title: "Difference in win rate between the best and worst group" }, `${points} points apart`),
        item.evidence ? el("span", { class: "ev" }, bars(item.evidence), EVIDENCE[item.evidence].text) : null),
      item.advice ? el("p", { class: "ins-advice" }, icon("bulb"), item.advice) : null);
  }

  function sittingTile(sitting) {
    const word = (n, one, many) => `${n} ${n === 1 ? one : many}`;
    const run = sitting.streak.length >= 2
      ? el("span", { class: `chip ${sitting.streak.win ? "good" : "bad"}` }, `${sitting.streak.length} ${sitting.streak.win ? "wins" : "losses"} in a row`)
      : null;
    return el("section", { class: `tile sitting${sitting.warning ? " warn" : ""}`, "aria-labelledby": "t-sitting" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-sitting" }, icon("pulse"), "This sitting"),
        el("span", { class: "tile-aside" }, `${word(sitting.games, "game", "games")} over ${sitting.minutes} min`)),
      el("div", { class: "sitting-body" },
        el("div", { class: "sdots", role: "img", "aria-label": `Results, oldest first: ${sitting.results.map((r) => (r ? "win" : "loss")).join(", ")}` },
          sitting.results.map((win) => el("span", { class: `sdot ${win ? "win" : "loss"}` }, win ? "W" : "L"))),
        el("div", { class: "sitting-sum" },
          el("span", null, el("b", { class: "w", text: sitting.wins }), sitting.wins === 1 ? " win" : " wins"),
          el("span", null, el("b", { class: "l", text: sitting.losses }), sitting.losses === 1 ? " loss" : " losses"),
          run)),
      sitting.warning
        ? el("p", { class: "callout", role: "status" }, icon("alert"), sitting.warning,
            el("span", null, " Consider a short break or a hero you know well."))
        : null);
  }

  function section(id, iconName, title, items, quiet) {
    return el("section", { class: "ins-section", "aria-labelledby": id },
      el("div", { class: "tile-title" }, el("h2", { id }, icon(iconName), title),
        items.length ? el("span", { class: "tile-aside", text: `${items.length} ${items.length === 1 ? "pattern" : "patterns"}` }) : null),
      // with an odd number of cards the first runs the full width, so the rows below it stay in pairs
      items.length ? el("div", { class: "ins-grid" }, items.map((item, i) => card(item, i === 0 && items.length % 2 === 1))) : el("p", { class: "quiet" }, icon("check"), quiet));
  }

  function draw(report) {
    const data = report.insights;
    const panel = $("#panel-insights");
    if (!data || !data.enough) {
      const have = data ? data.games : 0;
      panel.replaceChildren(el("div", { class: "state" },
        el("span", { class: "ic-chip" }, icon("bulb")),
        el("h2", null, "Not enough games yet"),
        el("p", null, `Patterns need at least ${data ? data.needed : 20} games to be believable. You have ${have} so far. Every analysis saves the games it finds, so this fills up as you play.`)));
      return;
    }
    const found = data.win_conditions.length + data.tilt.length;
    panel.replaceChildren(el("div", { class: "grid" },
      data.sitting ? sittingTile(data.sitting) : null,
      el("div", { class: "ins-intro" },
        el("p", { text: `Based on ${data.games} games across ${data.sittings} sittings, ${pct(data.win_rate)} won. ${found ? `${found} ${found === 1 ? "pattern" : "patterns"} stand out.` : "Nothing stands out yet."}` }),
        el("small", { text: "Each bar is the win rate in that situation. The tick marks 50%." })),
      section("t-win", "trophy", "What your wins have in common", data.win_conditions,
        "Your win rate does not clearly depend on deaths, fight involvement or match length. Keep playing; more games bring out weaker patterns."),
      section("t-tilt", "pulse", "Tilt and timing", data.tilt,
        "Nothing shows that losing streaks, long sittings or the time of day change how you play."),
      el("details", { class: "notes ins-notes" },
        el("summary", null, icon("info"), el("span", null, "How these are worked out")),
        el("ul", null, data.notes.map((n) => el("li", { text: n }))))));
    animateIn("#panel-insights");
  }

  window.DLC.register("insights", { render: draw });
})();
