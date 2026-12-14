"""Patch notes: which patches came out, which of your heroes they name, and how you did after them.

Pure functions. The Deadlock API's patch feed has never been seen by this code, so every field is read defensively: a row
without a title or a usable date is skipped, text is stripped of markup, and nothing is trusted to be the shape it should be.

Matching a patch to a hero is **by name only**: a patch is said to affect a hero when the hero's name appears in the patch text.
Names that are also ordinary English words ("Seven", "Pocket", "Haze") only count when written the way a patch heading writes a
name (followed by a colon or "'s", or alone at the start of a line), so "seven seconds" does not flag Seven.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from .coach import did_win, select_games

Row = Mapping[str, Any]

MAX_PATCHES = 60
SHOWN = 3  # patches listed when there is no earlier visit to measure from
MAX_SHOWN = 6  # most that are listed even after a long absence
MARKER_DAYS = 400  # how far back the history graph draws patch markers
MIN_SINCE_GAMES = 5  # games after a patch before a win rate is quoted
PLAYS_MIN_GAMES = 3  # games on a hero, among the last PLAYS_WINDOW, for it to count as "a hero you play"
PLAYS_WINDOW = 50
TEXT_LIMIT = 20_000  # characters of one patch kept for name matching
SUMMARY_LIMIT = 220

#: hero names that are also everyday words; these need the heading-style match described above
AMBIGUOUS_NAMES = frozenset(
    {"seven", "pocket", "haze", "warden", "mirage", "paradox", "silver", "drifter", "lash", "wraith", "viscous", "shiv", "venator", "rem", "mo"}
)

_BLOCK_END = re.compile(r"</(?:p|li|h[1-6]|div|tr|ul|ol)\s*>|<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")


def plain_text(markup: Any) -> str:
    """Patch text without markup: block ends become line breaks, everything else is flattened."""
    if not isinstance(markup, str):
        return ""
    text = _BLOCK_END.sub("\n", markup[: TEXT_LIMIT * 3])
    text = html.unescape(_TAG.sub(" ", text))
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)[:TEXT_LIMIT]


def _unix(value: Any) -> int | None:
    """A date in whatever form the feed uses: epoch seconds or milliseconds, ISO 8601, or an RSS date."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10**11:  # milliseconds
            seconds /= 1000
        return int(seconds) if 10**8 < seconds < 10**11 else None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.isdigit():
        return _unix(int(text))
    moment: datetime | None = None
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return _unix(moment.timestamp())


def _web_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    parts = urlsplit(value.strip())
    return value.strip() if parts.scheme in ("http", "https") and parts.netloc else None


