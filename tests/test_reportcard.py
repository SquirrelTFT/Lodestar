import types

import pytest
from fastapi.testclient import TestClient

from app import main
from app import reportcard as rc
from app.main import app, get_source
from tests.fixtures import FakeSource, NOW, game

PLAYER = "[U:1:22202]"


def metric(key, delta, evidence="strong", label=None, source="recent games"):
    return {"key": key, "label": label or key.title(), "delta_pct": delta, "evidence": evidence, "source": source, "you_fmt": "1", "expected_fmt": "2"}


# --------------------------------------------------------------------------- grades


@pytest.mark.parametrize(
    "delta, grade",
    [
        (0.40, "A"), (0.15, "A"), (0.1499, "B"), (0.08, "B"), (0.0799, "C"), (0.0, "C"),
        (-0.0799, "C"), (-0.08, "D"), (-0.1999, "D"), (-0.20, "F"), (-0.6, "F"),
    ],
)
def test_grade_boundaries(delta, grade):
    assert rc.grade_for(delta) == grade


def test_grades_agree_with_the_coachs_own_status_cutoffs():
    from app.coach import _status

    expected = {"major": {"F"}, "gap": {"D"}, "par": {"C"}, "strength": {"A", "B"}}
    for delta in (-0.5, -0.2, -0.19, -0.08, -0.07, 0.0, 0.07, 0.08, 0.14, 0.15, 0.3):
        assert rc.grade_for(delta) in expected[_status(delta)], delta


@pytest.mark.parametrize("points, letter", [(4, "A"), (3.5, "A"), (3.49, "B"), (2.5, "B"), (2.0, "C"), (1.5, "C"), (1.0, "D"), (0.5, "D"), (0.49, "F"), (0, "F")])
def test_overall_letter(points, letter):
    assert rc.letter_for(points) == letter


def card(*metrics, **overview):
    return rc.build_user_card({"metrics": list(metrics), "overview": overview})


def test_a_typical_player_gets_a_c_overall():
    c = card(metric("a", 0.0), metric("b", 0.02), metric("c", -0.03), metric("d", 0.01))
    assert c["overall"] == {"grade": "C", "points": 2.0, "graded": 4, "record_share": 0.0}  # no win record was given
    assert c["strongest"] is None and c["weakest"] is None  # nothing stands out, so nothing is claimed


def test_strongest_and_weakest_only_when_they_clear_the_cutoffs():
    c = card(metric("last_hits", 0.12, label="Last hits"), metric("deaths", -0.27, label="Deaths"), metric("kills", 0.01))
    assert c["strongest"]["key"] == "last_hits" and c["strongest"]["grade"] == "B"
    assert c["weakest"]["key"] == "deaths" and c["weakest"]["grade"] == "F"
    assert c["overall"]["points"] == 1.67 and c["overall"]["grade"] == "C"


def test_a_gap_that_could_be_luck_is_a_c_and_is_never_a_strength_or_weakness():
    c = card(metric("a", 0.3), metric("b", 0.3), metric("c", 0.3), metric("d", -0.25, evidence="weak"), metric("e", 0.2, evidence="weak"))
    d = next(r for r in c["grades"] if r["key"] == "d")
    assert (d["grade"], d["note"]) == ("C", "no_clear_gap")
    assert c["weakest"] is None  # the only bad number is within noise, so it is not held against them
    assert c["strongest"]["key"] != "e"
    assert c["overall"]["graded"] == 5 and c["overall"]["points"] == 3.2


def test_a_lifetime_average_with_few_games_gets_no_grade_and_is_not_counted():
    c = card(metric("a", 0.3), metric("b", 0.3), metric("c", 0.3), metric("acc", -0.5, evidence="weak", source="lifetime average"))
    row = c["grades"][-1]
    assert (row["grade"], row["note"]) == (None, "too_few_games")
    assert c["overall"] == {"grade": "A", "points": 4.0, "graded": 3, "record_share": 0.0}
    assert c["weakest"] is None


def test_real_gaps_have_no_note():
    c = card(metric("a", 0.3), metric("b", -0.3, evidence="moderate"), metric("c", 0.0))
    assert [r["note"] for r in c["grades"]] == [None, None, None]


