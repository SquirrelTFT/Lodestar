"""People: who you win with, who beats you, and how two players compare.

Everything here is plain arithmetic on rows the Deadlock API returns, with a rule you can read for every sentence the page
shows. No row from the API has been seen by this code, so every field is read defensively: a malformed row is skipped, never
guessed at.

Duos and nemeses
----------------
* A **duo** is a teammate you have played at least ``MIN_DUO_GAMES`` games with. Your record with them is set against your
  record in the games without them, counted from the same list of games, so the two numbers describe the same stretch of play.
  The gap is called "clear" only when the with-them win rate's 95% range (Wilson) does not contain your without-them win rate.
* A **nemesis** is an opponent you have faced at least ``MIN_NEMESIS_GAMES`` times and beaten in under
  ``NEMESIS_MAX_WIN_RATE`` of those games. They are listed by the number of games lost, shown neutrally ("You have lost 9
  of 12 games against X"), and there is no "worst player" ranking of anyone.
* Anything under ``SMALL_SAMPLE`` games is labelled a small sample.

Compare
-------
Two players' grade tables side by side. Each player is graded against players at THEIR OWN rank, exactly as on their own
report card, so a B for a Diamond and a B for a Platinum player mean "same distance above your own rank", not "same level of
play". The page says so whenever the ranks differ.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence

from .coach import MATCHMAKING_MODES, NORMAL_GAME_MODE, did_win

MIN_DUO_GAMES = 5  # fewer games together say nothing about how you play with someone
MIN_SOLO_GAMES = 5  # and a "without them" record needs the same
MIN_NEMESIS_GAMES = 8
NEMESIS_MAX_WIN_RATE = 0.40  # you beat them in under 40% of your games
SMALL_SAMPLE = 20  # under this many games a win rate is labelled a small sample
MAX_DUOS = 5
MAX_NEMESES = 3
MAX_SHARED_HEROES = 6
MAX_ACCOUNT_ID = 4_294_967_295
WILSON_Z = 1.96  # a 95% range

Row = Mapping[str, Any]


def _count(value: Any) -> int | None:
    """A non-negative whole number, or None. Accepts "12" and 12.0 because the API's number types are unverified."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return value if isinstance(value, int) and value >= 0 else None


def valid_account_id(value: Any) -> int | None:
    n = _count(value)
    return n if n is not None and 1 <= n <= MAX_ACCOUNT_ID else None


