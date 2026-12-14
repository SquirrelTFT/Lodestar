"""Report card grades and the stream-overlay payload.

Pure functions: a finished report (or saved games) in, plain JSON out.

There are two cards. The **user card** grades the player's overall play. A **hero card** grades the same
skills using only the games on one hero, against what players at the same rank average on that hero.
Both use the grading rules below.

How grades work
---------------
Each skill is compared with what players at the same rank typically do on the same heroes. The
gap is the same "better or worse than typical" fraction the rest of the app already uses.

    A   15% better or more
    B   8% to 15% better
    C   within 8% either way (a typical player at this rank)
    D   8% to 20% worse
    F   more than 20% worse

The 8% and 20% lines are the app's existing "strength", "gap" and "major gap" cut-offs, so a grade
never disagrees with the priorities shown on the Overview.

When the evidence is weak the gap is too small to tell from luck. For a skill measured over recent
games that means "no clear gap" and it gets a C. A lifetime average with very few games behind it
has no grade at all.

The win record
--------------
The win rate is graded like a skill (against the win rate players at the same rank have on the same
heroes, with the same evidence rule and at least 20 games behind it), and it counts for a quarter of the overall grade. The graded
skills share the other three quarters equally. A player who is typical everywhere still gets a C, and
a win record that is clearly better or worse than typical can move the overall grade by a letter.
The same rule grades a single match (see matchgrade.py), where the result is a win or a loss.

Showing the working
-------------------
The overall grade is a weighted average of points (A is 4, B is 3, C is 2, D is 1, F is 0), and every part of it can
be shown. Each counted line has a **weight** (its share of the overall grade) and an **effect**: weight times its
points above or below 2, the points of a typical C. The effects add up to the overall points minus 2, so the line
with the most negative effect is the one weighing the grade down most, and `weigh` also works out what the grade
would be if that line were typical, and what it would take to reach the next letter.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import insights as insight_engine
from .coach import did_win

Row = Mapping[str, Any]

GRADES = ("A", "B", "C", "D", "F")
POINTS = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}
MIN_GRADED_FOR_OVERALL = 3
STRONG_GAP = 0.08  # same cut-offs the coach uses for "strength" and "gap"
RESULT_SHARE = 0.25  # how much of an overall grade is the win record; the skills share the rest
MIN_RECORD_GAMES = 20  # a win rate over fewer games swings too much to be anything but "no clear gap"
RECORD_KEY = "win_rate"
RECORD_LABEL = "Win record"


def grade_for(delta: float, scale: float = 1.0) -> str:
    """delta is the fraction better (positive) or worse (negative) than typical.

    `scale` widens every cut-off, for measures that swing more from one sample to the next."""
    if delta >= 0.15 * scale:
        return "A"
    if delta >= STRONG_GAP * scale:
        return "B"
    if delta > -STRONG_GAP * scale:
        return "C"
    if delta > -0.20 * scale:
        return "D"
    return "F"


def blend(skill_points: float, record_points: float | None) -> float:
    """The overall points: the skills' average, with the win record counting for RESULT_SHARE of the total."""
    if record_points is None:
        return skill_points
    return (1 - RESULT_SHARE) * skill_points + RESULT_SHARE * record_points


def letter_for(points: float) -> str:
    if points >= 3.5:
        return "A"
    if points >= 2.5:
        return "B"
    if points >= 1.5:
        return "C"
    if points >= 0.5:
        return "D"
    return "F"


TYPICAL_POINTS = POINTS["C"]
LETTER_AT = (("A", 3.5), ("B", 2.5), ("C", 1.5), ("D", 0.5))  # the points an overall grade needs for each letter
MIN_EFFECT = 0.02  # an effect smaller than this is rounding, not something to name as a drag or a lift


