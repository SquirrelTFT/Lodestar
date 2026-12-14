"""Sign in with Steam (OpenID 2.0).

Steam does not hand over a password or any private data. It only tells this app, in a message Steam signs, which
SteamID64 just logged in. So signing in here proves who you are; it does not unlock anything the Deadlock API
doesn't already share publicly.

The flow, and what is checked on the way back (every check exists because skipping it is a known way to forge a
login):

1. ``begin`` makes a one-use random ``state`` and puts it in the address Steam sends the browser back to. A
   response that does not carry a state this server made, and has not already used, is refused. That stops
   someone else's login from being pushed into your copy of the app.
2. Steam sends the browser back with ``openid.*`` values. ``validate_response`` checks the message is a positive
   answer from Steam's own endpoint, was meant for the address we asked for, and is recent, that the identity is
   a real SteamID64 on steamcommunity.com, and that Steam *signed* each of those fields. A field Steam did not
   sign could have been swapped by anyone.
3. ``verify_with_steam`` sends the message back to Steam (``check_authentication``) and only accepts the exact
   reply ``is_valid:true``. Steam also refuses to say yes twice to the same message.

Nothing here talks to Steam unless ``verify_with_steam`` is called, and that takes the sender as an argument so
tests never touch the network.

On the public site the one-use ``state`` is not kept in memory (a second worker, or a restart, would lose it). It is
instead *signed* (``issue_state``) and tied to the visitor's session, so it only works in the browser that started the
sign-in and only for ten minutes. A signed state cannot be marked used, but it does not need to be: Steam itself
refuses to confirm the same answer twice (step 3), which is what stops a replay.
"""

from __future__ import annotations

import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, Optional

from . import session

STEAM_LOGIN = "https://steamcommunity.com/openid/login"
OPENID_NS = "http://specs.openid.net/auth/2.0"
IDENTIFIER_SELECT = "http://specs.openid.net/auth/2.0/identifier_select"
STEAM_ID64_BASE = 76561197960265728  # SteamID64 = this + the 32-bit account id
CLAIMED_ID = re.compile(r"https://steamcommunity\.com/openid/id/(\d{17})")  # used with fullmatch
# Fields the rest of this module relies on. Steam must have signed every one of them.
REQUIRED_SIGNED = frozenset({"op_endpoint", "claimed_id", "identity", "return_to", "response_nonce", "assoc_handle"})
STATE_TTL_S = 600
MAX_PENDING = 20
NONCE_MAX_AGE_S = 600


class LoginError(Exception):
    """A sign-in that was refused. The message is safe to show the person."""


# --- the one-use state that ties a response to a request we made ---------------------------------------------------


@dataclass(frozen=True)
class Attempt:
    return_to: str
    desktop: bool
    created: float


class LoginAttempts:
    """Sign-ins that have been started and not finished. Kept in memory: a restart just means "sign in again"."""

    def __init__(self, ttl: float = STATE_TTL_S, limit: int = MAX_PENDING) -> None:
        self._ttl = ttl
        self._limit = limit
        self._pending: dict[str, Attempt] = {}
        self.error: Optional[str] = None  # the latest failure, for the window that is waiting on the browser
        self.error_at = 0.0

    def _forget_old(self, now: float) -> None:
        for state in [s for s, a in self._pending.items() if now - a.created > self._ttl]:
            del self._pending[state]
        while len(self._pending) >= self._limit:
            del self._pending[next(iter(self._pending))]

    def begin(self, base_url: str, *, desktop: bool, now: Optional[float] = None) -> "tuple[str, str]":
        """Returns ``(state, return_to)``. ``base_url`` is where this app is, such as http://127.0.0.1:8000/."""
        now = time.time() if now is None else now
        self._forget_old(now)
        state = secrets.token_urlsafe(24)
        return_to = urllib.parse.urljoin(base_url, "/auth/steam/callback") + "?" + urllib.parse.urlencode({"state": state})
        self._pending[state] = Attempt(return_to=return_to, desktop=desktop, created=now)
        self.error = None
        return state, return_to

    def consume(self, state: Optional[str], now: Optional[float] = None) -> Optional[Attempt]:
        """The attempt for this state, once. ``None`` if it is unknown, used already or too old."""
        now = time.time() if now is None else now
        attempt = self._pending.pop(state or "", None)
        if attempt is None or now - attempt.created > self._ttl:
            return None
        return attempt

    def fail(self, message: str, now: Optional[float] = None) -> None:
        self.error = message
        self.error_at = time.time() if now is None else now

    def take_error(self, now: Optional[float] = None, max_age: float = 300) -> Optional[str]:
        """The latest failure, shown once, if it is recent."""
        now = time.time() if now is None else now
        message, self.error = self.error, None
        return message if message and now - self.error_at <= max_age else None


