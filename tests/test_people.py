"""Duos, nemeses and compare: the rules in app/people.py and the two routes in app/routes/people.py. The API is always faked."""

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import deps, people
from app.deps import current_owner
from app.main import app, get_source
from app.routes import people as people_routes
from tests.fixtures import HERO_A, HERO_B, FakeSource, game, history

ME = 22202
FRIEND = 777
STRANGER = 888


@pytest.fixture(autouse=True)
def fresh_caches():
    people_routes.clear_caches()
    yield
    people_routes.clear_caches()
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


# --- the rules, without a server --------------------------------------------------------------------------------------


def results(n: int, wins: set[int]) -> dict[int, bool]:
    """Match ids 1..n; you won the ones listed in `wins`."""
    return {i: i in wins for i in range(1, n + 1)}


def mate(mate_id, ids, wins=None, played=None):
    ids = list(ids)
    return {"mate_id": mate_id, "matches": ids, "matches_played": played if played is not None else len(ids),
            "wins": wins if wins is not None else 0}


def test_wilson_range_is_sensible():
    low, high = people.wilson(8, 8)
    assert 0.6 < low < 0.7 and high == pytest.approx(1.0, abs=1e-9)
    low, high = people.wilson(50, 100)
    assert low < 0.5 < high and high - low < 0.21
    assert people.wilson(0, 0) is None and people.wilson(5, 4) is None


def test_only_normal_matchmaking_games_count_towards_your_record():
    rows = [game(0), game(1, game_mode=2), game(2, match_mode=99), game(3), "junk", {"match_id": "x"}, game(4, match_id=None)]
    got = people.results_by_match(rows)
    assert set(got) == {1000, 1003}
    assert got[1000] is True and got[1003] is False  # i even wins in the fixtures


def test_a_duo_needs_five_games_together():
    res = results(30, set(range(1, 31, 2)))
    few = mate(5, range(1, 5))  # four games
    enough = mate(6, range(1, 6))  # five games
    out = people.build_duos([few, enough], res, me=ME)
    assert [d["account_id"] for d in out["duos"]] == [6]


def test_your_record_without_a_duo_leaves_their_games_out():
    # 20 games; you won 1..10 and lost 11..20. With the duo (games 1..8): 8 wins. Without them: 2 wins in 12 games.
    res = results(20, set(range(1, 11)))
    (duo,) = people.build_duos([mate(5, range(1, 9))], res, me=ME)["duos"]
    assert (duo["games"], duo["wins"], duo["win_rate"]) == (8, 8, 1.0)
    assert (duo["solo_games"], duo["solo_win_rate"]) == (12, round(2 / 12, 4))
    assert duo["gap_points"] == round((1.0 - 2 / 12) * 100)
    assert duo["clear"] is True and duo["small_sample"] is True and duo["basis"] == "history"


def test_a_gap_that_could_be_chance_is_not_called_clear():
    res = results(40, set(range(1, 41, 2)))  # 50% overall
    # 6 games together, 4 won; without them 16 of 34... close to the same rate
    wins_together = {1, 3, 5, 7}
    ids = [1, 3, 5, 7, 2, 4]
    (duo,) = people.build_duos([mate(5, ids)], res, me=ME)["duos"]
    assert duo["wins"] == len(wins_together & set(ids)) and duo["clear"] is False


def test_no_solo_record_when_you_have_too_few_games_without_them():
    res = results(8, {1, 2, 3, 4, 5})
    (duo,) = people.build_duos([mate(5, range(1, 7))], res, me=ME)["duos"]  # 6 together, 2 without
    assert duo["solo_win_rate"] is None and duo["gap_points"] is None and duo["clear"] is None and duo["solo_games"] == 2


def test_without_a_match_list_the_totals_are_used_and_there_is_no_solo_comparison():
    row = {"mate_id": 5, "matches_played": 12, "wins": 9}
    (duo,) = people.build_duos([row], {}, me=ME)["duos"]
    assert (duo["games"], duo["wins"], duo["basis"]) == (12, 9, "totals")
    assert duo["solo_win_rate"] is None and duo["solo_games"] is None and duo["clear"] is None


