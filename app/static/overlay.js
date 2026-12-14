/* Stream overlay: shows this sitting's record and the active goal, refreshed about once a minute.
   Options in the address: ?player=...  &goal=0 hides the goal  &scale=1.5 makes it bigger. */
(function () {
  "use strict";

  const params = new URLSearchParams(location.search);
  const player = (params.get("player") || "").trim();
  const key = (params.get("key") || "").trim(); // the public site's overlay address carries a key (OBS has no sign-in)
  const showGoal = params.get("goal") !== "0";
  const scale = Math.min(3, Math.max(0.5, parseFloat(params.get("scale")) || 1));
  const root = document.getElementById("overlay");
  const REFRESH_MS = 60000;
  const RETRY_MS = 30000;
  const RATE_LIMITED_MS = 120000;

  document.documentElement.style.fontSize = `${16 * scale}px`;

  let last = null;       // the last good payload, kept on screen if a refresh fails
  let offline = false;
  let lastScore = "";

  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") node.textContent = v;
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }

  const plural = (n, word) => `${n} ${n === 1 ? word : word === "loss" ? "losses" : `${word}s`}`;

  function sessionCard(s) {
    if (!s) {
      return el("section", { class: "card" },
        el("div", { class: "head" }, "This session", offline ? el("span", { class: "state", text: "Reconnecting" }) : null),
        el("p", { class: "empty" }, el("strong", { text: "No games yet" }), "Your record appears after your next game."));
    }
    const score = `${s.wins}-${s.losses}`;
    const bump = lastScore && lastScore !== score;
    lastScore = score;
    const streak = s.streak && s.streak.length >= 2
      ? el("span", { class: `streak ${s.streak.win ? "win" : "loss"}`, text: `${plural(s.streak.length, s.streak.win ? "win" : "loss")} in a row` })
      : null;
    const k = s.kda;
    return el("section", { class: "card" },
      el("div", { class: "head" }, `This session, ${plural(s.games, "game")}`, offline ? el("span", { class: "state", text: "Reconnecting" }) : null),
      el("div", { class: "record" },
        el("div", { class: `score${bump ? " bump" : ""}`, "aria-label": `${plural(s.wins, "win")}, ${plural(s.losses, "loss")}` },
          el("span", { class: "win", text: s.wins }), el("span", { class: "sep", text: "-" }), el("span", { class: "loss", text: s.losses })),
        streak),
      el("ul", { class: "dots", "aria-label": "Results, oldest first" },
        s.results.map((w) => el("li", { class: w ? "w" : "l", text: w ? "W" : "L", title: w ? "Win" : "Loss" }))),
      k ? el("p", { class: "kda" }, el("span", null, "Average K / D / A"), el("b", { text: `${k.kills} / ${k.deaths} / ${k.assists}` })) : null);
  }

  function goalCard(g) {
    if (!g) return null;
    const lead = g.lower_is_better ? "Cut your" : "Raise your";
    const pct = g.change_pct === null || g.change_pct === undefined ? null : Math.round(Math.abs(g.change_pct) * 100);
    const change = pct === null ? null
      : pct < 5 ? el("span", { class: "change", text: "About the same" })
      : el("span", { class: `change ${g.change_pct > 0 ? "good" : "bad"}`, text: `${pct}% ${g.change_pct > 0 ? "better" : "worse"}` });
    const bars = [];
    for (let i = 0; i < g.target_games; i++) bars.push(el("li", { class: i < g.games_done ? "on" : "" }));
    return el("section", { class: "card" },
      el("div", { class: "head" }, "Goal", g.done ? el("span", { class: "state", text: "Complete" }) : null),
      el("p", { class: "goal-name", text: `${lead} ${String(g.label || "").toLowerCase()}` }),
      el("ul", { class: "goal-bar", "aria-label": `${g.games_done} of ${g.target_games} games` }, bars),
      el("p", { class: "goal-line" },
        el("span", null, `${g.games_done} of ${g.target_games} games`),
        g.current_fmt ? el("span", null, "Average ", el("b", { text: g.current_fmt }), ` from ${g.baseline_fmt}`) : el("span", { text: `Started at ${g.baseline_fmt}` }),
        change));
  }

  function draw() {
    root.replaceChildren();
    if (!player) {
      root.append(el("section", { class: "card" }, el("div", { class: "head", text: "Lodestar overlay" }),
        el("p", { class: "empty" }, "Add your player to the address, like ", el("b", { text: "/overlay?player=12345" }), ".")));
      return;
    }
    if (!last) {
      if (offline) {
        root.append(el("section", { class: "card" }, el("div", { class: "head", text: "Lodestar overlay" }),
          el("p", { class: "empty" }, "Can't load your games right now. Trying again soon.")));
      }
      return;
    }
    root.append(sessionCard(last.session));
    const goal = showGoal ? goalCard(last.goal) : null;
    if (goal) root.append(goal);
  }

  async function refresh() {
    let wait = REFRESH_MS;
    try {
      const res = await fetch(`/api/overlay?player=${encodeURIComponent(player)}${key ? `&key=${encodeURIComponent(key)}` : ""}`, { headers: { Accept: "application/json" } });
      if (!res.ok) {
        offline = true;
        wait = res.status === 429 ? RATE_LIMITED_MS : RETRY_MS;
        if (res.status === 400 || res.status === 403 || res.status === 404) {
          let detail = "";
          try { detail = (await res.json()).detail || ""; } catch (_) { /* keep the generic message */ }
          if (!last) {
            root.replaceChildren(el("section", { class: "card" }, el("div", { class: "head", text: "Lodestar overlay" }),
              el("p", { class: "empty", text: detail || "That player can't be shown." })));
            setTimeout(refresh, 5 * REFRESH_MS);
            return;
          }
        }
      } else {
        last = await res.json();
        offline = false;
      }
    } catch (_) {
      offline = true;
      wait = RETRY_MS;
    }
    draw();
    setTimeout(refresh, wait);
  }

  draw();
  if (player) refresh();
})();
