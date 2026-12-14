"""Sign in with Steam: what gets checked before a login is believed. Nothing here touches the network."""

import urllib.error
import urllib.parse

import pytest

from app import steamauth as sa

NOW = 1_797_000_000.0  # a fixed "now"; the nonce below is stamped at this moment
RETURN_TO = "http://127.0.0.1:8000/auth/steam/callback?state=abc"
STEAM_ID = sa.STEAM_ID64_BASE + 22202


def nonce(at=NOW):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "Xq1"


def good(**over):
    claimed = f"https://steamcommunity.com/openid/id/{STEAM_ID}"
    params = {
        "openid.ns": sa.OPENID_NS,
        "openid.mode": "id_res",
        "openid.op_endpoint": sa.STEAM_LOGIN,
        "openid.claimed_id": claimed,
        "openid.identity": claimed,
        "openid.return_to": RETURN_TO,
        "openid.response_nonce": nonce(),
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "c2lnbmF0dXJl",
    }
    params.update(over)
    return {k: v for k, v in params.items() if v is not None}


def check(params, **kw):
    return sa.validate_response(params, return_to=RETURN_TO, now=NOW, **kw)


# --- the answer from Steam ------------------------------------------------------------------------------------------


def test_a_good_answer_gives_the_steam_id():
    assert check(good()) == STEAM_ID
    assert sa.account_id_of(STEAM_ID) == 22202


@pytest.mark.parametrize(
    "tamper",
    [
        {"openid.ns": "http://specs.openid.net/auth/1.1"},
        {"openid.mode": "setup_needed"},
        {"openid.op_endpoint": "https://evil.example/openid/login"},
        {"openid.return_to": "http://127.0.0.1:8000/auth/steam/callback?state=other"},
        {"openid.return_to": "http://evil.example/auth/steam/callback?state=abc"},
        {"openid.claimed_id": "https://evil.example/openid/id/76561198000022202"},
        {"openid.claimed_id": "https://steamcommunity.com.evil.example/openid/id/76561198000022202"},
        {"openid.claimed_id": "http://steamcommunity.com/openid/id/76561198000022202"},
        {"openid.claimed_id": "https://steamcommunity.com/openid/id/1234"},
        {"openid.claimed_id": "https://steamcommunity.com/openid/id/76561198000022202/extra"},
        {"openid.identity": "https://steamcommunity.com/openid/id/76561198000022203"},
        {"openid.claimed_id": f"https://steamcommunity.com/openid/id/{sa.STEAM_ID64_BASE}",
         "openid.identity": f"https://steamcommunity.com/openid/id/{sa.STEAM_ID64_BASE}"},
        {"openid.sig": None},
        {"openid.sig": ""},
        {"openid.signed": "signed,op_endpoint,identity,return_to,response_nonce,assoc_handle"},  # claimed_id unsigned
        {"openid.signed": "signed,op_endpoint,claimed_id,identity,response_nonce,assoc_handle"},  # return_to unsigned
        {"openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,assoc_handle"},  # nonce unsigned
        {"openid.signed": None},
        {"openid.response_nonce": None},
        {"openid.response_nonce": "not-a-time"},
        {"openid.response_nonce": nonce(NOW - 3600)},
        {"openid.response_nonce": nonce(NOW + 3600)},
    ],
)
def test_a_tampered_or_incomplete_answer_is_refused(tamper):
    with pytest.raises(sa.LoginError):
        check(good(**tamper))


def test_cancelling_on_steam_says_so():
    with pytest.raises(sa.LoginError, match="cancelled"):
        check({"openid.ns": sa.OPENID_NS, "openid.mode": "cancel"})


def test_an_answer_a_few_minutes_old_is_fine():
    assert check(good(**{"openid.response_nonce": nonce(NOW - 120)})) == STEAM_ID


def test_only_openid_values_are_taken_and_repeats_are_refused():
    query = [("state", "abc"), ("openid.mode", "id_res"), ("other", "x")]
    assert sa.openid_params(query) == {"openid.mode": "id_res"}
    with pytest.raises(sa.LoginError):
        sa.openid_params([("openid.claimed_id", "a"), ("openid.claimed_id", "b")])


