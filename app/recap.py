"""The "since you last opened" recap: what happened in the games you hadn't seen yet.

Pure functions over saved games. The recap says nothing it cannot count: no earlier visit means no comparison, a quiet
stretch says so, and "best hero" is named only when a hero has at least ``MIN_BEST_GAMES`` games in the stretch and a winning record.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

from .coach import did_win, select_games

Row = Mapping[str, Any]

MIN_BEST_GAMES = 2
LAST_OPEN_PREFIX = "last_open:"
INDEX_KEY = "last_open_index"
MAX_REMEMBERED = 120  # players whose last visit is kept per person (the public site caps a person at 200 stored values in all); the least recently seen are forgotten


def last_open_key(account_id: int) -> str:
    return f"{LAST_OPEN_PREFIX}{account_id}"


def _ended(game: Row) -> int:
    return int(game.get("start_time") or 0) + int(game.get("match_duration_s") or 0)


def _best_hero(games: Sequence[Row], names: Mapping[int, str], icons: Mapping[int, str]) -> dict[str, Any] | None:
    by_hero: dict[int, list[bool]] = defaultdict(list)
    for g in games:
        hero_id = g.get("hero_id")
        if isinstance(hero_id, int) and not isinstance(hero_id, bool):
            by_hero[hero_id].append(did_win(g))
    candidates = [
        (sum(results) / len(results), len(results), -hero_id, hero_id, sum(results))
        for hero_id, results in by_hero.items()
        if len(results) >= MIN_BEST_GAMES
    ]
    candidates = [c for c in candidates if c[0] > 0.5]
    if not candidates:
        return None
    rate, n, _, hero_id, wins = max(candidates)
    return {
        "hero_id": hero_id,
        "name": names.get(hero_id) or f"Hero {hero_id}",
        "icon": icons.get(hero_id),
        "games": n,
        "wins": wins,
        "win_rate": round(rate, 4),
    }


def build_recap(
    games: Sequence[Row],
    last_open: int | None,
    now: int,
    names: Mapping[int, str] | None = None,
    icons: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """``state`` is ``first_visit`` (no earlier visit on record), ``quiet`` (no new games) or ``games``."""
    if last_open is None:
        return {"state": "first_visit"}
    names = names or {}
    icons = icons or {}
    played = select_games(list(games), max_matches=10**9, min_duration_s=0, max_duration_s=10**9)
    fresh = sorted((g for g in played if _ended(g) > last_open), key=_ended)
    base = {"since": last_open, "away_days": max(0, (now - last_open) // 86400)}
    if not fresh:
        return {"state": "quiet", **base, "games": 0}
    wins = sum(1 for g in fresh if did_win(g))
    return {
        "state": "games",
        **base,
        "games": len(fresh),
        "wins": wins,
        "losses": len(fresh) - wins,
        "win_rate": round(wins / len(fresh), 4),
        "best_hero": _best_hero(fresh, names, icons),
    }
