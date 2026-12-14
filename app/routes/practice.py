"""Practice plan routes: read the plan, start one, drop it.

A plan belongs to a person (the owner) and is about one tracked account. In public mode a visitor may only plan for the account
they signed in with; on a personal computer any analysed account is fine. The client never sends a target: the server takes the
stat and its target from what the last analysis stored, so a plan cannot disagree with the report card.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam
from pydantic import BaseModel, ConfigDict, Field

from .. import practice
from ..config import is_public
from ..deps import current_owner, get_store, owner_account_id
from ..store import Store

router = APIRouter()

AccountId = Annotated[int, PathParam(ge=1, le=4_294_967_295, description="Deadlock account id")]

OWN_ACCOUNT_ONLY = "Practice plans are for your own account. Sign in with Steam to make one."


class PlanIn(BaseModel):
    """What the page may send. Unknown fields are refused, so there is no way to ask for a target of your own."""

    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(ge=1, le=4_294_967_295)
    metric: str | None = Field(None, max_length=40, description="The stat the page is showing; refused if the report has moved on")
    replace: bool = Field(False, description="Replace a plan that is still running")


def _now() -> int:
    return int(time.time())


def _allowed(owner: str, account_id: int) -> bool:
    return not is_public() or owner_account_id(owner) == account_id


def _unavailable(error: Exception) -> HTTPException:
    return HTTPException(503, "The saved history could not be opened, so plans are switched off for now.")


def _view(store: Store, owner: str, account_id: int) -> dict[str, Any]:
    """Everything the tile needs: the running plan with its progress, or what a new one would be, plus finished plans."""
    state = practice.normalise_state(store.owner_get(owner, practice.PLAN_KEY.format(account_id=account_id)))
    games = store.load_games(account_id)
    inputs = store.cache_get(practice.INPUTS_KIND, 0, account_id)
    focus = store.get_focus(account_id)
    active = state["active"]
    result = practice.progress(active, games) if active else None
    suggestion = practice.suggest(inputs)
    stat = (result or {}).get("metric") or ((suggestion["stat"] or {}).get("key"))
    return {
        "restricted": None,
        "plan": result,
        "suggestion": None if result and not result["done"] else suggestion,
        "history": state["history"],
        "goal_overlap": practice.overlap_with_goal(stat, focus),
        "saved_games": len(games),
        "analysed_at": (inputs or {}).get("saved_at"),
        "compare": {"bracket": (inputs or {}).get("bracket"), "mode": (inputs or {}).get("compare")},
    }


@router.get("/api/plan/{account_id}")
def plan_view(account_id: AccountId, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    if not _allowed(owner, account_id):
        return {"restricted": OWN_ACCOUNT_ONLY, "plan": None, "suggestion": None, "history": [], "goal_overlap": None,
                "saved_games": 0, "analysed_at": None, "compare": {"bracket": None, "mode": None}}
    try:
        return _view(store, owner, account_id)
    except (sqlite3.Error, OSError) as err:
        raise _unavailable(err) from err


@router.post("/api/plan")
def plan_start(body: PlanIn, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Start a plan on the stat the last analysis found weakest."""
    if not _allowed(owner, body.account_id):
        raise HTTPException(403, OWN_ACCOUNT_ONLY)
    key = practice.PLAN_KEY.format(account_id=body.account_id)
    try:
        games = store.load_games(body.account_id)
        inputs = store.cache_get(practice.INPUTS_KIND, 0, body.account_id)
        suggestion = practice.suggest(inputs)
        stat = suggestion["stat"]
        if stat is None:
            status = 422 if suggestion["state"] == "unavailable" else 409
            raise HTTPException(status, suggestion["message"])
        if body.metric is not None and body.metric != stat["key"]:
            raise HTTPException(409, "Your report card has changed since this page loaded. Reload it and look at the plan again.")
        if not games:
            raise HTTPException(422, "Analyse this player first so there is a starting point to measure against.")
        state = practice.normalise_state(store.owner_get(owner, key))
        now = _now()
        running = state["active"]
        archived = None
        if running:
            result = practice.progress(running, games)
            if not result["done"] and not body.replace:
                raise HTTPException(409, f"You already have a plan on {result['label']}. Drop it or choose to replace it.")
            archived = result
        state = practice.with_archived(state, archived, now=now)
        plan = practice.start_plan(stat, games, inputs, now=now)
        plan["optional"] = suggestion["state"] == "minor"
        state["active"] = plan
        store.owner_set(owner, key, state)
        return _view(store, owner, body.account_id)
    except (sqlite3.Error, OSError) as err:
        raise _unavailable(err) from err


@router.delete("/api/plan/{account_id}")
def plan_drop(account_id: AccountId, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Drop the running plan (or file a finished one). Games already counted are kept in the history of finished plans."""
    if not _allowed(owner, account_id):
        raise HTTPException(403, OWN_ACCOUNT_ONLY)
    key = practice.PLAN_KEY.format(account_id=account_id)
    try:
        state = practice.normalise_state(store.owner_get(owner, key))
        if state["active"] is None:
            raise HTTPException(404, "There is no plan to drop.")
        result = practice.progress(state["active"], store.load_games(account_id))
        store.owner_set(owner, key, practice.with_archived(state, result, now=_now()))
        return _view(store, owner, account_id)
    except (sqlite3.Error, OSError) as err:
        raise _unavailable(err) from err
