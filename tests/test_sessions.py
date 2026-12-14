"""Sessions, owner-scoped data and storage safety, in both modes. Steam and the Deadlock API are always faked."""

import asyncio
import json
import os
import sqlite3
import time
import urllib.parse
from contextlib import closing

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import config, deps, main, session, steamauth
from app import store as store_module
from app.main import app, get_source
from app.store import MAX_FAVORITES, MAX_OWNER_KEYS, Store, register_table
from tests.fixtures import FakeSource
from tests.test_saved_api import steam_answer

SECRET = "k" * 48
ME = 22202
PLAYER = "[U:1:22202]"
OTHER = 99999
STEAM_ID = steamauth.STEAM_ID64_BASE + ME


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    session._last_noted.clear()
    main._attempts = steamauth.LoginAttempts()
    monkeypatch.setattr(main, "_verify_with_steam", lambda params: True)
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.setenv("LODESTAR_SECRET", SECRET)
    monkeypatch.setenv("LODESTAR_PUBLIC_URL", "http://testserver")


@pytest.fixture
def visitor(public):
    """Each call is a different browser with its own cookies."""
    return lambda: TestClient(app)


def use(source=None):
    app.dependency_overrides[get_source] = lambda: source or FakeSource()
    return source


def store() -> Store:
    return deps._store


def owner_of(client) -> str:
    """The owner named inside a client's session cookie."""
    body = client.cookies.get(session.COOKIE).split(".")[0]
    return json.loads(session._unb64(body))["o"]


def fav(client, account_id=111, **body):
    return client.put(f"/api/favorites/{account_id}", json={"group": "friend", **body})


def sign_in(client, account_id=ME):
    """Run a whole Steam sign-in (Steam says yes) and return the callback response."""
    reply = client.post("/api/auth/steam/start")
    assert reply.status_code == 200, reply.text
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(reply.json()["url"]).query))
    return_to = query["openid.return_to"]
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(return_to).query))["state"]
    params = steam_answer(return_to, steamauth.STEAM_ID64_BASE + account_id)
    return client.get("/auth/steam/callback?" + urllib.parse.urlencode({"state": state, **params}), follow_redirects=False)


def cookie_headers(reply):
    return [h for h in reply.headers.get_list("set-cookie") if h.startswith(session.COOKIE + "=")]


# --- the cookie itself ---------------------------------------------------------------------------------------------------


def test_a_personal_computer_has_one_owner_and_hands_out_no_cookies():
    client = TestClient(app)
    reply = fav(client)
    assert reply.status_code == 200 and "set-cookie" not in reply.headers
    assert deps.current_owner.__name__ == "current_owner"
    assert [f["account_id"] for f in store().favorites("local")] == [111]


def test_reading_never_creates_a_session_but_the_first_change_does(visitor):
    client = visitor()
    for path in ("/api/me", "/api/favorites", "/api/health"):
        assert "set-cookie" not in client.get(path).headers
    first = fav(client)
    (header,) = cookie_headers(first)
    lowered = header.lower()
    assert "httponly" in lowered and "samesite=lax" in lowered and "path=/" in lowered and "max-age=2592000" in lowered
    assert "secure" not in lowered  # this test site is http
    assert owner_of(client).startswith("anon:") and len(owner_of(client)) >= len("anon:") + 22
    assert cookie_headers(fav(client, 222)) == []  # a session that is still fresh is left alone


def test_the_cookie_is_secure_when_the_site_is_https(visitor, monkeypatch):
    monkeypatch.setenv("LODESTAR_PUBLIC_URL", "https://lodestar.example")
    (header,) = cookie_headers(fav(visitor()))
    assert "secure" in header.lower()


def test_an_old_session_is_renewed_the_next_time_someone_changes_something(visitor):
    client = visitor()
    owner = session.new_anon_owner()
    client.cookies.set(session.COOKIE, session.seal(session.secret(), "session", {"o": owner}, now=time.time() - 20 * 86400))
    assert cookie_headers(client.get("/api/favorites")) == []  # reading does not renew it
    renewed = cookie_headers(fav(client))
    assert len(renewed) == 1
    body = renewed[0].split(";")[0].split("=", 1)[1].split(".")[0]
    assert json.loads(session._unb64(body))["o"] == owner  # the same person, with a fresh timestamp
    assert json.loads(session._unb64(body))["iat"] > time.time() - 60


def test_a_cookie_edited_to_name_someone_else_is_refused(visitor):
    alice, mallory = visitor(), visitor()
    fav(alice, 111, nickname="Alice's friend")
    body, signature = alice.cookies.get(session.COOKIE).split(".")
    payload = json.loads(session._unb64(body))
    assert payload["o"] == owner_of(alice)
    # Mallory changes the owner inside the cookie to a signed-in account and keeps Alice's signature
    forged = session._b64(json.dumps({**payload, "o": "steam:22202"}, separators=(",", ":")).encode())
    mallory.cookies.set(session.COOKIE, f"{forged}.{signature}")
    assert mallory.get("/api/me").json()["signed_in"] is False
    assert mallory.get("/api/favorites").json()["favorites"] == []
    # and the same signature on Alice's own, unedited body still works
    mallory.cookies.set(session.COOKIE, f"{body}.{signature}")
    assert len(mallory.get("/api/favorites").json()["favorites"]) == 1


def test_a_cookie_signed_with_another_secret_is_refused(visitor):
    client = visitor()
    other = b"z" * 48
    client.cookies.set(session.COOKIE, session.seal(other, "session", {"o": "steam:22202"}))
    assert client.get("/api/me").json()["signed_in"] is False


def test_an_expired_cookie_and_one_from_the_future_are_refused(visitor):
    for made in (time.time() - 31 * 86400, time.time() + 3600):
        client = visitor()
        client.cookies.set(session.COOKIE, session.seal(session.secret(), "session", {"o": "steam:22202"}, now=made))
        assert client.get("/api/me").json()["signed_in"] is False