def test_games_the_history_cannot_see_do_not_count_as_games_together():
    res = results(10, {1, 2, 3})
    row = mate(5, [1, 2, 3, 4, 5, 6, 500, 501, 502, 503], played=10, wins=9)  # 4 of the listed games are not in your history
    (duo,) = people.build_duos([row], res, me=ME)["duos"]
    assert duo["games"] == 6 and duo["wins"] == 3  # counted from the games both lists agree on


@pytest.mark.parametrize(
    "bad",
    [
        None, "x", 5, [], {},
        {"mate_id": ME, "matches_played": 9, "wins": 5},  # yourself
        {"mate_id": 0, "matches_played": 9, "wins": 5},
        {"mate_id": 4_294_967_296, "matches_played": 9, "wins": 5},
        {"mate_id": True, "matches_played": 9, "wins": 5},
        {"mate_id": 5, "matches_played": 9, "wins": 12},  # more wins than games
        {"mate_id": 5, "matches_played": -1, "wins": 0},
        {"mate_id": 5, "matches_played": "many", "wins": 3},
        {"mate_id": 5, "matches_played": 9},
    ],
)
def test_malformed_teammate_rows_are_skipped(bad):
    assert people.build_duos([bad], {}, me=ME)["duos"] == []


def test_numbers_that_arrive_as_text_or_whole_floats_are_accepted():
    row = {"mate_id": "5", "matches_played": "8.0".split(".")[0], "wins": 6.0}
    (duo,) = people.build_duos([row], {}, me=ME)["duos"]
    assert duo["account_id"] == 5 and duo["games"] == 8 and duo["wins"] == 6


def test_only_the_five_most_played_duos_are_listed_and_the_rest_are_counted():
    rows = [{"mate_id": 100 + i, "matches_played": 5 + i, "wins": 3} for i in range(8)]
    out = people.build_duos(rows, {}, me=ME)
    assert [d["games"] for d in out["duos"]] == [12, 11, 10, 9, 8] and out["more"] == 3


def test_a_saved_teammate_carries_a_tag():
    out = people.build_duos([{"mate_id": 5, "matches_played": 9, "wins": 5}], {}, me=ME,
                            saved={5: {"group": "friend", "nickname": "Sam", "name": "Sam B", "avatar": None}})
    assert out["duos"][0]["saved"]["group"] == "friend"
    assert people.build_duos([{"mate_id": 6, "matches_played": 9, "wins": 5}], {}, me=ME, saved={5: {}})["duos"][0]["saved"] is None


def test_samples_under_twenty_games_are_labelled_small():
    rows = [{"mate_id": 1, "matches_played": 19, "wins": 10}, {"mate_id": 2, "matches_played": 20, "wins": 10}]
    got = {d["account_id"]: d["small_sample"] for d in people.build_duos(rows, {}, me=ME)["duos"]}
    assert got == {1: True, 2: False}


def test_a_nemesis_needs_eight_games_and_a_win_rate_under_forty_percent():
    rows = [
        {"enemy_id": 1, "matches_played": 7, "wins": 0},   # too few games
        {"enemy_id": 2, "matches_played": 8, "wins": 3},   # 37.5%: yes
        {"enemy_id": 3, "matches_played": 10, "wins": 4},  # exactly 40%: no
        {"enemy_id": 4, "matches_played": 10, "wins": 5},  # even: no
        {"enemy_id": 5, "matches_played": 12, "wins": 3},  # 25%: yes
    ]
    out = people.build_nemeses(rows, me=ME)["nemeses"]
    assert [n["account_id"] for n in out] == [5, 2]  # most games lost first
    assert (out[0]["games"], out[0]["wins"], out[0]["losses"]) == (12, 3, 9)


def test_only_three_nemeses_are_listed_and_malformed_rows_are_skipped():
    rows = [{"enemy_id": 10 + i, "matches_played": 10 + i, "wins": 1} for i in range(5)]
    rows += [None, "x", {"enemy_id": ME, "matches_played": 20, "wins": 0}, {"enemy_id": 9, "matches_played": 5, "wins": 9}]
    out = people.build_nemeses(rows, me=ME)
    assert len(out["nemeses"]) == 3 and out["more"] == 2
    assert [n["games"] for n in out["nemeses"]] == [14, 13, 12]