def test_too_few_graded_skills_means_no_overall_grade():
    assert card(metric("a", 0.3), metric("b", 0.3))["overall"] is None
    assert card()["overall"] is None


def test_skills_without_a_gap_are_skipped():
    assert card(metric("a", None))["grades"] == []


def test_stats_are_passed_through():
    c = card(metric("a", 0), games=100, win_rate=0.5, expected_win_rate=0.49, kda=2.1, expected_kda=2.4)
    assert c["stats"] == {"games": 100, "win_rate": 0.5, "expected_win_rate": 0.49, "kda": 2.1, "expected_kda": 2.4}


# --------------------------------------------------------------------------- overlay payload


def played(n, results, start=NOW, gap=300, **over):
    """Games in one sitting: 35-minute games, `gap` seconds apart, starting at `start`."""
    return [
        game(n + k, start_time=start + k * (2100 + gap), match_result=0 if w else 1, **over)
        for k, w in enumerate(results)
    ]


def test_overlay_shows_the_latest_sitting():
    games = played(0, [True, False, True, True], start=NOW - 40 * 3600) + played(10, [True, True, False, True, True], start=NOW)
    now = NOW + 5 * 2400
    out = rc.build_overlay(games, now=now)
    s = out["session"]
    assert (s["games"], s["wins"], s["losses"]) == (5, 4, 1)
    assert s["results"] == [True, True, False, True, True]
    assert s["streak"] == {"win": True, "length": 2}
    assert s["started"] == NOW
    assert out["goal"] is None and out["updated"] == now


def test_overlay_averages_the_sitting_kda():
    games = played(0, [True, False], player_kills=10, player_deaths=2, player_assists=4)
    games[1].update(player_kills=0, player_deaths=6, player_assists=2)
    k = rc.build_overlay(games, now=NOW + 5000)["session"]["kda"]
    assert k == {"kills": 5.0, "deaths": 4.0, "assists": 3.0, "ratio": 2.0}


def test_overlay_has_no_session_once_the_last_game_is_old():
    games = played(0, [True, False, True])
    assert rc.build_overlay(games, now=NOW + 7 * 3600)["session"] is None
    assert rc.build_overlay(games, now=NOW + 2 * 3600)["session"] is not None
    assert rc.build_overlay([], now=NOW)["session"] is None


def test_a_long_break_starts_a_new_sitting():
    games = played(0, [True, True, True], start=NOW) + played(10, [False], start=NOW + 3 * 3600)
    s = rc.build_overlay(games, now=NOW + 3 * 3600 + 3000)["session"]
    assert (s["games"], s["wins"], s["losses"]) == (1, 0, 1)
    assert s["streak"] == {"win": False, "length": 1}


def test_overlay_ignores_games_that_are_not_matchmaking():
    games = played(0, [True, True]) + played(5, [False], start=NOW + 6000, game_mode=2)
    assert rc.build_overlay(games, now=NOW + 7000)["session"]["games"] == 2


def test_overlay_passes_through_only_the_goal_fields_it_needs():
    goal = {"label": "Deaths", "verdict": "collecting", "games_done": 2, "target_games": 5, "done": False, "baseline_fmt": "8.0",
            "current_fmt": "6.0", "change_pct": 0.25, "lower_is_better": True, "series": [1, 2, 3], "tip": "secret"}
    out = rc.build_overlay(played(0, [True]), now=NOW + 3000, goal=goal)["goal"]
    assert out["label"] == "Deaths" and out["change_pct"] == 0.25
    assert "series" not in out and "tip" not in out


# --------------------------------------------------------------------------- the endpoints


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


@pytest.fixture
def at_now(monkeypatch):
    clock = {"t": NOW + 3000}
    monkeypatch.setattr(main, "time", types.SimpleNamespace(time=lambda: clock["t"]))
    return clock


class CountingSource(FakeSource):
    calls = 0

    async def match_history(self, account_id):
        type(self).calls += 1
        return await super().match_history(account_id)


def test_analyze_includes_a_report_card(client):
    use(FakeSource())
    card = client.get("/api/analyze", params={"player": PLAYER}).json()["user_card"]
    assert card["overall"] and card["overall"]["grade"] in rc.GRADES
    assert {r["key"] for r in card["grades"]} >= {"deaths", "net_worth", "last_hits"}
    deaths = next(r for r in card["grades"] if r["key"] == "deaths")
    assert deaths["grade"] in ("D", "F")  # the fixture player dies far more than typical
    assert card["stats"]["games"] == 40


