"""Grades for everyone in one match.

Pure functions again: a parsed match and the rank baselines in, plain JSON out.

Every one of the 12 players is graded the way the report cards grade a player, but on a single game:

* **The yardstick is the match's own skill level.** The match records the average rank of the lobby, so all
  12 players are compared with players of that rank, not with the rank of whoever is looking.
* **Each player is compared with their own hero.** A support and a marksman are not held to the same souls.
* **Only matches of about the same length count** for the yardstick (the length of this match, give or take five
  to ten minutes), because a longer match means more of everything.
* Six skills are graded: deaths, final souls, last hits, kills, assists and denies. Accuracy is a lifetime
  figure the match record doesn't have, so it is left out.
* **The result counts for a quarter of the grade**, the same share the win record has on the report cards. A win
  scores like an A and a loss like an F. A skilled player on the losing side can still end up with a good grade,
  but a win is worth about a letter over a loss.
* A player who left early has no grade, because their numbers stop where they left.

One game swings far more than an average over many games does, so the cut-offs are wider than on the report
cards: each skill's A, B, C, D and F lines are its usual 15%, 8%, -8% and -20% lines multiplied by the skill's
SWING. The swings below are hand-picked starting points, not fitted to data. Raise a swing to make that skill
harder to fail or ace in one game.

The working is shown too: each skill and the result carry a weight and an effect (see ``reportcard.weigh``), so the
page can say which one weighed a grade down most.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .reportcard import POINTS, RESULT_SHARE, blend, grade_for, letter_for, weigh

Row = Mapping[str, Any]

# (scoreboard field, key in the hero baseline, label, lower is better, swing)
SKILLS: tuple[tuple[str, str, str, bool, float], ...] = (
    ("deaths", "deaths", "Deaths", True, 3.0),
    ("net_worth", "net_worth", "Final souls", False, 2.0),
    ("last_hits", "last_hits", "Last hits", False, 2.0),
    ("kills", "kills", "Kills", False, 3.0),
    ("assists", "assists", "Assists", False, 3.0),
    ("denies", "denies", "Denies", False, 3.0),
)
MIN_SKILLS = 3  # a player with fewer comparable skills than this gets no grade
BASELINE_DAYS = 30
DEFAULT_WINDOW_S = (1500, 2700)  # when the match doesn't say how long it was
RESULT_POINTS = {True: POINTS["A"], False: POINTS["F"]}
MAX_TIER = 11


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def lobby_badge(info: Mapping[str, Any]) -> int | None:
    """The average rank of everyone in the match, as a badge number (tier * 10 + subrank), or None if not recorded."""
    average = _int(info.get("average_badge"))
    if average and average > 0:
        return average
    teams = [b for b in (_int(info.get("average_badge_team0")), _int(info.get("average_badge_team1"))) if b and b > 0]
    return round(sum(teams) / len(teams)) if teams else None


def tier_of(badge: int | None) -> int | None:
    """The rank tier (1 = Initiate ... 11 = Eternus) a badge falls in, or None for no rank."""
    if badge is None or badge < 10:
        return None
    return min(MAX_TIER, badge // 10)


def duration_window(duration_s: int | None) -> tuple[int, int]:
    """Match lengths (seconds) that count as 'about as long as this one'.

    The window is 15 minutes wide, starts on a five-minute mark and has the match 5 to 10 minutes inside each edge.
    Matches of similar length share a window, so their baselines can be reused."""
    if not duration_s or duration_s <= 0:
        return DEFAULT_WINDOW_S
    low = max(0, ((duration_s - 300) // 300) * 300)
    return low, low + 900


def _fmt(key: str, value: float, *, exact: bool = False) -> str:
    if key in ("net_worth", "last_hits"):  # big numbers read better whole
        return f"{value:,.0f}"
    return f"{value:,.0f}" if exact else f"{value:,.1f}"


def grade_player(player: Row, baseline: Mapping[Any, Mapping[str, Any]], won: bool | None) -> dict[str, Any]:
    """One player's grade. Always returns a dict; `grade` is None (with a `reason`) when there is nothing fair to say."""
    if player.get("left_early"):
        return {"grade": None, "reason": "left_early"}
    hero = baseline.get(player.get("hero_id"))
    if not hero:
        return {"grade": None, "reason": "no_baseline"}

    skills: list[dict[str, Any]] = []
    for field, key, label, lower_is_better, swing in SKILLS:
        expected, actual = hero.get(key), player.get(field)
        if not _number(expected) or not _number(actual) or expected <= 0:
            continue
        delta = (expected - actual) / expected if lower_is_better else (actual - expected) / expected
        skills.append(
            {
                "key": field,
                "label": label,
                "grade": grade_for(delta, swing),
                "delta_pct": round(delta, 4),
                "you_fmt": _fmt(key, actual, exact=True),
                "expected_fmt": _fmt(key, expected),
            }
        )
    if len(skills) < MIN_SKILLS:
        return {"grade": None, "reason": "no_baseline"}

    skill_points = sum(POINTS[s["grade"]] for s in skills) / len(skills)
    result_points = RESULT_POINTS.get(won) if isinstance(won, bool) else None
    points = blend(skill_points, result_points)

    # the working: every skill and the result get a weight and an effect on the overall points
    share = 0.0 if result_points is None else RESULT_SHARE
    for s in skills:
        s["points"], s["weight"] = POINTS[s["grade"]], (1 - share) / len(skills)
    result_part = None
    if result_points is not None:
        result_part = {
            "key": "result", "label": "Result", "grade": "A" if won else "F", "points": result_points, "weight": share, "fixed": True,
        }
    explain = weigh(skills + ([result_part] if result_part else []), points)
    best = max(skills, key=lambda s: s["delta_pct"])
    worst = min(skills, key=lambda s: s["delta_pct"])
    return {
        "grade": letter_for(points),
        "points": round(points, 2),
        "reason": None,
        "skills": skills,
        "skills_grade": letter_for(skill_points),  # the grade without the result, for anyone who wants it
        "result": None if result_points is None else ("win" if won else "loss"),
        "result_part": result_part,
        "record_share": share,
        "explain": explain,
        "strongest": best["key"] if best["grade"] in ("A", "B") else None,
        "weakest": worst["key"] if worst["grade"] in ("D", "F") else None,
    }


def grade_scoreboard(
    scoreboard: Sequence[Row], baseline: Mapping[Any, Mapping[str, Any]], won_team: Mapping[Any, bool | None]
) -> list[dict[str, Any]]:
    """A grade for every row of the scoreboard, in the same order. `won_team` says whether each team won."""
    return [grade_player(row, baseline, won_team.get(row.get("team"))) for row in scoreboard]


def teams_won(scoreboard: Sequence[Row], you_won: bool | None) -> dict[Any, bool | None]:
    """Whether each team won, worked out from whether the viewer's team did."""
    mine = next((row.get("team") for row in scoreboard if row.get("you")), None)
    out: dict[Any, bool | None] = {}
    for row in scoreboard:
        team = row.get("team")
        out[team] = None if you_won is None or mine is None else (team == mine) == you_won
    return out
