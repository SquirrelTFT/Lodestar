import random

import pytest

from app import insights as ins
from tests.fixtures import game

MIDNIGHT = 1_800_000_000 - (1_800_000_000 % 86400)  # a UTC midnight, so hours are easy to reason about
NOW_S = MIDNIGHT + 30 * 86400


def g(n, start, win, **over):
    return game(n, start_time=start, match_result=0 if win else 1, **over)


def sittings(patterns, base=MIDNIGHT + 10 * 3600, gap_hours=5, **over):
    """Games in sittings: 35-minute games, five minutes between them, `gap_hours` between sittings."""
    games, n, t = [], 0, base
    for pattern in patterns:
        for win in pattern:
            games.append(g(n, t, win, **over))
            n += 1
            t += 2100 + 300
        t += gap_hours * 3600
    return games


def keys(items):
    return [i["key"] for i in items]


# --------------------------------------------------------------------------- the maths


def test_two_proportion_z():
    assert ins.two_proportion_z(30, 40, 10, 40) == pytest.approx(4.47, abs=0.01)
    assert ins.two_proportion_z(10, 40, 30, 40) == pytest.approx(-4.47, abs=0.01)
    assert ins.two_proportion_z(5, 10, 5, 10) == 0.0
    assert ins.two_proportion_z(0, 0, 5, 10) == 0.0
    assert ins.two_proportion_z(10, 10, 10, 10) == 0.0  # no spread at all


# --------------------------------------------------------------------------- sittings


def test_a_break_of_forty_five_minutes_or_less_keeps_the_sitting():
    a = g(0, 1000, True)  # ends at 1000 + 2100
    same = g(1, 1000 + 2100 + ins.SESSION_GAP_S, True)
    new = g(2, 1000 + 2100 + ins.SESSION_GAP_S + 1, True)
    assert [len(s) for s in ins.sessions([a, same])] == [2]
    assert [len(s) for s in ins.sessions([a, new])] == [1, 1]


def test_only_real_matchmaking_games_are_used_and_they_come_oldest_first():
    pool = ins.matchmaking_games(
        [g(2, 3000, True), g(1, 2000, True, game_mode=2), g(3, 1000, False), g(4, 4000, True, match_mode=2), g(5, 0, True)]
    )
    assert [x["match_id"] for x in pool] == [1003, 1002]  # custom, wrong mode and start_time 0 are dropped


# --------------------------------------------------------------------------- not enough data


def test_too_few_games_gives_no_insights():
    result = ins.build_insights([g(i, MIDNIGHT + i * 4000, True) for i in range(19)], now=NOW_S)
    assert result == {"enough": False, "games": 19, "needed": ins.MIN_GAMES}


# --------------------------------------------------------------------------- win conditions


def deaths_games(rule, n=40, **over):
    games = []
    for i in range(n):
        deaths = [3, 4, 5, 6, 9, 10, 11, 12][i % 8]
        games.append(g(i, MIDNIGHT + i * 86400, rule(deaths, i), player_deaths=deaths, **over))
    return games


def test_dying_less_lines_up_with_winning():
    result = ins.build_insights(deaths_games(lambda d, i: d <= 6), now=NOW_S + 40 * 86400)
    found = next(i for i in result["win_conditions"] if i["key"] == "deaths")
    assert found["cut"] == 6 and found["low_is_better"] is True
    assert (found["a"]["games"], found["a"]["win_rate"]) == (20, 1.0)
    assert (found["b"]["games"], found["b"]["win_rate"]) == (20, 0.0)
    assert found["a"]["label"] == "6 or fewer" and found["b"]["label"] == "7 or more"
    assert "100%" in found["headline"] and "0%" in found["headline"] and "6 times or fewer" in found["headline"]
    assert found["evidence"] == "strong" and found["gap"] == 1.0


def test_when_deaths_make_no_difference_nothing_is_reported():
    rng = random.Random(7)
    games = [g(i, MIDNIGHT + i * 86400, rng.random() < 0.5, player_deaths=rng.randint(3, 12)) for i in range(80)]
    result = ins.build_insights(games, now=NOW_S + 90 * 86400)
    assert "deaths" not in keys(result["win_conditions"])


