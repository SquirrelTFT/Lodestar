/* Coach tab: patch notes. The patches since you last looked (or the latest few), which of your heroes the text names,
   and how your games went after each one. It also hands the patch dates to the Progress tab, which marks them on the trend.
   Everything comes from GET /api/patches/<account>. A hero is matched to a patch by its name in the text, and the tile says so. */
(() => {
  "use strict";
  const { $, el, icon, getJson, ApiError, isWebUrl } = window.DLC;

  const ui = { account: null, data: null, error: null, busy: false, token: 0 };

  const percent = (v) => `${Math.round(v * 100)}%`;
  const day = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  const times = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const slot = () => $("#coach-patches");

  function record(r) {
    return r.games ? `${times(r.games, "game")}, ${percent(r.win_rate)} won` : "no games";
  }

  function after(patch) {
    const a = patch.after;
    if (!a) return null;
    if (!a.enough) {
      return el("p", { class: "patch-after" }, icon("clock"),
        `Games since this patch: ${a.after.games}. A win rate needs ${a.needed}.`);
    }
    return el("p", { class: "patch-after" }, icon("trend"),
      `Since this patch: ${record(a.after)}.`,
      a.before ? ` The ${times(a.before.games, "game")} before it: ${percent(a.before.win_rate)} won.` : "",
      (a.heroes || []).length
        ? ` On the heroes it names: ${a.heroes.map((h) => `${nameOf(patch, h.hero_id)} ${h.wins} of ${h.games}`).join(", ")}.`
        : "");
  }

  function nameOf(patch, heroId) {
    const hero = (patch.yours || []).find((h) => h.hero_id === heroId);
    return hero ? hero.name : `Hero ${heroId}`;
  }

  function heroLine(patch) {
    if ((patch.yours || []).length) {
      return el("p", { class: "patch-heroes" }, icon("hero"), "Names heroes you play: ",
        el("span", { class: "patch-hero-list" },
          patch.yours.map((h) => el("span", { class: "chip gold-chip" }, `${h.name}, ${times(h.games, "recent game")}`))));
    }
    return el("p", { class: "patch-heroes quietline" }, icon("hero"),
      patch.named ? `Names ${times(patch.named, "hero")}, none of them heroes you play often.` : "Doesn't name a hero in its text.");
  }

  function patchBlock(patch) {
    const link = isWebUrl(patch.link) ? patch.link : null;
    return el("article", { class: "patch" },
      el("div", { class: "patch-top" },
        el("h3", { class: "patch-title" },
          link ? el("a", { href: link, target: "_blank", rel: "noopener noreferrer", text: patch.title }) : patch.title),
        el("span", { class: "patch-date" }, icon("calendar"), day(patch.unix),
          patch.new ? el("span", { class: "chip gold-chip" }, "New") : null)),
      patch.summary ? el("p", { class: "patch-summary", text: patch.summary }) : null,
      heroLine(patch),
      after(patch));
  }

  function body() {
    const data = ui.data;
    if (ui.busy && !data) return el("p", { class: "quietline" }, icon("clock"), "Looking up the latest patch notes.");
    if (ui.error) {
      return el("div", { class: "empty" },
        el("span", { class: "ic-chip" }, icon("alert")), el("strong", null, "Patch notes aren't available"), el("p", { text: ui.error }),
        el("button", { class: "btn btn-ghost", type: "button", onclick: () => load(true) }, icon("refresh"), "Try again"));
    }
    if (!data) return null;
    if (!data.available) {
      return el("div", { class: "empty" },
        el("span", { class: "ic-chip" }, icon("info")), el("strong", null, "Patch notes can't be loaded right now"),
        el("p", null, "The Deadlock API didn't return its patch list. Nothing else on this page depends on it, and it is asked again in a minute."));
    }
    if (!data.patches.length) {
      return el("p", { class: "quietline" }, icon("check"),
        data.mode === "since_visit" ? `No new patches since you last looked on ${day(data.since)}.` : "The API lists no patches yet.");
    }
    return el("div", { class: "patch-list" },
      data.mode === "since_visit"
        ? el("p", { class: "lede" }, `${times(data.patches.length, "patch")} since you last looked on ${day(data.since)}.`)
        : el("p", { class: "lede" }, "The latest patches. Next time, this lists only the ones that came out since your last visit."),
      data.patches.map(patchBlock),
      el("p", { class: "fine" }, icon("info"), data.note));
  }

  function draw() {
    const node = slot();
    if (!node) return;
    const asideCount = ui.data && ui.data.available && ui.data.markers ? `${ui.data.markers.length} on the Progress trend` : null;
    node.replaceChildren(el("section", { class: "tile patches", "aria-labelledby": "t-patches" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-patches" }, icon("calendar"), "Patches"),
        asideCount ? el("span", { class: "tile-aside", text: asideCount }) : null),
      body()));
  }

  /** Hand the dates to the Progress tab and ask it to draw them. */
  function publish() {
    const items = ui.data && ui.data.available ? ui.data.markers || [] : [];
    window.DLC.patchMarks = { accountId: ui.account, items };
    const progress = window.DLC.features.progress;
    if (progress && typeof progress.redraw === "function") progress.redraw();
  }

  async function load(force) {
    const report = window.DLC.state.report;
    const player = report && report.player;
    if (!player || !player.account_id) return;
    if (!force && ui.account === player.account_id && ui.busy) return;
    ui.account = player.account_id;
    const token = ++ui.token;
    ui.busy = true;
    ui.error = null;
    if (!ui.data || (window.DLC.patchMarks && window.DLC.patchMarks.accountId !== player.account_id)) ui.data = null;
    draw();
    try {
      const data = await getJson(`/api/patches/${player.account_id}`);
      if (token !== ui.token) return;
      ui.data = data;
    } catch (error) {
      if (token !== ui.token) return;
      ui.data = null;
      ui.error = error instanceof ApiError ? error.message : "Something went wrong while loading the patch notes.";
    } finally {
      if (token === ui.token) { ui.busy = false; draw(); publish(); }
    }
  }

  window.DLC.register("patches", { render: () => load(false) });
})();
