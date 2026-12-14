"""Grading all 12 players of one match against the match's own skill level."""

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import main
from app import matchgrade as mg
from app.main import app, get_source
from tests.fixtures import HERO_A, HERO_B, HERO_NO_BASELINE, FakeSource, baseline_rows, make_match

ME = 22202

# What the fixtures' baseline works out to for each hero.
TYPICAL = {"kills": 7.0, "deaths": 6.0, "assists": 10.0, "last_hits": 150.0, "denies": 12.0, "net_worth": 31000.0}


def hero_baseline(**over):
    return {HERO_A: {**TYPICAL, **over}}


def row(**over):
    base = {"hero_id": HERO_A, "team": 0, "you": False, "left_early": False, **TYPICAL}
    base.update(over)
    return base


# --------------------------------------------------------------------------- the match's skill level


def test_the_lobby_rank_is_the_average_the_match_records():
    assert mg.lobby_badge({"average_badge": 83}) == 83
    assert mg.lobby_badge({"average_badge": 83, "average_badge_team0": 51, "average_badge_team1": 52}) == 83


def test_without_an_overall_average_the_two_team_averages_are_used():
    assert mg.lobby_badge({"average_badge_team0": 80, "average_badge_team1": 90}) == 85
    assert mg.lobby_badge({"average_badge_team0": 0, "average_badge_team1": 90}) == 90  # 0 means "no badge recorded"
    assert mg.lobby_badge({"average_badge": 0, "average_badge_team1": 62}) == 62


@pytest.mark.parametrize("info", [{}, {"average_badge": None}, {"average_badge": 0}, {"average_badge": "83"}, {"average_badge": True}])
def test_a_missing_or_odd_lobby_rank_is_none(info):
    assert mg.lobby_badge(info) is None


@pytest.mark.parametrize("badge, tier", [(None, None), (0, None), (9, None), (10, 1), (83, 8), (116, 11), (125, 11), (150, 11)])
def test_tier_of_a_badge(badge, tier):
    assert mg.tier_of(badge) == tier


@pytest.mark.parametrize(
    "duration, window",
    [(2100, (1800, 2700)), (1800, (1500, 2400)), (1500, (1200, 2100)), (2399, (1800, 2700)), (3600, (3300, 4200))],
)
def test_the_length_window_is_fifteen_minutes_around_the_match(duration, window):
    assert mg.duration_window(duration) == window


@pytest.mark.parametrize("duration", range(300, 4800, 37))
def test_the_match_always_sits_five_to_ten_minutes_inside_both_edges(duration):
    low, high = mg.duration_window(duration)
    assert high - low == 900 and low % 300 == 0
    assert 300 <= duration - low < 600 or low == 0
    assert 300 <= high - duration <= 900


@pytest.mark.parametrize("duration", [None, 0, -5])
def test_a_match_with_no_length_uses_the_usual_window(duration):
    assert mg.duration_window(duration) == mg.DEFAULT_WINDOW_S


# --------------------------------------------------------------------------- grading one player


def test_a_typical_game_is_a_c_and_the_result_moves_it_a_little():
    base = hero_baseline()
    unknown = mg.grade_player(row(), base, None)
    assert unknown["grade"] == "C" and unknown["points"] == 2.0 and unknown["result"] is None and unknown["record_share"] == 0.0
    win, loss = mg.grade_player(row(), base, True), mg.grade_player(row(), base, False)
    assert (win["grade"], win["points"], win["result"]) == ("B", 2.5, "win")
    assert (loss["grade"], loss["points"], loss["result"]) == ("C", 1.5, "loss")
    assert win["points"] - loss["points"] == pytest.approx(1.0)  # a win is worth a full letter over a loss
    assert win["record_share"] == 0.25
    assert win["skills_grade"] == loss["skills_grade"] == "C"  # the skills themselves do not change


def test_every_skill_is_graded_against_the_players_own_hero():
    g = mg.grade_player(row(), hero_baseline(), None)
    assert [s["key"] for s in g["skills"]] == ["deaths", "net_worth", "last_hits", "kills", "assists", "denies"]
    assert {s["grade"] for s in g["skills"]} == {"C"}
    assert g["skills"][0]["you_fmt"] == "6" and g["skills"][0]["expected_fmt"] == "6.0"
    assert g["skills"][1]["you_fmt"] == "31,000" and g["skills"][1]["expected_fmt"] == "31,000"