def test_a_player_who_wins_by_dying_more_is_told_so_not_the_usual_advice():
    result = ins.build_insights(deaths_games(lambda d, i: d >= 9), now=NOW_S + 40 * 86400)
    found = next(i for i in result["win_conditions"] if i["key"] == "deaths")
    assert found["low_is_better"] is False
    assert found["headline"].startswith("You win more when you die more")


def test_fight_involvement_is_a_win_condition():
    games = []
    for i in range(40):
        ka = [6, 8, 10, 12, 20, 22, 24, 26][i % 8]
        games.append(g(i, MIDNIGHT + i * 86400, ka >= 20, player_kills=ka // 2, player_assists=ka - ka // 2))
    found = next(i for i in ins.build_insights(games, now=NOW_S + 40 * 86400)["win_conditions"] if i["key"] == "fights")
    assert found["cut"] == 12 and found["low_is_better"] is False
    assert "13+ kills and assists" in found["headline"]


def test_match_length_shows_whether_you_win_early_or_late():
    games = []
    for i in range(40):
        minutes = [22, 24, 26, 28, 38, 40, 42, 44][i % 8]
        games.append(g(i, MIDNIGHT + i * 86400, minutes <= 28, match_duration_s=minutes * 60))
    found = next(i for i in ins.build_insights(games, now=NOW_S + 40 * 86400)["win_conditions"] if i["key"] == "length")
    assert found["low_is_better"] is True and found["a"]["label"] == "28 min or shorter"
    assert "win early" in found["advice"]


def test_very_short_games_do_not_count_towards_deaths_or_fights():
    games = deaths_games(lambda d, i: d <= 6, match_duration_s=600)  # every game is a 10 minute surrender
    result = ins.build_insights(games, now=NOW_S + 40 * 86400)
    assert "deaths" not in keys(result["win_conditions"]) and "fights" not in keys(result["win_conditions"])


def test_abandoned_games_are_left_out_of_win_conditions():
    games = deaths_games(lambda d, i: d <= 6)
    for x in games[:20]:
        x["abandoned_time_s"] = 300
    result = ins.build_insights(games, now=NOW_S + 40 * 86400)
    found = next((i for i in result["win_conditions"] if i["key"] == "deaths"), None)
    assert found is None or found["a"]["games"] + found["b"]["games"] == 20


def test_win_conditions_are_ordered_by_the_size_of_the_gap():
    result = ins.build_insights(deaths_games(lambda d, i: d <= 6), now=NOW_S + 40 * 86400)
    gaps = [i["gap"] for i in result["win_conditions"]]
    assert gaps == sorted(gaps, reverse=True)


# --------------------------------------------------------------------------- tilt


def test_losing_streaks_that_snowball_are_found():
    # every sitting is win, loss, loss, loss: the fourth game always follows two losses and always loses
    result = ins.build_insights(sittings([[True, False, False, False]] * 12), now=NOW_S)
    streak = next(i for i in result["tilt"] if i["key"] == "streak")
    assert streak["a"]["label"] == "After two losses" and streak["a"]["games"] == 24 // 2
    assert streak["a"]["win_rate"] == 0.0 and streak["worse_after_streak"] is True
    assert "only 0%" in streak["headline"] and "Set a stop line" in streak["advice"]


def test_a_loss_followed_by_a_win_is_a_bounce_back_not_tilt():
    result = ins.build_insights(sittings([[True, False] * 3] * 8), now=NOW_S)
    found = next(i for i in result["tilt"] if i["key"] == "after_loss")
    assert found["a"]["win_rate"] == 1.0 and found["b"]["win_rate"] == 0.0
    assert found["headline"].startswith("You bounce back")
    assert "streak" not in keys(result["tilt"]) or not next(i for i in result["tilt"] if i["key"] == "streak").get("worse_after_streak")


def noise(seed, sittings_count=40):
    """Results and stats that have nothing to do with each other."""
    rng = random.Random(seed)
    games = sittings([[rng.random() < 0.5 for _ in range(rng.randint(2, 6))] for _ in range(sittings_count)])
    for x in games:
        x["player_deaths"], x["player_kills"], x["player_assists"] = rng.randint(3, 12), rng.randint(2, 10), rng.randint(4, 14)
        x["match_duration_s"] = rng.choice([1500, 1800, 2100, 2400, 2700])
    return games


def test_no_pattern_means_no_findings():
    result = ins.build_insights(noise(1), now=NOW_S)
    assert result["tilt"] == [] and result["win_conditions"] == []


def test_pure_noise_rarely_produces_a_finding():
    """Seven separate checks run on every player, so now and then one passes by luck. Keep that to a minority."""
    flagged = sum(
        1 for seed in range(150) if (lambda r: bool(r["tilt"] or r["win_conditions"]))(ins.build_insights(noise(seed), now=NOW_S))
    )
    assert flagged / 150 < 0.35, f"{flagged} of 150 random players were told they had a pattern"


def test_playing_too_long_is_found():
    # games one to three are won, games four and five are lost
    result = ins.build_insights(sittings([[True, True, True, False, False]] * 10), now=NOW_S)
    found = next(i for i in result["tilt"] if i["key"] == "fatigue")
    assert found["a"]["win_rate"] == 1.0 and found["b"]["win_rate"] == 0.0
    assert "drops from 100%" in found["headline"] and "three games" in found["advice"]


def test_time_of_day_depends_on_the_players_own_clock():
    games = []
    n = 0
    for day in range(20):
        for hour, win in ((9, True), (21, False)):
            games.append(g(n, MIDNIGHT + day * 86400 + hour * 3600, win))
            n += 1
    utc = next(i for i in ins.build_insights(games, now=NOW_S)["tilt"] if i["key"] == "time_of_day")
    assert (utc["a"]["label"], utc["b"]["label"]) == ("Morning", "Evening")
    assert "best in the morning" in utc["headline"]
    assert [b["label"] for b in utc["bars"]] == ["Morning", "Evening"]
    # for a player 10 hours behind UTC the same games were played at 23:00 and 11:00 local time
    shifted = next(i for i in ins.build_insights(games, tz_offset_min=-600, now=NOW_S)["tilt"] if i["key"] == "time_of_day")
    assert (shifted["a"]["label"], shifted["b"]["label"]) == ("Evening", "Morning")


def test_time_of_day_needs_enough_games_in_two_parts_of_the_day():
    games = [g(i, MIDNIGHT + i * 86400 + 9 * 3600, True) for i in range(30)]  # only ever mornings
    assert "time_of_day" not in keys(ins.build_insights(games, now=NOW_S + 40 * 86400)["tilt"])


# --------------------------------------------------------------------------- the sitting in progress


def live(patterns, minutes_ago=30, **kw):
    games = sittings(patterns, **kw)
    end = games[-1]["start_time"] + 2100
    return games, end + minutes_ago * 60


def test_a_sitting_in_progress_is_summarised():
    games, now = live([[True, False] * 3] * 6 + [[True, False, False]])
    sitting = ins.build_insights(games, now=now)["sitting"]
    assert sitting["games"] == 3 and (sitting["wins"], sitting["losses"]) == (1, 2)
    assert sitting["results"] == [True, False, False]
    assert sitting["streak"] == {"win": False, "length": 2}


def test_an_old_sitting_is_not_reported_as_live():
    games, now = live([[True, False] * 3] * 6, minutes_ago=ins.LIVE_SESSION_S // 60 + 5)
    assert ins.build_insights(games, now=now)["sitting"] is None


def test_the_player_is_warned_when_a_losing_streak_historically_costs_them():
    history = [[True, False, False, False]] * 12 + [[True, False, False]]
    games, now = live(history)
    sitting = ins.build_insights(games, now=now)["sitting"]
    assert "2 losses in a row" in sitting["warning"] and "0%" in sitting["warning"]


def test_no_warning_if_streaks_have_not_hurt_them_or_the_streak_is_short():
    games, now = live([[True, True, False, False, True]] * 12 + [[True, False, False]])
    assert ins.build_insights(games, now=now)["sitting"]["warning"] is None
    games, now = live([[True, False, False, False]] * 12 + [[True, False]])  # only one loss so far
    assert ins.build_insights(games, now=now)["sitting"]["warning"] is None


def test_the_overview_counts_games_and_sittings():
    result = ins.build_insights(sittings([[True, False]] * 15), now=NOW_S)
    assert result["enough"] and result["games"] == 30 and result["sittings"] == 15
    assert result["win_rate"] == 0.5 and len(result["notes"]) >= 3
