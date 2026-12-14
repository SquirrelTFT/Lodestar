"""Run mode and a few settings read from the environment.

``LODESTAR_MODE=local`` (the default) is the double-click app on one person's computer: one person, one database, no sign-in
needed. ``LODESTAR_MODE=public`` is the website: many visitors, each with their own session, limits on what one visitor can
cost, and stricter startup checks. Code that behaves differently in public mode asks ``is_public()``, never reads the
variable itself, so tests can switch modes with ``monkeypatch.setenv``.
"""

from __future__ import annotations

import os


def is_public() -> bool:
    return os.environ.get("LODESTAR_MODE", "local").strip().lower() == "public"


def env_int(name: str, default: int, *, low: int = 0, high: int | None = None) -> int:
    """An integer setting; a missing or unusable value gives ``default`` and the result is kept inside low..high."""
    try:
        value = int(os.environ.get(name, "").strip())
    except ValueError:
        value = default
    value = max(low, value)
    return min(value, high) if high is not None else value


def public_url() -> str | None:
    """The one address the public site is served at (used to build the Steam sign-in return address)."""
    value = os.environ.get("LODESTAR_PUBLIC_URL", "").strip().rstrip("/")
    return value or None
