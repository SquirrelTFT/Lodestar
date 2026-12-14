"""Notes and tags: cleaning, limits, ownership, and what the tags say about how games went."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import deps, notes
from app.deps import current_owner, get_store
from app.main import app
from tests.fixtures import game, history

ME = 22202
STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def store():
    return get_store()


def as_owner(name: str):
    app.dependency_overrides[current_owner] = lambda: name


def put(client, scope="match", target_id=1001, account_id=ME, tags=(), body="", **extra):
    payload = {"scope": scope, "target_id": target_id, "account_id": account_id, "tags": list(tags), "body": body, **extra}
    return client.put("/api/notes", json=payload)


def saved(store, games=None):
    """The 40 games of the test history: even numbered ones are won, odd ones lost (an even 50 per cent)."""
    store.save_games(ME, games or history())


def tag_games(client, tag, numbers):
    for i in numbers:
        r = put(client, target_id=1000 + i, tags=[tag])
        assert r.status_code == 200, r.text


def analysis(client, account_id=ME):
    return client.get("/api/notes/summary", params={"account_id": account_id}).json()["analysis"]


# --------------------------------------------------------------------------- cleaning


def test_whitespace_of_every_kind_becomes_single_spaces():
    assert notes.clean_text("  lost\tthe\n\nlane   early  ") == "lost the lane early"


def test_control_and_invisible_characters_are_dropped():
    # NUL, escape, a zero width space, and a right-to-left override that could make text read backwards
    assert notes.clean_text("a\x00b\x1bc​d‮e") == "abcde"


def test_something_that_is_not_text_is_empty():
    assert notes.clean_text(None) == "" and notes.clean_text(12) == ""


def test_the_text_limit_is_counted_after_cleaning_and_is_exact(client):
    assert put(client, body="x" * 500).status_code == 200
    too_long = put(client, body="x" * 501)
    assert too_long.status_code == 422 and "500 characters" in too_long.json()["detail"] and "501" in too_long.json()["detail"]
    # whitespace that collapses away does not count against the limit
    assert put(client, body="x" * 450 + " " * 100 + "y" * 40).status_code == 200


def test_the_request_itself_cannot_be_enormous(client):
    assert put(client, body="x" * 4001).status_code == 422
    assert put(client, tags=["a"] * 41).status_code == 422


def test_text_is_stored_as_plain_text_and_cleaned(client):
    saved_note = put(client, body="<img src=x onerror=1>\x00 bad\n lane").json()["note"]
    assert saved_note["body"] == "<img src=x onerror=1> bad lane"  # kept as text; the page only ever shows it as text


# --------------------------------------------------------------------------- tags


def test_tags_are_lower_cased_trimmed_and_not_repeated(client):
    note = put(client, tags=["Tilted", " tilted ", "BAD  LANE"]).json()["note"]
    assert note["tags"] == ["tilted", "bad lane"]


def test_up_to_six_tags_with_three_of_your_own(client):
    ok = put(client, tags=["tilted", "tired", "smurf", "pocket pick", "late game", "carried"])
    assert ok.status_code == 200 and len(ok.json()["note"]["tags"]) == 6
    seven = put(client, tags=["tilted", "tired", "smurf", "good lane", "bad lane", "bad team", "good team"])
    assert seven.status_code == 422 and "at most 6 tags" in seven.json()["detail"]


def test_a_fourth_tag_of_your_own_is_refused(client):
    r = put(client, tags=["one", "two", "three", "four"])
    assert r.status_code == 422 and "3 tags of your own" in r.json()["detail"]
    # a custom tag spelled like a listed one is the listed one, so it does not use up a custom place
    assert put(client, tags=["Tilted", "one", "two", "three"]).status_code == 200


def test_a_tag_can_be_twenty_characters_not_twenty_one(client):
    assert put(client, tags=["a" * 20]).status_code == 200
    r = put(client, tags=["a" * 21])
    assert r.status_code == 422 and "20 characters" in r.json()["detail"]


def test_blank_tags_are_ignored(client):
    note = put(client, tags=["", "   ", "tired"]).json()["note"]
    assert note["tags"] == ["tired"]


# --------------------------------------------------------------------------- round trips and ids


def test_a_note_round_trips_and_updates(client):
    first = put(client, tags=["tired"], body="long day").json()
    assert first["removed"] is False and first["total"] == 1
    got = client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()
    assert got["note"]["tags"] == ["tired"] and got["note"]["body"] == "long day"
    assert got["tag_list"][0] == "tilted" and got["limits"]["body"] == 500
    put(client, tags=["tilted"], body="actually tilted")
    again = client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["note"]
    assert again["tags"] == ["tilted"] and again["body"] == "actually tilted"
    assert client.get("/api/notes/summary").json()["total"] == 1  # an update is not a second note


def test_a_note_can_be_deleted(client):
    put(client, tags=["tired"])
    r = client.delete("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME})
    assert r.status_code == 200 and r.json()["removed"] is True and r.json()["total"] == 0
    assert client.delete("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["removed"] is False
    assert client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["note"] is None


def test_saving_nothing_removes_the_note(client):
    put(client, tags=["tired"], body="x")
    r = put(client, tags=[], body="  \n\t ")
    assert r.status_code == 200 and r.json()["removed"] is True and r.json()["note"] is None
    assert client.get("/api/notes/summary").json()["notes"] == []
    assert put(client, target_id=77, tags=[], body="").json()["removed"] is True  # nothing there to remove: still fine


def test_a_match_note_is_kept_for_each_player_you_looked_at_it_as(client):
    put(client, account_id=ME, tags=["tired"])
    put(client, account_id=ME + 1, tags=["smurf"])
    mine = client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["note"]
    theirs = client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME + 1}).json()["note"]
    assert mine["tags"] == ["tired"] and theirs["tags"] == ["smurf"]


def test_a_player_note_ignores_a_viewing_account(client):
    put(client, scope="player", target_id=555, account_id=0, tags=["smurf"], body="plays on two accounts")
    r = client.get("/api/notes", params={"scope": "player", "target_id": 555})
    assert r.json()["note"]["body"] == "plays on two accounts" and r.json()["note"]["account_id"] is None


@pytest.mark.parametrize(
    "payload, status",
    [
        ({"scope": "team", "target_id": 1, "account_id": 1}, 422),
        ({"scope": "match", "target_id": 0, "account_id": 1}, 422),
        ({"scope": "match", "target_id": 2**63, "account_id": 1}, 422),
        ({"scope": "match", "target_id": 2**63 - 1, "account_id": 1}, 200),
        ({"scope": "match", "target_id": 5, "account_id": 0}, 422),  # needs whose side of the match
        ({"scope": "match", "target_id": 5, "account_id": 4_294_967_296}, 422),
        ({"scope": "player", "target_id": 0}, 422),
        ({"scope": "player", "target_id": 4_294_967_295}, 200),
        ({"scope": "player", "target_id": 4_294_967_296}, 422),
        ({"scope": "player", "target_id": -3}, 422),
    ],
)
def test_ids_are_bounded(client, payload, status):
    r = client.put("/api/notes", json={"tags": ["tired"], **payload})
    assert r.status_code == status, r.text


def test_reading_and_deleting_check_the_ids_too(client):
    assert client.get("/api/notes", params={"scope": "match", "target_id": 5}).status_code == 422  # no player
    assert client.get("/api/notes", params={"scope": "player", "target_id": 4_294_967_296}).status_code == 422
    assert client.delete("/api/notes", params={"scope": "match", "target_id": 0, "account_id": 1}).status_code == 422
    assert client.get("/api/notes/summary", params={"account_id": 0}).status_code == 422
    assert client.get("/api/notes/summary", params={"account_id": 4_294_967_296}).status_code == 422


# --------------------------------------------------------------------------- whose notes they are


def test_nobody_can_read_change_or_delete_anyone_elses_notes(client):
    as_owner("steam:111")
    put(client, tags=["tilted"], body="alice's secret")
    put(client, scope="player", target_id=9, account_id=0, body="alice on 9")
    as_owner("anon:other")
    assert client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["note"] is None
    summary = client.get("/api/notes/summary", params={"account_id": ME}).json()
    assert summary["notes"] == [] and summary["total"] == 0
    assert client.delete("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["removed"] is False
    put(client, tags=["tired"], body="bob's own note for the same match")  # the same key, a different owner
    as_owner("steam:111")
    note = client.get("/api/notes", params={"scope": "match", "target_id": 1001, "account_id": ME}).json()["note"]
    assert note["body"] == "alice's secret" and note["tags"] == ["tilted"]
    assert client.get("/api/notes/summary").json()["total"] == 2


def test_the_cap_is_per_person_and_only_blocks_new_notes(client, monkeypatch):
    monkeypatch.setattr(notes, "MAX_NOTES_PER_OWNER", 3)
    as_owner("steam:111")
    for match_id in (1, 2, 3):
        assert put(client, target_id=match_id, tags=["tired"]).status_code == 200
    full = put(client, target_id=4, tags=["tired"])
    assert full.status_code == 409 and "Remove some" in full.json()["detail"]
    assert put(client, target_id=2, tags=["smurf"]).status_code == 200  # changing one you have is still fine
    as_owner("steam:222")
    assert put(client, target_id=4, tags=["tired"]).status_code == 200  # someone else's count is their own
    as_owner("steam:111")
    client.delete("/api/notes", params={"scope": "match", "target_id": 1, "account_id": ME})
    assert put(client, target_id=4, tags=["tired"]).status_code == 200  # room again after a removal


def test_deleting_all_of_a_persons_data_leaves_nothing_behind(client, store):
    as_owner("steam:111")
    put(client, tags=["tired"])
    put(client, scope="player", target_id=9, body="x")
    as_owner("steam:222")
    put(client, tags=["tilted"])
    purge = getattr(store, "purge_owner", None)
    if purge is not None:
        purge("steam:111")
    else:  # the sessions branch adds the store's own purge; until then the notes module has a direct one
        notes.purge_notes(store, "steam:111")
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM notes WHERE owner = 'steam:111'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM notes WHERE owner = 'steam:222'").fetchone()[0] == 1


def test_the_notes_table_is_registered_for_the_stores_own_cleanup():
    from app import store as store_module

    assert "notes" in store_module.EXTRA_TABLES and "owner" in store_module.EXTRA_TABLES["notes"]


def test_the_summary_lists_the_newest_first_and_at_most_fifty(client, store):
    for n in range(1, 56):
        notes.put_note(store, "local", "match", n, ME, ["tired"], "", now=1000 + n)
    summary = client.get("/api/notes/summary").json()
    assert summary["total"] == 55 and len(summary["notes"]) == 50
    assert summary["notes"][0]["target_id"] == 55 and summary["notes"][-1]["target_id"] == 6
    assert summary["analysis"] is None  # no account asked about


# --------------------------------------------------------------------------- what the tags say


def test_wilson_range_widens_when_there_are_few_games():
    low, high = notes.wilson_interval(7, 9)
    assert low == pytest.approx(0.45, abs=0.01) and high == pytest.approx(0.94, abs=0.01)
    wide = notes.wilson_interval(70, 90)
    assert wide[1] - wide[0] < high - low
    assert notes.wilson_interval(0, 0) == (0.0, 1.0)
    assert notes.wilson_interval(5, 5)[1] == 1.0


def test_a_tag_on_enough_games_is_compared_with_your_overall_record(client, store):
    saved(store)  # 40 games, 20 lost: you lose 50% overall
    tag_games(client, "tilted", [1, 3, 5, 7, 9, 11])  # six games, all lost
    tag_games(client, "warm up", [0, 2, 4, 6, 8])  # five games, all won
    tag_games(client, "tired", [13, 15, 17, 19])  # four games: not enough to say anything
    result = analysis(client)
    assert result["available"] and result["games"] == 40 and result["overall_loss_rate"] == 0.5
    assert result["tagged_matches"] == 15 and result["most_used"] == 6 and result["reason"] is None
    assert [t["tag"] for t in result["tags"]] == ["tilted", "warm up"]  # worst first; "tired" has too few games
    tilted, warm = result["tags"]
    assert (tilted["games"], tilted["lost"], tilted["won"], tilted["loss_rate"]) == (6, 6, 0, 1.0)
    assert tilted["sentence"] == "tilted: lost 6 of 6, you lose 50% overall"
    assert tilted["small_sample"] and tilted["verdict"] == "too_few"
    assert tilted["gap"] == pytest.approx(0.5)
    assert "Only 6 tagged games" in tilted["caution"] and "could be chance" in tilted["caution"]
    assert re.search(r"anywhere from \d+% to 100%", tilted["caution"])
    assert (warm["games"], warm["lost"], warm["loss_rate"]) == (5, 0, 0.0)
    assert warm["sentence"] == "warm up: lost 0 of 5, you lose 50% overall"


def test_win_or_loss_comes_from_the_saved_game_not_from_the_request(client, store):
    saved(store)
    for i in (1, 3, 5, 7, 9):  # all lost in the saved record; the request claims otherwise
        assert put(client, target_id=1000 + i, tags=["great game"], won=True, result="win", match_result=0).status_code == 200
    tag = analysis(client)["tags"][0]
    assert tag["tag"] == "great game" and tag["lost"] == 5 and tag["won"] == 0


def test_with_twenty_or_more_tagged_games_the_page_gives_a_verdict(client, store):
    saved(store)
    for i in range(40):  # a note holds all of a game's tags, so give each game every tag it earns in one save
        tags = ["tilted" if i % 2 else "good lane"] + (["warm up"] if i < 20 else [])
        assert put(client, target_id=1000 + i, tags=tags).status_code == 200
    by_tag = {t["tag"]: t for t in analysis(client)["tags"]}
    assert by_tag["tilted"]["games"] == 20 and by_tag["tilted"]["verdict"] == "loses_more"
    assert not by_tag["tilted"]["small_sample"] and by_tag["tilted"]["caution"] is None
    assert by_tag["good lane"]["verdict"] == "loses_less"
    assert by_tag["warm up"]["games"] == 20 and by_tag["warm up"]["verdict"] == "no_difference"  # 10 won, 10 lost


def test_a_game_that_was_not_a_normal_matchmaking_game_is_left_out(client, store):
    games = history()
    games[1] = game(1, game_mode=2)  # a different mode
    games[3] = game(3, abandoned_time_s=300)  # someone left
    saved(store, games)
    tag_games(client, "tilted", [1, 3, 5, 7, 9, 11])
    result = analysis(client)
    assert result["games"] == 38  # two of the forty are not normal matchmaking games
    assert result["tagged_matches"] == 4 and result["tags"] == []  # games 1 and 3 do not count, so only 5, 7, 9 and 11 do


def test_notes_on_unsaved_games_or_for_another_player_do_not_count(client, store):
    saved(store)
    tag_games(client, "tilted", [1, 3, 5, 7])
    for match_id in (999_001, 999_002, 999_003):  # games that were never saved
        put(client, target_id=match_id, tags=["tilted"])
    put(client, target_id=1009, account_id=ME + 1, tags=["tilted"])  # tagged while looking at someone else's side
    result = analysis(client)
    assert result["tagged_matches"] == 4 and result["tags"] == []
    assert "Not enough tagged games yet" in result["reason"] and "4 tagged games" in result["reason"]
    assert "busiest tag is on 4" in result["reason"] and "needs 5 games" in result["reason"]


def test_one_tagged_game_reads_as_a_game_not_games(client, store):
    saved(store)
    tag_games(client, "tilted", [1])
    assert "1 tagged game " in analysis(client)["reason"]


def test_tags_ordered_by_how_much_worse_than_your_normal_they_go(client, store):
    saved(store)
    tag_games(client, "b", [20, 21, 22, 23, 24, 25])  # 3 lost of 6: no gap
    tag_games(client, "a", [1, 3, 5, 7, 9, 11])  # 6 lost of 6
    tag_games(client, "c", [0, 2, 4, 6, 8, 10])  # 0 lost of 6
    assert [t["tag"] for t in analysis(client)["tags"]] == ["a", "b", "c"]


def test_with_no_saved_games_the_page_says_so(client):
    result = analysis(client)
    assert result["available"] is False and "no saved games" in result["reason"] and result["tags"] == []


def test_in_public_mode_only_your_own_account_can_be_analysed(client, store, monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    saved(store)
    as_owner(f"steam:{ME}")
    tag_games(client, "tilted", [1, 3, 5, 7, 9])
    mine = analysis(client, ME)
    assert mine["available"] and mine["tags"][0]["tag"] == "tilted"
    other = analysis(client, ME + 1)
    assert other["available"] is False and "signed in as" in other["reason"]
    as_owner("anon:visitor")
    visitor = analysis(client, ME)
    assert visitor["available"] is False and visitor["tags"] == []


def test_in_local_mode_any_player_with_saved_games_can_be_analysed(client, store):
    saved(store)
    as_owner("local")
    assert analysis(client)["available"] is True


# --------------------------------------------------------------------------- the page script


def test_the_script_builds_the_page_without_innerhtml():
    source = (STATIC / "features" / "notes.js").read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert banned not in source
    assert 'DLC.hook("match"' in source and 'DLC.register("notes"' in source
    assert "#people-notes" in source


def test_the_styles_follow_the_phone_rules_after_the_base_rules():
    css = (STATIC / "features" / "notes.css").read_text(encoding="utf-8")
    assert "@media (max-width: 720px)" in css
    assert css.index(".nt-chip") < css.index("@media (max-width: 720px)")
    assert "prefers-reduced-motion" in css
    assert not re.search(r"text-transform:\s*uppercase", css)
