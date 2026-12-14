"""Pace: where in a match a player's souls drop below what is typical at their rank.

The Deadlock API can average a player's stats at fixed points of a match (every 10% of its length). Asked twice, once for
the player and once for everyone at the player's rank, it gives two curves that line up point by point. This module compares
them with a few plain rules and writes one sentence from the numbers. Nothing here is a score or a guess:

* **Souls** means net worth (souls earned, whether spent or not) at that point of the match.
* **Typical** is the average of the rank's matches in the same window (and on the same hero, when one is chosen).
* **Behind** at a point means your average is under typical by more than the *noise allowance*, the largest of
  - the usual wobble of the two averages (one standard error of each, combined),
  - 3% of typical,
  - 100 souls (so a handful of souls early in the match never counts).
* **Falls behind** at the first point where you are behind and stay behind for the next two points as well (three in a row).
  The last two points of a curve therefore can't start a fall-behind.

Every number the sentence used is returned beside it so the page can show its working.

The API has never been seen here: every field is read defensively, and a curve that doesn't look right gives an honest
"not enough to compare" state, never a made-up sentence.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from typing import Any, Iterable, Mapping, Sequence

RESOLUTION = 10  # percent of the match per point
MIN_GAMES = 10  # fewer of your own games than this and the curve is not a pattern
MIN_RANK_SAMPLES = 100  # fewer rank snapshots than this and "typical" is not typical
MIN_POINTS = 4  # points both curves share; three in a row are needed to call a fall-behind
RUN = 3  # points in a row that make a fall-behind
SHARE = 0.03  # of typical, part of the noise allowance
FLOOR = 100  # souls, part of the noise allowance
DEFAULT_DAYS = 30

CACHE_TTL_S = 600.0
CACHE_MAX = 128


# ---------------------------------------------------------------------------------------------------- reading the API


def _num(value: Any) -> float | None:
    """A finite number from an int, float or numeric string; anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _count(value: Any) -> int | None:
    number = _num(value)
    return int(number) if number is not None and number >= 0 else None