# --- building the request and checking the answer -------------------------------------------------------------------


def login_url(return_to: str) -> str:
    parts = urllib.parse.urlsplit(return_to)
    realm = f"{parts.scheme}://{parts.netloc}"
    query = {
        "openid.ns": OPENID_NS,
        "openid.mode": "checkid_setup",
        "openid.return_to": return_to,
        "openid.realm": realm,
        "openid.identity": IDENTIFIER_SELECT,
        "openid.claimed_id": IDENTIFIER_SELECT,
    }
    return STEAM_LOGIN + "?" + urllib.parse.urlencode(query)


def openid_params(query: "list[tuple[str, str]]") -> dict[str, str]:
    """The ``openid.*`` values of a request. The same name twice is refused: it is how a message gets smuggled."""
    found: dict[str, str] = {}
    for key, value in query:
        if not key.startswith("openid."):
            continue
        if key in found:
            raise LoginError("Steam's answer was not in the form expected. Try signing in again.")
        found[key] = value
    return found


def _nonce_time(nonce: str) -> Optional[float]:
    try:
        return datetime.strptime(nonce[:20], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def validate_response(params: Mapping[str, str], *, return_to: str, now: Optional[float] = None) -> int:
    """Check what Steam sent back and return the SteamID64. Raises ``LoginError`` if anything is off.

    This does not ask Steam to confirm; call ``verify_with_steam`` for that after this passes.
    """
    now = time.time() if now is None else now
    refused = LoginError("Steam's answer could not be trusted, so you were not signed in. Try again.")

    if params.get("openid.mode") == "cancel":
        raise LoginError("The Steam sign-in was cancelled.")
    if params.get("openid.ns") != OPENID_NS:
        raise refused
    if params.get("openid.mode") != "id_res":
        raise refused
    if params.get("openid.op_endpoint") != STEAM_LOGIN:
        raise refused
    if params.get("openid.return_to") != return_to:
        raise refused

    claimed = params.get("openid.claimed_id", "")
    found = CLAIMED_ID.fullmatch(claimed)
    if not found or params.get("openid.identity") != claimed:
        raise refused
    steam_id = int(found.group(1))
    if not 1 <= steam_id - STEAM_ID64_BASE <= 0xFFFFFFFF:
        raise refused

    signed = set(params.get("openid.signed", "").split(","))
    if not REQUIRED_SIGNED <= signed or not params.get("openid.sig"):
        raise refused

    sent = _nonce_time(params.get("openid.response_nonce", ""))
    if sent is None or abs(now - sent) > NONCE_MAX_AGE_S:
        raise refused
    return steam_id


def account_id_of(steam_id64: int) -> int:
    return steam_id64 - STEAM_ID64_BASE


Sender = Callable[[str, bytes], str]


def _post_to_steam(url: str, body: bytes) -> str:
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Lodestar"},
    )
    with urllib.request.urlopen(request, timeout=10) as reply:  # certificate checking stays on
        return reply.read(4096).decode("utf-8", "replace")


def verify_with_steam(params: Mapping[str, str], send: Sender = _post_to_steam) -> bool:
    """Ask Steam whether it really sent this message. True only for an exact ``is_valid:true``."""
    form = {k: v for k, v in params.items() if k.startswith("openid.")}
    form["openid.mode"] = "check_authentication"
    try:
        answer = send(STEAM_LOGIN, urllib.parse.urlencode(form).encode("ascii"))
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise LoginError("Couldn't reach Steam to confirm the sign-in. Check your connection and try again.") from err
    lines = [line.strip() for line in answer.splitlines()]
    return "is_valid:true" in lines


# --- the signed state used on the public site -----------------------------------------------------------------------


def public_return_to(public_url: str, state: str) -> str:
    """The address Steam sends the browser back to. Built from the site's own configured address, never from a request."""
    return public_url.rstrip("/") + "/auth/steam/callback?" + urllib.parse.urlencode({"state": state})


def issue_state(key: bytes, owner: str, *, now: Optional[float] = None) -> str:
    """A state that proves this sign-in was started by the browser whose session is ``owner``."""
    return session.seal(key, "steam-state", {"o": owner, "n": secrets.token_hex(6)}, now=now)


def check_state(key: bytes, state: Optional[str], owner: Optional[str], *, now: Optional[float] = None) -> bool:
    """True if ``state`` was issued here, for this session, within the last ten minutes."""
    if not owner:
        return False
    payload = session.unseal(key, "steam-state", state, max_age=STATE_TTL_S, now=now)
    return bool(payload) and isinstance(payload.get("o"), str) and secrets.compare_digest(payload["o"], owner)