def _first(row: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _guid(row: Mapping[str, Any]) -> str | None:
    guid = row.get("guid")
    if isinstance(guid, Mapping):
        guid = guid.get("text")
    return guid.strip() if isinstance(guid, str) and guid.strip() else None


def _summary(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= SUMMARY_LIMIT else flat[: SUMMARY_LIMIT - 1].rstrip() + "…"


def parse_patches(rows: Any) -> list[dict[str, Any]]:
    """Normalised patches, newest first. A row that is not a dict, or has no title or no date, is dropped."""
    if not isinstance(rows, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        title = _first(row, "title", "name", "headline")
        when = _unix(_first(row, "pub_date", "pubDate", "published", "date", "timestamp", "created_at"))
        if not isinstance(title, str) or not title.strip() or when is None:
            continue
        title = " ".join(html.unescape(_TAG.sub(" ", title)).split())[:160]
        link = _web_url(_first(row, "link", "url"))
        key = _guid(row) or link or f"{when}:{title}"
        if key in seen:
            continue
        seen.add(key)
        text = plain_text(_first(row, "content_encoded", "content", "description", "summary", "body", "text"))
        out.append({"id": key[:200], "title": title, "unix": when, "link": link, "text": text, "summary": _summary(text)})
    out.sort(key=lambda p: (-p["unix"], p["title"]))
    return out[:MAX_PATCHES]


# --------------------------------------------------------------------------- naming heroes


@lru_cache(maxsize=512)
def _name_patterns(name: str) -> tuple["re.Pattern[str]", ...]:
    variants = {name}
    if name.lower().startswith("the ") and len(name) > 6:
        variants.add(name[4:])
    patterns: list[re.Pattern[str]] = []
    for variant in sorted(variants):
        body = re.escape(variant)
        if variant.casefold() in AMBIGUOUS_NAMES:
            patterns.append(re.compile(rf"(?<!\w){body}(?::|['’]s(?!\w))"))
            patterns.append(re.compile(rf"(?m)^[ \t\-*•]*{body}[ \t]*(?:[:\-–—]|$)"))
        else:
            patterns.append(re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE))
    return tuple(patterns)


def hero_mentions(text: str, heroes: Mapping[int, str]) -> list[int]:
    """Ids of the heroes whose names appear in ``text``."""
    if not text:
        return []
    found = []
    for hero_id, name in heroes.items():
        if not isinstance(name, str) or len(name.strip()) < 2:
            continue
        if any(p.search(text) for p in _name_patterns(name.strip())):
            found.append(hero_id)
    return sorted(found)


# --------------------------------------------------------------------------- the player's side


def counted_games(games: Iterable[Row]) -> list[Row]:
    return select_games(list(games), max_matches=10**9, min_duration_s=0, max_duration_s=10**9)


def played_heroes(games: Sequence[Row]) -> dict[int, int]:
    """Heroes the player has played at least ``PLAYS_MIN_GAMES`` times among their last ``PLAYS_WINDOW`` games."""
    counts: dict[int, int] = {}
    for g in counted_games(games)[:PLAYS_WINDOW]:
        hero_id = g.get("hero_id")
        if isinstance(hero_id, int) and not isinstance(hero_id, bool):
            counts[hero_id] = counts.get(hero_id, 0) + 1
    return {h: n for h, n in counts.items() if n >= PLAYS_MIN_GAMES}


def _ended(game: Row) -> int:
    return int(game.get("start_time") or 0) + int(game.get("match_duration_s") or 0)


def _record(games: Sequence[Row]) -> dict[str, Any]:
    wins = sum(1 for g in games if did_win(g))
    n = len(games)
    return {"games": n, "wins": wins, "win_rate": round(wins / n, 4) if n else None}


def since_patch(games: Sequence[Row], patch_unix: int, hero_ids: Iterable[int] = ()) -> dict[str, Any]:
    """Win rate of the games that started after the patch, and of the same number of games just before it.

    The "before" group is the same size on purpose, so the two numbers rest on equally many games.
    """
    ordered = sorted(counted_games(games), key=lambda g: int(g.get("start_time") or 0))
    after = [g for g in ordered if int(g.get("start_time") or 0) >= patch_unix]
    before_pool = [g for g in ordered if int(g.get("start_time") or 0) < patch_unix]
    before = before_pool[-len(after):] if after else []
    enough = len(after) >= MIN_SINCE_GAMES
    heroes = []
    for hero_id in sorted(set(hero_ids)):
        mine = [g for g in after if g.get("hero_id") == hero_id]
        if mine:
            heroes.append({"hero_id": hero_id, **_record(mine)})
    return {
        "after": _record(after),
        "before": _record(before) if enough and len(before) == len(after) else None,
        "enough": enough,
        "needed": MIN_SINCE_GAMES,
        "heroes": heroes,
    }


def build_patch_view(
    patches: Sequence[Mapping[str, Any]],
    names: Mapping[int, str],
    games: Sequence[Row],
    *,
    last_open: int | None,
    now: int,
    icons: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """What the Coach tab shows: the patches since your last visit (or the latest few), which of your heroes they name, and markers."""
    icons = icons or {}
    mine = played_heroes(games)
    if last_open is not None:
        listed = [p for p in patches if p["unix"] > last_open][:MAX_SHOWN]
        mode = "since_visit"
    else:
        listed = list(patches[:SHOWN])
        mode = "latest"
    rows = []
    for patch in listed:
        named = hero_mentions(patch["text"], names)
        yours = [h for h in named if h in mine]
        rows.append(
            {
                "id": patch["id"],
                "title": patch["title"],
                "unix": patch["unix"],
                "link": patch["link"],
                "summary": patch["summary"],
                "new": last_open is not None and patch["unix"] > last_open,
                "named": len(named),
                "yours": [
                    {"hero_id": h, "name": names.get(h) or f"Hero {h}", "icon": icons.get(h), "games": mine[h]} for h in yours
                ],
                "after": since_patch(games, patch["unix"], yours),
            }
        )
    horizon = now - MARKER_DAYS * 86400
    markers = [{"unix": p["unix"], "title": p["title"], "link": p["link"]} for p in patches if p["unix"] >= horizon]
    return {
        "mode": mode,
        "since": last_open,
        "patches": rows,
        "markers": markers,
        "note": "A patch is matched to a hero by its name appearing in the patch text. Reading the notes is still the real check.",
    }