def test_a_token_made_for_something_else_is_not_a_session(visitor):
    client = visitor()
    state = steamauth.issue_state(session.secret(), "steam:22202")  # a sign-in state, not a session
    client.cookies.set(session.COOKIE, state)
    assert client.get("/api/me").json()["signed_in"] is False


@pytest.mark.parametrize("owner", ["steam:abc", "root", "anon:short", "steam:99999999999", "anon:" + "x" * 80, "local"])
def test_a_validly_signed_cookie_with_a_malformed_owner_is_refused(visitor, owner):
    client = visitor()
    client.cookies.set(session.COOKIE, session.seal(session.secret(), "session", {"o": owner}))
    assert client.get("/api/me").json()["signed_in"] is False


def test_garbage_in_the_cookie_is_just_no_session(visitor):
    client = visitor()
    for junk in ("", "x", "a.b", "a.b.c", "%C3%A9.%C3%A9", "." * 10, "A" * 5000, "e30.e30"):
        client.cookies.clear()
        client.cookies.set(session.COOKIE, junk)
        assert client.get("/api/me").status_code == 200


def test_the_public_site_refuses_to_run_without_a_real_secret(public, monkeypatch):
    monkeypatch.setenv("LODESTAR_SECRET", "too short")
    reply = TestClient(app, raise_server_exceptions=False).put("/api/favorites/111", json={"group": "friend"})
    assert reply.status_code == 500
    with pytest.raises(session.SessionConfigError):
        session.secret()
    monkeypatch.delenv("LODESTAR_SECRET")
    with pytest.raises(session.SessionConfigError):
        session.overlay_key(ME)
    assert session.overlay_key_ok(ME, "anything") is False  # no secret means no key can be right


# --- visitors are kept apart --------------------------------------------------------------------------------------------


def test_two_visitors_do_not_see_each_others_saved_players(visitor):
    alice, bob = visitor(), visitor()
    fav(alice, 111, nickname="Mira")
    fav(bob, 222)
    assert [f["account_id"] for f in alice.get("/api/favorites").json()["favorites"]] == [111]
    assert [f["account_id"] for f in bob.get("/api/favorites").json()["favorites"]] == [222]
    assert bob.delete("/api/favorites/111").status_code == 404  # not in bob's list
    assert len(alice.get("/api/favorites").json()["favorites"]) == 1


def test_the_saved_player_limit_is_per_person(visitor, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_FAVORITES", 3)
    alice, bob = visitor(), visitor()
    for i in range(1, 4):
        assert fav(alice, i).status_code == 200
    assert fav(alice, 4).status_code == 409
    assert fav(bob, 4).status_code == 200  # Alice being full does not stop Bob


def test_small_values_belong_to_one_owner_each(visitor):
    alice, bob = visitor(), visitor()
    fav(alice), fav(bob)
    store().owner_set(owner_of(alice), "plan", {"stat": "deaths"})
    assert store().owner_get(owner_of(alice), "plan") == {"stat": "deaths"}
    assert store().owner_get(owner_of(bob), "plan") is None


def test_the_signed_in_account_is_per_session_not_global(visitor):
    alice, bob = visitor(), visitor()
    assert sign_in(alice).status_code == 303
    assert alice.get("/api/me").json()["signed_in"] is True
    assert bob.get("/api/me").json() == {"signed_in": False, "error": None}
    assert visitor().get("/api/me").json()["signed_in"] is False


def test_search_marks_only_your_own_saved_players(visitor):
    use(FakeSource(search_rows=[{"account_id": 111, "name": "Mira", "real_name": "Mira Mirovic", "avatar": None, "country": None,
                                 "profile_url": None, "games_30d": 9, "badge": None}]))
    alice, bob = visitor(), visitor()
    fav(alice, 111, nickname="Mira")
    assert alice.get("/api/search/players", params={"q": "mira"}).json()["results"][0]["saved_group"] == "friend"
    assert bob.get("/api/search/players", params={"q": "mira"}).json()["results"][0]["saved_group"] is None


def test_real_names_are_not_returned_on_the_public_site_but_are_on_a_personal_computer(monkeypatch):
    rows = [{"account_id": 111, "name": "Mira", "real_name": "Mira Mirovic", "avatar": None, "country": None,
             "profile_url": None, "games_30d": 9, "badge": None}]
    use(FakeSource(search_rows=rows))
    assert TestClient(app).get("/api/search/players", params={"q": "mira"}).json()["results"][0]["real_name"] == "Mira Mirovic"
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.setenv("LODESTAR_SECRET", SECRET)
    assert TestClient(app).get("/api/search/players", params={"q": "mira"}).json()["results"][0]["real_name"] is None


# --- signing in on the public site ------------------------------------------------------------------------------------


def test_signing_in_does_not_need_memory_on_the_server(visitor):
    client = visitor()
    reply = client.post("/api/auth/steam/start")
    assert reply.json()["opened"] is False
    assert main._attempts._pending == {}  # nothing was remembered; the state carries its own proof


def test_the_return_address_comes_from_the_configured_site_not_the_request(visitor, monkeypatch):
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "testserver,evil.example")
    monkeypatch.setenv("LODESTAR_PUBLIC_URL", "https://lodestar.example")
    reply = visitor().post("/api/auth/steam/start", headers={"host": "evil.example"})
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(reply.json()["url"]).query))
    assert query["openid.return_to"].startswith("https://lodestar.example/auth/steam/callback?state=")
    assert query["openid.realm"] == "https://lodestar.example"


def test_sign_in_needs_the_site_address_to_be_configured(visitor, monkeypatch):
    monkeypatch.delenv("LODESTAR_PUBLIC_URL")
    assert visitor().post("/api/auth/steam/start").status_code == 503


