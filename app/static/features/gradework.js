/* Grade working: shows how an overall grade adds up. Each line of the grade gets its weight (its share of the
   overall grade), its points and its effect (how far it moves the grade above or below a typical C), and a
   few plain sentences say what weighs the grade down most and what it takes to reach the next letter.
   The numbers all come from the server (reportcard.weigh); nothing is worked out here except wording. */
(() => {
  "use strict";
  const { el, icon } = window.DLC;

  const TONE = { A: "good", B: "good", C: "steel", D: "bad", F: "bad" };
  const MINUS = "−";

  function gradeChip(grade, label, detail, large) {
    return el("span", {
      class: `gchip g-${TONE[grade] || "none"}${large ? " lg" : ""}`, role: "img",
      "aria-label": `${label}: ${grade}${detail ? `, ${detail}` : ""}`, title: detail ? `${label}: ${detail}` : label, text: grade,
    });
  }

  const an = (grade) => (grade === "A" || grade === "F" ? "an" : "a");
  const withLetter = (grade) => `${an(grade)} ${grade}`;
  const amount = (n) => Math.abs(n).toFixed(2);
  const signed = (n) => (n > 0.004 ? `+${amount(n)}` : n < -0.004 ? `${MINUS}${amount(n)}` : "0.00");
  const share = (w) => `${Math.round(w * 100)}%`;

  function list(items) {
    if (items.length < 2) return items.join("");
    return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
  }

  /* The two shapes the server sends are turned into one: a list of lines, the overall grade and the summary. */
  function fromCard(card) {
    return { kind: "card", parts: card.grades || [], overall: card.overall || null, explain: card.explain || null, result: null };
  }

  function fromMatch(grade) {
    const parts = (grade.skills || []).slice();
    const result = grade.result_part
      ? { ...grade.result_part, you_fmt: grade.result === "win" ? "Won" : "Lost", expected_fmt: null }
      : null;
    if (result) parts.push(result);
    return { kind: "match", parts, overall: grade.grade ? { grade: grade.grade, points: grade.points } : null, explain: grade.explain || null, result: grade.result };
  }

  /* How a line is called: its label, or for a match result "The win" / "The loss". `inline` is for the middle of a sentence. */
  function name(model, part, inline) {
    if (part.key !== "result") return part.label;
    const word = model.result === "win" ? "win" : model.result === "loss" ? "loss" : "result";
    return inline ? `the ${word}` : `The ${word}`;
  }

  function gapText(part) {
    if (part.key === "result") return `Scores like ${withLetter(part.grade)}`;
    if (part.note === "no_clear_gap") return "No clear gap";
    if (part.delta_pct === null || part.delta_pct === undefined || part.note === "too_few_games") return "Too few games";
    const n = Math.round(Math.abs(part.delta_pct) * 100);
    return n < 1 ? "About typical" : `${n}% ${part.delta_pct > 0 ? "better" : "worse"}`;
  }

  /* A few sentences: what weighs the grade down most, what lifts it most, how far the next letter is. */
  function headline(model) {
    const { explain: ex, overall } = model;
    if (!ex || !overall) {
      return el("p", { class: "gw-none" }, icon("info"),
        el("span", { text: "Too few stats have a grade yet to work out an overall grade, so there is nothing to add up." }));
    }
    const items = [];
    const drag = ex.drag;
    if (!drag) {
      items.push(["check", "Nothing is pulling this grade down by much."]);
    } else if (drag.if_typical === undefined) {
      items.push(["down", `The biggest drag is ${name(model, drag, true)}, which takes ${amount(drag.effect)} points off. A result can't be practised, so the skills are where to look.`]);
    } else {
      const same = drag.if_typical === overall.grade;
      items.push(["down", `The biggest drag is ${drag.label}. As ${withLetter(drag.grade)} it counts for ${share(drag.weight)} of the grade and takes ${amount(drag.effect)} points off. `
        + (same ? `At a typical C the grade would still be ${withLetter(overall.grade)}.` : `At a typical C the grade would be ${withLetter(drag.if_typical)}.`)]);
    }
    if (ex.lift) items.push(["up", `The biggest lift is ${name(model, ex.lift, true)}, adding ${amount(ex.lift.effect)} points.`]);
    const next = ex.next_up;
    if (next) {
      const step = next.one_step && next.one_step.length
        ? `One letter better on ${list(next.one_step)} would be enough by itself.`
        : "It would take improvement on more than one line.";
      items.push(["target", `${amount(next.needs)} more points would make it ${withLetter(next.grade)}. ${step}`]);
    } else if (overall.grade === "A") {
      items.push(["check", "This is the top grade."]);
    }
    return el("ul", { class: "gw-points" }, items.map(([ic, text]) => el("li", null, icon(ic), el("span", { text }))));
  }

  function effectCell(part, widest) {
    const e = part.effect;
    const fill = widest > 0 ? Math.min(1, Math.abs(e) / widest) : 0;
    const bar = el("i", { class: `gw-bar ${e < 0 ? "neg" : "pos"}` });
    if (Math.abs(e) >= 0.004) bar.style.setProperty("--w", String(Math.max(0.06, fill)));
    return el("span", { class: "gw-effect" },
      el("span", { class: "gw-track", "aria-hidden": "true" }, bar),
      el("b", { class: e < -0.004 ? "neg" : e > 0.004 ? "pos" : "", text: signed(e) }));
  }

  function table(model) {
    const counted = model.parts.filter((p) => p.weight !== null && p.weight !== undefined && p.effect !== null && p.effect !== undefined);
    const rest = model.parts.filter((p) => !counted.includes(p));
    counted.sort((a, b) => a.effect - b.effect || b.weight - a.weight); // the heaviest drag first
    const widest = counted.reduce((m, p) => Math.max(m, Math.abs(p.effect)), 0);
    const drag = model.explain && model.explain.drag ? model.explain.drag.key : null;
    const lift = model.explain && model.explain.lift ? model.explain.lift.key : null;

    const rows = [...counted, ...rest].map((p) => {
      const isCounted = counted.includes(p);
      const you = p.you_fmt === null || p.you_fmt === undefined ? "No data" : p.expected_fmt ? `${p.you_fmt} against ${p.expected_fmt}` : p.you_fmt;
      const tag = isCounted && p.key === drag ? el("span", { class: "chip bad gw-tag", text: "Biggest drag" })
        : isCounted && p.key === lift ? el("span", { class: "chip good gw-tag", text: "Biggest lift" }) : null;
      return el("tr", { class: isCounted && p.key === drag ? "gw-drag" : "" },
        el("th", { scope: "row" },
          el("span", { class: "gw-name" }, el("span", { text: name(model, p) }), tag),
          // on a phone the two middle columns are folded into this line so the grade, weight and effect stay in view
          el("small", { class: "gw-sub", text: p.grade ? `${you}, ${gapText(p).charAt(0).toLowerCase()}${gapText(p).slice(1)}` : you })),
        el("td", { class: "gw-you", text: you }),
        el("td", { class: "gw-gap", text: p.grade ? gapText(p) : "Too few games" }),
        el("td", null, p.grade ? gradeChip(p.grade, name(model, p), p.key === "result" ? "" : gapText(p)) : el("span", { class: "gw-none-cell", text: "No grade" })),
        el("td", { class: "gw-weight", text: isCounted ? share(p.weight) : "Not counted" }),
        el("td", null, isCounted ? effectCell(p, widest) : el("span", { class: "gw-none-cell", text: "None" })));
    });

    return el("div", { class: "gw-wrap", role: "region", tabindex: "0", "aria-label": "Every line of the grade, heaviest drag first" },
      el("table", { class: "gw-table" },
        el("caption", { class: "sr-only", text: "How each line moves the overall grade, heaviest drag first" }),
        el("thead", null, el("tr", null, ["Stat", "You against typical", "Gap", "Grade", "Counts for", "Effect on the grade"].map((h) => el("th", { scope: "col", text: h })))),
        el("tbody", null, rows)));
  }

  /* `extra` is a list of lines to put first and `label` renames the disclosure, so a page that has its own notes about grades
     (the Share tab) shows one disclosure instead of two. */
  function notes(model, extra, label) {
    const lines = [
      "Each letter is worth points: A is 4, B is 3, C is 2, D is 1 and F is 0. A typical player scores 2.",
      model.kind === "match"
        ? "The result counts for a quarter of the grade and the six skills share the other three quarters equally."
        : "The win record counts for a quarter of the grade, and the graded skills share the other three quarters equally. Without a win record on 20 or more games, the skills share all of it.",
      "A line's effect is its share of the grade times how far its points sit above or below 2. The effects add up to the overall points minus 2, so the most negative one is what weighs the grade down most.",
      "The overall letter comes from the points: A from 3.5, B from 2.5, C from 1.5, D from 0.5, and F below that.",
    ];
    if (extra && extra.length) lines.unshift(...extra);
    if (model.kind === "card") lines.push("A gap too small to tell from luck is graded as a typical C, so it neither helps nor hurts. A lifetime average with very few games behind it has no grade and isn't counted.");
    return el("details", { class: "notes gw-notes" },
      el("summary", null, icon("info"), el("span", null, label || "How the points work")),
      el("ul", null, lines.map((text) => el("li", { text }))));
  }

  /* The whole block: a heading, the sentences, the table of every line and the notes. */
  function gradeWork(model, { title = "How this grade adds up", id = "gw", extraNotes = null, notesLabel = null } = {}) {
    if (!model || !model.parts.length) return null;
    const summary = model.overall
      ? el("span", { class: "gw-total", text: `${model.overall.points.toFixed(2)} of 4 points` })
      : null;
    return el("section", { class: "gwork", "aria-labelledby": id },
      el("div", { class: "gw-head" }, el("h3", { id, class: "gw-title", text: title }), summary),
      headline(model),
      table(model),
      notes(model, extraNotes, notesLabel));
  }

  gradeWork.fromCard = fromCard;
  gradeWork.fromMatch = fromMatch;
  gradeWork.headline = headline;
  gradeWork.table = table;
  gradeWork.notes = notes;
  window.DLC.gradeChip = gradeChip;
  window.DLC.gradeWork = gradeWork;
})();
