"""Practice plan: work on your weakest countable stat for the next ten games.

Pure functions: report rows and saved games in, plain JSON out. Nothing here touches the network or a database.

How a plan is chosen
--------------------
The plan never has numbers of its own. It reads the same lines the report card grades (your value, the typical value at your
rank, the letter), so it cannot disagree with the card on the screen.

* **Weak spot.** The stat with the biggest clear gap below typical (graded D or F). Stats whose gap is too small to tell from
  luck are never picked, and neither is the win record (you cannot practise winning).
* **Only stats that exist for every game.** Shot accuracy is a lifetime average, so a game-by-game plan cannot measure it. If it
  is the weakest stat the plan says so and uses the weakest stat it *can* measure.
* **Nothing weak.** If no stat is clearly weak, the plan says so. It offers the stat furthest under typical only as an optional
  extra, and only when that stat really is under typical.

How a plan is measured
----------------------
The target is the typical value at your rank, rounded the way the report card shows it (a tenth for counts, whole souls). Games
that start after the plan does count, in order, until ten have been counted; a game is never counted twice. The plan is met
when the ten-game average, rounded the same way, is at the target or better. Everything else is explanation: how many games
met the target one by one, how far off the average was, and what the remaining games would need.
"""

from __future__ import annotations

import math
import time
from typing import Any, Mapping, Sequence

from .coach import METRICS, METRICS_BY_KEY, did_win, select_games

Row = Mapping[str, Any]

TARGET_GAMES = 10
MAX_HISTORY = 10
INPUTS_KIND = "plan_inputs"  # cache kind that holds what the last analysis found (see remember_inputs)
PLAN_KEY = "plan:{account_id}"  # owner_kv key for one tracked account
TRACKABLE = {m.key: m for m in METRICS if m.game_field}
_ANY = 10**9


# --------------------------------------------------------------------------- small helpers


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def quantize(kind: str, value: float) -> float:
    """Round a value the way the report card shows it, so what the plan says and what the card says always match."""
    return float(round(value)) if kind == "souls" else round(value, 1)


def fmt(kind: str, value: float) -> str:
    if kind == "souls":
        return f"{value:,.0f}"
    return f"{value:.1f}"


def _direction_word(lower_is_better: bool) -> str:
    return "at or under" if lower_is_better else "at or over"


def _window(inputs_or_plan: Mapping[str, Any]) -> dict[str, int]:
    w = inputs_or_plan.get("window") or {}
    low = int(w.get("min_minutes") or 25)
    high = int(w.get("max_minutes") or 45)
    return {"min_minutes": low, "max_minutes": high}


# --------------------------------------------------------------------------- what the last analysis found


def inputs_from_report(report: Mapping[str, Any], *, now: int) -> dict[str, Any] | None:
    """The few numbers a plan needs from an analysis (kept so starting a plan does not repeat the analysis).

    Returns None when the report has no usable per-game lines. Everything is read defensively: a malformed report
    must never break an analysis, it just means no plan can be offered from it."""
    try:
        card = report.get("user_card") or {}
        grades = {g.get("key"): g for g in card.get("grades") or [] if isinstance(g, Mapping)}
        metrics = {m.get("key"): m for m in report.get("metrics") or [] if isinstance(m, Mapping)}
        rows = []
        for key, metric in TRACKABLE.items():
            g, m = grades.get(key), metrics.get(key)
            if not g or not m or g.get("grade") not in ("A", "B", "C", "D", "F"):
                continue
            you, expected, delta = _num(m.get("you")), _num(m.get("expected")), _num(g.get("delta_pct"))
            if you is None or expected is None or expected <= 0 or delta is None:
                continue
            rows.append(
                {
                    "key": key,
                    "label": metric.label,
                    "kind": metric.kind,
                    "lower_is_better": metric.lower_is_better,
                    "grade": g["grade"],
                    "note": g.get("note"),
                    "evidence": g.get("evidence"),
                    "delta_pct": delta,
                    "you": you,
                    "expected": expected,
                    "tip": metric.tip,
                }
            )
        if not rows:
            return None
        window = report.get("window") or {}
        weakest = card.get("weakest") or {}
        return {
            "saved_at": int(now),
            "bracket": (report.get("compare") or {}).get("bracket"),
            "compare": (report.get("compare") or {}).get("mode"),
            "window": {"min_minutes": int(window.get("min_minutes") or 25), "max_minutes": int(window.get("max_minutes") or 45)},
            "games_used": window.get("games_used"),
            "weakest_key": weakest.get("key"),
            "weakest_label": weakest.get("label"),
            "rows": rows,
        }
    except (TypeError, ValueError, AttributeError):
        return None


