"""Finding a player by name. The community API is always faked; nothing here reaches the network."""

import asyncio
from types import SimpleNamespace

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import source as source_module
from app.main import app, get_source
from app.source import SdkSource, search_row
from tests.fixtures import PROFILE, FakeSource


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def row(account_id, name, **more):
    base = {
        "account_id": account_id, "name": name, "real_name": None, "avatar": f"https://a.example/{account_id}.jpg",
        "country": None, "profile_url": f"https://steamcommunity.com/profiles/{account_id}", "games_30d": 12, "badge": None,
    }
    return {**base, **more}


def search(client, q, **params):
    return client.get("/api/search/players", params={"q": q, **params})


# --- the endpoint -----------------------------------------------------------------------------------------------------


def test_a_name_is_searched_and_the_matches_come_back_in_the_apis_order(client):
    src = use(FakeSource(search_rows=[row(1, "Mira"), row(2, "Mirage"), row(3, "Mirai")]))
    body = search(client, "  Mira  ").json()
    assert [r["name"] for r in body["results"]] == ["Mira", "Mirage", "Mirai"]
    assert body["query"] == "Mira" and body["kind"] == "name" and body["from_link"] is None
    assert src.search_calls == [{"query": "Mira", "limit": 10, "include_inactive": False}]


def test_inactive_players_are_only_searched_when_asked_for(client):
    src = use(FakeSource(search_rows=[row(1, "Mira")]))
    body = search(client, "Mira", inactive="true").json()
    assert body["inactive_included"] is True
    assert src.search_calls[0]["include_inactive"] is True


def test_each_match_carries_what_the_page_draws(client):
    use(FakeSource(search_rows=[row(7, "Mira", real_name="Mira M", country="se", games_30d=44, badge=83)]))
    (hit,) = search(client, "Mira").json()["results"]
    assert hit["account_id"] == 7 and hit["name"] == "Mira" and hit["real_name"] == "Mira M"
    assert hit["country"] == "SE" and hit["games_30d"] == 44
    assert hit["rank"] == "Oracle 3" and hit["rank_image"] == "https://assets.example/oracle3.png"
    assert hit["avatar"] == "https://a.example/7.jpg" and hit["profile_url"].startswith("https://steamcommunity.com/")
    assert hit["saved_group"] is None and hit["nickname"] is None and hit["is_me"] is False


def test_a_match_with_no_badge_has_no_rank(client):
    use(FakeSource(search_rows=[row(7, "Mira", badge=None)]))
    (hit,) = search(client, "Mira").json()["results"]
    assert hit["rank"] is None and hit["rank_image"] is None


def test_the_page_never_gets_unsafe_links_odd_countries_or_control_characters(client):
    use(FakeSource(search_rows=[
        row(7, "Mi\u0007ra\n", avatar="javascript:alert(1)", profile_url="data:text/html,x", country="<script>"),
    ]))
    (hit,) = search(client, "Mira").json()["results"]
    assert hit["name"] == "Mira" and hit["avatar"] is None and hit["profile_url"] is None and hit["country"] is None


def test_saved_players_and_you_are_marked_in_the_results(client):
    use(FakeSource(search_rows=[row(1, "Mira"), row(2, "Mirage"), row(3, "Mirai")]))
    client.put("/api/favorites/2", json={"group": "pro", "nickname": "The Mirage"})
    from app import main

    main.get_store().set_setting("me", {"account_id": 3, "name": "Mirai"})
    by_id = {r["account_id"]: r for r in search(client, "Mira").json()["results"]}
    assert by_id[1]["saved_group"] is None and by_id[1]["is_me"] is False
    assert by_id[2]["saved_group"] == "pro" and by_id[2]["nickname"] == "The Mirage"
    assert by_id[3]["is_me"] is True


def test_no_matches_is_an_empty_list_not_an_error(client):
    use(FakeSource(search_rows=[]))
    reply = search(client, "Nobody")
    assert reply.status_code == 200 and reply.json()["results"] == []


def test_no_more_than_ten_matches_are_returned(client):
    use(FakeSource(search_rows=[row(i, f"Mira{i}") for i in range(1, 30)]))
    assert len(search(client, "Mira").json()["results"]) == 10


@pytest.mark.parametrize("text", ["", " ", "a", "  b  ", "ab", "a\x00b"])
def test_a_name_needs_at_least_three_characters(client, text):
    src = use(FakeSource(search_rows=[row(1, "Mira")]))
    reply = search(client, text)
    assert reply.status_code == 422 and "at least 3" in reply.json()["detail"]
    assert src.search_calls == []  # no point asking the API


def test_an_overlong_query_is_refused(client):
    use(FakeSource())
    assert search(client, "x" * 201).status_code == 422


@pytest.mark.parametrize(
    "code, status", [("RATE_LIMITED", 429), ("QUERY_TIMEOUT", 504), ("UPSTREAM_ERROR", 502)]
)
def test_api_trouble_becomes_a_plain_message(client, code, status):
    use(FakeSource(search_error=DeadlockError("x", code=code, status=502)))
    reply = search(client, "Mira")
    assert reply.status_code == status and reply.json()["detail"]


def test_a_missing_rank_list_only_costs_the_rank_label(client):
    use(FakeSource(search_rows=[row(7, "Mira", badge=83)], ranks_error=DeadlockError("down", code="UPSTREAM_ERROR", status=502)))
    (hit,) = search(client, "Mira").json()["results"]
    assert hit["name"] == "Mira" and hit["rank"] == "Oracle 3"  # the name still comes from the SDK's built-in list
    assert hit["rank_image"] is None  # only the picture needed the live list


