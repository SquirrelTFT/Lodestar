"""Hero-pool advice: the keep / drop / try rules at their boundaries, and the route that serves them."""

import pytest
from fastapi.testclient import TestClient

from app import pool
from app.main import app, get_source
from tests.fixtures import FakeSource, baseline_row

NAMES = {1: "Abrams", 2: "Haze", 3: "Dynamo", 4: "Lash", 5: "Bebop", 6: "Seven"}


def game(hero, win, i=0, **over):
    row = {
        "hero_id": hero, "match_id": 10_000 + i, "start_time": 1_700_000_000 + i * 3600, "match_duration_s": 1800,
        "game_mode": 1, "match_mode": 4, "player_team": 0, "match_result": 0 if win else 1, "abandoned_time_s": None,
    }
    row.update(over)
    return row


def games(hero, n, wins, start=0):
    return [game(hero, i < wins, start + i) for i in range(n)]


def base(hero, win_rate=0.5, matches=5000):
    return baseline_row(hero, matches=matches, win_rate=win_rate)


def advise(history, rows, playable=None):
    return pool.build_pool(history, rows, NAMES, {}, playable)


FILLER = games(5, 20, 10, start=900)  # enough games in total, and a hero that stays "steady"


# --- the gate ----------------------------------------------------------------------------------------------------------


def test_fewer_than_twenty_games_gives_no_advice_and_says_how_many_are_needed():
    out = advise(games(1, 19, 19), [base(1)])
    assert out["enough"] is False and out["games"] == 19 and out["needed"] == 20
    assert out["keep"] == out["drop"] == out["try"] == []


def test_twenty_games_is_enough():
    assert advise(games(1, 20, 10), [base(1)])["enough"] is True


def test_games_that_do_not_count_are_not_counted():
    junk = [game(1, True, i, game_mode=4) for i in range(30)] + [game(1, True, 40 + i, abandoned_time_s=300) for i in range(30)]
    assert advise(junk, [base(1)])["games"] == 0


def test_no_baseline_means_no_lists_and_says_so():
    out = advise(games(1, 30, 25), [])
    assert out["enough"] is True and out["baseline"] is False and out["keep"] == []


def test_a_baseline_backed_by_few_matches_is_ignored():
    out = advise(games(1, 30, 25), [base(1, matches=150)])
    assert out["baseline"] is False and out["keep"] == []


# --- keep --------------------------------------------------------------------------------------------------------------


def test_a_hero_needs_ten_games_before_it_can_be_kept():
    assert advise(games(1, 9, 9) + FILLER, [base(1)])["keep"] == []
    out = advise(games(1, 10, 8) + FILLER, [base(1)])
    assert [r["hero_id"] for r in out["keep"]] == [1]


def test_keep_needs_three_points_over_typical():
    just = advise(games(1, 100, 53) + FILLER, [base(1)])
    assert [r["hero_id"] for r in just["keep"]] == [1]
    under = advise(games(1, 100, 52) + FILLER, [base(1)])
    assert under["keep"] == [] and under["steady"] >= 1


def test_keep_row_shows_the_numbers_behind_it():
    (row,) = advise(games(1, 100, 62) + FILLER, [base(1)])["keep"]
    assert (row["games"], row["wins"], row["win_rate"], row["expected_win_rate"]) == (100, 62, 0.62, 0.5)
    assert row["gap"] == pytest.approx(0.12) and row["low"] < 0.62 < row["high"]
    assert "100 games, 12 points over typical" in row["text"] and "62%" in row["text"] and "50%" in row["text"]


def test_a_big_record_is_clear_and_a_small_lucky_one_is_only_a_lean():
    (big,) = advise(games(1, 100, 70) + FILLER, [base(1)])["keep"]
    assert big["clear"] is True and "bigger than luck explains" in big["text"]
    (small,) = advise(games(1, 10, 7) + FILLER, [base(1)])["keep"]
    assert small["clear"] is False and "lean" in small["text"]


def test_keep_lists_at_most_three_ordered_by_the_pessimistic_win_rate():
    history = games(1, 10, 9) + games(2, 100, 65, 100) + games(3, 40, 30, 300) + games(4, 20, 14, 400) + games(5, 30, 20, 500)
    rows = [base(h) for h in (1, 2, 3, 4, 5)]
    keep = advise(history, rows)["keep"]
    assert len(keep) == 3
    assert [r["hero_id"] for r in keep] == sorted((r["hero_id"] for r in keep), key=lambda h: -next(k["low"] for k in keep if k["hero_id"] == h))
    assert keep[0]["hero_id"] != 1  # 9 of 10 does not outrank a long record


# --- drop --------------------------------------------------------------------------------------------------------------


def test_dropping_needs_twelve_games():
    assert advise(games(1, 11, 3) + FILLER, [base(1)])["drop"] == []
    out = advise(games(1, 12, 4) + FILLER, [base(1)])
    assert [r["hero_id"] for r in out["drop"]] == [1]


def test_drop_needs_six_points_under_typical():
    out = advise(games(1, 50, 22) + FILLER, [base(1)])
    assert [r["hero_id"] for r in out["drop"]] == [1]
    assert advise(games(1, 50, 23) + FILLER, [base(1)])["drop"] == []


