"""Death heatmaps.

Two layers, with very different footing:

Players at your rank   /v1/analytics/kill-death-stats. A typed endpoint that returns deaths per cell
                       of a 128 by 128 grid. This part follows the API's own description.
Your own deaths        Read from a match's recorded player paths. The API's docs describe those paths
                       (positions sampled over time, health that drops to zero at a death) but not their
                       exact JSON layout, and this could not be tried against the live API. So the reader
                       is defensive: when a match does not look the way it expects, that match is counted as
                       unreadable and the keys it did have are reported, instead of guessing.

Pure functions: API rows in, JSON out.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

Row = Mapping[str, Any]

GRID = 64  # cells per side of the density grid sent to the browser
RASTER = 128  # the API's kill-death grid is 128 by 128
PAIR_TOLERANCE_SAMPLES = 3  # a death and the health drop that shows it can be a few samples apart
MAX_KEYS = 24


# --------------------------------------------------------------------------- the rank layer


def rank_layer(rows: Sequence[Row]) -> dict[str, Any] | None:
    """Deaths per cell at a rank, as a sparse density grid. None if there is nothing to draw."""
    cells = [
        (r["position_x"], r["position_y"], r.get("deaths") or 0)
        for r in rows
        if isinstance(r.get("position_x"), int) and isinstance(r.get("position_y"), int) and (r.get("deaths") or 0) > 0
    ]
    if not cells:
        return None
    xs = [c[0] for c in cells]
    ys = [c[1] for c in cells]
    if min(xs) >= 0 and max(xs) < RASTER and min(ys) >= 0 and max(ys) < RASTER:
        x0, y0, span_x, span_y, domain = 0, 0, RASTER, RASTER, "grid"
    else:  # not the 128 grid we were told about, so spread the data over its own extent
        x0, y0 = min(xs), min(ys)
        span_x, span_y = max(xs) - x0 + 1, max(ys) - y0 + 1
        domain = "extent"
    acc: dict[tuple[int, int], float] = {}
    for x, y, deaths in cells:
        key = (min(GRID - 1, int((x - x0) / span_x * GRID)), min(GRID - 1, int((y - y0) / span_y * GRID)))
        acc[key] = acc.get(key, 0) + deaths
    return {
        "size": GRID,
        "cells": [[i, j, w] for (i, j), w in sorted(acc.items())],
        "deaths": sum(c[2] for c in cells),
        "domain": domain,
    }


# --------------------------------------------------------------------------- reading a match's paths


def _numbers(value: Any) -> list[float | None] | None:
    if not isinstance(value, list) or not value:
        return None
    if not all(v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)) for v in value):
        return None
    return list(value)


def _pick(*sources: Mapping[str, Any], key: str) -> Any:
    for src in sources:
        if isinstance(src, Mapping) and src.get(key) is not None:
            return src[key]
    return None


def _keys(*nodes: Any) -> list[str]:
    seen: list[str] = []
    for node in nodes:
        if isinstance(node, Mapping):
            seen.extend(k for k in node if isinstance(k, str) and k not in seen)
    return seen[:MAX_KEYS]


def _paths_block(raw: Mapping[str, Any]) -> Any:
    info = raw.get("match_info") if isinstance(raw, Mapping) else None
    for holder in (info, raw):
        if isinstance(holder, Mapping) and holder.get("match_paths") is not None:
            return holder["match_paths"]
    return None


def _entry_for(paths: Any, slot: Any, me: Row) -> Any:
    """This player's path: the entry whose player_slot matches theirs (or one nested inside their own record)."""
    if isinstance(me.get("match_paths"), Mapping):
        return me["match_paths"]
    entries: Any = paths
    if isinstance(paths, Mapping):
        entries = paths.get("paths") or paths.get("players") or paths.get("player_paths")
        if isinstance(entries, Mapping):
            hit = entries.get(str(slot))
            return hit if hit is not None else entries.get(slot)
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, Mapping) and entry.get("player_slot") == slot:
                return entry
    return None


