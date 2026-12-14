import pytest
from fastapi.testclient import TestClient

from app import heatmap as hm
from app import deps, main
from app.main import app, get_source
from tests.fixtures import FakeSource, game, make_match

ME = 22202
BOUNDS = dict(x_min=-1000, x_max=1000, y_min=-2000, y_max=2000, x_resolution=100, y_resolution=100)


def route(health, xs=None, ys=None, slot=0, interval_s=1, **extra):
    """A match_paths block in the layout the API's docs describe: bounds and resolution, then one path per player slot."""
    n = len(health)
    return {**BOUNDS, "interval_s": interval_s, **extra,
            "paths": [{"player_slot": slot, "x_pos": xs or [50] * n, "y_pos": ys or [50] * n, "health": health}]}


def died_at(sample, n=12, start=20):
    """Alive with health `start`, then dead from `sample` on (a real death leaves x and y at 0 while dead)."""
    health = [start if i < sample else 0 for i in range(n)]
    xs = [10 + i if i < sample else 0 for i in range(n)]
    ys = [20 + i if i < sample else 0 for i in range(n)]
    return health, xs, ys


# --------------------------------------------------------------------------- the rank layer


def test_rank_layer_bins_the_128_grid_into_64_cells_and_adds_deaths():
    rows = [
        {"position_x": 0, "position_y": 0, "deaths": 3, "kills": 1, "killer_team": 0},
        {"position_x": 1, "position_y": 1, "deaths": 2, "kills": 0, "killer_team": 1},  # same 2x2 block as the first
        {"position_x": 127, "position_y": 64, "deaths": 5, "kills": 0, "killer_team": 0},
    ]
    layer = hm.rank_layer(rows)
    assert layer["size"] == 64 and layer["domain"] == "grid" and layer["deaths"] == 10
    assert layer["cells"] == [[0, 0, 5], [63, 32, 5]]


def test_rank_layer_ignores_empty_and_malformed_rows():
    rows = [{"position_x": 5, "position_y": 5, "deaths": 0}, {"position_x": "a", "position_y": 1, "deaths": 4}, {"position_x": 2, "deaths": 4}, {}]
    assert hm.rank_layer(rows) is None
    assert hm.rank_layer([]) is None


def test_rank_layer_spreads_unexpected_coordinates_over_their_own_extent():
    layer = hm.rank_layer([
        {"position_x": -5000, "position_y": 100, "deaths": 1},
        {"position_x": 5000, "position_y": 900, "deaths": 1},
    ])
    assert layer["domain"] == "extent"
    assert layer["cells"] == [[0, 0, 1], [63, 63, 1]]


# --------------------------------------------------------------------------- reading one match


def own(paths, **kw):
    return hm.own_deaths(make_match(paths=paths, **kw), ME)


def test_a_death_is_placed_where_the_player_was_just_before_health_hit_zero():
    health, xs, ys = died_at(5)  # health is 0 from sample 5, so the last living sample is 4
    # the API says they died at 4s and the drop shows one sample later, as the docs describe
    r = own(route(health, xs, ys), my_deaths=(4,))
    assert r["status"] == "ok" and r["method"] == "death_details" and r["deaths_listed"] == 1
    assert r["points"] == [[-1000 + 14 / 100 * 2000, -2000 + 24 / 100 * 4000]]  # world = min + pos / resolution * span
    assert r["bounds"] == [-1000, 1000, -2000, 2000]


def test_each_listed_death_takes_its_nearest_unused_drop():
    health = [20, 20, 0, 0, 20, 20, 20, 0, 0, 20, 20, 20]
    xs = [10, 11, 0, 0, 30, 31, 32, 0, 0, 50, 51, 52]
    r = own(route(health, xs), my_deaths=(2, 7))
    assert [p[0] for p in r["points"]] == [-1000 + 11 / 100 * 2000, -1000 + 32 / 100 * 2000]


def test_a_listed_death_with_no_matching_drop_is_skipped_not_invented():
    health, xs, ys = died_at(5)
    r = own(route(health, xs, ys), my_deaths=(4, 10))  # the second death has no drop near it
    assert len(r["points"]) == 1 and r["deaths_listed"] == 2


def test_samples_need_not_be_one_second_apart():
    health, xs, ys = died_at(5)
    r = own(route(health, xs, ys, interval_s=10), my_deaths=(48,))  # sample 5 is at 50s
    assert len(r["points"]) == 1
    r = own(route(health, xs, ys, interval_s=10), my_deaths=(300,))
    assert r["points"] == []


