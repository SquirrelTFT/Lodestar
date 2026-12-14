"""Notes and tags routes. Every query is for the person asking (``current_owner``); nobody can read anyone else's notes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import notes
from ..config import is_public
from ..deps import current_owner, get_store, owner_account_id
from ..store import Store

router = APIRouter()

Scope = Literal["match", "player"]


def _refuse(error: notes.NoteError) -> HTTPException:
    return HTTPException(error.status, str(error))


class NoteIn(BaseModel):
    scope: Scope
    target_id: int = Field(ge=1, le=notes.MAX_MATCH_ID)
    account_id: int = Field(0, ge=0, le=notes.MAX_ACCOUNT_ID)
    # generous raw limits only stop absurd bodies; the real limits are checked after cleaning, with clear messages
    tags: list[str] = Field(default_factory=list, max_length=40)
    body: str = Field("", max_length=4000)


def _body(note: dict[str, Any] | None) -> dict[str, Any]:
    return {"note": note, "tag_list": list(notes.FIXED_TAGS), "limits": notes.limits()}


@router.get("/api/notes")
def note_get(
    scope: Scope,
    target_id: int = Query(ge=1, le=notes.MAX_MATCH_ID),
    account_id: int = Query(0, ge=0, le=notes.MAX_ACCOUNT_ID),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    try:
        return _body(notes.get_note(store, owner, scope, target_id, account_id))
    except notes.NoteError as error:
        raise _refuse(error) from error


@router.put("/api/notes")
def note_put(body: NoteIn, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    try:
        saved = notes.put_note(store, owner, body.scope, body.target_id, body.account_id, body.tags, body.body)
    except notes.NoteError as error:
        raise _refuse(error) from error
    return {**_body(saved), "removed": saved is None, "total": notes.count_notes(store, owner)}


@router.delete("/api/notes")
def note_delete(
    scope: Scope,
    target_id: int = Query(ge=1, le=notes.MAX_MATCH_ID),
    account_id: int = Query(0, ge=0, le=notes.MAX_ACCOUNT_ID),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    try:
        removed = notes.delete_note(store, owner, scope, target_id, account_id)
    except notes.NoteError as error:
        raise _refuse(error) from error
    return {**_body(None), "removed": removed, "total": notes.count_notes(store, owner)}


@router.get("/api/notes/summary")
def note_summary(
    account_id: int | None = Query(None, ge=1, le=notes.MAX_ACCOUNT_ID),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    """The person's recent notes, and what their tags say about one player's games (when ``account_id`` is given)."""
    analysis = None
    if account_id is not None:
        # Public mode keeps game history only for the signed-in player, so the analysis can only run for that account.
        allowed = not is_public() or owner_account_id(owner) == account_id
        analysis = notes.tag_analysis(store, owner, account_id, allowed=allowed)
    return {
        "notes": notes.recent_notes(store, owner),
        "total": notes.count_notes(store, owner),
        "analysis": analysis,
        "tag_list": list(notes.FIXED_TAGS),
        "limits": notes.limits(),
    }
