"""Pace: where in a match a player's souls fall behind the typical player at their rank. The API is always faked."""

import math

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import pace
from app.main import app, get_source
from app.routes import pace as pace_route
from tests.fixtures import FakeSource

ME = 22202
PCTS = list(range(0, 101, 10))


def api_rows(means, *, stds=None, samples=None):
    """Rows as the API sends them: game_time is the percent, net_worth_avg the souls."""
    rows = []
    for i, (pct, mean) in enumerate(zip(PCTS, means)):
        row = {"game_time": pct, "game_time_avg": pct + 5.0, "net_worth_avg": mean}
        if stds is not None:
            row["net_worth_std"] = stds[i] if isinstance(stds, list) else stds
        if samples is not None:
            row["samples"] = samples[i] if isinstance(samples, list) else samples
        rows.append(row)
    return rows


RANK_MEANS = [0, 2000, 4000, 6000, 8000, 10000, 12000, 14000, 16000, 18000, 20000]


def rank_curve(**kw):
    return api_rows(RANK_MEANS, samples=kw.pop("samples", 5000), **kw)


def you_curve(delta, *, samples=40, from_index=0, **kw):
    """Your curve: typical, minus ``delta`` souls from point ``from_index`` on (a number or a list per point)."""
    means = []
    for i, m in enumerate(RANK_MEANS):
        d = delta[i] if isinstance(delta, list) else (delta if i >= from_index else 0)
        means.append(m - d)
    return api_rows(means, samples=samples, **kw)


# --- reading the API -------------------------------------------------------------------------------------------------


def test_the_api_rows_are_read_into_percent_mean_std_and_samples():
    rows = [{"game_time": 30, "net_worth_avg": 6000.5, "net_worth_std": 900, "samples": 41, "kills_avg": 3}]
    assert pace.parse_curve(rows) == [{"pct": 30, "mean": 6000.5, "std": 900.0, "samples": 41}]


def test_rows_come_out_in_order_and_numbers_sent_as_text_are_read():
    rows = [{"game_time": "50", "net_worth_avg": "10000", "samples": "12"}, {"game_time": 10.0, "net_worth_avg": 2000.0}]
    assert [(p["pct"], p["mean"], p["samples"]) for p in pace.parse_curve(rows)] == [(10, 2000.0, None), (50, 10000.0, 12)]


@pytest.mark.parametrize("junk", [
    None, "not a list", {"game_time": 10}, [None, 3, "x", []],
    [{"game_time": None, "net_worth_avg": 5}], [{"game_time": 10, "net_worth_avg": None}], [{"game_time": 10}],
    [{"game_time": True, "net_worth_avg": 5}], [{"game_time": 10, "net_worth_avg": False}],
    [{"game_time": float("nan"), "net_worth_avg": 5}], [{"game_time": 10, "net_worth_avg": float("inf")}],
    [{"game_time": -5, "net_worth_avg": 5}], [{"game_time": 140, "net_worth_avg": 5}],
    [{"game_time": "ten", "net_worth_avg": 5}], [{"game_time": 10, "net_worth_avg": "lots"}],
])
def test_rows_that_cannot_be_used_are_dropped_not_guessed(junk):
    assert pace.parse_curve(junk) == []


def test_bad_extras_do_not_drop_a_usable_row():
    rows = [{"game_time": 20, "net_worth_avg": 4000, "net_worth_std": "wide", "samples": -3}]
    assert pace.parse_curve(rows) == [{"pct": 20, "mean": 4000.0, "std": None, "samples": None}]
    rows = [{"game_time": 20, "net_worth_avg": 4000, "net_worth_std": -1, "samples": 2.0}]
    assert pace.parse_curve(rows) == [{"pct": 20, "mean": 4000.0, "std": None, "samples": 2}]


def test_two_rows_for_the_same_point_keep_the_one_with_more_samples():
    rows = [{"game_time": 20, "net_worth_avg": 1, "samples": 5}, {"game_time": 20, "net_worth_avg": 2, "samples": 9},
            {"game_time": 20, "net_worth_avg": 3}]
    assert [p["mean"] for p in pace.parse_curve(rows)] == [2.0]


def test_reading_an_already_read_curve_changes_nothing():
    once = pace.parse_curve(api_rows(RANK_MEANS, stds=500, samples=30))
    assert pace.parse_curve(once) == once