def test_fewer_deaths_is_better():
    base = hero_baseline()
    assert mg.grade_player(row(deaths=2), base, None)["skills"][0]["grade"] == "A"  # 67% fewer
    assert mg.grade_player(row(deaths=10), base, None)["skills"][0]["grade"] == "F"  # 67% more
    assert mg.grade_player(row(deaths=6), base, None)["skills"][0]["delta_pct"] == 0.0


@pytest.mark.parametrize(
    "field, value, grade",
    [
        # final souls swing less from game to game, so its lines are the usual ones doubled: 30%, 16%, -16%, -40%
        ("net_worth", 31000 * 1.31, "A"), ("net_worth", 31000 * 1.2, "B"), ("net_worth", 31000 * 1.1, "C"),
        ("net_worth", 31000 * 0.9, "C"), ("net_worth", 31000 * 0.8, "D"), ("net_worth", 31000 * 0.65, "D"),
        ("net_worth", 31000 * 0.61, "D"), ("net_worth", 31000 * 0.5, "F"),
        # kills swing the most, so tripled: 45%, 24%, -24%, -60%
        ("kills", 7 * 1.5, "A"), ("kills", 7 * 1.3, "B"), ("kills", 7 * 1.2, "C"), ("kills", 7 * 0.7, "D"), ("kills", 7 * 0.3, "F"),
    ],
)
def test_one_game_has_wider_cutoffs_than_an_average_of_many(field, value, grade):
    g = mg.grade_player(row(**{field: value}), hero_baseline(), None)
    assert next(s for s in g["skills"] if s["key"] == field)["grade"] == grade


def test_the_strongest_and_weakest_skill_are_named_only_when_they_are_real_gaps():
    g = mg.grade_player(row(kills=11, deaths=12), hero_baseline(), None)
    assert g["strongest"] == "kills" and g["weakest"] == "deaths"
    flat = mg.grade_player(row(kills=7.5, deaths=6), hero_baseline(), None)
    assert flat["strongest"] is None and flat["weakest"] is None


def test_the_result_never_rescues_or_sinks_a_player_by_more_than_a_letter():
    great = row(deaths=1, net_worth=50000, last_hits=250, kills=15, assists=20, denies=25)
    awful = row(deaths=14, net_worth=12000, last_hits=60, kills=1, assists=2, denies=2)
    base = hero_baseline()
    assert mg.grade_player(great, base, True)["grade"] == "A"
    assert mg.grade_player(great, base, False)["grade"] == "B"  # a loss costs even an ace performance only one letter
    assert mg.grade_player(awful, base, False)["grade"] == "F"
    assert mg.grade_player(awful, base, True)["grade"] == "D"  # and a win only lifts a dreadful one to a D


def test_a_player_who_left_early_has_no_grade():
    assert mg.grade_player(row(left_early=True), hero_baseline(), True) == {"grade": None, "reason": "left_early"}


def test_a_hero_without_a_baseline_has_no_grade():
    assert mg.grade_player(row(hero_id=HERO_NO_BASELINE), hero_baseline(), True) == {"grade": None, "reason": "no_baseline"}
    assert mg.grade_player(row(hero_id=None), hero_baseline(), True)["reason"] == "no_baseline"


def test_skills_the_baseline_cannot_judge_are_skipped_and_too_few_means_no_grade():
    thin = hero_baseline(kills=None, assists=0, denies=None)
    g = mg.grade_player(row(), thin, None)
    assert [s["key"] for s in g["skills"]] == ["deaths", "net_worth", "last_hits"]
    only_two = {HERO_A: {"deaths": 6.0, "net_worth": 31000.0}}
    assert mg.grade_player(row(), only_two, None) == {"grade": None, "reason": "no_baseline"}


def test_odd_numbers_in_a_row_are_skipped_not_a_crash():
    g = mg.grade_player(row(kills=None, assists="9", denies=True), hero_baseline(), None)
    assert [s["key"] for s in g["skills"]] == ["deaths", "net_worth", "last_hits"]