# --- asking Steam to confirm ----------------------------------------------------------------------------------------


def test_confirmation_sends_the_message_back_with_the_check_mode():
    sent = {}

    def send(url, body):
        sent["url"], sent["form"] = url, dict(urllib.parse.parse_qsl(body.decode()))
        return "ns:http://specs.openid.net/auth/2.0\nis_valid:true\n"

    assert sa.verify_with_steam(good(), send) is True
    assert sent["url"] == sa.STEAM_LOGIN
    assert sent["form"]["openid.mode"] == "check_authentication"
    assert sent["form"]["openid.sig"] == "c2lnbmF0dXJl" and sent["form"]["openid.claimed_id"].endswith(str(STEAM_ID))


@pytest.mark.parametrize("answer", ["is_valid:false\n", "", "is_valid:truely\n", "ns:x\nis_valid: true extra\n", "<html>hi</html>"])
def test_anything_but_an_exact_yes_is_a_no(answer):
    assert sa.verify_with_steam(good(), lambda url, body: answer) is False


def test_other_form_fields_are_not_forwarded():
    sent = {}
    sa.verify_with_steam({**good(), "state": "abc", "evil": "1"}, lambda u, b: sent.update(form=dict(urllib.parse.parse_qsl(b.decode()))) or "")
    assert "state" not in sent["form"] and "evil" not in sent["form"]
    assert all(key.startswith("openid.") for key in sent["form"])


def test_an_unreachable_steam_is_reported_not_trusted():
    def down(url, body):
        raise urllib.error.URLError("offline")

    with pytest.raises(sa.LoginError, match="reach Steam"):
        sa.verify_with_steam(good(), down)


# --- the request we send and the state that ties the answer to it -----------------------------------------------------


def test_login_url_asks_steam_to_pick_the_account_and_return_here():
    url = sa.login_url(RETURN_TO)
    assert url.startswith(sa.STEAM_LOGIN + "?")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert query["openid.mode"] == "checkid_setup"
    assert query["openid.return_to"] == RETURN_TO
    assert query["openid.realm"] == "http://127.0.0.1:8000"
    assert query["openid.identity"] == query["openid.claimed_id"] == sa.IDENTIFIER_SELECT


def test_state_is_random_single_use_and_carried_in_the_return_address():
    attempts = sa.LoginAttempts()
    state, return_to = attempts.begin("http://127.0.0.1:8000/", desktop=True, now=NOW)
    assert return_to == f"http://127.0.0.1:8000/auth/steam/callback?state={state}"
    other, _ = attempts.begin("http://127.0.0.1:8000/", desktop=False, now=NOW)
    assert state != other and len(state) >= 24
    first = attempts.consume(state, now=NOW + 5)
    assert first and first.return_to == return_to and first.desktop is True
    assert attempts.consume(state, now=NOW + 6) is None  # not twice


def test_unknown_or_old_state_is_refused():
    attempts = sa.LoginAttempts(ttl=60)
    state, _ = attempts.begin("http://127.0.0.1:8000/", desktop=False, now=NOW)
    assert attempts.consume("nope", now=NOW) is None
    assert attempts.consume(None, now=NOW) is None
    assert attempts.consume(state, now=NOW + 61) is None


def test_only_so_many_sign_ins_wait_at_once():
    attempts = sa.LoginAttempts(limit=3)
    states = [attempts.begin("http://127.0.0.1:8000/", desktop=False, now=NOW)[0] for _ in range(5)]
    assert attempts.consume(states[0], now=NOW) is None  # the oldest were dropped
    assert attempts.consume(states[-1], now=NOW) is not None


def test_a_failure_is_remembered_once_and_only_while_recent():
    attempts = sa.LoginAttempts()
    attempts.fail("nope", now=NOW)
    assert attempts.take_error(now=NOW + 10) == "nope"
    assert attempts.take_error(now=NOW + 11) is None
    attempts.fail("old", now=NOW)
    assert attempts.take_error(now=NOW + 3600) is None
    attempts.fail("again", now=NOW)
    attempts.begin("http://127.0.0.1:8000/", desktop=False, now=NOW)  # starting over clears it
    assert attempts.take_error(now=NOW) is None
