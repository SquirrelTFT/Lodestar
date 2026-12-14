"""Per-visitor request limits.

A visitor is an IP address. Each kind of request has its own bucket of tokens that refills steadily, so a person clicking around is
never slowed, while a loop that asks for the same expensive page a hundred times a second is stopped after a few.

Three kinds of request:

* ``heavy``   pages that cost many calls to the Deadlock API or a lot of computing (analysis, a hero page, match and death maps)
* ``search``  looking a player up by name
* ``light``   everything else under ``/api``

Settings, requests per minute per visitor (``0`` switches that kind off). In local mode, on one person's computer, all three
are off unless you set them; in public mode they default to 20, 20 and 120:

* ``LODESTAR_RATE_HEAVY``   * ``LODESTAR_RATE_SEARCH``   * ``LODESTAR_RATE_LIGHT``
* ``LODESTAR_TRUSTED_PROXIES``  addresses (or ranges such as ``10.0.0.0/8``) of a reverse proxy in front of the app. Only a request
  that arrives from one of these may say who the real visitor is, through ``X-Forwarded-For``. Without it that header is ignored,
  because anyone could write anything in it.
"""

from __future__ import annotations

import ipaddress
import math
import os
import re
import time
from collections import OrderedDict
from typing import Awaitable, Callable

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .config import env_int, is_public

BURST_SHARE = 0.4  # a visitor may spend this share of a minute's allowance at once (20 a minute: a burst of 8)
MAX_BUCKETS = 20_000
SWEEP_EVERY_S = 60.0

DEFAULTS_PUBLIC = {"heavy": 20, "search": 20, "light": 120}
ENV_NAMES = {"heavy": "LODESTAR_RATE_HEAVY", "search": "LODESTAR_RATE_SEARCH", "light": "LODESTAR_RATE_LIGHT"}

# Routes that cost real work. Other agents' feature routes that fan out to the API belong here too.
HEAVY_PREFIXES = [
    "/api/analyze",
    "/api/deathmap/",
    "/api/match/",
    "/api/compare",
    "/api/pace",
    "/api/habits", "/api/buildcheck",
    "/api/people",
    "/api/duo",
    "/api/practice",
    "/api/pool",
]
_HERO_PAGE = re.compile(r"^/api/heroes/\d+/?$")
EXEMPT = frozenset({"/api/health"})


def classify(path: str) -> str | None:
    """Which bucket a request path draws from, or None when it is not limited (pages, scripts, the health check)."""
    if not path.startswith("/api/") or path in EXEMPT:
        return None
    if path.startswith("/api/search/") or path.startswith("/api/auth/"):
        return "search"  # name search and Steam sign-in: cheap for us, but worth keeping slow for anyone hammering them
    if _HERO_PAGE.match(path) or any(path == p.rstrip("/") or path.startswith(p) for p in HEAVY_PREFIXES):
        return "heavy"
    return "light"


def limits() -> dict[str, int]:
    """Requests per minute for each kind, read now so a change to the environment applies without a restart."""
    default = DEFAULTS_PUBLIC if is_public() else {"heavy": 0, "search": 0, "light": 0}
    return {kind: env_int(ENV_NAMES[kind], default[kind], low=0, high=1_000_000) for kind in ENV_NAMES}


def burst_of(per_minute: int) -> float:
    return float(max(1, round(per_minute * BURST_SHARE)))


# ---------------------------------------------------------------------- who is asking


def _networks(text: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    found = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            found.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return found


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text.strip().strip("[]"))
    except ValueError:
        return None


def client_ip(peer: str | None, forwarded_for: str | None, trusted: str | None = None) -> str:
    """The visitor's address. ``X-Forwarded-For`` counts only when the connection comes from a listed proxy, and then the
    answer is the first address, reading from the right, that is not itself one of our proxies (the left side is whatever
    the visitor chose to write)."""
    peer = peer or "unknown"
    if trusted is None:
        trusted = os.environ.get("LODESTAR_TRUSTED_PROXIES", "")
    networks = _networks(trusted)
    peer_address = _address(peer)
    if not networks or peer_address is None or not any(peer_address in n for n in networks) or not forwarded_for:
        return peer
    for hop in reversed([h for h in forwarded_for.split(",") if h.strip()]):
        address = _address(hop)
        if address is None:
            return peer  # not an address: do not guess
        if not any(address in n for n in networks):
            return str(address)
    return peer


# ---------------------------------------------------------------------- the buckets


class RateLimiter:
    """Token buckets keyed by (kind, visitor). Bounded: idle buckets are dropped, and the oldest go first if it still grows."""

    def __init__(self, *, max_buckets: int = MAX_BUCKETS, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_buckets = max_buckets
        self._clock = clock
        self._buckets: "OrderedDict[tuple[str, str], tuple[float, float]]" = OrderedDict()  # key -> (tokens, last seen)
        self._swept = clock()

    def __len__(self) -> int:
        return len(self._buckets)

    def check(self, kind: str, visitor: str, per_minute: int) -> int | None:
        """Spend one token. None means go ahead; a number is the whole seconds to wait."""
        if per_minute <= 0:
            return None
        now = self._clock()
        self._sweep(now, per_minute)
        burst = burst_of(per_minute)
        rate = per_minute / 60.0
        key = (kind, visitor)
        tokens, seen = self._buckets.get(key, (burst, now))
        tokens = min(burst, tokens + (now - seen) * rate)
        if tokens >= 1.0:
            self._buckets[key] = (tokens - 1.0, now)
            self._buckets.move_to_end(key)
            return None
        self._buckets[key] = (tokens, now)
        self._buckets.move_to_end(key)
        return max(1, math.ceil((1.0 - tokens) / rate))

    def _sweep(self, now: float, per_minute: int) -> None:
        if len(self._buckets) < self.max_buckets and now - self._swept < SWEEP_EVERY_S:
            return
        self._swept = now
        refill_s = burst_of(per_minute) / (per_minute / 60.0)  # after this long idle, any bucket is full again
        for key in [k for k, (_, seen) in self._buckets.items() if now - seen >= refill_s]:
            del self._buckets[key]
        while len(self._buckets) >= self.max_buckets:
            self._buckets.popitem(last=False)  # the one least recently used

    def clear(self) -> None:
        self._buckets.clear()


limiter = RateLimiter()

MESSAGE = "That is a lot of requests from one place in a short time. Wait {seconds} seconds and try again."


async def rate_limit(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Register with ``app.middleware("http")(rate_limit)``."""
    kind = classify(request.url.path)
    if kind is not None:
        per_minute = limits()[kind]
        if per_minute > 0:
            peer = request.client.host if request.client else None
            visitor = client_ip(peer, request.headers.get("x-forwarded-for"))
            wait = limiter.check(kind, visitor, per_minute)
            if wait is not None:
                return JSONResponse(
                    {"detail": MESSAGE.format(seconds=wait)},
                    status_code=429,
                    headers={"Retry-After": str(wait)},
                )
    return await call_next(request)