def wilson(wins: int, games: int, z: float = WILSON_Z) -> tuple[float, float] | None:
    """The 95% range a true win rate probably lies in, given `wins` out of `games`."""
    if games <= 0 or wins < 0 or wins > games:
        return None
    p = wins / games
    denom = 1 + z * z / games
    centre = (p + z * z / (2 * games)) / denom
    half = z * math.sqrt(p * (1 - p) / games + z * z / (4 * games * games)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _rate(wins: int, games: int) -> float | None:
    return round(wins / games, 4) if games > 0 else None


# --------------------------------------------------------------------------- your own record


def results_by_match(history: Iterable[Row]) -> dict[int, bool]:
    """match id -> did you win, for normal matchmaking games (bot, custom and other modes are left out)."""
    results: dict[int, bool] = {}
    for game in history or []:
        if not isinstance(game, Mapping):
            continue
        match_id = _count(game.get("match_id"))
        if match_id is None or game.get("game_mode") != NORMAL_GAME_MODE or game.get("match_mode") not in MATCHMAKING_MODES:
            continue
        results[match_id] = bool(did_win(game))
    return results


def record(results: Mapping[int, bool]) -> dict[str, Any]:
    games = len(results)
    wins = sum(1 for won in results.values() if won)
    return {"games": games, "wins": wins, "win_rate": _rate(wins, games)}


def _match_ids(row: Row) -> set[int]:
    ids = row.get("matches")
    if not isinstance(ids, (list, tuple)):
        return set()
    return {n for n in (_count(i) for i in ids) if n is not None}


# --------------------------------------------------------------------------- duos


def build_duos(
    mates: Sequence[Row] | None, results: Mapping[int, bool], *, me: int, saved: Mapping[int, Row] | None = None
) -> dict[str, Any]:
    """Your best-known teammates, each with your record with them against your record without them."""
    saved = saved or {}
    overall = record(results)
    duos: list[dict[str, Any]] = []
    for row in mates or []:
        if not isinstance(row, Mapping):
            continue
        mate = valid_account_id(row.get("mate_id"))
        played, wins = _count(row.get("matches_played")), _count(row.get("wins"))
        if mate is None or mate == me or played is None or wins is None or wins > played:
            continue
        ids = _match_ids(row)
        seen = {m: results[m] for m in ids if m in results}
        if seen:  # the normal case: count both sides from the same list of games
            games, won = len(seen), sum(1 for w in seen.values() if w)
            without = {m: w for m, w in results.items() if m not in ids}
            solo_games, solo_wins = len(without), sum(1 for w in without.values() if w)
            basis = "history"
        else:  # no match list to match against: use the API's own totals and say there is no solo comparison
            games, won, solo_games, solo_wins, basis = played, wins, 0, 0, "totals"
        if games < MIN_DUO_GAMES:
            continue
        duos.append(_duo(mate, games, won, solo_games, solo_wins, basis, saved.get(mate)))
    duos.sort(key=lambda d: (-d["games"], -(d["win_rate"] or 0), d["account_id"]))
    return {"overall": overall, "duos": duos[:MAX_DUOS], "more": max(0, len(duos) - MAX_DUOS)}


def _duo(mate: int, games: int, wins: int, solo_games: int, solo_wins: int, basis: str, fav: Row | None) -> dict[str, Any]:
    rate = _rate(wins, games)
    solo_rate = _rate(solo_wins, solo_games) if solo_games >= MIN_SOLO_GAMES else None
    low_high = wilson(wins, games)
    clear = None
    if solo_rate is not None and low_high is not None:
        clear = not (low_high[0] <= solo_rate <= low_high[1])
    return {
        "account_id": mate,
        "games": games,
        "wins": wins,
        "win_rate": rate,
        "range": [round(low_high[0], 4), round(low_high[1], 4)] if low_high else None,
        "solo_games": solo_games if basis == "history" else None,
        "solo_win_rate": solo_rate,
        "gap_points": round((rate - solo_rate) * 100) if rate is not None and solo_rate is not None else None,
        "clear": clear,
        "small_sample": games < SMALL_SAMPLE,
        "basis": basis,
        "saved": _saved_tag(fav),
    }


def _saved_tag(fav: Row | None) -> dict[str, Any] | None:
    if not fav:
        return None
    return {"group": fav.get("group"), "nickname": fav.get("nickname"), "name": fav.get("name"), "avatar": fav.get("avatar")}


# --------------------------------------------------------------------------- nemeses


def build_nemeses(enemies: Sequence[Row] | None, *, me: int, saved: Mapping[int, Row] | None = None) -> dict[str, Any]:
    """Opponents you have lost to in most of your games against them. Neutral: the record, never a ranking of people."""
    saved = saved or {}
    found: list[dict[str, Any]] = []
    for row in enemies or []:
        if not isinstance(row, Mapping):
            continue
        enemy = valid_account_id(row.get("enemy_id"))
        played, wins = _count(row.get("matches_played")), _count(row.get("wins"))
        if enemy is None or enemy == me or played is None or wins is None or wins > played:
            continue
        if played < MIN_NEMESIS_GAMES or wins / played >= NEMESIS_MAX_WIN_RATE:
            continue
        low_high = wilson(wins, played)
        found.append(
            {
                "account_id": enemy,
                "games": played,
                "wins": wins,
                "losses": played - wins,
                "win_rate": _rate(wins, played),
                "range": [round(low_high[0], 4), round(low_high[1], 4)] if low_high else None,
                "small_sample": played < SMALL_SAMPLE,
                "saved": _saved_tag(saved.get(enemy)),
            }
        )
    found.sort(key=lambda n: (-n["losses"], n["win_rate"] or 0, n["account_id"]))
    return {"nemeses": found[:MAX_NEMESES], "more": max(0, len(found) - MAX_NEMESES)}


def wanted_profiles(duos: Sequence[Row], nemeses: Sequence[Row], saved: Mapping[int, Row]) -> list[int]:
    """Players whose names are worth one profile lookup: shown on the page and not already saved with a name."""
    ids: list[int] = []
    for person in [*duos, *nemeses]:
        who = person["account_id"]
        fav = saved.get(who) or {}
        if not (fav.get("nickname") or fav.get("name")) and who not in ids:
            ids.append(who)
    return ids


# --------------------------------------------------------------------------- compare


def _side(card: Mapping[str, Any]) -> dict[str, Any]:
    return {"overall": card.get("overall"), "stats": card.get("stats") or {}}


def _cell(row: Row | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "grade": row.get("grade"),
        "points": row.get("points"),
        "you": row.get("you_fmt"),
        "typical": row.get("expected_fmt"),
        "note": row.get("note"),
        "delta_pct": row.get("delta_pct"),
    }


def _better(a: Row | None, b: Row | None) -> str | None:
    """Who is further above their own rank on this line: "a", "b", "even", or None when either has no grade."""
    pa, pb = (a or {}).get("points"), (b or {}).get("points")
    if not isinstance(pa, (int, float)) or not isinstance(pb, (int, float)):
        return None
    return "a" if pa > pb else "b" if pb > pa else "even"


def compare_cards(card_a: Mapping[str, Any], card_b: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per graded line (skills first, the win record last), with both players' grade and number."""
    by_a = {r["key"]: r for r in card_a.get("grades") or [] if isinstance(r, Mapping) and r.get("key")}
    by_b = {r["key"]: r for r in card_b.get("grades") or [] if isinstance(r, Mapping) and r.get("key")}
    keys = [*by_a, *(k for k in by_b if k not in by_a)]
    rows = []
    for key in keys:
        a, b = by_a.get(key), by_b.get(key)
        source = a or b or {}
        rows.append(
            {
                "key": key,
                "label": source.get("label"),
                "result": (a or b or {}).get("kind") == "result",
                "a": _cell(a),
                "b": _cell(b),
                "better": _better(a, b),
            }
        )
    rows.sort(key=lambda r: r["result"])  # the win record last; sort is stable
    return rows


def compare_heroes(cards_a: Sequence[Row], cards_b: Sequence[Row]) -> list[dict[str, Any]]:
    """Heroes both players have a card for, the ones they play most between them first."""
    by_b = {c["hero"]["hero_id"]: c for c in cards_b or [] if isinstance(c, Mapping) and isinstance(c.get("hero"), Mapping)}
    shared = []
    for a in cards_a or []:
        if not isinstance(a, Mapping) or not isinstance(a.get("hero"), Mapping):
            continue
        b = by_b.get(a["hero"].get("hero_id"))
        if not b:
            continue
        shared.append(
            {
                "hero_id": a["hero"].get("hero_id"),
                "name": a["hero"].get("name"),
                "icon": a["hero"].get("icon"),
                "a": _hero_side(a),
                "b": _hero_side(b),
            }
        )
    shared.sort(key=lambda h: -((h["a"]["games"] or 0) + (h["b"]["games"] or 0)))
    return shared[:MAX_SHARED_HEROES]


def _hero_side(card: Row) -> dict[str, Any]:
    stats = card.get("stats") or {}
    overall = card.get("overall") or {}
    return {"games": stats.get("games"), "win_rate": stats.get("win_rate"), "grade": overall.get("grade")}


def rank_note(label_a: str | None, label_b: str | None, name_a: str, name_b: str) -> str | None:
    """Said whenever the two ranks differ (or one is unknown): grades are relative to each player's own rank."""
    if label_a and label_b and label_a == label_b:
        return None
    ranks = f"{name_a} is {label_a}, {name_b} is {label_b}" if label_a and label_b else "The two ranks differ or one is unknown"
    return (
        f"{ranks}. Each player is graded against players at their own rank, so the same grade means the same distance "
        "above that player's own rank, not the same level of play."
    )