def test_overlay_endpoint_returns_the_sitting_and_saves_the_games(client, at_now):
    use(FakeSource(hist=played(0, [True, True, False])))
    body = client.get("/api/overlay", params={"player": PLAYER}).json()
    assert body["session"]["games"] == 3 and body["session"]["wins"] == 2
    assert len(main.get_store().load_games(22202)) == 3


def test_overlay_endpoint_is_cached_briefly(client, at_now):
    CountingSource.calls = 0
    use(CountingSource(hist=played(0, [True])))
    first = client.get("/api/overlay", params={"player": PLAYER}).json()
    at_now["t"] += main.OVERLAY_TTL_S - 1
    assert client.get("/api/overlay", params={"player": PLAYER}).json() == first
    assert CountingSource.calls == 1
    at_now["t"] += 2
    client.get("/api/overlay", params={"player": PLAYER})
    assert CountingSource.calls == 2


def test_overlay_cache_is_per_player_and_bounded(client, at_now):
    use(FakeSource(hist=played(0, [True])))
    for account in range(100, 100 + main._OVERLAY_CACHE_MAX + 10):
        at_now["t"] += 0.001
        assert client.get("/api/overlay", params={"player": str(account)}).status_code == 200
    assert len(main._overlay_cache) == main._OVERLAY_CACHE_MAX


def test_overlay_endpoint_reports_the_active_goal(client, at_now):
    before = [game(i, start_time=NOW - (40 - i) * 3600) for i in range(30)]
    use(FakeSource(hist=before))
    client.get("/api/analyze", params={"player": PLAYER})  # makes the starting point
    r = client.post("/api/focus", json={"account_id": 22202, "metric": "deaths", "target_games": 3})
    assert r.status_code == 200, r.json()
    main._overlay_cache.clear()
    use(FakeSource(hist=before + played(100, [True], start=NOW)))
    goal = client.get("/api/overlay", params={"player": PLAYER}).json()["goal"]
    assert goal["label"] == "Deaths" and goal["target_games"] == 3 and goal["lower_is_better"] is True


def test_starting_or_ending_a_goal_or_analysing_refreshes_the_overlay_at_once(client, at_now):
    before = [game(i, start_time=NOW - (40 - i) * 3600) for i in range(30)]
    use(FakeSource(hist=before))
    overlay = lambda: client.get("/api/overlay", params={"player": PLAYER}).json()  # noqa: E731
    assert overlay()["goal"] is None
    client.get("/api/analyze", params={"player": PLAYER})
    assert main._overlay_cache == {}
    overlay()
    assert client.post("/api/focus", json={"account_id": 22202, "metric": "deaths", "target_games": 3}).status_code == 200
    assert overlay()["goal"]["label"] == "Deaths"  # no waiting for the cache to expire
    assert client.delete("/api/focus/22202").status_code == 200
    assert overlay()["goal"] is None


def test_overlay_endpoint_rejects_a_bad_player(client):
    use(FakeSource())
    assert client.get("/api/overlay", params={"player": "!!"}).status_code == 400
    assert client.get("/api/overlay").status_code == 422


def test_overlay_endpoint_passes_api_errors_on(client, at_now):
    from deadlock_sdk import DeadlockError

    use(FakeSource(history_error=DeadlockError("private", code="FORBIDDEN", status=403)))
    r = client.get("/api/overlay", params={"player": PLAYER})
    assert r.status_code == 403 and "private" in r.json()["detail"]


def test_overlay_page_is_served(client):
    r = client.get("/overlay")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


# --------------------------------------------------------------------------- hero cards


def hero_entry(hero_id=1, name="Abrams", games=12, metrics=()):
    return {"hero_id": hero_id, "name": name, "icon": "https://assets.example/a.webp", "games": games, "wins": 7,
            "win_rate": 7 / 12, "expected_win_rate": 0.5, "kda": 2.1, "expected_kda": 1.9, "metrics": list(metrics)}


