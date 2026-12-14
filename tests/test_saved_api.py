"""Saved players, signing in with Steam, and the checks that keep other websites out. Steam is always faked."""

import urllib.parse
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import main, steamauth
from app import store as store_module
from app.main import app, get_source
from tests.fixtures import FakeSource

ME = 22202
PLAYER = "[U:1:22202]"
STEAM_ID = steamauth.STEAM_ID64_BASE + ME


@pytest.fixture
def client():
    main._attempts = steamauth.LoginAttempts()
    yield TestClient(app)
    app.dependency_overrides.clear()


def put(client, account_id, **body):
    return client.put(f"/api/favorites/{account_id}", json=body)


# --- saved players --------------------------------------------------------------------------------------------------


def test_nothing_is_saved_at_first(client):
    body = client.get("/api/favorites").json()
    assert body["favorites"] == [] and body["limit"] == 200 and body["groups"] == ["friend", "pro", "other"]


def test_saving_a_player_and_listing_them(client):
    reply = put(client, 111, group="pro", nickname="  Mira  ", name="Mira Mirovic", avatar="https://a.example/m.png")
    assert reply.status_code == 200
    (fav,) = reply.json()["favorites"]
    assert fav["account_id"] == 111 and fav["group"] == "pro" and fav["nickname"] == "Mira"
    assert fav["name"] == "Mira Mirovic" and fav["avatar"] == "https://a.example/m.png"
    assert fav["seen_at"] == fav["added_at"]  # saved from their card, so they were just looked at
    assert client.get("/api/favorites").json()["favorites"] == [fav]


def test_saving_again_changes_the_group_and_nickname_and_keeps_the_picture(client):
    put(client, 111, group="pro", nickname="Mira", name="Mira M", avatar="https://a.example/m.png")
    put(client, 111, group="friend", nickname="")
    (fav,) = client.get("/api/favorites").json()["favorites"]
    assert fav["group"] == "friend" and fav["nickname"] is None
    assert fav["name"] == "Mira M" and fav["avatar"] == "https://a.example/m.png"


def test_the_list_is_friends_then_pros_then_the_rest_and_by_name(client):
    put(client, 1, group="other", name="Zoe")
    put(client, 2, group="pro", name="Bo")
    put(client, 3, group="friend", name="Yan")
    put(client, 4, group="friend", name="Al")
    put(client, 5, group="friend", name="Zed", nickname="Ben")  # sorted by what is shown: the nickname
    assert [f["account_id"] for f in client.get("/api/favorites").json()["favorites"]] == [4, 5, 3, 2, 1]


def test_only_web_pictures_and_plain_text_are_kept(client):
    put(client, 7, group="friend", name="Ann\u0007\n", nickname="‮Evil", avatar="javascript:alert(1)")
    (fav,) = client.get("/api/favorites").json()["favorites"]
    assert fav["avatar"] is None
    assert fav["name"] == "Ann"  # the bell character and the line break are gone
    assert fav["nickname"] == "Evil"  # so is the right-to-left override that could make text read backwards


@pytest.mark.parametrize(
    "body",
    [{"group": "enemy"}, {"nickname": "x" * 41}, {"name": "x" * 81}, {"avatar": "https://a.example/" + "x" * 500}],
)
def test_bad_save_requests_are_refused(client, body):
    assert put(client, 5, **body).status_code == 422


@pytest.mark.parametrize("account_id", [0, -4, 4_294_967_296])
def test_account_ids_outside_the_valid_range_are_refused(client, account_id):
    assert put(client, account_id, group="friend").status_code == 422


def test_removing_a_player(client):
    put(client, 9, group="friend")
    reply = client.delete("/api/favorites/9")
    assert reply.status_code == 200 and reply.json()["favorites"] == []
    assert client.delete("/api/favorites/9").status_code == 404


