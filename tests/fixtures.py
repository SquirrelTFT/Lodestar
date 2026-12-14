"""Synthetic data shaped like the real API rows (field names taken from deadlock-sdk's generated types)."""

from __future__ import annotations

from typing import Any

from deadlock_sdk import DeadlockError

NOW = 1_800_000_000
HERO_A, HERO_B, HERO_NO_BASELINE = 1, 2, 99
HERO_NAMES = {HERO_A: "Abrams", HERO_B: "Haze", HERO_NO_BASELINE: "Newcomer"}
HERO_ICONS = {HERO_A: "https://assets.example/abrams.webp", HERO_B: "https://assets.example/haze.webp"}
HERO_META = {
    HERO_A: {"name": "Abrams", "icon": HERO_ICONS[HERO_A]},
    HERO_B: {"name": "Haze", "icon": HERO_ICONS[HERO_B]},
    HERO_NO_BASELINE: {"name": "Newcomer", "icon": "javascript:alert(1)"},
}
PROFILE = {
    "name": "Test Pilot",
    "avatar": "https://avatars.example/pilot.jpg",
    "country": "SE",
    "profile_url": "https://steamcommunity.com/profiles/76561197960287930",
}
RANK_ASSETS = [
    {
        "tier": 8,
        "name": "Oracle",
        "color": "#e0a050",
        "images": {"large": "https://assets.example/oracle.png", "large_subrank3": "https://assets.example/oracle3.png"},
    },
    {"tier": 9, "name": "Phantom", "color": "#8a6cf0", "images": {"large": "https://assets.example/phantom.png"}},
]

# Per-match averages that the baseline rows below encode.
BASE = {
    "kills": 7.0, "deaths": 6.0, "assists": 10.0, "last_hits": 150.0, "denies": 12.0,
    "net_worth": 31000.0, "accuracy": 0.45, "win_rate": 0.5,
}


def raw_hero(hero_id: int, name: str, **over: Any) -> dict[str, Any]:
    """A trimmed /v1/assets/heroes record."""
    row: dict[str, Any] = {
        "id": hero_id,
        "name": name,
        "class_name": f"hero_{name.lower()}",
        "disabled": False,
        "hero_type": "brawler",
        "complexity": 2,
        "description": {
            "role": "Frontline bruiser",
            "playstyle": "Wades into the enemy team and wins fights up close.",
            "lore": "A long story.  With   odd spacing.",
        },
        "colors": {"style_hex": "#aa5522", "ui": [170, 85, 34]},
        "images": {
            "icon_image_small": f"https://assets.example/{name.lower()}-small.png",
            "icon_hero_card": f"https://assets.example/{name.lower()}-card.png",
        },
    }
    row.update(over)
    return row


ITEMS_RAW = [
    {"id": 101, "name": "Extra Charge", "class_name": "upgrade_extra_charge", "image": "https://assets.example/i101.png", "item_tier": 2, "item_slot_type": "spirit"},
    {"id": 102, "name": "Fleetfoot", "class_name": "upgrade_fleetfoot", "image_webp": "https://assets.example/i102.webp", "image": "https://assets.example/i102.png", "item_tier": 3, "item_slot_type": "vitality"},
    {"id": 103, "name": "Basic Magazine", "class_name": "upgrade_basic_mag", "item_tier": 1, "item_slot_type": "weapon"},
]


def _stage(*rows: tuple[int, str, float, float]) -> list[dict[str, Any]]:
    return [{"item_id": i, "class_name": c, "pick_pct": pick, "winrate_pct": win} for i, c, pick, win in rows]


HERO_ASSETS = [
    raw_hero(
        HERO_A, "Abrams",
        popular_items={
            "early_game": _stage((103, "upgrade_basic_mag", 41.0, 52.5), (101, "upgrade_extra_charge", 22.0, 49.0)),
            "mid_game": _stage((102, "upgrade_fleetfoot", 35.0, 54.0)),
            "late_game": _stage((777, "upgrade_mystery_relic", 12.0, 61.0)),
        },
    ),
    raw_hero(HERO_B, "Haze", hero_type="assassin", complexity=3),
    raw_hero(HERO_NO_BASELINE, "Newcomer", hero_type="wizard-not-a-type", icon_hero_card=None),
    raw_hero(50, "Testbot", disabled=True),
]