def weigh(parts: Sequence[dict[str, Any]], overall_points: float) -> dict[str, Any]:
    """Show the working of an overall grade.

    `parts` are the counted lines: dicts with a letter `grade`, `points` and a `weight` (shares of the overall,
    adding up to 1). A part may be `fixed` (a match result can't be practised). Each gets an `effect`, and the summary
    names the line that weighs the grade down most (`drag`), the one that lifts it most (`lift`) and what it takes
    to reach the next letter. `overall_points` is the unrounded overall."""
    for part in parts:
        part["effect"] = round(part["weight"] * (part["points"] - TYPICAL_POINTS), 3)

    def pick(rows: list[dict[str, Any]], sign: int) -> dict[str, Any] | None:
        rows = [r for r in rows if sign * r["effect"] >= MIN_EFFECT]
        if not rows:
            return None
        top = max(rows, key=lambda r: (sign * r["effect"], r["weight"]))
        out = {k: top[k] for k in ("key", "label", "grade", "weight", "effect")}
        if sign < 0 and not top.get("fixed"):
            # the overall grade with this line at a C (rounded so a sum that lands exactly on a line isn't tipped by float noise)
            out["if_typical"] = letter_for(round(overall_points - top["weight"] * (top["points"] - TYPICAL_POINTS), 9))
        return out

    letter = letter_for(overall_points)
    above = [(g, at) for g, at in LETTER_AT if at > overall_points and g != letter]
    next_up = None
    if above:
        grade, at = above[-1]  # the nearest letter above
        needs = round(at - overall_points, 3)
        one_step = [
            r["label"] for r in sorted(parts, key=lambda r: -r["weight"])
            if not r.get("fixed") and r["points"] < POINTS["A"] and round(overall_points + r["weight"], 9) >= at
        ]
        next_up = {"grade": grade, "at": at, "needs": needs, "one_step": one_step[:3]}
    return {
        "typical_points": float(TYPICAL_POINTS),
        "drag": pick(list(parts), -1),
        "lift": pick(list(parts), 1),
        "next_up": next_up,
    }


