"""The since-you-last-opened recap: what it counts, what it refuses to invent, and who may write the visit time."""

import time

import pytest
from fastapi.testclient import TestClient

from app import deps, recap
from app.deps import current_owner
from app.main import app, get_source
from tests.fixtures import FakeSource

NAMES = {1: "Abrams", 2: "Haze", 3: "Dynamo"}
ICONS = {1: "https://assets.example/abrams.webp"}


def game(hero, win, start, i=0, duration=1800, **over):
    row = {
        "hero_id": hero, "match_id": 70_000 + start + i, "start_time": start, "match_duration_s": duration, "game_mode": 1, "match_mode": 4,
        "player_team": 0, "match_result": 0 if win else 1, "abandoned_time_s": None,
    }
    row.update(over)
    return row


NOW = 2_000_000


def test_no_earlier_visit_is_its_own_state_and_invents_nothing():
    out = recap.build_recap([game(1, True, 1_000)], None, NOW, NAMES)
    assert out == {"state": "first_visit"}


def test_no_new_games_since_the_last_visit_is_quiet():
    out = recap.build_recap([game(1, True, 1_000)], 500_000, NOW, NAMES)
    assert out["state"] == "quiet" and out["games"] == 0 and out["since"] == 500_000 and out["away_days"] == 17


def test_new_games_are_counted_with_wins_and_losses():
    games = [game(1, True, 600_000), game(1, False, 601_000), game(2, False, 602_000), game(1, True, 100_000)]
    out = recap.build_recap(games, 500_000, NOW, NAMES)
    assert (out["state"], out["games"], out["wins"], out["losses"]) == ("games", 3, 1, 2)
    assert out["win_rate"] == pytest.approx(0.3333, abs=1e-4)


def test_a_game_counts_when_it_ended_after_the_visit_even_if_it_started_before():
    straddling = game(1, True, 499_000, duration=2000)  # ended at 501_000
    assert recap.build_recap([straddling], 500_000, NOW)["games"] == 1
    assert recap.build_recap([game(1, True, 497_000, duration=1800)], 500_000, NOW)["state"] == "quiet"  # ended at 498_800


def test_games_that_do_not_count_are_left_out():
    junk = [game(1, True, 600_000 + i, i, game_mode=4) for i in range(3)] + [game(1, True, 700_000, abandoned_time_s=40)]
    assert recap.build_recap(junk, 500_000, NOW)["state"] == "quiet"


def test_the_best_hero_needs_two_games_and_a_winning_record():
    games = [game(1, True, 600_000), game(1, True, 601_000), game(1, False, 602_000), game(2, True, 603_000), game(2, True, 604_000), game(3, True, 605_000)]
    best = recap.build_recap(games, 500_000, NOW, NAMES, ICONS)["best_hero"]
    assert best["hero_id"] == 2 and best["games"] == 2 and best["wins"] == 2 and best["name"] == "Haze"


def test_no_best_hero_when_nobody_has_two_games_or_a_winning_record():
    one_each = [game(1, True, 600_000), game(2, True, 601_000)]
    assert recap.build_recap(one_each, 500_000, NOW)["best_hero"] is None
    losing = [game(1, False, 600_000), game(1, False, 601_000), game(1, True, 602_000)]
    assert recap.build_recap(losing, 500_000, NOW)["best_hero"] is None
    even = [game(1, True, 600_000), game(1, False, 601_000)]
    assert recap.build_recap(even, 500_000, NOW)["best_hero"] is None  # 50% is not "best"


def test_the_best_hero_icon_is_passed_through_and_unknown_names_get_a_fallback():
    games = [game(1, True, 600_000), game(1, True, 601_000)]
    assert recap.build_recap(games, 500_000, NOW, {}, ICONS)["best_hero"]["name"] == "Hero 1"
    assert recap.build_recap(games, 500_000, NOW, NAMES, ICONS)["best_hero"]["icon"] == ICONS[1]


# --- the routes ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source=None):
    app.dependency_overrides[get_source] = lambda: source or FakeSource()


def save(account=22202, n=4, ago_days=1, wins=3, hero=1):
    now = int(time.time())
    deps.get_store().save_games(account, [game(hero, i < wins, now - ago_days * 86400 + i * 60, i) for i in range(n)])


def test_a_first_visit_has_no_comparison_and_the_visit_is_not_recorded_by_looking(client):
    use()
    save()
    assert client.get("/api/recap/22202").json() == {"available": True, "state": "first_visit"}
    assert client.get("/api/recap/22202").json()["state"] == "first_visit"  # a GET never writes
    assert deps.get_store().owner_get("local", "last_open:22202") is None