def test_signing_in_swaps_the_session_and_brings_what_the_visitor_saved(visitor):
    client = visitor()
    fav(client, 111, nickname="Mira")
    anon = owner_of(client)
    store().owner_set(anon, "plan", {"stat": "deaths"})
    reply = sign_in(client)
    assert reply.status_code == 303 and reply.headers["location"] == "/?signed_in=1"
    assert owner_of(client) == f"steam:{ME}"
    me = client.get("/api/me").json()
    assert me["signed_in"] is True and me["account_id"] == ME and me["steam_id64"] == STEAM_ID
    assert me["overlay_key"] == session.overlay_key(ME)
    assert [f["account_id"] for f in client.get("/api/favorites").json()["favorites"]] == [111]
    assert store().owner_get(f"steam:{ME}", "plan") == {"stat": "deaths"}
    assert store().owner_get(anon, "plan") is None and store().favorites(anon) == []  # nothing left behind


def test_a_signed_in_person_who_signs_in_again_does_not_merge_into_another_account(visitor):
    client = visitor()
    sign_in(client, ME)
    fav(client, 111)
    sign_in(client, 5555)
    assert owner_of(client) == "steam:5555"
    assert client.get("/api/favorites").json()["favorites"] == []  # the first account's list stayed with it
    assert [f["account_id"] for f in store().favorites(f"steam:{ME}")] == [111]


def test_a_sign_in_started_in_one_browser_cannot_finish_in_another(visitor):
    alice, mallory = visitor(), visitor()
    fav(alice)
    reply = alice.post("/api/auth/steam/start")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(reply.json()["url"]).query))
    return_to = query["openid.return_to"]
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(return_to).query))["state"]
    params = steam_answer(return_to, STEAM_ID)
    link = "/auth/steam/callback?" + urllib.parse.urlencode({"state": state, **params})
    fav(mallory)  # a different session
    assert mallory.get(link, follow_redirects=False).status_code == 400
    assert visitor().get(link, follow_redirects=False).status_code == 400  # no session at all
    assert mallory.get("/api/me").json()["signed_in"] is False


def test_a_tampered_or_expired_state_is_refused(visitor):
    client = visitor()
    fav(client)
    owner = owner_of(client)
    site_state = steamauth.issue_state(session.secret(), owner, now=time.time() - 3600)  # an hour old
    return_to = steamauth.public_return_to("http://testserver", site_state)
    old = client.get("/auth/steam/callback?" + urllib.parse.urlencode({"state": site_state, **steam_answer(return_to)}), follow_redirects=False)
    assert old.status_code == 400
    good = steamauth.issue_state(session.secret(), owner)
    flipped = good[:-2] + ("AA" if good[-2:] != "AA" else "BB")
    return_to = steamauth.public_return_to("http://testserver", flipped)
    assert client.get("/auth/steam/callback?" + urllib.parse.urlencode({"state": flipped, **steam_answer(return_to)}),
                      follow_redirects=False).status_code == 400
    assert client.get("/api/me").json()["signed_in"] is False


def test_steam_must_still_confirm_the_answer_on_the_public_site(visitor, monkeypatch):
    monkeypatch.setattr(main, "_verify_with_steam", lambda params: False)
    client = visitor()
    reply = sign_in(client)
    assert reply.status_code == 400
    assert client.get("/api/me").json()["signed_in"] is False


def test_signing_out_ends_only_this_browsers_session(visitor):
    client, other = visitor(), visitor()
    sign_in(client)
    sign_in(other)
    fav(client, 111)
    out = client.post("/api/auth/signout")
    assert out.json() == {"signed_in": False}
    assert client.cookies.get(session.COOKIE) is None
    assert client.get("/api/me").json()["signed_in"] is False
    assert other.get("/api/me").json()["signed_in"] is True  # the other browser is unaffected
    sign_in(client)  # back in: what was saved is still there
    assert [f["account_id"] for f in client.get("/api/favorites").json()["favorites"]] == [111]


# --- goals and saved history belong to your own account -----------------------------------------------------------------


def goal(client, account_id=ME):
    return client.post("/api/focus", json={"account_id": account_id, "metric": "deaths", "target_games": 3})


def test_goals_can_only_be_set_and_ended_for_the_account_you_signed_in_with(visitor):
    use()
    owner, stranger, anon = visitor(), visitor(), visitor()
    sign_in(owner)
    sign_in(stranger, 5555)
    owner.get("/api/analyze", params={"player": PLAYER})
    assert goal(owner).status_code == 200
    assert goal(owner, OTHER).status_code == 403  # not your account
    assert goal(stranger).status_code == 403  # somebody else's account
    assert goal(anon).status_code == 403  # not signed in at all
    assert stranger.delete(f"/api/focus/{ME}").status_code == 403
    assert anon.delete(f"/api/focus/{ME}").status_code == 403
    assert store().get_focus(ME, f"steam:{ME}") is not None  # still there
    assert owner.delete(f"/api/focus/{ME}").status_code == 200


def test_history_is_saved_and_served_only_for_your_own_account(visitor):
    use()
    client = visitor()
    sign_in(client)
    own = client.get("/api/analyze", params={"player": PLAYER}).json()
    assert own["tracking"]["saved_games"] == 40
    theirs = client.get("/api/analyze", params={"player": f"[U:1:{OTHER}]"}).json()
    assert theirs["tracking"] is None and theirs["insights"]  # the analysis works, nothing is kept
    assert store().load_games(OTHER) == [] and store().snapshots(OTHER) == []
    assert client.get(f"/api/tracking/{OTHER}").status_code == 403
    assert client.get(f"/api/tracking/{ME}").status_code == 200


def test_a_visitor_cannot_read_a_signed_in_persons_saved_history(visitor):
    use()
    owner, anon = visitor(), visitor()
    sign_in(owner)
    owner.get("/api/analyze", params={"player": PLAYER})
    assert len(store().load_games(ME)) == 40
    assert anon.get(f"/api/tracking/{ME}").status_code == 403
    looked = anon.get("/api/analyze", params={"player": PLAYER}).json()
    assert looked["tracking"] is None  # the analysis is fresh from the API; nothing saved comes back