def test_hero_cards_grade_each_hero_with_the_same_rules_as_the_user_card():
    cards = rc.build_hero_cards({"hero_metrics": [hero_entry(metrics=[metric("deaths", -0.3), metric("kills", 0.2), metric("assists", 0.01)])]})
    card = cards[0]
    assert card["hero"] == {"hero_id": 1, "name": "Abrams", "icon": "https://assets.example/a.webp"}
    grades = {r["key"]: r["grade"] for r in card["grades"]}
    assert grades == {"deaths": "F", "kills": "A", "assists": "C", "win_rate": "C"}  # 7 wins in 12 is within luck of 50%
    assert card["overall"]["graded"] == 3 and card["strongest"]["key"] == "kills" and card["weakest"]["key"] == "deaths"
    assert card["stats"] == {"games": 12, "wins": 7, "win_rate": 7 / 12, "expected_win_rate": 0.5, "kda": 2.1, "expected_kda": 1.9}


def test_a_hero_card_with_thin_evidence_says_no_clear_gap_instead_of_guessing():
    card = rc.build_hero_cards({"hero_metrics": [hero_entry(metrics=[
        metric("deaths", -0.3, evidence="weak"), metric("kills", 0.2, evidence="weak"), metric("assists", 0.0, evidence="weak"),
        metric("accuracy", 0.2, evidence="weak", source="lifetime average"),
    ])]})[0]
    rows = {r["key"]: r for r in card["grades"]}
    assert rows["deaths"]["grade"] == "C" and rows["deaths"]["note"] == "no_clear_gap"
    assert rows["accuracy"]["grade"] is None and rows["accuracy"]["note"] == "too_few_games"
    assert card["strongest"] is None and card["weakest"] is None  # only real gaps count


def test_no_hero_inputs_means_no_hero_cards():
    assert rc.build_hero_cards({}) == []
    assert rc.build_hero_cards({"hero_metrics": []}) == []
    assert rc.build_hero_cards({"hero_metrics": [hero_entry(metrics=[])]})[0]["overall"] is None


def test_analyze_returns_a_card_for_each_hero_and_not_the_raw_inputs(client):
    use(FakeSource())
    body = client.get("/api/analyze", params={"player": PLAYER}).json()
    assert "hero_metrics" not in body and "card" not in body
    cards = body["hero_cards"]
    assert [(c["hero"]["name"], c["stats"]["games"]) for c in cards] == [("Abrams", 25), ("Haze", 15)]
    deaths = next(r for r in cards[0]["grades"] if r["key"] == "deaths")
    assert deaths["grade"] in ("D", "F")  # this player dies far more than typical on every hero
    assert cards[0]["overall"]["grade"] in rc.GRADES


# --------------------------------------------------------------------------- the win record


def typical(n=4):
    return [metric(f"s{i}", 0.0) for i in range(n)]


def with_record(win_rate, games=100, expected=0.5, skills=None):
    skills = typical() if skills is None else skills
    return rc.build_user_card({
        "metrics": skills,
        "overview": {"games": games, "win_rate": win_rate, "expected_win_rate": expected},
    })


def record_row(c):
    return next(r for r in c["grades"] if r["key"] == "win_rate")


def test_the_win_record_is_graded_like_a_skill_and_listed_with_them():
    c = with_record(0.62)
    row = record_row(c)
    assert row["label"] == "Win record" and row["grade"] == "A" and row["note"] is None and row["kind"] == "result"
    assert row["you_fmt"] == "62%" and row["expected_fmt"] == "50%" and row["delta_pct"] == 0.24
    assert [r["key"] for r in c["grades"]][-1] == "win_rate"  # after the skills


@pytest.mark.parametrize(
    "win_rate, grade",
    [(0.62, "A"), (0.575, "A"), (0.56, "B"), (0.54, "B"), (0.52, "C"), (0.47, "C"), (0.46, "D"), (0.44, "D"), (0.40, "F"), (0.30, "F")],
)
def test_win_record_grade_bands_use_the_same_relative_cutoffs_as_the_skills(win_rate, grade):
    assert record_row(with_record(win_rate, games=400))["grade"] == grade


def test_a_win_record_counts_for_a_quarter_of_the_overall_grade():
    best, worst = with_record(0.62)["overall"], with_record(0.38)["overall"]
    assert best["points"] == 2.5 and best["grade"] == "B" and best["record_share"] == 0.25
    assert worst["points"] == 1.5 and worst["grade"] == "C"
    assert best["points"] - worst["points"] == pytest.approx(1.0)  # a great record against a bad one is a full letter


