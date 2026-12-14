"""Keeps other websites from using the app, and sets the browser's safety rules for every page.

Lodestar on a personal computer listens only on that computer, but a web page open in another tab can still send requests
to ``127.0.0.1``. On the public website the same pages are reachable by anyone. The checks below apply in both modes:

* **Host check.** A request must name this app (127.0.0.1 or localhost on a personal computer; the public address on the
  website). A page that tricks the browser into treating its own domain as 127.0.0.1 ("DNS rebinding") arrives with its own
  domain as the host, and is refused.
* **Cross-site check on the API.** Browsers say how a request relates to the page that caused it in ``Sec-Fetch-Site``. An
  ``/api`` request that another website caused (``cross-site`` or ``same-site``), even a plain image tag, is refused. Requests
  from the app's own pages (``same-origin``), typed addresses and the stream overlay (``none``, or no header) work as before.
* **Same-origin check on changes.** A request that changes something (save a player, start a goal, sign out) must not name a
  different website in its ``Origin`` header.
* **Browser rules.** Every response carries a Content-Security-Policy (only this app's own scripts run, nothing is loaded from
  other sites except pictures), no sniffing, no referrer, and no camera, microphone or location. Only Lodestar's own pages may
  frame Lodestar (the Share tab previews the stream overlay in a frame).
* **Read-only switch.** ``LODESTAR_READONLY=1`` makes the site refuse everything that changes anything, for an emergency.

On the public website set ``LODESTAR_MODE=public`` and ``LODESTAR_PUBLIC_URL``; the allowed host is then taken from that
address. ``LODESTAR_ALLOWED_HOSTS`` (comma separated) adds extra names, such as a platform's health-check name. A ``*`` there is
refused at startup in public mode (see ``startup.py``) and ignored by this module.
"""

from __future__ import annotations

import os
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .config import is_public, public_url

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
READONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
FOREIGN_SITES = frozenset({"cross-site", "same-site"})

#: The page's rules. Scripts and fonts must come from this app; pictures may come from anywhere over https (hero and item
#: art is served from the API's own hosts). Styles allow inline attributes because the scripts set some.
CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' https: data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "frame-ancestors 'self'",
    "base-uri 'none'",
    "object-src 'none'",
    "form-action 'self'",
))
PERMISSIONS_POLICY = ", ".join(
    f"{name}=()" for name in (
        "accelerometer", "camera", "geolocation", "gyroscope", "magnetometer", "microphone", "payment", "usb", "interest-cohort",
    )
)


def host_name(header: str) -> str:
    """The host part of a Host header, lower case and without the port."""
    header = header.strip().lower()
    if header.startswith("["):  # [::1]:8000
        return header.split("]", 1)[0] + "]"
    return header.split(":", 1)[0]


def _listed_hosts() -> set[str]:
    return {part.strip().lower() for part in os.environ.get("LODESTAR_ALLOWED_HOSTS", "").split(",") if part.strip()}


def allowed_hosts() -> "set[str] | None":
    """The host names this app answers to. None means any host (only possible on a personal computer, with ``*``)."""
    listed = _listed_hosts()
    if is_public():
        # On the website the one real address comes from LODESTAR_PUBLIC_URL, and "*" is never honoured.
        listed.discard("*")
        url = public_url()
        host = urlsplit(url).hostname if url else None
        return listed | ({host.lower()} if host else set())
    if "*" in listed:
        return None
    return set(LOCAL_HOSTS) | listed


def read_only() -> bool:
    return os.environ.get("LODESTAR_READONLY", "").strip().lower() in ("1", "true", "yes", "on")


def refusal(request: Request) -> "tuple[int, str] | None":
    path = request.url.path
    if read_only() and request.method not in READONLY_METHODS and path != "/api/health":
        return 503, "Lodestar is read-only right now."
    allowed = allowed_hosts()
    host_header = request.headers.get("host", "")
    # The platform's own health check calls the server by its internal address, so the website answers /api/health to any host.
    host_ok = allowed is None or host_name(host_header) in allowed or (is_public() and path == "/api/health")
    if not host_ok:
        return 400, "This app only answers requests sent to its own address."
    if path.startswith("/api/") and request.headers.get("sec-fetch-site", "").lower() in FOREIGN_SITES:
        return 403, "This request came from another website, so it was not carried out."
    origin = request.headers.get("origin")
    if request.method in UNSAFE_METHODS and origin is not None:
        if urlsplit(origin).netloc.lower() != host_header.strip().lower():
            return 403, "This request came from another website, so it was not carried out."
    return None


def add_headers(request: Request, response: Response) -> Response:
    """The browser rules on every response, and the few per-path ones (never indexed, never stored)."""
    headers = response.headers
    headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Permissions-Policy"] = PERMISSIONS_POLICY
    path = request.url.path
    if path.startswith("/api/"):
        headers["X-Robots-Tag"] = "noindex"
    if path == "/api/me" or path.startswith(("/api/me/", "/api/auth/")):
        headers["Cache-Control"] = "no-store"
    return response


async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    problem = refusal(request)
    if problem:
        status, message = problem
        return add_headers(request, JSONResponse({"detail": message}, status_code=status))
    return add_headers(request, await call_next(request))