def test_on_a_personal_computer_history_is_kept_for_everyone_as_before():
    use()
    client = TestClient(app)
    assert client.get("/api/analyze", params={"player": f"[U:1:{OTHER}]"}).json()["tracking"]["saved_games"] == 40
    assert client.get(f"/api/tracking/{OTHER}").status_code == 200


# --- the stream overlay ----------------------------------------------------------------------------------------------


def test_the_overlay_needs_its_key_on_the_public_site(visitor):
    use()
    client = visitor()
    sign_in(client)
    key = client.get("/api/me").json()["overlay_key"]
    anon = visitor()  # OBS: no cookie at all
    assert anon.get("/api/overlay", params={"player": PLAYER}).status_code == 403
    assert anon.get("/api/overlay", params={"player": PLAYER, "key": "nope"}).status_code == 403
    assert anon.get("/api/overlay", params={"player": f"[U:1:{OTHER}]", "key": key}).status_code == 403  # key is per account
    assert anon.get("/api/overlay", params={"player": PLAYER, "key": key}).status_code == 200


def test_the_overlay_key_is_different_for_each_account_and_each_secret(monkeypatch, public):
    assert session.overlay_key(1) != session.overlay_key(2)
    first = session.overlay_key(1)
    monkeypatch.setenv("LODESTAR_SECRET", "q" * 48)
    assert session.overlay_key(1) != first and not session.overlay_key_ok(1, first)


def test_the_overlay_needs_no_key_on_a_personal_computer():
    use()
    assert TestClient(app).get("/api/overlay", params={"player": PLAYER}).status_code == 200


def test_the_pages_pass_the_overlay_key_along():
    from pathlib import Path

    static = Path(main.STATIC_DIR)
    assert "overlay_key" in (static / "features/share.js").read_text(encoding="utf-8")
    assert 'params.get("key")' in (static / "overlay.js").read_text(encoding="utf-8")
    assert "innerHTML" not in (static / "features/account.js").read_text(encoding="utf-8")


# --- a player who opts out -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["local", "public"])
def test_a_player_who_opts_out_is_forgotten(mode, monkeypatch):
    use()
    client = TestClient(app)
    if mode == "public":
        monkeypatch.setenv("LODESTAR_MODE", "public")
        monkeypatch.setenv("LODESTAR_SECRET", SECRET)
        monkeypatch.setenv("LODESTAR_PUBLIC_URL", "http://testserver")
        sign_in(client)
    client.get("/api/analyze", params={"player": PLAYER})
    owner = f"steam:{ME}" if mode == "public" else "local"
    assert client.post("/api/focus", json={"account_id": ME, "metric": "deaths", "target_games": 3}).status_code == 200
    store().cache_put("match", 1, {"x": 1}, ME)
    assert store().load_games(ME) and store().snapshots(ME) and store().get_focus(ME, owner)

    private = DeadlockError("opted out", code="FORBIDDEN", status=403)
    use(FakeSource(history_error=private))
    reply = client.get("/api/analyze", params={"player": PLAYER})
    assert reply.status_code == 403 and "private" in reply.json()["detail"]  # the same message as before
    assert store().load_games(ME) == [] and store().snapshots(ME) == []
    assert store().get_focus(ME, owner) is None and store().cache_get("match", 1, ME) is None


def test_a_player_who_opts_out_is_forgotten_by_the_overlay_too():
    use()
    client = TestClient(app)
    client.get("/api/analyze", params={"player": PLAYER})
    main._overlay_cache.clear()
    use(FakeSource(history_error=DeadlockError("opted out", code="FORBIDDEN", status=403)))
    assert client.get("/api/overlay", params={"player": PLAYER}).status_code == 403
    assert store().load_games(ME) == []


def test_another_error_does_not_erase_anything():
    use()
    client = TestClient(app)
    client.get("/api/analyze", params={"player": PLAYER})
    use(FakeSource(history_error=DeadlockError("slow down", code="RATE_LIMITED", status=429)))
    assert client.get("/api/analyze", params={"player": PLAYER}).status_code == 429
    assert len(store().load_games(ME)) == 40


def test_saved_player_lists_are_not_emptied_when_somebody_opts_out(visitor):
    client = visitor()
    fav(client, ME)
    store().save_games(ME, [{"match_id": 1, "start_time": 5}])
    store().purge_account(ME)
    assert [f["account_id"] for f in client.get("/api/favorites").json()["favorites"]] == [ME]  # that list is the owner's own


# --- storage safety ---------------------------------------------------------------------------------------------------


def test_the_database_uses_write_ahead_logging_and_is_private(tmp_path):
    path = tmp_path / "data" / "coach.db"
    s = Store(path)
    with s.connection() as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    if os.name == "posix":
        assert oct(path.stat().st_mode & 0o777) == "0o600" and oct(path.parent.stat().st_mode & 0o777) == "0o700"


def test_an_owner_is_noted_as_seen_at_most_once_an_hour(tmp_path):
    s = Store(tmp_path / "s.db")
    assert s.touch_owner("anon:" + "a" * 22, now=1000) is True
    assert s.touch_owner("anon:" + "a" * 22, now=1500) is False
    assert s.last_seen("anon:" + "a" * 22) == 1000
    assert s.touch_owner("anon:" + "a" * 22, now=1000 + 3600) is True
    assert s.last_seen("anon:" + "a" * 22) == 4600 and s.last_seen("anon:never") is None