def test_a_resolution_that_does_not_divide_100_is_still_read():
    rows = [{"game_time": p, "net_worth_avg": p * 100, "samples": 20} for p in (0, 15, 30, 45, 60, 75, 90)]
    assert [p["pct"] for p in pace.parse_curve(rows)] == [0, 15, 30, 45, 60, 75, 90]


def test_the_time_is_rounded_down_to_the_hour_so_requests_repeat():
    assert pace.hour_floor(1_800_003_599) == pace.hour_floor(1_800_000_000) == 1_800_000_000
    assert pace.hour_floor(1_799_999_999) == 1_799_996_400
    assert pace.since_unix(30, now=1_800_000_001) == pace.since_unix(30, now=1_800_003_000)
    assert pace.since_unix(30, now=1_800_000_000) == 1_800_000_000 - 30 * 86400


def test_games_are_counted_at_the_end_of_the_match_where_every_match_has_a_snapshot():
    curve = pace.parse_curve(api_rows(RANK_MEANS, samples=[3, 5, 8, 11, 14, 17, 20, 23, 26, 29, 32]))
    assert pace.games_in(curve) == 32
    assert pace.games_in(curve[:-1]) == 29  # no 100% point: the biggest count seen
    assert pace.games_in(pace.parse_curve(api_rows(RANK_MEANS))) is None
    assert pace.games_in([]) == 0


# --- finding the fall-behind -----------------------------------------------------------------------------------------


def test_a_player_who_matches_typical_keeps_pace_all_match():
    out = pace.compare(you_curve(0), rank_curve())
    assert out["status"] == "keeps_pace" and out["sentence"] == "You keep pace all match."
    assert out["fall_behind"] is None and out["games"] == 40
    assert [p["pct"] for p in out["points"]] == PCTS and not any(p["behind"] for p in out["points"])


def test_being_well_ahead_at_the_end_is_said_but_is_not_a_fall_behind():
    out = pace.compare(you_curve([0, 0, 0, 0, 0, 0, -400, -1500, -2500, -3500, -5000]), rank_curve())
    assert out["status"] == "keeps_pace"
    assert out["sentence"] == "You keep pace all match. By the end you are about 5,000 souls over typical."


def test_falling_behind_at_30_percent_is_named_with_the_gap_at_the_end():
    out = pace.compare(you_curve(2000, from_index=3), rank_curve())
    assert out["status"] == "behind"
    assert out["fall_behind"]["pct"] == 30 and out["fall_behind"]["gap"] == -2000
    assert out["sentence"] == (
        "You keep pace for the first 30% of a match, then fall behind. By the end you are about 2,000 souls under typical.")


def test_souls_in_a_sentence_are_rounded_to_hundreds_from_a_thousand_and_to_tens_below():
    assert [pace._souls(v) for v in (1849, -1850, 1000, 949, 94, 4)] == [1800, 1900, 1000, 950, 90, 0]
    out = pace.compare(you_curve(1849, from_index=3), rank_curve())
    assert "about 1,800 souls under typical" in out["sentence"]
    out = pace.compare(you_curve(430, from_index=3), rank_curve())  # 430 is over the allowance until 70%, then inside it
    assert out["status"] == "behind" and out["sentence"].endswith("By the end you are level with typical.")


def test_a_player_behind_from_the_first_point_is_told_so_instead_of_a_percent():
    out = pace.compare(you_curve([800] * 11), rank_curve())
    assert out["status"] == "behind" and out["fall_behind"]["pct"] == 0
    assert out["sentence"].startswith("You are behind typical from the start of the match.")


def test_being_level_by_the_end_after_a_dip_is_said_plainly():
    deltas = [0, 0, 0, 1500, 1500, 1500, 1500, 0, 0, 0, 0]
    out = pace.compare(you_curve(deltas), rank_curve())
    assert out["status"] == "behind" and out["fall_behind"]["pct"] == 30
    assert out["sentence"].endswith("By the end you are level with typical.")


