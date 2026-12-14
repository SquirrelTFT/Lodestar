/* Lodestar front end.
   Every element is built with textContent / setAttribute, never innerHTML, so nothing that
   comes back from the API can inject markup. */
(() => {
  "use strict";

  const BRAND_NAME = "Lodestar";
  const SVG_NS = "http://www.w3.org/2000/svg";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  /* ------------------------------------------------------------------ tiny DOM helpers */

  function append(node, kids) {
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
  }

  function setAttrs(node, attrs) {
    if (!attrs) return;
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.setAttribute("class", value);
      else if (key === "text") node.textContent = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
  }

  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    setAttrs(node, attrs);
    append(node, kids);
    return node;
  }

  function svg(tag, attrs, ...kids) {
    const node = document.createElementNS(SVG_NS, tag);
    setAttrs(node, attrs);
    append(node, kids);
    return node;
  }

  function icon(name, extra) {
    const node = svg("svg", { class: extra ? `icon ${extra}` : "icon", "aria-hidden": "true", focusable: "false" });
    node.append(svg("use", { href: `#i-${name}` }));
    return node;
  }

  const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));
  const isWebUrl = (value) => typeof value === "string" && /^https?:\/\//i.test(value);

  function hash(text) {
    let h = 5381;
    for (const ch of String(text)) h = ((h << 5) + h + ch.codePointAt(0)) | 0;
    return Math.abs(h);
  }

  /* ------------------------------------------------------------------ constants */

  const METRIC_ICON = {
    deaths: "skull", net_worth: "gem", last_hits: "helm", accuracy: "crosshair",
    kills: "swords", assists: "users", denies: "shield", pick: "users",
  };
  const TYPE_INFO = {
    assassin: { label: "Assassin", icon: "swords" },
    brawler: { label: "Brawler", icon: "shield" },
    marksman: { label: "Marksman", icon: "crosshair" },
    mystic: { label: "Mystic", icon: "star" },
  };
  const METRIC_ORDER = ["deaths", "net_worth", "last_hits", "accuracy", "kills", "assists", "denies"];
  const TRACKABLE = new Set(["deaths", "net_worth", "last_hits", "kills", "assists", "denies"]);
  const EVIDENCE_BARS = { strong: 3, moderate: 2, weak: 1 };
  const EVIDENCE_TEXT = { strong: "Strong evidence", moderate: "Some evidence", weak: "Weak evidence, could be luck" };

  const DEFAULT_FILTERS = { games: "100", days: "30", min_minutes: "25", max_minutes: "45", tier: "" };
  const STORE = { player: "dlc.player", filters: "dlc.filters" };

  const state = {
    player: "",
    compare: "current",
    filters: { ...DEFAULT_FILTERS },
    tab: "overview",
    report: null,
    request: 0,
    controller: null,
    heroes: null,
    heroQuery: "",
    heroType: "",
    heroId: null,
    heroRequest: 0,
    heroBracket: null,
  };

  /* ------------------------------------------------------------------ storage (best effort) */

  function load(key) {
    try { return JSON.parse(localStorage.getItem(key) || "null"); } catch { return null; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode: fine */ }
  }

  /* ------------------------------------------------------------------ formatting */

  const pct = (fraction, digits = 0) => `${(fraction * 100).toFixed(digits)}%`;

  function timeAgo(unix) {
    if (!unix) return "";
    const seconds = Math.max(0, Date.now() / 1000 - unix);
    if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))}m ago`;
    if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`;
    if (seconds < 86400 * 30) return `${Math.round(seconds / 86400)}d ago`;
    return new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  /* ------------------------------------------------------------------ small components */

  /** Round hero or avatar image with a lettered fallback if the image is missing or fails. */
  function portrait(src, name, seed, cls) {
    const letter = Array.from((name || "?").trim())[0] || "?";
    const node = el("div", {
      class: cls ? `portrait ${cls}` : "portrait",
      style: `--seed: hsl(${hash(seed) % 360} 34% 26%)`,
      "aria-hidden": "true",
    }, letter.toUpperCase());
    if (isWebUrl(src)) {
      const img = el("img", { src, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove(), { once: true });
      node.append(img);
    }
    return node;
  }

  function rankBadge(src, label) {
    const fallback = () => el("span", { class: "rank-fallback", title: label || "Rank" }, icon("trophy"));
    if (!isWebUrl(src)) return label ? fallback() : null;
    const img = el("img", { class: "avatar-rank", src, alt: label || "Rank", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
    img.addEventListener("error", () => img.replaceWith(fallback()), { once: true });
    return img;
  }

  function deltaChip(metric) {
    if (metric.status === "par") {
      return el("span", { class: "chip neutral", title: "About the same as typical" }, "On par");
    }
    const better = metric.delta_pct > 0;
    const amount = Math.round(Math.abs(metric.delta_pct) * 100);
    const cls = better ? "good" : metric.status === "major" ? "bad major" : "bad";
    return el("span", { class: `chip ${cls}`, title: `${amount}% ${better ? "better" : "worse"} than typical` },
      icon(better ? "up" : "down"), `${amount}%`,
      el("span", { class: "sr-only" }, better ? " better than typical" : " worse than typical"));
  }

  /** Direction against the average hero. No good or bad: a tank is supposed to die less. */
  function directionChip(diff) {
    const amount = Math.round(Math.abs(diff) * 100);
    if (amount === 0) return el("span", { class: "chip neutral", title: "About the same as the average hero" }, "Average");
    const up = diff > 0;
    return el("span", { class: "chip neutral dir", title: `${amount}% ${up ? "above" : "below"} the average hero` },
      icon(up ? "up" : "down"), `${amount}%`, el("span", { class: "sr-only" }, up ? " above average" : " below average"));
  }

  function metricChipTone(metric) {
    if (metric.status === "major" || metric.status === "gap") return "bad";
    if (metric.status === "strength") return "good";
    return "";
  }

  function iconChip(metric) {
    return el("span", { class: `ic-chip ${metricChipTone(metric)}`.trim() }, icon(METRIC_ICON[metric.key] || "pulse"));
  }

  /** You-versus-typical rail. Sapphire tick is typical; amber dot is you. Right of the tick means better. */
  function rail(delta, small) {
    const p = clamp(0.5 + delta * 0.9, 0.06, 0.94);
    const side = p >= 0.5 ? "pos" : "neg";
    const word = delta > 0.005 ? "better" : delta < -0.005 ? "worse" : "level with";
    return el("div", { class: small ? "rail sm" : "rail", role: "img", "aria-label": `${Math.round(Math.abs(delta) * 100)}% ${word} typical` },
      el("span", { class: `rail-fill ${side}`, dataset: { scale: (Math.abs(p - 0.5) / 0.5).toFixed(3) } }),
      el("span", { class: "rail-mid" }),
      el("span", { class: "rail-dot", dataset: { left: `${(p * 100).toFixed(1)}%` } }));
  }

  function evidenceBars(metric) {
    if (metric.status === "par") return null;
    const on = EVIDENCE_BARS[metric.evidence] || 1;
    const source = metric.source === "lifetime average" ? "lifetime average" : `${metric.n} games`;
    const text = `${EVIDENCE_TEXT[metric.evidence] || "Evidence"} (${source})`;
    return el("span", { class: "bars", role: "img", "aria-label": text, title: text },
      [1, 2, 3].map((n) => el("i", { class: n <= on ? "on" : "" })));
  }

  /** 270 degree ring. Amber arc is you, sapphire notch is typical. */
  function gauge({ frac, typicalFrac, number, sub, label }) {
    const r = 64;
    const angle = ((135 + clamp(typicalFrac, 0, 1) * 270) * Math.PI) / 180;
    const point = (radius) => [80 + radius * Math.cos(angle), 80 + radius * Math.sin(angle)];
    const [x1, y1] = point(r - 10);
    const [x2, y2] = point(r + 10);
    return el("div", { class: "gauge", role: "img", "aria-label": label },
      svg("svg", { viewBox: "0 0 160 160", "aria-hidden": "true" },
        svg("circle", { class: "g-track", cx: 80, cy: 80, r, pathLength: 100 }),
        svg("circle", { class: "g-fill", cx: 80, cy: 80, r, pathLength: 100, dataset: { offset: (75 * (1 - clamp(frac, 0.012, 1))).toFixed(2) } }),
        svg("line", { class: "g-notch", x1: x1.toFixed(2), y1: y1.toFixed(2), x2: x2.toFixed(2), y2: y2.toFixed(2) })),
      el("div", { class: "gauge-center" },
        el("span", { class: "gauge-num" }, number),
        el("span", { class: "gauge-sub" }, el("i", { class: "dot-typical" }), sub)));
  }

  /* ------------------------------------------------------------------ views: profile */

  function profileRow(iconName, label, ...value) {
    return el("div", { class: "prow" }, icon(iconName), el("span", { class: "prow-label" }, label), el("span", { class: "prow-value" }, value));
  }

  function renderProfile(report) {
    const { player, compare, window: win } = report;
    const name = player.name || `Player ${player.account_id}`;
    const box = $("#profile");
    box.classList.remove("loading");

    const bracketImage = isWebUrl(compare.bracket_image)
      ? el("img", { src: compare.bracket_image, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (event) => event.target.remove() })
      : null;

    box.replaceChildren(
      el("div", { class: "profile-head" },
        el("div", { class: "avatar-wrap" }, portrait(player.avatar, name, player.account_id, "avatar"), rankBadge(player.rank_image, player.rank)),
        el("div", null,
          el("h1", { class: "profile-name", text: name }),
          el("div", { class: "profile-sub" },
            player.rank
              ? el("span", { class: "rank-text" }, icon("trophy"), player.rank)
              : el("span", null, "Rank unknown"),
            player.country ? el("span", { class: "tag", title: "Country" }, player.country) : null,
            isWebUrl(player.profile_url)
              ? el("a", { href: player.profile_url, target: "_blank", rel: "noopener noreferrer", "aria-label": "Open Steam profile in a new tab" }, icon("link"), "Steam")
              : null))),
      el("div", { class: "profile-rows" },
        profileRow("list", "Games analysed", String(win.games_used)),
        profileRow("clock", "Match length", `${win.min_minutes} to ${win.max_minutes} min`),
        profileRow("target", "Compared with", el("i", { class: "dot-typical" }), bracketImage, compare.bracket),
        profileRow("calendar", "Baseline window", `${win.baseline_days} days`)));
    box.hidden = false;
    document.title = `${name} - ${BRAND_NAME}`;
  }

  /* ------------------------------------------------------------------ views: overview */

  function recentTile(report) {
    const games = (report.recent || []).slice(0, 12);
    const wins = games.filter((g) => g.win).length;
    return el("section", { class: "tile", "aria-labelledby": "t-recent" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-recent" }, icon("pulse"), "Recent games"),
        el("span", { class: "tile-aside" },
          el("span", null, el("b", { class: "w", text: wins }), " wins"),
          el("span", null, el("b", { class: "l", text: games.length - wins }), " losses"))),
      el("div", { class: "recent", role: "list" },
        games.map((g) => el("div", {
          class: `rg ${g.win ? "win" : "loss"}`, role: "listitem",
          title: `${g.name}, ${g.win ? "win" : "loss"}, ${g.kills}/${g.deaths}/${g.assists}`,
          "aria-label": `${g.name}, ${g.win ? "win" : "loss"}, ${g.kills} kills, ${g.deaths} deaths, ${g.assists} assists`,
        },
        el("div", { class: "rg-img" }, portrait(g.icon, g.name, g.hero_id), el("span", { class: "rg-badge", "aria-hidden": "true" }, g.win ? "W" : "L")),
        el("span", { class: "rg-kda" }, `${g.kills}/${g.deaths}/${g.assists}`)))));
  }

  function gaugeTile({ id, title, iconName, frac, typicalFrac, number, sub, label, foot, footTitle }) {
    return el("section", { class: "tile gauge-tile", "aria-labelledby": id },
      el("div", { class: "tile-title" }, el("h2", { id }, icon(iconName), title)),
      gauge({ frac, typicalFrac, number, sub, label }),
      el("div", { class: "gauge-foot", title: footTitle }, foot));
  }

  function winTile(report) {
    const { overview } = report;
    const losses = overview.games - overview.wins;
    return gaugeTile({
      id: "t-win", title: "Win rate", iconName: "trophy",
      frac: overview.win_rate, typicalFrac: overview.expected_win_rate,
      number: pct(overview.win_rate), sub: `${pct(overview.expected_win_rate)} typical`,
      label: `Win rate ${pct(overview.win_rate)}. Typical for these heroes at this rank: ${pct(overview.expected_win_rate)}.`,
      foot: [
        el("span", null, el("b", { class: "w", text: overview.wins }), "W"),
        el("span", null, el("b", { class: "l", text: losses }), "L"),
      ],
    });
  }

  function kdaTile(report, byKey) {
    const { overview } = report;
    const scale = Math.max(overview.expected_kda * 2, overview.kda * 1.12, 2);
    const avg = ["kills", "deaths", "assists"].map((key) => (byKey[key] ? byKey[key].you.toFixed(1) : "-"));
    return gaugeTile({
      id: "t-kda", title: "KDA", iconName: "swords",
      frac: overview.kda / scale, typicalFrac: overview.expected_kda / scale,
      number: overview.kda.toFixed(2), sub: `${overview.expected_kda.toFixed(2)} typical`,
      label: `KDA ${overview.kda.toFixed(2)}. Typical for these heroes at this rank: ${overview.expected_kda.toFixed(2)}.`,
      footTitle: "Average kills, deaths and assists per game",
      foot: [
        el("span", null, el("b", { text: avg[0] }), "K"),
        el("span", null, el("b", { class: "l", text: avg[1] }), "D"),
        el("span", null, el("b", { text: avg[2] }), "A"),
      ],
    });
  }

  function priorityRow(metric, index) {
    return el("details", { class: "prio", open: index === 0 },
      el("summary", null,
        el("span", { class: "rank-no", "aria-label": `Priority ${index + 1}` }, String(index + 1)),
        iconChip(metric),
        el("span", { class: "prio-name", text: metric.label }),
        rail(metric.delta_pct, true),
        deltaChip(metric),
        icon("chevron", "chev")),
      el("div", { class: "prio-body" },
        el("p", { text: metric.tip }),
        el("p", { class: "prio-facts" },
          el("span", null, el("i"), `You ${metric.you_fmt}`),
          el("span", null, el("i", { class: "t" }), `Typical ${metric.expected_fmt}`),
          el("span", null, icon("info"), EVIDENCE_TEXT[metric.evidence] || "")),
        TRACKABLE.has(metric.key)
          ? el("button", {
              class: "btn btn-ghost btn-sm", type: "button",
              onclick: () => DLC.features.progress && DLC.features.progress.start(metric.key),
            }, icon("flag"), "Make this my goal")
          : null));
  }

  function priorityTile(report) {
    const focus = report.focus || [];
    const strengths = report.strengths || [];
    return el("section", { class: "tile prio-tile", "aria-labelledby": "t-prio" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-prio" }, icon("target"), "Work on this")),
      focus.length
        ? focus.map(priorityRow)
        : el("div", { class: "empty" },
            el("span", { class: "ic-chip good" }, icon("trophy")),
            el("strong", null, "No clear gaps"),
            el("p", null, "You match or beat players at this rank on every measure we track. Try One rank up to see what the next bracket does differently.")),
      strengths.length
        ? el("div", { class: "strengths" },
            icon("star"),
            strengths.map((m) => el("span", { class: "chip good metric-chip", title: `${Math.round(m.delta_pct * 100)}% better than typical` },
              icon(METRIC_ICON[m.key] || "star"), m.label, ` +${Math.round(m.delta_pct * 100)}%`)))
        : null);
  }

  /** One stat tile. With `neutral`, it compares against the average hero and never says good or bad. */
  function metricTile(metric, neutral) {
    const position = neutral ? metric.diff_pct : metric.delta_pct;
    return el("article", { class: "tile metric", "aria-label": `${metric.label}: ${metric.you_fmt}, typical ${metric.expected_fmt}` },
      el("div", { class: "metric-head" },
        neutral ? el("span", { class: "ic-chip" }, icon(METRIC_ICON[metric.key] || "pulse")) : iconChip(metric),
        el("h3", { text: metric.label }),
        evidenceBars(neutral ? { ...metric, status: "gap" } : metric)),
      el("div", { class: "metric-value" },
        el("span", { class: "num", text: metric.you_fmt }),
        el("span", { class: "vs" }, "vs ", el("b", { text: metric.expected_fmt }))),
      rail(position, false),
      el("div", { class: "metric-foot" },
        neutral ? directionChip(metric.diff_pct) : deltaChip(metric),
        metric.source === "lifetime average"
          ? el("span", { class: "src", title: "Lifetime average on these heroes, not just recent games" }, icon("clock"), el("span", { class: "sr-only" }, "Lifetime average"))
          : null));
  }

  /* One quiet line under the tiles: what the gold dot, the blue tick and the direction of the bar mean. */
  function legendTile(words) {
    const w = words || { ends: ["Worse", "Better"], you: "You", typical: "Typical at this rank on the same heroes" };
    return el("aside", { class: "legend-line", "aria-label": "How to read the bars" },
      el("span", null, el("i"), w.you),
      el("span", null, el("i", { class: "t" }), w.typical),
      el("span", { class: "legend-dir", text: `Further right is ${w.ends[1].toLowerCase()}` }));
  }

  function renderOverview(report) {
    const byKey = Object.fromEntries(report.metrics.map((m) => [m.key, m]));
    const tiles = METRIC_ORDER.filter((key) => byKey[key]).map((key) => metricTile(byKey[key]));
    $("#panel-overview").replaceChildren(
      el("div", { class: "grid" },
        recentTile(report),
        el("div", { class: "row-a" }, winTile(report), kdaTile(report, byKey), priorityTile(report)),
        el("div", { class: "metrics" }, tiles, legendTile())));
  }

  /* ------------------------------------------------------------------ views: heroes and matches */

  function heroChip(kind, entry) {
    if (!entry || Math.abs(entry.delta_pct) < 0.05) return null;
    const key = entry.key;
    const bad = entry.delta_pct < 0;
    const amount = Math.round(Math.abs(entry.delta_pct) * 100);
    return el("span", {
      class: `chip metric-chip ${bad ? "bad" : "good"}`,
      title: `${kind === "worst" ? "Weakest" : "Strongest"}: ${entry.label}, ${amount}% ${bad ? "worse" : "better"} than typical`,
    }, icon(METRIC_ICON[key] || "pulse"), entry.label, icon(bad ? "down" : "up"), `${amount}%`);
  }

  function heroCard(hero) {
    const typical = hero.baseline_win_rate;
    const delta = typical > 0 ? (hero.win_rate - typical) / typical : 0;
    return el("a", { class: "tile hero-card", href: `#/heroes/${hero.hero_id}`, "aria-label": `${hero.name}: open hero page` },
      el("div", { class: "hero-top" },
        portrait(hero.icon, hero.name, hero.hero_id),
        el("div", null,
          el("h3", { class: "hero-name", text: hero.name }),
          el("span", { class: "hero-games" }, icon("pulse"), `${hero.games} games`)),
        el("div", { class: "hero-wr", title: "Win rate with this hero" },
          el("span", { class: "num", text: pct(hero.win_rate) }),
          el("span", { class: "vs" }, el("b", { text: pct(typical) }), " typical"))),
      rail(delta, false),
      el("div", { class: "hero-chips" }, heroChip("worst", hero.worst), heroChip("best", hero.best)));
  }

  function renderHeroes(report) {
    const heroes = report.heroes || [];
    $("#panel-heroes").replaceChildren(
      heroes.length
        ? el("div", { class: "heroes" }, heroes.map(heroCard))
        : el("div", { class: "state" },
            el("span", { class: "ic-chip" }, icon("hero")),
            el("h2", null, "No hero has enough games yet"),
            el("p", null, "Play at least 5 analysed games on a hero and it shows up here with its own win rate and weak spot.")));
  }

  function matchRow(game) {
    const name = game.name;
    const account = state.report && state.report.player && state.report.player.account_id;
    return el("a", {
      class: "match", href: `#/match/${game.match_id}${account ? `/${account}` : ""}`,
      "aria-label": `${name}, ${game.win ? "win" : "loss"}, ${game.kills}/${game.deaths}/${game.assists}. Open match details`,
    },
      portrait(game.icon, name, game.hero_id),
      el("span", { class: "match-hero" }, name,
        game.ranked ? el("span", { class: "match-meta ranked", title: "Ranked match", style: "margin-left:8px" }, icon("star"), el("span", { class: "sr-only" }, "Ranked")) : null),
      el("span", { class: `wl ${game.win ? "win" : "loss"}` }, game.win ? "Win" : "Loss"),
      el("span", { class: "kda", "aria-label": `${game.kills} kills, ${game.deaths} deaths, ${game.assists} assists` },
        el("span", null, game.kills), el("s", null, "/"), el("span", { class: "d" }, game.deaths), el("s", null, "/"), el("span", null, game.assists)),
      el("span", { class: "when" },
        el("span", { class: "match-meta" }, icon("clock"), `${game.minutes} min`),
        el("span", { class: "match-meta" }, timeAgo(game.start_time))),
      el("span", { class: "match-go", "aria-hidden": "true" }, icon("chevron")));
  }

  function dayLabel(unix) {
    if (!unix) return "Earlier";
    const when = new Date(unix * 1000);
    const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const days = Math.round((midnight(new Date()) - midnight(when)) / 86400000);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    return when.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
  }

  /* Matches grouped by the day they were played, each day with its own tally. */
  function renderMatches(report) {
    const groups = [];
    for (const game of report.recent || []) {
      const label = dayLabel(game.start_time);
      let group = groups[groups.length - 1];
      if (!group || group.label !== label) groups.push((group = { label, games: [] }));
      group.games.push(game);
    }
    const tally = (games) => {
      const wins = games.filter((g) => g.win).length;
      const losses = games.length - wins;
      return el("span", { class: "match-day-tally" },
        wins ? el("b", { class: "w", text: `${wins} ${wins === 1 ? "win" : "wins"}` }) : null,
        losses ? el("b", { class: "l", text: `${losses} ${losses === 1 ? "loss" : "losses"}` }) : null);
    };
    $("#panel-matches").replaceChildren(
      el("section", { class: "tile matches", "aria-label": "Recent matches" },
        groups.map((group) => el("div", { class: "match-group" },
          el("h3", { class: "match-day" }, el("span", { text: group.label }), tally(group.games)),
          group.games.map(matchRow)))));
  }

  function renderNotes(report) {
    const list = $("#notes-list");
    list.replaceChildren(...(report.notes || []).map((note) => el("li", { text: note })));
    $("#notes").hidden = false;
  }

  /* ------------------------------------------------------------------ states: loading and errors */

  const skel = (height, extra) => el("div", { class: `skel ${extra || ""}`.trim(), style: `height:${height}px` });

  /* Grey placeholder blocks in the shape of the page that is loading, so nothing jumps when the data arrives.
     DLC.skeleton("analyse" | "hero" | "match") returns a ready-made element for any page to show while it waits. */
  function skeleton(kind) {
    const rows = {
      analyse: () => [skel(130), el("div", { class: "row-a" }, skel(270), skel(270), skel(270)),
        el("div", { class: "metrics" }, Array.from({ length: 8 }, () => skel(170)))],
      hero: () => [skel(190), el("div", { class: "row-a" }, skel(270), skel(270), skel(270)), skel(240)],
      match: () => [skel(150), skel(300), el("div", { class: "pair-a" }, skel(240), skel(240)), skel(220), skel(360)],
    };
    return el("div", { class: "grid", "aria-hidden": "true" }, (rows[kind] || rows.analyse)());
  }

  function showSkeleton() {
    const box = $("#state");
    box.className = "";
    box.replaceChildren(skeleton("analyse"));
    $("#view").setAttribute("aria-busy", "true");
    showView("state");
    if (!state.report) {
      $("#profile").classList.add("loading");
      $("#profile").replaceChildren(skel(380, "skel-profile"));
      $("#profile").hidden = false;
    }
  }

  function errorCopy(error) {
    const text = error.message || "";
    switch (error.status) {
      case 400: return { title: "That player ID didn't work", fix: null };
      case 403: return { title: "This profile is private", fix: null };
      case 404: return { title: "No data for this player yet", fix: null };
      case 422:
        return /rank/i.test(text) && /choose|tier/i.test(text)
          ? { title: "Pick a rank to compare against", fix: "rank" }
          : { title: "Not enough games to analyse", fix: "filters" };
      case 429: return { title: "Slow down for a moment", fix: null };
      case 0: return { title: "Can't reach the app", fix: null };
      default: return { title: "The Deadlock API isn't responding", fix: null };
    }
  }

  function showError(error) {
    const { title, fix } = errorCopy(error);
    const box = $("#state");
    box.className = "state";
    box.replaceChildren(
      el("span", { class: "ic-chip bad" }, icon("alert")),
      el("h2", { text: title }),
      el("p", { text: error.message }),
      el("div", { class: "state-actions" },
        fix === "rank" ? el("button", { class: "btn btn-primary", type: "button", "data-opens-filters": "", onclick: () => openFilters(true) }, icon("sliders"), "Choose a rank") : null,
        fix === "filters" ? el("button", { class: "btn btn-primary", type: "button", "data-opens-filters": "", onclick: () => openFilters(false) }, icon("sliders"), "Adjust filters") : null,
        el("button", { class: fix ? "btn btn-ghost" : "btn btn-primary", type: "button", onclick: () => analyze() }, icon("refresh"), "Try again")));
    $("#view").removeAttribute("aria-busy");
    $("#notes").hidden = true;
    if (!state.report) $("#profile").hidden = true;
    $("#shell").classList.toggle("solo", !state.report);
    showView("state");
  }

  function showView(kind) {
    const inState = kind === "state";
    $("#state").hidden = !inState;
    for (const tab of $$(".tab").map((t) => t.dataset.tab)) {
      $(`#panel-${tab}`).hidden = inState || tab !== state.tab;
    }
  }

  /* ------------------------------------------------------------------ motion: one fill-in after render */

  function animateIn(selector) {
    const root = $(selector || "#view");
    requestAnimationFrame(() => requestAnimationFrame(() => {
      $$(".g-fill", root).forEach((node, i) => {
        node.style.transitionDelay = `${i * 90}ms`;
        node.style.strokeDashoffset = node.dataset.offset;
      });
      $$(".gw", root).forEach((bar, i) => {
        bar.style.transitionDelay = `${120 + i * 60}ms`;
        bar.style.width = bar.dataset.w || "0%";
      });
      $$(".rail", root).forEach((rl, i) => {
        const delay = `${160 + i * 55}ms`;
        const dot = $(".rail-dot", rl);
        const fill = $(".rail-fill", rl);
        if (dot && dot.dataset.left) { dot.style.transitionDelay = delay; dot.style.left = dot.dataset.left; }
        if (fill && fill.dataset.scale) { fill.style.transitionDelay = delay; fill.style.transform = `scaleX(${fill.dataset.scale})`; }
      });
    }));
  }

  /* ------------------------------------------------------------------ data */

  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  function detailText(body, status) {
    const detail = body && body.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => d && d.msg).filter(Boolean).join(". ") || "Some filter values are out of range.";
    return status >= 500 ? "The Deadlock API returned an error. Try again in a moment." : "Something went wrong.";
  }

  function buildQuery() {
    const f = state.filters;
    const query = new URLSearchParams({
      player: state.player, compare: state.compare,
      matches: f.games, days: f.days, min_minutes: f.min_minutes, max_minutes: f.max_minutes,
      tz: String(-new Date().getTimezoneOffset()),
    });
    if (f.tier) query.set("tier", f.tier);
    return query;
  }

  function setBusy(busy) {
    const button = $("#search .btn");
    button.disabled = busy;
    $$(".seg-btn[data-compare]").forEach((b) => { b.disabled = busy; });
  }

  async function analyze() {
    const player = state.player.trim();
    if (!player) return;

    const id = ++state.request;
    if (state.controller) state.controller.abort();
    state.controller = new AbortController();

    $("#landing").hidden = true;
    $("#shell").hidden = false;
    $("#shell").classList.remove("solo");
    setBusy(true);
    showSkeleton();

    try {
      let response;
      try {
        response = await fetch(`/api/analyze?${buildQuery()}`, { signal: state.controller.signal });
      } catch (networkError) {
        if (networkError.name === "AbortError") return;
        throw new ApiError(0, "The page can't talk to the Lodestar server. Check that it is still running in your terminal.");
      }
      let body = null;
      try { body = await response.json(); } catch { /* not JSON */ }
      if (id !== state.request) return;
      if (!response.ok) throw new ApiError(response.status, detailText(body, response.status));

      state.report = body;
      render(body);
      save(STORE.player, player);
      try { history.replaceState(null, "", `?player=${encodeURIComponent(player)}${location.hash}`); } catch { /* ignore */ }
    } catch (error) {
      if (id !== state.request) return;
      showError(error instanceof ApiError ? error : new ApiError(500, "Unexpected error. Try again."));
    } finally {
      if (id === state.request) setBusy(false);
    }
  }

  function render(report) {
    state.report = report;
    renderProfile(report);
    renderOverview(report);
    renderHeroes(report);
    renderMatches(report);
    renderNotes(report);
    renderFeatures(report);
    $("#state").replaceChildren();
    $("#view").removeAttribute("aria-busy");
    $("#shell").classList.remove("solo");
    showView("report");
    animateIn();
    // A hero page opened before the analysis finished was drawn without the player's rank and record.
    if (state.heroId && !$("#page-hero").hidden) loadHero(state.heroId);
  }

  /* ------------------------------------------------------------------ feature modules
     Each file in static/features registers itself here. One that throws must not take the others down. */

  function renderFeatures(report) {
    for (const [name, feature] of Object.entries(DLC.features)) {
      if (!feature.render) continue;
      try { feature.render(report); } catch (error) { console.error(`feature "${name}" failed to render`, error); }
    }
  }

  /* ------------------------------------------------------------------ pages and routing */

  async function getJson(url, options) {
    let response;
    try {
      response = await fetch(url, options);
    } catch {
      throw new ApiError(0, "The page can't talk to the Lodestar server. Check that it is still running in your terminal.");
    }
    let body = null;
    try { body = await response.json(); } catch { /* not JSON */ }
    if (!response.ok) throw new ApiError(response.status, detailText(body, response.status));
    return body;
  }

  function errorBlock(error, retry, withBackLink) {
    const titles = { 0: "Can't reach the app", 404: "Not found", 429: "Slow down for a moment" };
    return el("div", { class: "state" },
      el("span", { class: "ic-chip bad" }, icon("alert")),
      el("h2", { text: titles[error.status] || "The Deadlock API isn't responding" }),
      el("p", { text: error.message }),
      el("div", { class: "state-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: retry }, icon("refresh"), "Try again"),
        withBackLink ? el("a", { class: "btn btn-ghost", href: "#/heroes" }, "All heroes") : null));
  }

  const PAGES = ["analyse", "heroes", "hero", "match", "saved"];

  function route() {
    const hash = location.hash.replace(/^#/, "") || "/";
    if (!hash.startsWith("/")) return; // an in-page anchor such as the skip link
    const detail = hash.match(/^\/heroes\/(\d+)\/?$/);
    const match = hash.match(/^\/match\/(\d+)(?:\/(\d+))?\/?$/);
    const page = match ? "match" : detail ? "hero" : /^\/heroes\/?$/.test(hash) ? "heroes" : /^\/saved\/?$/.test(hash) ? "saved" : "analyse";

    for (const name of PAGES) $(`#page-${name}`).hidden = name !== page;
    const navKey = page === "analyse" || page === "match" ? "analyse" : page === "saved" ? "saved" : "heroes";
    $$(".nav a").forEach((link) => {
      const current = link.dataset.route === navKey;
      if (current) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    });

    if (page === "analyse") {
      const name = state.report && state.report.player && state.report.player.name;
      document.title = name ? `${name} - ${BRAND_NAME}` : BRAND_NAME;
    } else if (page === "saved") {
      document.title = `Saved players - ${BRAND_NAME}`;
    } else if (page === "heroes") {
      document.title = `Heroes - ${BRAND_NAME}`;
      loadHeroList();
    } else if (page === "hero") {
      loadHero(Number(detail[1]));
    } else {
      document.title = `Match - ${BRAND_NAME}`;
    }
    DLC.route = { page, matchId: match ? Number(match[1]) : null, accountId: match && match[2] ? Number(match[2]) : null };
    for (const [name, feature] of Object.entries(DLC.features)) {
      try { if (feature.onRoute) feature.onRoute(DLC.route); } catch (error) { console.error(`feature "${name}" failed on route`, error); }
    }
    if (route.last !== hash) window.scrollTo(0, 0);
    route.last = hash;
  }

  /* ------------------------------------------------------------------ heroes: grid */

  function heroTile(hero) {
    return el("a", {
      class: "hero-tile", href: `#/heroes/${hero.id}`, role: "listitem",
      title: hero.role ? `${hero.name}: ${hero.role}` : hero.name,
    }, portrait(hero.icon, hero.name, hero.id, "sq"), el("span", { class: "ht-name", text: hero.name }));
  }

  function renderHeroGrid() {
    const query = state.heroQuery.trim().toLowerCase();
    const shown = state.heroes.filter((h) =>
      (!state.heroType || h.type === state.heroType) && (!query || h.name.toLowerCase().includes(query)));
    $("#hero-grid").replaceChildren(...shown.map(heroTile));
    $("#hero-count").textContent = `${shown.length} of ${state.heroes.length} heroes`;
    $("#hero-empty").hidden = shown.length > 0;
    $$("#type-chips button").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.type || "") === state.heroType)));
  }

  function buildTypeChips() {
    const present = Object.keys(TYPE_INFO).filter((t) => state.heroes.some((h) => h.type === t));
    const box = $("#type-chips");
    box.replaceChildren();
    if (!present.length) { box.hidden = true; return; }
    box.hidden = false;
    const chip = (type, label, iconName) => el("button", {
      type: "button", class: "type-chip", "data-type": type, "aria-pressed": "false",
      onclick: () => { state.heroType = type && state.heroType === type ? "" : type; renderHeroGrid(); },
    }, iconName ? icon(iconName) : null, label);
    box.append(chip("", "All", "grid"), ...present.map((t) => chip(t, TYPE_INFO[t].label, TYPE_INFO[t].icon)));
  }

  async function loadHeroList() {
    if (state.heroes) { renderHeroGrid(); return; }
    const box = $("#hero-grid");
    $("#heroes-state").hidden = true;
    box.replaceChildren(...Array.from({ length: 24 }, () => el("div", { class: "skel hero-skel", "aria-hidden": "true" })));
    try {
      const body = await getJson("/api/heroes");
      state.heroes = body.heroes || [];
      buildTypeChips();
      renderHeroGrid();
    } catch (error) {
      box.replaceChildren();
      const holder = $("#heroes-state");
      holder.className = "";
      holder.replaceChildren(errorBlock(error, loadHeroList));
      holder.hidden = false;
    }
  }

  /* ------------------------------------------------------------------ heroes: detail page */

  const fmtInt = (n) => Number(n || 0).toLocaleString();

  function unavailableTile(title, iconName) {
    return el("section", { class: "tile unavailable" },
      el("div", { class: "tile-title" }, el("h2", null, icon(iconName), title)),
      el("p", null, icon("info"), "Nothing to show here yet. The Deadlock API didn't return enough data for this, or it was busy. Try again in a bit."));
  }

  function itemPips(tier) {
    if (!tier) return null;
    return el("span", { class: "pips-tier", "aria-hidden": "true" }, Array.from({ length: Math.min(tier, 4) }, () => el("i")));
  }

  function itemIcon(item, size) {
    const node = portrait(item.icon, item.name, item.id || item.name, `sq item-art ${size || ""}`.trim());
    if (item.tier) node.append(itemPips(item.tier));
    return node;
  }

  function winTone(pctValue) {
    return pctValue >= 52 ? "w" : pctValue <= 48 ? "l" : "";
  }

  function itemCell(item) {
    return el("div", { class: "item", title: item.name },
      itemIcon(item),
      el("span", { class: "item-name", text: item.name }),
      el("span", { class: "item-stats" },
        el("span", null, el("b", { text: `${Math.round(item.pick_pct)}%` }), " pick"),
        el("span", { class: winTone(item.win_pct) }, el("b", { text: `${Math.round(item.win_pct)}%` }), " win")));
  }

  function itemsTile(data) {
    if (!data.items) return unavailableTile("Popular items", "gem");
    const stages = [["early", "Early"], ["mid", "Mid"], ["late", "Late"]].filter(([key]) => data.items[key] && data.items[key].length);
    const grid = el("div", { class: "items" });
    const seg = el("div", { class: "seg", role: "group", "aria-label": "Game stage" });
    const show = (key) => {
      grid.replaceChildren(...data.items[key].map(itemCell));
      $$("button", seg).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.stage === key)));
    };
    for (const [key, label] of stages) {
      seg.append(el("button", { type: "button", class: "seg-btn", "data-stage": key, "aria-pressed": "false", onclick: () => show(key) }, label));
    }
    show(stages[0][0]);
    return el("section", { class: "tile", "aria-labelledby": "t-items" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-items" }, icon("gem"), "Popular items"), seg),
      grid);
  }

  function winChipFor(build, graded) {
    const wr = build.win_rate;
    const tone = !graded ? "good" : wr >= 0.52 ? "good" : wr <= 0.48 ? "bad" : "neutral";
    return el("span", { class: `chip ${tone}`, title: `${pct(wr, 1)} wins over ${fmtInt(build.matches)} games` },
      icon(tone === "good" ? "up" : tone === "bad" ? "down" : "trend"), pct(wr, 1), el("span", { class: "sr-only" }, " win rate"));
  }

  const GAP_TEXT = {
    win_rate: (rule) => `win rate under ${Math.round(rule.min_win_rate * 100)}%`,
    games: (rule) => `under ${fmtInt(rule.min_matches)} games`,
    players: (rule) => `fewer than ${fmtInt(rule.min_players)} players`,
  };

  /* A build in the "most popular" list says plainly whether it also clears the proven bar, and if not, what it misses. */
  function buildStatus(build, rule) {
    if (build.proven) return el("p", { class: "build-status proven" }, icon("check"), "Also proven");
    const missing = (build.gaps || []).map((g) => (GAP_TEXT[g] ? GAP_TEXT[g](rule) : null)).filter(Boolean);
    return el("p", { class: "build-status" }, icon("info"), missing.length ? `Not proven: ${missing.join(", ")}` : "Not proven");
  }

  function buildCard(build, popularView, rule) {
    return el("article", { class: "build" },
      el("div", { class: "build-head" }, el("h3", { text: build.name }), winChipFor(build, popularView)),
      el("p", { class: "build-record" },
        el("b", { text: fmtInt(build.matches) }), " games from ", el("b", { text: fmtInt(build.players) }), " players"),
      popularView ? buildStatus(build, rule) : null,
      build.description ? el("p", { class: "build-desc", text: build.description }) : null,
      build.categories.map((cat) => el("div", { class: "build-cat" },
        el("span", { class: "build-cat-name", text: cat.name }),
        el("div", { class: "build-items" }, cat.items.map((item) => el("span", { class: "build-item", title: item.name }, itemIcon(item, "sm")))))));
  }

  function periodText(data) {
    return `in the last ${data.bracket.days} days${data.bracket.tier ? ` at ${data.bracket.label}` : ""}`;
  }

  function noBuildsMessage(data) {
    const { checked, hidden, rule } = data.builds;
    const bar = `${fmtInt(rule.min_matches)} games at a ${Math.round(rule.min_win_rate * 100)}%+ win rate`;
    if (hidden > 0) return `${hidden} build${hidden === 1 ? "" : "s"} clear the bar, but their items couldn't be loaded right now. Try again in a bit.`;
    const lead = checked
      ? `${fmtInt(checked)} build${checked === 1 ? " has" : "s have"} recorded games, but none reaches`
      : "No build reaches";
    return `${lead} ${bar} ${periodText(data)}.`;
  }

  function noPopularMessage(data) {
    const { popular_hidden: hidden, popular_rule: rule } = data.builds;
    if (hidden > 0) return `${hidden} popular build${hidden === 1 ? "" : "s"} found, but their items couldn't be loaded right now. Try again in a bit.`;
    return `No build has ${fmtInt(rule.min_matches)} games from ${fmtInt(rule.min_players)}+ different players ${periodText(data)}.`;
  }

  function buildsEmpty(data, heading, message) {
    return el("div", { class: "empty" },
      el("span", { class: "ic-chip" }, icon("list")),
      el("strong", null, heading),
      el("p", null, message),
      data.bracket.tier
        ? el("button", { class: "btn btn-ghost", type: "button", onclick: () => { state.heroBracket = "all"; loadHero(state.heroId); } }, icon("globe"), "Show all ranks")
        : null);
  }

  function buildsTile(data) {
    if (!data.builds) return unavailableTile("Builds", "trophy");
    const { rule } = data.builds;
    const proven = data.builds.proven || [];
    const popular = data.builds.popular || [];
    const popularRule = data.builds.popular_rule;
    const views = {
      proven: {
        label: "Proven",
        note: `Real players. ${fmtInt(rule.min_matches)}+ games, ${Math.round(rule.min_win_rate * 100)}%+ wins, best record first.`,
        draw: () => (proven.length
          ? el("div", { class: "builds" }, proven.map((b) => buildCard(b, false, rule)))
          : buildsEmpty(data, "No proven build yet", noBuildsMessage(data))),
      },
    };
    if (popularRule) {
      views.popular = {
        label: "Most popular",
        note: `Real players. Most played first, ${fmtInt(popularRule.min_matches)}+ games from ${fmtInt(popularRule.min_players)}+ players. Played a lot is not the same as winning, so each says whether it is proven.`,
        draw: () => (popular.length
          ? el("div", { class: "builds" }, popular.map((b) => buildCard(b, true, rule)))
          : buildsEmpty(data, "No popular build yet", noPopularMessage(data))),
      };
    }
    const note = el("p", { class: "builds-note" });
    const body = el("div", { class: "builds-body" });
    const seg = el("div", { class: "seg", role: "group", "aria-label": "Which builds" });
    const show = (key) => {
      note.textContent = views[key].note;
      body.replaceChildren(views[key].draw());
      $$("button", seg).forEach((btn) => btn.setAttribute("aria-pressed", String(btn.dataset.view === key)));
    };
    for (const [key, view] of Object.entries(views)) {
      seg.append(el("button", { type: "button", class: "seg-btn", "data-view": key, "aria-pressed": "false", onclick: () => show(key) }, view.label));
    }
    show(proven.length || !views.popular ? "proven" : "popular");
    return el("section", { class: "tile", "aria-labelledby": "t-builds" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-builds" }, icon("trophy"), "Builds"), views.popular ? seg : null),
      note, body);
  }

  function matchupRow(entry) {
    const wr = entry.win_rate;
    return el("a", { class: "mu", href: `#/heroes/${entry.hero_id}` },
      portrait(entry.icon, entry.name, entry.hero_id, "sq"),
      el("span", { class: "mu-name" }, el("b", { text: entry.name }), el("small", { text: `${fmtInt(entry.matches)} games` })),
      el("span", { class: `chip ${wr >= 0.5 ? "good" : "bad"}` }, icon(wr >= 0.5 ? "up" : "down"), pct(wr)));
  }

  function matchupTile(title, iconName, rows, empty) {
    return el("section", { class: "tile" },
      el("div", { class: "tile-title" }, el("h2", null, icon(iconName), title)),
      rows.length ? el("div", { class: "mus" }, rows.map(matchupRow)) : el("p", { class: "muted", text: empty }));
  }

  function matchupTiles(data) {
    if (!data.matchups) return unavailableTile("Matchups", "swords");
    return el("div", { class: "pair" },
      matchupTile("Strong against", "trophy", data.matchups.strong, "No clear favourable matchups yet."),
      matchupTile("Struggles against", "alert", data.matchups.weak, "No clear unfavourable matchups yet."));
  }

  function recordTile(hero) {
    const report = state.report;
    const mine = report && (report.heroes || []).find((h) => h.hero_id === hero.id);
    const title = el("div", { class: "tile-title" }, el("h2", { id: "t-record" }, icon("target"), "Your games"));
    if (!report) {
      return el("section", { class: "tile prio-tile record-tile", "aria-labelledby": "t-record" }, title,
        el("div", { class: "empty" },
          el("span", { class: "ic-chip gold" }, icon("pulse")),
          el("strong", null, `See how you play ${hero.name}`),
          el("p", null, "Analyse a player and their record on this hero shows up here, with the gap to typical."),
          el("a", { class: "btn btn-primary", href: "#/", onclick: () => setTimeout(() => $("#player").focus(), 0) }, icon("search"), "Analyse a player")));
    }
    if (!mine) {
      return el("section", { class: "tile prio-tile record-tile", "aria-labelledby": "t-record" }, title,
        el("div", { class: "empty" },
          el("span", { class: "ic-chip" }, icon("hero")),
          el("strong", null, `Not enough ${hero.name} games`),
          el("p", null, "This player needs at least 5 analysed games on this hero before a record is worth showing.")));
    }
    const typical = mine.baseline_win_rate;
    const delta = typical > 0 ? (mine.win_rate - typical) / typical : 0;
    return el("section", { class: "tile prio-tile record-tile", "aria-labelledby": "t-record" }, title,
      el("div", { class: "record" },
        el("div", { class: "record-top" },
          el("span", { class: "num", text: pct(mine.win_rate) }),
          el("span", { class: "vs" }, el("b", { text: pct(typical) }), " typical"),
          el("span", { class: "hero-games" }, icon("pulse"), `${mine.games} games`)),
        rail(delta, false),
        el("div", { class: "hero-chips" }, heroChip("worst", mine.worst), heroChip("best", mine.best)),
        el("p", { class: "muted", text: `From ${state.report.player.name || "this player"}'s analysed games.` })));
  }

  function complexityPips(n) {
    const total = Math.max(3, n);
    return el("span", { class: "pips", role: "img", "aria-label": `Complexity ${n} of ${total}`, title: `Complexity ${n} of ${total}` },
      el("span", { class: "pips-label" }, "Complexity"),
      Array.from({ length: total }, (_, i) => el("i", { class: i < n ? "on" : "" })));
  }

  const ownTier = () => (state.report && state.report.player && state.report.player.tier) || null;
  /** Until the person picks one, stats follow the analysed player's rank if there is one. */
  const bracketMode = () => state.heroBracket || (ownTier() ? "mine" : "all");

  function bracketControl() {
    if (!ownTier()) {
      return el("p", { class: "hd-note" }, icon("globe"), "Stats for all ranks. Analyse a player to compare at their rank.");
    }
    const set = (mode) => { state.heroBracket = mode; loadHero(state.heroId); };
    return el("div", { class: "seg", role: "group", "aria-label": "Rank for stats" },
      el("button", { type: "button", class: "seg-btn", "aria-pressed": String(bracketMode() === "all"), onclick: () => set("all") }, "All ranks"),
      el("button", { type: "button", class: "seg-btn", "aria-pressed": String(bracketMode() === "mine"), onclick: () => set("mine") }, state.report.player.bracket || "My rank"));
  }

  function heroHead(data) {
    const { hero } = data;
    const type = TYPE_INFO[hero.type];
    return el("section", { class: "tile hd" },
      portrait(hero.icon, hero.name, hero.id, "sq hd-img"),
      el("div", { class: "hd-main" },
        el("h1", { class: "hd-name", text: hero.name }),
        el("div", { class: "hd-chips" },
          type ? el("span", { class: "chip gold-chip" }, icon(type.icon), type.label) : null,
          hero.complexity ? complexityPips(hero.complexity) : null),
        hero.role ? el("p", { class: "hd-role", text: hero.role }) : null,
        hero.playstyle ? el("p", { class: "hd-text", text: hero.playstyle }) : null),
      el("div", { class: "hd-side" }, bracketControl()));
  }

  function statsBlock(data) {
    const { hero, stats } = data;
    if (!stats) return el("div", { class: "row-a" }, unavailableTile("Stats", "pulse"), recordTile(hero));

    const label = data.bracket.label;
    const byKey = Object.fromEntries(stats.metrics.map((m) => [m.key, m]));
    const kdaScale = Math.max(stats.typical_kda * 2, stats.kda * 1.12, 2);
    const pick = {
      key: "pick", label: "Pick rate", you_fmt: pct(stats.pick_rate, 1), expected_fmt: pct(stats.typical_pick_rate, 1),
      diff_pct: stats.typical_pick_rate > 0 ? stats.pick_rate / stats.typical_pick_rate - 1 : 0, evidence: stats.evidence,
    };
    const tiles = [metricTile(pick, true), ...METRIC_ORDER.filter((k) => byKey[k]).map((k) => metricTile(byKey[k], true))];
    return [
      el("div", { class: "row-a" },
        gaugeTile({
          id: "t-hwin", title: "Win rate", iconName: "trophy",
          frac: stats.win_rate, typicalFrac: 0.5, number: pct(stats.win_rate, 1), sub: "50% typical",
          label: `Win rate ${pct(stats.win_rate, 1)} in ${label} matches.`,
          foot: el("span", null, el("b", { text: fmtInt(stats.matches) }), " matches"),
        }),
        gaugeTile({
          id: "t-hkda", title: "KDA", iconName: "swords",
          frac: stats.kda / kdaScale, typicalFrac: stats.typical_kda / kdaScale,
          number: stats.kda.toFixed(2), sub: `${stats.typical_kda.toFixed(2)} average`,
          label: `KDA ${stats.kda.toFixed(2)}. The average hero at ${label} has ${stats.typical_kda.toFixed(2)}.`,
          foot: el("span", null, "per match, ", label),
        }),
        recordTile(hero)),
      el("div", { class: "metrics" }, tiles,
        legendTile({ ends: ["Lower", "Higher"], you: "This hero", typical: `Average hero at ${label}` })),
    ];
  }

  function renderHero(data) {
    document.title = `${data.hero.name} - ${BRAND_NAME}`;
    $("#hero-view").replaceChildren(
      el("div", { class: "grid" },
        heroHead(data),
        statsBlock(data),
        itemsTile(data),
        buildsTile(data),
        matchupTiles(data)));
    animateIn("#hero-view");
  }

  async function loadHero(id) {
    const token = ++state.heroRequest;
    state.heroId = id;
    const tier = bracketMode() === "mine" ? ownTier() : null;

    const view = $("#hero-view");
    view.setAttribute("aria-busy", "true");
    view.replaceChildren(skeleton("hero"));
    try {
      const query = new URLSearchParams(tier ? { tier: String(tier) } : {});
      const data = await getJson(`/api/heroes/${id}?${query}`);
      if (token !== state.heroRequest) return;
      renderHero(data);
    } catch (error) {
      if (token !== state.heroRequest) return;
      view.replaceChildren(errorBlock(error, () => loadHero(id), true));
    } finally {
      if (token === state.heroRequest) view.removeAttribute("aria-busy");
    }
  }

  /* ------------------------------------------------------------------ controls */

  function setTab(name, focus) {
    state.tab = name;
    $$(".tab").forEach((tab) => {
      const on = tab.dataset.tab === name;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on && focus && !tab.closest("#more-pop")) tab.focus();
    });
    syncMore(focus);
    if (state.report) showView("report");
  }

  /* The bar shows five sections; the rest live under "More". When one of those is open, the More button
     takes its name and icon so you can always see where you are. */

  const moreTabs = () => $$("#more-pop .tab");

  function syncMore(focus) {
    const button = $("#more-btn");
    const current = moreTabs().find((tab) => tab.dataset.tab === state.tab);
    button.classList.toggle("on", Boolean(current));
    button.tabIndex = current ? 0 : -1;
    $(".more-label", button).textContent = current ? current.textContent.trim() : "More";
    $(".more-icon use", button).setAttribute("href", current ? $("use", current).getAttribute("href") : "#i-more");
    if (current && focus) button.focus();
  }

  function openMore(focusItem) {
    $("#more-pop").hidden = false;
    $("#more-btn").setAttribute("aria-expanded", "true");
    if (focusItem) (moreTabs().find((tab) => tab.dataset.tab === state.tab) || moreTabs()[0]).focus();
  }

  function closeMore(focusButton) {
    $("#more-pop").hidden = true;
    $("#more-btn").setAttribute("aria-expanded", "false");
    if (focusButton) $("#more-btn").focus();
  }

  function wireTabs() {
    $$(".tab").forEach((tab) => tab.addEventListener("click", () => {
      const inMore = Boolean(tab.closest("#more-pop"));
      setTab(tab.dataset.tab);
      if (inMore) closeMore(true);
    }));

    $("#more-btn").addEventListener("click", (event) => {
      if ($("#more-pop").hidden) openMore(event.detail === 0); // detail 0 means the keyboard pressed it
      else closeMore(false);
    });
    document.addEventListener("click", (event) => {
      if (!$("#more-pop").hidden && !event.target.closest(".more")) closeMore(false);
    });
    $(".more").addEventListener("focusout", (event) => {
      if (!$("#more-pop").hidden && !(event.relatedTarget && event.relatedTarget.closest(".more"))) closeMore(false);
    });

    $(".tablist").addEventListener("keydown", (event) => {
      const stops = [...$$(".tablist .tab"), $("#more-btn")];
      const at = stops.indexOf(document.activeElement);
      if (at < 0) return;
      let next = -1;
      if (event.key === "ArrowRight") next = (at + 1) % stops.length;
      else if (event.key === "ArrowLeft") next = (at - 1 + stops.length) % stops.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = stops.length - 1;
      if (next < 0) return;
      event.preventDefault();
      focusStop(stops[next]);
    });
    $("#more-btn").addEventListener("keydown", (event) => {
      const stops = [...$$(".tablist .tab"), $("#more-btn")];
      if (event.key === "ArrowDown") { event.preventDefault(); openMore(true); }
      else if (event.key === "ArrowLeft") { event.preventDefault(); focusStop(stops[stops.length - 2]); }
      else if (event.key === "ArrowRight" || event.key === "Home") { event.preventDefault(); focusStop(stops[0]); }
      else if (event.key === "Escape" && !$("#more-pop").hidden) { event.preventDefault(); closeMore(false); }
    });
    $("#more-pop").addEventListener("keydown", (event) => {
      const items = moreTabs();
      const at = items.indexOf(document.activeElement);
      let next = -1;
      if (event.key === "ArrowDown") next = (at + 1) % items.length;
      else if (event.key === "ArrowUp") next = (at - 1 + items.length) % items.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = items.length - 1;
      else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeMore(true); return; }
      if (next >= 0) { event.preventDefault(); items[next].focus(); }
    });
  }

  /* Moving along the bar selects the section; reaching More only focuses it. */
  function focusStop(stop) {
    if (stop.id === "more-btn") stop.focus();
    else setTab(stop.dataset.tab, true);
  }

  function setCompare(mode) {
    state.compare = mode;
    $$(".seg-btn[data-compare]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.compare === mode)));
  }

  const filtersForm = () => $("#filters");

  function fillFilters() {
    for (const [name, value] of Object.entries(state.filters)) {
      const field = filtersForm().elements[name];
      if (field) field.value = value;
    }
    markFilterState();
  }

  function markFilterState() {
    const changed = Object.keys(DEFAULT_FILTERS).some((k) => state.filters[k] !== DEFAULT_FILTERS[k]);
    $("#filters-btn").classList.toggle("is-changed", changed);
  }

  function openFilters(focusRank) {
    $("#filters").hidden = false;
    $("#filters-btn").setAttribute("aria-expanded", "true");
    const field = focusRank ? filtersForm().elements.tier : filtersForm().elements.min_minutes;
    if (field) field.focus();
  }

  function closeFilters(returnFocus) {
    $("#filters").hidden = true;
    $("#filters-btn").setAttribute("aria-expanded", "false");
    if (returnFocus) $("#filters-btn").focus();
  }

  /** The ways to write a player id that need no search: a SteamID64 or account id, [U:1:x], STEAM_x:y:z, or a profile link. */
  const ID_FORMS = [/^\d+$/, /^\[?U:1:\d+\]?$/i, /^STEAM_[0-5]:[01]:\d+$/i, /steamcommunity\.com\/profiles\//i];
  const looksLikeId = (value) => ID_FORMS.some((form) => form.test(String(value || "").trim()));

  /** Analyse a player from anywhere in the app: the search box, a saved player, "My stats". */
  function analysePlayer(value) {
    const player = String(value || "").trim();
    if (!player) return;
    $("#player").value = player;
    state.player = player;
    state.report = null;
    state.heroBracket = null;
    if (location.hash && location.hash !== "#/") location.hash = "#/";
    analyze();
  }

  function wire() {
    $("#search").addEventListener("submit", (event) => {
      event.preventDefault();
      const value = $("#player").value;
      // A name is searched for (features/search.js); ids and profile links are analysed straight away.
      if (DLC.lookup && DLC.lookup.wants(value)) DLC.lookup.submit();
      else analysePlayer(value);
    });

    $("#hero-filter").addEventListener("input", (event) => {
      state.heroQuery = event.target.value;
      if (state.heroes) renderHeroGrid();
    });
    window.addEventListener("hashchange", route);

    wireTabs();

    $$(".seg-btn[data-compare]").forEach((b) => b.addEventListener("click", () => {
      if (state.compare === b.dataset.compare) return;
      setCompare(b.dataset.compare);
      analyze();
    }));

    $("#filters-btn").addEventListener("click", () => ($("#filters").hidden ? openFilters(false) : closeFilters(false)));
    document.addEventListener("click", (event) => {
      if (!$("#filters").hidden && !event.target.closest(".filters-wrap, [data-opens-filters]")) closeFilters(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !$("#filters").hidden) closeFilters(true);
    });
    $("#filters").addEventListener("submit", (event) => {
      event.preventDefault();
      const data = new FormData(filtersForm());
      for (const key of Object.keys(DEFAULT_FILTERS)) state.filters[key] = String(data.get(key) ?? "");
      save(STORE.filters, { ...state.filters, tier: "" });
      markFilterState();
      closeFilters(false);
      analyze();
    });
    $("#filters-reset").addEventListener("click", () => {
      state.filters = { ...DEFAULT_FILTERS };
      save(STORE.filters, state.filters);
      fillFilters();
    });
  }

  function init() {
    const stored = load(STORE.filters);
    if (stored && typeof stored === "object") {
      for (const key of Object.keys(DEFAULT_FILTERS)) {
        if (key !== "tier" && typeof stored[key] === "string") state.filters[key] = stored[key];
      }
    }
    fillFilters();
    wire();

    const fromUrl = new URLSearchParams(location.search).get("player");
    const remembered = load(STORE.player);
    const start = fromUrl || (typeof remembered === "string" ? remembered : "");
    if (start) $("#player").value = start;
    if (fromUrl) {
      state.player = fromUrl;
      analyze();
    }
    route();
  }

  /* Everything a feature module needs, and nothing else. */
  const DLC = window.DLC = {
    brand: { name: BRAND_NAME }, // the one place the pictures and pages read the app's name from
    $, $$, el, svg, icon, pct, portrait, getJson, ApiError, errorBlock, animateIn, isWebUrl, clamp, timeAgo, fmtInt, hash,
    metricIcon: METRIC_ICON, deltaChip, rail,
    state, features: {}, route: { page: "analyse", matchId: null, accountId: null },
    hooks: {},
    /* A feature that adds to a page it does not own asks for a hook: DLC.hook("match", (view, data, ctx) => ...).
       The page owner calls DLC.runHooks("match", view, data, ctx) after it draws. One that throws is logged and skipped. */
    hook(name, fn) { (DLC.hooks[name] ||= []).push(fn); },
    runHooks(name, ...args) {
      for (const fn of DLC.hooks[name] || []) {
        try { fn(...args); } catch (error) { console.error(`hook "${name}" failed`, error); }
      }
    },
    setTab: (name) => setTab(name),
    skeleton,
    analysePlayer, looksLikeId,
    lookup: null, // search.js: finds players by name for the search box
    me: null, // who is signed in with Steam; account.js keeps this up to date
    register(name, feature) {
      DLC.features[name] = feature;
      try {
        if (state.report && feature.render) feature.render(state.report);
        if (feature.onRoute) feature.onRoute(DLC.route);
      } catch (error) {
        console.error(`feature "${name}" failed to start`, error);
      }
    },
  };

  init();
})();
