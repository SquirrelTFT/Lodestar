"""Patch notes: reading a feed nobody has seen, matching heroes by name, and the before/after numbers."""

import time

import pytest
from fastapi.testclient import TestClient

from app import patches as P
from app.deps import current_owner
from app.main import app, get_source
from app.routes import extras
from tests.fixtures import FakeSource

HEROES = {1: "Abrams", 2: "Haze", 3: "Seven", 4: "Pocket", 5: "Lady Geist", 6: "The Doorman", 7: "Mo & Krill", 8: "Dynamo"}


def match(hero, win, at, i=0, **over):
    row = {
        "hero_id": hero, "match_id": 50_000 + at + i, "start_time": at, "match_duration_s": 1800, "game_mode": 1, "match_mode": 4,
        "player_team": 0, "match_result": 0 if win else 1, "abandoned_time_s": None,
    }
    row.update(over)
    return row


# --- reading the feed -------------------------------------------------------------------------------------------------


def test_a_patch_row_is_read_from_the_shape_the_sdk_documents():
    rows = [{
        "title": "Update 12 March", "pub_date": "Wed, 12 Mar 2025 20:00:00 +0000", "link": "https://forums.example/t/1",
        "content_encoded": "<p>Abrams: health up</p><ul><li>Haze: dagger damage down</li></ul>", "guid": {"is_perma_link": True, "text": "g1"},
        "category": {"domain": "d", "text": "Updates"}, "author": "x", "dc_creator": "y", "slash_comments": "0",
    }]
    (patch,) = P.parse_patches(rows)
    assert patch["title"] == "Update 12 March" and patch["unix"] == 1741809600 and patch["id"] == "g1"
    assert patch["link"] == "https://forums.example/t/1"
    assert patch["text"] == "Abrams: health up\nHaze: dagger damage down"


@pytest.mark.parametrize(
    "stamp, expected",
    [
        ("2025-03-12T20:00:00Z", 1741809600),
        ("2025-03-12T20:00:00+00:00", 1741809600),
        ("2025-03-12 20:00:00", 1741809600),
        (1741809600, 1741809600),
        (1741809600000, 1741809600),
        ("1741809600", 1741809600),
    ],
)
def test_dates_come_in_many_forms(stamp, expected):
    assert P.parse_patches([{"title": "t", "date": stamp}])[0]["unix"] == expected


@pytest.mark.parametrize("stamp", [None, "", "soon", "not a date", 5, -1, True, [], {}])
def test_a_patch_without_a_usable_date_is_dropped(stamp):
    assert P.parse_patches([{"title": "t", "pub_date": stamp}]) == []


def test_junk_feeds_do_not_raise():
    for junk in (None, "x", 5, {}, [None], [[]], ["a"], [{}], [{"title": 5, "pub_date": 1741809600}], [{"title": "  ", "pub_date": 1741809600}]):
        assert P.parse_patches(junk) == []


def test_patches_are_listed_newest_first_without_duplicates_and_capped():
    rows = [{"title": f"p{i}", "pub_date": 1_700_000_000 + i * 86400, "guid": f"g{i}"} for i in range(80)]
    rows.append({"title": "again", "pub_date": 1_700_000_000, "guid": "g0"})
    out = P.parse_patches(rows)
    assert len(out) == P.MAX_PATCHES == 60
    assert out[0]["title"] == "p79" and [p["unix"] for p in out] == sorted((p["unix"] for p in out), reverse=True)
    assert len({p["id"] for p in out}) == 60


def test_links_must_be_web_links_and_markup_is_flattened():
    (patch,) = P.parse_patches([{"title": "<b>Big</b> &amp; small", "pub_date": 1_700_000_000, "link": "javascript:alert(1)",
                                  "content": "<script>alert(1)</script><p>Hello&nbsp;<i>there</i></p>"}])
    assert patch["link"] is None and patch["title"] == "Big & small"
    assert "<" not in patch["text"] and "Hello there" in patch["text"]


def test_a_very_long_patch_is_cut_down_and_the_summary_is_short():
    (patch,) = P.parse_patches([{"title": "long", "pub_date": 1_700_000_000, "content": "<p>" + "word " * 20_000 + "</p>"}])
    assert len(patch["text"]) <= P.TEXT_LIMIT and len(patch["summary"]) <= P.SUMMARY_LIMIT


