"""GET /api/pace/{account_id}: where in a match this player's souls fall behind the typical player at their rank."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Annotated, Any

from deadlock_sdk import DeadlockError
from fastapi import APIRouter, Depends, HTTPException, Path, Query

from .. import pace
from ..deps import get_source, get_store
from ..source import DataSource
from ..store import Store

router = APIRouter()

_cache = pace.TtlCache()

_ERRORS: dict[str, tuple[int, str]] = {
    "FORBIDDEN": (403, "This player's profile is private (they opted out of tracking), so there is no data to compare."),
    "NOT_FOUND": (404, "The Deadlock API has no data for that player yet."),
    "RATE_LIMITED": (429, "The Deadlock API is rate limiting requests right now. Wait a minute and try again."),
    "BAD_REQUEST": (400, "The Deadlock API rejected the request."),
    "QUERY_TIMEOUT": (504, "The Deadlock API took too long to answer. Try again in a moment."),
}


def _http_error(err: DeadlockError) -> HTTPException:
    status, message = _ERRORS.get(getattr(err, "code", ""), (502, "The Deadlock API returned an error. Try again in a moment."))
    return HTTPException(status_code=status, detail=message)


def _saved_games(store: Store, account_id: int, hero_id: int | None, since: int) -> int | None:
    try:
        return pace.saved_game_count(store.load_games(account_id), hero_id, since)
    except (sqlite3.Error, OSError):
        return None


@router.get("/api/pace/{account_id}")
async def pace_view(
    account_id: Annotated[int, Path(ge=1, le=4_294_967_295, description="Deadlock account id")],
    hero_id: Annotated[int | None, Query(ge=1, le=100_000, description="Only matches on this hero")] = None,
    days: Annotated[int, Query(ge=7, le=90, description="How many days back")] = pace.DEFAULT_DAYS,
    tier: Annotated[int | None, Query(ge=1, le=11, description="Rank tier to compare against; the player's own when left out")] = None,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if tier is None:
        try:
            rank = await source.rank(account_id)
        except DeadlockError as err:
            raise _http_error(err) from err
        tier = int((rank or {}).get("badge") or 0) // 10
        if tier < 1:
            raise HTTPException(422, "This player's rank is unknown (no recent ranked match reports one). Choose a rank tier to compare against.")

    since = pace.since_unix(days)
    key = (account_id, hero_id, days, tier, since)
    cached = _cache.get(key)
    if cached is not None:
        return cached

    try:
        you_rows, rank_rows = await asyncio.gather(
            source.performance_curve(
                account_ids=[account_id], hero_id=hero_id, min_badge=None, max_badge=None,
                since_unix=since, resolution=pace.RESOLUTION,
            ),
            source.performance_curve(
                account_ids=None, hero_id=hero_id, min_badge=tier * 10, max_badge=tier * 10 + 9,
                since_unix=since, resolution=pace.RESOLUTION,
            ),
        )
    except DeadlockError as err:
        raise _http_error(err) from err

    you = pace.parse_curve(you_rows)
    fallback = _saved_games(store, account_id, hero_id, since) if you and pace.games_in(you) is None else None
    body = pace.compare(you, rank_rows, fallback_games=fallback)
    body["window"] = {"days": days, "hero_id": hero_id, "tier": tier, "min_badge": tier * 10, "max_badge": tier * 10 + 9}
    body["unit"] = "souls"
    _cache.put(key, body)
    return body
