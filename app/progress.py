"""Saved history, the focus goal and progress tracking.

Pure functions: they take rows that the store already holds and return JSON-serialisable
results, so none of this needs a network or a database to be tested.

A focus goal means "for my next N games, work on <metric>". When it is set we remember the
player's average for that metric over their recent games. Every game that starts after that
moment counts towards the goal, and we compare the average of those games with the starting
average. With only ten or so games the comparison is noisy, so the result also says whether the
change is big enough to be unlikely luck.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .coach import METRICS, METRICS_BY_KEY, NotEnoughData, Metric, did_win, format_value, select_games

Row = Mapping[str, Any]

DEFAULT_TARGET_GAMES = 10
MIN_TARGET_GAMES = 3
MAX_TARGET_GAMES = 50
BASELINE_GAMES = 50  # how many recent games set the starting average
MIN_BASELINE_GAMES = 8
CHANGE_THRESHOLD = 0.05  # under 5% either way counts as no change
LIKELY_REAL_Z = 1.64
TREND_BLOCK = 10
TREND_BLOCKS = 12
SERIES_LIMIT = 40
ANY_LENGTH = 10**9

#: metrics that exist for every single game (accuracy is only a lifetime average, so it cannot be tracked)
TRACKABLE: tuple[Metric, ...] = tuple(m for m in METRICS if m.game_field)
TRACKABLE_KEYS = tuple(m.key for m in TRACKABLE)


def _values(metric: Metric, games: Sequence[Row]) -> list[float]:
    assert metric.game_field is not None
    return [float(g.get(metric.game_field) or 0) for g in games]


def _mean_sd(values: Sequence[float]) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    mean = sum(values) / n
    if n == 1:
        return mean, 0.0
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))


def _window(min_minutes: int, max_minutes: int) -> dict[str, int]:
    return {"min_minutes": int(min_minutes), "max_minutes": int(max_minutes)}


def _select(games: Sequence[Row], window: Mapping[str, int], limit: int = ANY_LENGTH) -> list[Row]:
    return select_games(
        games,
        max_matches=limit,
        min_duration_s=int(window["min_minutes"]) * 60,
        max_duration_s=int(window["max_minutes"]) * 60,
    )


# --------------------------------------------------------------------------- snapshots


def snapshot_from_report(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """The part of an analysis worth keeping: how the player compared with their rank."""
    recent = report.get("recent") or []
    overview = report.get("overview") or {}
    if not recent or not overview:
        return None
    newest = recent[0]
    return {
        "newest_match_id": newest.get("match_id"),
        "newest_start_time": newest.get("start_time"),
        "games": overview.get("games"),
        "win_rate": overview.get("win_rate"),
        "expected_win_rate": overview.get("expected_win_rate"),
        "kda": overview.get("kda"),
        "expected_kda": overview.get("expected_kda"),
        "metrics": {
            m["key"]: {"you": m["you"], "expected": m["expected"], "delta_pct": m["delta_pct"], "status": m["status"]}
            for m in report.get("metrics") or []
        },
    }


def gap_changes(snapshots: Sequence[Row]) -> list[dict[str, Any]]:
    """How far from typical each metric was at the first saved analysis and at the latest one."""
    if len(snapshots) < 2:
        return []
    first, last = snapshots[0], snapshots[-1]
    out = []
    for m in METRICS:
        a = (first.get("metrics") or {}).get(m.key)
        b = (last.get("metrics") or {}).get(m.key)
        if not a or not b:
            continue
        out.append(
            {
                "key": m.key,
                "label": m.label,
                "then": a["delta_pct"],
                "now": b["delta_pct"],
                "change": round(b["delta_pct"] - a["delta_pct"], 4),
            }
        )
    return sorted(out, key=lambda r: -r["change"])


# --------------------------------------------------------------------------- trend


def trend(games: Sequence[Row], window: Mapping[str, int]) -> list[dict[str, Any]]:
    """Blocks of ten games in order, oldest first, so a slow improvement shows as a line."""
    chosen = _select(games, window)  # newest first
    blocks = []
    for start in range(0, len(chosen) - TREND_BLOCK + 1, TREND_BLOCK):
        block = chosen[start : start + TREND_BLOCK]
        entry: dict[str, Any] = {
            "games": len(block),
            "ended": block[0].get("start_time"),
            "win_rate": sum(1 for g in block if did_win(g)) / len(block),
        }
        for m in TRACKABLE:
            entry[m.key] = sum(_values(m, block)) / len(block)
        blocks.append(entry)
        if len(blocks) >= TREND_BLOCKS:
            break
    blocks.reverse()
    return blocks if len(blocks) >= 2 else []


# --------------------------------------------------------------------------- the goal


def make_focus(
    metric_key: str,
    games: Sequence[Row],
    *,
    expected: float | None,
    now: int,
    target_games: int = DEFAULT_TARGET_GAMES,
    min_minutes: int = 25,
    max_minutes: int = 45,
) -> dict[str, Any]:
    """Start a goal. `games` is everything saved for the player."""
    metric = METRICS_BY_KEY.get(metric_key)
    if metric is None or metric.game_field is None:
        raise ValueError("That metric can't be tracked game by game.")
    if not MIN_TARGET_GAMES <= target_games <= MAX_TARGET_GAMES:
        raise ValueError(f"Choose between {MIN_TARGET_GAMES} and {MAX_TARGET_GAMES} games.")
    window = _window(min_minutes, max_minutes)
    basis = _select(games, window, BASELINE_GAMES)
    if len(basis) < MIN_BASELINE_GAMES:
        raise NotEnoughData(
            f"Only {len(basis)} saved game(s) fit the match-length window; at least {MIN_BASELINE_GAMES} are needed "
            "to know where you are starting from."
        )
    mean, sd = _mean_sd(_values(metric, basis))
    newest = max((g.get("start_time") or 0) for g in games)
    return {
        "metric": metric.key,
        "set_at": int(now),
        "since_start_time": int(newest),
        "target_games": int(target_games),
        "baseline": mean,
        "baseline_sd": sd,
        "baseline_games": len(basis),
        "expected": expected,
        "window": window,
    }


def progress(focus: Mapping[str, Any], games: Sequence[Row], *, expected: float | None = None) -> dict[str, Any]:
    """Where the goal stands, from the games played since it was set."""
    metric = METRICS_BY_KEY[focus["metric"]]
    target = int(focus["target_games"])
    window = focus["window"]
    after = [g for g in _select(games, window) if (g.get("start_time") or 0) > focus["since_start_time"]]
    after.sort(key=lambda g: (g.get("start_time") or 0, g.get("match_id") or 0))
    counted = after[:target]
    values = _values(metric, counted)

    baseline = float(focus["baseline"])
    current = sum(values) / len(values) if values else None
    typical = expected if expected is not None else focus.get("expected")

    change = None
    z = None
    if current is not None and baseline > 0:
        change = (baseline - current) / baseline if metric.lower_is_better else (current - baseline) / baseline
        if len(values) >= 2:
            _, sd_after = _mean_sd(values)
            n_before = max(int(focus.get("baseline_games") or 0), 1)
            se = math.sqrt(float(focus.get("baseline_sd") or 0) ** 2 / n_before + sd_after**2 / len(values))
            if se > 0:
                diff = baseline - current if metric.lower_is_better else current - baseline
                z = diff / se

    done = len(counted) >= target
    if not counted:
        verdict = "waiting"
    elif not done:
        verdict = "collecting"
    elif change is not None and change >= CHANGE_THRESHOLD:
        verdict = "improved"
    elif change is not None and change <= -CHANGE_THRESHOLD:
        verdict = "worse"
    else:
        verdict = "flat"

    reached_typical = None
    if current is not None and typical:
        reached_typical = current <= typical if metric.lower_is_better else current >= typical

    return {
        "metric": metric.key,
        "label": metric.label,
        "kind": metric.kind,
        "lower_is_better": metric.lower_is_better,
        "target_games": target,
        "games_done": len(counted),
        "extra_games": len(after) - len(counted),
        "done": done,
        "verdict": verdict,
        "baseline": baseline,
        "baseline_fmt": format_value(metric, baseline),
        "baseline_games": focus.get("baseline_games"),
        "current": current,
        "current_fmt": format_value(metric, current) if current is not None else None,
        "expected": typical,
        "expected_fmt": format_value(metric, typical) if typical else None,
        "reached_typical": reached_typical,
        "change_pct": None if change is None else round(change, 4),
        "likely_real": None if z is None else abs(z) >= LIKELY_REAL_Z,
        "set_at": focus.get("set_at"),
        "tip": metric.tip,
        "series": [
            {"match_id": g.get("match_id"), "value": v, "win": did_win(g)}
            for g, v in zip(after[:SERIES_LIMIT], _values(metric, after[:SERIES_LIMIT]))
        ],
    }


def outcome_of(result: Mapping[str, Any]) -> dict[str, Any]:
    """What gets written to the log when a goal ends."""
    if not result["games_done"]:
        status = "dropped"
    elif result["done"]:
        status = result["verdict"]
    else:
        status = "stopped early"
    return {
        "status": status,
        "label": result["label"],
        "kind": result["kind"],
        "lower_is_better": result["lower_is_better"],
        "games_done": result["games_done"],
        "target_games": result["target_games"],
        "final": result["current"],
        "final_fmt": result["current_fmt"],
        "baseline_fmt": result["baseline_fmt"],
        "change_pct": result["change_pct"],
    }


# --------------------------------------------------------------------------- everything the Progress tab needs


def tracking(
    *,
    games: Sequence[Row],
    focus: Mapping[str, Any] | None,
    snapshots: Sequence[Row],
    past: Sequence[Row],
    window: Mapping[str, int],
) -> dict[str, Any]:
    latest = snapshots[-1] if snapshots else None
    expected = None
    if focus and latest:
        expected = ((latest.get("metrics") or {}).get(focus["metric"]) or {}).get("expected")
    options = []
    for m in TRACKABLE:
        stat = ((latest or {}).get("metrics") or {}).get(m.key) or {}
        options.append(
            {
                "key": m.key,
                "label": m.label,
                "kind": m.kind,
                "lower_is_better": m.lower_is_better,
                "you_fmt": format_value(m, stat["you"]) if "you" in stat else None,
                "expected_fmt": format_value(m, stat["expected"]) if "expected" in stat else None,
                "status": stat.get("status"),
            }
        )
    return {
        "saved_games": len(games),
        "saved_since": min((g.get("start_time") or 0 for g in games), default=None) or None,
        "analyses": len(snapshots),
        "focus": progress(focus, games, expected=expected) if focus else None,
        "trend": trend(games, window),
        "gap_changes": gap_changes(snapshots),
        "past": list(past),
        "options": options,
    }