def test_visitors_who_never_came_back_are_forgotten_with_everything_they_saved(tmp_path):
    s = Store(tmp_path / "s.db")
    now = 10_000_000
    old, fresh, signed = "anon:" + "o" * 22, "anon:" + "f" * 22, "steam:22202"
    for who, seen in ((old, now - 40 * 86400), (fresh, now - 2 * 86400), (signed, now - 400 * 86400)):
        s.touch_owner(who, now=seen)
        s.save_favorite(7, group="friend", nickname=None, name="x", avatar=None, owner=who)
        s.owner_set(who, "k", 1)
        s.set_setting("me", {"a": 1}, who)
    assert s.purge_idle_owners(30, now=now) == 1
    assert s.favorites(old) == [] and s.owner_get(old, "k") is None and s.get_setting("me", old) is None and s.last_seen(old) is None
    assert len(s.favorites(fresh)) == 1 and len(s.favorites(signed)) == 1  # a signed-in person's data is never timed out


def test_the_number_of_anonymous_visitors_is_capped(tmp_path):
    s = Store(tmp_path / "s.db")
    for i in range(6):
        s.touch_owner(f"anon:{i:022d}", now=1000 + i)
        s.owner_set(f"anon:{i:022d}", "k", i)
    s.touch_owner("steam:5", now=1)
    assert s.limit_anonymous_owners(3) == 3
    assert s.owner_get(f"anon:{5:022d}", "k") == 5 and s.owner_get(f"anon:{0:022d}", "k") is None  # the longest unseen went
    assert s.last_seen("steam:5") == 1


def test_one_person_keeps_a_limited_number_of_small_values(tmp_path):
    s = Store(tmp_path / "s.db")
    for i in range(MAX_OWNER_KEYS + 25):
        s.owner_set("anon:" + "a" * 22, f"k{i:03d}", i, now=1000 + i)
    s.owner_set("anon:" + "b" * 22, "mine", 1)
    with s.connection() as db:
        (count,) = db.execute("SELECT COUNT(*) FROM owner_kv WHERE owner = ?", ("anon:" + "a" * 22,)).fetchone()
    assert count == MAX_OWNER_KEYS
    assert s.owner_get("anon:" + "a" * 22, "k224") == 224 and s.owner_get("anon:" + "a" * 22, "k000") is None  # oldest went
    assert s.owner_get("anon:" + "b" * 22, "mine") == 1


@pytest.fixture
def notes_table():
    """A feature table registered the way feature modules do it, removed again afterwards."""
    register_table(
        "zz_test_notes",
        "CREATE TABLE IF NOT EXISTS zz_test_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, target INTEGER NOT NULL, "
        "body TEXT NOT NULL, UNIQUE (owner, target));",
        max_rows_per_owner=5,
    )
    store().ensure_tables()
    yield "zz_test_notes"
    store_module.EXTRA_TABLES.pop("zz_test_notes", None)
    store_module.EXTRA_CAPS.pop("zz_test_notes", None)


def add_note(owner, target, body="x"):
    with store().connection() as db, db:
        db.execute("INSERT OR REPLACE INTO zz_test_notes (owner, target, body) VALUES (?, ?, ?)", (owner, target, body))


def note_targets(owner):
    with store().connection() as db:
        return [r[0] for r in db.execute("SELECT target FROM zz_test_notes WHERE owner = ? ORDER BY target", (owner,))]


def test_a_feature_table_cannot_grow_past_its_limit_whatever_the_feature_does(notes_table):
    for i in range(1, 9):
        add_note("anon:" + "a" * 22, i)
    add_note("anon:" + "b" * 22, 1)
    assert note_targets("anon:" + "a" * 22) == [4, 5, 6, 7, 8]  # the newest five
    assert note_targets("anon:" + "b" * 22) == [1]  # another person's rows are never trimmed for it


def test_registering_a_table_has_rules():
    with pytest.raises(ValueError):
        register_table("no_owner", "CREATE TABLE no_owner (id INTEGER)")
    with pytest.raises(ValueError):
        register_table("Bad-Name", "CREATE TABLE x (owner TEXT)")
    with pytest.raises(ValueError):
        register_table("cap_zero", "CREATE TABLE cap_zero (owner TEXT)", max_rows_per_owner=0)


def test_housekeeping_trims_what_grew_before_a_limit_was_lowered(notes_table):
    with store().connection() as db, db:
        db.execute("DROP TRIGGER zz_test_notes_cap")
        for i in range(12):
            db.execute("INSERT INTO zz_test_notes (owner, target, body) VALUES (?, ?, 'x')", ("anon:" + "a" * 22, i))
    assert store().enforce_caps() == 7
    assert note_targets("anon:" + "a" * 22) == [7, 8, 9, 10, 11]


def test_the_games_table_is_kept_under_its_limit_without_touching_signed_in_accounts(tmp_path):
    s = Store(tmp_path / "s.db")
    s.touch_owner("steam:1", now=5)  # somebody is signed in as account 1
    s.save_games(1, [{"match_id": i, "start_time": 100 + i} for i in range(10)])
    s.save_games(2, [{"match_id": i, "start_time": 500 + i} for i in range(10)])
    s.save_games(3, [{"match_id": i, "start_time": 50 + i} for i in range(10)])
    s.save_snapshot(3, {"newest_match_id": 1})
    assert s.evict_games(25) == 10
    assert s.load_games(3) == [] and s.snapshots(3) == []  # the account untouched for longest went first
    assert len(s.load_games(1)) == 10 and len(s.load_games(2)) == 10
    assert s.evict_games(5) == 10 and len(s.load_games(1)) == 10  # still over, but nobody signed in is evicted
    assert s.evict_games(10_000) == 0


def test_housekeeping_runs_every_step_and_reports(tmp_path):
    s = Store(tmp_path / "s.db")
    done = s.housekeeping(anon_ttl_days=30, max_game_rows=1000, max_anonymous_owners=100)
    assert set(done) == {"idle_owners", "extra_owners", "capped_rows", "evicted_games"} and all(v == 0 for v in done.values())


