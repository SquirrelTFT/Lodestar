"""Contract tests: our API calls must match the paths and parameters in the SDK's OpenAPI-generated types."""

import asyncio
import typing
from types import SimpleNamespace

import pytest
from deadlock_sdk import DeadlockError
from deadlock_sdk._generated.api import (
    FetchBuildLiveGetPath,
    GetPath,
    HeroBuildStatsGetPath,
    HeroBuildStatsGetQuery,
    HeroCountersStatsGetQuery,
    HeroStatsGetQuery,
    KillDeathStatsGetQuery,
    SearchBuildsGetQuery,
)

from app.source import SdkSource


class FakeAPI:
    def __init__(self):
        self.calls = []

    async def get(self, path, *, path_params=None, query=None, **_):
        self.calls.append({"path": path, "path_params": path_params, "query": query})
        if path == "/v1/analytics/hero-stats":
            return [{"hero_id": 1, "matches": 10}]
        if path == "/v1/analytics/kill-death-stats":
            return [{"position_x": 3, "position_y": 4, "deaths": 9, "kills": 8, "killer_team": 1}]
        if path == "/v1/assets/map":
            return {"radius": 10000, "images": {"minimap": "https://x/minimap.png"}}
        if path == "/v1/analytics/hero-counter-stats":
            return [{"hero_id": 1, "enemy_hero_id": 2, "wins": 5, "matches_played": 10}]
        if path == "/v1/analytics/hero-build-stats/{hero_id}":
            return [{"hero_build_id": 5, "hero_id": path_params["hero_id"], "wins": 6, "losses": 4, "matches": 10, "players": 3}]
        if path == "/v1/builds/{hero_id}/{build_id}":
            if path_params["build_id"] == 404:
                raise DeadlockError("no such build", code="NOT_FOUND", status=404)
            if path_params["build_id"] == 500:
                raise DeadlockError("boom", code="UPSTREAM_ERROR", status=502)
            return {"hero_build": {"hero_build_id": path_params["build_id"], "version": 2}}
        return {"badge": 83, "rank": 8, "subrank": 3}


PROFILES = [
    {
        "account_id": 22202,
        "personaname": "Test Pilot",
        "avatar": "https://x/s.jpg",
        "avatarmedium": "https://x/m.jpg",
        "avatarfull": "https://x/f.jpg",
        "countrycode": "SE",
        "profileurl": "https://steamcommunity.com/profiles/1",
    }
]


def make_source(builds_found=None):
    api = FakeAPI()
    asked_for = []

    async def match_history(account_id):
        return [{"match_id": 1}]

    async def hero_stats(account_id):
        return [{"hero_id": 1}]

    async def heroes_list(only_active=True):
        asked_for.append(only_active)
        return [
            {"id": 1, "name": "Abrams", "images": {"icon_hero_card": "https://x/a-card.png", "icon_image_small": "https://x/a-small.png"}},
            {"id": 2, "name": "Haze", "images": {"icon_hero_card_webp": "https://x/h-card.webp", "icon_hero_card": "https://x/h-card.png"}},
            {"id": 3, "name": "Ghost", "images": {}},
            {"id": 4, "name": "Bare"},
        ]

    async def profiles(account_ids):
        assert account_ids == [22202]
        return PROFILES

    async def ranks_list():
        return [{"tier": 8, "name": "Oracle"}]

    async def items_list():
        return [{"id": 1, "name": "Extra Charge"}]

    async def matches_get(match_id):
        return {"match_info": {"match_id": match_id}}

    async def builds_search(**query):
        api.calls.append({"path": "/v1/builds", "path_params": None, "query": query})
        if builds_found is not None:
            return builds_found
        return [
            {"hero_build": {"hero_build_id": 5, "version": 1}},
            {"hero_build": {"hero_build_id": 5, "version": 3}},
            {"hero_build": {"hero_build_id": 77, "version": 9}},  # a different build the search also matched
        ]

    src = object.__new__(SdkSource)
    src._dl = SimpleNamespace(
        api=api,
        players=SimpleNamespace(match_history=match_history, hero_stats=hero_stats, profiles=profiles),
        heroes=SimpleNamespace(list=heroes_list),
        ranks=SimpleNamespace(list=ranks_list),
        items=SimpleNamespace(list=items_list),
        builds=SimpleNamespace(search=builds_search),
        matches=SimpleNamespace(get=matches_get),
    )
    src.asked_for = asked_for
    return src, api


