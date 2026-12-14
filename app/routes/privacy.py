"""Your data: download everything Lodestar keeps for you, or delete it.

Works the same on a personal computer and on the public site. On a personal computer all of the database is yours, so
"your data" is all of it. On the public site it is what is stored under your session's owner (saved players, goals, notes
and the other feature tables) plus the saved match history of the account you signed in as, if you did.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from .. import config, session
from ..deps import current_owner, get_store, owner_account_id
from ..store import Store

router = APIRouter()


def _scope(owner: str) -> dict[str, Any]:
    if config.is_public():
        return {"account_id": owner_account_id(owner), "everything": False}
    return {"account_id": None, "everything": True}


@router.get("/api/me/export")
def export_my_data(store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> JSONResponse:
    """Everything stored for you, as a JSON file."""
    data = store.export_owner(owner, **_scope(owner))
    return JSONResponse(
        data,
        headers={"Content-Disposition": 'attachment; filename="lodestar-my-data.json"', "Cache-Control": "no-store"},
    )


@router.delete("/api/me/data")
def delete_my_data(response: Response, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Delete everything stored for you and, on the public site, end this session."""
    try:
        removed = store.delete_owner(owner, **_scope(owner))
    except sqlite3.Error:
        return JSONResponse({"detail": "Lodestar couldn't delete your data just now. Try again in a moment."}, status_code=503)  # type: ignore[return-value]
    if config.is_public():
        session.clear_cookie(response)
    return {"deleted": True, "removed": removed, "signed_out": True}