def test_the_skills_still_decide_most_of_the_grade():
    great_skills = [metric(f"s{i}", 0.3) for i in range(4)]
    assert with_record(0.38, skills=great_skills)["overall"]["points"] == 3.0  # four As and a failing record
    assert with_record(0.62, skills=great_skills)["overall"]["grade"] == "A"
    awful_skills = [metric(f"s{i}", -0.4) for i in range(4)]
    assert with_record(0.62, skills=awful_skills)["overall"]["points"] == 1.0  # four Fs and a great record: still a D


def test_a_typical_record_leaves_a_typical_player_at_c():
    c = with_record(0.5)
    assert c["overall"] == {"grade": "C", "points": 2.0, "graded": 4, "record_share": 0.25}


def test_a_record_over_few_games_is_no_clear_gap_and_counts_as_typical():
    c = with_record(0.7, games=10)  # 7 wins in 10 is within luck of 50%, and 10 games is too few to say more
    row = record_row(c)
    assert (row["grade"], row["note"], row["evidence"]) == ("C", "no_clear_gap", "weak")
    assert c["overall"]["points"] == 2.0


def test_evidence_follows_how_far_the_record_sits_from_typical_in_standard_errors():
    # standard error at 100 games and 50% typical is 5 points
    assert record_row(with_record(0.57))["evidence"] == "moderate"  # 1.4 standard errors
    assert record_row(with_record(0.59))["evidence"] == "strong"  # 1.8
    assert record_row(with_record(0.53))["evidence"] == "weak"  # 0.6
    assert record_row(with_record(0.59, games=25))["evidence"] == "weak"  # same record, far fewer games


def test_the_win_record_is_never_a_strength_or_a_weakness():
    c = with_record(0.7, skills=[metric("a", 0.0), metric("b", 0.0), metric("c", 0.0)])
    assert c["strongest"] is None
    c = with_record(0.3, skills=[metric("a", 0.0), metric("b", 0.0), metric("c", 0.0)])
    assert c["weakest"] is None


def test_there_is_no_overall_grade_from_the_record_alone():
    assert with_record(0.7, skills=[metric("a", 0.3), metric("b", 0.3)])["overall"] is None


@pytest.mark.parametrize(
    "games, win_rate, expected",
    [(0, 0.5, 0.5), (None, 0.5, 0.5), (100, None, 0.5), (100, 0.5, None), (100, 0.5, 0.0), (100, 0.5, 1.0), (100, 1.5, 0.5), (100, "x", 0.5)],
)
def test_a_record_that_cannot_be_compared_is_left_out(games, win_rate, expected):
    assert rc.record_metric(games, win_rate, expected) is None
    c = rc.build_user_card({"metrics": typical(), "overview": {"games": games, "win_rate": win_rate, "expected_win_rate": expected}})
    assert all(r["key"] != "win_rate" for r in c["grades"]) and c["overall"]["record_share"] == 0.0


def test_hero_cards_also_grade_the_hero_win_record():
    entry = hero_entry(games=60, metrics=typical(3))
    entry.update(wins=42, win_rate=0.7, expected_win_rate=0.5)
    card = rc.build_hero_cards({"hero_metrics": [entry]})[0]
    assert record_row(card)["grade"] == "A" and card["overall"]["record_share"] == 0.25
    assert card["overall"]["points"] == 2.5
    assert card["weakest"] is None and card["strongest"] is None


def test_analyze_grades_the_win_record_on_both_cards(client):
    use(FakeSource())
    body = client.get("/api/analyze", params={"player": PLAYER}).json()
    for card in (body["user_card"], body["hero_cards"][0]):
        row = next(r for r in card["grades"] if r["key"] == "win_rate")
        assert row["label"] == "Win record" and row["grade"] in rc.GRADES + (None,)
        assert card["overall"]["record_share"] in (0.0, 0.25)


def test_a_win_rate_needs_twenty_games_before_it_can_be_more_than_no_clear_gap():
    assert record_row(with_record(0.75, games=19))["grade"] == "C"  # 75% would be an A with one more game
    assert record_row(with_record(0.75, games=20))["grade"] == "A"