def remember_inputs(store: Any, report: Mapping[str, Any], *, now: int | None = None) -> None:
    """Called after every analysis: keep what a plan needs, per tracked account, in the store's cache.

    A plain cache entry (not tied to a person) because it is only numbers the analysis itself produced. Whether a visitor may
    *see* it is decided by the routes. Never raises for a malformed report."""
    account_id = (report.get("player") or {}).get("account_id") if isinstance(report, Mapping) else None
    if not isinstance(account_id, int) or isinstance(account_id, bool):
        return
    stamp = int(time.time() if now is None else now)
    inputs = inputs_from_report(report, now=stamp) or {"saved_at": stamp, "rows": []}
    store.cache_put(INPUTS_KIND, 0, inputs, account_id, now=stamp)


# --------------------------------------------------------------------------- choosing the stat


def _stat_view(row: Mapping[str, Any]) -> dict[str, Any]:
    kind = row["kind"]
    target = quantize(kind, row["expected"])
    return {
        "key": row["key"],
        "label": row["label"],
        "kind": kind,
        "lower_is_better": row["lower_is_better"],
        "direction": _direction_word(row["lower_is_better"]),
        "grade": row["grade"],
        "evidence": row.get("evidence"),
        "gap_pct": round(abs(min(row["delta_pct"], 0.0)), 4),  # how far below typical, as a fraction
        "you": row["you"],
        "you_fmt": fmt(kind, quantize(kind, row["you"])),
        "typical": row["expected"],
        "target": target,
        "target_fmt": fmt(kind, target),
        "tip": row["tip"],
    }


def suggest(inputs: Mapping[str, Any] | None) -> dict[str, Any]:
    """What to practise. `state` is "weak", "minor", "none" or "unavailable"; `stat` is the line to work on."""
    if not inputs or not inputs.get("rows"):
        return {"state": "unavailable", "stat": None, "skipped": None,
                "message": "Analyse this player first. The plan starts from the numbers on the report card."}
    usable = [r for r in inputs["rows"] if r["expected"] > 0 and quantize(r["kind"], r["expected"]) > 0]
    weak = [r for r in usable if r.get("note") is None and r["grade"] in ("D", "F")]
    skipped = None
    weakest_key = inputs.get("weakest_key")
    if weakest_key and weakest_key not in TRACKABLE and inputs.get("weakest_label"):
        skipped = {"key": weakest_key, "label": inputs["weakest_label"]}
    if weak:
        pick = min(weak, key=lambda r: (r["delta_pct"], r["key"]))
        stat = _stat_view(pick)
        message = (
            f"Your weakest stat is {stat['label']} ({stat['grade']}). You average {stat['you_fmt']} a game; "
            f"players at {inputs.get('bracket') or 'your rank'} average {stat['target_fmt']}."
        )
        return {"state": "weak", "stat": stat, "skipped": skipped, "message": message}
    below = [r for r in usable if r["delta_pct"] < 0]
    if below:
        pick = min(below, key=lambda r: (r["delta_pct"], r["key"]))
        stat = _stat_view(pick)
        message = (
            f"Nothing on your report card is clearly weak. {stat['label']} is the furthest under typical "
            f"({stat['you_fmt']} against {stat['target_fmt']}), "
            "but the gap is small enough that luck could explain it."
        )
        return {"state": "minor", "stat": stat, "skipped": skipped, "message": message}
    return {"state": "none", "stat": None, "skipped": skipped,
            "message": "Every stat you can count game by game is at or above typical for your rank. There is no weak spot to plan around."}


# --------------------------------------------------------------------------- the plan