# Build contents, as /v1/builds returns them. Item ids 101 to 103 exist in ITEMS_RAW; 999999 and the rest do not.
BUILDS_RAW = [
    {
        "hero_build": {
            "hero_build_id": 5, "hero_id": HERO_A, "name": "Frontline", "description": "  Soak damage,\n then pop.  ",
            "author_account_id": 99, "last_updated_timestamp": 1_600_000_000, "version": 1,
            "details": {
                "mod_categories": [
                    {"name": "Early", "mods": [{"ability_id": 101}, {"ability_id": 999999}, {"ability_id": 103}]},
                    {"name": "Nothing we can show", "mods": [{"ability_id": 424242}]},
                    {"name": "Late", "mods": [{"ability_id": 102}]},
                ]
            },
        },
        "num_favorites": 120, "num_weekly_favorites": 15,
    },
    {"hero_build": {"hero_build_id": 6, "hero_id": HERO_A, "name": "Unresolvable", "last_updated_timestamp": 1_600_000_000,
                    "details": {"mod_categories": [{"name": "X", "mods": [{"ability_id": 5555}]}]}}},
]
BUILD_CONTENT = {b["hero_build"]["hero_build_id"]: b for b in BUILDS_RAW}


def build_stat(build_id: int, wins: int, losses: int, players: int, hero_id: int = HERO_A) -> dict[str, Any]:
    """One /v1/analytics/hero-build-stats row."""
    return {"hero_build_id": build_id, "hero_id": hero_id, "wins": wins, "losses": losses, "matches": wins + losses,
            "players": players, "bucket": 0}


BUILD_STATS_RAW = [
    build_stat(5, 1296, 1104, 310),   # 54% over 2,400 games: proven
    build_stat(6, 780, 720, 90),      # passes on record but its items can't be drawn
    build_stat(7, 2450, 2550, 400),   # 49%: under the win-rate floor
    build_stat(9, 480, 320, 120),     # 60% but only 800 games
    build_stat(10, 696, 504, 3),      # 58% over 1,200 games from 3 players
    build_stat(11, 130, 120, 40),     # tracked, far too few games
]


def counter_row(hero_id: int, enemy: int, wins: int, games: int) -> dict[str, Any]:
    return {"hero_id": hero_id, "enemy_hero_id": enemy, "wins": wins, "matches_played": games}


COUNTERS_RAW = [
    counter_row(HERO_A, HERO_B, 640, 1000),
    counter_row(HERO_A, HERO_NO_BASELINE, 30, 100),
    counter_row(HERO_A, 7, 9, 10),  # too few games to trust
    counter_row(HERO_B, HERO_A, 360, 1000),
]


def game(i: int, hero_id: int = HERO_A, **over: Any) -> dict[str, Any]:
    """One PlayerMatchHistoryEntry. The player dies a lot (about 9 vs 6) and farms well (about 180 vs 150)."""
    row: dict[str, Any] = {
        "account_id": 22202,
        "match_id": 1000 + i,
        "hero_id": hero_id,
        "hero_level": 25,
        "start_time": NOW - i * 3600,
        "match_duration_s": 2100,
        "game_mode": 1,
        "match_mode": 4,
        "player_team": 0,
        "match_result": 0 if i % 2 == 0 else 1,
        "player_kills": 6 + (i % 3),
        "player_deaths": 8 + (i % 3),
        "player_assists": 9 + (i % 3),
        "last_hits": 175 + (i % 11),
        "denies": 10 + (i % 5),
        "net_worth": 30000 + (i % 5) * 500,
        "abandoned_time_s": None,
        "objectives_mask_team0": 0,
        "objectives_mask_team1": 0,
        "player_match_outcome": 0,
    }
    row.update(over)
    return row


def history(n_a: int = 25, n_b: int = 15) -> list[dict[str, Any]]:
    games = [game(i, HERO_A) for i in range(n_a)]
    games += [game(n_a + i, HERO_B) for i in range(n_b)]
    return games


def baseline_row(hero_id: int, matches: int = 5000, **over: float) -> dict[str, Any]:
    """One AnalyticsHeroStats row (totals) that works out to the BASE averages."""
    b = {**BASE, **over}
    shots = 1_000_000
    return {
        "hero_id": hero_id,
        "bucket": 0,
        "matches": matches,
        "wins": round(matches * b["win_rate"]),
        "losses": matches - round(matches * b["win_rate"]),
        "total_kills": round(matches * b["kills"]),
        "total_deaths": round(matches * b["deaths"]),
        "total_assists": round(matches * b["assists"]),
        "total_last_hits": round(matches * b["last_hits"]),
        "total_denies": round(matches * b["denies"]),
        "total_net_worth": round(matches * b["net_worth"]),
        "total_shots_hit": round(shots * b["accuracy"]),
        "total_shots_missed": round(shots * (1 - b["accuracy"])),
    }


