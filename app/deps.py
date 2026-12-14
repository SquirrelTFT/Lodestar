"""Shared dependencies: the one data source, the one store, and who is asking.

Route modules import from here (not from ``main``) so they can be added without touching ``main.py``.
Tests replace these with ``app.dependency_overrides[get_source] = ...`` and set ``deps._store``.
"""

from __future__ import annotations

import os

from fastapi import Request, Response

from . import config
from .budget import build_source
from .source import DataSource
from .store import Store, default_db_path

_source: DataSource | None = None
_store: Store | None = None

LOCAL_OWNER = "local"


def get_source() -> DataSource:
    """One shared client per process (it keeps an HTTP connection pool and a cache)."""
    global _source
    if _source is None:
        _source = build_source(os.environ.get("DEADLOCK_API_KEY") or None)
    return _source


def get_store() -> Store:
    """The history database (created on first use)."""
    global _store
    if _store is None:
        _store = Store(default_db_path())
    return _store


def current_owner(request: Request, response: Response = None) -> str:  # type: ignore[assignment]
    """Whose data this request may read and write.

    On a personal computer there is one person, so this is always ``"local"``. On the public site it comes from the signed
    session cookie (see ``session.py``): ``"steam:<account id>"`` for someone signed in with Steam, ``"anon:<token>"`` for a
    visitor. Every table that holds a person's own notes, plans or settings has an ``owner`` column and every query on it
    filters by the value returned here. A route that writes data should take this as a dependency: the first change by a new
    visitor is what hands them a session cookie.
    """
    if not config.is_public():
        return LOCAL_OWNER
    from . import session

    return session.resolve_owner(request, response)


def owner_account_id(owner: str) -> int | None:
    """The Steam account behind an owner (``"steam:<account id>"``), or None for ``"local"`` and anonymous visitors."""
    if owner.startswith("steam:"):
        tail = owner[len("steam:"):]
        if tail.isdigit() and 0 < int(tail) <= 4_294_967_295:
            return int(tail)
    return None