def _grade_row(m: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """(grade, note). The note says why a grade is missing or was not worked out from the gap."""
    if m.get("evidence") in ("strong", "moderate"):
        return grade_for(float(m["delta_pct"])), None
    if m.get("source") == "recent games":
        return "C", "no_clear_gap"
    return None, "too_few_games"


def _summary(m: Mapping[str, Any], grade: str | None, note: str | None) -> dict[str, Any]:
    return {
        "key": m["key"],
        "label": m["label"],
        "grade": grade,
        "note": note,
        "delta_pct": m.get("delta_pct"),
        "you_fmt": m.get("you_fmt"),
        "expected_fmt": m.get("expected_fmt"),
        "evidence": m.get("evidence"),
    }


def record_metric(games: Any, win_rate: Any, expected: Any) -> dict[str, Any] | None:
    """The win record as a metric the grader understands, or None when there is nothing to compare.

    The gap is relative, like every other skill (a 55% record against a 50% typical one is 10% better).
    The evidence is how many standard errors the win rate sits from typical, with the same cut-offs as
    the skills use ("strong" from 1.64, "moderate" from 1.0), and never better than "weak" under MIN_RECORD_GAMES games."""
    if not isinstance(games, (int, float)) or not isinstance(win_rate, (int, float)) or not isinstance(expected, (int, float)):
        return None
    if games <= 0 or not 0 < expected < 1 or not 0 <= win_rate <= 1:
        return None
    z = (win_rate - expected) / math.sqrt(expected * (1 - expected) / games)
    evidence = "strong" if abs(z) >= 1.64 else "moderate" if abs(z) >= 1.0 else "weak"
    if games < MIN_RECORD_GAMES:
        evidence = "weak"
    return {
        "key": RECORD_KEY,
        "label": RECORD_LABEL,
        "delta_pct": round((win_rate - expected) / expected, 4),
        "evidence": evidence,
        "source": "recent games",
        "you_fmt": f"{win_rate * 100:.0f}%",
        "expected_fmt": f"{expected * 100:.0f}%",
    }


def _grade_block(metrics: Sequence[Mapping[str, Any]], record: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Grades per skill, the overall grade and the strongest and weakest real gaps.

    `record` is the win record (see record_metric). It is graded like a skill and listed with them, counts for
    RESULT_SHARE of the overall grade, and is never called a strength or a weakness: you cannot practise "winning"."""
    rows = []
    for m in metrics:
        if m.get("delta_pct") is None:
            continue
        rows.append(_summary(m, *_grade_row(m)))
    graded = [r for r in rows if r["grade"]]
    clear = [r for r in graded if r["note"] is None]  # only real gaps can be a strength or a weakness

    record_row = None
    if record:
        record_row = {**_summary(record, *_grade_row(record)), "kind": "result"}

    for r in rows + ([record_row] if record_row else []):
        r["points"] = POINTS[r["grade"]] if r["grade"] else None
        r["weight"] = r["effect"] = None  # filled in below for the lines that count towards the overall grade

    overall = explain = None
    if len(graded) >= MIN_GRADED_FOR_OVERALL:
        points = sum(POINTS[r["grade"]] for r in graded) / len(graded)
        counted = record_row is not None and record_row["grade"] is not None
        if counted:
            points = blend(points, POINTS[record_row["grade"]])
        share = RESULT_SHARE if counted else 0.0
        overall = {
            "grade": letter_for(points), "points": round(points, 2), "graded": len(graded),
            "record_share": share,
        }
        for r in graded:
            r["weight"] = (1 - share) / len(graded)
        if counted:
            record_row["weight"] = share
        explain = weigh([r for r in graded + ([record_row] if counted else [])], points)
    if record_row:
        rows.append(record_row)

    strongest = max(clear, key=lambda r: r["delta_pct"], default=None)
    weakest = min(clear, key=lambda r: r["delta_pct"], default=None)
    if strongest and strongest["delta_pct"] < STRONG_GAP:
        strongest = None  # nothing stands out, so do not invent a strength
    if weakest and weakest["delta_pct"] > -STRONG_GAP:
        weakest = None
    return {"grades": rows, "overall": overall, "explain": explain, "strongest": strongest, "weakest": weakest}


def build_user_card(report: Mapping[str, Any]) -> dict[str, Any]:
    """The overall card: grades per skill plus the headline facts a shareable card needs."""
    overview = report.get("overview") or {}
    return {
        **_grade_block(
            report.get("metrics") or [],
            record_metric(overview.get("games"), overview.get("win_rate"), overview.get("expected_win_rate")),
        ),
        "stats": {
            "games": overview.get("games"),
            "win_rate": overview.get("win_rate"),
            "expected_win_rate": overview.get("expected_win_rate"),
            "kda": overview.get("kda"),
            "expected_kda": overview.get("expected_kda"),
        },
    }


def build_hero_cards(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One card per hero the player has enough games on, most played first."""
    cards = []
    for h in report.get("hero_metrics") or []:
        cards.append(
            {
                "hero": {"hero_id": h["hero_id"], "name": h["name"], "icon": h.get("icon")},
                **_grade_block(
                    h.get("metrics") or [], record_metric(h.get("games"), h.get("win_rate"), h.get("expected_win_rate"))
                ),
                "stats": {
                    "games": h["games"],
                    "wins": h.get("wins"),
                    "win_rate": h.get("win_rate"),
                    "expected_win_rate": h.get("expected_win_rate"),
                    "kda": h.get("kda"),
                    "expected_kda": h.get("expected_kda"),
                },
            }
        )
    return cards


# --------------------------------------------------------------------------- stream overlay


def _kda(games: Sequence[Row]) -> dict[str, Any] | None:
    if not games:
        return None
    k = sum(g.get("player_kills") or 0 for g in games) / len(games)
    d = sum(g.get("player_deaths") or 0 for g in games) / len(games)
    a = sum(g.get("player_assists") or 0 for g in games) / len(games)
    return {"kills": round(k, 1), "deaths": round(d, 1), "assists": round(a, 1), "ratio": round((k + a) / max(d, 1), 2)}


def build_overlay(games: Sequence[Row], *, now: int, goal: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What a stream overlay shows: this sitting's record, streak and (optionally) the active goal."""
    sittings = insight_engine.sessions(insight_engine.matchmaking_games(games))
    session = None
    if sittings:
        last = sittings[-1]
        end = last[-1]["start_time"] + (last[-1].get("match_duration_s") or 0)
        if now - end <= insight_engine.LIVE_SESSION_S:
            results = [did_win(g) for g in last]
            run = 0
            for r in reversed(results):
                if r != results[-1]:
                    break
                run += 1
            session = {
                "games": len(last),
                "wins": sum(results),
                "losses": len(results) - sum(results),
                "results": results[-12:],
                "streak": {"win": results[-1], "length": run},
                "started": last[0]["start_time"],
                "kda": _kda(last),
            }

    goal_view = None
    if goal:
        goal_view = {
            key: goal.get(key)
            for key in (
                "label", "verdict", "games_done", "target_games", "done", "baseline_fmt", "current_fmt",
                "change_pct", "lower_is_better",
            )
        }
    return {"session": session, "goal": goal_view, "updated": now}