def baseline_rows() -> list[dict[str, Any]]:
    return [baseline_row(HERO_A), baseline_row(HERO_B)]


def player_hero_stats(accuracy: float = 0.34) -> list[dict[str, Any]]:
    return [
        {"account_id": 22202, "hero_id": HERO_A, "accuracy": accuracy, "matches_played": 25},
        {"account_id": 22202, "hero_id": HERO_B, "accuracy": accuracy, "matches_played": 15},
    ]


def make_match(
    match_id: int = 5000,
    me: int = 22202,
    *,
    my_team: int = 0,
    winner: int = 0,
    duration_s: int = 2100,
    snapshot_every: int = 300,
    stats: bool = True,
    death_details: bool = True,
    items: bool = True,
    my_deaths: tuple[int, ...] = (410, 905, 1500),
    my_items: tuple[tuple[int, int, int], ...] = ((103, 40, 0), (101, 320, 0), (102, 700, 1500)),
    paths: Any = None,
) -> dict[str, Any]:
    """A match as /v1/matches/{id}/metadata returns it: 6 v 6, souls snapshots, death times and item purchases.

    You (hero A) earn 25 souls a second, teammates 20, enemies 22, so the story is easy to check.
    """
    def player(account: int, slot: int, team: int, hero_id: int, rate: int) -> dict[str, Any]:
        row: dict[str, Any] = {
            "account_id": account, "player_slot": slot, "team": team, "hero_id": hero_id,
            "kills": 5 + slot % 3, "deaths": 4 + slot % 2, "assists": 7, "net_worth": rate * duration_s,
            "last_hits": 150 + slot, "denies": 8, "level": 24,
        }
        if stats:
            row["stats"] = [
                {"time_stamp_s": t, "net_worth": rate * t, "player_damage": 100 * t, "kills": 0, "deaths": 0, "assists": 0}
                for t in range(0, duration_s + 1, snapshot_every)
            ]
        return row

    their_team = 1 - my_team
    players = [player(me, 0, my_team, HERO_A, 25)]
    players[0]["deaths"] = len(my_deaths)
    players += [player(1000 + i, i, my_team, HERO_B, 20) for i in range(1, 6)]
    players += [player(2000 + i, 10 + i, their_team, HERO_B, 22) for i in range(6)]
    if death_details:
        players[0]["death_details"] = [{"game_time_s": t, "time_to_kill_s": 3} for t in my_deaths]
    if items:
        players[0]["items"] = [
            {"item_id": i, "game_time_s": t, **({"sold_time_s": sold} if sold else {})} for i, t, sold in my_items
        ]
    info: dict[str, Any] = {
        "match_id": match_id, "start_time": NOW - 7200, "duration_s": duration_s, "winning_team": winner,
        "game_mode": 1, "match_mode": 4, "players": players,
    }
    if paths is not None:
        info["match_paths"] = paths
    return {"match_info": info}


