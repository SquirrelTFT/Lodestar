/* Lodestar: sign in with Steam.
   Steam only says which account signed in (the server checks that message with Steam before believing it). It
   unlocks nothing the Deadlock API does not already share; what it gives you is a one-click "My stats" and a
   "You" mark. In the app window, Steam opens in your normal browser (this window has no address bar to check
   the page you type a password into) and this window waits, asking the server every second or two. In a
   normal browser tab it simply goes to Steam and comes back. */
(() => {
  "use strict";
  const DLC = window.DLC;
  const { $, el, icon, portrait, getJson } = DLC;

  const POLL_MS = 1500;
  const GIVE_UP_MS = 5 * 60 * 1000;

  let waiting = null; // { timer, startedAt } while a sign-in is open in the other browser

  /* ------------------------------------------------------------------ small notices */

  function toast(message, tone) {
    let box = document.getElementById("toasts");
    if (!box) {
      box = el("div", { id: "toasts", class: "toasts" });
      document.body.append(box);
    }
    const note = el("div", { class: `toast ${tone || ""}`.trim(), role: "status" }, message);
    while (box.children.length >= 3) box.firstElementChild.remove(); // never a tall pile of old notices
    box.append(note);
    setTimeout(() => note.remove(), 5500);
    $("#account-status").textContent = message;
  }
  DLC.toast = toast;

  /* ------------------------------------------------------------------ drawing */

  const mine = () => DLC.me;
  const myName = () => (mine() && mine().name) || "You";

  function drawHeader() {
    const me = mine();
    $("#signin").hidden = !!me || !!waiting;
    $("#signin-wait").hidden = !waiting;
    $("#signed").hidden = !me;
    if (me) {
      $("#account-avatar").replaceChildren(portrait(me.avatar, myName(), me.account_id));
      $("#account-name").textContent = myName();
      $("#account-btn").setAttribute("aria-label", `${myName()}, your account menu`);
    } else {
      closeMenu();
    }
  }

  function drawLanding() {
    const box = document.getElementById("landing-account");
    if (!box) return;
    const me = mine();
    if (me) {
      box.replaceChildren(
        el("button", { class: "btn btn-primary", type: "button", onclick: analyseMe },
          portrait(me.avatar, myName(), me.account_id), "Analyse my games"),
        el("p", { class: "la-hint", text: me.name ? `Signed in as ${me.name}.` : "Signed in with Steam." }));
    } else {
      box.replaceChildren(
        el("button", { class: "btn btn-ghost", type: "button", disabled: waiting ? "" : null, onclick: startSignIn },
          icon("login"), waiting ? "Waiting for Steam" : "Sign in with Steam"),
        el("p", { class: "la-hint", text: "Sign in to open your own stats in one click, and to keep friends and pro players handy." }));
    }
  }

  function markYou(report) {
    const box = document.getElementById("profile");
    if (!box) return;
    box.querySelectorAll(".tag.you").forEach((node) => node.remove());
    const me = mine();
    if (!me || !report || !report.player || report.player.account_id !== me.account_id) return;
    // The analysis knows the name and picture; keep the header in step without another request.
    if (report.player.name && report.player.name !== me.name) me.name = report.player.name;
    if (report.player.avatar && report.player.avatar !== me.avatar) me.avatar = report.player.avatar;
    drawHeader();
    drawLanding();
    const sub = box.querySelector(".profile-sub");
    if (sub) sub.append(el("span", { class: "tag you", title: "This is your signed-in account" }, "You"));
  }

  function setMe(body) {
    DLC.me = body && body.signed_in ? body : null;
    drawHeader();
    drawLanding();
    markYou(DLC.state.report);
    document.dispatchEvent(new CustomEvent("lodestar:me"));
  }

  /* ------------------------------------------------------------------ account menu */

  function closeMenu(returnFocus) {
    const menu = document.getElementById("account-menu");
    if (!menu || menu.hidden) return;
    menu.hidden = true;
    $("#account-btn").setAttribute("aria-expanded", "false");
    if (returnFocus) $("#account-btn").focus();
  }

  function toggleMenu() {
    const menu = $("#account-menu");
    const open = menu.hidden;
    menu.hidden = !open;
    $("#account-btn").setAttribute("aria-expanded", String(open));
  }

  /* ------------------------------------------------------------------ actions */

  function analyseMe() {
    closeMenu();
    if (mine()) DLC.analysePlayer(String(mine().account_id));
  }

  async function refresh() {
    const body = await getJson("/api/me");
    setMe(body);
    return body;
  }

  function stopWaiting() {
    if (waiting) clearInterval(waiting.timer);
    waiting = null;
    drawHeader();
    drawLanding();
  }

  async function checkOnce() {
    if (!waiting) return;
    let body;
    try { body = await getJson("/api/me"); } catch { return; }
    if (!waiting) return;
    if (body.signed_in) {
      stopWaiting();
      setMe(body);
      signedIn();
    } else if (body.error) {
      stopWaiting();
      setMe(body);
      toast(body.error, "bad");
    } else if (Date.now() - waiting.startedAt > GIVE_UP_MS) {
      stopWaiting();
      toast("Steam sign-in timed out. Try again when you're ready.", "bad");
    }
  }

  function signedIn() {
    toast(`Signed in${mine() && mine().name ? ` as ${mine().name}` : ""}.`, "good");
    if (!DLC.state.report && mine()) analyseMe();
  }

  async function startSignIn() {
    if (waiting) return;
    let reply;
    try {
      reply = await getJson("/api/auth/steam/start", { method: "POST" });
    } catch (error) {
      toast(error.message, "bad");
      return;
    }
    if (reply.opened) {
      waiting = { startedAt: Date.now(), timer: setInterval(checkOnce, POLL_MS) };
      drawHeader();
      drawLanding();
      toast("Steam is open in your browser. Finish signing in there, then come back here.");
    } else {
      location.assign(reply.url); // a normal tab: go to Steam, and Steam sends you back
    }
  }

  async function signOut() {
    closeMenu();
    try {
      await getJson("/api/auth/signout", { method: "POST" });
    } catch (error) {
      toast(error.message, "bad");
      return;
    }
    setMe(null);
    toast("Signed out.");
  }

  /* ------------------------------------------------------------------ your data
     Download everything Lodestar keeps for you, or delete it. Deleting takes two deliberate steps, and the safe choice is
     the one already focused. */

  const dataDialog = () => {
    let box = document.getElementById("data-dialog");
    if (!box) {
      box = el("dialog", { id: "data-dialog", class: "dialog", "aria-labelledby": "data-title" });
      box.addEventListener("click", (event) => { if (event.target === box) box.close(); }); // a click on the backdrop
      document.body.append(box);
    }
    return box;
  };

  function dataHead(title, sub) {
    return el("div", { class: "dlg-head" },
      el("span", { class: "ic-chip" }, icon("shield")),
      el("div", null, el("h2", { id: "data-title", text: title }), el("p", { class: "dlg-sub", text: sub })));
  }

  function showData() {
    const box = dataDialog();
    box.replaceChildren(
      dataHead("Your data", "What Lodestar keeps for you"),
      el("p", { class: "dlg-text" },
        "Lodestar remembers the players you saved, your goals, your saved match history and anything you wrote, so they are there next time. " +
        "You can download a copy as a file, or delete all of it."),
      el("p", { id: "data-status", class: "dlg-text", role: "status" }),
      el("div", { class: "dlg-actions" },
        el("button", { class: "btn btn-ghost btn-danger", type: "button", onclick: showConfirm }, "Delete my data"),
        el("span", { class: "grow" }),
        el("button", { class: "btn btn-ghost", type: "button", onclick: () => box.close() }, "Close"),
        el("a", { class: "btn btn-primary", href: "/api/me/export", download: "lodestar-my-data.json" }, icon("download"), "Download my data")));
    if (!box.open) box.showModal();
  }

  function showConfirm() {
    const box = dataDialog();
    const keep = el("button", { class: "btn btn-primary", type: "button", onclick: showData }, "Keep my data");
    box.replaceChildren(
      dataHead("Delete everything?", "This can't be undone"),
      el("p", { class: "dlg-text" },
        "This removes your saved players, goals, saved match history and notes from Lodestar. Anyone signed in with Steam is signed out. " +
        "If you want a copy first, go back and download it."),
      el("p", { id: "data-status", class: "dlg-error", role: "alert" }),
      el("div", { class: "dlg-actions" },
        el("button", { class: "btn btn-ghost btn-danger", type: "button", onclick: deleteAll }, "Yes, delete everything"),
        el("span", { class: "grow" }),
        keep));
    keep.focus();
  }

  async function deleteAll(event) {
    const button = event.currentTarget;
    const status = document.getElementById("data-status");
    button.disabled = true;
    try {
      await getJson("/api/me/data", { method: "DELETE" });
    } catch (error) {
      button.disabled = false;
      status.textContent = error.message;
      return;
    }
    dataDialog().close();
    DLC.me = null;
    toast("Your data was deleted.", "good");
    setTimeout(() => location.assign("/?splash=0"), 900); // start clean: nothing of theirs is left on the page
  }

  function wireData() {
    const foot = document.querySelector(".foot-version");
    if (foot) foot.append(" ", el("button", { class: "link-btn", type: "button", onclick: showData }, "Your data"));
    const menu = document.getElementById("account-menu");
    const out = document.getElementById("menu-signout");
    if (menu && out) {
      menu.insertBefore(el("button", { class: "menu-item", type: "button", onclick: () => { closeMenu(); showData(); } },
        icon("shield"), "Your data"), out);
    }
  }

  /* ------------------------------------------------------------------ wiring */

  $("#signin").addEventListener("click", startSignIn);
  $("#signin-cancel").addEventListener("click", () => { stopWaiting(); });
  $("#account-btn").addEventListener("click", toggleMenu);
  $("#menu-mine").addEventListener("click", analyseMe);
  $("#menu-signout").addEventListener("click", signOut);
  document.addEventListener("click", (event) => {
    if (!event.target.closest("#signed")) closeMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMenu(true);
  });
  window.addEventListener("focus", checkOnce); // back from the other browser: look straight away
  $("#account-menu").addEventListener("click", (event) => {
    if (event.target.closest("a")) closeMenu();
  });

  wireData();
  DLC.register("account", { render: markYou });

  drawLanding();
  const cameBack = new URLSearchParams(location.search).get("signed_in") === "1";
  refresh().then((body) => {
    if (cameBack) {
      try {
        const query = new URLSearchParams(location.search);
        query.delete("signed_in");
        const rest = query.toString();
        history.replaceState(null, "", `${location.pathname}${rest ? `?${rest}` : ""}${location.hash}`);
      } catch { /* ignore */ }
      if (body.signed_in) signedIn();
    }
    if (body.error) toast(body.error, "bad");
  }).catch(() => { /* the page shows its own can't-reach-the-app message when it needs the server */ });
})();
