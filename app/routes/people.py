"""People routes: duos and nemeses for a player, and a side-by-side comparison of two players.

    GET /api/people/{account_id}   teammates you win with, opponents you lose to
    GET /api/compare?a=&b=         two players' grade tables, line by line, plus the heroes they both play

The numbers and the rules behind them live in ``app/people.py``. This file fetches, caches and decides who may ask.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections import OrderedDict
from typing import Annotated, Any

from deadlock_sdk import DeadlockError, decode_badge
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.concurrency import run_in_threadpool

from .. import people, reportcard
from ..coach import NotEnoughData, build_report
from ..config import is_public
from ..deps import current_owner, get_source, get_store, owner_account_id
from ..source import DataSource
from ..store import Store

router = APIRouter()

AccountId = Annotated[int, Path(ge=1, le=people.MAX_ACCOUNT_ID, description="Deadlock account id")]
AccountQuery = Annotated[int, Query(ge=1, le=people.MAX_ACCOUNT_ID, description="Deadlock account id")]

# A compare grades each player the way an analysis does: against their own rank, last 30 days, 25 to 45 minute games.
COMPARE_DAYS = 30
COMPARE_MIN_S = 25 * 60
COMPARE_MAX_S = 45 * 60
COMPARE_MATCHES = 100

CARD_TTL_S = 10 * 60  # a player's built card is reused for ten minutes, so repeat compares cost nothing upstream
CARD_CACHE_MAX = 64
PROFILE_TTL_S = 60 * 60
PROFILE_CACHE_MAX = 256

_cards: "OrderedDict[int, tuple[float, dict[str, Any]]]" = OrderedDict()
_profiles: "OrderedDict[int, tuple[float, dict[str, Any] | None]]" = OrderedDict()


def clear_caches() -> None:
    _cards.clear()
    _profiles.clear()


def _remember(cache: "OrderedDict[Any, Any]", key: Any, value: Any, limit: int) -> None:
    cache[key] = (time.monotonic(), value)
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


def _recall(cache: "OrderedDict[Any, Any]", key: Any, ttl: float) -> tuple[bool, Any]:
    hit = cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return True, hit[1]
    return False, None


# --------------------------------------------------------------------------- helpers


def _web_url(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _saved_players(store: Store, owner: str) -> dict[int, dict[str, Any]]:
    """The players this person saved, by account id. The one place that must follow if saved players become per-person."""
    try:
        return {f["account_id"]: f for f in store.favorites(owner)}
    except sqlite3.Error:
        return {}


_FAILURES = {  # a failure that costs one section or one player, not the whole page
    "FORBIDDEN": (403, "This player's profile is private (they opted out of tracking), so there is no data to show."),
    "NOT_FOUND": (404, "The Deadlock API has no data for this player yet."),
}
_FAILED_ELSEWHERE = (502, "The Deadlock API isn't answering for this player right now.")
_RAISED = {  # a failure that says "stop asking", so the whole request fails with it
    "RATE_LIMITED": (429, "The Deadlock API is rate limiting requests right now. Wait a minute and try again."),
    "QUERY_TIMEOUT": (504, "The Deadlock API took too long to answer. Try again in a moment."),
}


def _raise_upstream(err: DeadlockError) -> HTTPException:
    status, message = _RAISED.get(getattr(err, "code", ""), (502, "The Deadlock API returned an error. Try again in a moment."))
    return HTTPException(status_code=status, detail=message)


async def _attempt(coro: Any) -> tuple[Any, tuple[int, str] | None]:
    """(value, None), or (None, (status, why not)). Rate limits and timeouts stop the whole request."""
    try:
        return await coro, None
    except DeadlockError as err:
        code = getattr(err, "code", "")
        if code in _RAISED:
            raise _raise_upstream(err) from err
        return None, _FAILURES.get(code, _FAILED_ELSEWHERE)


async def _profile(source: DataSource, account_id: int) -> dict[str, Any] | None:
    fresh, found = _recall(_profiles, account_id, PROFILE_TTL_S)
    if fresh:
        return found
    try:
        raw = await source.profile(account_id)
    except DeadlockError:
        return None  # a missing name is only cosmetic; do not cache the failure
    found = {"name": _plain(raw.get("name")), "avatar": _web_url(raw.get("avatar"))} if raw else None
    _remember(_profiles, account_id, found, PROFILE_CACHE_MAX)
    return found


def _plain(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if ch.isprintable()).strip()
    return text[:60] or None


def _may_look_at(owner: str, account_id: int, saved: dict[int, Any]) -> bool:
    """On a personal computer anyone you look up is open to you. On the public site duos and nemeses (who a person plays
    with and who beats them) are shown only for your own account or a player you saved, never for a stranger."""
    if not is_public():
        return True
    return owner_account_id(owner) == account_id or account_id in saved


# --------------------------------------------------------------------------- duos and nemeses


@router.get("/api/people/{account_id}")
async def people_view(
    account_id: AccountId,
    party: bool = Query(True, description="Count only teammates you queued with (same party), not everyone on your team"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    saved = _saved_players(store, owner)
    if not _may_look_at(owner, account_id, saved):
        raise HTTPException(403, "Sign in with Steam to see your own duos and nemeses, or save this player first.")

    (mates, mates_fail), (enemies, enemies_fail), (history, _) = await asyncio.gather(
        _attempt(source.mate_stats(account_id, same_party=party)),
        _attempt(source.enemy_stats(account_id)),
        _attempt(source.match_history(account_id)),
    )
    if mates is None and enemies is None:  # nothing to show at all: say why, with the status the page understands
        status, why = mates_fail or enemies_fail or _FAILED_ELSEWHERE
        raise HTTPException(status, why)
    mates_why, enemies_why = (mates_fail or (0, None))[1], (enemies_fail or (0, None))[1]

    results = people.results_by_match(history or [])
    duo_part = people.build_duos(mates, results, me=account_id, saved=saved) if mates is not None else None
    nemesis_part = people.build_nemeses(enemies, me=account_id, saved=saved) if enemies is not None else None

    shown = [*(duo_part["duos"] if duo_part else []), *(nemesis_part["nemeses"] if nemesis_part else [])]
    wanted = people.wanted_profiles(
        duo_part["duos"] if duo_part else [], nemesis_part["nemeses"] if nemesis_part else [], saved
    )
    profiles = dict(zip(wanted, await asyncio.gather(*(_profile(source, who) for who in wanted))))
    for person in shown:
        fav = person["saved"] or {}
        found = profiles.get(person["account_id"]) or {}
        person["name"] = fav.get("nickname") or fav.get("name") or found.get("name")
        person["avatar"] = _web_url(fav.get("avatar")) or found.get("avatar")
        if person["saved"]:
            person["saved"] = {"group": person["saved"].get("group")}  # the page needs the tick and the group, nothing more

    return {
        "account_id": account_id,
        "party": party,
        "overall": duo_part["overall"] if duo_part else people.record(results),
        "duos": duo_part["duos"] if duo_part else None,
        "more_duos": duo_part["more"] if duo_part else 0,
        "duos_unavailable": mates_why,
        "nemeses": nemesis_part["nemeses"] if nemesis_part else None,
        "more_nemeses": nemesis_part["more"] if nemesis_part else 0,
        "nemeses_unavailable": enemies_why,
        "history_seen": bool(results),
        "rules": {
            "min_duo_games": people.MIN_DUO_GAMES,
            "min_nemesis_games": people.MIN_NEMESIS_GAMES,
            "nemesis_max_win_rate": people.NEMESIS_MAX_WIN_RATE,
            "small_sample": people.SMALL_SAMPLE,
        },
    }


# --------------------------------------------------------------------------- compare


def _unavailable(account_id: int, reason: str) -> dict[str, Any]:
    return {"status": "unavailable", "reason": reason, "account_id": account_id, "name": None, "avatar": None}


async def _build_side(account_id: int, source: DataSource, shared: dict[str, Any]) -> dict[str, Any]:
    """One player's user card and hero cards, built the way an analysis builds them and graded against their own rank."""
    fresh, hit = _recall(_cards, account_id, CARD_TTL_S)
    if fresh:
        return hit
    try:
        rank, history, hero_stats, profile = await asyncio.gather(
            source.rank(account_id),
            source.match_history(account_id),
            source.player_hero_stats(account_id),
            _optional(source.profile(account_id)),
        )
        hero_meta, rank_assets = await _assets(source, shared)
        badge = int((rank or {}).get("badge") or 0)
        tier = badge // 10
        if tier < 1:
            return _unavailable(account_id, "Their rank is unknown (no recent ranked match reports one), so there is nothing to grade them against.")
        if tier not in shared["baselines"]:
            since = int(time.time()) // 3600 * 3600 - COMPARE_DAYS * 86400  # to the hour, so repeat asks share the upstream cache
            shared["baselines"][tier] = asyncio.ensure_future(
                source.baseline(
                    min_badge=tier * 10,
                    max_badge=tier * 10 + 9,
                    since_unix=since,
                    min_duration_s=COMPARE_MIN_S,
                    max_duration_s=COMPARE_MAX_S,
                )
            )
        baseline_rows = await shared["baselines"][tier]
    except DeadlockError as err:
        if getattr(err, "code", "") in _RAISED:
            raise _raise_upstream(err) from err
        return _unavailable(account_id, _FAILURES.get(getattr(err, "code", ""), _FAILED_ELSEWHERE)[1])

    bracket = decode_badge(tier * 10, rank_assets)
    own = decode_badge(badge, rank_assets) if badge else None
    names = {hero_id: meta["name"] for hero_id, meta in hero_meta.items()}
    icons = {hero_id: url for hero_id, meta in hero_meta.items() if (url := _web_url(meta.get("icon")))}
    try:
        report = await run_in_threadpool(
            lambda: build_report(
                history=history,
                hero_stats=hero_stats,
                baseline_rows=baseline_rows,
                hero_names=names,
                hero_icons=icons,
                bracket_label=bracket.label,
                baseline_days=COMPARE_DAYS,
                max_matches=COMPARE_MATCHES,
                min_duration_s=COMPARE_MIN_S,
                max_duration_s=COMPARE_MAX_S,
            )
        )
    except NotEnoughData as err:
        return _unavailable(account_id, str(err))
    profile = profile or {}
    built = {
        "status": "ok",
        "account_id": account_id,
        "name": _plain(profile.get("name")),
        "avatar": _web_url(profile.get("avatar")),
        "rank": own.label if own else None,
        "rank_image": _web_url(own.image) if own else None,
        "tier": tier,
        "bracket": bracket.label,
        "card": reportcard.build_user_card(report),
        "heroes": reportcard.build_hero_cards(report),
    }
    _remember(_cards, account_id, built, CARD_CACHE_MAX)
    return built


