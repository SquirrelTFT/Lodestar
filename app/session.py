"""Who is asking, on the public site.

On one computer there is one person and none of this is used (see ``deps.current_owner``). On the public site every visitor
gets a **session**: a cookie called ``lodestar_session`` that names an owner, signed with ``LODESTAR_SECRET`` so it cannot be
forged or edited.

* ``anon:<token>``  a visitor who has not signed in. Created the first time they change something (never on a plain page view).
* ``steam:<id>``    someone who signed in with Steam. The cookie is replaced when they sign in, and what they saved as an
                    anonymous visitor moves over.

The cookie is HttpOnly (scripts cannot read it), SameSite=Lax (other sites cannot make the browser send it with a request they
trigger), and Secure when the site's public address is https. It holds only the owner name and the time it was made; every
other fact is looked up on the server.

The same signing is used for two other short-lived things: the ``state`` of a Steam sign-in (so it works with more than one
worker and needs no memory on the server) and the key in a stream-overlay address (OBS has no cookie).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any

from fastapi import Request, Response

from . import config

COOKIE = "lodestar_session"
MAX_AGE_S = 30 * 86400
REFRESH_AFTER_S = 15 * 86400  # a session older than this is renewed the next time its owner changes something
MIN_SECRET_CHARS = 32
CLOCK_SKEW_S = 120
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
OWNER_PATTERN = re.compile(r"^(?:steam:[0-9]{1,10}|anon:[A-Za-z0-9_-]{22,64})$")


class SessionConfigError(RuntimeError):
    """The public site is not set up safely (no usable secret). Nothing should be served until it is."""


def secret() -> bytes:
    raw = os.environ.get("LODESTAR_SECRET", "")
    if len(raw) < MIN_SECRET_CHARS:
        raise SessionConfigError(f"LODESTAR_SECRET must be set to a random value of at least {MIN_SECRET_CHARS} characters.")
    return raw.encode("utf-8")


# ---------------------------------------------------------------------------------------------------- signing


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(key: bytes, label: str, body: str) -> str:
    return _b64(hmac.new(key, f"lodestar-{label}.{body}".encode("utf-8"), hashlib.sha256).digest())


def seal(key: bytes, label: str, payload: dict[str, Any], *, now: float | None = None) -> str:
    """``payload`` plus the time it was made, signed. ``label`` keeps a token made for one use from working for another."""
    body = _b64(json.dumps({**payload, "iat": int(time.time() if now is None else now)}, separators=(",", ":")).encode("utf-8"))
    return f"{body}.{_mac(key, label, body)}"


def unseal(key: bytes, label: str, token: str | None, *, max_age: float, now: float | None = None) -> dict[str, Any] | None:
    """The payload if the signature is right and the token is neither too old nor from the future. Otherwise None."""
    if not isinstance(token, str) or token.count(".") != 1 or len(token) > 2048:
        return None
    body, signature = token.split(".")
    if not hmac.compare_digest(signature.encode("ascii", "ignore"), _mac(key, label, body).encode("ascii")):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("iat"), int):
        return None
    age = (time.time() if now is None else now) - payload["iat"]
    if age > max_age or age < -CLOCK_SKEW_S:
        return None
    return payload


# ---------------------------------------------------------------------------------------------------- owners


def new_anon_owner() -> str:
    return "anon:" + secrets.token_urlsafe(16)  # 22 characters, 128 bits


def _secure_cookie() -> bool:
    return (config.public_url() or "").lower().startswith("https://")


def read_session(request: Request, *, now: float | None = None) -> tuple[str, int] | None:
    """(owner, made-at) from a valid session cookie, or None if there is none or it is forged, edited or expired."""
    payload = unseal(secret(), "session", request.cookies.get(COOKIE), max_age=MAX_AGE_S, now=now)
    owner = payload.get("o") if payload else None
    if not isinstance(owner, str) or not OWNER_PATTERN.match(owner):
        return None
    return owner, payload["iat"]


def read_owner(request: Request, *, now: float | None = None) -> str | None:
    found = read_session(request, now=now)
    return found[0] if found else None


def set_cookie(response: Response, owner: str, *, now: float | None = None) -> None:
    response.set_cookie(
        COOKIE,
        seal(secret(), "session", {"o": owner}, now=now),
        max_age=MAX_AGE_S,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_secure_cookie(),
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=_secure_cookie())


_last_noted: dict[str, float] = {}
NOTE_EVERY_S = 3600


def note_seen(owner: str, *, now: float | None = None) -> None:
    """Remember that this person is still around, at most once an hour, so idle anonymous visitors can be forgotten."""
    stamp = time.time() if now is None else now
    if stamp - _last_noted.get(owner, 0) < NOTE_EVERY_S:
        return
    try:
        from . import deps

        deps.get_store().touch_owner(owner, now=int(stamp), min_interval=NOTE_EVERY_S)
    except Exception:  # bookkeeping must never fail a request
        return
    if len(_last_noted) > 10_000:
        _last_noted.clear()
    _last_noted[owner] = stamp


def resolve_owner(request: Request, response: Response | None) -> str:
    """The owner for this request (public mode).

    A valid cookie names the owner. With none, the visitor is a new anonymous one; a cookie is handed out only when they
    *change* something (a POST, PUT or DELETE), so browsing and crawlers never create sessions. A visitor without a cookie
    who only reads gets a throwaway name that owns nothing.
    """
    cached = getattr(request.state, "lodestar_owner", None)
    if cached:
        return cached
    found = read_session(request)
    writes = request.method not in SAFE_METHODS and response is not None
    if found:
        owner, made = found
        if writes and time.time() - made > REFRESH_AFTER_S:
            set_cookie(response, owner)
        note_seen(owner)
    else:
        owner = new_anon_owner()
        if writes:
            set_cookie(response, owner)
            note_seen(owner)
    request.state.lodestar_owner = owner
    return owner


# ---------------------------------------------------------------------------------------------------- overlay keys


def overlay_key(account_id: int) -> str:
    """The key that lets a stream overlay read one account's overlay. OBS has no cookie, so the address carries it.

    Only someone signed in as that account is shown it (``/api/me``), and it cannot be worked out for another account.
    """
    digest = hmac.new(secret(), f"lodestar-overlay.{int(account_id)}".encode("ascii"), hashlib.sha256).digest()
    return _b64(digest[:16])


def overlay_key_ok(account_id: int, key: str | None) -> bool:
    if not key:
        return False
    try:
        return hmac.compare_digest(key.encode("utf-8"), overlay_key(account_id).encode("ascii"))
    except SessionConfigError:
        return False


# ---------------------------------------------------------------------------------------------------- housekeeping

HOUSEKEEPING_EVERY_S = 3600


def housekeeping_limits() -> dict[str, int]:
    return {
        "anon_ttl_days": config.env_int("LODESTAR_ANON_TTL_DAYS", 30, low=1, high=3650),
        "max_game_rows": config.env_int("LODESTAR_MAX_GAME_ROWS", 500_000, low=1_000),
        "max_anonymous_owners": config.env_int("LODESTAR_MAX_OWNERS", 50_000, low=100),
    }


async def housekeeping_loop(get_store, interval: float = HOUSEKEEPING_EVERY_S) -> None:
    """Forget visitors who never came back and trim what grew too big, now and then every hour. Never raises."""
    import asyncio

    while True:
        try:
            await asyncio.to_thread(lambda: get_store().housekeeping(**housekeeping_limits()))
        except asyncio.CancelledError:
            raise
        except Exception:  # a failed tidy-up is tried again next hour; the site keeps running
            pass
        await asyncio.sleep(interval)