def test_names_are_looked_up_only_for_people_who_have_none_saved():
    duos = [{"account_id": 1}, {"account_id": 2}]
    nem = [{"account_id": 2}, {"account_id": 3}]
    saved = {1: {"name": "Ann"}, 3: {"nickname": None, "name": None}}
    assert people.wanted_profiles(duos, nem, saved) == [2, 3]


def grades(**points):
    return {"grades": [{"key": k, "label": k.title(), "grade": "AB"[0] if v >= 3 else "C", "points": v, "you_fmt": f"{v}", "expected_fmt": "2",
                        "note": None, "delta_pct": 0.1, **({"kind": "result"} if k == "record" else {})} for k, v in points.items()],
            "overall": {"grade": "B", "points": 2.5}, "stats": {"games": 40}}


def test_compare_rows_line_up_skills_first_and_the_win_record_last():
    a = grades(record=3, deaths=1, last_hits=4)
    b = grades(deaths=2, record=3, assists=2)
    rows = people.compare_cards(a, b)
    assert [r["key"] for r in rows] == ["deaths", "last_hits", "assists", "record"]
    by = {r["key"]: r for r in rows}
    assert by["deaths"]["better"] == "b" and by["record"]["better"] == "even"
    assert by["last_hits"]["b"] is None and by["last_hits"]["better"] is None  # one side has no line: nobody wins it
    assert by["record"]["result"] is True


def test_shared_heroes_are_the_ones_both_have_cards_for():
    def card(hero_id, games, grade="B"):
        return {"hero": {"hero_id": hero_id, "name": f"H{hero_id}", "icon": None}, "stats": {"games": games, "win_rate": 0.5},
                "overall": {"grade": grade}}
    a = [card(1, 30), card(2, 10), card(3, 5)]
    b = [card(2, 25), card(3, 2), card(9, 40)]
    out = people.compare_heroes(a, b)
    assert [h["hero_id"] for h in out] == [2, 3] and out[0]["a"]["games"] == 10 and out[0]["b"]["games"] == 25


def test_the_rank_note_appears_only_when_ranks_differ():
    assert people.rank_note("Oracle 3", "Oracle 3", "A", "B") is None
    note = people.rank_note("Oracle 3", "Ritualist 3", "Sam", "Mira")
    assert "Sam is Oracle 3" in note and "own rank" in note
    assert "own rank" in people.rank_note(None, "Oracle 3", "Sam", "Mira")


# --- the routes ---------------------------------------------------------------------------------------------------------


class PeopleSource(FakeSource):
    """FakeSource with different data per account, and a log of every upstream call."""

    def __init__(self, *, mates=None, enemies=None, histories=None, ranks_by=None, profiles=None, mate_error=None,
                 enemy_error=None, history_error_for=None, rank_error_for=None, **kw):
        super().__init__(**kw)
        self.calls: list[tuple] = []
        self._mates = mates if mates is not None else []
        self._enemies = enemies if enemies is not None else []
        self._histories = histories or {}
        self._ranks_by = ranks_by or {}
        self._profiles = profiles or {}
        self._mate_error, self._enemy_error = mate_error, enemy_error
        self._history_error_for = history_error_for or {}
        self._rank_error_for = rank_error_for or {}

    def count(self, kind: str) -> int:
        return sum(1 for c in self.calls if c[0] == kind)

    async def mate_stats(self, account_id, *, same_party):
        self.calls.append(("mate", account_id, same_party))
        if self._mate_error:
            raise self._mate_error
        return self._mates

    async def enemy_stats(self, account_id):
        self.calls.append(("enemy", account_id))
        if self._enemy_error:
            raise self._enemy_error
        return self._enemies

    async def rank(self, account_id):
        self.calls.append(("rank", account_id))
        if account_id in self._rank_error_for:
            raise self._rank_error_for[account_id]
        return self._ranks_by.get(account_id, self._rank)

    async def match_history(self, account_id):
        self.calls.append(("history", account_id))
        if account_id in self._history_error_for:
            raise self._history_error_for[account_id]
        return self._histories.get(account_id, self._hist)

    async def player_hero_stats(self, account_id):
        self.calls.append(("hero_stats", account_id))
        return self._hero_stats

    async def profile(self, account_id):
        self.calls.append(("profile", account_id))
        return self._profiles.get(account_id, {"name": f"Player {account_id}", "avatar": "https://avatars.example/x.jpg"})

    async def baseline(self, **kwargs):
        self.calls.append(("baseline", kwargs["min_badge"]))
        return await super().baseline(**kwargs)

    async def heroes(self):
        self.calls.append(("heroes",))
        return await super().heroes()

    async def ranks(self):
        self.calls.append(("ranks",))
        return await super().ranks()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def as_owner(owner: str):
    app.dependency_overrides[current_owner] = lambda: owner