def test_without_an_interval_samples_are_spread_over_the_match():
    health, xs, ys = died_at(5, n=10)
    block = route(health, xs, ys)
    del block["interval_s"]
    r = own(block, my_deaths=(1050,), duration_s=2100)  # 10 samples over 2100s is 210s each, so sample 5 is 1050s
    assert len(r["points"]) == 1


def test_with_no_death_times_the_health_drops_are_used_and_marked_as_inferred():
    health, xs, ys = died_at(5)
    r = own(route(health, xs, ys), death_details=False)
    assert r["method"] == "health_drops" and len(r["points"]) == 1


def test_a_player_who_never_died_has_no_points_even_if_health_dipped():
    health, xs, ys = died_at(5)  # a revive or a dip to zero that is not a death
    r = own(route(health, xs, ys), my_deaths=(), death_details=False)
    assert r["status"] == "ok" and r["points"] == [] and r["method"] == "none"


def test_only_the_matching_player_slot_is_used():
    block = route([20, 0, 0, 20])
    block["paths"].insert(0, {"player_slot": 7, "x_pos": [1, 1, 1, 1], "y_pos": [1, 1, 1, 1], "health": [20, 0, 20, 20]})
    block["paths"][1]["x_pos"] = [60, 0, 0, 61]
    r = own(block, my_deaths=(0,))
    assert r["points"] == [[-1000 + 60 / 100 * 2000, -2000 + 50 / 100 * 4000]]


def test_paths_can_be_a_plain_list_or_a_dict_by_slot_or_inside_the_player():
    entry = route([20, 0, 0, 20])["paths"][0]
    bounds = {k: v for k, v in route([20, 0, 0, 20]).items() if k != "paths"}
    forms = [
        {**bounds, "paths": [entry]},
        {**bounds, "paths": {"0": entry}},
        {**bounds, "players": [entry]},
    ]
    for block in forms:
        assert own(block, my_deaths=(0,))["status"] == "ok", block.keys()
    raw = make_match(my_deaths=(0,))
    raw["match_info"]["players"][0]["match_paths"] = {**bounds, **entry}
    assert hm.own_deaths(raw, ME)["status"] == "ok"


@pytest.mark.parametrize(
    "paths, reason",
    [
        (None, "no_paths"),
        ({"paths": []}, "no_entry_for_player"),
        ({"paths": [{"player_slot": 0, "x_pos": [1], "y_pos": [1]}]}, "unexpected_arrays"),
        ({"paths": [{"player_slot": 0, "x_pos": [1, 2], "y_pos": [1], "health": [5, 5]}]}, "unexpected_arrays"),
        ({"paths": [{"player_slot": 0, "x_pos": ["a"], "y_pos": [1], "health": [5]}]}, "unexpected_arrays"),
        ({"paths": [{"player_slot": 0, "x_pos": [1, 2], "y_pos": [1, 2], "health": [5, 0]}]}, "no_bounds"),
        ({**BOUNDS, "x_max": -5000, "paths": [{"player_slot": 0, "x_pos": [1, 2], "y_pos": [1, 2], "health": [5, 0]}]}, "no_bounds"),
        ({**BOUNDS, "x_resolution": 0, "paths": [{"player_slot": 0, "x_pos": [1, 2], "y_pos": [1, 2], "health": [5, 0]}]}, "no_bounds"),
        ("junk", "no_entry_for_player"),
        (12, "no_entry_for_player"),
    ],
)
def test_matches_that_do_not_look_as_expected_are_unreadable_with_a_reason(paths, reason):
    r = own(paths)
    assert r["status"] == "unreadable" and r["reason"] == reason


def test_unreadable_results_say_which_keys_the_data_had():
    r = own({"something_else": 1, "paths": [{"player_slot": 0, "positions": [[1, 2]]}]})
    assert r["reason"] == "unexpected_arrays" and "positions" in r["keys"] and "something_else" in r["keys"]
    r = hm.own_deaths(make_match(), ME)
    assert r["reason"] == "no_paths" and "match_id" in r["keys"]


def test_a_match_without_the_player_is_unreadable():
    assert hm.own_deaths(make_match(paths=route([5, 5])), 999)["reason"] == "not_in_match"
    assert hm.own_deaths({}, ME)["reason"] == "not_in_match"