def test_the_hourly_tidy_up_keeps_going_when_a_round_fails():
    calls = []

    class Broken:
        def housekeeping(self, **limits):
            calls.append(limits)
            raise sqlite3.OperationalError("disk I/O error")

    async def run():
        task = asyncio.create_task(session.housekeeping_loop(lambda: Broken(), interval=0.01))
        await asyncio.sleep(0.15)
        assert not task.done()  # an error did not stop it
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert len(calls) >= 2 and calls[0] == session.housekeeping_limits()


def test_the_tidy_up_limits_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("LODESTAR_ANON_TTL_DAYS", "7")
    monkeypatch.setenv("LODESTAR_MAX_GAME_ROWS", "not a number")
    limits = session.housekeeping_limits()
    assert limits["anon_ttl_days"] == 7 and limits["max_game_rows"] == 500_000


def test_the_public_app_starts_and_stops_its_tidy_up(public, monkeypatch):
    monkeypatch.setenv("LODESTAR_PUBLIC_URL", "https://testserver")  # starting at all needs an https address
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200


# --- reassigning ---------------------------------------------------------------------------------------------------------


def test_moving_a_visitors_data_never_overwrites_what_the_account_already_has(tmp_path, notes_table):
    s = store()
    old, new = "anon:" + "o" * 22, "steam:7"
    s.save_favorite(1, group="pro", nickname="old", name="Old", avatar=None, owner=old, now=100)
    s.save_favorite(1, group="friend", nickname="new", name="New", avatar=None, owner=new, now=900)  # newer: stays
    s.save_favorite(2, group="friend", nickname="two", name="Two", avatar=None, owner=old, now=100)
    s.owner_set(old, "plan", "old plan", now=100)
    s.owner_set(new, "plan", "new plan", now=900)
    s.owner_set(old, "only-old", True, now=100)
    s.set_focus(5, {"metric": "deaths"}, old)
    s.set_focus(5, {"metric": "kills"}, new)
    add_note(old, 1, "old note"), add_note(new, 1, "new note"), add_note(old, 2, "moved")
    report = s.reassign_owner(old, new)
    assert s.get_favorite(1, new)["nickname"] == "new" and s.get_favorite(2, new)["nickname"] == "two"
    assert s.owner_get(new, "plan") == "new plan" and s.owner_get(new, "only-old") is True
    assert s.get_focus(5, new) == {"metric": "kills"}
    assert note_targets(new) == [1, 2] and note_targets(old) == []
    assert report["favorites"] == {"moved": 1, "dropped": 1} and report["owner_kv"]["moved"] == 1
    with s.connection() as db:
        assert db.execute("SELECT body FROM zz_test_notes WHERE owner = ? AND target = 1", (new,)).fetchone()[0] == "new note"


def test_an_older_value_on_the_account_is_replaced_by_the_visitors_newer_one(tmp_path):
    s = Store(tmp_path / "s.db")
    s.owner_set("steam:7", "plan", "stale", now=100)
    s.owner_set("anon:" + "o" * 22, "plan", "fresh", now=900)
    s.reassign_owner("anon:" + "o" * 22, "steam:7")
    assert s.owner_get("steam:7", "plan") == "fresh"


# --- your data -----------------------------------------------------------------------------------------------------------


def fill(owner, account_id):
    s = store()
    s.save_favorite(111, group="friend", nickname="Mira", name="Mira", avatar=None, owner=owner)
    s.set_setting("me", {"account_id": account_id}, owner)
    s.owner_set(owner, "plan", {"stat": "deaths"})
    s.set_focus(account_id, {"metric": "deaths"}, owner)
    s.set_focus(account_id + 1, {"metric": "kills"}, owner)
    s.end_focus(account_id + 1, {"outcome": "done"}, owner=owner)
    s.save_games(account_id, [{"match_id": 1, "start_time": 5}])
    s.save_snapshot(account_id, {"newest_match_id": 1})
    s.cache_put("match", 1, {"x": 1}, account_id)
    add_note(owner, 1, f"note of {owner}")


def test_export_and_delete_cover_every_table_and_only_your_own_rows(visitor, notes_table):
    client, other = visitor(), visitor()
    sign_in(client), sign_in(other, 5555)
    fill(f"steam:{ME}", ME)
    fill("steam:5555", 5555)
    data = client.get("/api/me/export").json()
    assert "attachment" in client.get("/api/me/export").headers["content-disposition"]
    assert data["owner"] == f"steam:{ME}"
    assert [f["account_id"] for f in data["favorites"]] == [111] and data["settings"]["me"]["account_id"] == ME
    assert data["values"]["plan"] == {"stat": "deaths"}
    assert [g["account_id"] for g in data["goals"]["current"]] == [ME] and [g["account_id"] for g in data["goals"]["past"]] == [ME + 1]
    assert data["tables"]["zz_test_notes"][0]["body"] == f"note of steam:{ME}" and len(data["tables"]["zz_test_notes"]) == 1
    assert list(data["history"]) == [str(ME)] and len(data["history"][str(ME)]["games"]) == 1
    assert "5555" not in json.dumps(data["history"]) and "note of steam:5555" not in json.dumps(data)

    reply = client.delete("/api/me/data")
    assert reply.status_code == 200 and reply.json()["deleted"] is True and reply.json()["signed_out"] is True
    mine = f"steam:{ME}"
    s = store()
    assert s.favorites(mine) == [] and s.get_setting("me", mine) is None and s.owner_get(mine, "plan") is None
    assert s.get_focus(ME, mine) is None and s.past_focuses(ME + 1, owner=mine) == [] and note_targets(mine) == []
    assert s.load_games(ME) == [] and s.snapshots(ME) == [] and s.cache_get("match", 1, ME) is None
    assert client.get("/api/me").json()["signed_in"] is False  # the session ended with it
    # the other person lost nothing
    theirs = "steam:5555"
    assert len(s.favorites(theirs)) == 1 and s.owner_get(theirs, "plan") and note_targets(theirs) == [1]
    assert len(s.load_games(5555)) == 1 and s.get_focus(5555, theirs) is not None