def test_the_limit_is_enforced_but_editing_a_saved_player_is_not_blocked(client, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_FAVORITES", 2)
    assert put(client, 1, group="friend").status_code == 200
    assert put(client, 2, group="friend").status_code == 200
    third = put(client, 3, group="friend")
    assert third.status_code == 409 and "up to" in third.json()["detail"]
    assert put(client, 2, group="pro").status_code == 200
    assert len(client.get("/api/favorites").json()["favorites"]) == 2


def test_an_analysis_keeps_a_saved_players_name_and_picture_current(client):
    app.dependency_overrides[get_source] = lambda: FakeSource()
    put(client, ME, group="friend", name="Old name", avatar="https://a.example/old.png")
    assert client.get("/api/analyze", params={"player": PLAYER}).status_code == 200
    (fav,) = client.get("/api/favorites").json()["favorites"]
    assert fav["name"] == "Test Pilot" and fav["avatar"] == "https://avatars.example/pilot.jpg"
    assert fav["seen_at"] is not None


def test_an_analysis_does_not_save_anyone_by_itself(client):
    app.dependency_overrides[get_source] = lambda: FakeSource()
    client.get("/api/analyze", params={"player": PLAYER})
    assert client.get("/api/favorites").json()["favorites"] == []


# --- signing in -----------------------------------------------------------------------------------------------------


def nonce():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "abc"


def steam_answer(return_to, steam_id=STEAM_ID, **over):
    claimed = f"https://steamcommunity.com/openid/id/{steam_id}"
    params = {
        "openid.ns": steamauth.OPENID_NS,
        "openid.mode": "id_res",
        "openid.op_endpoint": steamauth.STEAM_LOGIN,
        "openid.claimed_id": claimed,
        "openid.identity": claimed,
        "openid.return_to": return_to,
        "openid.response_nonce": nonce(),
        "openid.assoc_handle": "1",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "c2ln",
    }
    params.update(over)
    return params


def start(client):
    """Begin a sign-in and return what Steam would send the browser back with."""
    reply = client.post("/api/auth/steam/start")
    assert reply.status_code == 200
    url = reply.json()["url"]
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    return reply.json(), query["openid.return_to"]


def come_back(client, return_to, params, **kw):
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(return_to).query))["state"]
    return client.get("/auth/steam/callback?" + urllib.parse.urlencode({"state": state, **params}), follow_redirects=False, **kw)


@pytest.fixture
def steam(monkeypatch):
    """Steam says yes to everything, and every question put to it is recorded."""
    asked = []
    monkeypatch.setattr(main, "_verify_with_steam", lambda params: asked.append(params) or True)
    return asked


def test_nobody_is_signed_in_at_first(client):
    assert client.get("/api/me").json() == {"signed_in": False, "error": None}


def test_start_gives_a_steam_address_that_returns_here(client):
    body, return_to = start(client)
    assert body["url"].startswith(steamauth.STEAM_LOGIN) and body["opened"] is False
    assert return_to.startswith("http://testserver/auth/steam/callback?state=")


def test_signing_in_in_the_same_window_ends_back_on_the_home_page(client, steam):
    _, return_to = start(client)
    reply = come_back(client, return_to, steam_answer(return_to))
    assert reply.status_code == 303 and reply.headers["location"] == "/?signed_in=1"
    me = client.get("/api/me").json()
    assert me["signed_in"] is True and me["account_id"] == ME and me["steam_id64"] == STEAM_ID
    assert len(steam) == 1 and steam[0]["openid.claimed_id"].endswith(str(STEAM_ID))


def test_the_desktop_window_opens_steam_in_the_real_browser_and_the_callback_page_says_to_go_back(client, steam, monkeypatch):
    monkeypatch.setenv("LODESTAR_DESKTOP", "1")
    opened = []
    monkeypatch.setattr(main, "_open_browser", lambda url: opened.append(url) or True)
    body, return_to = start(client)
    assert body["opened"] is True and opened == [body["url"]]
    reply = come_back(client, return_to, steam_answer(return_to))
    assert reply.status_code == 200 and "go back to the Lodestar window" in reply.text
    assert client.get("/api/me").json()["signed_in"] is True


def test_a_missing_browser_is_not_a_server_error(client, monkeypatch):
    monkeypatch.setenv("LODESTAR_DESKTOP", "1")
    monkeypatch.setattr(main, "_open_browser", lambda url: (_ for _ in ()).throw(RuntimeError("no browser")))
    assert client.post("/api/auth/steam/start").json()["opened"] is False


def test_an_answer_can_only_be_used_once(client, steam):
    _, return_to = start(client)
    params = steam_answer(return_to)
    assert come_back(client, return_to, params).status_code == 303
    again = come_back(client, return_to, params)
    assert again.status_code == 400 and "expired or was already used" in again.text
    assert len(steam) == 1


def test_an_answer_without_a_state_we_made_is_refused_before_asking_steam(client, steam):
    reply = client.get("/auth/steam/callback?" + urllib.parse.urlencode(steam_answer("http://testserver/auth/steam/callback?state=x")),
                       follow_redirects=False)
    assert reply.status_code == 400 and steam == []
    assert client.get("/api/me").json()["signed_in"] is False


def test_a_forged_identity_is_refused_before_asking_steam(client, steam):
    _, return_to = start(client)
    forged = steam_answer(return_to, **{"openid.claimed_id": "https://evil.example/openid/id/%d" % STEAM_ID})
    reply = come_back(client, return_to, forged)
    assert reply.status_code == 400 and steam == []
    assert client.get("/api/me").json()["signed_in"] is False


def test_an_answer_for_a_different_return_address_is_refused(client, steam):
    _, return_to = start(client)
    reply = come_back(client, return_to, steam_answer("http://testserver/auth/steam/callback?state=someone-else"))
    assert reply.status_code == 400 and steam == []


