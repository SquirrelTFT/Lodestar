"""Practice plan: the pure rules (app/practice.py) and the routes (app/routes/practice.py)."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import coach, deps, main, practice, reportcard
from app.main import app, get_source
from tests.fixtures import HERO_NAMES, NOW, FakeSource, baseline_rows, game, history, player_hero_stats

ME = 22202
PLAYER = "[U:1:22202]"
OTHER = 22203


# --------------------------------------------------------------------------- helpers


def row(key, delta, grade, *, note=None, you=9.0, expected=6.0, lower=True, kind="count", label=None):
    return {
        "key": key, "label": label or key.title(), "kind": kind, "lower_is_better": lower, "grade": grade, "note": note,
        "evidence": "strong", "delta_pct": delta, "you": you, "expected": expected, "tip": "Practise it.",
    }


def inputs_of(*rows, **over):
    base = {"saved_at": NOW, "bracket": "Oracle", "compare": "current", "window": {"min_minutes": 25, "max_minutes": 45},
            "games_used": 40, "weakest_key": None, "weakest_label": None, "rows": list(rows)}
    base.update(over)
    return base


def stat_of(**over):
    """A suggested stat for deaths with a target of 6.1."""
    base = {"key": "deaths", "label": "Deaths", "kind": "count", "lower_is_better": True, "grade": "F", "target": 6.1, "you": 9.4}
    base.update(over)
    return base


def played(k, deaths=6, **over):
    """A game that starts after the baseline fixtures (k = 0 is the first one after)."""
    return game(-(k + 1), player_deaths=deaths, **over)


def plan_on(stat=None, games=None, **over):
    plan = practice.start_plan(stat or stat_of(), games if games is not None else history(), inputs_of(), now=NOW)
    plan.update(over)
    return plan


def run(deaths, plan=None, extra=()):
    games = history() + [played(k, d) for k, d in enumerate(deaths)] + list(extra)
    return practice.progress(plan or plan_on(), games)


def real_report():
    report = coach.build_report(
        history=history(), hero_stats=player_hero_stats(), baseline_rows=baseline_rows(), hero_names=HERO_NAMES,
        bracket_label="Oracle",
    )
    report["user_card"] = reportcard.build_user_card(report)
    report["compare"] = {"mode": "current", "bracket": "Oracle"}
    report["player"] = {"account_id": ME}
    return report


# --------------------------------------------------------------------------- reading the report


def test_the_plan_inputs_come_from_the_same_lines_the_card_grades():
    report = real_report()
    inputs = practice.inputs_from_report(report, now=NOW)
    by_key = {r["key"]: r for r in inputs["rows"]}
    card = {g["key"]: g for g in report["user_card"]["grades"]}
    assert "accuracy" not in by_key  # a lifetime average has no per-game values
    for key, r in by_key.items():
        assert r["grade"] == card[key]["grade"] and r["delta_pct"] == card[key]["delta_pct"]
    assert by_key["deaths"]["you"] == pytest.approx(8.975) and by_key["deaths"]["expected"] == pytest.approx(6.0)
    assert inputs["bracket"] == "Oracle" and inputs["window"] == {"min_minutes": 25, "max_minutes": 45}


@pytest.mark.parametrize("report", [{}, {"user_card": None}, {"user_card": {"grades": "x"}, "metrics": 3}, {"metrics": [None]}])
def test_a_report_with_nothing_usable_gives_no_inputs(report):
    assert practice.inputs_from_report(report, now=NOW) is None


def test_the_weakest_stat_that_cannot_be_counted_per_game_is_named_and_skipped():
    inputs = inputs_of(row("kills", -0.3, "F", you=4.9, expected=7.0, lower=False), row("deaths", -0.1, "D"),
                       weakest_key="accuracy", weakest_label="Shot accuracy")
    s = practice.suggest(inputs)
    assert s["state"] == "weak" and s["stat"]["key"] == "kills"
    assert s["skipped"] == {"key": "accuracy", "label": "Shot accuracy"}


# --------------------------------------------------------------------------- choosing the stat


def test_the_biggest_clear_gap_below_typical_is_the_weak_spot():
    s = practice.suggest(inputs_of(row("deaths", -0.2, "F"), row("last_hits", -0.1, "D", you=135.0, expected=150.0, lower=False)))
    assert s["state"] == "weak" and s["stat"]["key"] == "deaths"
    assert s["stat"]["grade"] == "F" and s["stat"]["direction"] == "at or under"
    assert "Deaths (F)" in s["message"] and "9.0 a game" in s["message"] and "Oracle average 6.0" in s["message"]


def test_a_gap_too_small_to_tell_from_luck_is_never_picked_as_weak():
    s = practice.suggest(inputs_of(row("deaths", -0.45, "C", note="no_clear_gap"), row("denies", -0.1, "D", you=10.5, expected=12.0, lower=False)))
    assert s["state"] == "weak" and s["stat"]["key"] == "denies"


def test_nothing_weak_offers_the_stat_furthest_under_typical_only_as_optional():
    s = practice.suggest(inputs_of(row("deaths", -0.05, "C"), row("kills", 0.2, "A", you=8.4, expected=7.0, lower=False)))
    assert s["state"] == "minor" and s["stat"]["key"] == "deaths" and "could explain it" in s["message"]


def test_nothing_under_typical_means_no_plan():
    s = practice.suggest(inputs_of(row("deaths", 0.0, "C"), row("kills", 0.2, "A", lower=False)))
    assert s["state"] == "none" and s["stat"] is None and "no weak spot" in s["message"]


@pytest.mark.parametrize("inputs", [None, {}, {"rows": []}])
def test_without_an_analysis_the_plan_asks_for_one(inputs):
    s = practice.suggest(inputs)
    assert s["state"] == "unavailable" and s["stat"] is None and "Analyse" in s["message"]


def test_the_target_is_the_typical_value_rounded_the_way_the_card_shows_it():
    s = practice.suggest(inputs_of(row("deaths", -0.3, "F", you=9.4, expected=6.13)))["stat"]
    assert s["target"] == 6.1 and s["target_fmt"] == "6.1" and s["you_fmt"] == "9.4"
    souls = practice.suggest(inputs_of(row("net_worth", -0.3, "F", you=21400.0, expected=31234.6, lower=False, kind="souls")))["stat"]
    assert souls["target"] == 31235.0 and souls["target_fmt"] == "31,235" and souls["you_fmt"] == "21,400"


def test_a_target_that_rounds_to_zero_is_not_offered():
    s = practice.suggest(inputs_of(row("deaths", -0.9, "F", you=2.0, expected=0.04)))
    assert s["stat"] is None


# --------------------------------------------------------------------------- starting and counting


def test_a_plan_starts_after_the_newest_saved_game():
    plan = plan_on()
    assert plan["since_start_time"] == max(g["start_time"] for g in history())
    assert plan["target_games"] == 10 and plan["target"] == 6.1 and plan["start_value"] == 9.4 and plan["metric"] == "deaths"


def test_a_plan_cannot_start_without_saved_games():
    with pytest.raises(ValueError):
        practice.start_plan(stat_of(), [], inputs_of(), now=NOW)


def test_games_from_before_the_plan_do_not_count():
    assert run([])["games_done"] == 0 and run([])["verdict"] == "waiting"
    assert run([6, 6])["games_done"] == 2


def test_a_game_that_started_exactly_when_the_plan_did_does_not_count():
    plan = plan_on()
    same = game(0, start_time=plan["since_start_time"], match_id=555555)
    assert practice.progress(plan, history() + [same])["games_done"] == 0


def test_the_same_match_is_never_counted_twice():
    twice = [played(0, 5), played(0, 5)]
    assert practice.progress(plan_on(), history() + twice)["games_done"] == 1


def test_only_the_first_ten_games_count_and_the_rest_are_reported():
    r = run([6] * 12)
    assert r["games_done"] == 10 and r["extra_games"] == 2 and r["done"]


def test_games_are_counted_oldest_first_whatever_order_they_arrive_in():
    games = history() + [played(k, k) for k in (4, 0, 2, 1, 3)]
    r = practice.progress(plan_on(), games)
    assert [s["value"] for s in r["series"]] == [0, 1, 2, 3, 4]


def test_games_the_analysis_would_not_use_do_not_count():
    junk = [played(0, 0, game_mode=2), played(1, 0, match_mode=3), played(2, 0, match_duration_s=600), played(3, 0, abandoned_time_s=300)]
    r = practice.progress(plan_on(), history() + junk)
    assert r["games_done"] == 0


# --------------------------------------------------------------------------- the verdict


def test_exactly_on_the_target_is_met_when_lower_is_better():
    r = run([6] * 10, plan_on(stat_of(target=6.0)))
    assert r["verdict"] == "met" and r["gap"] == 0 and r["met_count"] == 10
    assert "landed exactly on the target" in r["sentence"]


def test_one_death_over_the_target_in_total_is_not_met():
    r = run([6] * 9 + [7], plan_on(stat_of(target=6.0)))
    assert r["verdict"] == "not_met" and r["average"] == 6.1 and r["gap"] == pytest.approx(0.1)


def test_the_sentence_gives_the_count_the_average_and_the_gap():
    r = run([5] * 7 + [9, 10, 10])
    assert r["sentence"] == "7 of 10 games were at or under 6.1; the 10-game average was 6.4, so this plan is not met; the gap was 0.3."


def test_a_met_plan_reports_its_margin():
    r = run([4] * 10)
    assert r["verdict"] == "met" and r["gap"] == pytest.approx(-2.1)
    assert r["sentence"] == "10 of 10 games were at or under 6.1; the 10-game average was 4.0, so this plan is met; the margin was 2.1."


def test_games_over_the_target_can_still_leave_an_average_that_meets_it():
    r = run([0, 0, 0, 0, 0, 12, 12, 12, 12, 6])  # average 5.8
    assert r["verdict"] == "met" and r["met_count"] == 6


def test_higher_is_better_stats_need_the_average_at_or_over_the_target():
    stat = stat_of(key="last_hits", label="Last hits", lower_is_better=False, target=150.0, grade="D", you=130.0)
    plan = plan_on(stat)
    at = practice.progress(plan, history() + [played(k, 6, last_hits=150) for k in range(10)])
    under = practice.progress(plan, history() + [played(k, 6, last_hits=150 if k else 149) for k in range(10)])
    assert at["verdict"] == "met" and at["direction"] == "at or over" and at["gap"] == 0
    assert under["verdict"] == "not_met" and under["average"] == 149.9 and under["gap"] == pytest.approx(0.1)
    assert "at or over 150.0" in under["sentence"]


def test_souls_are_compared_the_way_they_are_shown_in_whole_numbers():
    stat = stat_of(key="net_worth", label="Final souls", kind="souls", lower_is_better=False, target=31000.0, you=21000.0)
    games = history() + [played(k, 6, net_worth=31001 if k == 0 else 31000) for k in range(10)]
    # average 31000.1 shows as 31,000 and meets a target of 31,000
    r = practice.progress(plan_on(stat), games)
    assert r["average_fmt"] == "31,000" and r["verdict"] == "met" and r["target_fmt"] == "31,000"


def test_fewer_than_ten_games_has_no_verdict_yet():
    r = run([5, 6, 7])
    assert not r["done"] and r["verdict"] == "collecting" and r["games_done"] == 3
    assert r["sentence"].startswith("3 of 10 games in. 2 were at or under 6.1; the average so far is 6.0.")


def test_each_game_is_marked_met_or_missed_with_a_running_average():
    r = run([4, 8, 6])
    assert [s["met"] for s in r["series"]] == [True, False, True]
    assert [s["running"] for s in r["series"]] == [4.0, 6.0, 6.0]


def test_the_pace_says_when_the_target_is_out_of_reach():
    r = run([12, 12, 12])  # 36 already; even ten games with the rest at zero average 3.6... within reach
    assert r["pace"]["state"] == "open"
    r = run([20, 20, 20, 20])  # 80 over ten games is 8.0 at best
    assert r["pace"]["state"] == "out_of_reach" and "can no longer reach 6.1" in r["sentence"]


def test_the_pace_says_what_the_remaining_games_need():
    r = run([6, 6, 6, 6])  # 24 so far; 61 allowed in total, 37 left over six games
    assert r["pace"]["state"] == "open" and r["pace"]["needed_fmt"] == "6.2"
    assert "remaining 6 need to average at most 6.2 each" in r["sentence"]


def test_a_higher_is_better_target_can_be_secured_early():
    stat = stat_of(key="last_hits", label="Last hits", lower_is_better=False, target=100.0, you=90.0)
    plan = plan_on(stat)
    r = practice.progress(plan, history() + [played(k, 6, last_hits=1500) for k in range(2)])
    assert r["pace"]["state"] == "secured" and "already secured" in r["sentence"]


# --------------------------------------------------------------------------- stored state and history


def test_a_plan_with_no_counted_games_leaves_no_history():
    assert practice.history_entry(run([]), now=NOW) is None


def test_stopping_early_and_finishing_are_recorded_differently():
    early = practice.history_entry(run([5, 5]), now=NOW + 1)
    done = practice.history_entry(run([4] * 10), now=NOW + 2)
    assert early["status"] == "stopped early" and early["games_done"] == 2 and early["ended_at"] == NOW + 1
    assert done["status"] == "met" and done["average_fmt"] == "4.0"


def test_the_history_keeps_only_the_newest_ten():
    state = {"active": None, "history": []}
    for i in range(14):
        state = practice.with_archived(state, run([4, 5]), now=NOW + i)
    assert len(state["history"]) == practice.MAX_HISTORY and state["history"][0]["ended_at"] == NOW + 13
    assert state["active"] is None


@pytest.mark.parametrize(
    "raw",
    [None, "x", 3, [], {"active": "x"}, {"active": {"metric": "nope"}}, {"active": {"metric": "deaths", "target": "6"}},
     {"active": {"metric": "deaths", "target": 6.0, "since_start_time": 1, "target_games": 9999, "window": {}}},
     {"active": None, "history": "text"}],
)
def test_a_damaged_stored_value_means_no_plan_rather_than_an_error(raw):
    state = practice.normalise_state(raw)
    assert state["active"] is None and isinstance(state["history"], list)


def test_a_good_stored_plan_survives_a_round_trip():
    state = practice.normalise_state({"active": plan_on(), "history": [{"label": "Deaths"}, "junk"]})
    assert state["active"]["metric"] == "deaths" and state["history"] == [{"label": "Deaths"}]


def test_the_goal_overlap_is_only_reported_for_the_same_stat():
    assert practice.overlap_with_goal("deaths", {"metric": "deaths"}) == {"metric": "deaths", "label": "Deaths"}
    assert practice.overlap_with_goal("deaths", {"metric": "kills"}) is None
    assert practice.overlap_with_goal("deaths", None) is None


# --------------------------------------------------------------------------- routes


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source=None, owner=None):
    app.dependency_overrides[get_source] = lambda: source or FakeSource()
    if owner is not None:
        app.dependency_overrides[deps.current_owner] = lambda: owner
    return source


def analyse(client, extra=0, deaths=6, **params):
    use_hist = history() + [played(k, deaths) for k in range(extra)]
    app.dependency_overrides[get_source] = lambda: FakeSource(hist=use_hist)
    return client.get("/api/analyze", params={"player": PLAYER, **params})


def start(client, **body):
    return client.post("/api/plan", json={"account_id": ME, **body})


def test_before_any_analysis_there_is_nothing_to_plan_from(client):
    use()
    body = client.get(f"/api/plan/{ME}").json()
    assert body["plan"] is None and body["suggestion"]["state"] == "unavailable" and body["analysed_at"] is None
    r = start(client)
    assert r.status_code == 422 and "Analyse" in r.json()["detail"]


def test_an_analysis_stores_what_a_plan_needs_and_the_page_can_read_it(client):
    assert analyse(client).status_code == 200
    body = client.get(f"/api/plan/{ME}").json()
    s = body["suggestion"]
    assert s["state"] == "weak" and s["stat"]["key"] == "deaths" and s["stat"]["target_fmt"] == "6.0"
    assert body["saved_games"] == 40 and body["compare"] == {"bracket": "Oracle", "mode": "current"}


def test_the_plan_is_the_stat_the_report_card_calls_weakest(client):
    card = analyse(client).json()["user_card"]
    suggestion = client.get(f"/api/plan/{ME}").json()["suggestion"]["stat"]
    assert suggestion["key"] == card["weakest"]["key"] and suggestion["grade"] == card["weakest"]["grade"]
    assert suggestion["you_fmt"] == card["weakest"]["you_fmt"]


def test_starting_a_plan_then_playing_games_counts_them_and_gives_a_verdict(client):
    analyse(client)
    r = start(client, metric="deaths")
    assert r.status_code == 200 and r.json()["plan"]["verdict"] == "waiting" and r.json()["suggestion"] is None
    analyse(client, extra=4)
    plan = client.get(f"/api/plan/{ME}").json()["plan"]
    assert plan["games_done"] == 4 and plan["verdict"] == "collecting" and plan["met_count"] == 4
    analyse(client, extra=10, deaths=7)
    body = client.get(f"/api/plan/{ME}").json()
    assert body["plan"]["done"] and body["plan"]["verdict"] == "not_met" and body["plan"]["gap"] == pytest.approx(1.0)
    assert body["suggestion"]["state"] == "weak"  # a finished plan sits there, and the next one is offered beside it


def test_a_running_plan_needs_an_explicit_replace(client):
    analyse(client)
    start(client)
    analyse(client, extra=3)
    again = start(client)
    assert again.status_code == 409 and "already have a plan on Deaths" in again.json()["detail"]
    swapped = start(client, replace=True)
    assert swapped.status_code == 200 and swapped.json()["plan"]["games_done"] == 0
    history_ = swapped.json()["history"]
    assert len(history_) == 1 and history_[0]["status"] == "stopped early" and history_[0]["games_done"] == 3


def test_a_finished_plan_is_filed_when_the_next_one_starts_without_a_replace_flag(client):
    analyse(client)
    start(client)
    analyse(client, extra=10, deaths=4)
    r = start(client)
    assert r.status_code == 200
    assert r.json()["history"][0]["status"] == "met" and r.json()["plan"]["games_done"] == 0


def test_dropping_a_plan_files_it_and_a_second_drop_is_a_404(client):
    analyse(client)
    start(client)
    analyse(client, extra=2)
    r = client.delete(f"/api/plan/{ME}")
    assert r.status_code == 200 and r.json()["plan"] is None and r.json()["history"][0]["games_done"] == 2
    assert client.delete(f"/api/plan/{ME}").status_code == 404


def test_dropping_a_plan_with_no_games_leaves_no_history(client):
    analyse(client)
    start(client)
    r = client.delete(f"/api/plan/{ME}")
    assert r.json()["history"] == []


def test_the_page_cannot_ask_for_a_target_of_its_own(client):
    analyse(client)
    assert start(client, target=1.0).status_code == 422
    assert start(client, stat="kills").status_code == 422
    plan = start(client, metric="deaths").json()["plan"]
    assert plan["target"] == 6.0  # the server's number, from the report


def test_a_page_showing_an_old_report_is_told_to_reload(client):
    analyse(client)
    r = start(client, metric="kills")
    assert r.status_code == 409 and "Reload" in r.json()["detail"]


@pytest.mark.parametrize("bad", [0, -3, 4_294_967_296])
def test_account_ids_are_bounded(client, bad):
    use()
    assert client.get(f"/api/plan/{bad}").status_code == 422
    assert client.delete(f"/api/plan/{bad}").status_code == 422
    assert client.post("/api/plan", json={"account_id": bad}).status_code == 422


def _typical_history():
    return [game(i, player_deaths=6, player_kills=7, player_assists=10, last_hits=150, denies=12, net_worth=31000) for i in range(40)]


def test_nothing_to_work_on_gives_a_plain_refusal(client):
    use(FakeSource(hist=_typical_history(), hero_stats=player_hero_stats(accuracy=0.45)))
    assert client.get("/api/analyze", params={"player": PLAYER}).status_code == 200
    body = client.get(f"/api/plan/{ME}").json()
    assert body["suggestion"]["state"] == "none" and body["suggestion"]["stat"] is None
    r = start(client)
    assert r.status_code == 409 and "no weak spot" in r.json()["detail"]


def test_an_existing_focus_goal_on_the_same_stat_is_mentioned(client):
    analyse(client)
    assert client.post("/api/focus", json={"account_id": ME, "metric": "deaths"}).status_code == 200
    body = client.get(f"/api/plan/{ME}").json()
    assert body["goal_overlap"] == {"metric": "deaths", "label": "Deaths"}
    client.post("/api/focus", json={"account_id": ME, "metric": "kills"})
    assert client.get(f"/api/plan/{ME}").json()["goal_overlap"] is None


def test_the_focus_goal_is_not_touched_by_a_plan(client):
    analyse(client)
    client.post("/api/focus", json={"account_id": ME, "metric": "deaths"})
    start(client)
    assert main.get_store().get_focus(ME)["metric"] == "deaths"


def test_a_damaged_database_value_does_not_break_the_plan_route(client):
    analyse(client)
    main.get_store().owner_set("local", practice.PLAN_KEY.format(account_id=ME), {"active": {"metric": "nope"}, "history": 5})
    body = client.get(f"/api/plan/{ME}").json()
    assert body["plan"] is None and body["suggestion"]["stat"]["key"] == "deaths"


def test_a_database_failure_is_a_503_not_a_crash(client):
    analyse(client)

    class Broken:
        def __getattr__(self, name):
            def fail(*a, **k):
                raise sqlite3.OperationalError("disk I/O error")
            return fail

    deps._store = Broken()
    assert client.get(f"/api/plan/{ME}").status_code == 503
    assert start(client).status_code == 503
    assert client.delete(f"/api/plan/{ME}").status_code == 503


def test_an_analysis_still_works_when_the_plan_inputs_cannot_be_saved(client, monkeypatch):
    real = main.get_store().cache_put

    def fail(kind, *a, **k):
        if kind == practice.INPUTS_KIND:
            raise sqlite3.OperationalError("full")
        return real(kind, *a, **k)

    monkeypatch.setattr(main.get_store(), "cache_put", fail)
    assert analyse(client).status_code == 200


# --------------------------------------------------------------------------- whose plan it is


def test_plans_belong_to_the_person_who_made_them(client, monkeypatch):
    analyse(client)
    use(owner="alice")
    app.dependency_overrides[get_source] = lambda: FakeSource()
    assert start(client).status_code == 200
    app.dependency_overrides[deps.current_owner] = lambda: "bob"
    assert client.get(f"/api/plan/{ME}").json()["plan"] is None
    assert start(client).status_code == 200  # bob has no plan of his own, so no replace is needed
    app.dependency_overrides[deps.current_owner] = lambda: "alice"
    assert client.delete(f"/api/plan/{ME}").status_code == 200
    app.dependency_overrides[deps.current_owner] = lambda: "bob"
    assert client.get(f"/api/plan/{ME}").json()["plan"]["metric"] == "deaths"


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")


def test_in_public_mode_you_can_plan_only_for_the_account_you_signed_in_with(client, public):
    analyse(client)
    for owner in (f"steam:{OTHER}", "anon:abc123", "local"):
        app.dependency_overrides[deps.current_owner] = lambda owner=owner: owner
        read = client.get(f"/api/plan/{ME}")
        assert read.status_code == 200 and read.json()["restricted"] and read.json()["suggestion"] is None and read.json()["plan"] is None
        assert start(client).status_code == 403
        assert client.delete(f"/api/plan/{ME}").status_code == 403
    assert main.get_store().owner_get(f"steam:{OTHER}", practice.PLAN_KEY.format(account_id=ME)) is None


def test_in_public_mode_your_own_account_works_and_stays_yours(client, public):
    # History is only kept for the account you signed in with, so the analysis has to be made as that person.
    app.dependency_overrides[deps.current_owner] = lambda: f"steam:{ME}"
    analyse(client)
    assert client.get(f"/api/plan/{ME}").json()["suggestion"]["stat"]["key"] == "deaths"
    assert start(client).status_code == 200
    app.dependency_overrides[deps.current_owner] = lambda: f"steam:{OTHER}"
    assert client.get(f"/api/plan/{ME}").json()["plan"] is None
    app.dependency_overrides[deps.current_owner] = lambda: f"steam:{ME}"
    assert client.get(f"/api/plan/{ME}").json()["plan"]["metric"] == "deaths"
    assert client.delete(f"/api/plan/{ME}").status_code == 200


def test_in_local_mode_any_analysed_account_may_be_planned_for(client):
    analyse(client)
    assert start(client).status_code == 200


# --------------------------------------------------------------------------- the page


def _static(name):
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_plan_script_fills_its_own_slot_and_never_builds_html_from_text():
    js = _static("features/plan.js")
    assert '$("#coach-plan")' in js and "innerHTML" not in js and 'register("plan"' in js
    assert "{ account_id: ui.account, metric: stat.key }" in js  # the only things the page sends


def test_the_plan_slot_and_stylesheet_are_linked_from_the_page(client):
    page = client.get("/").text
    assert 'id="coach-plan"' in page and "/static/features/plan.js" in page and "/static/features/plan.css" in page
