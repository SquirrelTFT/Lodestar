import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import deps, main
from app.main import app, get_source
from tests.fixtures import FakeSource, game, history

ME = 22202
PLAYER = "[U:1:22202]"


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def later(k, **over):
    return game(-(k + 1), **over)


def analyse(client, **params):
    return client.get("/api/analyze", params={"player": PLAYER, **params})


def test_an_analysis_saves_the_games_and_reports_what_is_saved(client):
    use(FakeSource())
    body = analyse(client).json()
    tracking = body["tracking"]
    assert tracking["saved_games"] == 40 and tracking["analyses"] == 1
    assert tracking["focus"] is None and tracking["past"] == []
    assert len(main.get_store().load_games(ME)) == 40


def test_saved_history_grows_past_what_the_api_returns_now(client):
    use(FakeSource(hist=history(25, 15)))
    analyse(client)
    older = [game(100 + i) for i in range(10)]  # the API no longer lists these but they were saved before
    main.get_store().save_games(ME, older)
    use(FakeSource(hist=history(25, 15)))
    assert analyse(client).json()["tracking"]["saved_games"] == 50


def test_a_repeat_analysis_with_no_new_games_adds_no_snapshot(client):
    use(FakeSource())
    analyse(client)
    assert analyse(client).json()["tracking"]["analyses"] == 1
    use(FakeSource(hist=history() + [later(0)]))
    assert analyse(client).json()["tracking"]["analyses"] == 2


def test_only_comparisons_with_your_own_rank_are_snapshotted(client):
    use(FakeSource())
    assert analyse(client, compare="next").json()["tracking"]["analyses"] == 0
    assert analyse(client, tier=5).json()["tracking"]["analyses"] == 0
    assert analyse(client).json()["tracking"]["analyses"] == 1


def test_games_are_kept_even_when_the_analysis_itself_fails(client):
    use(FakeSource(hist=history(3, 0)))
    assert analyse(client).status_code == 422  # not enough games to analyse
    assert len(main.get_store().load_games(ME)) == 3


def test_a_broken_database_does_not_break_the_analysis(client):
    class Broken:
        def __getattr__(self, name):
            def fail(*a, **k):
                raise sqlite3.OperationalError("disk I/O error")
            return fail

    deps._store = Broken()
    use(FakeSource())
    r = analyse(client)
    assert r.status_code == 200 and r.json()["tracking"] is None


def test_setting_a_goal_needs_an_analysis_first(client):
    r = client.post("/api/focus", json={"account_id": ME, "metric": "deaths"})
    assert r.status_code == 422 and "Analyse" in r.json()["detail"]


def test_a_goal_can_be_set_and_is_measured_after_more_games(client):
    use(FakeSource())
    analyse(client)
    r = client.post("/api/focus", json={"account_id": ME, "metric": "deaths", "target_games": 3})
    assert r.status_code == 200, r.text
    focus = r.json()["tracking"]["focus"]
    assert focus["verdict"] == "waiting" and focus["target_games"] == 3 and focus["baseline_fmt"] == "9.0"
    assert focus["expected_fmt"] is not None  # the typical value comes from the last analysis

    use(FakeSource(hist=history() + [later(k, player_deaths=5) for k in range(3)]))
    focus = analyse(client).json()["tracking"]["focus"]
    assert focus["done"] and focus["verdict"] == "improved" and focus["current_fmt"] == "5.0"


def test_bad_goal_requests_are_rejected_with_a_reason(client):
    use(FakeSource())
    analyse(client)
    post = lambda **kw: client.post("/api/focus", json={"account_id": ME, "metric": "deaths", **kw})  # noqa: E731
    assert client.post("/api/focus", json={"account_id": ME, "metric": "accuracy"}).status_code == 422
    assert client.post("/api/focus", json={"account_id": ME, "metric": "nope"}).status_code == 422
    assert post(target_games=1).status_code == 422
    assert post(target_games=99).status_code == 422
    assert post(min_minutes=50, max_minutes=40).status_code == 422
    assert client.post("/api/focus", json={"account_id": -1, "metric": "deaths"}).status_code == 422
    assert client.post("/api/focus", json={"metric": "deaths"}).status_code == 422
    assert main.get_store().get_focus(ME) is None  # nothing was saved by any of them


def test_not_enough_games_to_start_a_goal_is_explained(client):
    use(FakeSource(hist=history(6, 0)))
    analyse(client)  # 6 games is enough to save but not enough to analyse (needs 5 usable: it works)
    r = client.post("/api/focus", json={"account_id": ME, "metric": "deaths"})
    assert r.status_code == 422 and "at least" in r.json()["detail"]


def test_a_new_goal_replaces_the_old_one_and_the_old_one_is_logged(client):
    use(FakeSource())
    analyse(client)
    client.post("/api/focus", json={"account_id": ME, "metric": "deaths"})
    tracking = client.post("/api/focus", json={"account_id": ME, "metric": "last_hits"}).json()["tracking"]
    assert tracking["focus"]["metric"] == "last_hits"
    assert [p["label"] for p in tracking["past"]] == ["Deaths"] and tracking["past"][0]["status"] == "dropped"


def test_ending_a_goal_logs_how_it_went(client):
    use(FakeSource())
    analyse(client)
    client.post("/api/focus", json={"account_id": ME, "metric": "deaths", "target_games": 3})
    use(FakeSource(hist=history() + [later(k, player_deaths=5) for k in range(3)]))
    analyse(client)
    tracking = client.delete(f"/api/focus/{ME}").json()["tracking"]
    assert tracking["focus"] is None
    past = tracking["past"][0]
    assert past["status"] == "improved" and past["final_fmt"] == "5.0" and past["baseline_fmt"] == "9.0"
    assert client.delete(f"/api/focus/{ME}").status_code == 404


def test_tracking_can_be_read_without_the_network(client):
    use(FakeSource())
    analyse(client)
    app.dependency_overrides.clear()  # no data source at all: this endpoint must not need one
    body = client.get(f"/api/tracking/{ME}").json()["tracking"]
    assert body["saved_games"] == 40
    assert client.get("/api/tracking/999").json()["tracking"]["saved_games"] == 0


def test_players_keep_separate_goals(client):
    use(FakeSource())
    analyse(client)
    client.post("/api/focus", json={"account_id": ME, "metric": "deaths"})
    assert client.get("/api/tracking/12345").json()["tracking"]["focus"] is None


def test_the_analysis_includes_insights_from_saved_history(client):
    use(FakeSource())
    insights = analyse(client).json()["insights"]
    assert insights["enough"] is True and insights["games"] == 40
    assert {"win_conditions", "tilt", "sitting", "notes"} <= set(insights)


def test_insights_still_work_when_the_database_is_down(client):
    class Broken:
        def __getattr__(self, name):
            def fail(*a, **k):
                raise sqlite3.OperationalError("disk I/O error")
            return fail

    deps._store = Broken()
    use(FakeSource())
    body = analyse(client).json()
    assert body["tracking"] is None and body["insights"]["enough"] is True  # computed from this analysis's own games


def test_the_time_zone_is_checked_and_passed_through(client):
    use(FakeSource())
    assert analyse(client, tz=-300).status_code == 200
    assert analyse(client, tz=2000).status_code == 422
