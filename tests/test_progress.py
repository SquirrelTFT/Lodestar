import pytest

from app import progress as pg
from app.coach import NotEnoughData
from tests.fixtures import NOW, game, history

NOW_S = NOW + 10 * 86400


def later(k: int, **over):
    """A game played after everything in history()."""
    return game(-(k + 1), **over)


def focus_for(metric="deaths", games=None, **kw):
    return pg.make_focus(metric, games if games is not None else history(), expected=kw.pop("expected", 6.0), now=NOW_S, **kw)


# --------------------------------------------------------------------------- starting a goal


def test_a_goal_remembers_where_you_started():
    focus = focus_for("deaths")
    assert focus["metric"] == "deaths"
    assert focus["baseline"] == pytest.approx(9.0, abs=0.2)  # the fixture player dies about 9 times a game
    assert focus["baseline_games"] == 40
    assert focus["target_games"] == 10 and focus["expected"] == 6.0
    assert focus["since_start_time"] == NOW  # only games after the newest saved one will count
    assert focus["window"] == {"min_minutes": 25, "max_minutes": 45}


def test_the_starting_average_uses_only_the_last_fifty_games():
    games = history(60, 0)
    focus = focus_for("deaths", games)
    assert focus["baseline_games"] == pg.BASELINE_GAMES


def test_accuracy_and_unknown_metrics_cannot_be_tracked():
    for key in ("accuracy", "nonsense"):
        with pytest.raises(ValueError):
            focus_for(key)


def test_target_games_must_be_sensible():
    for bad in (1, 2, 51, 500):
        with pytest.raises(ValueError):
            focus_for(target_games=bad)
    assert focus_for(target_games=3)["target_games"] == 3
    assert focus_for(target_games=50)["target_games"] == 50


def test_too_little_history_cannot_set_a_starting_point():
    with pytest.raises(NotEnoughData):
        focus_for(games=history(4, 3))


def test_games_outside_the_match_length_window_do_not_set_the_starting_point():
    games = [game(i, match_duration_s=900) for i in range(30)] + history(5, 0)
    with pytest.raises(NotEnoughData):
        focus_for(games=games)  # only five games are in the 25 to 45 minute window


# --------------------------------------------------------------------------- progress


def test_before_any_new_game_the_goal_is_waiting():
    result = pg.progress(focus_for(), history())
    assert result["verdict"] == "waiting" and result["games_done"] == 0
    assert result["current"] is None and result["change_pct"] is None
    assert result["baseline_fmt"] == "9.0"


def test_partway_through_it_is_collecting_and_shows_the_running_average():
    games = history() + [later(k, player_deaths=5) for k in range(4)]
    result = pg.progress(focus_for(), games)
    assert result["verdict"] == "collecting"
    assert result["games_done"] == 4 and result["current"] == 5.0
    assert result["change_pct"] > 0.4  # fewer deaths is better


def test_fewer_deaths_over_the_target_games_is_an_improvement():
    games = history() + [later(k, player_deaths=5) for k in range(10)]
    result = pg.progress(focus_for(), games)
    assert result["done"] and result["verdict"] == "improved"
    assert result["likely_real"] is True
    assert result["reached_typical"] is True  # 5 deaths beats the typical 6


def test_more_deaths_is_worse_and_a_small_wobble_is_flat():
    worse = pg.progress(focus_for(), history() + [later(k, player_deaths=12) for k in range(10)])
    assert worse["verdict"] == "worse" and worse["change_pct"] < 0 and worse["reached_typical"] is False
    flat = pg.progress(focus_for(), history() + [later(k, player_deaths=8 + k % 3) for k in range(10)])
    assert flat["verdict"] == "flat" and abs(flat["change_pct"]) < pg.CHANGE_THRESHOLD
    assert flat["likely_real"] is False


def test_for_a_metric_where_more_is_better_more_is_the_improvement():
    games = history() + [later(k, last_hits=215 + k % 3) for k in range(10)]
    result = pg.progress(focus_for("last_hits", expected=150.0), games)
    assert result["verdict"] == "improved" and result["change_pct"] > 0.15
    assert result["lower_is_better"] is False and result["reached_typical"] is True


def test_a_noisy_small_change_is_not_called_real():
    noisy = [4, 14, 6, 13, 5, 12, 7, 11, 6, 13]  # averages 9.1: roughly unchanged, wildly varying
    games = history() + [later(k, player_deaths=d) for k, d in enumerate(noisy)]
    assert pg.progress(focus_for(), games)["likely_real"] is False
    slightly_better = [5, 12, 6, 11, 5, 10, 6, 9, 6, 10]  # averages 8.0: -11%, but very noisy
    result = pg.progress(focus_for(), history() + [later(k, player_deaths=d) for k, d in enumerate(slightly_better)])
    assert result["verdict"] == "improved" and result["likely_real"] is False  # could still be luck


def test_only_the_target_number_of_games_count_but_extra_ones_are_reported():
    games = history() + [later(k, player_deaths=5) for k in range(10)] + [later(10 + k, player_deaths=20) for k in range(3)]
    result = pg.progress(focus_for(), games)
    assert result["games_done"] == 10 and result["extra_games"] == 3
    assert result["current"] == 5.0  # the first ten games decide it
    assert len(result["series"]) == 13


def test_games_that_do_not_count_are_ignored():
    games = history() + [
        later(0, player_deaths=1, match_duration_s=600),  # too short
        later(1, player_deaths=1, abandoned_time_s=300),  # abandoned
        later(2, player_deaths=1, match_mode=2),  # not matchmaking
        later(3, player_deaths=5),
    ]
    result = pg.progress(focus_for(), games)
    assert result["games_done"] == 1 and result["current"] == 5.0