def test_an_anonymous_visitor_can_download_and_delete_what_they_saved(visitor):
    client = visitor()
    fav(client, 111)
    assert [f["account_id"] for f in client.get("/api/me/export").json()["favorites"]] == [111]
    assert client.delete("/api/me/data").status_code == 200
    assert store().favorites(owner_of(client) if client.cookies.get(session.COOKIE) else "x") == []
    assert visitor().get("/api/favorites").json()["favorites"] == []


def test_on_a_personal_computer_your_data_is_the_whole_database(notes_table):
    use()
    client = TestClient(app)
    client.get("/api/analyze", params={"player": PLAYER})
    client.get("/api/analyze", params={"player": f"[U:1:{OTHER}]"})
    fav(client, 111)
    store().set_setting("me", {"account_id": ME})
    add_note("local", 1)
    data = client.get("/api/me/export").json()
    assert data["owner"] == "local" and {str(ME), str(OTHER)} <= set(data["history"])
    assert data["favorites"] and data["tables"]["zz_test_notes"]
    removed = client.delete("/api/me/data").json()["removed"]
    assert removed["games"] == 80
    s = store()
    assert s.load_games(ME) == [] and s.load_games(OTHER) == [] and s.favorites() == [] and s.get_setting("me") is None
    assert note_targets("local") == []
    assert client.get("/api/me").json()["signed_in"] is False


# --- an old database is brought up to date -----------------------------------------------------------------------------

V46_SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    account_id INTEGER NOT NULL, match_id INTEGER NOT NULL, start_time INTEGER NOT NULL, row TEXT NOT NULL,
    PRIMARY KEY (account_id, match_id)
);
CREATE INDEX IF NOT EXISTS games_by_time ON games (account_id, start_time);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, taken_at INTEGER NOT NULL,
    newest_match_id INTEGER, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_by_player ON snapshots (account_id, taken_at);