@pytest.mark.parametrize("junk", [None, [], "x", {"match_info": 5}, {"match_info": {"players": None}}, {"match_info": {"players": [None, 3]}}])
def test_junk_never_raises(junk):
    assert hm.own_deaths(junk, ME)["status"] == "unreadable"


def test_junk_values_inside_paths_never_raise():
    health = [20, None, 0, 20, True]
    for paths in (route(health), route([None, None]), route([20, 0], xs=[None, None], ys=[None, None])):
        r = own(paths, my_deaths=(1,))
        assert r["status"] in ("ok", "unreadable")


# --------------------------------------------------------------------------- combining matches


def ok_match(*points, method="death_details", bounds=(-1000, 1000, -2000, 2000)):
    return {"status": "ok", "points": [list(p) for p in points], "method": method, "bounds": list(bounds)}


def test_own_layer_puts_world_up_at_the_top_of_the_picture():
    out = hm.own_layer([ok_match((-1000, 2000), (999, -1999))])
    assert out["layer"]["cells"] == [[0, 0, 1], [63, 63, 1]]  # world top-left is cell (0, 0)
    assert out["deaths"] == 2 and out["matches_read"] == 1 and out["matches_unreadable"] == 0


def test_own_layer_adds_matches_and_drops_points_outside_the_map():
    out = hm.own_layer([ok_match((0, 0), (0, 0), (5000, 0)), ok_match((0, 0))])
    assert out["deaths"] == 3 and out["layer"]["cells"] == [[32, 32, 3]]


def test_own_layer_reports_what_could_not_be_read():
    out = hm.own_layer([
        ok_match((0, 0), method="health_drops"),
        {"status": "unreadable", "reason": "no_paths", "keys": ["match_id", "players"]},
        {"status": "unreadable", "reason": "fetch_failed", "keys": []},
        {"status": "unreadable", "reason": "no_paths", "keys": ["match_id"]},
    ])
    assert (out["matches_read"], out["matches_unreadable"], out["inferred"]) == (1, 3, 1)
    assert out["reasons"] == ["fetch_failed", "no_paths"] and out["keys"] == ["match_id", "players"]


def test_own_layer_with_nothing_readable_has_no_layer():
    out = hm.own_layer([{"status": "unreadable", "reason": "no_paths", "keys": []}])
    assert out["layer"] is None and out["deaths"] == 0 and out["matches_read"] == 0
    assert hm.own_layer([])["layer"] is None
    assert hm.own_layer([ok_match()])["layer"] is None  # read fine but they never died


# --------------------------------------------------------------------------- the endpoints


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


KD_ROWS = [{"position_x": 10, "position_y": 20, "deaths": 4, "kills": 3, "killer_team": 0}]
MAP = {"radius": 9000, "images": {"minimap": "https://assets.example/minimap.png"}}


def test_rank_endpoint(client):
    src = use(FakeSource(kd_rows=KD_ROWS, map_data=MAP))
    body = client.get("/api/deathmap/rank", params={"tier": 8, "days": 14}).json()
    assert body["bracket"] == "Oracle" and body["tier"] == 8
    assert body["layer"]["deaths"] == 4 and body["map"] == {"image": "https://assets.example/minimap.png", "radius": 9000}
    call = src.kd_calls[0]
    assert (call["min_badge"], call["max_badge"]) == (80, 89) and call["since_unix"] > 0


def test_rank_endpoint_works_without_a_map_and_drops_unsafe_image_links(client):
    use(FakeSource(kd_rows=KD_ROWS, map_data=None))
    assert client.get("/api/deathmap/rank", params={"tier": 8}).json()["map"] is None
    use(FakeSource(kd_rows=KD_ROWS, map_data={"radius": 1, "images": {"minimap": "javascript:alert(1)"}}))
    assert client.get("/api/deathmap/rank", params={"tier": 8}).json()["map"]["image"] is None


def test_rank_endpoint_errors(client):
    from deadlock_sdk import DeadlockError

    use(FakeSource(kd_error=DeadlockError("slow", code="RATE_LIMITED", status=429)))
    assert client.get("/api/deathmap/rank", params={"tier": 8}).status_code == 429
    assert client.get("/api/deathmap/rank").status_code == 422
    assert client.get("/api/deathmap/rank", params={"tier": 12}).status_code == 422


def save(games):
    main.get_store().save_games(ME, games)