class FakeSource:
    """In-memory DataSource. Records the baseline query so tests can check it."""

    def __init__(
        self,
        *,
        rank: dict[str, Any] | None = None,
        hist: list[dict[str, Any]] | None = None,
        hero_stats: list[dict[str, Any]] | None = None,
        baseline: list[dict[str, Any]] | None = None,
        rank_error: Exception | None = None,
        history_error: Exception | None = None,
        profile: dict[str, Any] | None = None,
        profile_error: Exception | None = None,
        ranks_error: Exception | None = None,
        hero_assets: list[dict[str, Any]] | None = None,
        items_error: Exception | None = None,
        builds_error: Exception | None = None,
        build_stats: list[dict[str, Any]] | None = None,
        build_content: dict[int, dict[str, Any]] | None = None,
        recount: list[dict[str, Any]] | None = None,
        counters_error: Exception | None = None,
        baseline_error: Exception | None = None,
        hero_assets_error: Exception | None = None,
        matches: dict[int, dict[str, Any]] | None = None,
        items_raw: list[dict[str, Any]] | None = None,
        kd_rows: list[dict[str, Any]] | None = None,
        kd_error: Exception | None = None,
        map_data: dict[str, Any] | None = None,
        map_error: Exception | None = None,
        match_error: Exception | None = None,
        search_rows: list[dict[str, Any]] | None = None,
        search_error: Exception | None = None,
    ) -> None:
        self._search_rows = [] if search_rows is None else search_rows
        self._search_error = search_error
        self.search_calls: list[dict[str, Any]] = []
        self._rank = {"badge": 83, "rank": 8, "subrank": 3} if rank is None else rank
        self._hist = history() if hist is None else hist
        self._hero_stats = player_hero_stats() if hero_stats is None else hero_stats
        self._baseline = baseline_rows() if baseline is None else baseline
        self._rank_error = rank_error
        self._history_error = history_error
        self._profile = PROFILE if profile is None else profile
        self._profile_error = profile_error
        self._ranks_error = ranks_error
        self._hero_assets = HERO_ASSETS if hero_assets is None else hero_assets
        self._items_error = items_error
        self._builds_error = builds_error
        self._build_stats = BUILD_STATS_RAW if build_stats is None else build_stats
        self._build_content = BUILD_CONTENT if build_content is None else build_content
        self._recount = recount
        self._counters_error = counters_error
        self._baseline_error = baseline_error
        self._hero_assets_error = hero_assets_error
        self._matches = matches if matches is not None else {}
        self._match_error = match_error
        self._kd_rows = kd_rows if kd_rows is not None else []
        self._kd_error = kd_error
        self._map_data = map_data
        self._map_error = map_error
        self.kd_calls: list[dict[str, Any]] = []
        self._items_raw = ITEMS_RAW if items_raw is None else items_raw
        self.match_calls: list[int] = []
        self.counter_calls: list[dict[str, Any]] = []
        self.build_stat_calls: list[dict[str, Any]] = []
        self.build_content_calls: list[tuple[int, int]] = []
        self.baseline_calls: list[dict[str, Any]] = []

    async def rank(self, account_id: int) -> dict[str, Any]:
        if self._rank_error:
            raise self._rank_error
        return self._rank

    async def match_history(self, account_id: int) -> list[dict[str, Any]]:
        if self._history_error:
            raise self._history_error
        return self._hist

    async def player_hero_stats(self, account_id: int) -> list[dict[str, Any]]:
        return self._hero_stats

    async def baseline(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.baseline_calls.append(kwargs)
        if self._baseline_error:
            raise self._baseline_error
        return self._baseline

    async def heroes(self) -> dict[int, dict[str, Any]]:
        return HERO_META

    async def hero_assets(self) -> list[dict[str, Any]]:
        if self._hero_assets_error:
            raise self._hero_assets_error
        return [h for h in self._hero_assets if not h.get("disabled")]

    async def all_hero_assets(self) -> list[dict[str, Any]]:
        if self._hero_assets_error:
            raise self._hero_assets_error
        return self._hero_assets

    async def items(self) -> list[dict[str, Any]]:
        if self._items_error:
            raise self._items_error
        return self._items_raw

    async def match_metadata(self, match_id: int) -> dict[str, Any]:
        self.match_calls.append(match_id)
        if self._match_error:
            raise self._match_error
        if match_id not in self._matches:
            raise DeadlockError("no such match", code="NOT_FOUND", status=404)
        return self._matches[match_id]

    async def kill_death_stats(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.kd_calls.append(kwargs)
        if self._kd_error:
            raise self._kd_error
        return self._kd_rows

    async def map_info(self) -> dict[str, Any] | None:
        if self._map_error:
            raise self._map_error
        return self._map_data

    async def hero_build_stats(self, hero_id: int, **kwargs: Any) -> list[dict[str, Any]]:
        self.build_stat_calls.append({"hero_id": hero_id, **kwargs})
        if self._builds_error:
            raise self._builds_error
        if kwargs.get("build_id") is not None:  # a recount of one edited build
            return [r for r in (self._recount or []) if r["hero_build_id"] == kwargs["build_id"]]
        return self._build_stats

    async def build_by_id(self, hero_id: int, build_id: int) -> dict[str, Any] | None:
        self.build_content_calls.append((hero_id, build_id))
        return self._build_content.get(build_id)

    async def counters(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.counter_calls.append(kwargs)
        if self._counters_error:
            raise self._counters_error
        return COUNTERS_RAW

    async def profile(self, account_id: int) -> dict[str, Any] | None:
        if self._profile_error:
            raise self._profile_error
        return self._profile

    async def search_players(self, query: str, *, limit: int, include_inactive: bool) -> list[dict[str, Any]]:
        self.search_calls.append({"query": query, "limit": limit, "include_inactive": include_inactive})
        if self._search_error:
            raise self._search_error
        return [dict(row) for row in self._search_rows]

    async def ranks(self) -> list[dict[str, Any]]:
        if self._ranks_error:
            raise self._ranks_error
        return RANK_ASSETS

    async def aclose(self) -> None:
        return None