def test_the_exact_boundary_is_not_behind_one_soul_more_is():
    # typical is 10,000 / 12,000 / 14,000 at 50 / 60 / 70%: 3% of those is 300 / 360 / 420, bigger than the 100 floor
    at_edge = pace.compare(you_curve([0, 0, 0, 0, 0, 300, 360, 420, 0, 0, 0]), rank_curve())
    assert not any(p["behind"] for p in at_edge["points"]) and at_edge["status"] == "keeps_pace"
    over = pace.compare(you_curve([0, 0, 0, 0, 0, 301, 361, 421, 0, 0, 0]), rank_curve())
    assert [p["pct"] for p in over["points"] if p["behind"]] == [50, 60, 70]
    assert over["status"] == "behind" and over["fall_behind"]["pct"] == 50


def test_the_hundred_soul_floor_beats_three_percent_when_typical_is_small():
    # typical is 2,000 / 4,000 / 6,000 at 10 / 20 / 30%: 3% is 60 / 120 / 180, so only the first point is decided by the floor
    allowances = {p["pct"]: p["allowance"] for p in pace.compare(you_curve(0), rank_curve())["points"]}
    assert allowances[0] == 100 and allowances[10] == 100 and allowances[20] == 120 and allowances[30] == 180
    inside = pace.compare(you_curve([0, 100, 120, 180, 0, 0, 0, 0, 0, 0, 0]), rank_curve())
    assert not any(p["behind"] for p in inside["points"])
    over = pace.compare(you_curve([0, 101, 121, 181, 0, 0, 0, 0, 0, 0, 0]), rank_curve())
    assert [p["pct"] for p in over["points"] if p["behind"]] == [10, 20, 30] and over["fall_behind"]["pct"] == 10


def test_the_allowance_is_the_biggest_of_the_wobble_three_percent_and_the_floor():
    out = pace.compare(you_curve(0), rank_curve())
    allowances = {p["pct"]: p["allowance"] for p in out["points"]}
    assert allowances[0] == 100 and allowances[10] == 100 and allowances[50] == 300 and allowances[100] == 600
    # a wide, small sample makes the wobble the biggest part: std 8,000 over 16 games is 2,000 souls
    wide = pace.compare(you_curve(0, stds=8000, samples=16), rank_curve())
    assert wide["points"][5]["allowance"] == 2000
    wide_rank = pace.compare(you_curve(0), rank_curve(stds=20000, samples=100))  # 20,000 / 10 = 2,000
    assert wide_rank["points"][5]["allowance"] == 2000
    both = pace.compare(you_curve(0, stds=8000, samples=16), rank_curve(stds=20000, samples=100))
    assert both["points"][5]["allowance"] == round(math.hypot(2000, 2000))


def test_a_gap_that_is_inside_the_wobble_is_not_called_behind():
    # std 8,000 over 16 games: the average is only good to about 2,000 souls
    clear = pace.compare(you_curve(2500, from_index=3, stds=8000, samples=16), rank_curve())
    assert clear["status"] == "behind"
    inside = pace.compare(you_curve(1900, from_index=3, stds=8000, samples=16), rank_curve())
    assert inside["status"] == "keeps_pace"
    steady = pace.compare(you_curve(1900, from_index=3, stds=1000, samples=16), rank_curve())  # same gap, a steadier player
    assert steady["status"] == "behind"


def test_three_in_a_row_are_needed_two_is_not_a_pattern():
    two = pace.compare(you_curve([0, 0, 0, 2000, 2000, 0, 0, 0, 0, 0, 0]), rank_curve())
    assert two["status"] == "no_clear_gap" and two["fall_behind"] is None
    assert two["sentence"] == ("You dip under typical at 30% and 40% of a match, "
                               "but never for 3 points in a row, so there is no clear pattern.")
    three = pace.compare(you_curve([0, 0, 0, 2000, 2000, 2000, 0, 0, 0, 0, 0]), rank_curve())
    assert three["status"] == "behind" and three["fall_behind"]["pct"] == 30


def test_a_dip_that_comes_and_goes_is_no_pattern():
    out = pace.compare(you_curve([0, 0, 2000, 0, 2000, 0, 2000, 0, 2000, 0, 0]), rank_curve())
    assert out["status"] == "no_clear_gap"
    assert out["sentence"].startswith("You dip under typical at 20%, 40%, 60% and later of a match")
    one = pace.compare(you_curve([0, 0, 0, 0, 2000, 0, 0, 0, 0, 0, 0]), rank_curve())
    assert one["sentence"].startswith("You dip under typical at 40% of a match, but never for 3 points in a row")
    three = pace.compare(you_curve([0, 0, 2000, 0, 2000, 0, 2000, 0, 0, 0, 0]), rank_curve())
    assert three["sentence"].startswith("You dip under typical at 20%, 40% and 60% of a match")