# --- hero names -------------------------------------------------------------------------------------------------------


def test_a_name_matches_on_word_boundaries_and_ignores_case():
    assert P.hero_mentions("Abrams gets more health", HEROES) == [1]
    assert P.hero_mentions("buffed ABRAMS and Dynamo.", HEROES) == [1, 8]
    assert P.hero_mentions("Abrams's shoulder charge", HEROES) == [1]
    assert P.hero_mentions("Abramsville and Dynamoss", HEROES) == []
    assert P.hero_mentions("", HEROES) == []


def test_names_with_spaces_and_symbols_match_and_the_article_is_optional():
    assert P.hero_mentions("Lady Geist: life drain", HEROES) == [5]
    assert P.hero_mentions("Doorman: door cooldown", HEROES) == [6]
    assert P.hero_mentions("The Doorman: door cooldown", HEROES) == [6]
    assert P.hero_mentions("Mo & Krill: burrow", HEROES) == [7]
    assert P.hero_mentions("lady   geist", HEROES) == []  # spacing must match


@pytest.mark.parametrize("text", ["Lasts seven seconds", "seven: lowercase is not a name", "A pocket of enemies", "They pocket the souls", "Seven seconds: longer"])
def test_a_name_that_is_an_everyday_word_does_not_match_ordinary_sentences(text):
    assert P.hero_mentions(text, HEROES) == []


@pytest.mark.parametrize(
    "text, hero",
    [
        ("Seven: Static Charge damage reduced", 3),
        ("Seven's lightning now chains", 3),
        ("Notes\nSeven\nStatic Charge reduced", 3),
        ("- Pocket - Barrage cooldown up", 4),
        ("Pocket: Enchanting Satchel", 4),
        ("Seven’s ultimate", 3),
    ],
)
def test_a_name_that_is_an_everyday_word_matches_when_written_like_a_heading(text, hero):
    assert hero in P.hero_mentions(text, HEROES)


def test_the_name_must_be_a_real_string_to_be_matched():
    assert P.hero_mentions("Abrams", {1: None, 2: "", 3: "x"}) == []  # type: ignore[dict-item]


# --- the player's heroes and the before/after numbers ------------------------------------------------------------------


def test_a_hero_you_play_has_three_games_among_your_last_fifty():
    history = [match(1, True, 1_000 + i) for i in range(3)] + [match(2, True, 2_000 + i) for i in range(2)]
    assert P.played_heroes(history) == {1: 3}


def test_only_the_last_fifty_games_count_for_the_heroes_you_play():
    old = [match(2, True, 100 + i) for i in range(5)]
    recent = [match(1, True, 10_000 + i) for i in range(50)]
    assert P.played_heroes(old + recent) == {1: 50}


def test_since_the_patch_compares_with_the_same_number_of_games_before():
    patch = 10_000
    before = [match(1, i < 2, 1_000 + i * 100) for i in range(10)]  # the two oldest are wins, the six nearest the patch are losses
    after = [match(1, i < 4, patch + 100 + i * 100) for i in range(6)]  # 4 wins in 6
    out = P.since_patch(before + after, patch, [1])
    assert out["after"] == {"games": 6, "wins": 4, "win_rate": 0.6667}
    assert out["before"]["games"] == 6 and out["before"]["wins"] == 0  # the six games nearest the patch
    assert out["enough"] is True and out["heroes"] == [{"hero_id": 1, "games": 6, "wins": 4, "win_rate": 0.6667}]


def test_a_win_rate_after_a_patch_waits_for_five_games():
    out = P.since_patch([match(1, True, 20_000 + i) for i in range(4)] + [match(1, False, 100 + i) for i in range(10)], 10_000)
    assert out["enough"] is False and out["needed"] == 5 and out["after"]["games"] == 4 and out["before"] is None


def test_no_games_after_the_patch():
    out = P.since_patch([match(1, True, 100 + i) for i in range(10)], 10_000)
    assert out["after"] == {"games": 0, "wins": 0, "win_rate": None} and out["before"] is None