def save(account_id, group="friend", nickname=None, name=None):
    """Save a player for whoever the test is currently acting as (saved players belong to one person each)."""
    owner = app.dependency_overrides.get(current_owner, lambda: "local")()
    deps._store.save_favorite(account_id, group=group, nickname=nickname, name=name, avatar=None, owner=owner)


MATES = [{"mate_id": FRIEND, "matches": [1000 + i for i in range(0, 16, 2)], "matches_played": 8, "wins": 8}]
ENEMIES = [{"enemy_id": STRANGER, "matches": list(range(10)), "matches_played": 12, "wins": 3}]


def test_the_people_page_lists_duos_and_nemeses(client):
    src = use(PeopleSource(mates=MATES, enemies=ENEMIES, profiles={FRIEND: {"name": "Sam", "avatar": "https://a.example/s.png"}}))
    body = client.get(f"/api/people/{ME}").json()
    (duo,) = body["duos"]
    assert duo["account_id"] == FRIEND and duo["name"] == "Sam" and duo["avatar"] == "https://a.example/s.png"
    assert (duo["games"], duo["wins"], duo["win_rate"]) == (8, 8, 1.0)
    assert duo["solo_games"] == 32 and duo["solo_win_rate"] == 0.375 and duo["gap_points"] == 62 and duo["clear"] is True
    (enemy,) = body["nemeses"]
    assert (enemy["games"], enemy["wins"], enemy["losses"]) == (12, 3, 9)
    assert body["overall"] == {"games": 40, "wins": 20, "win_rate": 0.5} and body["history_seen"] is True
    assert body["rules"]["min_duo_games"] == 5 and body["duos_unavailable"] is None
    assert src.count("mate") == 1 and src.count("enemy") == 1 and src.count("history") == 1


def test_a_second_visit_does_not_ask_for_the_same_names_again(client):
    src = use(PeopleSource(mates=MATES, enemies=ENEMIES))
    client.get(f"/api/people/{ME}")
    assert src.count("profile") == 2
    client.get(f"/api/people/{ME}")
    assert src.count("profile") == 2  # both names were kept


def test_a_saved_player_is_ticked_and_named_from_the_saved_list_without_a_lookup(client):
    save(FRIEND, nickname="Sammy", name="Sam B")
    src = use(PeopleSource(mates=MATES))
    (duo,) = client.get(f"/api/people/{ME}").json()["duos"]
    assert duo["saved"] == {"group": "friend"} and duo["name"] == "Sammy"
    assert src.count("profile") == 0


def test_the_party_switch_reaches_the_api(client):
    src = use(PeopleSource(mates=MATES))
    client.get(f"/api/people/{ME}")
    client.get(f"/api/people/{ME}?party=false")
    assert [c[2] for c in src.calls if c[0] == "mate"] == [True, False]


def test_the_people_page_reads_only_what_is_asked_and_never_a_live_match(client):
    src = use(PeopleSource(mates=MATES, enemies=ENEMIES))
    client.get(f"/api/people/{ME}")
    assert {c[0] for c in src.calls} <= {"mate", "enemy", "history", "profile"}


def test_one_section_failing_leaves_the_other(client):
    use(PeopleSource(mates=MATES, enemy_error=DeadlockError("boom", code="INTERNAL", status=500)))
    body = client.get(f"/api/people/{ME}").json()
    assert len(body["duos"]) == 1 and body["nemeses"] is None and "isn't answering" in body["nemeses_unavailable"]