def test_being_behind_only_at_the_last_two_points_cannot_start_a_fall_behind():
    out = pace.compare(you_curve([0, 0, 0, 0, 0, 0, 0, 0, 0, 3000, 3000]), rank_curve())
    assert out["status"] == "no_clear_gap" and out["fall_behind"] is None


def test_a_streak_is_found_even_when_an_earlier_dip_was_too_short():
    out = pace.compare(you_curve([0, 0, 1500, 1500, 0, 0, 0, 2500, 2500, 2500, 2500]), rank_curve())
    assert out["status"] == "behind" and out["fall_behind"]["pct"] == 70


def test_the_number_of_games_needed_is_shown_when_there_are_too_few():
    out = pace.compare(you_curve(2000, from_index=3, samples=5), rank_curve())
    assert out["status"] == "not_enough_games" and out["games"] == 5 and out["needed"] == 10 and out["points"] == []
    assert "5 in this window and 10 are needed" in out["sentence"]
    assert pace.compare(you_curve(2000, from_index=3, samples=10), rank_curve())["status"] == "behind"


def test_without_sample_counts_the_saved_game_count_stands_in():
    no_samples = api_rows([m - 2000 if i >= 3 else m for i, m in enumerate(RANK_MEANS)])
    assert pace.compare(no_samples, rank_curve(), fallback_games=4)["status"] == "not_enough_games"
    assert pace.compare(no_samples, rank_curve(), fallback_games=25)["status"] == "behind"
    assert pace.compare(no_samples, rank_curve())["status"] == "behind"  # nothing known: not blocked on a guess


def test_no_curve_for_the_player_says_so():
    out = pace.compare([], rank_curve())
    assert out["status"] == "no_data" and out["games"] == 0
    assert pace.compare([{"junk": 1}], rank_curve())["status"] == "no_data"


@pytest.mark.parametrize("rank", [[], None, "x", rank_curve(samples=50)])
def test_too_little_to_call_typical_says_so(rank):
    out = pace.compare(you_curve(0), rank)
    assert out["status"] == "no_baseline"


def test_too_few_shared_points_is_not_a_comparison():
    every_third = [r for i, r in enumerate(rank_curve()) if i % 4 == 0]  # 0, 40, 80 only
    out = pace.compare(you_curve(0), every_third)
    assert out["status"] == "too_few_points"


def test_the_curves_are_lined_up_by_percent_and_unshared_points_are_left_out():
    rank_every_20 = [r for r in rank_curve() if r["game_time"] % 20 == 0]
    out = pace.compare(you_curve(0), rank_every_20)
    assert [p["pct"] for p in out["points"]] == [0, 20, 40, 60, 80, 100]
    shuffled = list(reversed(you_curve(0)))
    assert [p["pct"] for p in pace.compare(shuffled, rank_curve())["points"]] == PCTS


def test_the_payload_carries_what_the_sentence_used():
    out = pace.compare(you_curve(2000, from_index=3), rank_curve())
    first = out["fall_behind"]
    assert first == {"pct": 30, "you": 4000, "rank": 6000, "gap": -2000, "allowance": 180, "you_samples": 40, "rank_samples": 5000}
    assert out["end"] == {"pct": 100, "you": 18000, "rank": 20000, "gap": -2000, "allowance": 600}
    assert out["rule"] == {"run": 3, "share": 0.03, "floor": 100, "resolution": 10}
    assert out["rank_games"] == 5000 and len(out["notes"]) == 4 and "40 of your matches" in out["notes"][1]


# --- the small cache ---------------------------------------------------------------------------------------------------


def test_the_cache_forgets_after_its_time_and_never_grows_past_its_size():
    cache = pace.TtlCache(ttl=10, max_size=3)
    cache.put("a", 1, now=0)
    assert cache.get("a", now=9) == 1 and cache.get("a", now=11) is None and len(cache) == 0
    for i, key in enumerate("abcde"):
        cache.put(key, i, now=0)
    assert len(cache) == 3 and cache.get("a", now=1) is None and cache.get("e", now=1) == 4
    cache.clear()
    assert len(cache) == 0


