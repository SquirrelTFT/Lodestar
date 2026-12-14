"""Item timing and build habits: the match page's build check and the Coach tab's habits audit.

Neither route stores anything about a person, so neither needs an owner. The audit keeps small per-match facts in the
store's cache (finished matches never change), so asking again costs no upstream calls for games already read.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from typing import Annotated, Any, Awaitable, TypeVar

from deadlock_sdk import DeadlockError, decode_badge
from fastapi import APIRouter, Depends, HTTPException, Path, Query

from .. import habits, matchgrade
from ..coach import MATCHMAKING_MODES, NORMAL_GAME_MODE
from ..deps import get_source, get_store
from ..matchdetail import MatchUnavailable, parse_match
from ..source import DataSource
from ..store import Store

router = APIRouter()

T = TypeVar("T")
AccountId = Annotated[int, Path(ge=1, le=4_294_967_295, description="Deadlock account id (the low 32 bits of a SteamID64)")]
MatchId = Annotated[int, Path(ge=1, le=2**53)]

_ERRORS: dict[str, tuple[int, str]] = {
    "FORBIDDEN": (403, "This player's profile is private (they opted out of tracking), so there is no data to analyse."),
    "NOT_FOUND": (404, "The Deadlock API has no data for that player yet."),
    "RATE_LIMITED": (429, "The Deadlock API is rate limiting requests right now. Wait a minute and try again."),
    "BAD_REQUEST": (400, "The Deadlock API rejected the request."),
    "QUERY_TIMEOUT": (504, "The Deadlock API took too long to answer. Try again in a moment."),
}
_FALLBACK = (502, "The Deadlock API returned an error. Try again in a moment.")


def _error(err: DeadlockError) -> tuple[int, str]:
    return _ERRORS.get(getattr(err, "code", ""), _FALLBACK)


def _http_error(err: DeadlockError) -> HTTPException:
    status, message = _error(err)
    return HTTPException(status_code=status, detail=message)


async def _optional(coro: Awaitable[T]) -> T | None:
    try:
        return await coro
    except DeadlockError:
        return None


def _safely(func, *args: Any) -> Any:
    """The saved copy is a convenience: a database problem means "not saved", never a failed request."""
    try:
        return func(*args)
    except (sqlite3.Error, OverflowError, ValueError):
        return None


def _safe_url(url: Any) -> str | None:
    """Only pass http(s) image links on to the browser."""
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _is_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2**53


def _usable(detail: Any) -> bool:
    """A saved match page copy that has what the habits need."""
    return isinstance(detail, dict) and isinstance(detail.get("items"), list) and "souls" in detail and "deaths" in detail


def _recent(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The newest normal matchmaking games you stayed in, at most ``MAX_MATCHES``."""
    picked = [
        g
        for g in games
        if isinstance(g, dict)
        and g.get("game_mode") == NORMAL_GAME_MODE
        and g.get("match_mode") in MATCHMAKING_MODES
        and not g.get("abandoned_time_s")
        and _is_id(g.get("match_id"))
    ]
    picked.sort(key=lambda g: g.get("start_time") or 0, reverse=True)
    return picked[: habits.MAX_MATCHES]


# --------------------------------------------------------------------------- the habits audit