def own_deaths(raw: Mapping[str, Any], account_id: int) -> dict[str, Any]:
    """Where this player died in one match.

    Returns {"status": "ok", "points": [[world_x, world_y], ...], "bounds": [...], "method": ...} or
    {"status": "unreadable", "reason": ..., "keys": [...]}. Never raises.
    """
    info = raw.get("match_info") if isinstance(raw, Mapping) else None
    listed = info.get("players") if isinstance(info, Mapping) else None
    players = [p for p in listed if isinstance(p, Mapping)] if isinstance(listed, list) else []
    me = next((p for p in players if p.get("account_id") == account_id), None)
    if me is None:
        return {"status": "unreadable", "reason": "not_in_match", "keys": []}

    paths = _paths_block(raw)
    if paths is None and not isinstance(me.get("match_paths"), Mapping):
        return {"status": "unreadable", "reason": "no_paths", "keys": _keys(info, raw)}
    entry = _entry_for(paths, me.get("player_slot"), me)
    if not isinstance(entry, Mapping):
        return {"status": "unreadable", "reason": "no_entry_for_player", "keys": _keys(paths, info)}

    xs, ys, health = _numbers(entry.get("x_pos")), _numbers(entry.get("y_pos")), _numbers(entry.get("health"))
    if not xs or not ys or not health or not (len(xs) == len(ys) == len(health)):
        return {"status": "unreadable", "reason": "unexpected_arrays", "keys": _keys(entry, paths)}

    sources = (entry, paths if isinstance(paths, Mapping) else {})
    bounds = [_pick(*sources, key=k) for k in ("x_min", "x_max", "y_min", "y_max")]
    res = [_pick(*sources, key=k) for k in ("x_resolution", "y_resolution")]
    numeric = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    if not all(numeric(v) for v in bounds + res) or bounds[1] <= bounds[0] or bounds[3] <= bounds[2] or min(res) <= 0:
        return {"status": "unreadable", "reason": "no_bounds", "keys": _keys(entry, paths)}
    x_min, x_max, y_min, y_max = bounds
    x_res, y_res = res

    duration = (info or {}).get("duration_s")
    interval = _pick(*sources, key="interval_s")
    if not numeric(interval) or interval <= 0:
        interval = (duration / len(health)) if numeric(duration) and duration > 0 else 1

    def world(i: int) -> list[float]:
        return [round(x_min + xs[i] / x_res * (x_max - x_min), 1), round(y_min + ys[i] / y_res * (y_max - y_min), 1)]

    def alive(i: int) -> bool:
        return health[i] is not None and health[i] > 0 and xs[i] is not None and ys[i] is not None

    # a drop from alive to zero shows a death; the spot is the last sample where they were still alive
    drops: list[tuple[int, int]] = []  # (index of first dead sample, index of last alive sample)
    for i in range(1, len(health)):
        if health[i] == 0 and alive(i - 1):
            drops.append((i, i - 1))

    listed = None
    details = me.get("death_details")
    if isinstance(details, list):
        listed = sorted(
            d["game_time_s"] for d in details if isinstance(d, Mapping) and isinstance(d.get("game_time_s"), (int, float)) and d["game_time_s"] >= 0
        )

    points: list[list[float]] = []
    if me.get("deaths") == 0:
        method = "none"  # they never died, so any health drop is something else (a revive, say)
    elif listed:
        free = list(drops)
        tolerance = PAIR_TOLERANCE_SAMPLES * interval + 3
        for t in listed:
            best = min(free, key=lambda d: abs(d[0] * interval - t), default=None)
            if best is not None and abs(best[0] * interval - t) <= tolerance:
                free.remove(best)
                points.append(world(best[1]))
        method = "death_details"
    else:  # the API did not say when they died, so use the health drops (a revive would show up as one too)
        points = [world(last_alive) for _, last_alive in drops]
        method = "health_drops"
    return {
        "status": "ok",
        "points": points,
        "method": method,
        "deaths_listed": len(listed) if listed is not None else None,
        "bounds": [x_min, x_max, y_min, y_max],
    }


def own_layer(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Combine per-match results into one density grid, with honest counts of what could and could not be read."""
    ok = [r for r in results if r.get("status") == "ok"]
    bad = [r for r in results if r.get("status") != "ok"]
    out: dict[str, Any] = {
        "matches_read": len(ok),
        "matches_unreadable": len(bad),
        "reasons": sorted({r.get("reason") or "unknown" for r in bad}),
        "keys": sorted({k for r in bad for k in r.get("keys", [])})[:MAX_KEYS],
        "inferred": sum(1 for r in ok if r.get("method") == "health_drops"),
        "layer": None,
        "deaths": 0,
    }
    if not ok:
        return out
    # all matches share one map, so use the first match's bounds for every point
    x_min, x_max, y_min, y_max = ok[0]["bounds"]
    acc: dict[tuple[int, int], float] = {}
    total = 0
    for r in ok:
        for wx, wy in r["points"]:
            u, v = (wx - x_min) / (x_max - x_min), (wy - y_min) / (y_max - y_min)
            if not (0 <= u <= 1 and 0 <= v <= 1):
                continue
            key = (min(GRID - 1, int(u * GRID)), min(GRID - 1, int((1 - v) * GRID)))  # world y points up, pictures point down
            acc[key] = acc.get(key, 0) + 1
            total += 1
    out["deaths"] = total
    if total:
        out["layer"] = {"size": GRID, "cells": [[i, j, w] for (i, j), w in sorted(acc.items())], "deaths": total, "domain": "world"}
    return out