def death_match(match_id, **kw):
    health, xs, ys = died_at(5)
    return make_match(match_id, paths=route(health, xs, ys), my_deaths=(4,), **kw)


def yours(client, **params):
    return client.get("/api/deathmap/yours", params={"account_id": ME, **params})


def test_yours_reads_recent_games_and_reports_counts(client):
    save([game(i) for i in range(5)])
    use(FakeSource(matches={1000 + i: death_match(1000 + i) for i in range(5)}))
    body = yours(client, games=5).json()
    assert body["games_checked"] == 5 and body["matches_read"] == 5 and body["deaths"] == 5
    assert body["layer"]["cells"] and body["matches_unreadable"] == 0


def test_yours_uses_only_the_newest_games_asked_for(client):
    save([game(i) for i in range(10)])  # game(0) is the newest
    src = use(FakeSource(matches={1000 + i: death_match(1000 + i) for i in range(10)}))
    yours(client, games=3)
    assert sorted(src.match_calls) == [1000, 1001, 1002]


def test_yours_can_be_limited_to_one_hero(client):
    save([game(i, hero_id=1 if i % 2 == 0 else 2) for i in range(6)])
    src = use(FakeSource(matches={1000 + i: death_match(1000 + i) for i in range(6)}))
    body = yours(client, games=10, hero_id=2).json()
    assert sorted(src.match_calls) == [1001, 1003, 1005] and body["hero_id"] == 2


def test_yours_skips_games_that_are_not_matchmaking(client):
    save([game(0), game(1, game_mode=2), game(2, match_mode=2)])
    src = use(FakeSource(matches={1000: death_match(1000)}))
    assert yours(client).json()["games_checked"] == 1 and src.match_calls == [1000]


def test_yours_says_so_when_there_is_nothing_saved(client):
    use(FakeSource())
    r = yours(client)
    assert r.status_code == 422 and "Analyse" in r.json()["detail"]
    save([game(0, hero_id=1)])
    r = yours(client, hero_id=2)
    assert r.status_code == 422 and "hero" in r.json()["detail"]


def test_yours_counts_matches_it_could_not_read_and_says_why(client):
    save([game(i) for i in range(4)])
    matches = {1000: death_match(1000), 1001: make_match(1001), 1002: make_match(1002, paths={"paths": []})}  # 1003 is missing
    use(FakeSource(matches=matches))
    body = yours(client, games=4).json()
    assert (body["matches_read"], body["matches_unreadable"]) == (1, 3)
    assert body["reasons"] == ["fetch_failed", "no_entry_for_player", "no_paths"]


def test_yours_caches_each_match_and_waits_before_retrying_a_failure(client):
    save([game(0), game(1), game(2)])
    src = use(FakeSource(matches={1000: death_match(1000), 1002: death_match(1002)}))  # 1001 is not there yet
    yours(client, games=3)
    yours(client, games=3)
    # the failure is remembered for a minute, so a refresh loop does not ask the API for the same missing match again
    assert src.match_calls.count(1000) == 1 and src.match_calls.count(1001) == 1
    deps._store.__dict__["_failed_fetches"].clear()  # a minute later
    yours(client, games=3)
    assert src.match_calls.count(1000) == 1 and src.match_calls.count(1001) == 2


def test_one_odd_match_does_not_sink_the_map(client, monkeypatch):
    save([game(0), game(1), game(2)])
    use(FakeSource(matches={1000 + i: death_match(1000 + i) for i in range(3)}))
    real = hm.own_deaths

    def flaky(raw, account_id):
        if raw["match_info"]["match_id"] == 1001:
            raise RuntimeError("surprise")
        return real(raw, account_id)

    monkeypatch.setattr(hm, "own_deaths", flaky)
    body = yours(client, games=3).json()
    assert (body["matches_read"], body["matches_unreadable"], body["reasons"]) == (2, 1, ["parse_error"])


def test_yours_reads_only_a_few_matches_at_a_time(client):
    import asyncio

    save([game(i) for i in range(12)])
    state = {"now": 0, "peak": 0}

    class Slow(FakeSource):
        async def match_metadata(self, match_id):
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            await asyncio.sleep(0.01)
            state["now"] -= 1
            return await super().match_metadata(match_id)

    use(Slow(matches={1000 + i: death_match(1000 + i) for i in range(12)}))
    assert yours(client, games=12).json()["matches_read"] == 12
    assert 1 < state["peak"] <= main.DEATHMAP_CONCURRENCY