def start_plan(stat: Mapping[str, Any], games: Sequence[Row], inputs: Mapping[str, Any], *, now: int) -> dict[str, Any]:
    """A new plan from a suggested stat. `games` is everything saved for the player (must not be empty)."""
    if not games:
        raise ValueError("There are no saved games to start from.")
    newest = max((g.get("start_time") or 0) for g in games)
    return {
        "metric": stat["key"],
        "label": stat["label"],
        "kind": stat["kind"],
        "lower_is_better": bool(stat["lower_is_better"]),
        "grade": stat["grade"],
        "target": stat["target"],
        "start_value": quantize(stat["kind"], stat["you"]),
        "target_games": TARGET_GAMES,
        "bracket": inputs.get("bracket"),
        "compare": inputs.get("compare"),
        "window": _window(inputs),
        "started_at": int(now),
        "since_start_time": int(newest),
        "optional": False,
    }


def counted_games(plan: Mapping[str, Any], games: Sequence[Row]) -> tuple[list[Row], int]:
    """(the games that count, how many more were played after them). Oldest first, each match once."""
    w = _window(plan)
    pool = select_games(games, max_matches=_ANY, min_duration_s=w["min_minutes"] * 60, max_duration_s=w["max_minutes"] * 60)
    seen: set[Any] = set()
    after: list[Row] = []
    for g in pool:
        if (g.get("start_time") or 0) <= plan["since_start_time"]:
            continue
        match_id = g.get("match_id")
        if match_id is not None:
            if match_id in seen:
                continue
            seen.add(match_id)
        after.append(g)
    after.sort(key=lambda g: (g.get("start_time") or 0, g.get("match_id") or 0))
    n = int(plan["target_games"])
    return after[:n], max(0, len(after) - n)


def progress(plan: Mapping[str, Any], games: Sequence[Row]) -> dict[str, Any]:
    """Where the plan stands, from the games played since it started."""
    metric = METRICS_BY_KEY[plan["metric"]]
    kind, lower = plan["kind"], bool(plan["lower_is_better"])
    target, n = float(plan["target"]), int(plan["target_games"])
    counted, extra = counted_games(plan, games)
    values = [float(g.get(metric.game_field) or 0) for g in counted]
    done_n = len(values)

    def met(v: float) -> bool:
        return v <= target if lower else v >= target

    series, running, total = [], [], 0.0
    for g, v in zip(counted, values):
        total += v
        running.append(quantize(kind, total / (len(running) + 1)))
        series.append({"match_id": g.get("match_id"), "hero_id": g.get("hero_id"), "value": v,
                       "value_fmt": fmt(kind, v), "met": met(v), "win": did_win(g), "start_time": g.get("start_time")})
    for item, avg in zip(series, running):
        item["running_fmt"] = fmt(kind, avg)
        item["running"] = avg

    average = quantize(kind, total / done_n) if done_n else None
    met_count = sum(1 for s in series if s["met"])
    done = done_n >= n
    word = _direction_word(lower)

    verdict = "waiting" if not done_n else "collecting" if not done else None
    gap = None
    if average is not None:
        gap = round((average - target) if lower else (target - average), 3)  # positive means short of the target
    if done:
        verdict = "met" if gap is not None and gap <= 0 else "not_met"

    pace = None
    if done_n and not done:
        left = n - done_n
        room = target * n - total  # what the remaining games may add (lower) or must add (higher), in total
        if lower:
            best_possible = quantize(kind, total / n)  # the remaining games all at zero
            if best_possible > target:
                pace = {"state": "out_of_reach", "needed": None}
            else:
                pace = {"state": "open", "needed": round(max(room, 0.0) / left, 3)}
        else:
            pace = {"state": "secured" if room <= 0 else "open", "needed": None if room <= 0 else round(room / left, 3)}
        if pace["needed"] is not None:
            pace["needed_fmt"] = fmt(kind, quantize(kind, pace["needed"]))

    if not done_n:
        sentence = "No games counted yet. Play a game, then analyse again: every game that starts from now on counts."
    elif not done:
        sentence = (
            f"{done_n} of {n} games in. {met_count} {'was' if met_count == 1 else 'were'} {word} {fmt(kind, target)}; "
            f"the average so far is {fmt(kind, average)}."
        )
        if pace and pace["state"] == "out_of_reach":
            sentence += f" The {n}-game average can no longer reach {fmt(kind, target)}, but the games still count towards your record."
        elif pace and pace["state"] == "secured":
            sentence += " The target is already secured, whatever the remaining games bring."
        elif pace and pace["state"] == "open":
            sentence += (
                f" The remaining {n - done_n} need to average {'at most' if lower else 'at least'} {pace['needed_fmt']} each to land on the target."
            )
    else:
        amount = fmt(kind, abs(gap)) if gap else fmt(kind, 0.0)
        tail = ("it landed exactly on the target" if not gap else f"the margin was {amount}") if verdict == "met" else f"the gap was {amount}"
        sentence = (
            f"{met_count} of {n} games were {word} {fmt(kind, target)}; the {n}-game average was {fmt(kind, average)}, "
            f"so this plan is {'met' if verdict == 'met' else 'not met'}; {tail}."
        )

    return {
        "metric": plan["metric"],
        "label": plan["label"],
        "kind": kind,
        "lower_is_better": lower,
        "direction": word,
        "grade": plan.get("grade"),
        "target": target,
        "target_fmt": fmt(kind, target),
        "start_value": plan["start_value"],
        "start_fmt": fmt(kind, plan["start_value"]),
        "target_games": n,
        "games_done": done_n,
        "extra_games": extra,
        "met_count": met_count,
        "done": done,
        "verdict": verdict,
        "average": average,
        "average_fmt": fmt(kind, average) if average is not None else None,
        "gap": gap,
        "pace": pace,
        "sentence": sentence,
        "series": series,
        "unit": "per game",
        "window": plan.get("window"),
        "bracket": plan.get("bracket"),
        "started_at": plan.get("started_at"),
        "optional": bool(plan.get("optional")),
    }


