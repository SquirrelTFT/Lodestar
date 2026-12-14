"""Hero-pool advice, patch notes and the "since you last opened" recap.

Nothing here writes on a GET. The one write is ``POST /api/recap/seen``, which remembers when this person last looked at
a player. It belongs to ``current_owner``; on the public site it is only allowed for the signed-in person's own account.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from typing import Annotated, Any, Awaitable, TypeVar

from deadlock_sdk import DeadlockError, decode_badge
from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query
from pydantic import BaseModel, Field

from .. import patches as patch_lib
from .. import pool as pool_lib
from .. import recap as recap_lib
from ..config import is_public
from ..deps import current_owner, get_source, get_store, owner_account_id
from ..source import DataSource
from ..store import Store

router = APIRouter()

T = TypeVar("T")
MAX_ACCOUNT_ID = 4_294_967_295
AccountId = Annotated[int, PathParam(ge=1, le=MAX_ACCOUNT_ID, description="Deadlock account id (the low 32 bits of a SteamID64)")]

PATCH_CACHE_S = 30 * 60  # the feed changes a few times a month
PATCH_FAILURE_CACHE_S = 60  # a failed lookup is not retried on every page load
_feed: dict[str, Any] = {"at": 0.0, "ttl": 0.0, "patches": None}

_ERRORS: dict[str, tuple[int, str]] = {
    "FORBIDDEN": (403, "This player's profile is private (they opted out of tracking), so there is no data to work from."),
    "NOT_FOUND": (404, "The Deadlock API has no data for that player yet."),
    "RATE_LIMITED": (429, "The Deadlock API is rate limiting requests right now. Wait a minute and try again."),
    "BAD_REQUEST": (400, "The Deadlock API rejected the request."),
    "QUERY_TIMEOUT": (504, "The Deadlock API took too long to answer. Try again in a moment."),
}


def _http_error(err: DeadlockError) -> HTTPException:
    status, message = _ERRORS.get(getattr(err, "code", ""), (502, "The Deadlock API returned an error. Try again in a moment."))
    return HTTPException(status_code=status, detail=message)


async def _optional(awaitable: Awaitable[T]) -> T | None:
    try:
        return await awaitable
    except DeadlockError:
        return None


def _https(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _since(days: int) -> int:
    """Rounded down to the hour, so the same question asked twice in an hour is the same question to the upstream cache."""
    return int(time.time()) // 3600 * 3600 - days * 86400


def _owns(owner: str, account_id: int) -> bool:
    """On a personal computer there is one person, so every player is theirs to look at. On the public site only your own account is."""
    return not is_public() or owner_account_id(owner) == account_id


def _names_and_icons(hero_meta: dict[int, dict[str, Any]] | None) -> tuple[dict[int, str], dict[int, str]]:
    names: dict[int, str] = {}
    icons: dict[int, str] = {}
    for hero_id, meta in (hero_meta or {}).items():
        if isinstance(meta, dict) and isinstance(meta.get("name"), str):
            names[hero_id] = meta["name"]
            if (url := _https(meta.get("icon"))):
                icons[hero_id] = url
    return names, icons


# --------------------------------------------------------------------------- hero pool


@router.get("/api/pool/{account_id}")
async def pool_view(
    account_id: AccountId,
    tier: int | None = Query(None, ge=1, le=11, description="Rank tier to compare against; the player's own when left out"),
    source: DataSource = Depends(get_source),
) -> dict[str, Any]:
    try:
        rank, history, hero_meta, hero_assets, rank_assets = await asyncio.gather(
            _optional(source.rank(account_id)),
            source.match_history(account_id),
            _optional(source.heroes()),
            _optional(source.hero_assets()),
            _optional(source.ranks()),
        )
    except DeadlockError as err:
        raise _http_error(err) from err

    own_tier = tier or int((rank or {}).get("badge") or 0) // 10
    if own_tier < 1:
        return {"available": False, "reason": "rank_unknown"}
    names, icons = _names_and_icons(hero_meta)
    playable = {h["id"] for h in hero_assets if isinstance(h, dict) and isinstance(h.get("id"), int)} if hero_assets else None

    baseline_rows: list[dict[str, Any]] = []
    if sum(c["games"] for c in pool_lib.tally(history).values()) >= pool_lib.MIN_TOTAL_GAMES:
        try:
            baseline_rows = await source.baseline(
                min_badge=own_tier * 10, max_badge=own_tier * 10 + 9, since_unix=_since(30), min_duration_s=None, max_duration_s=None
            )
        except DeadlockError as err:
            raise _http_error(err) from err

    body = pool_lib.build_pool(history, baseline_rows, names, icons, playable)
    return {"available": True, "tier": own_tier, "bracket": decode_badge(own_tier * 10, rank_assets or []).label, **body}


# --------------------------------------------------------------------------- patches


async def _patch_feed(source: DataSource) -> list[dict[str, Any]] | None:
    """The parsed patch list, cached for half an hour (a failure for one minute). None when the API could not be asked."""
    now = time.monotonic()
    if _feed["at"] and now - _feed["at"] < _feed["ttl"]:
        return _feed["patches"]
    try:
        patches: list[dict[str, Any]] | None = patch_lib.parse_patches(await source.patches())
    except (DeadlockError, AttributeError, TypeError, ValueError):
        patches = None
    _feed.update(at=now, ttl=PATCH_CACHE_S if patches is not None else PATCH_FAILURE_CACHE_S, patches=patches)
    return patches


def clear_patch_cache() -> None:
    _feed.update(at=0.0, ttl=0.0, patches=None)


def _saved_games(store: Store, account_id: int) -> list[dict[str, Any]]:
    try:
        return store.load_games(account_id)
    except (sqlite3.Error, OSError):
        return []


def _merged(saved: list[dict[str, Any]], fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_match: dict[Any, dict[str, Any]] = {}
    loose: list[dict[str, Any]] = []
    for g in [*saved, *fresh]:
        (by_match.__setitem__(g["match_id"], g) if g.get("match_id") is not None else loose.append(g))
    return [*by_match.values(), *loose]


@router.get("/api/patches/{account_id}")
async def patches_view(
    account_id: AccountId,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    patches = await _patch_feed(source)
    if patches is None:
        return {"available": False, "reason": "feed_unavailable"}
    hero_meta, history = await asyncio.gather(_optional(source.heroes()), _optional(source.match_history(account_id)))
    names, icons = _names_and_icons(hero_meta)

    mine = _owns(owner, account_id)
    saved = _saved_games(store, account_id) if mine else []
    last_open = None
    if mine:
        try:
            stored = store.owner_get(owner, recap_lib.last_open_key(account_id))
        except (sqlite3.Error, OSError):
            stored = None
        last_open = stored if isinstance(stored, int) and not isinstance(stored, bool) else None

    games = _merged(saved, list(history or []))
    return {
        "available": True,
        **patch_lib.build_patch_view(patches, names, games, last_open=last_open, now=int(time.time()), icons=icons),
    }


# --------------------------------------------------------------------------- recap


@router.get("/api/recap/{account_id}")
async def recap_view(
    account_id: AccountId,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    if not _owns(owner, account_id):
        return {"available": False, "reason": "own_account_only"}
    try:
        saved = store.load_games(account_id)
        stored = store.owner_get(owner, recap_lib.last_open_key(account_id))
    except (sqlite3.Error, OSError):
        return {"available": False, "reason": "no_history"}
    last_open = stored if isinstance(stored, int) and not isinstance(stored, bool) else None
    names, icons = _names_and_icons(await _optional(source.heroes()))
    return {"available": True, **recap_lib.build_recap(saved, last_open, int(time.time()), names, icons)}


class SeenIn(BaseModel):
    account_id: int = Field(ge=1, le=MAX_ACCOUNT_ID)


def _remember(store: Store, owner: str, account_id: int) -> None:
    """Keep the list of players this person has a last-visit time for short: the oldest are forgotten."""
    index = store.owner_get(owner, recap_lib.INDEX_KEY)
    index = [a for a in index if isinstance(a, int) and a != account_id] if isinstance(index, list) else []
    index.append(account_id)
    for old in index[: -recap_lib.MAX_REMEMBERED]:
        store.owner_delete(owner, recap_lib.last_open_key(old))
    store.owner_set(owner, recap_lib.INDEX_KEY, index[-recap_lib.MAX_REMEMBERED :])


@router.post("/api/recap/seen")
def recap_seen(body: SeenIn, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    if not _owns(owner, body.account_id):
        raise HTTPException(403, "You can only mark your own account as seen.")
    now = int(time.time())
    try:
        store.owner_set(owner, recap_lib.last_open_key(body.account_id), now)
        _remember(store, owner, body.account_id)
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "The history database isn't available, so this visit wasn't remembered.") from None
    return {"seen": now}