def test_before_is_left_out_when_there_are_not_as_many_earlier_games():
    out = P.since_patch([match(1, True, 100)] + [match(1, True, 20_000 + i) for i in range(6)], 10_000)
    assert out["enough"] is True and out["before"] is None


def test_a_game_that_started_exactly_at_the_patch_counts_as_after():
    assert P.since_patch([match(1, True, 10_000)], 10_000)["after"]["games"] == 1


def test_games_that_do_not_count_are_ignored_after_a_patch():
    junk = [match(1, True, 20_000 + i, game_mode=4) for i in range(6)] + [match(1, True, 21_000 + i, abandoned_time_s=60) for i in range(6)]
    assert P.since_patch(junk, 10_000)["after"]["games"] == 0


# --- the view ---------------------------------------------------------------------------------------------------------


def feed():
    return P.parse_patches([
        {"title": "Newest", "pub_date": 1_700_300_000, "content": "<p>Abrams: health up. Seven seconds longer.</p>", "guid": "c"},
        {"title": "Middle", "pub_date": 1_700_200_000, "content": "<p>Haze: damage down</p>", "guid": "b"},
        {"title": "Oldest", "pub_date": 1_700_100_000, "content": "<p>Dynamo: pull range</p>", "guid": "a"},
        {"title": "Ancient", "pub_date": 1_600_000_000, "content": "<p>Abrams</p>", "guid": "z"},
    ])


def test_with_no_earlier_visit_the_latest_three_patches_are_listed():
    games = [match(1, True, 1_700_000_000 + i) for i in range(5)]
    view = P.build_patch_view(feed(), HEROES, games, last_open=None, now=1_700_400_000)
    assert view["mode"] == "latest" and [p["title"] for p in view["patches"]] == ["Newest", "Middle", "Oldest"]
    assert all(p["new"] is False for p in view["patches"])


def test_after_an_earlier_visit_only_newer_patches_are_listed_and_marked_new():
    view = P.build_patch_view(feed(), HEROES, [], last_open=1_700_150_000, now=1_700_400_000)
    assert view["mode"] == "since_visit" and [p["title"] for p in view["patches"]] == ["Newest", "Middle"]
    assert all(p["new"] for p in view["patches"])


def test_a_patch_is_flagged_for_your_heroes_only():
    games = [match(1, True, 1_700_000_000 + i) for i in range(4)] + [match(2, True, 1_700_000_100 + i) for i in range(2)]
    view = P.build_patch_view(feed(), HEROES, games, last_open=None, now=1_700_400_000)
    newest, middle, oldest = view["patches"]
    assert [h["name"] for h in newest["yours"]] == ["Abrams"] and newest["named"] == 1  # "seven seconds" is not Seven
    assert middle["yours"] == [] and middle["named"] == 1  # Haze is named but you play her only twice
    assert oldest["yours"] == [] and oldest["named"] == 1


def test_markers_cover_the_last_year_or_so():
    view = P.build_patch_view(feed(), HEROES, [], last_open=None, now=1_700_400_000)
    assert [m["title"] for m in view["markers"]] == ["Newest", "Middle", "Oldest"]  # the 1_600_000_000 patch is over a year old


def test_the_view_says_plainly_that_heroes_are_matched_by_name():
    assert "by its name" in P.build_patch_view(feed(), HEROES, [], last_open=None, now=1_700_400_000)["note"]


# --- the route ---------------------------------------------------------------------------------------------------------


class PatchSource(FakeSource):
    def __init__(self, *, rows=None, error=None, **kw):
        super().__init__(**kw)
        self.rows, self.error, self.patch_calls = rows, error, 0

    async def patches(self):
        self.patch_calls += 1
        if self.error:
            raise self.error
        return self.rows


@pytest.fixture
def client():
    extras.clear_patch_cache()
    yield TestClient(app)
    app.dependency_overrides.clear()
    extras.clear_patch_cache()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def recent_rows():
    now = int(time.time())
    return [
        {"title": "Abrams rework", "pub_date": now - 3 * 86400, "content": "<p>Abrams: everything changes</p>", "guid": "new"},
        {"title": "Old news", "pub_date": now - 200 * 86400, "content": "<p>Haze</p>", "guid": "old"},
    ]


def play(hero, n, wins, ago_days):
    now = int(time.time())
    return [match(hero, i < wins, now - ago_days * 86400 + i * 60, i) for i in range(n)]