async def _optional(coro: Any) -> Any:
    try:
        return await coro
    except DeadlockError:
        return None


async def _load_assets(source: DataSource) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    hero_meta, rank_assets = await asyncio.gather(_optional(source.heroes()), _optional(source.ranks()))
    return hero_meta or {}, rank_assets or []


async def _assets(source: DataSource, shared: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Hero names and rank art, fetched once per compare and only if a player's card has to be built at all."""
    if shared.get("assets") is None:
        shared["assets"] = asyncio.ensure_future(_load_assets(source))
    return await shared["assets"]


def _summary(side: dict[str, Any], fav: dict[str, Any] | None) -> dict[str, Any]:
    nickname = (fav or {}).get("nickname")
    if side["status"] != "ok":
        return {**side, "name": nickname or (fav or {}).get("name") or side.get("name"), "nickname": nickname}
    return {
        "status": "ok",
        "account_id": side["account_id"],
        "name": nickname or side["name"] or (fav or {}).get("name"),
        "nickname": nickname,
        "avatar": side["avatar"] or _web_url((fav or {}).get("avatar")),
        "rank": side["rank"],
        "rank_image": side["rank_image"],
        "tier": side["tier"],
        "bracket": side["bracket"],
        "overall": side["card"].get("overall"),
        "stats": side["card"].get("stats") or {},
    }


@router.get("/api/compare")
async def compare_view(
    a: AccountQuery,
    b: AccountQuery,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    if a == b:
        raise HTTPException(422, "Pick two different players to compare.")
    saved = _saved_players(store, owner)
    if is_public():
        me = owner_account_id(owner)
        if me is None:
            raise HTTPException(401, "Sign in with Steam to compare yourself with a saved player.")
        if a != me:
            raise HTTPException(403, "You can compare your own account with a player you saved.")
        if b not in saved:
            raise HTTPException(403, "Save that player first, then compare.")

    shared: dict[str, Any] = {"baselines": {}, "assets": None}
    done = await asyncio.gather(_build_side(a, source, shared), _build_side(b, source, shared), return_exceptions=True)
    for item in done:
        if isinstance(item, BaseException):
            raise item
    side_a, side_b = done  # type: ignore[misc]

    both = side_a["status"] == "ok" and side_b["status"] == "ok"
    summary_a, summary_b = _summary(side_a, saved.get(a)), _summary(side_b, saved.get(b))
    label = lambda s: s.get("name") or f"Player {s['account_id']}"  # noqa: E731
    return {
        "a": summary_a,
        "b": summary_b,
        "rows": people.compare_cards(side_a["card"], side_b["card"]) if both else None,
        "heroes": people.compare_heroes(side_a["heroes"], side_b["heroes"]) if both else [],
        "same_rank": both and side_a["rank"] == side_b["rank"],
        "rank_note": people.rank_note(side_a.get("rank"), side_b.get("rank"), label(summary_a), label(summary_b)) if both else None,
    }
