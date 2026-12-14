import pytest

from app.coach import NotEnoughData, baseline_by_hero, build_report, select_games
from tests.fixtures import (
    HERO_A,
    HERO_B,
    HERO_ICONS,
    HERO_NAMES,
    HERO_NO_BASELINE,
    baseline_row,
    baseline_rows,
    game,
    history,
    player_hero_stats,
)


def report(**over):
    kwargs = dict(
        history=history(),
        hero_stats=player_hero_stats(),
        baseline_rows=baseline_rows(),
        hero_names=HERO_NAMES,
        hero_icons=HERO_ICONS,
        bracket_label="Oracle",
    )
    kwargs.update(over)
    return build_report(**kwargs)


def by_key(r, key):
    return next(m for m in r["metrics"] if m["key"] == key)


def test_deaths_is_the_top_focus_area():
    r = report()
    top = r["focus"][0]
    assert top["key"] == "deaths"
    assert top["status"] == "major"
    assert top["evidence"] == "strong"
    assert top["delta_pct"] < -0.4
    assert "Deaths" in top["headline"] and "worse" in top["headline"]


def test_focus_is_ordered_by_priority_and_includes_accuracy():
    r = report()
    assert [m["key"] for m in r["focus"]] == ["deaths", "accuracy"]
    priorities = [m["priority"] for m in r["focus"]]
    assert priorities == sorted(priorities, reverse=True)


def test_good_farming_shows_up_as_a_strength():
    r = report()
    assert "last_hits" in [m["key"] for m in r["strengths"]]
    assert by_key(r, "last_hits")["delta_pct"] > 0.15


def test_metrics_close_to_baseline_are_on_par():
    r = report()
    assert by_key(r, "kills")["status"] == "par"
    assert by_key(r, "assists")["status"] == "par"


def test_fewer_deaths_than_baseline_counts_as_better():
    h = [game(i, player_deaths=3) for i in range(20)]
    r = report(history=h)
    deaths = by_key(r, "deaths")
    assert deaths["delta_pct"] > 0
    assert deaths["status"] == "strength"
    assert "deaths" not in [m["key"] for m in r["focus"]]


def test_accuracy_given_as_percent_is_normalised():
    a = by_key(report(hero_stats=player_hero_stats(0.34)), "accuracy")
    b = by_key(report(hero_stats=player_hero_stats(34.0)), "accuracy")
    assert a["you"] == pytest.approx(0.34)
    assert b["you"] == pytest.approx(0.34)
    assert a["delta_pct"] == b["delta_pct"]
    assert a["source"] == "lifetime average"


def test_missing_accuracy_data_just_drops_the_metric():
    r = report(hero_stats=[])
    assert "accuracy" not in [m["key"] for m in r["metrics"]]


def test_unusable_games_are_filtered_out():
    junk = [
        game(100, game_mode=4),                 # street brawl
        game(101, match_mode=2),                # private lobby
        game(102, match_duration_s=600),        # too short
        game(103, match_duration_s=5000),       # too long
        game(104, abandoned_time_s=300),        # player left
    ]
    r = report(history=history() + junk)
    assert r["window"]["games_used"] == 40
    assert r["window"]["games_available"] == 45


def test_unranked_games_count_too():
    h = [game(i, match_mode=1) for i in range(10)]
    assert report(history=h)["window"]["games_used"] == 10


def test_heroes_without_baseline_are_excluded_and_reported():
    h = history() + [game(200 + i, HERO_NO_BASELINE) for i in range(6)]
    r = report(history=h)
    assert r["window"]["games_used"] == 40
    assert r["window"]["games_excluded_no_baseline"] == 6
    assert any("left out" in n for n in r["notes"])


def test_baseline_with_too_few_matches_is_ignored():
    rows = [baseline_row(HERO_A), baseline_row(HERO_B, matches=50)]
    r = report(baseline_rows=rows)
    assert r["window"]["games_used"] == 25
    assert r["window"]["games_excluded_no_baseline"] == 15


def test_baseline_rows_for_the_same_hero_are_merged():
    whole = baseline_by_hero([baseline_row(HERO_A, matches=4000)])
    halves = baseline_by_hero([baseline_row(HERO_A, matches=2000), baseline_row(HERO_A, matches=2000)])
    assert whole[HERO_A]["deaths"] == pytest.approx(halves[HERO_A]["deaths"])
    assert halves[HERO_A]["matches"] == 4000
    assert whole[HERO_A]["accuracy"] == pytest.approx(0.45)


def test_max_matches_keeps_the_most_recent_games():
    games = select_games(history(), max_matches=10, min_duration_s=1500, max_duration_s=2700)
    assert len(games) == 10
    assert games[0]["start_time"] > games[-1]["start_time"]
    assert {g["match_id"] for g in games} == {1000 + i for i in range(10)}


def test_too_few_games_raises():
    with pytest.raises(NotEnoughData):
        report(history=history(2, 1))


def test_no_history_raises():
    with pytest.raises(NotEnoughData):
        report(history=[])


def test_small_samples_get_a_warning_note():
    r = report(history=[game(i) for i in range(8)])
    assert any("Only 8 games" in n for n in r["notes"])
    assert not any("Only" in n for n in report()["notes"])


def test_noisy_small_samples_are_marked_weak():
    # Same average as the baseline but wildly varying deaths: no real evidence of a gap.
    h = [game(i, player_deaths=d) for i, d in enumerate([0, 12, 1, 11, 2, 10, 0, 12])]
    deaths = by_key(report(history=h), "deaths")
    assert deaths["evidence"] == "weak"