def parse_curve(rows: Any) -> list[dict[str, Any]]:
    """Souls by percent of match, as ``[{"pct", "mean", "std", "samples"}]`` sorted by pct.

    Reads the API's rows (``game_time`` is the percent, ``net_worth_avg`` / ``net_worth_std`` the souls, ``samples`` how many
    snapshots were averaged) and also accepts rows already in this shape. Rows without a usable percent (0 to 100) or mean are
    dropped; if two rows claim the same percent the one with more samples wins.
    """
    if not isinstance(rows, (list, tuple)):
        return []
    best: dict[float, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if "pct" in row:
            pct, mean, std, samples = row.get("pct"), row.get("mean"), row.get("std"), row.get("samples")
        else:
            pct, mean, std, samples = row.get("game_time"), row.get("net_worth_avg"), row.get("net_worth_std"), row.get("samples")
        pct, mean = _num(pct), _num(mean)
        if pct is None or mean is None or not 0 <= pct <= 100:
            continue
        std = _num(std)
        point = {
            "pct": pct if pct != int(pct) else int(pct),
            "mean": mean,
            "std": std if std is not None and std >= 0 else None,
            "samples": _count(samples),
        }
        have = best.get(pct)
        if have is None or (point["samples"] or -1) > (have["samples"] or -1):
            best[pct] = point
    return [best[p] for p in sorted(best)]


def hour_floor(unix: float) -> int:
    """Round a time down to the hour, so a request made a second later asks the API the same question (and is cached)."""
    return int(unix) // 3600 * 3600


def since_unix(days: int, now: float | None = None) -> int:
    return hour_floor(time.time() if now is None else now) - days * 86400


def games_in(curve: Sequence[Mapping[str, Any]]) -> int | None:
    """How many matches fed a curve: each match has a snapshot at 100%, so that point counts them; else the biggest point."""
    if not curve:
        return 0
    at_end = [p["samples"] for p in curve if p["pct"] == 100 and p.get("samples") is not None]
    if at_end:
        return at_end[0]
    known = [p["samples"] for p in curve if p.get("samples") is not None]
    return max(known) if known else None


# ---------------------------------------------------------------------------------------------------- comparing


def _standard_error(point: Mapping[str, Any]) -> float:
    std, samples = point.get("std"), point.get("samples")
    if std is None or not samples:
        return 0.0
    return std / math.sqrt(samples)


def _souls(value: float) -> int:
    """Souls rounded the way a sentence should say them: to 100 from 1,000 up, else to 10."""
    step = 100 if abs(value) >= 1000 else 10
    return int(math.floor(abs(value) / step + 0.5) * step)  # halves round up, not to the even number


def _comma(n: int) -> str:
    return f"{n:,}"


def _list_pcts(pcts: Sequence[Any]) -> str:
    """'20%', '20% and 40%', '20%, 40% and 60%', or the first three then 'and later'."""
    shown = [f"{p}%" for p in pcts[:3]]
    if len(pcts) > 3:
        return ", ".join(shown) + " and later"
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def _end_clause(end: Mapping[str, Any]) -> str:
    gap, allowance = end["gap"], end["allowance"]
    if gap < -allowance:
        return f" By the end you are about {_comma(_souls(gap))} souls under typical."
    if gap > allowance:
        return f" By the end you are about {_comma(_souls(gap))} souls over typical."
    return " By the end you are level with typical."


def how_it_is_worked_out(games: int | None) -> list[str]:
    seen = f"Your curve is built from {games} of your matches in this window. " if games else ""
    return [
        f"Souls means net worth: everything you have earned, spent or not. The API averages it at every {RESOLUTION}% of a match's length.",
        seen + "Typical is the same average for everyone at your rank in the same window, on the same hero if you picked one.",
        f"You count as behind at a point when you are under typical by more than the biggest of: the normal wobble of the two "
        f"averages, {SHARE:.0%} of typical, or {FLOOR} souls.",
        f"You fall behind at the first point where you are behind and stay behind for the next two points ({RUN} in a row). "
        "The last two points can't start one, and a dip that comes and goes is not called a pattern.",
    ]


def _empty(status: str, sentence: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, "sentence": sentence, "points": [], "fall_behind": None, "end": None, "needed": MIN_GAMES, **extra}


def compare(
    you_rows: Any,
    rank_rows: Any,
    *,
    fallback_games: int | None = None,
) -> dict[str, Any]:
    """Line the two curves up and say where, if anywhere, the player falls behind.

    ``fallback_games`` is the player's number of saved games, used only when the API gave no sample counts at all.
    """
    you, rank = parse_curve(you_rows), parse_curve(rank_rows)
    games = games_in(you)
    if games is None:
        games = fallback_games
    rank_games = games_in(rank)

    if not you:
        return _empty("no_data", "No games of yours were found in this window. Try a longer window or a different hero.", games=0, rank_games=rank_games)
    if games is not None and games < MIN_GAMES:
        return _empty(
            "not_enough_games",
            f"Not enough games yet: {games} in this window and {MIN_GAMES} are needed before a pattern means anything.",
            games=games, rank_games=rank_games,
        )
    if not rank or (rank_games is not None and rank_games < MIN_RANK_SAMPLES):
        return _empty(
            "no_baseline",
            "The Deadlock API has too few games at this rank to say what is typical. Try a longer window or all heroes.",
            games=games, rank_games=rank_games,
        )

    mine = {p["pct"]: p for p in you}
    theirs = {p["pct"]: p for p in rank}
    shared = sorted(set(mine) & set(theirs))
    if len(shared) < MIN_POINTS:
        return _empty("too_few_points", "The API sent too few matching points to compare the two curves.", games=games, rank_games=rank_games)

    points: list[dict[str, Any]] = []
    for pct in shared:
        a, b = mine[pct], theirs[pct]
        wobble = math.hypot(_standard_error(a), _standard_error(b))
        allowance = max(wobble, SHARE * abs(b["mean"]), float(FLOOR))
        gap = a["mean"] - b["mean"]
        points.append({
            "pct": pct,
            "you": a["mean"],
            "rank": b["mean"],
            "gap": gap,
            "allowance": allowance,
            "behind": gap < -allowance,
            "you_samples": a["samples"],
            "rank_samples": b["samples"],
        })

    start = next(
        (i for i in range(len(points) - RUN + 1) if all(p["behind"] for p in points[i:i + RUN])),
        None,
    )
    end = points[-1]
    dips = [p["pct"] for p in points if p["behind"]]

    fall_behind = None
    if start is not None:
        first = points[start]
        fall_behind = {k: first[k] for k in ("pct", "you", "rank", "gap", "allowance", "you_samples", "rank_samples")}
        if first["pct"] == 0:
            sentence = "You are behind typical from the start of the match."
        else:
            sentence = f"You keep pace for the first {first['pct']}% of a match, then fall behind."
        status = "behind"
        sentence += _end_clause(end)
    elif not dips:
        status = "keeps_pace"
        sentence = "You keep pace all match." + (_end_clause(end) if end["gap"] > end["allowance"] else "")
    else:
        status = "no_clear_gap"
        shown = _list_pcts(dips)
        sentence = (
            f"You dip under typical at {shown} of a match, but never for {RUN} points in a row, so there is no clear pattern."
        )

    return {
        "status": status,
        "sentence": sentence,
        "points": [
            {**p, "you": round(p["you"]), "rank": round(p["rank"]), "gap": round(p["gap"]), "allowance": round(p["allowance"])}
            for p in points
        ],
        "fall_behind": None if fall_behind is None else {
            **fall_behind, "you": round(fall_behind["you"]), "rank": round(fall_behind["rank"]),
            "gap": round(fall_behind["gap"]), "allowance": round(fall_behind["allowance"]),
        },
        "end": {k: (round(end[k]) if isinstance(end[k], float) else end[k]) for k in ("pct", "you", "rank", "gap", "allowance")},
        "games": games,
        "rank_games": rank_games,
        "needed": MIN_GAMES,
        "rule": {"run": RUN, "share": SHARE, "floor": FLOOR, "resolution": RESOLUTION},
        "notes": how_it_is_worked_out(games),
    }


# ---------------------------------------------------------------------------------------------------- a small cache


class TtlCache:
    """Remembers answers for a few minutes, never more than ``max_size`` of them (the oldest go first)."""

    def __init__(self, ttl: float = CACHE_TTL_S, max_size: int = CACHE_MAX) -> None:
        self.ttl = ttl
        self.max_size = max_size
        self._items: "OrderedDict[Any, tuple[float, Any]]" = OrderedDict()

    def get(self, key: Any, now: float | None = None) -> Any | None:
        now = time.monotonic() if now is None else now
        item = self._items.get(key)
        if item is None:
            return None
        if now - item[0] > self.ttl:
            del self._items[key]
            return None
        return item[1]

    def put(self, key: Any, value: Any, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._items[key] = (now, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


def saved_game_count(games: Iterable[Mapping[str, Any]], hero_id: int | None, since: int) -> int:
    """How many saved games are inside the window (and on the hero), for when the API gave no sample counts."""
    count = 0
    for g in games:
        if hero_id is not None and g.get("hero_id") != hero_id:
            continue
        started = _num(g.get("start_time"))
        if started is not None and started >= since:
            count += 1
    return count