def test_drop_row_reads_like_the_example():
    (row,) = advise(games(1, 14, 5) + FILLER, [base(1)])["drop"]
    assert row["games"] == 14 and row["gap"] < 0
    assert row["text"].startswith("14 games, 14 points under typical: you win 36% of them, players at your rank win 50%")
    assert row["clear"] is False and "lean" in row["text"]


def test_a_clearly_bad_hero_is_marked_clear():
    (row,) = advise(games(1, 100, 30) + FILLER, [base(1)])["drop"]
    assert row["clear"] is True


def test_drop_lists_at_most_two_worst_first():
    history = games(1, 40, 14) + games(2, 40, 10, 100) + games(3, 40, 6, 200) + FILLER
    drop = advise(history, [base(1), base(2), base(3)])["drop"]
    assert [r["hero_id"] for r in drop] == [3, 2]


def test_a_hero_is_never_both_kept_and_dropped_and_the_middle_is_counted_as_steady():
    history = games(1, 40, 30) + games(2, 40, 12, 100) + games(3, 40, 20, 200)
    out = advise(history, [base(1), base(2), base(3)])
    assert [r["hero_id"] for r in out["keep"]] == [1] and [r["hero_id"] for r in out["drop"]] == [2]
    assert out["steady"] == 1


# --- try ---------------------------------------------------------------------------------------------------------------


def trial(history_hero_games, **rows):
    history = FILLER + history_hero_games
    return advise(history, [base(5), *rows.get("extra", [])], rows.get("playable"))["try"]


def test_a_hero_players_at_your_rank_clearly_win_with_is_suggested():
    (row,) = trial([], extra=[base(3, win_rate=0.56)])
    assert row["hero_id"] == 3 and row["games"] == 0 and row["rank_matches"] == 5000
    assert "56%" in row["text"] and "5,000 games" in row["text"] and "haven't played it" in row["text"]


def test_the_suggestion_needs_a_pessimistic_win_rate_over_half():
    assert trial([], extra=[base(3, win_rate=0.51)]) == []  # 51% over 5,000 games can still be 50
    assert trial([], extra=[base(3, win_rate=0.52, matches=5000)]) != []
    assert trial([], extra=[base(3, win_rate=0.60, matches=900)]) == []  # not enough games on record


def test_you_must_have_played_it_fewer_than_five_times():
    assert [r["hero_id"] for r in trial(games(3, 4, 2, 600), extra=[base(3, win_rate=0.56)])] == [3]
    assert trial(games(3, 5, 3, 600), extra=[base(3, win_rate=0.56)]) == []


def test_a_hero_you_lost_every_game_with_is_not_suggested():
    assert trial(games(3, 3, 0, 600), extra=[base(3, win_rate=0.56)]) == []
    assert trial(games(3, 2, 0, 600), extra=[base(3, win_rate=0.56)]) != []


def test_heroes_that_cannot_be_picked_now_are_not_suggested():
    assert trial([], extra=[base(3, win_rate=0.56)], playable={1, 2}) == []
    assert trial([], extra=[base(3, win_rate=0.56)], playable={3}) != []


def test_a_kept_or_dropped_hero_is_not_also_suggested():
    out = advise(games(3, 40, 30) + FILLER, [base(3, win_rate=0.56), base(5)])
    assert [r["hero_id"] for r in out["keep"]] == [3] and out["try"] == []


def test_try_lists_at_most_three_best_first():
    rows = [base(5), base(1, 0.58), base(2, 0.57), base(3, 0.56), base(4, 0.55)]
    assert [r["hero_id"] for r in advise(FILLER, rows)["try"]] == [1, 2, 3]


# --- the route ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def test_the_pool_route_serves_advice_for_the_players_rank(client):
    hist = games(1, 40, 30) + FILLER
    src = use(FakeSource(hist=hist, baseline=[base(1), base(5)]))
    body = client.get("/api/pool/22202").json()
    assert body["available"] is True and body["tier"] == 8 and body["keep"][0]["hero_id"] == 1
    assert src.baseline_calls[0]["min_badge"] == 80 and src.baseline_calls[0]["max_badge"] == 89
    assert src.baseline_calls[0]["since_unix"] % 3600 == 0  # the same hour asks the same question twice


def test_a_chosen_tier_is_used_instead_of_the_players_own(client):
    src = use(FakeSource(hist=games(1, 30, 20), baseline=[base(1)]))
    assert client.get("/api/pool/22202?tier=5").json()["tier"] == 5
    assert src.baseline_calls[0]["min_badge"] == 50


def test_too_few_games_skips_the_baseline_request(client):
    src = use(FakeSource(hist=games(1, 5, 5)))
    body = client.get("/api/pool/22202").json()
    assert body["enough"] is False and src.baseline_calls == []


def test_an_unknown_rank_says_so(client):
    use(FakeSource(rank={"badge": 0}, hist=games(1, 30, 20)))
    assert client.get("/api/pool/22202").json() == {"available": False, "reason": "rank_unknown"}


def test_the_route_rejects_nonsense_ids_and_tiers(client):
    use(FakeSource())
    assert client.get("/api/pool/0").status_code == 422
    assert client.get("/api/pool/99999999999999999999").status_code == 422
    assert client.get("/api/pool/22202?tier=40").status_code == 422
