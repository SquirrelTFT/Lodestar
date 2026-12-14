from app.store import MAX_SNAPSHOTS, Store, default_db_path
from tests.fixtures import game


def test_games_are_saved_once_and_come_back_newest_first(tmp_path):
    store = Store(tmp_path / "s.db")
    rows = [game(i) for i in range(5)]
    assert store.save_games(1, rows) == 5
    assert store.save_games(1, rows[:3]) == 5  # the same matches again add nothing
    loaded = store.load_games(1)
    assert [g["match_id"] for g in loaded] == [1000, 1001, 1002, 1003, 1004]  # fixtures count back in time
    assert loaded[0]["player_deaths"] == rows[0]["player_deaths"]


def test_a_refetched_game_replaces_the_saved_copy(tmp_path):
    store = Store(tmp_path / "s.db")
    store.save_games(1, [game(0, player_deaths=3)])
    store.save_games(1, [game(0, player_deaths=9)])
    assert [g["player_deaths"] for g in store.load_games(1)] == [9]


def test_players_do_not_share_history(tmp_path):
    store = Store(tmp_path / "s.db")
    store.save_games(1, [game(0)])
    store.save_games(2, [game(1), game(2)])
    assert len(store.load_games(1)) == 1 and len(store.load_games(2)) == 2
    assert store.load_games(3) == []


def test_rows_without_a_match_id_are_skipped(tmp_path):
    store = Store(tmp_path / "s.db")
    assert store.save_games(1, [{"hero_id": 1}, game(0)]) == 1


def test_load_games_can_be_limited(tmp_path):
    store = Store(tmp_path / "s.db")
    store.save_games(1, [game(i) for i in range(10)])
    assert len(store.load_games(1, limit=4)) == 4


def test_a_snapshot_is_skipped_when_nothing_new_was_played(tmp_path):
    store = Store(tmp_path / "s.db")
    assert store.save_snapshot(1, {"newest_match_id": 10, "win_rate": 0.5}, now=100) is True
    assert store.save_snapshot(1, {"newest_match_id": 10, "win_rate": 0.5}, now=200) is False
    assert store.save_snapshot(1, {"newest_match_id": 11, "win_rate": 0.6}, now=300) is True
    shots = store.snapshots(1)
    assert [s["newest_match_id"] for s in shots] == [10, 11]  # oldest first
    assert shots[1]["taken_at"] == 300
    assert store.latest_snapshot(1)["newest_match_id"] == 11
    assert store.latest_snapshot(2) is None


def test_old_snapshots_are_pruned(tmp_path):
    store = Store(tmp_path / "s.db")
    for i in range(MAX_SNAPSHOTS + 5):
        store.save_snapshot(1, {"newest_match_id": i}, now=i)
    shots = store.snapshots(1, limit=1000)
    assert len(shots) == MAX_SNAPSHOTS
    assert shots[0]["newest_match_id"] == 5


def test_focus_is_set_replaced_and_logged_when_ended(tmp_path):
    store = Store(tmp_path / "s.db")
    assert store.get_focus(1) is None
    store.set_focus(1, {"metric": "deaths", "baseline": 9.0})
    store.set_focus(1, {"metric": "last_hits", "baseline": 150.0})
    assert store.get_focus(1)["metric"] == "last_hits"

    assert store.end_focus(1, {"outcome": "done", "final": 170.0}, now=500) is True
    assert store.get_focus(1) is None
    assert store.end_focus(1, {"outcome": "done"}) is False  # nothing left to end
    past = store.past_focuses(1)
    assert past == [{"metric": "last_hits", "baseline": 150.0, "outcome": "done", "final": 170.0, "ended_at": 500}]


def test_cache_round_trips_and_is_keyed_by_match_and_player(tmp_path):
    store = Store(tmp_path / "s.db")
    assert store.cache_get("detail", 5, 1) is None
    store.cache_put("detail", 5, {"a": [1, 2]}, 1)
    store.cache_put("detail", 5, {"a": [3]}, 2)
    assert store.cache_get("detail", 5, 1) == {"a": [1, 2]}
    assert store.cache_get("detail", 5, 2) == {"a": [3]}
    store.cache_put("detail", 5, {"a": []}, 1)  # overwrite
    assert store.cache_get("detail", 5, 1) == {"a": []}


def test_the_cache_keeps_only_the_newest_entries_of_each_kind(tmp_path, monkeypatch):
    from app import store as store_module

    monkeypatch.setattr(store_module, "MAX_CACHE_PER_KIND", 5)
    store = Store(tmp_path / "s.db")
    for i in range(8):
        store.cache_put("match", i, {"i": i}, 1, now=1000 + i)
    store.cache_put("other", 1, {"keep": True}, 1, now=1)
    assert [store.cache_get("match", i, 1) for i in range(8)] == [None, None, None, {"i": 3}, {"i": 4}, {"i": 5}, {"i": 6}, {"i": 7}]
    assert store.cache_get("other", 1, 1) == {"keep": True}  # another kind is not pruned by this one


def test_the_file_survives_reopening(tmp_path):
    path = tmp_path / "deep" / "folder" / "s.db"
    Store(path).save_games(1, [game(0)])
    assert len(Store(path).load_games(1)) == 1


def test_database_lives_in_the_home_folder_unless_overridden(monkeypatch, tmp_path):
    monkeypatch.delenv("DEADLOCK_COACH_DB", raising=False)
    assert default_db_path().name == "coach.db" and default_db_path().parent.name == ".deadlock-coach"
    monkeypatch.setenv("DEADLOCK_COACH_DB", str(tmp_path / "mine.db"))
    assert default_db_path() == tmp_path / "mine.db"
