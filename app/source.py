"""Data access: a thin layer over the community Deadlock API (via the deadlock-sdk package).

The rest of the app only talks to the ``DataSource`` protocol, so tests can swap in a fake
and nothing else needs to know about HTTP.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

from deadlock_sdk import DeadlockError, MemoryCache

from .config import env_int
from .heroes import hero_icon


class DataSource(Protocol):
    async def rank(self, account_id: int) -> dict[str, Any]: ...

    async def match_history(self, account_id: int) -> list[dict[str, Any]]: ...

    async def player_hero_stats(self, account_id: int) -> list[dict[str, Any]]: ...

    async def baseline(
        self,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_duration_s: int | None,
        max_duration_s: int | None,
    ) -> list[dict[str, Any]]: ...

    async def heroes(self) -> dict[int, dict[str, Any]]:
        """hero id -> {"name": str, "icon": str | None}, retired heroes included"""
        ...

    async def hero_assets(self) -> list[dict[str, Any]]:
        """Full hero records for the heroes people can play right now."""
        ...

    async def all_hero_assets(self) -> list[dict[str, Any]]:
        """Full hero records including retired and test heroes."""
        ...

    async def items(self) -> list[dict[str, Any]]: ...

    async def match_metadata(self, match_id: int) -> dict[str, Any]:
        """Full record of one finished match: scoreboard, souls snapshots, item purchases, deaths."""
        ...

    async def kill_death_stats(self, *, min_badge: int | None, max_badge: int | None, since_unix: int) -> list[dict[str, Any]]:
        """Deaths per cell of a 128 by 128 grid at a rank: rows of {position_x, position_y, deaths, kills, killer_team}."""
        ...

    async def map_info(self) -> dict[str, Any] | None:
        """The map's minimap image links and radius."""
        ...

    async def hero_build_stats(
        self,
        hero_id: int,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_matches: int,
        build_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Win records per community build (real matches only), optionally for one build."""
        ...

    async def build_by_id(self, hero_id: int, build_id: int) -> dict[str, Any] | None:
        """One build's contents, or None if the API doesn't have it."""
        ...

    async def counters(
        self, *, min_badge: int | None, max_badge: int | None, since_unix: int
    ) -> list[dict[str, Any]]: ...

    async def profile(self, account_id: int) -> dict[str, Any] | None:
        """{"name", "avatar", "country", "profile_url"} or None"""
        ...

    async def search_players(self, query: str, *, limit: int, include_inactive: bool) -> list[dict[str, Any]]:
        """Players whose Steam name resembles `query`, best match first.

        Rows: {"account_id", "name", "real_name", "avatar", "country", "profile_url", "games_30d", "badge"}.
        Unless `include_inactive`, the API leaves out players with almost no recent games."""
        ...

    async def ranks(self) -> list[dict[str, Any]]: ...

    # ---- ext:pace start ----
    async def performance_curve(
        self,
        *,
        account_ids: "list[int] | None",
        hero_id: int | None,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        resolution: int = 10,
    ) -> list[dict[str, Any]]:
        """Souls (net worth) by percent of the match, for some players or for a whole rank.

        Rows: {"pct", "mean", "std", "samples"} sorted by pct. ``account_ids=None`` means everyone who matches the filters."""
        ...
    # ---- ext:pace end ----

    # ---- ext:habits start ----
    async def item_stats(
        self,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_duration_s: int | None,
        max_duration_s: int | None,
        min_matches: int,
    ) -> list[dict[str, Any]]:
        """Per item: matches, players, wins, losses and the average buy time in seconds, for everyone who bought it
        (winners and losers together) in matches at this rank and length. One row per item."""
        ...
    # ---- ext:habits end ----

    # ---- ext:people start ----
    async def mate_stats(self, account_id: int, *, same_party: bool) -> list[dict[str, Any]]:
        """Teammates a player has had: rows of {mate_id, matches_played, wins, matches: [match ids]}.

        With `same_party` only teammates who were in the player's party (Steam friends on the same team) are counted."""
        ...

    async def enemy_stats(self, account_id: int) -> list[dict[str, Any]]:
        """Opponents a player has faced: rows of {enemy_id, matches_played, wins (won against them), matches: [match ids]}."""
        ...
    # ---- ext:people end ----

    # ---- ext:extras start ----
    async def patches(self) -> list[dict[str, Any]]:
        """The game's patch notes as the API lists them (rows are untrusted: see app/patches.py)."""
        ...

    # ---- ext:extras end ----

    async def aclose(self) -> None: ...


def _without_none(query: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in query.items() if v is not None}


SEARCH_CACHE_S = 60.0  # typing a name asks the community API several times; repeats within a minute are free
SEARCH_CACHE_MAX = 64
MAX_ACCOUNT_ID = 4_294_967_295


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def search_row(profile: dict[str, Any]) -> dict[str, Any] | None:
    """One API profile as the small, flat row the app uses; None when it has no usable account id."""
    account_id = _count(profile.get("account_id"))
    if account_id is None or not 0 < account_id <= MAX_ACCOUNT_ID:
        return None

    def text(key: str) -> str | None:
        value = profile.get(key)
        return value if isinstance(value, str) and value.strip() else None

    badge = _count(profile.get("last_team_avg_badge"))
    return {
        "account_id": account_id,
        "name": text("personaname"),
        "real_name": text("realname"),
        "avatar": text("avatarmedium") or text("avatarfull") or text("avatar"),
        "country": text("countrycode"),
        "profile_url": text("profileurl"),
        "games_30d": _count(profile.get("matches_played_last_30d")),
        "badge": badge if badge else None,  # 0 means "no badge recorded"
    }


class SplitCache:
    """The SDK's in-memory cache, with whole match records kept in a small cache of their own.

    One match record is large. In a single shared cache a few of them push out the many small, much more reused answers
    (baselines, counters, builds), so they get their own short list. Both lists are bounded by number of entries.
    """

    def __init__(self, entries: int | None = None, match_entries: int | None = None) -> None:
        entries = entries if entries is not None else env_int("LODESTAR_SDK_CACHE_ENTRIES", 500, low=100, high=5000)
        match_entries = match_entries if match_entries is not None else env_int("LODESTAR_SDK_CACHE_MATCHES", 48, low=8, high=400)
        self._main = MemoryCache(max_entries=entries)
        self._matches = MemoryCache(max_entries=match_entries)

    def _pick(self, key: str) -> MemoryCache:
        return self._matches if "/v1/matches/" in key else self._main

    def get(self, key: str) -> Any | None:
        return self._pick(key).get(key)

    def set(self, key: str, value: Any, ttl: float) -> None:
        self._pick(key).set(key, value, ttl)

    def clear(self) -> None:
        self._main.clear()
        self._matches.clear()

    def __len__(self) -> int:
        return len(self._main) + len(self._matches)


MAX_SEARCH_LIMIT = 25


class SdkSource:
    """Real implementation. The SDK handles retries, rate-limit headers and caching for us."""

    def __init__(self, api_key: str | None = None, *, http_client: Any = None, cache: Any = None) -> None:
        from deadlock_sdk import AsyncDeadlock

        self._dl = AsyncDeadlock(api_key=api_key, cache=cache if cache is not None else SplitCache(), http_client=http_client)
        self._searches: dict[tuple[str, int, bool], tuple[float, list[dict[str, Any]]]] = {}

    def attach_budget(self, budget: Any) -> bool:
        """Charge ``budget`` once for every request that really leaves this server (never for a cache hit).

        Reaches one level into the SDK (its transport's ``_execute``, which runs once per network request, retries
        included in that one). Returns False if the SDK no longer looks like that, so the caller can count calls itself.
        """
        transport = getattr(self._dl, "_transport", None)
        execute = getattr(transport, "_execute", None)
        if transport is None or execute is None:
            return False

        async def counted(*args: Any, **kwargs: Any) -> Any:
            budget.take()
            return await execute(*args, **kwargs)

        transport._execute = counted
        return True

    async def rank(self, account_id: int) -> dict[str, Any]:
        return await self._dl.api.get(
            "/v1/players/{account_id}/rank", path_params={"account_id": account_id}
        )

    async def match_history(self, account_id: int) -> list[dict[str, Any]]:
        return list(await self._dl.players.match_history(account_id))

    async def player_hero_stats(self, account_id: int) -> list[dict[str, Any]]:
        return list(await self._dl.players.hero_stats(account_id))

    async def baseline(
        self,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_duration_s: int | None,
        max_duration_s: int | None,
    ) -> list[dict[str, Any]]:
        query = _without_none(
            {
                "min_average_badge": min_badge,
                "max_average_badge": max_badge,
                "min_unix_timestamp": since_unix,
                "min_duration_s": min_duration_s,
                "max_duration_s": max_duration_s,
            }
        )
        return list(await self._dl.api.get("/v1/analytics/hero-stats", query=query))

    async def heroes(self) -> dict[int, dict[str, Any]]:
        rows = await self._dl.heroes.list(only_active=False)
        return {h["id"]: {"name": h["name"], "icon": hero_icon(h)} for h in rows}

    async def hero_assets(self) -> list[dict[str, Any]]:
        return list(await self._dl.heroes.list(only_active=True))

    async def all_hero_assets(self) -> list[dict[str, Any]]:
        return list(await self._dl.heroes.list(only_active=False))

    async def items(self) -> list[dict[str, Any]]:
        return list(await self._dl.items.list())

    async def match_metadata(self, match_id: int) -> dict[str, Any]:
        return dict(await self._dl.matches.get(match_id))

    async def kill_death_stats(self, *, min_badge: int | None, max_badge: int | None, since_unix: int) -> list[dict[str, Any]]:
        query = _without_none({"min_average_badge": min_badge, "max_average_badge": max_badge, "min_unix_timestamp": since_unix})
        return list(await self._dl.api.get("/v1/analytics/kill-death-stats", query=query))

    async def map_info(self) -> dict[str, Any] | None:
        data = await self._dl.api.get("/v1/assets/map")
        return dict(data) if data else None

    async def hero_build_stats(
        self,
        hero_id: int,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_matches: int,
        build_id: int | None = None,
    ) -> list[dict[str, Any]]:
        query = _without_none(
            {
                "match_mode": "ranked,unranked",  # real players only: no bot matches
                "min_average_badge": min_badge,
                "max_average_badge": max_badge,
                "min_unix_timestamp": since_unix,
                "min_matches": min_matches,
                "hero_build_id": build_id,
            }
        )
        return list(
            await self._dl.api.get(
                "/v1/analytics/hero-build-stats/{hero_id}", path_params={"hero_id": hero_id}, query=query
            )
        )

    async def build_by_id(self, hero_id: int, build_id: int) -> dict[str, Any] | None:
        found = [
            row
            for row in await self._dl.builds.search(hero_id=hero_id, build_id=build_id)
            if (row.get("hero_build") or {}).get("hero_build_id") == build_id
        ]
        if found:
            return max(found, key=lambda row: row["hero_build"].get("version") or 0)
        try:  # not in the database yet: ask for it directly
            return await self._dl.api.get(
                "/v1/builds/{hero_id}/{build_id}", path_params={"hero_id": hero_id, "build_id": build_id}
            )
        except DeadlockError as err:
            if err.status == 404:
                return None
            raise

    async def counters(
        self, *, min_badge: int | None, max_badge: int | None, since_unix: int
    ) -> list[dict[str, Any]]:
        query = _without_none(
            {"min_average_badge": min_badge, "max_average_badge": max_badge, "min_unix_timestamp": since_unix}
        )
        return list(await self._dl.api.get("/v1/analytics/hero-counter-stats", query=query))

    async def profile(self, account_id: int) -> dict[str, Any] | None:
        rows = await self._dl.players.profiles([account_id])
        if not rows:
            return None
        p = rows[0]
        return {
            "name": p.get("personaname"),
            "avatar": p.get("avatarfull") or p.get("avatarmedium") or p.get("avatar"),
            "country": p.get("countrycode"),
            "profile_url": p.get("profileurl"),
        }

    async def search_players(self, query: str, *, limit: int, include_inactive: bool) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_SEARCH_LIMIT))
        key = (query.casefold(), limit, include_inactive)
        now = time.monotonic()
        cached = self._searches.get(key)
        if cached and now - cached[0] < SEARCH_CACHE_S:
            return [dict(row) for row in cached[1]]
        params: dict[str, Any] = {"search_query": query, "limit": limit}
        if include_inactive:
            params["min_matches_played_last_30d"] = 0  # the API's own default is 5
        found = await self._dl.api.get("/v1/players/steam-search", query=params)
        rows = [row for row in (search_row(p) for p in found if isinstance(p, dict)) if row]
        if len(self._searches) >= SEARCH_CACHE_MAX:
            self._searches.pop(min(self._searches, key=lambda k: self._searches[k][0]))
        self._searches[key] = (now, rows)
        return [dict(row) for row in rows]

    async def ranks(self) -> list[dict[str, Any]]:
        return list(await self._dl.ranks.list())

    # ---- ext:pace start ----
    async def performance_curve(
        self,
        *,
        account_ids: "list[int] | None",
        hero_id: int | None,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        resolution: int = 10,
    ) -> list[dict[str, Any]]:
        from .pace import parse_curve

        query = _without_none(
            {
                "resolution": resolution,
                "min_unix_timestamp": since_unix,
                "min_average_badge": min_badge,
                "max_average_badge": max_badge,
                "hero_ids": str(hero_id) if hero_id else None,
                "account_ids": list(account_ids) if account_ids else None,
            }
        )
        rows = await self._dl.api.get("/v1/analytics/player-performance-curve", query=query)
        return parse_curve(rows)
    # ---- ext:pace end ----

    # ---- ext:habits start ----
    async def item_stats(
        self,
        *,
        min_badge: int | None,
        max_badge: int | None,
        since_unix: int,
        min_duration_s: int | None,
        max_duration_s: int | None,
        min_matches: int,
    ) -> list[dict[str, Any]]:
        query = _without_none(
            {
                "bucket": "no_bucket",  # one row per item, not one per hero or per minute
                "min_average_badge": min_badge,
                "max_average_badge": max_badge,
                "min_unix_timestamp": since_unix,
                "min_duration_s": min_duration_s,
                "max_duration_s": max_duration_s,
                "min_matches": min_matches,
            }
        )
        return list(await self._dl.api.get("/v1/analytics/item-stats", query=query))
    # ---- ext:habits end ----

    # ---- ext:people start ----
    async def mate_stats(self, account_id: int, *, same_party: bool) -> list[dict[str, Any]]:
        rows = await self._dl.api.get(
            "/v1/players/{account_id}/mate-stats",
            path_params={"account_id": account_id},
            query={"same_party": True} if same_party else None,
        )
        return [dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    async def enemy_stats(self, account_id: int) -> list[dict[str, Any]]:
        rows = await self._dl.api.get("/v1/players/{account_id}/enemy-stats", path_params={"account_id": account_id})
        return [dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    # ---- ext:people end ----

    # ---- ext:extras start ----
    async def patches(self) -> list[dict[str, Any]]:
        try:
            rows = await self._dl.api.get("/v1/patches")
        except DeadlockError:
            rows = None
        if not rows:  # the v1 feed failed or was empty: the v2 feed carries the same notes in another shape
            rows = await self._dl.api.get("/v2/patches")
        return [dict(row) for row in rows or [] if isinstance(row, dict)]

    # ---- ext:extras end ----

    async def aclose(self) -> None:
        await self._dl.close()
