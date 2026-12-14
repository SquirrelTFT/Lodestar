/* Notes and tags.
   On a match page: tags and a short note about that game ("Your notes"). In the People tab: what your tags say about how
   your games went, notes about players, and your most recent notes. Everything the person types goes to the server as plain
   text and comes back through textContent; nothing here builds markup from text. */
(() => {
  "use strict";
  const DLC = window.DLC;
  const { $, el, icon, getJson, timeAgo } = DLC;

  /* The server sends the real list and limits with every answer; these are what the page uses until it hears them. */
  const meta = {
    tags: ["tilted", "bad lane", "good lane", "bad team", "good team", "new hero", "warm up", "tired", "smurf", "great game"],
    limits: { body: 500, tags: 6, custom_tags: 3, tag_length: 20 },
  };

  const percent = (value) => `${Math.round(value * 100)}%`;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const jsonOptions = (method, body) => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  function adoptMeta(body) {
    if (!body) return;
    if (Array.isArray(body.tag_list) && body.tag_list.length) meta.tags = body.tag_list.filter((t) => typeof t === "string");
    if (body.limits && typeof body.limits === "object") Object.assign(meta.limits, body.limits);
  }

  const normalTag = (text) => String(text).replace(/\s+/g, " ").trim().toLowerCase();
  const sameSet = (a, b) => a.length === b.length && [...a].sort().every((tag, i) => tag === [...b].sort()[i]);

  /* ------------------------------------------------------------------ the editor: tags, a note, save and remove */

  /** One note's editor. `scope` is "match" or "player"; for a match `accountId` is whose side of it you are looking at. */
  function noteEditor({ scope, targetId, accountId, label, onChange }) {
    let selected = [];
    let text = "";
    let saved = { tags: [], body: "", exists: false };
    let phase = "loading"; // loading, ready or failed
    let failure = "";
    let busy = false;
    let status = { kind: "", text: "" };

    const query = new URLSearchParams({ scope, target_id: String(targetId), account_id: String(accountId || 0) });

    const chipsBox = el("div", { class: "nt-chips", role: "group", "aria-label": "Tags" });
    const customBox = el("span", { class: "nt-custom-chips" });
    const tagInput = el("input", {
      type: "text", class: "nt-input", maxlength: meta.limits.tag_length, placeholder: "Your own tag", autocomplete: "off",
      "aria-label": `Add a tag of your own (up to ${meta.limits.tag_length} characters)`,
    });
    const addButton = el("button", { type: "button", class: "btn btn-ghost btn-sm", text: "Add tag" });
    const area = el("textarea", {
      class: "nt-area", rows: "3", maxlength: meta.limits.body, "aria-label": "Note", placeholder: "What happened in this game?",
    });
    const count = el("span", { class: "nt-count" });
    const saveButton = el("button", { type: "button", class: "btn btn-primary btn-sm", text: "Save note" });
    const removeButton = el("button", { type: "button", class: "btn btn-ghost btn-sm btn-danger", text: "Remove" });
    const statusLine = el("span", { class: "nt-status", role: "status" });
    const retry = el("button", { type: "button", class: "btn btn-ghost btn-sm", text: "Try again" });
    const failed = el("p", { class: "nt-failed", hidden: true }, el("span"), retry);
    const set = el("fieldset", { class: "nt-set" },
      el("legend", { class: "sr-only", text: label }),
      chipsBox,
      el("div", { class: "nt-custom" }, tagInput, addButton),
      area,
      el("div", { class: "nt-foot" }, count,
        el("div", { class: "nt-actions" }, statusLine, removeButton, saveButton)));
    const root = el("div", { class: "nt-editor" }, failed, set);

    const fixedButtons = new Map();
    for (const tag of meta.tags) {
      const button = el("button", { type: "button", class: "nt-chip", "aria-pressed": "false", dataset: { tag }, text: tag });
      button.addEventListener("click", () => toggle(tag));
      fixedButtons.set(tag, button);
      chipsBox.append(button);
    }
    chipsBox.append(customBox);

    const customTags = () => selected.filter((t) => !meta.tags.includes(t));
    const currentBody = () => text.replace(/\s+/g, " ").trim();
    const dirty = () => !sameSet(selected, saved.tags) || currentBody() !== saved.body;

    function say(kind, message) {
      status = { kind, text: message };
      sync();
    }

    function toggle(tag, on) {
      const has = selected.includes(tag);
      const want = on === undefined ? !has : on;
      if (want && !has) {
        if (selected.length >= meta.limits.tags) return say("err", `A note can have at most ${meta.limits.tags} tags.`);
        if (!meta.tags.includes(tag) && customTags().length >= meta.limits.custom_tags) {
          return say("err", `A note can have at most ${meta.limits.custom_tags} tags of your own.`);
        }
        selected = [...selected, tag];
      } else if (!want && has) {
        selected = selected.filter((t) => t !== tag);
      }
      return say("", "");
    }

    function addCustom() {
      const tag = normalTag(tagInput.value);
      if (!tag) return;
      if (tag.length > meta.limits.tag_length) return say("err", `A tag can be at most ${meta.limits.tag_length} characters.`);
      tagInput.value = "";
      toggle(tag, true);
    }

    function sync() {
      for (const [tag, button] of fixedButtons) button.setAttribute("aria-pressed", String(selected.includes(tag)));
      const had = customBox.contains(document.activeElement);
      customBox.replaceChildren(...customTags().map((tag) => {
        const chip = el("button", {
          type: "button", class: "nt-chip nt-chip-own", "aria-pressed": "true", title: "Remove this tag",
          "aria-label": `${tag}, your own tag. Press to remove`, text: tag,
        });
        chip.addEventListener("click", () => { toggle(tag, false); tagInput.focus(); });
        return chip;
      }));
      if (had && !customBox.contains(document.activeElement)) tagInput.focus();

      const used = currentBody().length;
      count.textContent = `${used} of ${meta.limits.body}`;
      count.classList.toggle("warn", used >= meta.limits.body - 20);

      const ready = phase === "ready";
      set.disabled = !ready || busy;
      failed.hidden = phase !== "failed";
      failed.firstChild.textContent = failure;
      saveButton.disabled = !ready || busy || !dirty();
      removeButton.disabled = !ready || busy || !saved.exists;
      const note = status.text || (ready && dirty() ? "Unsaved changes" : "");
      statusLine.textContent = note;
      statusLine.className = `nt-status${status.kind ? ` ${status.kind}` : note ? " dirty" : ""}`;
    }

    function apply(note) {
      selected = note ? [...note.tags] : [];
      text = note ? note.body : "";
      area.value = text;
      saved = { tags: [...selected], body: note ? note.body : "", exists: Boolean(note) };
    }

    /* A disabled control drops the keyboard focus, so hand it back to the same control once the answer arrives. */
    async function working(message, job) {
      const focused = root.contains(document.activeElement) ? document.activeElement : null;
      busy = true;
      say("", message);
      try {
        await job();
      } catch (error) {
        status = { kind: "err", text: error && error.message ? error.message : "That did not work. Try again." };
      }
      busy = false;
      sync();
      // a button that just did its job is now off (Save with nothing left to save), so the keyboard moves to the note itself
      if (focused && focused.isConnected) (focused.disabled ? area : focused).focus();
    }

    const save = () => working("Saving", async () => {
      const body = await getJson("/api/notes", jsonOptions("PUT", {
        scope, target_id: targetId, account_id: accountId || 0, tags: selected, body: text,
      }));
      adoptMeta(body);
      apply(body.note);
      status = { kind: "ok", text: body.removed ? "Removed" : "Saved" };
      if (onChange) onChange(body);
    });

    const remove = () => working("Removing", async () => {
      const body = await getJson(`/api/notes?${query}`, { method: "DELETE" });
      apply(null);
      status = { kind: "ok", text: "Removed" };
      if (onChange) onChange(body);
    });

    async function load() {
      phase = "loading";
      failure = "";
      sync();
      try {
        const body = await getJson(`/api/notes?${query}`);
        adoptMeta(body);
        apply(body.note);
        phase = "ready";
      } catch (error) {
        phase = "failed";
        failure = error && error.message ? `Your note could not be loaded. ${error.message}` : "Your note could not be loaded.";
      }
      sync();
    }

    area.addEventListener("input", () => { text = area.value; status = { kind: "", text: "" }; sync(); });
    tagInput.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); addCustom(); } });
    addButton.addEventListener("click", addCustom);
    saveButton.addEventListener("click", save);
    removeButton.addEventListener("click", remove);
    retry.addEventListener("click", load);

    sync();
    load();
    return { node: root, dirty: () => phase === "ready" && dirty(), warn: (message) => say("err", message) };
  }

  /* ------------------------------------------------------------------ on a match page */

  DLC.hook("match", (view, data, ctx) => {
    const matchId = Number(ctx && ctx.matchId);
    const accountId = Number(ctx && ctx.accountId);
    const grid = view && view.firstElementChild;
    if (!grid || !Number.isFinite(matchId) || !Number.isFinite(accountId) || matchId < 1 || accountId < 1) return;
    const editor = noteEditor({ scope: "match", targetId: matchId, accountId, label: "Tags and a note for this match" });
    const tile = el("section", { class: "tile nt-tile", "aria-labelledby": "nt-match-title" },
      el("div", { class: "tile-title" },
        el("h2", { id: "nt-match-title" }, icon("bookmark"), "Your notes"),
        el("span", { class: "tile-aside", text: "Only you can see these" })),
      editor.node);
    grid.append(tile); // notes come last: look at the game first, then say what you took from it
  });

  /* ------------------------------------------------------------------ the People tab */

  const RECENT_SHOWN = 8;
  const people = { showAll: false, accountId: null, name: null, favorites: [], summary: null, error: null, token: 0, player: null, editor: null, nodes: {} };

  function nameOf(accountId) {
    if (accountId === people.accountId) return people.name || `Player ${accountId}`;
    const fav = people.favorites.find((f) => f.account_id === accountId);
    return fav ? fav.nickname || fav.name || `Player ${accountId}` : `Player ${accountId}`;
  }

  /** Everyone you could write a note about: the player on screen, your saved players, and anyone you already wrote about. */
  function knownPlayers() {
    const seen = new Map();
    if (people.accountId) seen.set(people.accountId, `${nameOf(people.accountId)} (this analysis)`);
    for (const fav of people.favorites) if (!seen.has(fav.account_id)) seen.set(fav.account_id, nameOf(fav.account_id));
    for (const note of (people.summary && people.summary.notes) || []) {
      if (note.scope === "player" && !seen.has(note.target_id)) seen.set(note.target_id, nameOf(note.target_id));
    }
    return seen;
  }

  const tileTitle = (id, iconName, title, aside) => el("div", { class: "tile-title" },
    el("h2", { id }, icon(iconName), title), aside ? el("span", { class: "tile-aside", text: aside }) : null);

  function tagList(tags) {
    return el("span", { class: "nt-tags" }, tags.map((tag) => el("span", { class: "nt-tag", text: tag })));
  }

  /* what your tags say */

  const VERDICT = {
    loses_more: { text: "You lose clearly more when you tag a game this way.", tone: "bad" },
    loses_less: { text: "You lose clearly less when you tag a game this way.", tone: "good" },
    no_difference: { text: "No clear difference from how you normally do.", tone: "" },
  };

  function tagRow(entry) {
    const verdict = VERDICT[entry.verdict];
    const fill = el("span", { class: "nt-fill" });
    fill.style.setProperty("--w", `${(entry.loss_rate * 100).toFixed(1)}%`);
    const tick = el("i", { class: "nt-tick" });
    tick.style.setProperty("--t", `${(entry.overall_loss_rate * 100).toFixed(1)}%`);
    return el("li", { class: `nt-row${entry.small_sample ? " small" : ""}` },
      el("div", { class: "nt-row-who" }, el("span", { class: "nt-row-tag", text: entry.tag }), el("small", { text: plural(entry.games, "game", "games") })),
      el("span", {
        class: "nt-track", role: "img",
        "aria-label": `${entry.sentence}. Loss rate ${percent(entry.loss_rate)} against ${percent(entry.overall_loss_rate)} overall.`,
      }, fill, tick),
      el("b", { class: "nt-row-value", text: percent(entry.loss_rate) }),
      el("p", { class: "nt-row-note" },
        el("span", { text: `${entry.sentence}. ` }),
        verdict ? el("span", { class: `nt-verdict ${verdict.tone}`, text: verdict.text }) : null,
        entry.caution ? el("span", { class: "nt-caution", text: entry.caution }) : null));
  }

  function analysisTile() {
    const data = people.summary && people.summary.analysis;
    const body = [];
    if (!data) {
      body.push(el("p", { class: "quiet" }, icon("info"), "Analyse a player to see what their tags say."));
    } else if (!data.available || !data.tags.length) {
      body.push(el("p", { class: "quiet" }, icon("info"), data.reason || "Nothing to show yet."));
      if (data.available) {
        body.push(el("p", { class: "nt-how", text: "Open a game from the Matches tab and add tags in Your notes. Once a tag is on five games, it shows up here." }));
      }
    } else {
      body.push(el("p", { class: "lede", text:
        `Out of ${plural(data.games, "saved game", "saved games")}, ${percent(data.overall_loss_rate)} were lost. The bar is how often games with a tag were lost, and the tick is that ${percent(data.overall_loss_rate)}. The tags that go with the most extra losses come first.` }));
      body.push(el("ul", { class: "nt-rows" }, data.tags.map(tagRow)));
    }
    body.push(el("details", { class: "notes nt-notes" },
      el("summary", null, icon("info"), el("span", null, "How this is worked out")),
      el("ul", null, [
        "Whether a game was won comes from the history Lodestar saved, not from the tag.",
        `A tag needs at least ${meta.limits.min_tagged || 5} tagged games before it is shown. Only normal matchmaking games that were not abandoned count.`,
        `With fewer than ${meta.limits.small_sample || 20} tagged games the result may be chance, so the range the real loss rate could be in is shown.`,
        "A game can have several tags, so the counts for different tags overlap.",
        "Notes on games that were never saved, or written while looking at a different player, are left out.",
      ].map((line) => el("li", { text: line })))));
    return el("section", { class: "tile nt-tile", "aria-labelledby": "nt-tags-title" },
      tileTitle("nt-tags-title", "trend", "What your tags say", data && data.available ? `${data.tagged_matches} tagged ${data.tagged_matches === 1 ? "game" : "games"}` : null),
      body);
  }

  /* notes about players */

  function playersTile() {
    const players = knownPlayers();
    people.nodes.editorBox = null;
    people.editor = null;
    if (!people.player || !players.has(people.player)) people.player = people.accountId || (players.size ? [...players.keys()][0] : null);
    const children = [];
    if (!players.size) {
      children.push(el("p", { class: "quiet" }, icon("info"), "Save a player with the bookmark on their card, and you can write a note about them here."));
    } else {
      const select = el("select", { class: "nt-select", id: "nt-player", "aria-label": "Player" },
        [...players].map(([id, label]) => el("option", { value: String(id), text: label, selected: id === people.player })));
      select.addEventListener("change", () => switchPlayer(Number(select.value)));
      people.nodes.select = select;
      people.nodes.editorBox = el("div", { class: "nt-editor-box" });
      children.push(
        el("label", { class: "nt-pick", for: "nt-player" }, el("span", { text: "Player" }), select),
        people.nodes.editorBox,
        el("p", { class: "nt-how", text: "To write about someone new, save them with the bookmark on their card first." }));
    }
    const tile = el("section", { class: "tile nt-tile", "aria-labelledby": "nt-players-title" },
      tileTitle("nt-players-title", "users", "Notes about players", "Only you can see these"), children);
    return tile;
  }

  /** Move the editor to another player, unless that would throw away text that was not saved. */
  function switchPlayer(accountId) {
    if (people.editor && people.editor.dirty()) {
      if (people.nodes.select) people.nodes.select.value = String(people.player);
      people.editor.warn("Save this note, or clear it, before you switch to another player.");
      return;
    }
    people.player = accountId;
    if (people.nodes.select) people.nodes.select.value = String(accountId);
    drawPlayerEditor();
  }

  function drawPlayerEditor() {
    const box = people.nodes.editorBox;
    if (!box || !people.player) return;
    people.editor = noteEditor({
      scope: "player", targetId: people.player, accountId: 0, label: `Tags and a note about ${nameOf(people.player)}`,
      onChange: () => refreshLists(),
    });
    box.replaceChildren(people.editor.node);
  }

  /* your latest notes */

  function noteItem(note) {
    const isMatch = note.scope === "match";
    const title = isMatch
      ? el("a", { class: "nt-item-title", href: `#/match/${note.target_id}/${note.account_id}`, text: `Match ${note.target_id}` })
      : el("button", {
        type: "button", class: "nt-item-title nt-linkish", text: nameOf(note.target_id),
        onclick: () => switchPlayer(note.target_id),
      });
    const sub = isMatch
      ? `as ${note.account_id === people.accountId ? "this player" : nameOf(note.account_id)}`
      : "player note";
    return el("li", { class: "nt-item" },
      el("div", { class: "nt-item-head" }, title, el("small", { text: `${sub}, ${timeAgo(note.updated)}` })),
      note.tags.length ? tagList(note.tags) : null,
      note.body ? el("p", { class: "nt-item-body", text: note.body }) : null);
  }

  function recentTile() {
    const data = people.summary || { notes: [], total: 0 };
    const more = data.notes.length > RECENT_SHOWN;
    const shown = people.showAll ? data.notes : data.notes.slice(0, RECENT_SHOWN);
    const toggle = more
      ? el("button", {
        type: "button", class: "btn btn-ghost btn-sm nt-more",
        "aria-expanded": String(people.showAll),
        text: people.showAll ? "Show fewer" : `Show all ${data.notes.length}`,
        onclick: () => {
          people.showAll = !people.showAll;
          const next = recentTile();
          people.nodes.recent.replaceWith(next);
          people.nodes.recent = next;
          const again = next.querySelector(".nt-more");
          if (again) again.focus();
        },
      })
      : null;
    return el("section", { class: "tile nt-tile", "aria-labelledby": "nt-recent-title" },
      tileTitle("nt-recent-title", "list", "Your latest notes", data.total ? `${data.total} in all` : null),
      shown.length
        ? el("ul", { class: "nt-items" }, shown.map(noteItem))
        : el("p", { class: "quiet" }, icon("info"), "No notes yet. Open a game from the Matches tab and add tags in Your notes."),
      toggle,
      people.showAll && data.total > data.notes.length
        ? el("p", { class: "nt-how", text: `Showing the latest ${data.notes.length} of ${data.total}.` }) : null);
  }

  /* loading and drawing */

  function drawAll() {
    const slot = $("#people-notes");
    if (!slot) return;
    if (people.error) {
      slot.replaceChildren(el("section", { class: "tile nt-tile" }, DLC.errorBlock(people.error, refresh)));
      return;
    }
    const tags = analysisTile();
    const players = playersTile();
    const recent = recentTile();
    people.nodes.tags = tags;
    people.nodes.recent = recent;
    slot.replaceChildren(tags, players, recent);
    drawPlayerEditor();
  }

  async function fetchSummary() {
    const account = people.accountId ? `?account_id=${people.accountId}` : "";
    const [summary, favorites] = await Promise.allSettled([getJson(`/api/notes/summary${account}`), getJson("/api/favorites")]);
    if (summary.status === "rejected") throw summary.reason;
    adoptMeta(summary.value);
    people.summary = summary.value;
    if (favorites.status === "fulfilled" && Array.isArray(favorites.value.favorites)) people.favorites = favorites.value.favorites;
  }

  async function refresh() {
    const token = ++people.token;
    const slot = $("#people-notes");
    if (!slot) return;
    if (!people.summary) slot.replaceChildren(el("section", { class: "tile nt-tile" }, el("p", { class: "quiet" }, icon("clock"), "Loading your notes")));
    try {
      await fetchSummary();
      people.error = null;
    } catch (error) {
      people.error = error;
    }
    if (token === people.token) drawAll();
  }

  /** After a save: update the summary and the lists in place, leaving the editor the person is using alone. */
  async function refreshLists() {
    const token = ++people.token;
    try {
      await fetchSummary();
    } catch {
      return; // the save itself worked; the lists catch up the next time the tab is opened
    }
    if (token !== people.token || !people.nodes.tags || !people.nodes.tags.isConnected) return;
    const tags = analysisTile();
    const recent = recentTile();
    people.nodes.tags.replaceWith(tags);
    people.nodes.recent.replaceWith(recent);
    people.nodes.tags = tags;
    people.nodes.recent = recent;
  }

  function render(report) {
    const player = report && report.player;
    const accountId = player && player.account_id ? Number(player.account_id) : null;
    if (accountId !== people.accountId) people.player = null;
    people.accountId = accountId;
    people.name = (player && player.name) || null;
    refresh();
  }

  /* Coming back to the tab shows players you saved since. Unsaved typing is never thrown away. */
  const tabButton = $("#tab-people");
  if (tabButton) tabButton.addEventListener("click", () => { if (!(people.editor && people.editor.dirty())) refresh(); });

  DLC.register("notes", { render });
})();
