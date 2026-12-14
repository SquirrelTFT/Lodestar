"""Hero-pool advice: which heroes to keep, which to drop and which to try.

Pure functions over rows the server has already fetched, so none of this needs a network or a database.

The rules, all of them numbers you can see on the page:

* **Keep.** A hero you have played at least ``MIN_KEEP_GAMES`` times and win ``KEEP_GAP`` or more above what players at your
  rank win on that hero. Ordered by the pessimistic win rate (the Wilson bound the tier list uses), so a long record
  beats a short lucky one.
* **Drop.** A hero you have played at least ``MIN_DROP_GAMES`` times and win ``DROP_GAP`` or more below what players at
  your rank win on it. Dropping needs more games and a bigger gap than keeping, because telling someone to stop playing a
  hero on a few games is the worse mistake.
* **Try.** A hero players at your rank win with clearly more than half the time (at least ``MIN_TRY_MATCHES`` games, and the
  pessimistic win rate still above ``TRY_MIN_LOWER``) that you have played fewer than ``TRY_PLAYED_BELOW`` times lately.
  Only heroes that can be played right now. A hero you lost every game with, over three or more games, is not suggested.

Each line carries ``clear``: true when even the pessimistic end of your win rate is on the same side of the typical win rate,
so a small sample is never presented as settled. Everything is measured over the games the API still lists for the player.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

from .coach import MIN_BASELINE_MATCHES, baseline_by_hero, did_win, select_games
from .heroes import wilson_lower_bound

Row = Mapping[str, Any]

MIN_TOTAL_GAMES = 20  # below this there is nothing to advise on
MIN_KEEP_GAMES = 10
MIN_DROP_GAMES = 12
KEEP_GAP = 0.03  # three points above typical
DROP_GAP = 0.06  # six points below typical
MIN_TRY_MATCHES = 1000  # games on record at the player's rank before a win rate means much
TRY_MIN_LOWER = 0.50
TRY_PLAYED_BELOW = 5  # "fewer than five games"
TRY_ALL_LOSSES_AT = 3  # lost every one of three or more: not suggested
MAX_KEEP = 3
MAX_DROP = 2
MAX_TRY = 3

_ANY = 10**9


def _percent(value: float) -> int:
    return int(round(value * 100))


def _upper_bound(wins: int, games: int) -> float:
    """The optimistic end of a win rate: the mirror of the pessimistic one."""
    return 1.0 - wilson_lower_bound(games - wins, games)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def tally(games: Iterable[Row]) -> dict[int, dict[str, int]]:
    """Games and wins per hero, from games that count (matchmaking, not abandoned)."""
    counts: dict[int, dict[str, int]] = defaultdict(lambda: {"games": 0, "wins": 0})
    for g in select_games(list(games), max_matches=_ANY, min_duration_s=0, max_duration_s=_ANY):
        hero_id = g.get("hero_id")
        if not isinstance(hero_id, int) or isinstance(hero_id, bool):
            continue
        counts[hero_id]["games"] += 1
        counts[hero_id]["wins"] += 1 if did_win(g) else 0
    return dict(counts)


def _name(hero_id: int, names: Mapping[int, str]) -> str:
    return names.get(hero_id) or f"Hero {hero_id}"


def _keep_or_drop(
    hero_id: int, mine: Mapping[str, int], expected: float, names: Mapping[int, str], icons: Mapping[int, str]
) -> dict[str, Any]:
    games, wins = mine["games"], mine["wins"]
    rate = wins / games
    gap = rate - expected
    low = wilson_lower_bound(wins, games)
    high = _upper_bound(wins, games)
    return {
        "hero_id": hero_id,
        "name": _name(hero_id, names),
        "icon": icons.get(hero_id),
        "games": games,
        "wins": wins,
        "win_rate": round(rate, 4),
        "expected_win_rate": round(expected, 4),
        "gap": round(gap, 4),
        "low": round(low, 4),
        "high": round(high, 4),
        "clear": low > expected if gap > 0 else high < expected,
    }


def _sentence(row: Mapping[str, Any]) -> str:
    points = abs(_percent(row["win_rate"]) - _percent(row["expected_win_rate"]))
    side = "over" if row["gap"] > 0 else "under"
    first = (
        f"{_plural(row['games'], 'game')}, {points} points {side} typical: you win {_percent(row['win_rate'])}% of them, "
        f"players at your rank win {_percent(row['expected_win_rate'])}% on this hero."
    )
    if row["clear"]:
        return first + " That gap is bigger than luck explains."
    return first + f" That is still within what luck can do over {row['games']} games, so treat it as a lean, not a verdict."


def _try_row(
    hero_id: int, record: Mapping[str, float], mine: Mapping[str, int], names: Mapping[int, str], icons: Mapping[int, str]
) -> dict[str, Any]:
    matches = int(record["matches"])
    wins = float(record["win_rate"]) * matches
    low = wilson_lower_bound(wins, matches)
    played = mine["games"]
    history = (
        "You haven't played it in your listed games."
        if not played
        else f"You have played it {_plural(played, 'time')} ({mine['wins']} won)."
    )
    return {
        "hero_id": hero_id,
        "name": _name(hero_id, names),
        "icon": icons.get(hero_id),
        "games": played,
        "wins": mine["wins"],
        "rank_win_rate": round(float(record["win_rate"]), 4),
        "rank_matches": matches,
        "rank_low": round(low, 4),
        "text": (
            f"Players at your rank win {_percent(float(record['win_rate']))}% with {_name(hero_id, names)} over {matches:,} games, "
            f"and at least {_percent(low)}% allowing for chance. {history}"
        ),
    }


def rules() -> list[str]:
    """The rules in words, for the page to show under the lists."""
    return [
        f"Keep: at least {MIN_KEEP_GAMES} games on the hero and a win rate {_percent(KEEP_GAP)} points or more above what players at your rank win on it.",
        f"Drop: at least {MIN_DROP_GAMES} games and a win rate {_percent(DROP_GAP)} points or more below.",
        f"Try: players at your rank win with it clearly more than half the time (at least {MIN_TRY_MATCHES:,} games, and still over "
        f"{_percent(TRY_MIN_LOWER)}% after allowing for chance), and you have played it fewer than {TRY_PLAYED_BELOW} times.",
        "A line says 'bigger than luck explains' only when even the unlucky end of your win rate is on the same side of typical.",
    ]


def build_pool(
    games: Sequence[Row],
    baseline_rows: Iterable[Row],
    names: Mapping[int, str],
    icons: Mapping[int, str] | None = None,
    playable: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Keep / drop / try lists. ``playable`` is the ids of heroes that can be picked now (None: no information, so no filter)."""
    icons = icons or {}
    counts = tally(games)
    total = sum(c["games"] for c in counts.values())
    out: dict[str, Any] = {
        "enough": total >= MIN_TOTAL_GAMES,
        "games": total,
        "needed": MIN_TOTAL_GAMES,
        "keep": [],
        "drop": [],
        "try": [],
        "steady": 0,
        "baseline": False,
        "rules": rules(),
    }
    if not out["enough"]:
        return out

    baseline = baseline_by_hero(baseline_rows, min_matches=MIN_BASELINE_MATCHES)
    out["baseline"] = bool(baseline)
    if not baseline:
        return out

    keep: list[dict[str, Any]] = []
    drop: list[dict[str, Any]] = []
    judged = 0
    for hero_id, mine in counts.items():
        record = baseline.get(hero_id)
        if not record or mine["games"] < MIN_KEEP_GAMES:
            continue
        judged += 1
        row = _keep_or_drop(hero_id, mine, float(record["win_rate"]), names, icons)
        if row["gap"] >= KEEP_GAP:
            keep.append(row)
        elif row["gap"] <= -DROP_GAP and mine["games"] >= MIN_DROP_GAMES:
            drop.append(row)
    for row in keep + drop:
        row["text"] = _sentence(row)
    keep.sort(key=lambda r: (-r["low"], -r["games"], r["hero_id"]))
    drop.sort(key=lambda r: (r["gap"], -r["games"], r["hero_id"]))
    out["keep"] = keep[:MAX_KEEP]
    out["drop"] = drop[:MAX_DROP]
    out["steady"] = max(0, judged - len(keep) - len(drop))

    shown = {r["hero_id"] for r in keep + drop}
    can_play = set(playable) if playable is not None else None
    options: list[tuple[float, int, dict[str, Any]]] = []
    for hero_id, record in baseline.items():
        if hero_id in shown or (can_play is not None and hero_id not in can_play):
            continue
        matches = float(record["matches"])
        if matches < MIN_TRY_MATCHES:
            continue
        low = wilson_lower_bound(float(record["win_rate"]) * matches, matches)
        if low <= TRY_MIN_LOWER:
            continue
        mine = counts.get(hero_id, {"games": 0, "wins": 0})
        if mine["games"] >= TRY_PLAYED_BELOW:
            continue
        if mine["games"] >= TRY_ALL_LOSSES_AT and mine["wins"] == 0:
            continue
        options.append((low, hero_id, _try_row(hero_id, record, mine, names, icons)))
    options.sort(key=lambda t: (-t[0], t[1]))
    out["try"] = [row for _, _, row in options[:MAX_TRY]]
    return out