def test_baseline_query_uses_documented_path_and_parameters():
    src, api = make_source()
    rows = asyncio.run(
        src.baseline(min_badge=80, max_badge=89, since_unix=1_700_000_000, min_duration_s=1500, max_duration_s=2700)
    )
    assert rows == [{"hero_id": 1, "matches": 10}]
    call = api.calls[0]
    assert call["path"] == "/v1/analytics/hero-stats"
    assert call["path"] in typing.get_args(GetPath)
    assert set(call["query"]) <= set(HeroStatsGetQuery.__annotations__)
    assert call["query"]["min_average_badge"] == 80
    assert call["query"]["max_average_badge"] == 89
    assert call["query"]["min_duration_s"] == 1500


def test_rank_uses_documented_path():
    src, api = make_source()
    assert asyncio.run(src.rank(22202))["badge"] == 83
    call = api.calls[0]
    assert call["path"] == "/v1/players/{account_id}/rank"
    assert call["path"] in typing.get_args(GetPath)
    assert call["path_params"] == {"account_id": 22202}


def test_heroes_map_id_to_name_and_best_available_portrait():
    src, _ = make_source()
    heroes = asyncio.run(src.heroes())
    assert heroes[1] == {"name": "Abrams", "icon": "https://x/a-small.png"}  # face portrait beats the tall card
    assert heroes[2]["icon"] == "https://x/h-card.webp"  # webp preferred when offered
    assert heroes[3] == {"name": "Ghost", "icon": None}
    assert heroes[4] == {"name": "Bare", "icon": None}


def test_profile_picks_the_largest_avatar():
    src, _ = make_source()
    assert asyncio.run(src.profile(22202)) == {
        "name": "Test Pilot",
        "avatar": "https://x/f.jpg",
        "country": "SE",
        "profile_url": "https://steamcommunity.com/profiles/1",
    }


def test_profile_is_none_when_the_api_has_no_row():
    src, _ = make_source()
    PROFILES.clear()
    try:
        assert asyncio.run(src.profile(22202)) is None
    finally:
        PROFILES.append({"account_id": 22202, "personaname": "Test Pilot"})


def test_ranks_pass_through():
    src, _ = make_source()
    assert asyncio.run(src.ranks()) == [{"tier": 8, "name": "Oracle"}]


def test_history_and_hero_stats_pass_through():
    src, _ = make_source()
    assert asyncio.run(src.match_history(1)) == [{"match_id": 1}]
    assert asyncio.run(src.player_hero_stats(1)) == [{"hero_id": 1}]


def test_baseline_leaves_out_filters_that_were_not_given():
    src, api = make_source()
    asyncio.run(src.baseline(min_badge=None, max_badge=None, since_unix=1_700_000_000, min_duration_s=None, max_duration_s=None))
    query = api.calls[0]["query"]
    assert query == {"min_unix_timestamp": 1_700_000_000}
    assert set(query) <= set(HeroStatsGetQuery.__annotations__)


def test_counters_use_documented_path_and_parameters():
    src, api = make_source()
    rows = asyncio.run(src.counters(min_badge=80, max_badge=89, since_unix=1_700_000_000))
    assert rows[0]["enemy_hero_id"] == 2
    call = api.calls[0]
    assert call["path"] == "/v1/analytics/hero-counter-stats"
    assert call["path"] in typing.get_args(GetPath)
    assert set(call["query"]) <= set(HeroCountersStatsGetQuery.__annotations__)
    assert call["query"]["min_average_badge"] == 80