def test_saved_games_are_counted_inside_the_window_and_the_hero():
    games = [{"hero_id": 1, "start_time": 100}, {"hero_id": 2, "start_time": 200}, {"hero_id": 1, "start_time": 50},
             {"hero_id": 1, "start_time": None}, {"hero_id": 1}]
    assert pace.saved_game_count(games, None, 100) == 2
    assert pace.saved_game_count(games, 1, 100) == 1


# --- the route -------------------------------------------------------------------------------------------------------


class CurveSource(FakeSource):
    def __init__(self, you, typical, **kw):
        super().__init__(**kw)
        self.you, self.rank_rows = you, typical
        self.curve_calls: list[dict] = []
        self.rank_calls = 0
        self.curve_error: Exception | None = None

    async def rank(self, account_id):
        self.rank_calls += 1
        return await super().rank(account_id)

    async def performance_curve(self, *, account_ids, hero_id, min_badge, max_badge, since_unix, resolution=10):
        self.curve_calls.append({"account_ids": account_ids, "hero_id": hero_id, "min_badge": min_badge,
                                 "max_badge": max_badge, "since_unix": since_unix, "resolution": resolution})
        if self.curve_error:
            raise self.curve_error
        return pace.parse_curve(self.you if account_ids else self.rank_rows)


@pytest.fixture
def client():
    pace_route._cache.clear()
    yield TestClient(app)
    app.dependency_overrides.clear()
    pace_route._cache.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def test_the_route_asks_the_api_exactly_twice_and_compares_the_two_curves(client):
    src = use(CurveSource(you_curve(2000, from_index=3), rank_curve()))
    body = client.get(f"/api/pace/{ME}?tier=8").json()
    assert body["status"] == "behind" and body["fall_behind"]["pct"] == 30 and body["unit"] == "souls"
    assert body["window"] == {"days": 30, "hero_id": None, "tier": 8, "min_badge": 80, "max_badge": 89}
    assert len(src.curve_calls) == 2 and src.rank_calls == 0
    yours = next(c for c in src.curve_calls if c["account_ids"])
    typical = next(c for c in src.curve_calls if not c["account_ids"])
    assert yours["account_ids"] == [ME] and yours["min_badge"] is None and yours["max_badge"] is None
    assert (typical["min_badge"], typical["max_badge"]) == (80, 89)
    assert yours["since_unix"] == typical["since_unix"] == pace.since_unix(30) and yours["resolution"] == 10


def test_the_hero_and_the_window_go_to_both_questions(client):
    src = use(CurveSource(you_curve(0), rank_curve()))
    body = client.get(f"/api/pace/{ME}?tier=8&hero_id=3&days=60").json()
    assert {c["hero_id"] for c in src.curve_calls} == {3}
    assert {c["since_unix"] for c in src.curve_calls} == {pace.since_unix(60)}
    assert body["window"]["hero_id"] == 3 and body["window"]["days"] == 60


def test_a_repeat_is_answered_from_the_cache_without_asking_the_api_again(client):
    src = use(CurveSource(you_curve(0), rank_curve()))
    first = client.get(f"/api/pace/{ME}?tier=8").json()
    second = client.get(f"/api/pace/{ME}?tier=8").json()
    assert first == second and len(src.curve_calls) == 2
    client.get(f"/api/pace/{ME}?tier=8&hero_id=3")  # a different question is a new one
    assert len(src.curve_calls) == 4


def test_without_a_tier_the_players_own_rank_is_used(client):
    src = use(CurveSource(you_curve(0), rank_curve(), rank={"badge": 83}))
    body = client.get(f"/api/pace/{ME}").json()
    assert body["window"]["tier"] == 8 and src.rank_calls == 1 and len(src.curve_calls) == 2


def test_an_unknown_rank_asks_for_a_tier_and_asks_the_api_nothing_more(client):
    src = use(CurveSource(you_curve(0), rank_curve(), rank={"badge": 0}))
    r = client.get(f"/api/pace/{ME}")
    assert r.status_code == 422 and "rank" in r.json()["detail"] and src.curve_calls == []