CREATE TABLE IF NOT EXISTS focus (
    account_id INTEGER PRIMARY KEY,
    body       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS focus_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    ended_at   INTEGER NOT NULL,
    body       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS focus_log_by_player ON focus_log (account_id, ended_at);
CREATE TABLE IF NOT EXISTS cache (
    kind TEXT NOT NULL, match_id INTEGER NOT NULL, account_id INTEGER NOT NULL, saved_at INTEGER NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (kind, match_id, account_id)
);
CREATE TABLE IF NOT EXISTS favorites (
    account_id INTEGER PRIMARY KEY,
    grp        TEXT NOT NULL,
    nickname   TEXT,
    name       TEXT,
    avatar     TEXT,
    added_at   INTEGER NOT NULL,
    seen_at    INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    key  TEXT PRIMARY KEY,
    body TEXT NOT NULL
);
"""


def make_v46(path, *, extra_sql=""):
    db = sqlite3.connect(path)
    db.executescript(V46_SCHEMA + extra_sql)
    db.execute("INSERT INTO favorites VALUES (111, 'pro', 'Mira', 'Mira M', 'https://a.example/m.png', 100, 150)")
    db.execute("INSERT INTO favorites VALUES (222, 'friend', NULL, 'Bo', NULL, 200, NULL)")
    db.execute("INSERT INTO focus VALUES (22202, ?)", (json.dumps({"metric": "deaths", "target_games": 10}),))
    db.execute("INSERT INTO focus_log (account_id, ended_at, body) VALUES (22202, 900, ?)", (json.dumps({"outcome": "done"}),))
    db.execute("INSERT INTO settings VALUES ('me', ?)", (json.dumps({"account_id": 22202, "name": "Pilot"}),))
    db.execute("INSERT INTO games VALUES (22202, 5, 1000, ?)", (json.dumps({"match_id": 5, "start_time": 1000}),))
    db.execute("INSERT INTO snapshots (account_id, taken_at, newest_match_id, body) VALUES (22202, 1100, 5, ?)", (json.dumps({"k": 1}),))
    db.execute("INSERT INTO cache VALUES ('match', 5, 22202, 1200, ?)", (json.dumps({"c": 1}),))
    db.commit()
    db.close()


def test_a_v46_database_opens_with_every_row_kept(tmp_path):
    path = tmp_path / "old.db"
    make_v46(path)
    s = Store(path)
    favorites = s.favorites()
    assert [(f["account_id"], f["group"], f["nickname"], f["name"], f["avatar"], f["added_at"], f["seen_at"]) for f in favorites] == [
        (222, "friend", None, "Bo", None, 200, None),  # friends come before pros
        (111, "pro", "Mira", "Mira M", "https://a.example/m.png", 100, 150),
    ]
    assert s.get_favorite(111)["nickname"] == "Mira" and s.get_favorite(222)["name"] == "Bo"
    assert s.get_focus(22202) == {"metric": "deaths", "target_games": 10}
    assert s.past_focuses(22202) == [{"outcome": "done"}]
    assert s.get_setting("me") == {"account_id": 22202, "name": "Pilot"}
    assert s.load_games(22202) == [{"match_id": 5, "start_time": 1000}] and s.snapshots(22202) == [{"k": 1}]
    assert s.cache_get("match", 5, 22202) == {"c": 1}
    with s.connection() as db:
        owners = {t: {r[0] for r in db.execute(f"SELECT owner FROM {t}")} for t in ("favorites", "focus", "focus_log", "settings")}
        leftovers = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_v46'")]
    assert owners == {t: {"local"} for t in owners} and leftovers == []


def test_after_the_upgrade_two_owners_can_hold_the_same_player(tmp_path):
    path = tmp_path / "old.db"
    make_v46(path)
    s = Store(path)
    s.save_favorite(111, group="friend", nickname="Other", name=None, avatar=None, owner="steam:7")
    assert s.get_favorite(111)["nickname"] == "Mira" and s.get_favorite(111, "steam:7")["nickname"] == "Other"
    s.set_setting("me", {"account_id": 7}, "steam:7")
    assert s.get_setting("me")["account_id"] == 22202


def test_opening_an_upgraded_database_again_changes_nothing(tmp_path):
    path = tmp_path / "old.db"
    make_v46(path)
    Store(path)
    again = Store(path)
    assert len(again.favorites()) == 2 and again.get_focus(22202) is not None and again.get_setting("me")["name"] == "Pilot"


def test_a_failed_upgrade_leaves_the_old_database_exactly_as_it_was(tmp_path):
    path = tmp_path / "old.db"
    make_v46(path, extra_sql="CREATE TABLE settings_v46 (key TEXT);")  # in the way of the last rebuild, after two succeeded
    with pytest.raises(sqlite3.Error):
        Store(path)
    with closing(sqlite3.connect(path)) as db:
        for table in ("favorites", "focus", "settings", "focus_log"):
            assert "owner" not in [r[1] for r in db.execute(f"PRAGMA table_info({table})")], table
        assert db.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM focus").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 1


def test_a_brand_new_database_needs_no_upgrade(tmp_path):
    s = Store(tmp_path / "new.db")
    assert s.favorites() == [] and s.get_setting("me") is None
    s.set_setting("me", {"a": 1})
    assert s.get_setting("me") == {"a": 1}


def test_only_steam_owners_name_an_account():
    assert deps.owner_account_id("steam:22202") == 22202
    assert deps.owner_account_id("steam:0") is None and deps.owner_account_id("steam:99999999999") is None
    assert deps.owner_account_id("anon:" + "a" * 22) is None and deps.owner_account_id("local") is None
    assert config.is_public() is False


def test_goals_for_two_owners_of_one_account_do_not_collide(tmp_path):
    s = Store(tmp_path / "s.db")
    s.set_focus(5, {"metric": "a"}, "local")
    s.set_focus(5, {"metric": "b"}, "steam:5")
    assert s.get_focus(5) == {"metric": "a"} and s.get_focus(5, "steam:5") == {"metric": "b"}
    assert s.end_focus(5, {"outcome": "x"}, owner="steam:5") is True
    assert s.get_focus(5) == {"metric": "a"} and s.past_focuses(5) == [] and len(s.past_focuses(5, owner="steam:5")) == 1


def test_the_state_helper_binds_to_one_owner_and_expires():
    key = b"k" * 40
    state = steamauth.issue_state(key, "anon:" + "a" * 22, now=1000)
    assert steamauth.check_state(key, state, "anon:" + "a" * 22, now=1100)
    assert not steamauth.check_state(key, state, "anon:" + "b" * 22, now=1100)  # another browser
    assert not steamauth.check_state(key, state, "anon:" + "a" * 22, now=1000 + 601)  # too old
    assert not steamauth.check_state(key, state, None, now=1100) and not steamauth.check_state(key, None, "x", now=1100)
    assert not steamauth.check_state(b"j" * 40, state, "anon:" + "a" * 22, now=1100)  # another secret


# --- forgetting, completed ------------------------------------------------------------------------------------------------


def test_purge_owner_removes_one_persons_rows_everywhere_and_leaves_history(tmp_path):
    s = Store(tmp_path / "s.db")
    mine, theirs = "anon:" + "m" * 22, "anon:" + "t" * 22
    for owner in (mine, theirs):
        s.save_favorite(5, group="friend", nickname=None, name="X", avatar=None, owner=owner)
        s.owner_set(owner, "plan:5", {"stat": "deaths"})
        s.set_setting("me", {"account_id": 5}, owner)
        s.touch_owner(owner)
    s.save_games(5, [{"match_id": 1, "start_time": 9}])
    gone = s.purge_owner(mine)
    assert gone["favorites"] == 1 and gone["owner_kv"] == 1 and gone["owners"] == 1
    assert s.favorites(mine) == [] and s.owner_get(mine, "plan:5") is None
    assert s.owner_get(theirs, "plan:5") == {"stat": "deaths"} and len(s.favorites(theirs)) == 1
    assert len(s.load_games(5)) == 1  # match history belongs to the account, not to the visitor


def test_forgetting_an_account_also_removes_cache_rows_of_every_kind_and_per_person_values_about_it(tmp_path):
    s = Store(tmp_path / "s.db")
    for kind in ("match", "plan_inputs", "pace"):
        s.cache_put(kind, 0, {"x": 1}, 5)
        s.cache_put(kind, 0, {"x": 1}, 6)
    s.owner_set("steam:5", "plan:5", {"a": 1})
    s.owner_set("steam:5", "last_open:5", 123)
    s.owner_set("anon:" + "z" * 22, "plan:5", {"a": 1})  # another person's plan for the same account
    s.owner_set("steam:5", "plan:6", {"a": 1})
    s.owner_set("steam:5", "plan:15", {"a": 1})  # an account whose id merely ends in the digits of 5 stays
    s.purge_account(5)
    assert all(s.cache_get(kind, 0, 5) is None and s.cache_get(kind, 0, 6) is not None for kind in ("match", "plan_inputs", "pace"))
    assert s.owner_get("steam:5", "plan:5") is None and s.owner_get("steam:5", "last_open:5") is None
    assert s.owner_get("anon:" + "z" * 22, "plan:5") is None
    assert s.owner_get("steam:5", "plan:6") == {"a": 1} and s.owner_get("steam:5", "plan:15") == {"a": 1}


def test_deleting_my_data_removes_plan_values_too(visitor):
    client = visitor()
    fav(client)
    owner = owner_of(client)
    store().owner_set(owner, "plan:111", {"stat": "deaths"})
    assert client.delete("/api/me/data").status_code == 200
    assert store().owner_get(owner, "plan:111") is None