def test_build_win_records_use_documented_path_and_parameters():
    src, api = make_source()
    rows = asyncio.run(
        src.hero_build_stats(7, min_badge=80, max_badge=89, since_unix=1_700_000_000, min_matches=100)
    )
    assert rows[0]["hero_build_id"] == 5
    call = api.calls[0]
    assert call["path"] == "/v1/analytics/hero-build-stats/{hero_id}"
    assert call["path"] in typing.get_args(GetPath)
    assert call["path_params"] == {"hero_id": 7} and set(call["path_params"]) <= set(HeroBuildStatsGetPath.__annotations__)
    assert set(call["query"]) <= set(HeroBuildStatsGetQuery.__annotations__)
    assert call["query"]["min_matches"] == 100
    assert call["query"]["min_average_badge"] == 80 and call["query"]["max_average_badge"] == 89
    assert call["query"]["match_mode"] == "ranked,unranked"  # no bot matches
    assert "hero_build_id" not in call["query"]


def test_one_builds_record_can_be_recounted_and_unset_filters_are_omitted():
    src, api = make_source()
    asyncio.run(src.hero_build_stats(7, min_badge=None, max_badge=None, since_unix=1_700_000_000, min_matches=1, build_id=5))
    query = api.calls[0]["query"]
    assert query["hero_build_id"] == 5
    assert "min_average_badge" not in query and "max_average_badge" not in query


def test_build_contents_come_from_search_and_the_newest_version_of_the_right_build_wins():
    src, api = make_source()
    entry = asyncio.run(src.build_by_id(7, 5))
    assert entry["hero_build"]["version"] == 3
    assert len(api.calls) == 1 and api.calls[0]["path"] == "/v1/builds"
    assert set(api.calls[0]["query"]) <= set(SearchBuildsGetQuery.__annotations__)
    assert api.calls[0]["query"]["hero_id"] == 7 and api.calls[0]["query"]["build_id"] == 5


def test_build_contents_fall_back_to_fetching_the_build_directly():
    src, api = make_source(builds_found=[])
    entry = asyncio.run(src.build_by_id(7, 6))
    assert entry["hero_build"]["hero_build_id"] == 6
    call = api.calls[-1]
    assert call["path"] == "/v1/builds/{hero_id}/{build_id}" and call["path"] in typing.get_args(GetPath)
    assert call["path_params"] == {"hero_id": 7, "build_id": 6}
    assert set(call["path_params"]) <= set(FetchBuildLiveGetPath.__annotations__)


def test_a_build_the_api_does_not_have_is_none_but_other_errors_surface():
    src, _ = make_source(builds_found=[])
    assert asyncio.run(src.build_by_id(7, 404)) is None
    with pytest.raises(DeadlockError):
        asyncio.run(src.build_by_id(7, 500))


def test_hero_assets_and_items_pass_through():
    src, _ = make_source()
    assert [h["id"] for h in asyncio.run(src.hero_assets())] == [1, 2, 3, 4]
    asyncio.run(src.all_hero_assets())
    asyncio.run(src.heroes())
    assert src.asked_for == [True, False, False]  # grid wants playable heroes; names and detail want retired ones too
    assert asyncio.run(src.items()) == [{"id": 1, "name": "Extra Charge"}]


def test_kill_death_stats_use_documented_path_and_parameters():
    src, api = make_source()
    rows = asyncio.run(src.kill_death_stats(min_badge=80, max_badge=89, since_unix=1_700_000_000))
    assert rows[0]["deaths"] == 9
    call = api.calls[0]
    assert call["path"] == "/v1/analytics/kill-death-stats" and call["path"] in typing.get_args(GetPath)
    assert set(call["query"]) <= set(KillDeathStatsGetQuery.__annotations__)
    assert call["query"] == {"min_average_badge": 80, "max_average_badge": 89, "min_unix_timestamp": 1_700_000_000}
    src, api = make_source()
    asyncio.run(src.kill_death_stats(min_badge=None, max_badge=None, since_unix=5))
    assert api.calls[0]["query"] == {"min_unix_timestamp": 5}  # unset filters are left out


def test_map_info_uses_documented_path():
    src, api = make_source()
    assert asyncio.run(src.map_info())["radius"] == 10000
    assert api.calls[0]["path"] == "/v1/assets/map" and api.calls[0]["path"] in typing.get_args(GetPath)


def test_match_metadata_passes_through():
    src, _ = make_source()
    assert asyncio.run(src.match_metadata(77)) == {"match_info": {"match_id": 77}}
