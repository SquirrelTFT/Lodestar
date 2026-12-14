import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app.main import app, get_source
from tests.fixtures import (
    BUILD_CONTENT,
    HERO_A,
    HERO_B,
    HERO_ICONS,
    HERO_ASSETS,
    PROFILE,
    FakeSource,
    build_stat,
    game,
    raw_hero,
)


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def test_index_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Lodestar" in r.text


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"


def test_happy_path(client):
    src = use(FakeSource())
    r = client.get("/api/analyze", params={"player": "[U:1:22202]"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["player"]["account_id"] == 22202
    assert body["player"]["rank"] == "Oracle 3"
    assert body["player"]["tier"] == 8
    assert body["player"]["bracket"] == "Oracle"
    assert body["compare"]["bracket"] == "Oracle"
    assert body["focus"][0]["key"] == "deaths"
    call = src.baseline_calls[0]
    assert (call["min_badge"], call["max_badge"]) == (80, 89)
    assert (call["min_duration_s"], call["max_duration_s"]) == (1500, 2700)


def test_accepts_steam_profile_urls_and_steamid64(client):
    use(FakeSource())
    for player in ("https://steamcommunity.com/profiles/76561197960287930", "76561197960287930", "22202"):
        r = client.get("/api/analyze", params={"player": player})
        assert r.status_code == 200, (player, r.text)
        assert r.json()["player"]["account_id"] == 22202


def test_compare_next_uses_the_bracket_above(client):
    src = use(FakeSource())
    body = client.get("/api/analyze", params={"player": "22202", "compare": "next"}).json()
    assert body["compare"]["bracket"] == "Phantom"
    assert src.baseline_calls[0]["min_badge"] == 90


def test_compare_next_stops_at_eternus(client):
    src = use(FakeSource(rank={"badge": 115, "rank": 11, "subrank": 5}))
    body = client.get("/api/analyze", params={"player": "22202", "compare": "next"}).json()
    assert body["compare"]["bracket"] == "Eternus"
    assert src.baseline_calls[0]["min_badge"] == 110


def test_custom_steam_name_gives_a_helpful_400(client):
    use(FakeSource())
    r = client.get("/api/analyze", params={"player": "https://steamcommunity.com/id/somebody"})
    assert r.status_code == 400
    assert "can't be resolved" in r.json()["detail"]


def test_private_profile_gives_403(client):
    use(FakeSource(history_error=DeadlockError("private", code="FORBIDDEN", status=403)))
    r = client.get("/api/analyze", params={"player": "22202"})
    assert r.status_code == 403
    assert "private" in r.json()["detail"]


def test_rate_limit_gives_429(client):
    use(FakeSource(history_error=DeadlockError("slow down", code="RATE_LIMITED", status=429)))
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 429


def test_unknown_rank_asks_for_a_tier_then_works_with_one(client):
    use(FakeSource(rank={"badge": 0, "rank": 0, "subrank": 0}))
    r = client.get("/api/analyze", params={"player": "22202"})
    assert r.status_code == 422
    assert "rank" in r.json()["detail"].lower()
    ok = client.get("/api/analyze", params={"player": "22202", "tier": 8})
    assert ok.status_code == 200
    assert ok.json()["player"]["rank"] is None
    assert ok.json()["player"]["rank_image"] is None


def test_rank_lookup_failure_is_tolerated_when_a_tier_is_given(client):
    use(FakeSource(rank_error=DeadlockError("nope", code="NOT_FOUND", status=404)))
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 422
    assert client.get("/api/analyze", params={"player": "22202", "tier": 8}).status_code == 200


def test_not_enough_games_gives_422(client):
    use(FakeSource(hist=[game(0), game(1)]))
    r = client.get("/api/analyze", params={"player": "22202"})
    assert r.status_code == 422
    assert "usable game" in r.json()["detail"]


def test_bad_duration_window_gives_422(client):
    use(FakeSource())
    r = client.get("/api/analyze", params={"player": "22202", "min_minutes": 40, "max_minutes": 30})
    assert r.status_code == 422


def test_player_card_has_profile_and_rank_art(client):
    use(FakeSource())
    player = client.get("/api/analyze", params={"player": "22202"}).json()["player"]
    assert player["name"] == PROFILE["name"]
    assert player["avatar"] == PROFILE["avatar"]
    assert player["country"] == "SE"
    assert player["profile_url"] == PROFILE["profile_url"]
    assert player["rank_image"] == "https://assets.example/oracle3.png"


def test_bracket_gets_its_own_badge_image(client):
    use(FakeSource())
    body = client.get("/api/analyze", params={"player": "22202", "compare": "next"}).json()
    assert body["compare"]["bracket_image"] == "https://assets.example/phantom.png"


def test_missing_profile_and_rank_art_do_not_break_the_report(client):
    use(
        FakeSource(
            profile_error=DeadlockError("nope", code="NOT_FOUND", status=404),
            ranks_error=DeadlockError("down", code="UPSTREAM_ERROR", status=502),
        )
    )
    r = client.get("/api/analyze", params={"player": "22202"})
    assert r.status_code == 200
    body = r.json()
    assert body["player"]["name"] is None
    assert body["player"]["avatar"] is None
    assert body["player"]["rank"] == "Oracle 3"  # text label still works without the art
    assert body["player"]["rank_image"] is None
    assert body["compare"]["bracket_image"] is None


def test_profile_with_no_data_at_all_is_fine(client):
    use(FakeSource(profile={}))
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 200


def test_only_http_urls_reach_the_browser(client):
    bad = {**PROFILE, "avatar": "javascript:alert(1)", "profile_url": "data:text/html,hi"}
    use(FakeSource(profile=bad))
    player = client.get("/api/analyze", params={"player": "22202"}).json()["player"]
    assert player["avatar"] is None
    assert player["profile_url"] is None


def test_report_carries_portraits_kda_and_recent_games(client):
    use(FakeSource())
    body = client.get("/api/analyze", params={"player": "22202"}).json()
    assert body["overview"]["kda"] > 0 and body["overview"]["expected_kda"] > 0
    first = body["recent"][0]
    assert {"hero_id", "name", "icon", "win", "kills", "deaths", "assists", "minutes", "ranked", "start_time"} <= set(first)
    assert first["icon"] == HERO_ICONS[first["hero_id"]]
    assert all(h["icon"] for h in body["heroes"])
    assert HERO_A in {h["hero_id"] for h in body["heroes"]}


def test_ui_assets_are_served(client):
    for path, marker in (("/static/app.js", "analyze"), ("/static/app.css", ":root")):
        r = client.get(path)
        assert r.status_code == 200, path
        assert marker in r.text
    page = client.get("/").text
    assert "/static/app.css" in page and "/static/app.js" in page


# ---- heroes

def test_hero_grid_lists_playable_heroes_alphabetically(client):
    use(FakeSource())
    r = client.get("/api/heroes")
    assert r.status_code == 200
    heroes = r.json()["heroes"]
    assert [h["name"] for h in heroes] == ["Abrams", "Haze", "Newcomer"]
    assert heroes[0]["icon"] == "https://assets.example/abrams-small.png"


def test_hero_grid_only_sends_web_links_for_art(client):
    bad = [raw_hero(1, "Sneaky", images={"icon_image_small": "javascript:alert(1)"})]
    use(FakeSource(hero_assets=bad))
    assert client.get("/api/heroes").json()["heroes"][0]["icon"] is None


def test_hero_grid_errors_map_to_friendly_status(client):
    use(FakeSource(hero_assets_error=DeadlockError("slow", code="RATE_LIMITED", status=429)))
    assert client.get("/api/heroes").status_code == 429


def test_hero_page_has_every_section_for_all_ranks(client):
    src = use(FakeSource())
    r = client.get(f"/api/heroes/{HERO_A}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hero"]["name"] == "Abrams"
    assert body["bracket"] == {"tier": None, "label": "All ranks", "days": 30}
    assert body["unavailable"] == []
    assert body["stats"]["matches"] > 0
    assert body["items"]["early"][0]["name"] == "Basic Magazine"
    assert [b["name"] for b in body["builds"]["proven"]] == ["Frontline"]
    assert body["builds"]["proven"][0]["win_rate"] == pytest.approx(0.54)
    assert body["matchups"]["strong"][0]["name"] == "Haze"
    call = src.baseline_calls[0]
    assert call["min_badge"] is None and call["max_badge"] is None
    assert call["min_duration_s"] is None
    stats_call = src.build_stat_calls[0]
    assert stats_call["hero_id"] == HERO_A and stats_call.get("build_id") is None
    assert stats_call["min_badge"] is None and stats_call["max_badge"] is None
    # only the proven builds and the most played ones get fetched, each once (5 and 6 are both)
    assert sorted(src.build_content_calls) == [(HERO_A, 5), (HERO_A, 6), (HERO_A, 7), (HERO_A, 9)]


def test_hero_page_for_a_rank_filters_every_analytics_call(client):
    src = use(FakeSource())
    body = client.get(f"/api/heroes/{HERO_A}", params={"tier": 8, "days": 14}).json()
    assert body["bracket"]["label"] == "Oracle" and body["bracket"]["tier"] == 8 and body["bracket"]["days"] == 14
    for call in (src.baseline_calls[0], src.counter_calls[0], src.build_stat_calls[0]):
        assert (call["min_badge"], call["max_badge"]) == (80, 89)


def test_hero_page_survives_every_optional_source_failing(client):
    boom = DeadlockError("down", code="UPSTREAM_ERROR", status=502)
    use(FakeSource(items_error=boom, builds_error=boom, counters_error=boom, baseline_error=boom, ranks_error=boom))
    r = client.get(f"/api/heroes/{HERO_B}", params={"tier": 9})
    assert r.status_code == 200
    body = r.json()
    assert set(body["unavailable"]) == {"stats", "items", "builds", "matchups"}
    assert body["hero"]["name"] == "Haze"
    assert body["bracket"]["label"] == "Phantom"  # still named from the built-in rank list


def test_unknown_hero_gives_404(client):
    use(FakeSource())
    assert client.get("/api/heroes/31337").status_code == 404


def test_hero_page_works_for_a_retired_hero(client):
    use(FakeSource())
    assert client.get("/api/heroes/50").status_code == 200


def test_hero_page_validates_its_parameters(client):
    use(FakeSource())
    assert client.get(f"/api/heroes/{HERO_A}", params={"tier": 12}).status_code == 422
    assert client.get(f"/api/heroes/{HERO_A}", params={"days": 3}).status_code == 422
    assert client.get("/api/heroes/not-a-number").status_code == 422


def test_hero_page_icons_are_web_links_only(client):
    hero = raw_hero(3, "Odd", popular_items={"early_game": [{"item_id": 1, "class_name": "x", "pick_pct": 5, "winrate_pct": 50}], "mid_game": [], "late_game": []})
    use(FakeSource(hero_assets=[hero]))
    body = client.get("/api/heroes/3").json()
    assert body["hero"]["icon"].startswith("https://")


def test_page_wiring_matches_the_markup(client):
    """Every id the scripts look up and every icon they draw must exist in index.html."""
    import re

    page = client.get("/").text
    scripts = re.findall(r'<script src="(/static/[^"]+)"', page)
    assert "/static/app.js" in scripts
    source = "\n".join(client.get(path).text for path in scripts)  # a missing file would fail here

    ids = set(re.findall(r'\$\("#([\w-]+)"\)', source)) | {f"page-{n}" for n in ("analyse", "heroes", "hero", "match")}
    missing = sorted(i for i in ids if f'id="{i}"' not in page)
    assert not missing, f"ids used in scripts but absent from index.html: {missing}"

    names = set(re.findall(r'icon\("([\w-]+)"', source)) | set(re.findall(r'(?:iconName|icon): "([\w-]+)"', source))
    names |= set(re.findall(r'iconName: "([\w-]+)"', source))
    undefined = sorted(n for n in names if f'id="i-{n}"' not in page)
    assert not undefined, f"icons used in scripts but missing from the sprite: {undefined}"

    # every tab has a panel, and the nav and both hero pages are present
    for tab in re.findall(r'data-tab="([\w-]+)"', page):
        assert f'id="panel-{tab}"' in page, f"tab {tab} has no panel"
    assert 'data-route="heroes"' in page and 'id="hero-grid"' in page and 'id="hero-view"' in page


def test_a_build_edited_inside_the_window_is_recounted_from_the_edit(client):
    import copy
    import time

    edited_at = int(time.time()) - 86400  # yesterday, well inside the default 30 days
    content = copy.deepcopy(BUILD_CONTENT)
    content[5]["hero_build"]["last_updated_timestamp"] = edited_at
    recount = [build_stat(5, 300, 200, 60)]  # only 500 games since the edit
    src = use(FakeSource(build_content=content, recount=recount))
    body = client.get(f"/api/heroes/{HERO_A}").json()
    recounts = [c for c in src.build_stat_calls if c.get("build_id") == 5]
    assert len(recounts) == 1 and recounts[0]["since_unix"] == edited_at
    assert body["builds"]["proven"] == []  # the old record no longer counts, and 500 games is not enough


def test_an_edited_build_with_a_big_enough_fresh_record_stays(client):
    import copy
    import time

    content = copy.deepcopy(BUILD_CONTENT)
    content[5]["hero_build"]["last_updated_timestamp"] = int(time.time()) - 86400
    src = use(FakeSource(build_content=content, recount=[build_stat(5, 1100, 900, 150)]))
    proven = client.get(f"/api/heroes/{HERO_A}").json()["builds"]["proven"]
    assert [(b["name"], b["matches"]) for b in proven] == [("Frontline", 2000)]


def test_untouched_builds_are_not_recounted(client):
    src = use(FakeSource())
    client.get(f"/api/heroes/{HERO_A}")
    assert [c.get("build_id") for c in src.build_stat_calls] == [None]


def test_when_no_build_qualifies_the_section_says_so(client):
    use(FakeSource(build_stats=[build_stat(7, 2450, 2550, 400)]))
    builds = client.get(f"/api/heroes/{HERO_A}").json()["builds"]
    assert builds["proven"] == [] and builds["checked"] == 1



# ---------------------------------------------------------------- freshness and the intro

def test_health_reports_the_version(client):
    from app import __version__

    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["version"] == __version__
    assert len(body["data_id"]) == 12  # a fingerprint of the data folder, so the launcher can tell copies apart


def test_the_footer_shows_the_version_that_health_reports(client):
    from app import __version__

    assert f"Lodestar {__version__}." in client.get("/").text


@pytest.mark.parametrize("path", ["/", "/overlay", "/static/app.css", "/static/splash.js", "/static/features/match.js"])
def test_pages_and_scripts_are_rechecked_every_time(client, path):
    reply = client.get(path)
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "no-cache"
    if path.startswith("/static/"):  # unchanged files are answered with a short "not modified"
        again = client.get(path, headers={"If-None-Match": reply.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"


def test_the_api_is_not_given_a_cache_rule_by_the_page_rule(client):
    assert "cache-control" not in client.get("/api/health").headers


def test_the_intro_can_be_forced_and_the_flag_is_tidied_from_the_address(client):
    page = client.get("/").text
    assert '<script src="/static/gate.js"></script>' in page  # the early script in the head (not inline: the CSP forbids that)
    gate = client.get("/static/gate.js").text
    assert "splash=1" in gate and "history.replaceState" in gate
    assert "/?splash=1" in page  # the footer's replay link


# ---------------------------------------------------------------- most popular builds

def _popular_content():
    import copy

    content = copy.deepcopy(BUILD_CONTENT)
    for build_id, name, item in ((7, "Everyone's pick", 101), (9, "Niche", 103)):
        content[build_id] = {"hero_build": {"hero_build_id": build_id, "hero_id": HERO_A, "name": name,
                                            "details": {"mod_categories": [{"name": "Core", "mods": [{"ability_id": item}]}]}}}
    return content


def test_the_hero_page_lists_the_most_played_builds_next_to_the_proven_ones(client):
    use(FakeSource(build_content=_popular_content()))
    builds = client.get(f"/api/heroes/{HERO_A}").json()["builds"]
    assert [b["name"] for b in builds["proven"]] == ["Frontline"]
    assert [(b["name"], b["matches"], b["proven"]) for b in builds["popular"]] == [
        ("Everyone's pick", 5000, False), ("Frontline", 2400, True), ("Niche", 800, False)]
    assert builds["popular"][0]["gaps"] == ["win_rate"]
    assert builds["popular_rule"] == {"min_matches": 300, "min_players": 20}


def test_an_edited_popular_build_is_ranked_by_its_games_since_the_edit(client):
    import time

    content = _popular_content()
    content[7]["hero_build"]["last_updated_timestamp"] = int(time.time()) - 86400
    use(FakeSource(build_content=content, recount=[build_stat(7, 300, 300, 80)]))  # 600 games since the edit
    popular = client.get(f"/api/heroes/{HERO_A}").json()["builds"]["popular"]
    assert [(b["name"], b["matches"]) for b in popular] == [("Frontline", 2400), ("Niche", 800), ("Everyone's pick", 600)]