# --------------------------------------------------------------------------- everyone


def test_teams_won_follows_the_viewers_result():
    board = [row(team=0, you=True), row(team=0), row(team=1)]
    assert mg.teams_won(board, True) == {0: True, 1: False}
    assert mg.teams_won(board, False) == {0: False, 1: True}
    assert mg.teams_won(board, None) == {0: None, 1: None}
    assert mg.teams_won([row(team=0), row(team=1)], True) == {0: None, 1: None}  # nobody is marked as you


def test_every_row_gets_a_grade_in_order_and_each_team_gets_its_own_result():
    board = [row(team=0, you=True), row(team=1), row(team=1, left_early=True)]
    grades = mg.grade_scoreboard(board, hero_baseline(), mg.teams_won(board, True))
    assert [g["result"] if g["grade"] else g["reason"] for g in grades] == ["win", "loss", "left_early"]


# --------------------------------------------------------------------------- the endpoint


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def get(client, account=ME, match=5000):
    return client.get(f"/api/match/{match}", params={"account_id": account}).json()


def lobby(raw, **info):
    raw["match_info"].update(info)
    return raw


def test_all_twelve_players_are_graded_against_the_lobbys_rank_and_length(client):
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge=93)}))
    body = get(client)
    (call,) = src.baseline_calls
    assert (call["min_badge"], call["max_badge"]) == (90, 99)  # the lobby's tier, not the viewer's own (83)
    assert (call["min_duration_s"], call["max_duration_s"]) == (1800, 2700)  # a 35 minute match
    assert call["since_unix"] > 0
    g = body["grading"]
    assert g["available"] is True and g["graded"] == 12 and g["bracket_from"] == "lobby"
    assert g["window"] == {"min_minutes": 30, "max_minutes": 45, "days": 30} and g["result_share"] == 0.25
    assert len(body["scoreboard"]) == 12 and all(r["grade"]["grade"] in "ABCDF" for r in body["scoreboard"])
    mine = next(r for r in body["scoreboard"] if r["you"])
    assert body["you"]["grade"] == mine["grade"]


def test_the_viewers_whole_team_shares_their_result_and_the_other_team_the_opposite(client):
    use(FakeSource(matches={5000: lobby(make_match(my_team=1, winner=1), average_badge=83)}))
    body = get(client)
    assert {r["grade"]["result"] for r in body["scoreboard"] if r["team"] == 1} == {"win"}
    assert {r["grade"]["result"] for r in body["scoreboard"] if r["team"] == 0} == {"loss"}


def test_a_lost_match_still_grades_everyone(client):
    use(FakeSource(matches={5001: lobby(make_match(5001, winner=1), average_badge=83)}))
    body = get(client, match=5001)
    assert body["won"] is False and body["you"]["grade"]["result"] == "loss"


def test_the_two_team_averages_are_enough_when_there_is_no_overall_average(client):
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge_team0=70, average_badge_team1=90)}))
    get(client)
    assert (src.baseline_calls[0]["min_badge"], src.baseline_calls[0]["max_badge"]) == (80, 89)


def test_an_old_record_without_a_lobby_rank_uses_the_viewers_rank_and_says_so(client):
    src = use(FakeSource(matches={5000: make_match()}))  # the fixture match has no lobby rank; the viewer is Oracle (83)
    g = get(client)["grading"]
    assert g["bracket_from"] == "player" and g["available"] is True
    assert src.baseline_calls[0]["min_badge"] == 80


def test_no_lobby_rank_and_no_player_rank_means_no_grades_and_no_baseline_request(client):
    src = use(FakeSource(matches={5000: make_match()}, rank={"badge": 0}))
    body = get(client)
    assert body["grading"]["available"] is False and body["grading"]["reason"] == "no_rank"
    assert "lobby" in body["grading"]["message"] and src.baseline_calls == []
    assert all("grade" not in r for r in body["scoreboard"]) and "grade" not in body["you"]
    assert body["souls"] is not None  # the rest of the page is unaffected