def test_marking_it_seen_sets_the_baseline_for_next_time(client):
    use()
    save(ago_days=3)
    before = int(time.time())
    seen = client.post("/api/recap/seen", json={"account_id": 22202}).json()["seen"]
    assert before <= seen <= int(time.time())
    assert deps.get_store().owner_get("local", "last_open:22202") == seen
    assert client.get("/api/recap/22202").json()["state"] == "quiet"  # the games are older than the visit


def test_games_after_the_recorded_visit_show_up(client):
    use()
    deps.get_store().owner_set("local", "last_open:22202", int(time.time()) - 2 * 86400)
    save(ago_days=1, n=4, wins=3)
    body = client.get("/api/recap/22202").json()
    assert body["state"] == "games" and body["games"] == 4 and body["wins"] == 3 and body["best_hero"]["name"] == "Abrams"


def test_a_player_with_no_saved_games_is_still_a_valid_first_visit(client):
    use()
    assert client.get("/api/recap/22202").json() == {"available": True, "state": "first_visit"}


def test_the_visit_time_is_kept_per_player(client):
    use()
    client.post("/api/recap/seen", json={"account_id": 111})
    assert deps.get_store().owner_get("local", "last_open:111") is not None
    assert deps.get_store().owner_get("local", "last_open:222") is None


def test_visit_times_belong_to_the_owner_who_made_them(client):
    use()
    app.dependency_overrides[current_owner] = lambda: "anon:aaa"
    client.post("/api/recap/seen", json={"account_id": 22202})
    app.dependency_overrides[current_owner] = lambda: "anon:bbb"
    assert deps.get_store().owner_get("anon:bbb", "last_open:22202") is None
    assert deps.get_store().owner_get("anon:aaa", "last_open:22202") is not None


def test_only_the_newest_three_hundred_visit_times_are_kept(client):
    for account in range(1, recap.MAX_REMEMBERED + 6):
        assert client.post("/api/recap/seen", json={"account_id": account}).status_code == 200
    store = deps.get_store()
    assert store.owner_get("local", "last_open:1") is None
    assert store.owner_get("local", f"last_open:{recap.MAX_REMEMBERED + 5}") is not None
    assert len(store.owner_get("local", recap.INDEX_KEY)) == recap.MAX_REMEMBERED


def test_marking_the_same_player_again_does_not_grow_the_list(client):
    for _ in range(3):
        client.post("/api/recap/seen", json={"account_id": 22202})
    assert deps.get_store().owner_get("local", recap.INDEX_KEY) == [22202]


@pytest.mark.parametrize("body", [{}, {"account_id": 0}, {"account_id": -4}, {"account_id": 4294967296}, {"account_id": "x"}, {"account_id": 1.5}])
def test_seen_rejects_bad_ids(client, body):
    assert client.post("/api/recap/seen", json=body).status_code == 422


def test_a_broken_database_gives_a_plain_failure_not_a_crash(client):
    import sqlite3

    class Broken:
        def __getattr__(self, name):
            def fail(*a, **k):
                raise sqlite3.OperationalError("disk I/O error")
            return fail

    use()
    deps._store = Broken()
    assert client.post("/api/recap/seen", json={"account_id": 22202}).status_code == 503
    assert client.get("/api/recap/22202").json() == {"available": False, "reason": "no_history"}


# --- the public site -----------------------------------------------------------------------------------------------------


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")


def as_owner(owner):
    app.dependency_overrides[current_owner] = lambda: owner


def test_on_the_public_site_a_visitor_cannot_mark_someone_elses_account(client, public):
    use()
    as_owner("anon:visitor")
    assert client.post("/api/recap/seen", json={"account_id": 22202}).status_code == 403
    as_owner("steam:999")
    assert client.post("/api/recap/seen", json={"account_id": 22202}).status_code == 403
    assert deps.get_store().owner_get("steam:999", "last_open:22202") is None
    assert deps.get_store().owner_get("anon:visitor", "last_open:22202") is None


def test_on_the_public_site_you_can_mark_your_own_account(client, public):
    use()
    as_owner("steam:22202")
    assert client.post("/api/recap/seen", json={"account_id": 22202}).status_code == 200
    assert deps.get_store().owner_get("steam:22202", "last_open:22202") is not None


def test_on_the_public_site_the_recap_is_only_for_your_own_account(client, public):
    use()
    save()
    as_owner("anon:visitor")
    assert client.get("/api/recap/22202").json() == {"available": False, "reason": "own_account_only"}
    as_owner("steam:22202")
    assert client.get("/api/recap/22202").json()["available"] is True


def test_on_a_personal_computer_any_player_can_be_marked(client):
    use()
    assert client.post("/api/recap/seen", json={"account_id": 31337}).status_code == 200
