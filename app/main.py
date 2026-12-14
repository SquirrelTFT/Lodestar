"""FastAPI app: one JSON endpoint plus the single-page UI."""

from __future__ import annotations

import asyncio
import math
import os
import re
import sqlite3
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Awaitable, Literal, TypeVar

from deadlock_sdk import DeadlockError, decode_badge, to_account_id
from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request, Response as ResponseParam
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, budget, config, deps, heatmap, session, startup
from . import matchgrade
from . import insights as insight_engine
from . import practice
from . import progress as tracker
from . import reportcard
from . import steamauth
from .authpage import auth_page
from .coach import MATCHMAKING_MODES, NORMAL_GAME_MODE, NotEnoughData, baseline_by_hero, build_report
from .builds import load_build_data
from .heroes import hero_catalog, hero_detail, hero_icon, item_index
from .matchdetail import MatchUnavailable, parse_match
from .deps import current_owner, get_source, get_store, owner_account_id  # noqa: F401  (re-exported: tests override main.get_source)
from .source import DataSource, SdkSource  # noqa: F401
from .ratelimit import rate_limit
from .security import guard
from .store import FAVORITE_GROUPS, LOCAL_OWNER, MAX_FAVORITES, Store, default_db_path  # noqa: F401

STATIC_DIR = Path(__file__).parent / "static"

T = TypeVar("T")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    startup.check_public_settings()
    tidy = asyncio.create_task(session.housekeeping_loop(get_store)) if config.is_public() else None
    yield
    if tidy is not None:
        tidy.cancel()
        try:
            await tidy
        except asyncio.CancelledError:
            pass
    if deps._source is not None:
        await deps._source.aclose()