def history_entry(result: Mapping[str, Any], *, now: int) -> dict[str, Any] | None:
    """What goes in the list of finished plans. A plan with no counted games leaves no trace."""
    if not result["games_done"]:
        return None
    status = result["verdict"] if result["done"] else "stopped early"
    return {
        "metric": result["metric"],
        "label": result["label"],
        "status": status,
        "direction": result["direction"],
        "lower_is_better": result["lower_is_better"],
        "target_fmt": result["target_fmt"],
        "start_fmt": result["start_fmt"],
        "average_fmt": result["average_fmt"],
        "games_done": result["games_done"],
        "target_games": result["target_games"],
        "met_count": result["met_count"],
        "started_at": result["started_at"],
        "ended_at": int(now),
    }


# --------------------------------------------------------------------------- stored state


def normalise_state(raw: Any) -> dict[str, Any]:
    """The stored value for one account, made safe: {"active": plan | None, "history": [entries]}."""
    if not isinstance(raw, Mapping):
        return {"active": None, "history": []}
    active = raw.get("active")
    ok = (
        isinstance(active, Mapping)
        and active.get("metric") in TRACKABLE
        and isinstance(active.get("target"), (int, float))
        and isinstance(active.get("since_start_time"), (int, float))
        and isinstance(active.get("target_games"), int)
        and 1 <= active["target_games"] <= 50
        and isinstance(active.get("window"), Mapping)
    )
    history = [h for h in (raw.get("history") or []) if isinstance(h, Mapping)] if isinstance(raw.get("history"), list) else []
    return {"active": dict(active) if ok else None, "history": history[:MAX_HISTORY]}


def with_archived(state: Mapping[str, Any], result: Mapping[str, Any] | None, *, now: int) -> dict[str, Any]:
    """The state with the active plan filed in the history (when it has anything to record) and no active plan."""
    history = list(state.get("history") or [])
    entry = history_entry(result, now=now) if result else None
    if entry:
        history.insert(0, entry)
    return {"active": None, "history": history[:MAX_HISTORY]}


def overlap_with_goal(metric_key: str | None, focus: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The focus goal (Progress tab) when it is on the same stat, so the page can say so instead of doubling up."""
    if not focus or not metric_key or focus.get("metric") != metric_key:
        return None
    metric = METRICS_BY_KEY.get(metric_key)
    return {"metric": metric_key, "label": metric.label if metric else metric_key}