def test_steam_saying_no_means_not_signed_in_and_the_window_is_told_why(client, monkeypatch):
    monkeypatch.setattr(main, "_verify_with_steam", lambda params: False)
    _, return_to = start(client)
    reply = come_back(client, return_to, steam_answer(return_to))
    assert reply.status_code == 400 and "did not confirm" in reply.text
    me = client.get("/api/me").json()
    assert me["signed_in"] is False and "did not confirm" in me["error"]
    assert client.get("/api/me").json()["error"] is None  # said once


def test_steam_being_unreachable_is_explained(client, monkeypatch):
    def down(params):
        raise steamauth.LoginError("Couldn't reach Steam to confirm the sign-in. Check your connection and try again.")

    monkeypatch.setattr(main, "_verify_with_steam", down)
    _, return_to = start(client)
    reply = come_back(client, return_to, steam_answer(return_to))
    assert reply.status_code == 400 and "reach Steam" in reply.text


def test_cancelling_on_steam(client, steam):
    _, return_to = start(client)
    reply = come_back(client, return_to, {"openid.ns": steamauth.OPENID_NS, "openid.mode": "cancel"})
    assert reply.status_code == 400 and "cancelled" in reply.text and steam == []


def test_the_callback_page_never_echoes_what_it_was_sent(client):
    reply = client.get("/auth/steam/callback?state=%3Cscript%3Ealert(1)%3C/script%3E")
    assert "<script>" not in reply.text


def test_two_copies_of_the_same_openid_value_are_refused(client, steam):
    _, return_to = start(client)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(return_to).query))["state"]
    query = urllib.parse.urlencode({"state": state, **steam_answer(return_to)}) + "&openid.claimed_id=https%3A%2F%2Fevil.example"
    assert client.get("/auth/steam/callback?" + query, follow_redirects=False).status_code == 400
    assert steam == []


def test_signing_out(client, steam):
    _, return_to = start(client)
    come_back(client, return_to, steam_answer(return_to))
    assert client.post("/api/auth/signout").json() == {"signed_in": False}
    assert client.get("/api/me").json()["signed_in"] is False


def test_analysing_the_signed_in_player_fills_in_their_name_and_picture(client, steam):
    app.dependency_overrides[get_source] = lambda: FakeSource()
    _, return_to = start(client)
    come_back(client, return_to, steam_answer(return_to))
    assert client.get("/api/me").json()["name"] is None
    client.get("/api/analyze", params={"player": PLAYER})
    me = client.get("/api/me").json()
    assert me["name"] == "Test Pilot" and me["avatar"] == "https://avatars.example/pilot.jpg"


def test_signing_in_again_as_the_same_account_keeps_the_name(client, steam):
    app.dependency_overrides[get_source] = lambda: FakeSource()
    for _ in range(2):
        _, return_to = start(client)
        come_back(client, return_to, steam_answer(return_to))
        client.get("/api/analyze", params={"player": PLAYER})
    _, return_to = start(client)
    come_back(client, return_to, steam_answer(return_to))
    assert client.get("/api/me").json()["name"] == "Test Pilot"


def test_signing_in_as_someone_else_replaces_the_account(client, steam):
    for steam_id in (STEAM_ID, STEAM_ID + 5):
        _, return_to = start(client)
        come_back(client, return_to, steam_answer(return_to, steam_id))
    assert client.get("/api/me").json()["account_id"] == ME + 5


# --- keeping other websites out -------------------------------------------------------------------------------------


def test_a_request_addressed_to_another_name_is_refused(client):
    reply = client.get("/api/favorites", headers={"host": "evil.example"})
    assert reply.status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "127.0.0.1", "localhost:8000", "LOCALHOST", "[::1]:8000"])
def test_local_names_are_accepted(client, host):
    assert client.get("/api/health", headers={"host": host}).status_code == 200


def test_a_change_sent_from_another_website_is_refused(client):
    reply = client.put("/api/favorites/5", json={"group": "friend"}, headers={"origin": "http://evil.example"})
    assert reply.status_code == 403
    assert client.get("/api/favorites").json()["favorites"] == []
    assert client.post("/api/auth/signout", headers={"origin": "null"}).status_code == 403
    assert client.post("/api/focus", json={}, headers={"origin": "https://evil.example"}).status_code == 403


def test_a_change_from_the_page_itself_is_accepted(client):
    reply = client.put("/api/favorites/5", json={"group": "friend"}, headers={"origin": "http://testserver"})
    assert reply.status_code == 200


def test_reading_is_not_blocked_by_an_origin(client):
    assert client.get("/api/favorites", headers={"origin": "http://evil.example"}).status_code == 200


def test_hosting_can_add_names_or_allow_all(client, monkeypatch):
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "testserver, lodestar.example.com")
    assert client.get("/api/health", headers={"host": "lodestar.example.com"}).status_code == 200
    assert client.get("/api/health", headers={"host": "other.example.com"}).status_code == 400
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "*")
    assert client.get("/api/health", headers={"host": "other.example.com"}).status_code == 200
