import pytest
from fastapi.testclient import TestClient

from app import main
from app import matchdetail as md
from app.heroes import item_index
from app.main import app, get_source
from tests.fixtures import HERO_A, HERO_B, ITEMS_RAW, FakeSource, make_match

ME = 22202
ITEMS = item_index(ITEMS_RAW)
NAMES = {HERO_A: "Abrams", HERO_B: "Haze"}


def parse(raw=None, **kw):
    return md.parse_match(raw or make_match(), ME, hero_names=NAMES, hero_icons={HERO_A: "https://x/a.png"}, items=ITEMS, **kw)


def player(raw, account=ME):
    return next(p for p in raw["match_info"]["players"] if p["account_id"] == account)


# --------------------------------------------------------------------------- the match header


def test_the_result_is_from_your_side_whichever_team_you_were_on():
    assert parse(make_match(my_team=0, winner=0))["won"] is True
    assert parse(make_match(my_team=1, winner=0))["won"] is False
    assert parse(make_match(my_team=1, winner=1))["won"] is True
    raw = make_match()
    raw["match_info"]["winning_team"] = None
    assert parse(raw)["won"] is None


def test_you_and_the_scoreboard():
    d = parse()
    assert d["you"]["hero"] == "Abrams" and d["you"]["icon"] == "https://x/a.png" and d["you"]["you"] is True
    assert d["duration_s"] == 2100 and d["match_id"] == 5000
    board = d["scoreboard"]
    assert len(board) == 12 and [r["team"] for r in board] == [0] * 6 + [1] * 6  # your team first
    assert sum(r["you"] for r in board) == 1
    assert [r["net_worth"] for r in board[:6]] == sorted((r["net_worth"] for r in board[:6]), reverse=True)
    assert board[1]["hero"] == "Haze"


def test_scoreboard_keeps_your_team_first_even_on_team_one():
    d = parse(make_match(my_team=1, winner=1))
    assert [r["team"] for r in d["scoreboard"]] == [1] * 6 + [0] * 6


def test_unknown_hero_ids_get_a_placeholder_name():
    raw = make_match()
    player(raw, 1001)["hero_id"] = 4242
    names = [r["hero"] for r in parse(raw)["scoreboard"]]
    assert "Hero 4242" in names


def test_a_match_without_you_in_it_is_unavailable():
    with pytest.raises(md.MatchUnavailable, match="not in this match"):
        md.parse_match(make_match(), 777, hero_names=NAMES, items=ITEMS)


@pytest.mark.parametrize("raw", [{}, {"match_info": None}, {"match_info": []}, {"match_info": {"players": "x"}}, None])
def test_missing_or_odd_records_are_unavailable_not_a_crash(raw):
    with pytest.raises(md.MatchUnavailable):
        md.parse_match(raw, ME)


def test_left_early_is_reported():
    raw = make_match()
    player(raw)["abandon_match_time_s"] = 900
    d = parse(raw)
    assert d["left_early_at"] == 900 and d["you"]["left_early"] is True
    assert parse()["left_early_at"] is None


# --------------------------------------------------------------------------- souls over time


def test_souls_lines_follow_you_your_teammates_and_the_enemy():
    souls = parse()["souls"]
    assert souls["times"] == [0, 300, 600, 900, 1200, 1500, 1800, 2100]
    assert souls["you"][-1] == 25 * 2100
    assert souls["team"][-1] == 20 * 2100  # the five teammates, not counting you
    assert souls["enemy"][-1] == 22 * 2100
    assert souls["you"][2] == 25 * 600


def test_team_lead_is_the_whole_teams_souls_ahead_or_behind():
    souls = parse()["souls"]
    # your side averages (25 + 5 * 20) / 6, theirs 22: a lead of (125/6 - 22) * 6 = -7 souls per second
    assert souls["lead"][-1] == pytest.approx(-7 * 2100, abs=1)
    assert souls["lead"][0] == 0


def test_a_player_who_left_does_not_tip_the_lead():
    raw = make_match()
    leaver = player(raw, 2003)
    leaver["stats"] = leaver["stats"][:3]  # gone after 600 seconds
    souls = parse(raw)["souls"]
    assert souls["enemy"][-1] == 22 * 2100  # still the average of the five who stayed
    assert souls["lead"][-1] == pytest.approx(-7 * 2100, abs=1)


def test_the_graph_stops_when_you_do():
    raw = make_match()
    player(raw)["stats"] = player(raw)["stats"][:4]
    souls = parse(raw)["souls"]
    assert souls["times"] == [0, 300, 600, 900]
    assert len(souls["you"]) == len(souls["team"]) == len(souls["enemy"]) == len(souls["lead"]) == 4


def test_snapshots_can_use_game_time_s_and_ignore_junk_rows():
    raw = make_match()
    me = player(raw)
    me["stats"] = [{"game_time_s": 0, "net_worth": 0}, {"game_time_s": 300, "net_worth": 7000}, {"net_worth": 5}, {"time_stamp_s": -5, "net_worth": 1},
                   {"time_stamp_s": 600, "net_worth": None}, "junk", {"time_stamp_s": 900, "net_worth": True}]
    souls = parse(raw)["souls"]
    assert souls["times"] == [0, 300] and souls["you"] == [0, 7000]