# --- ids and links are looked up, not searched for -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["22202", "[U:1:22202]", "76561197960287930", "https://steamcommunity.com/profiles/76561197960287930"],
)
def test_an_id_or_profile_link_is_resolved_without_a_name_search(client, text):
    src = use(FakeSource(search_rows=[row(99, "Someone else")]))
    body = search(client, text).json()
    assert body["kind"] == "id" and src.search_calls == []
    (hit,) = body["results"]
    assert hit["account_id"] == 22202 and hit["name"] == PROFILE["name"] and hit["avatar"] == PROFILE["avatar"]
    assert hit["country"] == "SE"


def test_an_id_still_resolves_when_the_profile_is_missing(client):
    use(FakeSource(profile_error=DeadlockError("nope", code="NOT_FOUND", status=404)))
    (hit,) = search(client, "22202").json()["results"]
    assert hit["account_id"] == 22202 and hit["name"] is None and hit["avatar"] is None


def test_a_custom_steam_link_searches_for_its_name(client):
    src = use(FakeSource(search_rows=[row(1, "darkwatch")]))
    body = search(client, "https://steamcommunity.com/id/darkwatch/").json()
    assert body["kind"] == "name" and body["from_link"] == "darkwatch" and body["query"] == "darkwatch"
    assert src.search_calls[0]["query"] == "darkwatch"


def test_a_one_letter_custom_link_is_still_too_short_to_search(client):
    use(FakeSource())
    assert search(client, "steamcommunity.com/id/x").status_code == 422


# --- the real source ---------------------------------------------------------------------------------------------------------


PROFILE_ROW = {
    "account_id": 22202, "personaname": "Mira", "realname": "Mira M", "countrycode": "SE",
    "avatar": "https://x/s.jpg", "avatarmedium": "https://x/m.jpg", "avatarfull": "https://x/f.jpg",
    "profileurl": "https://steamcommunity.com/profiles/76561197960287930", "matches_played_last_30d": 31,
    "last_team_avg_badge": 83, "friends": [], "last_updated": "2026-01-01T00:00:00Z",
}


def sdk_source(found, calls):
    async def get(path, *, query=None, path_params=None):
        calls.append({"path": path, "query": query})
        return found

    src = object.__new__(SdkSource)
    src._dl = SimpleNamespace(api=SimpleNamespace(get=get))
    src._searches = {}
    return src


def test_the_row_is_flat_and_prefers_the_medium_picture():
    assert search_row(PROFILE_ROW) == {
        "account_id": 22202, "name": "Mira", "real_name": "Mira M", "avatar": "https://x/m.jpg", "country": "SE",
        "profile_url": "https://steamcommunity.com/profiles/76561197960287930", "games_30d": 31, "badge": 83,
    }


@pytest.mark.parametrize("bad", [None, 0, -4, 2**32, "5", True, 1.5])
def test_a_profile_without_a_usable_account_id_is_dropped(bad):
    assert search_row({**PROFILE_ROW, "account_id": bad}) is None


def test_missing_or_wrong_typed_fields_become_none():
    out = search_row({"account_id": 5, "personaname": 7, "realname": "  ", "last_team_avg_badge": 0, "matches_played_last_30d": "x"})
    assert out["name"] is None and out["real_name"] is None and out["badge"] is None and out["games_30d"] is None


def test_the_search_uses_the_documented_endpoint_and_parameters():
    import typing

    from deadlock_sdk._generated.api import GetPath, SteamSearchGetQuery

    calls = []
    src = sdk_source([PROFILE_ROW], calls)
    asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))
    (call,) = calls
    assert call["path"] == "/v1/players/steam-search" and call["path"] in typing.get_args(GetPath)
    assert call["query"] == {"search_query": "Mira", "limit": 10}
    assert set(call["query"]) <= set(SteamSearchGetQuery.__annotations__)


def test_including_inactive_players_lowers_the_activity_filter_to_zero():
    from deadlock_sdk._generated.api import SteamSearchGetQuery

    calls = []
    src = sdk_source([], calls)
    asyncio.run(src.search_players("Mira", limit=10, include_inactive=True))
    assert calls[0]["query"]["min_matches_played_last_30d"] == 0
    assert set(calls[0]["query"]) <= set(SteamSearchGetQuery.__annotations__)


def test_the_same_search_within_a_minute_is_answered_from_memory(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(source_module.time, "monotonic", lambda: clock[0])
    calls = []
    src = sdk_source([PROFILE_ROW], calls)
    first = asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))
    clock[0] += 30
    again = asyncio.run(src.search_players("MIRA", limit=10, include_inactive=False))  # case does not matter
    assert len(calls) == 1 and again == first
    again[0]["name"] = "changed"  # what a caller does with the rows must not leak into the memory
    assert asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))[0]["name"] == "Mira"
    clock[0] += 31
    asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))
    assert len(calls) == 2


def test_inactive_and_active_searches_are_remembered_separately():
    calls = []
    src = sdk_source([PROFILE_ROW], calls)
    asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))
    asyncio.run(src.search_players("Mira", limit=10, include_inactive=True))
    assert len(calls) == 2


def test_the_memory_does_not_grow_without_limit():
    calls = []
    src = sdk_source([PROFILE_ROW], calls)
    for i in range(source_module.SEARCH_CACHE_MAX + 20):
        asyncio.run(src.search_players(f"name{i}", limit=10, include_inactive=False))
    assert len(src._searches) <= source_module.SEARCH_CACHE_MAX


def test_junk_in_the_apis_answer_is_skipped():
    src = sdk_source([PROFILE_ROW, "nonsense", {"personaname": "no id"}, None], [])
    rows = asyncio.run(src.search_players("Mira", limit=10, include_inactive=False))
    assert [r["account_id"] for r in rows] == [22202]