def test_a_failed_match_history_falls_back_to_the_totals(client):
    use(PeopleSource(mates=[{"mate_id": FRIEND, "matches_played": 9, "wins": 6}], history_error_for={ME: DeadlockError("x", code="INTERNAL", status=500)}))
    body = client.get(f"/api/people/{ME}").json()
    assert body["duos"][0]["basis"] == "totals" and body["history_seen"] is False


def test_a_private_profile_says_so(client):
    err = DeadlockError("private", code="FORBIDDEN", status=403)
    use(PeopleSource(mate_error=err, enemy_error=err))
    r = client.get(f"/api/people/{ME}")
    assert r.status_code == 403 and "private" in r.json()["detail"]


def test_rate_limiting_stops_the_whole_request(client):
    use(PeopleSource(mate_error=DeadlockError("slow", code="RATE_LIMITED", status=429)))
    assert client.get(f"/api/people/{ME}").status_code == 429


@pytest.mark.parametrize("bad", ["0", "4294967296", "-3", "abc"])
def test_account_ids_are_bounded(client, bad):
    use(PeopleSource())
    assert client.get(f"/api/people/{bad}").status_code == 422
    assert client.get(f"/api/compare?a={bad}&b=5").status_code == 422


def test_a_junk_reply_gives_empty_lists_not_an_error(client):
    use(PeopleSource(mates=[None, "x", {"mate_id": "a"}], enemies=[[], 3]))
    body = client.get(f"/api/people/{ME}").json()
    assert body["duos"] == [] and body["nemeses"] == []


# public mode


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")


def test_in_public_mode_strangers_duos_are_not_shown(client, public):
    use(PeopleSource(mates=MATES))
    as_owner(f"steam:{ME}")
    assert client.get(f"/api/people/{STRANGER}").status_code == 403
    assert client.get(f"/api/people/{ME}").status_code == 200  # your own
    save(STRANGER)
    assert client.get(f"/api/people/{STRANGER}").status_code == 200  # a player you saved
    as_owner("anon:abc")
    assert client.get(f"/api/people/{ME}").status_code == 403  # not signed in, so not yours


# compare


def two_players(**kw):
    low_deaths = [game(i, HERO_A, player_deaths=4, player_kills=9, match_result=0) for i in range(30)]
    low_deaths += [game(30 + i, HERO_B, player_deaths=5) for i in range(12)]
    return PeopleSource(
        histories={ME: history(), FRIEND: low_deaths},
        ranks_by={ME: {"badge": 83}, FRIEND: {"badge": 83}},
        profiles={ME: {"name": "Me", "avatar": "https://a.example/me.png"}, FRIEND: {"name": "Sam", "avatar": "https://a.example/sam.png"}},
        **kw,
    )


def test_compare_lines_the_grades_up_and_names_who_is_further_above_their_own_rank(client):
    save(FRIEND, nickname="Sammy")
    use(two_players())
    body = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert body["a"]["status"] == "ok" and body["b"]["status"] == "ok"
    assert body["a"]["name"] == "Me" and body["b"]["name"] == "Sammy" and body["b"]["nickname"] == "Sammy"
    assert body["a"]["rank"] == body["b"]["rank"] == "Oracle 3" and body["same_rank"] is True and body["rank_note"] is None
    rows = {r["key"]: r for r in body["rows"]}
    assert rows["deaths"]["a"]["grade"] and rows["deaths"]["b"]["grade"]
    assert rows["deaths"]["better"] == "b"  # Sam dies less against the same yardstick
    assert body["rows"][-1]["result"] is True  # the win record is last
    assert body["a"]["overall"]["grade"] and body["b"]["overall"]["grade"]
    assert {h["hero_id"] for h in body["heroes"]} == {HERO_A, HERO_B}


def test_compare_costs_one_baseline_when_both_players_are_at_the_same_rank(client):
    src = use(two_players())
    client.get(f"/api/compare?a={ME}&b={FRIEND}")
    assert {k: src.count(k) for k in ("rank", "history", "hero_stats", "profile", "baseline", "heroes", "ranks")} == {
        "rank": 2, "history": 2, "hero_stats": 2, "profile": 2, "baseline": 1, "heroes": 1, "ranks": 1}