def test_no_souls_graph_without_enough_snapshots():
    for stats in (False,):
        d = parse(make_match(stats=stats))
        assert d["souls"] is None and any("souls over time" in n for n in d["notes"])
    raw = make_match()
    player(raw)["stats"] = player(raw)["stats"][:1]
    assert parse(raw)["souls"] is None


def test_other_players_can_lack_snapshots():
    raw = make_match()
    for p in raw["match_info"]["players"]:
        if p["account_id"] != ME:
            p.pop("stats")
    souls = parse(raw)["souls"]
    assert souls["you"][-1] == 25 * 2100 and souls["team"][-1] is None and souls["lead"][-1] is None


# --------------------------------------------------------------------------- deaths and items


def test_death_times_sorted():
    assert parse(make_match(my_deaths=(1500, 410, 905)))["deaths"] == [410, 905, 1500]


def test_deaths_are_unknown_not_zero_when_the_api_does_not_say():
    d = parse(make_match(death_details=False))
    assert d["deaths"] is None and any("when you died" in n for n in d["notes"])
    raw = make_match()
    player(raw)["death_details"] = []
    assert parse(raw)["deaths"] is None  # you died 3 times, so an empty list means "not recorded"


def test_no_deaths_is_a_real_answer():
    d = parse(make_match(my_deaths=()))
    assert d["deaths"] == [] and not any("when you died" in n for n in d["notes"])


def test_item_timeline_names_the_purchases_in_order():
    items = parse()["items"]
    assert [(i["name"], i["t"], i["sold_t"]) for i in items] == [("Basic Magazine", 40, None), ("Extra Charge", 320, None), ("Fleetfoot", 700, 1500)]
    assert items[0]["tier"] == 1 and items[2]["slot"] == "vitality"


def test_purchases_that_cannot_be_named_are_counted_and_disclosed():
    d = parse(make_match(my_items=((103, 40, 0), (999, 50, 0), (998, 60, 0))))
    assert [i["name"] for i in d["items"]] == ["Basic Magazine"] and d["items_unnamed"] == 2
    assert any("2 purchases could not be matched" in n for n in d["notes"])


def test_no_item_record_is_disclosed():
    d = parse(make_match(items=False))
    assert d["items"] == [] and any("item purchases" in n for n in d["notes"])


def test_item_timeline_is_capped():
    d = parse(make_match(my_items=tuple((103, t, 0) for t in range(200))))
    assert len(d["items"]) == md.MAX_ITEMS


# --------------------------------------------------------------------------- the endpoint


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def test_endpoint_returns_the_match_from_your_point_of_view(client):
    use(FakeSource(matches={5000: make_match()}))
    body = client.get("/api/match/5000", params={"account_id": ME}).json()
    assert body["you"]["hero"] == "Abrams" and body["won"] is True
    assert body["souls"]["you"][-1] == 52500 and body["deaths"] == [410, 905, 1500]
    assert [i["name"] for i in body["items"]][0] == "Basic Magazine"
    assert body["you"]["icon"] == "https://assets.example/abrams.webp"


def test_endpoint_only_passes_web_icons_on(client):
    evil = [{**ITEMS_RAW[2], "image": "javascript:alert(1)"}, ITEMS_RAW[0]]
    use(FakeSource(matches={5000: make_match()}, items_raw=evil))
    body = client.get("/api/match/5000", params={"account_id": ME}).json()
    by_name = {i["name"]: i for i in body["items"]}
    assert by_name["Basic Magazine"]["icon"] is None  # the javascript: link was dropped
    assert by_name["Extra Charge"]["icon"] == "https://assets.example/i101.png"
    assert all(r["icon"] is None or r["icon"].startswith("https://") for r in body["scoreboard"])


def test_endpoint_caches_a_complete_match(client):
    src = use(FakeSource(matches={5000: make_match()}))
    first = client.get("/api/match/5000", params={"account_id": ME}).json()
    second = client.get("/api/match/5000", params={"account_id": ME}).json()
    assert first == second and src.match_calls == [5000]
    other = client.get("/api/match/5000", params={"account_id": 1001}).json()  # another player's view is its own entry
    assert other["you"]["hero"] == "Haze" and src.match_calls == [5000, 5000]


def test_endpoint_does_not_cache_an_incomplete_record(client):
    src = use(FakeSource(matches={5000: make_match(stats=False)}))
    client.get("/api/match/5000", params={"account_id": ME})
    client.get("/api/match/5000", params={"account_id": ME})
    assert src.match_calls == [5000, 5000]


def test_endpoint_errors(client):
    use(FakeSource(matches={5000: make_match()}))
    r = client.get("/api/match/6000", params={"account_id": ME})
    assert r.status_code == 404 and "no record of that match" in r.json()["detail"]
    r = client.get("/api/match/5000", params={"account_id": 777})
    assert r.status_code == 404 and "not in this match" in r.json()["detail"]
    assert client.get("/api/match/5000").status_code == 422
    assert client.get("/api/match/0", params={"account_id": ME}).status_code == 422
    assert client.get("/api/match/abc", params={"account_id": ME}).status_code == 422


def test_endpoint_still_works_without_item_names(client):
    from deadlock_sdk import DeadlockError

    use(FakeSource(matches={5000: make_match()}, items_error=DeadlockError("x", code="UPSTREAM", status=502)))
    r = client.get("/api/match/5000", params={"account_id": ME})
    # no item names means the purchases are disclosed as unnamed, but the rest of the page still works
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["souls"] is not None
    assert any("could not be matched" in n for n in r.json()["notes"])