def test_games_before_the_goal_never_count_even_if_saved_late():
    focus = focus_for()
    result = pg.progress(focus, history() + [game(500, player_deaths=1)])  # started long before the goal
    assert result["games_done"] == 0


def test_the_series_runs_oldest_to_newest_with_results():
    games = history() + [later(k, player_deaths=3 + k) for k in range(4)]
    series = pg.progress(focus_for(), games)["series"]
    assert [s["value"] for s in series] == [3.0, 4.0, 5.0, 6.0]
    assert [s["match_id"] for s in series] == [999, 998, 997, 996]  # later(k) is game(-(k+1))
    assert all(isinstance(s["win"], bool) for s in series)


def test_outcome_describes_how_a_goal_ended():
    done = pg.progress(focus_for(), history() + [later(k, player_deaths=5) for k in range(10)])
    assert pg.outcome_of(done)["status"] == "improved"
    partway = pg.progress(focus_for(), history() + [later(0, player_deaths=5)])
    assert pg.outcome_of(partway)["status"] == "stopped early"
    untouched = pg.progress(focus_for(), history())
    assert pg.outcome_of(untouched)["status"] == "dropped"
    assert pg.outcome_of(done)["final_fmt"] == "5.0" and pg.outcome_of(done)["baseline_fmt"] == "9.0"


# --------------------------------------------------------------------------- trend and snapshots


def test_trend_is_blocks_of_ten_oldest_first():
    games = [game(i, player_deaths=12 - i // 10) for i in range(40)]  # i counts back in time: the oldest games die least
    blocks = pg.trend(games, {"min_minutes": 25, "max_minutes": 45})
    assert len(blocks) == 4 and all(b["games"] == 10 for b in blocks)
    assert [b["deaths"] for b in blocks] == [9.0, 10.0, 11.0, 12.0]
    assert blocks[0]["ended"] < blocks[-1]["ended"]


def test_trend_needs_two_full_blocks():
    assert pg.trend(history(15, 0), {"min_minutes": 25, "max_minutes": 45}) == []
    assert len(pg.trend(history(20, 0), {"min_minutes": 25, "max_minutes": 45})) == 2


def test_trend_is_capped():
    games = [game(i) for i in range(10 * (pg.TREND_BLOCKS + 5))]
    assert len(pg.trend(games, {"min_minutes": 25, "max_minutes": 45})) == pg.TREND_BLOCKS


REPORT = {
    "overview": {"games": 40, "win_rate": 0.5, "expected_win_rate": 0.5, "kda": 2.0, "expected_kda": 2.4},
    "recent": [{"match_id": 1000, "start_time": NOW}],
    "metrics": [
        {"key": "deaths", "you": 9.0, "expected": 6.0, "delta_pct": -0.5, "status": "major"},
        {"key": "last_hits", "you": 180.0, "expected": 150.0, "delta_pct": 0.2, "status": "strength"},
    ],
}


def test_a_snapshot_keeps_the_comparison_with_the_rank():
    snap = pg.snapshot_from_report(REPORT)
    assert snap["newest_match_id"] == 1000 and snap["games"] == 40
    assert snap["metrics"]["deaths"] == {"you": 9.0, "expected": 6.0, "delta_pct": -0.5, "status": "major"}
    assert pg.snapshot_from_report({"overview": {}, "recent": []}) is None


def test_gap_changes_show_which_gaps_closed():
    first = pg.snapshot_from_report(REPORT)
    last = pg.snapshot_from_report(
        {**REPORT, "metrics": [{"key": "deaths", "you": 7.0, "expected": 6.0, "delta_pct": -0.17, "status": "gap"},
                               {"key": "last_hits", "you": 170.0, "expected": 150.0, "delta_pct": 0.13, "status": "strength"}]}
    )
    changes = pg.gap_changes([first, last])
    assert [c["key"] for c in changes] == ["deaths", "last_hits"]  # biggest improvement first
    assert changes[0]["change"] == pytest.approx(0.33) and changes[1]["change"] == pytest.approx(-0.07)
    assert pg.gap_changes([first]) == []


def test_tracking_lists_only_metrics_that_exist_per_game():
    snap = pg.snapshot_from_report(REPORT)
    payload = pg.tracking(games=history(), focus=None, snapshots=[snap], past=[], window={"min_minutes": 25, "max_minutes": 45})
    keys = [o["key"] for o in payload["options"]]
    assert "accuracy" not in keys and set(keys) == {"deaths", "net_worth", "last_hits", "kills", "assists", "denies"}
    deaths = next(o for o in payload["options"] if o["key"] == "deaths")
    assert deaths["you_fmt"] == "9.0" and deaths["expected_fmt"] == "6.0"
    assert payload["focus"] is None and payload["saved_games"] == 40 and payload["analyses"] == 1


def test_tracking_uses_the_typical_value_from_the_latest_analysis():
    snap = pg.snapshot_from_report(REPORT)
    focus = pg.make_focus("deaths", history(), expected=None, now=NOW_S)
    payload = pg.tracking(
        games=history() + [later(0, player_deaths=5)], focus=focus, snapshots=[snap], past=[],
        window={"min_minutes": 25, "max_minutes": 45},
    )
    assert payload["focus"]["expected_fmt"] == "6.0" and payload["focus"]["reached_typical"] is True