def test_a_private_profile_is_a_clear_403_and_is_not_cached(client):
    src = use(CurveSource(you_curve(0), rank_curve()))
    src.curve_error = DeadlockError("nope", code="FORBIDDEN", status=403)
    r = client.get(f"/api/pace/{ME}?tier=8")
    assert r.status_code == 403 and "private" in r.json()["detail"]
    src.curve_error = None
    assert client.get(f"/api/pace/{ME}?tier=8").json()["status"] == "keeps_pace"


@pytest.mark.parametrize("code,status", [("RATE_LIMITED", 429), ("QUERY_TIMEOUT", 504), ("NOT_FOUND", 404), ("INTERNAL", 502)])
def test_upstream_trouble_becomes_a_plain_error(client, code, status):
    src = use(CurveSource(you_curve(0), rank_curve()))
    src.curve_error = DeadlockError("x", code=code, status=500)
    r = client.get(f"/api/pace/{ME}?tier=8")
    assert r.status_code == status and r.json()["detail"]


@pytest.mark.parametrize("query", ["tier=0", "tier=12", "days=6", "days=91", "hero_id=0", "hero_id=abc", "tier=x"])
def test_odd_questions_are_refused_before_the_api_is_asked(client, query):
    src = use(CurveSource(you_curve(0), rank_curve()))
    assert client.get(f"/api/pace/{ME}?{query}").status_code == 422 and src.curve_calls == []


@pytest.mark.parametrize("account", ["0", "4294967296", "99999999999999999999", "abc"])
def test_account_ids_outside_the_valid_range_are_refused(client, account):
    use(CurveSource(you_curve(0), rank_curve()))
    assert client.get(f"/api/pace/{account}?tier=8").status_code == 422


def test_a_response_that_makes_no_sense_gives_an_honest_state_not_an_error(client):
    use(CurveSource([{"nonsense": 1}], "what"))
    body = client.get(f"/api/pace/{ME}?tier=8").json()
    assert body["status"] == "no_data" and body["points"] == []


def test_few_games_say_how_many_are_needed(client):
    use(CurveSource(you_curve(2000, from_index=3, samples=4), rank_curve()))
    body = client.get(f"/api/pace/{ME}?tier=8").json()
    assert body["status"] == "not_enough_games" and body["games"] == 4 and body["needed"] == 10


def test_saved_games_stand_in_for_missing_sample_counts(client):
    from app import deps
    from tests.fixtures import game

    no_samples = api_rows([m - 2000 if i >= 3 else m for i, m in enumerate(RANK_MEANS)])
    use(CurveSource(no_samples, rank_curve()))
    store = deps.get_store()
    store.save_games(ME, [game(i, start_time=pace.since_unix(30) + 3600 * (i + 1)) for i in range(3)])
    assert client.get(f"/api/pace/{ME}?tier=8").json()["status"] == "not_enough_games"
    pace_route._cache.clear()
    store.save_games(ME, [game(i, start_time=pace.since_unix(30) + 3600 * (i + 1)) for i in range(3, 14)])
    assert client.get(f"/api/pace/{ME}?tier=8").json()["status"] == "behind"


# --- the page that shows it ---------------------------------------------------------------------------------------------


def _static(name: str) -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_pace_script_and_styles_are_linked_and_fill_the_coach_tab_slot():
    page, js = _static("index.html"), _static("features/pace.js")
    assert '/static/features/pace.js' in page and '/static/features/pace.css' in page
    assert 'id="coach-pace"' in page and '$("#coach-pace")' in js
    assert 'window.DLC.register("pace"' in js


def test_the_pace_script_never_builds_html_from_text():
    js = _static("features/pace.js")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "document.write"):
        assert banned not in js


def test_the_pace_script_asks_the_route_this_module_serves(client):
    use(CurveSource(you_curve(0), rank_curve()))
    assert "/api/pace/${report.player.account_id}?" in _static("features/pace.js")
    assert client.get(f"/api/pace/{ME}?tier=8&days=30").status_code == 200


def test_the_phone_rules_come_after_the_base_rules():
    css = _static("features/pace.css")
    assert css.index("@media (max-width: 720px)") > css.rindex(".pace-state p")