@router.get("/api/habits/{account_id}")
async def habits_audit(
    account_id: AccountId,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Dying with souls unspent, no Vitality item by a set minute, and all-damage builds, across your last games."""
    games = _recent(_safely(store.load_games, account_id, 60) or [])
    if not games:  # not analysed yet: the API's own list (the analysis is what saves games, so nothing is saved here)
        try:
            games = _recent(await source.match_history(account_id))
        except DeadlockError as err:
            raise _http_error(err) from err
    try:
        items_raw = await source.items()
    except DeadlockError as err:
        raise _http_error(err) from err
    facts_by_item = habits.item_facts(items_raw)
    gate = asyncio.Semaphore(habits.FETCH_CONCURRENCY)

    async def one(game: dict[str, Any]) -> dict[str, Any] | None:
        match_id = game["match_id"]
        saved = _safely(store.cache_get, "habits", match_id, account_id)
        if isinstance(saved, dict) and saved.get("v") == habits.FACTS_VERSION:
            return saved
        detail = _safely(store.cache_get, "match", match_id, account_id)  # the match page's copy, if it was opened
        if not _usable(detail):
            async with gate:
                try:
                    raw = await source.match_metadata(match_id)
                except DeadlockError:
                    return None
            try:
                detail = parse_match(raw, account_id, items=facts_by_item)
            except MatchUnavailable:
                return None
        try:
            facts = habits.match_facts(detail, facts_by_item)
        except Exception:  # noqa: BLE001 - untyped data from outside; one odd match must not sink the audit
            return None
        if detail.get("souls") is not None:  # a record with no souls may fill in later, so it is read again next time
            _safely(store.cache_put, "habits", match_id, facts, account_id)
        return facts

    results = await asyncio.gather(*(one(g) for g in games))
    read = [r for r in results if r is not None]
    body = habits.audit(read, requested=len(games), unreadable=len(games) - len(read))
    body["account_id"] = account_id
    body["message"] = None if games else "No recent matchmaking games were found for this player."
    return body


# --------------------------------------------------------------------------- the match page's build check


def _unavailable(reason: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"available": False, "reason": reason, "message": message, **extra}


@router.get("/api/buildcheck/{match_id}")
async def build_check(
    match_id: MatchId,
    account_id: int = Query(..., ge=1, le=4_294_967_295, description="Whose purchases to check"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """When you bought each item in one match, against when players at your rank typically buy it."""
    detail = _safely(store.cache_get, "match", match_id, account_id)
    if not _usable(detail):
        try:
            raw = await source.match_metadata(match_id)
        except DeadlockError as err:
            if getattr(err, "code", "") == "NOT_FOUND":
                raise HTTPException(404, "The Deadlock API has no record of that match. Very recent games can take a little while to appear.") from err
            raise _http_error(err) from err
        items_raw = await _optional(source.items())
        try:
            detail = parse_match(raw, account_id, items=habits.item_facts(items_raw or []))
        except MatchUnavailable as err:
            raise HTTPException(404, str(err)) from err

    bought = [i for i in detail.get("items") or [] if isinstance(i, dict)]
    base = {"match_id": match_id, "account_id": account_id}
    if not bought:
        unnamed = detail.get("items_unnamed") or 0
        message = (
            "Your purchases in this match could not be matched to item names, so there is nothing to check."
            if unnamed
            else "The API did not include your item purchases for this match."
        )
        return _unavailable("no_items", message, **base)

    rank = await _optional(source.rank(account_id))
    badge = rank.get("badge") if isinstance(rank, dict) else None
    tier = matchgrade.tier_of(badge if isinstance(badge, int) and not isinstance(badge, bool) else None)
    if tier is None:
        return _unavailable("no_rank", "Lodestar does not know your rank, so there is no rank to compare your buy times with.", **base)

    low, high = matchgrade.duration_window(detail.get("duration_s"))
    try:
        rows, rank_assets = await asyncio.gather(
            source.item_stats(
                min_badge=tier * 10,
                max_badge=tier * 10 + 9,
                since_unix=habits.stats_since(time.time()),
                min_duration_s=low,
                max_duration_s=high,
                min_matches=habits.MIN_ITEM_MATCHES,
            ),
            _optional(source.ranks()),
        )
    except DeadlockError as err:
        return _unavailable("api_error", _error(err)[1], **base)

    typical = habits.parse_item_stats(rows)
    checked = habits.build_check(bought, typical)
    for row in checked["items"]:
        row["icon"] = _safe_url(row["icon"])
    return {
        "available": True,
        **base,
        "bracket": decode_badge(tier * 10, rank_assets or []).label,
        "compared_with": "everyone at your rank who bought the item, wins and losses together",
        "window": {"min_minutes": low // 60, "max_minutes": high // 60, "days": habits.STATS_DAYS},
        "min_matches": habits.MIN_ITEM_MATCHES,
        "late_s": habits.LATE_GAP_S,
        **checked,
        "notes": [
            "The API gives one average buy time per item across everyone who bought it, so it mixes winners and losers.",
            f"Only matches of a similar length ({low // 60} to {high // 60} minutes) from the last {habits.STATS_DAYS} days are used, because long games buy later.",
            f"An item needs {habits.MIN_ITEM_MATCHES} matches at your rank before its typical time is shown.",
        ],
    }