app = FastAPI(title="Lodestar", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(guard)
app.middleware("http")(rate_limit)  # a visitor over their limit is turned away before any handler runs


@app.middleware("http")
async def revalidate(request: Request, call_next):
    """Make the window check for a newer page, script or stylesheet every time instead of trusting its saved copy.

    Without this a browser may keep showing files from before an update for a while. It is cheap: an unchanged file
    is answered with a short "not modified".
    """
    response = await call_next(request)
    path = request.url.path
    if path in ("/", "/overlay") or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

MAX_ACCOUNT_ID = 4_294_967_295
AccountId = Annotated[int, PathParam(ge=1, le=MAX_ACCOUNT_ID, description="Deadlock account id (the low 32 bits of a SteamID64)")]
QueryAccountId = Annotated[int, Query(ge=1, le=MAX_ACCOUNT_ID, description="Deadlock account id (the low 32 bits of a SteamID64)")]

_ERRORS: dict[str, tuple[int, str]] = {
    "FORBIDDEN": (403, "This player's profile is private (they opted out of tracking), so there is no data to analyse."),
    "NOT_FOUND": (404, "The Deadlock API has no data for that player yet."),
    "RATE_LIMITED": (429, "The Deadlock API is rate limiting requests right now. Wait a minute and try again."),
    "BAD_REQUEST": (400, "The Deadlock API rejected the request."),
    "QUERY_TIMEOUT": (504, "The Deadlock API took too long to answer. Try again in a moment."),
}


def _http_error(err: DeadlockError) -> HTTPException:
    status, message = _ERRORS.get(
        getattr(err, "code", ""), (502, "The Deadlock API returned an error. Try again in a moment.")
    )
    headers = None
    retry = getattr(err, "retry_after", None)
    if status == 429 and isinstance(retry, (int, float)) and retry > 0:
        headers = {"Retry-After": str(min(int(math.ceil(retry)), 3600))}
    return HTTPException(status_code=status, detail=message, headers=headers)


async def _optional(coro: Awaitable[T]) -> T | None:
    """Nice-to-have data (avatar, art). A failure just means the UI shows a fallback."""
    try:
        return await coro
    except DeadlockError:
        return None


def _safe_url(url: Any) -> str | None:
    """Only pass http(s) image links on to the browser."""
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        return url
    return None


def _clean_icons(node: Any) -> Any:
    """Walk a response and null out any `icon` that is not an http(s) link."""
    if isinstance(node, dict):
        return {k: (_safe_url(v) if k == "icon" else _clean_icons(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_clean_icons(v) for v in node]
    return node


@app.get("/api/health")
async def health() -> dict[str, str]:
    """Which version this is, and a fingerprint of its data folder (the launcher uses both to tell copies apart)."""
    return {"status": "ok", "version": __version__, "data_id": startup.data_folder_id()}


@app.get("/api/analyze")
async def analyze(
    player: str = Query(..., min_length=1, max_length=200, description="Steam profile URL, SteamID64, [U:1:x] or account id"),
    compare: Literal["current", "next"] = Query("current", description="Compare against your rank bracket or the one above"),
    tier: int | None = Query(None, ge=1, le=11, description="Override the rank tier (1 = Initiate ... 11 = Eternus)"),
    matches: int = Query(100, ge=10, le=500),
    min_minutes: int = Query(25, ge=5, le=100),
    max_minutes: int = Query(45, ge=10, le=116),
    days: int = Query(30, ge=7, le=90),
    tz: int = Query(0, ge=-840, le=840, description="Minutes the player's clock is ahead of UTC (for time-of-day insights)"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    if min_minutes >= max_minutes:
        raise HTTPException(422, "min_minutes must be smaller than max_minutes.")

    try:
        account_id = to_account_id(player.strip())
    except (DeadlockError, ValueError):
        raise HTTPException(
            400,
            "Couldn't read that player id. Use a steamcommunity.com/profiles/... URL, a SteamID64, "
            "a [U:1:x] id or a Deadlock account id. Custom steamcommunity.com/id/... names can't be resolved.",
        ) from None

    try:
        rank, history, hero_stats, hero_meta, profile, rank_assets = await asyncio.gather(
            _optional(source.rank(account_id)),
            source.match_history(account_id),
            source.player_hero_stats(account_id),
            _optional(source.heroes()),
            _optional(source.profile(account_id)),
            _optional(source.ranks()),
        )
    except DeadlockError as err:
        _forget_if_private(store, account_id, err)
        raise _http_error(err) from err

    # On the public site saved history is kept only for the signed-in person's own account, so looking someone up never
    # stores (or shows back) their games.
    keep = _may_keep_history(owner, account_id)
    saved = _safely(store.save_games, account_id, history) if keep else None  # keep history even if this analysis fails below
    _overlay_cache.pop(account_id, None)  # a fresh look at the games should reach any open overlay

    badge = int((rank or {}).get("badge") or 0)
    own_tier = tier or badge // 10
    if own_tier < 1:
        raise HTTPException(
            422,
            "This player's rank is unknown (no recent ranked match reports one). "
            "Choose a rank tier to compare against.",
        )
    target_tier = min(11, own_tier + 1) if compare == "next" else own_tier
    rank_assets = rank_assets or []
    bracket = decode_badge(target_tier * 10, rank_assets)

    try:
        baseline_rows = await source.baseline(
            min_badge=target_tier * 10,
            max_badge=target_tier * 10 + 9,
            since_unix=budget.since_unix(days),
            min_duration_s=min_minutes * 60,
            max_duration_s=max_minutes * 60,
        )
    except DeadlockError as err:
        raise _http_error(err) from err

    hero_meta = hero_meta or {}
    names = {hero_id: meta["name"] for hero_id, meta in hero_meta.items()}
    icons = {hero_id: url for hero_id, meta in hero_meta.items() if (url := _safe_url(meta.get("icon")))}

    try:
        report = await budget.offload(
            build_report,
            history=history,
            hero_stats=hero_stats,
            baseline_rows=baseline_rows,
            hero_names=names,
            hero_icons=icons,
            bracket_label=bracket.label,
            baseline_days=days,
            max_matches=matches,
            min_duration_s=min_minutes * 60,
            max_duration_s=max_minutes * 60,
        )
    except NotEnoughData as err:
        raise HTTPException(422, str(err)) from err

    if saved is not None and compare == "current" and tier is None:
        snapshot = tracker.snapshot_from_report(report)
        if snapshot:
            _safely(store.save_snapshot, account_id, {**snapshot, "bracket": bracket.label})
    report["user_card"] = reportcard.build_user_card(report)
    report["hero_cards"] = reportcard.build_hero_cards(report)
    report.pop("hero_metrics", None)  # the cards carry what the page needs
    report["tracking"] = _safely(_tracking, store, account_id, min_minutes, max_minutes, owner) if keep else None
    # Insights use everything saved, which can reach back further than the API's own window.
    saved_games = (_safely(store.load_games, account_id) if keep else None) or history
    report["insights"] = await budget.offload(insight_engine.build_insights, saved_games, tz_offset_min=tz, now=int(time.time()))

    own = decode_badge(badge, rank_assets) if badge else None
    profile = profile or {}
    _safely(_remember_profile, store, account_id, profile.get("name"), _safe_url(profile.get("avatar")), owner)
    report["player"] = {
        "account_id": account_id,
        "name": profile.get("name"),
        "avatar": _safe_url(profile.get("avatar")),
        "country": profile.get("country"),
        "profile_url": _safe_url(profile.get("profile_url")),
        "rank": own.label if own else None,
        "rank_image": _safe_url(own.image) if own else None,
        "tier": own_tier,
        "bracket": decode_badge(own_tier * 10, rank_assets).label,
    }
    report["compare"] = {
        "mode": compare,
        "bracket": bracket.label,
        "bracket_image": _safe_url(bracket.image),
        "min_badge": target_tier * 10,
        "max_badge": target_tier * 10 + 9,
    }
    _safely(practice.remember_inputs, store, report)  # a practice plan starts from what this analysis found
    return report


def _safely(func, *args: Any) -> Any:
    """History is a bonus. If the database is unavailable the analysis still works, just without it."""
    try:
        return func(*args)
    except (sqlite3.Error, OSError):
        return None


def _may_keep_history(owner: str, account_id: int) -> bool:
    """Saved games, snapshots and goals: always on a personal computer; on the public site only for your own account."""
    return not config.is_public() or owner_account_id(owner) == account_id


def _own_account_only(owner: str, account_id: int) -> None:
    """Public site: changing or reading saved history and goals is for the account you signed in with."""
    if not _may_keep_history(owner, account_id):
        raise HTTPException(403, "Saved history and goals are only kept for the account you signed in with.")


def _goal_owner(account_id: int) -> str:
    """Who a goal for this account belongs to: the person on a personal computer, or the account itself on the public site."""
    return f"steam:{account_id}" if config.is_public() else LOCAL_OWNER


def _forget_if_private(store: Store, account_id: int, err: DeadlockError) -> None:
    """The API says this player opted out of tracking: stop keeping and serving a saved copy of their history."""
    if getattr(err, "code", None) == "FORBIDDEN":
        _safely(store.purge_account, account_id)
        _overlay_cache.pop(account_id, None)


def _tracking(store: Store, account_id: int, min_minutes: int, max_minutes: int, owner: str = LOCAL_OWNER) -> dict[str, Any]:
    return tracker.tracking(
        games=store.load_games(account_id),
        focus=store.get_focus(account_id, owner),
        snapshots=store.snapshots(account_id, limit=40),
        past=store.past_focuses(account_id, owner=owner),
        window={"min_minutes": min_minutes, "max_minutes": max_minutes},
    )


class FocusIn(BaseModel):
    account_id: int = Field(ge=1, le=MAX_ACCOUNT_ID)
    metric: str = Field(min_length=1, max_length=40)
    target_games: int = Field(tracker.DEFAULT_TARGET_GAMES, ge=tracker.MIN_TARGET_GAMES, le=tracker.MAX_TARGET_GAMES)
    min_minutes: int = Field(25, ge=5, le=100)
    max_minutes: int = Field(45, ge=10, le=116)


@app.get("/api/tracking/{account_id}")
def tracking_view(
    account_id: AccountId,
    min_minutes: int = Query(25, ge=5, le=100),
    max_minutes: int = Query(45, ge=10, le=116),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    """Saved history, trend and goal progress. Reads only the local database."""
    _own_account_only(owner, account_id)
    return {"tracking": _tracking(store, account_id, min_minutes, max_minutes, owner)}


@app.post("/api/focus")
def focus_set(body: FocusIn, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Start a goal: work on one metric for the next N games."""
    _own_account_only(owner, body.account_id)
    if body.min_minutes >= body.max_minutes:
        raise HTTPException(422, "min_minutes must be smaller than max_minutes.")
    games = store.load_games(body.account_id)
    if not games:
        raise HTTPException(422, "Analyse this player first so there is a starting point to measure against.")
    latest = store.latest_snapshot(body.account_id)
    expected = (((latest or {}).get("metrics") or {}).get(body.metric) or {}).get("expected")
    try:
        focus = tracker.make_focus(
            body.metric,
            games,
            expected=expected,
            now=int(time.time()),
            target_games=body.target_games,
            min_minutes=body.min_minutes,
            max_minutes=body.max_minutes,
        )
    except (ValueError, NotEnoughData) as err:
        raise HTTPException(422, str(err)) from err
    old = store.get_focus(body.account_id, owner)
    if old:  # replacing a goal keeps its record
        store.end_focus(body.account_id, tracker.outcome_of(tracker.progress(old, games)), owner=owner)
    store.set_focus(body.account_id, focus, owner)
    _overlay_cache.pop(body.account_id, None)  # the overlay shows the goal, so do not make it wait for the cache
    return {"tracking": _tracking(store, body.account_id, body.min_minutes, body.max_minutes, owner)}


@app.delete("/api/focus/{account_id}")
def focus_end(account_id: AccountId, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Finish or drop the current goal. It moves to the log of past goals."""
    _own_account_only(owner, account_id)
    focus = store.get_focus(account_id, owner)
    if focus is None:
        raise HTTPException(404, "There is no active goal for this player.")
    games = store.load_games(account_id)
    store.end_focus(account_id, tracker.outcome_of(tracker.progress(focus, games)), owner=owner)
    _overlay_cache.pop(account_id, None)
    window = focus["window"]
    return {"tracking": _tracking(store, account_id, window["min_minutes"], window["max_minutes"], owner)}


# ---------------------------------------------------------------------- saved players


def _plain(value: str | None) -> str | None:
    """Trimmed text with anything that isn't printable dropped; empty becomes None."""
    text = "".join(ch for ch in (value or "") if ch.isprintable()).strip()
    return text or None


def _remember_profile(store: Store, account_id: int, name: Any, avatar: str | None, owner: str = LOCAL_OWNER) -> None:
    """After an analysis, keep a saved player's name and picture current, and the signed-in account's too."""
    name = _plain(name if isinstance(name, str) else None)
    store.touch_favorite(account_id, name=name, avatar=avatar, owner=owner)
    me = store.get_setting("me", owner)
    if isinstance(me, dict) and me.get("account_id") == account_id:
        store.set_setting("me", {**me, "name": name or me.get("name"), "avatar": avatar or me.get("avatar")}, owner)


class FavoriteIn(BaseModel):
    group: Literal["friend", "pro", "other"] = "friend"
    nickname: str | None = Field(None, max_length=40)
    name: str | None = Field(None, max_length=80)
    avatar: str | None = Field(None, max_length=500)


def _favorites_body(store: Store, owner: str = LOCAL_OWNER) -> dict[str, Any]:
    return {"favorites": store.favorites(owner), "limit": MAX_FAVORITES, "groups": list(FAVORITE_GROUPS)}


@app.get("/api/favorites")
def favorites_list(store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    return _favorites_body(store, owner)


@app.put("/api/favorites/{account_id}")
def favorite_save(
    account_id: AccountId, body: FavoriteIn, store: Store = Depends(get_store), owner: str = Depends(current_owner)
) -> dict[str, Any]:
    """Save a player, or change their group and nickname."""
    saved = store.save_favorite(
        account_id,
        group=body.group,
        nickname=_plain(body.nickname),
        name=_plain(body.name),
        avatar=_safe_url(body.avatar),
        owner=owner,
    )
    if not saved:
        raise HTTPException(409, f"You can save up to {MAX_FAVORITES} players. Remove one to add another.")
    return _favorites_body(store, owner)


@app.delete("/api/favorites/{account_id}")
def favorite_remove(account_id: AccountId, store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    if not store.delete_favorite(account_id, owner):
        raise HTTPException(404, "That player isn't in your saved list.")
    return _favorites_body(store, owner)


# ---------------------------------------------------------------------- find a player by name

SEARCH_LIMIT = 10
MIN_SEARCH_CHARS = 3
_VANITY_LINK = re.compile(r"steamcommunity\.com/id/([^/?#\s]+)", re.IGNORECASE)


def _search_result(
    row: dict[str, Any], rank_assets: list[dict[str, Any]], favorites: dict[int, dict[str, Any]], me_id: Any
) -> dict[str, Any]:
    """One match as the page draws it: tidy text, web-only links, rank label and whether it is already saved."""
    account_id = row["account_id"]
    badge = row.get("badge")
    rank = decode_badge(badge, rank_assets) if badge else None
    country = row.get("country")
    saved = favorites.get(account_id)
    return {
        "account_id": account_id,
        "name": _plain(row.get("name")),
        "real_name": None if config.is_public() else _plain(row.get("real_name")),  # a stranger's name is not ours to show
        "avatar": _safe_url(row.get("avatar")),
        "country": country.upper() if isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country) else None,
        "profile_url": _safe_url(row.get("profile_url")),
        "games_30d": row.get("games_30d"),
        "rank": rank.label if rank else None,
        "rank_image": _safe_url(rank.image) if rank else None,
        "saved_group": saved["group"] if saved else None,
        "nickname": saved["nickname"] if saved else None,
        "is_me": me_id is not None and me_id == account_id,
    }


@app.get("/api/search/players")
async def search_players(
    q: str = Query(..., max_length=200, description="A Steam name, or a profile link or player id"),
    inactive: bool = Query(False, description="Also look at players with no recent games"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
    owner: str = Depends(current_owner),
) -> dict[str, Any]:
    """Find players by Steam name. An id or profile link is looked up directly instead of searched for."""
    text = " ".join((_plain(q) or "").split())  # printable characters only, one space between words
    vanity = None
    account_id = None
    if match := _VANITY_LINK.search(text):
        # A custom steamcommunity.com/id/<name> link can't be turned into an id offline; its name is the best clue.
        vanity = text = match.group(1)
    else:
        try:
            account_id = to_account_id(text)
        except (DeadlockError, ValueError):
            account_id = None
    if account_id is None and len(text) < MIN_SEARCH_CHARS:
        raise HTTPException(422, f"Type at least {MIN_SEARCH_CHARS} characters to search by name.")

    favorites = {f["account_id"]: f for f in (_safely(store.favorites, owner) or [])}
    me = _safely(store.get_setting, "me", owner)
    me_id = me.get("account_id") if isinstance(me, dict) else None
    try:
        if account_id is not None:
            profile, rank_assets = await asyncio.gather(_optional(source.profile(account_id)), _optional(source.ranks()))
            profile = profile or {}
            rows = [{
                "account_id": account_id, "name": profile.get("name"), "real_name": None, "avatar": profile.get("avatar"),
                "country": profile.get("country"), "profile_url": profile.get("profile_url"), "games_30d": None, "badge": None,
            }]
        else:
            rows, rank_assets = await asyncio.gather(
                source.search_players(text, limit=SEARCH_LIMIT, include_inactive=inactive), _optional(source.ranks())
            )
    except DeadlockError as err:
        raise _http_error(err) from err
    return {
        "query": text,
        "kind": "id" if account_id is not None else "name",
        "from_link": vanity,
        "inactive_included": inactive,
        "results": [_search_result(row, rank_assets or [], favorites, me_id) for row in rows[:SEARCH_LIMIT]],
    }


# ---------------------------------------------------------------------- sign in with Steam

_attempts = steamauth.LoginAttempts()


def _desktop() -> bool:
    """True when the app runs in its own window (see launcher.py), where Steam is opened in the real browser."""
    return os.environ.get("LODESTAR_DESKTOP") == "1"


def _open_browser(url: str) -> bool:
    return webbrowser.open(url)


def _verify_with_steam(params: dict[str, str]) -> bool:
    return steamauth.verify_with_steam(params)


@app.post("/api/auth/steam/start")
def steam_start(request: Request, owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Begin a Steam sign-in. In the desktop window Steam opens in the default browser and the window waits."""
    if config.is_public():
        # The public site signs the state (tied to this visitor's session) and builds the return address from its own
        # configured address, never from the request, so it cannot be tricked into sending Steam's answer elsewhere.
        site = config.public_url()
        if not site:
            raise HTTPException(503, "Sign-in is not set up on this site yet.")
        return {"url": steamauth.login_url(steamauth.public_return_to(site, steamauth.issue_state(session.secret(), owner))), "opened": False}
    _state, return_to = _attempts.begin(str(request.base_url), desktop=_desktop())
    url = steamauth.login_url(return_to)
    opened = False
    if _desktop():
        try:
            opened = bool(_open_browser(url))
        except Exception:  # no browser to open is not a server error
            opened = False
    return {"url": url, "opened": opened}


def _public_callback(request: Request, store: Store) -> Response:
    """Steam's answer on the public site: check it, then swap this visitor's session for the signed-in one."""
    query = request.query_params.multi_items()
    states = [value for key, value in query if key == "state"]
    state = states[0] if len(states) == 1 else None
    site = config.public_url()
    visitor = session.read_owner(request)
    expired = "That sign-in link has expired, was started in another browser, or was already used. Start again from Lodestar."
    if not site or not steamauth.check_state(session.secret(), state, visitor):
        return auth_page(False, expired, 400)
    try:
        params = steamauth.openid_params(query)
        steam_id = steamauth.validate_response(params, return_to=steamauth.public_return_to(site, state))
        if not _verify_with_steam(params):
            raise steamauth.LoginError("Steam did not confirm the sign-in, so you were not signed in. Try again.")
    except steamauth.LoginError as err:
        return auth_page(False, str(err), 400)

    account_id = steamauth.account_id_of(steam_id)
    signed_in = f"steam:{account_id}"
    try:
        if visitor and visitor.startswith("anon:"):
            store.reassign_owner(visitor, signed_in)  # what they saved before signing in comes with them
        previous = store.get_setting("me", signed_in)
        same = isinstance(previous, dict) and previous.get("account_id") == account_id
        store.set_setting(
            "me",
            {
                "steam_id64": steam_id,
                "account_id": account_id,
                "name": previous.get("name") if same else None,
                "avatar": previous.get("avatar") if same else None,
                "signed_in_at": int(time.time()),
            },
            signed_in,
        )
        store.touch_owner(signed_in)
    except (sqlite3.Error, OSError):
        return auth_page(False, "Signed in with Steam, but Lodestar couldn't save it. Try again in a moment.", 500)
    reply = RedirectResponse("/?signed_in=1", status_code=303)
    session.set_cookie(reply, signed_in)
    return reply


@app.get("/auth/steam/callback", include_in_schema=False)
def steam_callback(request: Request, store: Store = Depends(get_store)) -> Response:
    if config.is_public():
        return _public_callback(request, store)
    query = request.query_params.multi_items()
    states = [value for key, value in query if key == "state"]
    attempt = _attempts.consume(states[0] if len(states) == 1 else None)
    if attempt is None:
        return auth_page(False, "That sign-in link has expired or was already used. Start again from Lodestar.", 400)
    try:
        params = steamauth.openid_params(query)
        steam_id = steamauth.validate_response(params, return_to=attempt.return_to)
        if not _verify_with_steam(params):
            raise steamauth.LoginError("Steam did not confirm the sign-in, so you were not signed in. Try again.")
    except steamauth.LoginError as err:
        _attempts.fail(str(err))
        return auth_page(False, str(err), 400)

    account_id = steamauth.account_id_of(steam_id)
    previous = _safely(store.get_setting, "me")
    same = isinstance(previous, dict) and previous.get("account_id") == account_id
    try:
        store.set_setting(
            "me",
            {
                "steam_id64": steam_id,
                "account_id": account_id,
                "name": previous.get("name") if same else None,
                "avatar": previous.get("avatar") if same else None,
                "signed_in_at": int(time.time()),
            },
        )
    except (sqlite3.Error, OSError):
        _attempts.fail("Signed in with Steam, but Lodestar couldn't save it on this computer.")
        return auth_page(False, "Signed in with Steam, but Lodestar couldn't save it on this computer.", 500)
    if attempt.desktop:
        return auth_page(True, "You can close this tab and go back to the Lodestar window.")
    return RedirectResponse("/?signed_in=1", status_code=303)


@app.get("/api/me")
def me(store: Store = Depends(get_store), owner: str = Depends(current_owner)) -> dict[str, Any]:
    """Who is signed in (on this computer, or in this browser on the public site), and why the last sign-in failed."""
    if config.is_public():
        account_id = owner_account_id(owner)  # from the signed session cookie, so it cannot be claimed by asking
        if account_id is None:
            return {"signed_in": False, "error": None}
        who = _safely(store.get_setting, "me", owner)
        who = who if isinstance(who, dict) else {}
        return {
            "signed_in": True,
            "account_id": account_id,
            "steam_id64": steamauth.STEAM_ID64_BASE + account_id,
            "name": who.get("name"),
            "avatar": _safe_url(who.get("avatar")),
            "overlay_key": session.overlay_key(account_id),  # for the overlay address in the Share tab; shown to nobody else
            "error": None,
        }
    who = _safely(store.get_setting, "me")
    error = _attempts.take_error()
    if not isinstance(who, dict) or not who.get("account_id"):
        return {"signed_in": False, "error": error}
    return {
        "signed_in": True,
        "account_id": who["account_id"],
        "steam_id64": who.get("steam_id64"),
        "name": who.get("name"),
        "avatar": _safe_url(who.get("avatar")),
        "error": error,
    }


@app.post("/api/auth/signout")
def sign_out(response: ResponseParam, store: Store = Depends(get_store)) -> dict[str, Any]:
    if config.is_public():
        session.clear_cookie(response)  # only this browser's session ends; what they saved is there when they sign in again
        return {"signed_in": False}
    store.delete_setting("me")
    return {"signed_in": False}


OVERLAY_TTL_S = 45  # an overlay polls about once a minute; this keeps several open overlays to one API call
_OVERLAY_CACHE_MAX = 64
_overlay_cache: dict[int, tuple[float, dict[str, Any]]] = {}


def _account_from(player: str) -> int:
    try:
        return to_account_id(player.strip())
    except (DeadlockError, ValueError):
        raise HTTPException(
            400,
            "Couldn't read that player id. Use a steamcommunity.com/profiles/... URL, a SteamID64, "
            "a [U:1:x] id or a Deadlock account id.",
        ) from None


@app.get("/api/overlay")
async def overlay_data(
    player: str = Query(..., min_length=1, max_length=200),
    key: str | None = Query(None, max_length=64, description="Public site only: the key from the Share tab"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The stream overlay's data: this sitting's record and the active goal. Cached for a short time."""
    account_id = _account_from(player)
    if config.is_public() and not session.overlay_key_ok(account_id, key):
        # OBS has no cookie, so the address carries a key that only the signed-in owner of this account is shown.
        raise HTTPException(403, "This overlay needs its key. Sign in, open the Share tab and copy the overlay address from there.")
    now = time.time()
    hit = _overlay_cache.get(account_id)
    if hit and now - hit[0] < OVERLAY_TTL_S:
        return hit[1]
    try:
        history = await source.match_history(account_id)
    except DeadlockError as err:
        _forget_if_private(store, account_id, err)
        raise _http_error(err) from err
    _safely(store.save_games, account_id, history)
    games = _safely(store.load_games, account_id) or history
    focus = _safely(store.get_focus, account_id, _goal_owner(account_id))
    goal = tracker.progress(focus, games) if focus else None
    payload = reportcard.build_overlay(games, now=int(now), goal=goal)
    if len(_overlay_cache) >= _OVERLAY_CACHE_MAX:
        _overlay_cache.pop(min(_overlay_cache, key=lambda k: _overlay_cache[k][0]))
    _overlay_cache[account_id] = (now, payload)
    return payload


GRADING_VERSION = 2  # bump when what a saved grading holds changes, so older saved copies are graded again
GRADING_MESSAGES = {
    "no_rank": "The API did not say what rank this lobby was, and this player's rank is unknown, so there is nothing to grade against.",
    "no_baseline": "The API has too little data for these heroes at this rank and match length to grade anyone.",
}


async def _grade_match(
    source: DataSource, raw: dict[str, Any], detail: dict[str, Any], account_id: int
) -> tuple[dict[str, Any], bool]:
    """Grade all 12 players against players of the match's own rank. Fills in `grade` on every scoreboard row.

    Returns (what the page needs to explain the grades, whether it is worth keeping with the saved match)."""
    info = raw.get("match_info") if isinstance(raw.get("match_info"), dict) else {}
    badge = matchgrade.lobby_badge(info)
    from_lobby = badge is not None
    if badge is None:  # an older record without a lobby rank: fall back to the rank of whoever is looking
        rank = await _optional(source.rank(account_id))
        badge = int((rank or {}).get("badge") or 0) or None
    tier = matchgrade.tier_of(badge)
    if tier is None:
        return {"version": GRADING_VERSION, "available": False, "reason": "no_rank", "message": GRADING_MESSAGES["no_rank"]}, True

    low, high = matchgrade.duration_window(detail.get("duration_s"))
    try:
        rows, rank_assets = await asyncio.gather(
            source.baseline(
                min_badge=tier * 10,
                max_badge=tier * 10 + 9,
                since_unix=budget.since_unix(matchgrade.BASELINE_DAYS),
                min_duration_s=low,
                max_duration_s=high,
            ),
            _optional(source.ranks()),
        )
    except DeadlockError as err:
        return {"version": GRADING_VERSION, "available": False, "reason": "api_error", "message": _http_error(err).detail}, False  # try again next time

    baseline = baseline_by_hero(rows)
    won = matchgrade.teams_won(detail["scoreboard"], detail["won"])
    grades = await budget.offload(matchgrade.grade_scoreboard, detail["scoreboard"], baseline, won)
    for row, grade in zip(detail["scoreboard"], grades):
        row["grade"] = grade
        if row["you"]:
            detail["you"]["grade"] = grade
    graded = sum(1 for g in grades if g["grade"])
    grading: dict[str, Any] = {
        "version": GRADING_VERSION,
        "available": graded > 0,
        "reason": None if graded else "no_baseline",
        "message": None if graded else GRADING_MESSAGES["no_baseline"],
        "bracket": decode_badge(tier * 10, rank_assets or []).label,
        "bracket_from": "lobby" if from_lobby else "player",
        "window": {"min_minutes": low // 60, "max_minutes": high // 60, "days": matchgrade.BASELINE_DAYS},
        "result_share": matchgrade.RESULT_SHARE,
        "graded": graded,
    }
    return grading, graded > 0


@app.get("/api/match/{match_id}")
async def match_view(
    match_id: Annotated[int, PathParam(ge=1, le=2**53)],
    account_id: QueryAccountId,
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One finished match from a player's point of view: souls over time, deaths, items, scoreboard."""
    cached = _safely(store.cache_get, "match", match_id, account_id)
    if cached and (cached.get("grading") or {}).get("version") == GRADING_VERSION:
        return cached  # a copy saved before grades existed, or before their working was shown, is graded again
    try:
        raw = await source.match_metadata(match_id)
    except DeadlockError as err:
        if getattr(err, "code", "") == "NOT_FOUND":  # the generic message talks about players, not matches
            raise HTTPException(404, "The Deadlock API has no record of that match. Very recent games can take a little while to appear.") from err
        raise _http_error(err) from err
    heroes, items = await asyncio.gather(_optional(source.heroes()), _optional(source.items()))
    heroes = heroes or {}
    try:
        detail = await budget.offload(
            parse_match,
            raw,
            account_id,
            hero_names={hid: meta["name"] for hid, meta in heroes.items()},
            hero_icons={hid: url for hid, meta in heroes.items() if (url := _safe_url(meta.get("icon")))},
            items=item_index(items) if items else {},
        )
    except MatchUnavailable as err:
        raise HTTPException(404, str(err)) from err
    grading, keep = await _grade_match(source, raw, detail, account_id)
    detail["grading"] = grading
    detail = _clean_icons(detail)
    if detail["souls"] is not None and keep:  # a finished match never changes, but an incomplete record might fill in later
        _safely(store.cache_put, "match", match_id, detail, account_id)
    return detail


DEATHMAP_CONCURRENCY = 4  # match records are large, so read a few at a time, across every visitor together
DEATHMAP_FETCH_CAP = 12  # at most this many match records are fetched for one map; the rest are read the next time
_deathmap_gate = budget.Gate(DEATHMAP_CONCURRENCY)


def _failed_fetches(store: Store) -> budget.NegativeCache:
    """Matches the API just failed to return, kept for a minute so a retry loop does not ask for them again at once.

    Kept on the store object (not as a module global) so it lives and dies with the database it belongs to."""
    return store.__dict__.setdefault("_failed_fetches", budget.NegativeCache(ttl=60.0, max_entries=512))


@app.get("/api/deathmap/rank")
async def deathmap_rank(
    tier: int = Query(..., ge=1, le=11, description="Rank tier (1 = Initiate ... 11 = Eternus)"),
    days: int = Query(30, ge=7, le=90),
    source: DataSource = Depends(get_source),
) -> dict[str, Any]:
    """Where deaths happen at a rank, from the API's kill-death grid."""
    since = budget.since_unix(days)
    try:
        rows = await source.kill_death_stats(min_badge=tier * 10, max_badge=tier * 10 + 9, since_unix=since)
    except DeadlockError as err:
        raise _http_error(err) from err
    map_data, rank_assets = await asyncio.gather(_optional(source.map_info()), _optional(source.ranks()))
    images = (map_data or {}).get("images") or {}
    return {
        "tier": tier,
        "days": days,
        "bracket": decode_badge(tier * 10, rank_assets or []).label,
        "layer": await budget.offload(heatmap.rank_layer, rows),
        "map": {"image": _safe_url(images.get("minimap")), "radius": (map_data or {}).get("radius")} if map_data else None,
    }


async def _own_deaths_in(match_id: int, account_id: int, source: DataSource, store: Store) -> dict[str, Any]:
    cached = _safely(store.cache_get, "deaths", match_id, account_id)
    if cached:
        return cached
    failed = _failed_fetches(store)
    if failed.hit(match_id):
        return {"status": "unreadable", "reason": "fetch_failed", "keys": []}
    try:
        raw = await source.match_metadata(match_id)
    except DeadlockError:
        failed.add(match_id)  # not saved with the result, so a later try (after a minute) can still succeed
        return {"status": "unreadable", "reason": "fetch_failed", "keys": []}
    try:
        result = await budget.offload(heatmap.own_deaths, raw, account_id)
    except Exception:  # noqa: BLE001 - untyped data from outside; one odd match must not sink the whole map
        result = {"status": "unreadable", "reason": "parse_error", "keys": []}
    _safely(store.cache_put, "deaths", match_id, result, account_id)
    return result


@app.get("/api/deathmap/yours")
async def deathmap_yours(
    account_id: QueryAccountId,
    games: int = Query(12, ge=3, le=30, description="How many of the most recent saved games to read"),
    hero_id: int | None = Query(None, ge=0, description="Only games on this hero"),
    source: DataSource = Depends(get_source),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where you died in your recent games, read from each match's recorded player paths."""
    saved = _safely(store.load_games, account_id) or []
    pool = [
        g for g in saved
        if g.get("game_mode") == NORMAL_GAME_MODE and g.get("match_mode") in MATCHMAKING_MODES
        and (hero_id is None or g.get("hero_id") == hero_id) and g.get("match_id")
    ][:games]
    if not pool:
        raise HTTPException(422, "No saved games to read. Analyse this player first" + (", or pick a hero you have played." if hero_id else "."))
    # Matches already read are free; only so many new ones are fetched per request (opening the map again reads the next batch).
    fetches = 0
    plan: list[tuple[dict[str, Any], bool]] = []
    for game in pool:
        if _safely(store.cache_get, "deaths", game["match_id"], account_id):
            plan.append((game, True))
        elif fetches < DEATHMAP_FETCH_CAP:
            fetches += 1
            plan.append((game, True))
        else:
            plan.append((game, False))

    async def one(game: dict[str, Any], fetch: bool) -> dict[str, Any]:
        if not fetch:
            return {"status": "unreadable", "reason": "deferred", "keys": []}
        async with _deathmap_gate.slot():
            return await _own_deaths_in(game["match_id"], account_id, source, store)

    results = await asyncio.gather(*(one(g, fetch) for g, fetch in plan))
    out = await budget.offload(heatmap.own_layer, results)
    out["games_checked"] = len(pool)
    out["hero_id"] = hero_id
    return out


@app.get("/api/heroes")
async def heroes_list(source: DataSource = Depends(get_source)) -> dict[str, Any]:
    """Every playable hero with a portrait, for the Heroes grid."""
    try:
        raw = await source.hero_assets()
    except DeadlockError as err:
        raise _http_error(err) from err
    return {"heroes": _clean_icons(hero_catalog(raw))}


@app.get("/api/heroes/{hero_id}")
async def hero_page(
    hero_id: Annotated[int, PathParam(ge=1, le=2**31)],
    tier: int | None = Query(None, ge=1, le=11, description="Rank tier for the stats (omit for all ranks)"),
    days: int = Query(30, ge=7, le=90),
    source: DataSource = Depends(get_source),
) -> dict[str, Any]:
    """One hero: role, bracket stats, popular items, proven builds, matchups.

    Only the hero record itself is required. Every other section is optional and is reported in
    `unavailable` when the API could not supply it.
    """
    try:
        all_heroes = await source.all_hero_assets()
    except DeadlockError as err:
        raise _http_error(err) from err
    hero = next((h for h in all_heroes if h.get("id") == hero_id), None)
    if hero is None:
        raise HTTPException(404, "There is no hero with that id.")

    min_badge, max_badge = (tier * 10, tier * 10 + 9) if tier else (None, None)
    since = budget.since_unix(days)
    items, bracket_rows, counter_rows, build_data, rank_assets = await asyncio.gather(
        _optional(source.items()),
        _optional(source.baseline(min_badge=min_badge, max_badge=max_badge, since_unix=since, min_duration_s=None, max_duration_s=None)),
        _optional(source.counters(min_badge=min_badge, max_badge=max_badge, since_unix=since)),
        _optional(load_build_data(source, hero_id, min_badge=min_badge, max_badge=max_badge, since_unix=since)),
        _optional(source.ranks()),
    )
    build_rows, build_content = build_data if build_data is not None else (None, None)
    hero_index = {h["id"]: {"name": h.get("name"), "icon": hero_icon(h)} for h in all_heroes if "id" in h}
    detail = await budget.offload(
        hero_detail,
        hero,
        hero_index=hero_index,
        items=item_index(items) if items is not None else None,
        bracket_rows=bracket_rows,
        counter_rows=counter_rows,
        build_rows=build_rows,
        build_content=build_content,
    )
    detail["bracket"] = {
        "tier": tier,
        "label": decode_badge(tier * 10, rank_assets or []).label if tier else "All ranks",
        "days": days,
    }
    return _clean_icons(detail)


from .routes import include_all as _include_feature_routes  # noqa: E402

_include_feature_routes(app)


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/overlay", include_in_schema=False)
async def overlay_page() -> FileResponse:
    """Transparent page for an OBS or Streamlabs browser source."""
    return FileResponse(STATIC_DIR / "overlay.html")