def test_overview_and_hero_rows():
    r = report()
    assert r["overview"]["games"] == 40
    assert 0 <= r["overview"]["win_rate"] <= 1
    assert r["overview"]["expected_win_rate"] == pytest.approx(0.5)
    heroes = r["heroes"]
    assert [h["name"] for h in heroes] == ["Abrams", "Haze"]
    assert heroes[0]["games"] == 25
    assert heroes[0]["worst"]["label"] == "Deaths"
    assert heroes[0]["best"]["label"] == "Last hits"


def test_report_is_json_serialisable():
    import json

    json.dumps(report())


def test_kda_is_kills_plus_assists_per_death():
    r = report()
    # Fixture averages ~7 kills, ~10 assists, ~9 deaths for the player; baseline is 7 / 10 / 6.
    assert r["overview"]["expected_kda"] == pytest.approx((7 + 10) / 6)
    assert r["overview"]["kda"] < r["overview"]["expected_kda"]


def test_kda_counts_a_deathless_game_as_one_death():
    h = [game(i, player_kills=5, player_assists=5, player_deaths=0) for i in range(10)]
    assert report(history=h)["overview"]["kda"] == pytest.approx(10.0)


def test_recent_games_are_newest_first_and_capped():
    r = report(history=history(40, 20))
    recent = r["recent"]
    assert len(recent) == 30
    assert [g["start_time"] for g in recent] == sorted((g["start_time"] for g in recent), reverse=True)
    first = recent[0]
    assert first["name"] == "Abrams"
    assert first["icon"] == HERO_ICONS[HERO_A]
    assert first["ranked"] is True
    assert first["minutes"] == 35
    assert isinstance(first["win"], bool)


def test_hero_rows_carry_portraits_and_show_up_to_five_heroes():
    assert [h["icon"] for h in report()["heroes"]] == [HERO_ICONS[HERO_A], HERO_ICONS[HERO_B]]


def test_missing_icons_are_none_not_errors():
    r = report(hero_icons=None)
    assert all(g["icon"] is None for g in r["recent"])
    assert all(h["icon"] is None for h in r["heroes"])


# --------------------------------------------------------------------------- per-hero report card inputs


def hero_inputs(**over):
    return report(**over)["hero_metrics"]


def test_every_hero_with_enough_games_gets_hero_card_inputs_most_played_first():
    inputs = hero_inputs()
    assert [h["hero_id"] for h in inputs] == [HERO_A, HERO_B]
    abrams = inputs[0]
    assert (abrams["name"], abrams["games"], abrams["icon"]) == ("Abrams", 25, HERO_ICONS[HERO_A])
    assert abrams["wins"] == sum(1 for g in history(25, 0) if g["match_result"] == g["player_team"])
    assert {m["key"] for m in abrams["metrics"]} == {"deaths", "net_worth", "last_hits", "accuracy", "kills", "assists", "denies"}
    assert abrams["expected_win_rate"] == pytest.approx(0.5, abs=0.05)
    assert abrams["kda"] > 0 and abrams["expected_kda"] > 0


def test_a_hero_with_too_few_games_has_no_card():
    assert [h["hero_id"] for h in hero_inputs(history=history(25, 4))] == [HERO_A]
    assert [h["hero_id"] for h in hero_inputs(history=history(25, 5))] == [HERO_A, HERO_B]


def test_a_hero_card_uses_only_that_heros_games():
    games = [game(i, HERO_A, player_deaths=12) for i in range(10)] + [game(20 + i, HERO_B, player_deaths=2) for i in range(10)]
    inputs = {h["hero_id"]: h for h in hero_inputs(history=games)}
    deaths = lambda h: next(m for m in inputs[h]["metrics"] if m["key"] == "deaths")
    assert deaths(HERO_A)["you"] == 12 and deaths(HERO_B)["you"] == 2
    assert deaths(HERO_A)["status"] == "major" and deaths(HERO_B)["status"] == "strength"
    assert deaths(HERO_A)["n"] == 10  # not the 20 games of the overall report


def test_hero_card_accuracy_is_that_heros_own_lifetime_average():
    stats = [
        {"account_id": 22202, "hero_id": HERO_A, "accuracy": 0.30, "matches_played": 40},
        {"account_id": 22202, "hero_id": HERO_B, "accuracy": 0.40, "matches_played": 10},
    ]
    inputs = {h["hero_id"]: h for h in hero_inputs(hero_stats=stats)}
    acc = lambda h: next(m for m in inputs[h]["metrics"] if m["key"] == "accuracy")
    assert acc(HERO_A)["you"] == pytest.approx(0.30) and acc(HERO_A)["evidence"] == "moderate"
    assert acc(HERO_B)["you"] == pytest.approx(0.40) and acc(HERO_B)["evidence"] == "weak"  # under 30 lifetime games


def test_a_hero_without_lifetime_stats_just_has_no_accuracy_row():
    inputs = {h["hero_id"]: h for h in hero_inputs(hero_stats=[])}
    assert "accuracy" not in {m["key"] for m in inputs[HERO_A]["metrics"]}


def test_hero_card_inputs_are_capped_and_leave_out_the_long_tips():
    ids = list(range(100, 116))
    games = [game(i * 5 + k, hero) for i, hero in enumerate(ids) for k in range(5)]
    inputs = hero_inputs(history=games, baseline_rows=[baseline_row(h) for h in ids], hero_stats=[])
    assert len(inputs) == 12
    assert all("tip" not in m and "priority" not in m for h in inputs for m in h["metrics"])