def test_a_baseline_failure_costs_only_the_grades_and_is_tried_again_next_time(client):
    src = use(FakeSource(
        matches={5000: lobby(make_match(), average_badge=83)},
        baseline_error=DeadlockError("slow down", code="RATE_LIMITED", status=429),
    ))
    body = get(client)
    assert body["grading"] == {"version": main.GRADING_VERSION, "available": False, "reason": "api_error", "message": main._ERRORS["RATE_LIMITED"][1]}
    assert body["scoreboard"] and body["souls"] is not None and body["you"]["hero"] == "Abrams"
    get(client)
    assert len(src.baseline_calls) == 2  # an outage is not saved with the match


def test_graded_matches_are_saved_so_the_baseline_is_not_asked_again(client):
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    first = get(client)
    second = get(client)
    assert len(src.baseline_calls) == 1 and second == first


def test_a_match_saved_before_grades_existed_is_graded_when_next_opened(client):
    old = main.parse_match(lobby(make_match(), average_badge=83), ME, hero_names={})
    main.get_store().cache_put("match", 5000, old, ME)
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    body = get(client)
    assert body["grading"]["available"] is True and len(src.baseline_calls) == 1


def test_players_on_heroes_with_no_baseline_and_players_who_left_are_left_ungraded(client):
    raw = lobby(make_match(), average_badge=83)
    players = raw["match_info"]["players"]
    players[1]["hero_id"] = HERO_NO_BASELINE
    players[2]["abandon_match_time_s"] = 600
    use(FakeSource(matches={5000: raw}))
    board = get(client)["scoreboard"]
    by_account = {r["hero_id"]: r for r in board if r["hero_id"] == HERO_NO_BASELINE}
    assert by_account[HERO_NO_BASELINE]["grade"] == {"grade": None, "reason": "no_baseline"}
    assert [r["grade"]["reason"] for r in board if r["left_early"]] == ["left_early"]
    assert sum(1 for r in board if r["grade"]["grade"]) == 10


def test_no_baseline_for_any_hero_means_the_page_says_so(client):
    use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}, baseline=[]))
    g = get(client)["grading"]
    assert g["available"] is False and g["reason"] == "no_baseline" and g["graded"] == 0 and "too little data" in g["message"]


def test_the_rank_is_named_from_the_rank_list(client):
    use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    assert get(client)["grading"]["bracket"] == "Oracle"


def test_grades_follow_the_players_numbers(client):
    great = lobby(make_match(5010), average_badge=83)
    great["match_info"]["players"][0].update(deaths=1, kills=16, assists=24, last_hits=300, denies=30, net_worth=60000)
    awful = lobby(make_match(5011, winner=1), average_badge=83)
    awful["match_info"]["players"][0].update(deaths=15, kills=1, assists=1, last_hits=40, denies=1, net_worth=9000)
    use(FakeSource(matches={5010: great, 5011: awful}))
    top, bottom = get(client, match=5010)["you"]["grade"], get(client, match=5011)["you"]["grade"]
    assert top["grade"] == "A" and top["skills_grade"] == "A" and top["strongest"] is not None and top["weakest"] is None
    assert bottom["grade"] == "F" and bottom["skills_grade"] == "F" and bottom["weakest"] is not None and bottom["strongest"] is None


def test_the_baseline_is_the_one_baseline_for_the_lobby_not_one_per_player(client):
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    get(client)
    assert len(src.baseline_calls) == 1  # 12 players, one request
    assert baseline_rows()  # (the fixture rows are what the grades were worked out from)
    assert {HERO_A, HERO_B} == {r["hero_id"] for r in baseline_rows()}


# ---------------------------------------------------------------- the pages that show the grades

def _static(name: str) -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_share_cards_draw_the_win_record_row():
    assert '"win_rate"' in _static("features/share.js").split("const ORDER", 1)[1].split("\n", 1)[0]


def test_the_match_page_draws_a_grade_tile_and_every_letter_has_a_colour():
    js, css, chips = _static("features/match.js"), _static("features.css"), _static("features/gradework.js")
    assert "d.grading" in js and "match-grades" in js and "gradeChip" in js
    for tone in ("g-good", "g-steel", "g-bad"):
        assert f".gchip.{tone}" in css
    for tone in ("good", "steel", "bad"):  # every tone the chip can pick has a style
        assert f'"{tone}"' in chips