def test_the_route_lists_patches_flags_your_heroes_and_gives_the_numbers(client):
    hist = play(1, 8, 6, 1) + play(1, 8, 2, 10)
    use(PatchSource(rows=recent_rows(), hist=hist))
    body = client.get("/api/patches/22202").json()
    assert body["available"] is True and body["mode"] == "latest"
    (first, second) = body["patches"]
    assert first["title"] == "Abrams rework" and [h["name"] for h in first["yours"]] == ["Abrams"]
    assert first["after"]["after"]["games"] == 8 and first["after"]["after"]["wins"] == 6
    assert first["after"]["before"]["wins"] == 2 and first["after"]["enough"] is True
    assert [m["title"] for m in body["markers"]] == ["Abrams rework", "Old news"]  # 200 days ago is still inside the marker window


def test_the_feed_is_asked_for_once_per_half_hour(client):
    src = use(PatchSource(rows=recent_rows(), hist=play(1, 8, 6, 1)))
    client.get("/api/patches/22202")
    client.get("/api/patches/22202")
    assert src.patch_calls == 1


def test_a_failing_feed_is_reported_and_not_retried_on_every_page_load(client):
    from deadlock_sdk import DeadlockError

    src = use(PatchSource(error=DeadlockError("down", code="UNAVAILABLE", status=503)))
    assert client.get("/api/patches/22202").json() == {"available": False, "reason": "feed_unavailable"}
    client.get("/api/patches/22202")
    assert src.patch_calls == 1


def test_a_source_that_cannot_list_patches_is_reported_not_crashed(client):
    use(FakeSource())
    assert client.get("/api/patches/22202").json()["available"] is False


def test_a_junk_feed_gives_an_empty_list_not_an_error(client):
    use(PatchSource(rows=[None, 5, "x", {"title": 3}], hist=play(1, 8, 6, 1)))
    body = client.get("/api/patches/22202").json()
    assert body["available"] is True and body["patches"] == [] and body["markers"] == []


def test_patches_after_your_last_visit_are_marked_new(client):
    from app import deps

    now = int(time.time())
    use(PatchSource(rows=recent_rows(), hist=play(1, 8, 6, 1)))
    deps.get_store().owner_set("local", "last_open:22202", now - 5 * 86400)
    body = client.get("/api/patches/22202").json()
    assert body["mode"] == "since_visit" and [p["title"] for p in body["patches"]] == ["Abrams rework"] and body["patches"][0]["new"]


def test_saved_games_count_towards_the_numbers_after_a_patch(client):
    from app import deps

    now = int(time.time())
    saved = [match(1, True, now - 2 * 86400 + i * 60, 900 + i) for i in range(5)]  # not in the API's list any more
    deps.get_store().save_games(22202, saved)
    use(PatchSource(rows=recent_rows(), hist=play(1, 3, 3, 1)))
    first = client.get("/api/patches/22202").json()["patches"][0]
    assert first["after"]["after"]["games"] == 8


def test_on_the_public_site_you_only_get_your_own_history_and_visit_time(client, monkeypatch):
    from app import deps

    monkeypatch.setenv("LODESTAR_MODE", "public")
    now = int(time.time())
    deps.get_store().save_games(22202, [match(1, True, now - 2 * 86400 + i, 900 + i) for i in range(5)])
    deps.get_store().owner_set("steam:22202", "last_open:22202", now - 5 * 86400)
    use(PatchSource(rows=recent_rows(), hist=play(1, 3, 3, 1)))
    app.dependency_overrides[current_owner] = lambda: "steam:777"  # someone else looking at 22202
    other = client.get("/api/patches/22202").json()
    assert other["mode"] == "latest" and other["since"] is None and other["patches"][0]["after"]["after"]["games"] == 3
    app.dependency_overrides[current_owner] = lambda: "steam:22202"
    mine = client.get("/api/patches/22202").json()
    assert mine["mode"] == "since_visit" and mine["patches"][0]["after"]["after"]["games"] == 8


def test_ids_are_bounded(client):
    use(PatchSource(rows=[]))
    assert client.get("/api/patches/0").status_code == 422
    assert client.get("/api/patches/4294967296").status_code == 422
