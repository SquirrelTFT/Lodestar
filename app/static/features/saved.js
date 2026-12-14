/* Lodestar: saved players.
   A bookmark on a player's card keeps them on the Saved page, grouped as friends, pro players or other, with an
   optional nickname. Everything lives in the local history file next to the rest of your data. */
(() => {
  "use strict";
  const DLC = window.DLC;
  const { $, el, icon, portrait, getJson, timeAgo } = DLC;

  const GROUPS = {
    friend: { label: "Friends", single: "Friend", icon: "users" },
    pro: { label: "Pro players", single: "Pro player", icon: "trophy" },
    other: { label: "Other", single: "Other", icon: "bookmark" },
  };

  const saved = { list: null, loading: false, error: null, filter: "", limit: 200 };
  let subject = null; // who the open dialog is about: { account_id, name, avatar }

  const jsonOptions = (method, body) => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const find = (accountId) => (saved.list || []).find((f) => f.account_id === accountId) || null;
  const shownName = (fav) => fav.nickname || fav.name || `Player ${fav.account_id}`;
  const onSavedPage = () => DLC.route && DLC.route.page === "saved";

  /* ------------------------------------------------------------------ talking to the server */

  async function load() {
    saved.loading = true;
    try {
      const body = await getJson("/api/favorites");
      saved.list = body.favorites;
      saved.limit = body.limit;
      saved.error = null;
    } catch (error) {
      saved.error = error;
    } finally {
      saved.loading = false;
    }
    refreshAll();
  }

  function adopt(body) {
    saved.list = body.favorites;
    saved.limit = body.limit;
    refreshAll();
  }

  function refreshAll() {
    updateStar();
    if (onSavedPage()) renderPage();
  }

  /* ------------------------------------------------------------------ the bookmark on a player's card */

  function currentPlayer() {
    const report = DLC.state.report;
    return report && report.player ? report.player : null;
  }

  function placeStar() {
    const box = document.getElementById("profile");
    if (!box) return;
    box.querySelectorAll(".fav-btn").forEach((node) => node.remove());
    const player = currentPlayer();
    if (!player || (DLC.me && DLC.me.account_id === player.account_id)) return; // you are not on your own list
    const button = el("button", { class: "fav-btn", type: "button", onclick: () => openDialog(subjectOf(player)) },
      icon("bookmark"));
    box.append(button);
    updateStar();
    if (saved.list === null && !saved.loading) load();
  }

  function subjectOf(player) {
    return { account_id: player.account_id, name: player.name, avatar: player.avatar };
  }

  function updateStar() {
    const button = document.querySelector("#profile .fav-btn");
    const player = currentPlayer();
    if (!button || !player) return;
    const fav = find(player.account_id);
    const name = player.name || `Player ${player.account_id}`;
    button.setAttribute("aria-pressed", String(!!fav));
    button.setAttribute("aria-label", fav ? `Saved: ${name}. Change group or remove` : `Save ${name} to your saved players`);
    button.title = fav ? `Saved in ${GROUPS[fav.group].label.toLowerCase()}. Click to change or remove.` : "Save this player";
  }

  /* ------------------------------------------------------------------ the save window */

  const dialog = () => $("#fav-dialog");

  function openDialog(who) {
    subject = who;
    const existing = find(who.account_id);
    const name = who.name || `Player ${who.account_id}`;
    $("#fav-title").textContent = existing ? "Saved player" : "Save player";
    $("#fav-sub").textContent = name;
    $("#fav-avatar").replaceChildren(portrait(who.avatar, name, who.account_id));
    $("#fav-nick").value = existing && existing.nickname ? existing.nickname : "";
    const group = existing ? existing.group : "friend";
    dialog().querySelectorAll('input[name="group"]').forEach((radio) => { radio.checked = radio.value === group; });
    $("#fav-remove").hidden = !existing;
    $("#fav-error").hidden = true;
    $("#fav-save").disabled = false;
    $("#fav-save").textContent = existing ? "Save changes" : "Save";
    dialog().showModal();
    const checked = dialog().querySelector('input[name="group"]:checked');
    if (checked) checked.focus();
  }

  function showDialogError(message) {
    const box = $("#fav-error");
    box.textContent = message;
    box.hidden = false;
  }

  async function submitDialog(event) {
    event.preventDefault();
    if (!subject) return;
    const group = (dialog().querySelector('input[name="group"]:checked') || {}).value || "friend";
    const existing = find(subject.account_id);
    $("#fav-save").disabled = true;
    try {
      const body = await getJson(`/api/favorites/${subject.account_id}`, jsonOptions("PUT", {
        group,
        nickname: $("#fav-nick").value,
        name: subject.name || null,
        avatar: subject.avatar || null,
      }));
      adopt(body);
      dialog().close();
      const label = subject.name || `Player ${subject.account_id}`;
      DLC.toast(existing ? `Updated ${label}.` : `Saved ${label}. Group: ${GROUPS[group].single}.`, "good");
    } catch (error) {
      showDialogError(error.message);
      $("#fav-save").disabled = false;
    }
  }

  async function removeFromDialog() {
    if (!subject) return;
    $("#fav-remove").disabled = true;
    try {
      const body = await getJson(`/api/favorites/${subject.account_id}`, jsonOptions("DELETE"));
      adopt(body);
      dialog().close();
      DLC.toast(`Removed ${subject.name || `player ${subject.account_id}`} from your saved players.`);
    } catch (error) {
      showDialogError(error.message);
    } finally {
      $("#fav-remove").disabled = false;
    }
  }

  /* ------------------------------------------------------------------ the Saved page */

  function groupMeta(fav) {
    const info = GROUPS[fav.group] || GROUPS.other;
    return el("span", { class: "saved-group" }, icon(info.icon), info.single);
  }

  function card(fav, options) {
    const title = options && options.title ? options.title : shownName(fav);
    const real = fav.nickname && fav.name && fav.nickname !== fav.name ? fav.name : null;
    const seen = fav.seen_at ? `Analysed ${timeAgo(fav.seen_at)}` : "Not analysed yet";
    return el("div", { class: `saved-card${options && options.isMe ? " is-me" : ""}`, role: "listitem" },
      el("button", { class: "saved-open", type: "button", "aria-label": `Analyse ${title}`,
        onclick: () => DLC.analysePlayer(String(fav.account_id)) },
        portrait(fav.avatar, title, fav.account_id),
        el("span", { class: "saved-text" },
          el("span", { class: "saved-name", text: title }),
          el("span", { class: "saved-meta" },
            options && options.isMe ? el("span", { class: "saved-group" }, icon("pulse"), "You") : groupMeta(fav),
            real ? el("span", { text: real }) : null,
            options && options.isMe ? null : el("span", { text: seen })))),
      options && options.isMe ? null
        : el("div", { class: "saved-actions" },
          el("button", { class: "icon-btn", type: "button", title: `Edit ${title}`, "aria-label": `Edit ${title}`,
            onclick: () => openDialog({ account_id: fav.account_id, name: fav.name, avatar: fav.avatar }) },
            icon("sliders"))));
  }

  function renderChips(list) {
    const box = $("#saved-groups");
    const present = Object.keys(GROUPS).filter((g) => list.some((f) => f.group === g));
    if (present.length < 2) {
      box.hidden = true;
      saved.filter = "";
      return;
    }
    if (saved.filter && !present.includes(saved.filter)) saved.filter = "";
    const chip = (group, label, iconName) => el("button", {
      type: "button", class: "type-chip", "aria-pressed": String(saved.filter === group),
      onclick: () => { saved.filter = saved.filter === group ? "" : group; renderPage(); },
    }, icon(iconName), label);
    box.replaceChildren(chip("", "All", "grid"), ...present.map((g) => chip(g, GROUPS[g].label, GROUPS[g].icon)));
    box.hidden = false;
  }

  function renderMe() {
    const box = $("#saved-me");
    const me = DLC.me;
    if (!me) { box.replaceChildren(); return; }
    box.replaceChildren(el("div", { class: "saved-grid", role: "list", "aria-label": "Your account" },
      card({ account_id: me.account_id, name: me.name, avatar: me.avatar, nickname: null, group: "other", seen_at: null },
        { isMe: true, title: me.name || "You" })));
  }

  function renderPage() {
    renderMe();
    const grid = $("#saved-grid");
    const empty = $("#saved-empty");
    const status = $("#saved-state");
    const count = $("#saved-count");

    if (saved.error) {
      grid.replaceChildren();
      empty.hidden = true;
      count.textContent = "";
      $("#saved-groups").hidden = true;
      status.hidden = false;
      status.replaceChildren(el("div", { class: "state" },
        el("span", { class: "ic-chip bad" }, icon("alert")),
        el("h2", { text: "Saved players aren't available" }),
        el("p", { text: saved.error.message }),
        el("div", { class: "state-actions" },
          el("button", { class: "btn btn-primary", type: "button", onclick: load }, icon("refresh"), "Try again"))));
      return;
    }
    status.hidden = true;
    status.replaceChildren();
    if (saved.list === null) {
      count.textContent = "Loading saved players";
      return;
    }
    renderChips(saved.list);
    const shown = saved.filter ? saved.list.filter((f) => f.group === saved.filter) : saved.list;
    empty.hidden = saved.list.length > 0;
    grid.replaceChildren(...shown.map((fav) => card(fav)));
    count.textContent = !saved.list.length ? ""
      : shown.length === saved.list.length ? `${saved.list.length} saved ${saved.list.length === 1 ? "player" : "players"}`
        : `${shown.length} of ${saved.list.length} saved players`;
  }

  /* ------------------------------------------------------------------ wiring */

  const form = $("#fav-form");
  form.addEventListener("submit", submitDialog);
  $("#fav-remove").addEventListener("click", removeFromDialog);
  $("#fav-cancel").addEventListener("click", () => dialog().close());
  dialog().addEventListener("click", (event) => { if (event.target === dialog()) dialog().close(); }); // the backdrop
  document.addEventListener("lodestar:me", () => { placeStar(); if (onSavedPage()) renderPage(); });

  DLC.saveDialog = openDialog; // the search box on the Saved page opens the same window

  DLC.register("saved", {
    render() { placeStar(); },
    onRoute(route) {
      if (route.page === "saved") { renderPage(); load(); }
    },
  });
})();
