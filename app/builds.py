"""Vetting community builds by their real win record.

The API tracks, for every build players load into a match, how often those players won. This module
pulls those records, keeps the builds that clear the bar in ``heroes.py`` (enough games, enough players,
a win rate at or above the floor) and the most played builds, and fetches only those builds' contents.

One wrinkle: a record belongs to the build id, and an author can edit a build after games were played with
the older version. For any build edited inside the time window, the record is recounted from the edit onward,
so a win rate is never credited to items the players didn't have.
"""

from __future__ import annotations

import asyncio
from typing import Any

from deadlock_sdk import DeadlockError

from .heroes import MIN_TRACKED_MATCHES, popular_candidates, proven_candidates
from .source import DataSource


def _updated_at(entry: dict[str, Any] | None) -> int:
    build = (entry or {}).get("hero_build") or {}
    return int(build.get("last_updated_timestamp") or build.get("publish_timestamp") or 0)


async def _content(source: DataSource, hero_id: int, build_id: int) -> tuple[int, dict[str, Any] | None]:
    try:
        return build_id, await source.build_by_id(hero_id, build_id)
    except DeadlockError:
        return build_id, None  # this one build can't be drawn; the rest still can


async def _recount(
    source: DataSource, hero_id: int, build_id: int, since_unix: int, min_badge: int | None, max_badge: int | None
) -> list[dict[str, Any]]:
    try:
        return await source.hero_build_stats(
            hero_id, min_badge=min_badge, max_badge=max_badge, since_unix=since_unix, min_matches=1, build_id=build_id
        )
    except DeadlockError:
        return []  # can't verify the record for the current version, so the build sits out


async def load_build_data(
    source: DataSource, hero_id: int, *, min_badge: int | None, max_badge: int | None, since_unix: int
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """(win records, build contents by id). Raises DeadlockError if the records themselves can't be fetched."""
    rows = list(
        await source.hero_build_stats(
            hero_id, min_badge=min_badge, max_badge=max_badge, since_unix=since_unix, min_matches=MIN_TRACKED_MATCHES
        )
    )
    # The proven builds and the most played ones; many are both, so each is fetched once.
    candidates = {c["build_id"]: c for c in proven_candidates(rows) + popular_candidates(rows)}.values()
    fetched = await asyncio.gather(*(_content(source, hero_id, c["build_id"]) for c in candidates))
    content = {build_id: entry for build_id, entry in fetched if entry}

    edited = {bid: _updated_at(entry) for bid, entry in content.items() if _updated_at(entry) > since_unix}
    if edited:
        recounts = await asyncio.gather(
            *(_recount(source, hero_id, bid, ts, min_badge, max_badge) for bid, ts in edited.items())
        )
        rows = [r for r in rows if r.get("hero_build_id") not in edited] + [r for part in recounts for r in part]
    return rows, content