def test_a_repeat_compare_is_free(client):
    src = use(two_players())
    first = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    n = len(src.calls)
    second = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert second == first
    assert len(src.calls) == n  # nothing at all went upstream


def test_comparing_with_another_player_reuses_the_first_players_card(client):
    src = use(two_players())
    client.get(f"/api/compare?a={ME}&b={FRIEND}")
    before = src.count("history")
    client.get(f"/api/compare?a={ME}&b=999")
    assert src.count("history") == before + 1  # only the new player's history was fetched


def test_players_at_different_ranks_get_a_note_and_each_their_own_baseline(client):
    src = use(two_players())
    src._ranks_by[FRIEND] = {"badge": 63}
    body = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert body["same_rank"] is False and "own rank" in body["rank_note"]
    assert sorted(c[1] for c in src.calls if c[0] == "baseline") == [60, 80]


def test_a_player_who_cannot_be_graded_is_explained_and_the_other_still_shown(client):
    use(two_players(rank_error_for={FRIEND: DeadlockError("none", code="NOT_FOUND", status=404)}))
    body = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert body["a"]["status"] == "ok" and body["b"]["status"] == "unavailable"
    assert "no data" in body["b"]["reason"] and body["rows"] is None and body["heroes"] == []


def test_a_player_with_too_few_games_is_explained(client):
    src = two_players()
    src._histories[FRIEND] = [game(i) for i in range(3)]
    use(src)
    body = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert body["b"]["status"] == "unavailable" and "usable game" in body["b"]["reason"]


def test_an_unknown_rank_is_explained(client):
    src = two_players()
    src._ranks_by[FRIEND] = {"badge": 0}
    use(src)
    body = client.get(f"/api/compare?a={ME}&b={FRIEND}").json()
    assert body["b"]["status"] == "unavailable" and "rank is unknown" in body["b"]["reason"]


def test_rate_limiting_fails_the_compare(client):
    use(two_players(rank_error_for={FRIEND: DeadlockError("slow", code="RATE_LIMITED", status=429)}))
    assert client.get(f"/api/compare?a={ME}&b={FRIEND}").status_code == 429


def test_you_cannot_compare_a_player_with_themselves(client):
    use(two_players())
    assert client.get(f"/api/compare?a={ME}&b={ME}").status_code == 422


def test_in_public_mode_compare_needs_a_sign_in_a_saved_player_and_your_own_account(client, public):
    use(two_players())
    url = f"/api/compare?a={ME}&b={FRIEND}"
    as_owner("anon:abc")
    assert client.get(url).status_code == 401
    as_owner(f"steam:{STRANGER}")
    assert client.get(url).status_code == 403  # a is not you
    as_owner(f"steam:{ME}")
    assert client.get(url).status_code == 403  # b is not saved
    save(FRIEND)
    assert client.get(url).status_code == 200


def test_on_a_personal_computer_any_two_players_can_be_compared(client):
    use(two_players())
    assert client.get(f"/api/compare?a={ME}&b={FRIEND}").status_code == 200


# --- the pages ----------------------------------------------------------------------------------------------------------


def _static(name: str) -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_people_scripts_build_no_html_from_api_text():
    for name in ("features/duo.js", "features/compare.js"):
        text = _static(name)
        assert "innerHTML" not in text and "eval(" not in text and "document.write" not in text, name


def test_the_people_tab_has_the_slots_the_scripts_fill(client):
    page = client.get("/").text
    for slot in ("people-duo", "people-compare"):
        assert f'id="{slot}"' in page
    assert "/static/features/people.css" in page and "/static/features/duo.js" in page and "/static/features/compare.js" in page


def test_the_compare_script_uses_the_shared_grade_chip_and_looks_up_no_ids_outside_the_page():
    text = _static("features/compare.js")
    assert "gradeChip" in text and "window.DLC" in text
    assert '$("#pe-' not in text  # the wiring test only knows ids in index.html


def test_the_phone_rules_for_the_comparison_come_after_the_base_rules():
    css = _static("features/people.css")
    assert css.index(".pe-crow {") < css.index("@media (max-width: 720px)")
    assert css.index(".pe-row {") < css.index("@media (max-width: 720px)")
