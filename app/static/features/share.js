/* Share tab: two cards you can post (a user card for your overall play and a report card for one hero),
   and a stream overlay address for OBS. The pictures are drawn on a canvas in the browser. Nothing is
   uploaded anywhere. */
(() => {
  "use strict";
  const { $, el, icon, portrait, gradeWork } = window.DLC;
  const BRAND = (window.DLC.brand && window.DLC.brand.name) || "Lodestar";

  const W = 1200;
  const H = 630;
  const SCALE = 2; // draw at twice the size so the saved picture stays sharp
  const ORDER = ["deaths", "net_worth", "last_hits", "accuracy", "kills", "assists", "denies", "win_rate"];
  const C = {
    ink: "#060a17", panel: "#0d1530", panel2: "#121c3d", panel3: "#19254d", line: "#1e2b55", line2: "#2c3b6c",
    text: "#eef1fb", muted: "#97a3c7", maroon: "#8c2234", gold: "#e2b04a",
    good: "#45cf9f", goodSoft: "rgba(69, 207, 159, 0.18)", steel: "#8fb1f5", steelSoft: "rgba(108, 147, 234, 0.2)",
    bad: "#ff8d9b", badSoft: "rgba(229, 86, 106, 0.22)",
  };
  const DISPLAY = '"Big Shoulders Display", "Bahnschrift", "Arial Narrow", sans-serif';
  const BODY = '"Figtree", "Segoe UI", system-ui, sans-serif';

  const MEANING = {
    A: (b) => `Well above a typical ${b} player`,
    B: (b) => `Above a typical ${b} player`,
    C: (b) => `Typical for ${b}`,
    D: (b) => `Below a typical ${b} player`,
    F: (b) => `Well below a typical ${b} player`,
  };

  const ui = { overlayGoal: true, overlayLarge: false, heroId: null, report: null };

  /* ------------------------------------------------------------------ drawing helpers */

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
  }

  function write(ctx, str, x, y, { font, color, align = "left", max } = {}) {
    ctx.font = font;
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.textBaseline = "alphabetic";
    let text = String(str);
    if (max && ctx.measureText(text).width > max) {
      while (text.length > 1 && ctx.measureText(`${text}...`).width > max) text = text.slice(0, -1);
      text = `${text.trimEnd()}...`;
    }
    ctx.fillText(text, x, y);
  }

  /** Largest font size (down to a floor) at which the text fits the width. */
  function fitSize(ctx, str, weight, family, start, floor, width) {
    let size = start;
    while (size > floor) {
      ctx.font = `${weight} ${size}px ${family}`;
      if (ctx.measureText(str).width <= width) break;
      size -= 2;
    }
    return size;
  }

  function wrap(ctx, str, width, font) {
    ctx.font = font;
    const lines = [];
    let line = "";
    for (const word of String(str).split(/\s+/)) {
      const next = line ? `${line} ${word}` : word;
      if (line && ctx.measureText(next).width > width) {
        lines.push(line);
        line = word;
      } else {
        line = next;
      }
    }
    if (line) lines.push(line);
    return lines;
  }

  const gradeStyle = (grade) =>
    grade === "A" || grade === "B" ? { fg: C.good, bg: C.goodSoft }
    : grade === "C" ? { fg: C.steel, bg: C.steelSoft }
    : grade ? { fg: C.bad, bg: C.badSoft }
    : { fg: C.muted, bg: "rgba(151, 163, 199, 0.14)" };

  function deltaText(row) {
    if (row.note === "no_clear_gap") return "No clear gap";
    if (row.note === "too_few_games") return "Too few games";
    if (row.delta_pct === null || row.delta_pct === undefined) return "";
    const n = Math.round(Math.abs(row.delta_pct) * 100);
    if (n < 5) return "About typical";
    return `${n}% ${row.delta_pct > 0 ? "better" : "worse"}`;
  }

  const imageCache = new Map();

  /** Load a picture for the canvas. Resolves to null if it cannot be used, so the card falls back to a letter. */
  function loadImage(url) {
    if (!window.DLC.isWebUrl(url)) return Promise.resolve(null);
    if (!imageCache.has(url)) {
      imageCache.set(url, new Promise((resolve) => {
        const img = new Image();
        const timer = setTimeout(() => resolve(null), 4000);
        img.crossOrigin = "anonymous"; // without this the picture would block saving the card
        img.onload = () => { clearTimeout(timer); resolve(img); };
        img.onerror = () => { clearTimeout(timer); resolve(null); };
        img.src = url;
      }));
    }
    return imageCache.get(url);
  }

  /** Fill a box with a picture, cropping the overflow. focusY picks how high to look (0 top, 1 bottom). */
  function drawCover(ctx, img, x, y, w, h, focusY = 0.3) {
    const scale = Math.max(w / img.width, h / img.height);
    const sw = w / scale;
    const sh = h / scale;
    const sx = (img.width - sw) / 2;
    const sy = (img.height - sh) * focusY;
    ctx.drawImage(img, sx, sy, sw, sh, x, y, w, h);
  }

  /* ------------------------------------------------------------------ the two cards */

  /** What to write on a card. The user card and a hero card use the same drawing, with different words. */
  function userSpec(report) {
    const card = report.user_card;
    const player = report.player || {};
    const bracket = (report.compare && report.compare.bracket) || player.bracket || "your rank";
    const name = player.name || `Player ${player.account_id || ""}`.trim();
    const s = card.stats || {};
    return {
      kind: "user",
      name,
      sub: player.rank || bracket,
      avatarUrl: player.avatar,
      avatarSize: 76,
      overall: card.overall,
      overallTitle: "Overall grade",
      noun: bracket,
      stats: [
        { value: s.win_rate, label: "Win rate", fmt: (v) => `${Math.round(v * 100)}%` },
        { value: s.kda, label: "KDA ratio", fmt: (v) => Number(v).toFixed(1) },
        { value: s.games || report.window.games_used, label: "Games", fmt: String },
      ],
      rightTitle: `You against typical ${bracket} players`,
      rightSub: `Your last ${report.window.games_used} games, on the same heroes`,
      rows: card.grades,
      strongest: card.strongest,
      weakest: card.weakest,
      nothing: `Nothing stands out yet. You play like a typical ${bracket} player.`,
      bracket,
    };
  }

  function heroSpec(report, card) {
    const player = report.player || {};
    const bracket = (report.compare && report.compare.bracket) || player.bracket || "your rank";
    const hero = card.hero.name;
    const s = card.stats || {};
    return {
      kind: "hero",
      name: hero,
      sub: player.name || `Player ${player.account_id || ""}`.trim(),
      avatarUrl: card.hero.icon,
      avatarSize: 96,
      overall: card.overall,
      overallTitle: "Hero grade",
      noun: `${bracket} ${hero}`,
      stats: [
        { value: s.win_rate, label: "Win rate", fmt: (v) => `${Math.round(v * 100)}%` },
        { value: s.kda, label: "KDA ratio", fmt: (v) => Number(v).toFixed(1) },
        { value: s.games, label: "Games", fmt: String },
      ],
      rightTitle: `You against typical ${bracket} ${hero} players`,
      rightSub: s.games < 15 ? `${s.games} games on ${hero}, a small sample` : `Your last ${s.games} games on ${hero}`,
      rows: card.grades,
      strongest: card.strongest,
      weakest: card.weakest,
      nothing: `Nothing stands out yet. You play ${hero} like a typical ${bracket} player.`,
      bracket,
    };
  }

  function drawCard(canvas, spec, images) {
    const ctx = canvas.getContext("2d");
    const bracket = spec.bracket;
    ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    ctx.clearRect(0, 0, W, H);

    ctx.fillStyle = C.ink;
    ctx.fillRect(0, 0, W, H);
    roundRect(ctx, 24, 24, W - 48, H - 48, 28);
    ctx.fillStyle = C.panel;
    ctx.fill();
    ctx.save();
    roundRect(ctx, 24, 24, W - 48, H - 48, 28);
    ctx.clip();
    ctx.fillStyle = C.maroon;
    ctx.fillRect(24, 24, W - 48, 9);
    ctx.restore();
    roundRect(ctx, 24.5, 24.5, W - 49, H - 49, 28);
    ctx.strokeStyle = C.line;
    ctx.lineWidth = 1;
    ctx.stroke();

    /* left column: who (or which hero), and the grade */
    const size = spec.avatarSize;
    const ay = size > 80 ? 60 : 68;
    const mid = ay + size / 2;
    ctx.save();
    roundRect(ctx, 64, ay, size, size, size > 80 ? 22 : 18);
    ctx.clip();
    if (images.avatar) {
      drawCover(ctx, images.avatar, 64, ay, size, size);
    } else {
      ctx.fillStyle = C.panel3;
      ctx.fillRect(64, ay, size, size);
      write(ctx, (Array.from(spec.name)[0] || "?").toUpperCase(), 64 + size / 2, mid + size * 0.2, { font: `800 ${Math.round(size * 0.58)}px ${DISPLAY}`, color: C.gold, align: "center" });
    }
    ctx.restore();
    const nameX = 64 + size + 20;
    const nameW = 430 - nameX;
    const nameSize = fitSize(ctx, spec.name, 800, DISPLAY, 52, 28, nameW);
    write(ctx, spec.name, nameX, mid + 2, { font: `800 ${nameSize}px ${DISPLAY}`, color: C.text, max: nameW });
    write(ctx, spec.sub, nameX, mid + 32, { font: `700 22px ${BODY}`, color: C.gold, max: nameW });

    const overall = spec.overall;
    roundRect(ctx, 64, 184, 208, 208, 28);
    ctx.fillStyle = C.panel2;
    ctx.fill();
    ctx.strokeStyle = overall ? C.gold : C.line2;
    ctx.lineWidth = 3;
    ctx.stroke();
    write(ctx, overall ? overall.grade : "?", 168, 340, { font: `800 170px ${DISPLAY}`, color: overall ? C.gold : C.muted, align: "center" });
    write(ctx, spec.overallTitle, 64, 430, { font: `700 24px ${BODY}`, color: C.text });
    const meaning = overall ? MEANING[overall.grade](spec.noun) : "Not enough games to grade yet";
    wrap(ctx, meaning, 330, `500 20px ${BODY}`).slice(0, 2).forEach((line, i) => write(ctx, line, 64, 460 + i * 26, { font: `500 20px ${BODY}`, color: C.muted }));

    const statY = 540;
    spec.stats.forEach((st, i) => {
      if (st.value === null || st.value === undefined) return;
      const x = 64 + i * 126;
      write(ctx, st.fmt(st.value), x, statY, { font: `800 40px ${DISPLAY}`, color: C.gold });
      write(ctx, st.label, x, statY + 24, { font: `500 17px ${BODY}`, color: C.muted });
    });

    /* divider */
    ctx.fillStyle = C.line;
    ctx.fillRect(452, 68, 1, H - 136);

    /* right column: one row per skill */
    const x0 = 492;
    const x1 = W - 64;
    const titleSize = fitSize(ctx, spec.rightTitle, 700, BODY, 30, 22, x1 - x0);
    write(ctx, spec.rightTitle, x0, 98, { font: `700 ${titleSize}px ${BODY}`, color: C.text, max: x1 - x0 });
    write(ctx, spec.rightSub, x0, 128, { font: `500 20px ${BODY}`, color: C.muted, max: x1 - x0 });

    const rows = ORDER.map((k) => spec.rows.find((r) => r.key === k)).filter(Boolean);
    const top = 150;
    const rowH = Math.min(54, Math.floor(340 / Math.max(rows.length, 1)));
    rows.forEach((row, i) => {
      const y = top + i * rowH;
      const rmid = y + rowH / 2;
      if (i > 0) {
        ctx.fillStyle = C.line;
        ctx.fillRect(x0, y, x1 - x0, 1);
      }
      const style = gradeStyle(row.grade);
      write(ctx, row.label, x0, rmid + 9, { font: `700 26px ${BODY}`, color: C.text, max: 200 });
      const vs = `${row.you_fmt} vs ${row.expected_fmt}`;
      write(ctx, vs, x0 + 220, rmid + 8, { font: `500 ${fitSize(ctx, vs, 500, BODY, 22, 16, 176)}px ${BODY}`, color: C.muted, max: 176 });
      write(ctx, deltaText(row), x1 - 88, rmid + 8, { font: `700 22px ${BODY}`, color: row.grade && !row.note ? style.fg : C.muted, align: "right" });
      roundRect(ctx, x1 - 66, rmid - 21, 66, 42, 12);
      ctx.fillStyle = style.bg;
      ctx.fill();
      write(ctx, row.grade || "-", x1 - 33, rmid + 12, { font: `800 36px ${DISPLAY}`, color: style.fg, align: "center" });
    });

    /* callouts */
    const callY = 530;
    const half = (x1 - x0) / 2;
    if (spec.strongest || spec.weakest) {
      if (spec.strongest) {
        write(ctx, "Strongest", x0, callY, { font: `500 19px ${BODY}`, color: C.muted });
        write(ctx, `${spec.strongest.label}, ${deltaText(spec.strongest)}`, x0, callY + 30, { font: `700 24px ${BODY}`, color: C.good, max: half - 16 });
      }
      if (spec.weakest) {
        write(ctx, "Work on first", x0 + half, callY, { font: `500 19px ${BODY}`, color: C.muted });
        write(ctx, `${spec.weakest.label}, ${deltaText(spec.weakest)}`, x0 + half, callY + 30, { font: `700 24px ${BODY}`, color: C.bad, max: half - 16 });
      }
    } else {
      write(ctx, spec.nothing, x0, callY + 20, { font: `700 22px ${BODY}`, color: C.text, max: x1 - x0 });
    }

    write(ctx, `${BRAND}. Data from the community Deadlock API, not affiliated with Valve.`, x1, H - 36, { font: `500 14px ${BODY}`, color: C.muted, align: "right" });
  }

  /** Draw once straight away with letters, then again when the picture and fonts are ready. */
  async function paintCard(canvas, spec) {
    const token = (canvas.paintToken = (canvas.paintToken || 0) + 1);
    canvas.width = W * SCALE;
    canvas.height = H * SCALE;
    drawCard(canvas, spec, {});
    const [avatar] = await Promise.all([
      loadImage(spec.avatarUrl),
      document.fonts ? Promise.all([
        document.fonts.load(`800 48px ${DISPLAY}`), document.fonts.load(`700 24px ${BODY}`), document.fonts.load(`500 20px ${BODY}`),
      ]).catch(() => null) : null,
    ]);
    if (token !== canvas.paintToken) return; // a newer card replaced this one
    drawCard(canvas, spec, { avatar });
  }

  const safeName = (name) => String(name || "player").replace(/[^\p{L}\p{N} ._-]/gu, "").trim().slice(0, 40) || "player";

  function toBlob(canvas) {
    return new Promise((resolve, reject) => {
      try {
        canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("empty"))), "image/png");
      } catch (err) {
        reject(err);
      }
    });
  }

  function flash(node, message, bad) {
    node.textContent = message;
    node.classList.toggle("bad", !!bad);
    clearTimeout(node.flashTimer);
    node.flashTimer = setTimeout(() => { node.textContent = ""; }, 4000);
  }

  async function download(canvas, fileName, status) {
    try {
      const blob = await toBlob(canvas);
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: fileName });
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      flash(status, "Saved to your downloads.");
    } catch (_) {
      flash(status, "The browser would not save this picture. Right-click it and choose Save image as instead.", true);
    }
  }

  async function copyImage(canvas, status) {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": toBlob(canvas) })]);
      flash(status, "Copied. Paste it into a post or message.");
    } catch (_) {
      flash(status, "Could not copy the picture. Use Download image instead.", true);
    }
  }

  function cardAlt(title, spec) {
    const parts = [`${title} for ${spec.name}.`];
    if (spec.overall) parts.push(`${spec.overallTitle} ${spec.overall.grade}.`);
    parts.push(spec.rows.filter((r) => r.grade).map((r) => `${r.label} ${r.grade}`).join(", "));
    return parts.join(" ");
  }

  /** The picture, its two buttons and a status line. show() swaps in a different card. */
  function cardParts() {
    const canvas = el("canvas", { class: "rc-canvas", role: "img" });
    const status = el("p", { class: "share-status", role: "status" });
    const state = { fileName: `${BRAND} card.png` };
    const canCopy = !!(navigator.clipboard && window.ClipboardItem);
    const actions = el("div", { class: "share-actions" },
      el("button", { class: "btn btn-primary", type: "button", onclick: () => download(canvas, state.fileName, status) }, icon("download"), "Download image"),
      canCopy ? el("button", { class: "btn btn-ghost", type: "button", onclick: () => copyImage(canvas, status) }, icon("copy"), "Copy image") : null);
    return {
      figure: el("figure", { class: "rc-figure" }, canvas), actions, status,
      show(spec, title, fileName) {
        state.fileName = fileName;
        canvas.setAttribute("aria-label", cardAlt(title, spec));
        paintCard(canvas, spec);
      },
    };
  }

  const USER_NOTES = [
    "A: 15% better than typical or more. B: 8% to 15% better. C: within 8% either way. D: 8% to 20% worse. F: more than 20% worse.",
    "Typical means players at your rank on the same heroes, so a C is what an average player at your rank gets.",
    "The win record is graded the same way, against the typical win rate for your rank on the same heroes. It needs 20 or more games and counts for a quarter of the overall grade.",
    "A skill with too few games to judge gets no grade. The other three quarters of the overall grade are the average of the graded skills. The table above shows what each line is worth.",
  ];
  const HERO_NOTES = [
    "Each skill is graded the same way as on the user card, but using only your games on this hero, against the rank average for this hero.",
    "With 5 to 15 games, most gaps are too small to tell from luck. Those skills show as \"No clear gap\" and get a C. The more games you play on a hero, the more the card can say.",
    "Accuracy is a lifetime average for this hero, so it can be graded even when your recent games are few.",
    "The win record is graded against the typical win rate for this hero at your rank. It needs 20 or more games on the hero and counts for a quarter of the hero grade.",
  ];

  function userCardTile(report) {
    const parts = cardParts();
    const spec = userSpec(report);
    const tile = el("section", { class: "tile share-card", "aria-labelledby": "t-user-card" },
      el("div", { class: "tile-title" },
        el("h2", { id: "t-user-card" }, icon("trophy"), "User card"),
        el("span", { class: "tile-aside", text: `Last ${report.window.games_used} games` })),
      el("p", { class: "lede" }, "Your overall play against your rank, with a grade for each skill. Post it anywhere. It is drawn on this page and never uploaded."),
      parts.figure, parts.actions, parts.status,
      gradeWork(gradeWork.fromCard(report.user_card), { title: "How your overall grade adds up", id: "gw-user", extraNotes: USER_NOTES, notesLabel: "How grades work" }));
    parts.show(spec, "User card", `${BRAND} user card ${safeName(spec.name)}.png`);
    return tile;
  }

  function heroCardTile(report) {
    const cards = report.hero_cards || [];
    const aside = el("span", { class: "tile-aside" });
    const tile = el("section", { class: "tile share-card share-hero", "aria-labelledby": "t-hero-card" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-hero-card" }, icon("hero"), "Hero report card"), aside),
      el("p", { class: "lede" }, "The same grades, but only for one hero, against players at your rank on that hero. Pick the hero you want to show off."));

    if (!cards.length) {
      tile.append(el("p", { class: "share-empty" }, icon("info"), el("span", { text: "A hero needs at least 5 games in your recent matches before it gets a card. Play a few more games on one hero, press Analyse again, and it will show up here." })));
      return tile;
    }

    const parts = cardParts();
    const chosen = () => cards.find((c) => c.hero.hero_id === ui.heroId) || cards[0];
    const buttons = cards.map((c) => {
      const b = el("button", { type: "button", class: "hp-chip", title: `${c.hero.name}, ${c.stats.games} games` },
        portrait(c.hero.icon, c.hero.name, c.hero.hero_id, "sq"),
        el("span", { class: "hp-name", text: c.hero.name }),
        el("span", { class: "hp-games", text: `${c.stats.games} games` }));
      b.addEventListener("click", () => { ui.heroId = c.hero.hero_id; refresh(); });
      return b;
    });
    const picker = el("div", { class: "hero-pick", role: "group", "aria-label": "Hero" }, buttons);
    const work = el("div", { class: "gw-slot" });

    function refresh() {
      const card = chosen();
      ui.heroId = card.hero.hero_id;
      buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(cards[i] === card)));
      aside.textContent = `${card.stats.games} games on ${card.hero.name}`;
      work.replaceChildren(...[gradeWork(gradeWork.fromCard(card), { title: `How the ${card.hero.name} grade adds up`, id: "gw-hero", extraNotes: HERO_NOTES, notesLabel: "How hero grades work" })].filter(Boolean));
      parts.show(heroSpec(report, card), "Hero report card", `${BRAND} ${safeName(card.hero.name)} report card ${safeName(report.player && report.player.name)}.png`);
    }
    refresh();
    tile.append(picker, parts.figure, parts.actions, parts.status, work);
    return tile;
  }

  /* ------------------------------------------------------------------ stream overlay */

  function overlayUrl(report) {
    const q = new URLSearchParams({ player: String(report.player.account_id) });
    if (!ui.overlayGoal) q.set("goal", "0");
    if (ui.overlayLarge) q.set("scale", "1.35");
    const me = window.DLC.me; // the public site gives the signed-in owner a key for their own overlay
    if (me && me.overlay_key && me.account_id === report.player.account_id) q.set("key", me.overlay_key);
    return `${location.origin}/overlay?${q}`;
  }

  async function copyText(text, input, status) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      input.select();
      try {
        document.execCommand("copy");
      } catch (err) {
        flash(status, "Select the address and copy it yourself.", true);
        return;
      }
    }
    flash(status, "Address copied.");
  }

  function overlayTile(report) {
    const url = overlayUrl(report);
    const input = el("input", { class: "share-url", id: "ov-url", type: "text", readonly: true, value: url, onfocus: (e) => e.target.select() });
    const status = el("p", { class: "share-status", role: "status" });
    const frame = el("iframe", { class: "ov-frame", src: url, title: "Overlay preview", loading: "lazy" });
    const stage = el("div", { class: "ov-stage" }, frame);
    const sizeStep = el("li");
    // The preview is only as big as the overlay's card; the OBS size in the steps leaves room around it.
    const sizes = () => (ui.overlayLarge ? { w: 640, h: 700, card: 526 } : { w: 460, h: 520, card: 392 });
    function fit() {
      const s = sizes();
      stage.style.width = `${s.card}px`;
      sizeStep.textContent = `Paste the address above and set the width to ${s.w} and the height to ${s.h}.`;
      try {
        const doc = frame.contentDocument;
        if (doc && doc.documentElement) frame.style.height = `${Math.max(120, Math.ceil(doc.documentElement.scrollHeight) + 8)}px`;
      } catch (_) { /* the page is on another origin, so keep the default height */ }
    }
    frame.addEventListener("load", fit);

    function refresh() {
      const next = overlayUrl(report);
      input.value = next;
      fit();
      frame.src = next;
      normal.setAttribute("aria-pressed", String(!ui.overlayLarge));
      large.setAttribute("aria-pressed", String(ui.overlayLarge));
    }
    const pick = (isLarge, label) => el("button", { type: "button", class: "seg-btn", "aria-pressed": String(ui.overlayLarge === isLarge),
      onclick: () => { ui.overlayLarge = isLarge; refresh(); } }, label);
    const normal = pick(false, "Normal");
    const large = pick(true, "Large");
    const check = el("input", { type: "checkbox", id: "ov-goal", checked: ui.overlayGoal,
      onchange: (e) => { ui.overlayGoal = e.target.checked; refresh(); } });

    fit();
    return el("section", { class: "tile share-overlay", "aria-labelledby": "t-overlay" },
      el("div", { class: "tile-title" }, el("h2", { id: "t-overlay" }, icon("share"), "Stream overlay")),
      el("p", { class: "lede" }, "Show this sitting's record, your streak and your goal on stream. It refreshes on its own about once a minute."),
      el("div", { class: "ov-side" },
        el("div", { class: "share-field" },
          el("label", { for: "ov-url" }, "Overlay address"),
          el("div", { class: "share-copy" },
            input,
            el("button", { class: "btn btn-ghost", type: "button", onclick: () => copyText(input.value, input, status) }, icon("copy"), "Copy"))),
        status,
        el("div", { class: "ov-options" },
          el("label", { class: "ov-check", for: "ov-goal" }, check, el("span", null, "Show my goal")),
          el("div", { class: "seg", role: "group", "aria-label": "Overlay size" }, normal, large)),
        el("ol", { class: "ov-steps" },
          el("li", { text: "In OBS or Streamlabs, add a Browser source to your scene." }),
          sizeStep,
          el("li", { text: "Keep this app running on the same computer while you stream. The background is transparent." }))),
      el("div", { class: "ov-side ov-preview" }, stage));
  }

  function build(report) {
    return [el("div", { class: "share-grid" }, userCardTile(report), heroCardTile(report), overlayTile(report))];
  }

  function draw(report) {
    const panel = $("#panel-share");
    ui.report = report;
    if (!report || !report.user_card || !report.player) {
      panel.replaceChildren();
      return;
    }
    panel.replaceChildren(...build(report));
  }

  window.DLC.register("share", { render: draw });
})();
