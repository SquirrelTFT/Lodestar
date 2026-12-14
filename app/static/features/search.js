/* Lodestar: find a player by name.
   Type a Steam name in the top search box (or in the box on the Saved page) and the matches appear underneath, best
   guess first. In the top box a match opens that player; on the Saved page it opens the save window instead.
   Matching happens on the Deadlock API's own player search, through this app's server. */
(() => {
  "use strict";
  const DLC = window.DLC;
  const { $, el, icon, portrait, getJson, fmtInt } = DLC;

  const DEBOUNCE_MS = 350; // wait for a pause in typing, so one name is one search and not one per letter
  const MIN_CHARS = 3;

  /**
   * A search box that suggests players.
   * - input: the text field. host: the element the list hangs from (it must be position: relative).
   * - onPick(player): what choosing a match does.
   * - resolveIds: also look up pasted ids and links (the Saved page needs the player's name and picture for those).
   */
  function createPicker({ input, host, onPick, resolveIds }) {
    const listId = `${input.id}-results`;
    const status = el("p", { class: "pick-status", role: "status" });
    const list = el("div", { class: "pick-list", role: "listbox", id: listId, "aria-label": "Players found" });
    const more = el("div", { class: "pick-more" });
    const panel = el("div", { class: "pick-panel" }, status, list, more);
    panel.hidden = true;
    host.append(panel);

    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", listId);

    let results = [];
    let info = null; // the server's last answer
    let failure = null;
    let active = -1;
    let loading = false;
    let lastText = "";
    let lastInactive = false;
    let seq = 0; // answers that arrive after a newer search began are ignored
    let timer = 0;

    const isOpen = () => !panel.hidden;

    function open() {
      panel.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }

    function close() {
      clearTimeout(timer);
      seq += 1;
      loading = false;
      panel.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function worthSearching(text) {
      if (!text) return false;
      if (DLC.looksLikeId(text)) return resolveIds;
      return text.length >= MIN_CHARS;
    }

    function schedule() {
      clearTimeout(timer);
      const text = input.value.trim();
      if (!worthSearching(text)) {
        close();
        return;
      }
      timer = setTimeout(() => run(text, false), DEBOUNCE_MS);
    }

    async function run(text, inactive) {
      clearTimeout(timer);
      const mine = ++seq;
      lastText = text;
      lastInactive = inactive;
      loading = true;
      failure = null;
      results = [];
      active = -1;
      render();
      open();
      try {
        const query = `q=${encodeURIComponent(text)}${inactive ? "&inactive=true" : ""}`;
        const body = await getJson(`/api/search/players?${query}`);
        if (mine !== seq) return;
        info = body;
        results = Array.isArray(body.results) ? body.results : [];
        active = results.length ? 0 : -1;
      } catch (error) {
        if (mine !== seq) return;
        info = null;
        failure = error;
      }
      loading = false;
      render();
    }

    /* ---------------------------------------------------------------- drawing */

    function statusText() {
      if (loading) return `Searching for “${lastText}”`;
      if (failure) return failure.message;
      if (!info) return "";
      if (!results.length) {
        return info.inactive_included
          ? `No players match “${info.query}”. Check the spelling, or paste their Steam link or ID.`
          : `No recently active players match “${info.query}”.`;
      }
      if (info.kind === "id") return "Player with this ID";
      if (info.from_link) return `Custom Steam links can't be read directly, so this searched for “${info.query}”.`;
      return `Players matching “${info.query}”`;
    }

    function moreButtons() {
      if (failure && !loading) {
        return [el("button", { class: "pick-link", type: "button", onclick: () => retry(lastInactive) }, icon("refresh"), "Try again")];
      }
      if (!loading && info && info.kind === "name" && !info.inactive_included) {
        return [el("button", { class: "pick-link", type: "button", onclick: () => retry(true) },
          "Include players with no recent games")];
      }
      return [];
    }

    function retry(inactive) {
      input.focus(); // before the button that was clicked is replaced, so focus doesn't fall off the page
      run(lastText, inactive);
    }

    function tag(result) {
      if (result.is_me) return el("span", { class: "tag you" }, "You");
      if (result.saved_group) return el("span", { class: "tag saved" }, icon("bookmark"), "Saved");
      return null;
    }

    function rankBit(result) {
      if (!result.rank) return null;
      const image = DLC.isWebUrl(result.rank_image)
        ? el("img", { class: "pick-rank", src: result.rank_image, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" })
        : icon("trophy");
      if (image.tagName === "IMG") image.addEventListener("error", () => image.remove(), { once: true });
      return el("span", { class: "pick-rank-text" }, image, result.rank);
    }

    function optionRow(result, index) {
      const name = result.name || `Player ${result.account_id}`;
      const games = result.games_30d;
      const details = [
        result.nickname ? el("span", { text: `Saved as ${result.nickname}` }) : null,
        result.real_name ? el("span", { text: result.real_name }) : null,
        result.country ? el("span", { text: result.country }) : null,
        typeof games === "number" ? el("span", { text: `${fmtInt(games)} ${games === 1 ? "game" : "games"} in 30 days` }) : null,
      ];
      return el("div", {
        class: "pick-row", role: "option", id: `${listId}-${index}`, "aria-selected": "false",
        onclick: () => choose(index),
        onmousemove: () => { if (active !== index) { active = index; markActive(false); } },
      },
      portrait(result.avatar, name, result.account_id),
      el("span", { class: "pick-text" },
        el("span", { class: "pick-name", text: name }),
        el("span", { class: "pick-sub" }, ...details)),
      el("span", { class: "pick-side" }, rankBit(result), tag(result)));
    }

    function markActive(scroll) {
      const rows = Array.from(list.children);
      rows.forEach((row, i) => row.setAttribute("aria-selected", String(i === active)));
      if (active >= 0 && rows[active]) {
        input.setAttribute("aria-activedescendant", rows[active].id);
        if (scroll) rows[active].scrollIntoView({ block: "nearest" });
      } else {
        input.removeAttribute("aria-activedescendant");
      }
    }

    function render() {
      list.replaceChildren(...results.map(optionRow));
      list.hidden = !results.length;
      list.setAttribute("aria-busy", String(loading));
      status.textContent = statusText();
      status.classList.toggle("is-error", !!failure && !loading);
      more.replaceChildren(...moreButtons());
      markActive(false);
    }

    /* ---------------------------------------------------------------- choosing */

    function choose(index) {
      const result = results[index];
      if (!result) return;
      close();
      onPick(result);
    }

    input.addEventListener("input", schedule);

    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (!results.length) return;
        event.preventDefault();
        if (!isOpen()) open();
        const step = event.key === "ArrowDown" ? 1 : -1;
        active = (active + step + results.length) % results.length;
        markActive(true);
      } else if (event.key === "Enter") {
        // A highlighted match wins, but only while the box still says what was searched for.
        if (isOpen() && active >= 0 && results[active] && input.value.trim() === lastText) {
          event.preventDefault();
          choose(active);
        }
      } else if (event.key === "Escape" && isOpen()) {
        event.preventDefault();
        close();
      }
    });

    // Clicking inside the list must not take focus from the box, or the list would close before the click lands.
    panel.addEventListener("mousedown", (event) => {
      if (!event.target.closest("button")) event.preventDefault();
    });
    host.addEventListener("focusout", (event) => {
      // Tabbing to something else closes the list. (No next element means a button was removed or the window lost
      // focus: leave the list alone, a click elsewhere closes it.)
      const next = event.relatedTarget;
      if (next && next !== input && !panel.contains(next)) close();
    });
    document.addEventListener("pointerdown", (event) => {
      if (isOpen() && !host.contains(event.target)) close();
    });

    return {
      /** Search now, without waiting for a pause in typing. */
      search(text) {
        const wanted = String(text || "").trim();
        if (worthSearching(wanted)) run(wanted, false);
        else if (wanted) {
          failure = null;
          info = null;
          results = [];
          loading = false;
          lastText = wanted;
          render();
          status.textContent = `Type at least ${MIN_CHARS} characters to search by name.`;
          open();
        }
      },
      close,
    };
  }

  /* ------------------------------------------------------------------ the top search box */

  const topInput = $("#player");
  let picked = null; // the match last chosen, so pressing Analyse again re-analyses them instead of searching again

  const top = createPicker({
    input: topInput,
    host: $("#search"),
    resolveIds: false,
    onPick(player) {
      const text = player.name || String(player.account_id);
      picked = { text, id: player.account_id };
      DLC.analysePlayer(String(player.account_id));
      topInput.value = text;
    },
  });

  DLC.lookup = {
    /** The search form hands over anything that isn't an id or profile link. */
    wants: (value) => !DLC.looksLikeId(value),
    submit() {
      const text = topInput.value.trim();
      if (!text) return;
      if (picked && picked.text === text) {
        DLC.analysePlayer(String(picked.id));
        topInput.value = text;
        return;
      }
      top.search(text);
    },
  };

  /* ------------------------------------------------------------------ the box on the Saved page */

  const findForm = $("#saved-find");
  const findInput = $("#saved-find-input");
  const find = createPicker({
    input: findInput,
    host: findForm,
    resolveIds: true,
    onPick(player) {
      findInput.value = "";
      if (player.is_me) {
        DLC.toast("That's your own account. It is always shown at the top of this page.");
        return;
      }
      if (DLC.saveDialog) DLC.saveDialog({ account_id: player.account_id, name: player.name, avatar: player.avatar });
    },
  });
  findForm.addEventListener("submit", (event) => {
    event.preventDefault();
    find.search(findInput.value);
  });
})();
