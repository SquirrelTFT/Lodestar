"""Notes and tags: what you write about a match or a player, and what your tags say about how you play.

A note belongs to one person (its ``owner``). It is either about a **match** (seen from one player's side, so the same
match can carry a different note for each account you looked at it as) or about a **player**. A note has a few tags and a
short text, all plain text.

What the tags say
-----------------
For one account, each tag that is on at least ``MIN_TAGGED`` of its saved games is compared with how that account does
overall. Whether a tagged game was won or lost comes from the games saved on this server, never from the request, so a
tag can't be made to say something that did not happen. Only the games Lodestar grades everywhere else are counted
(normal matchmaking games that were not abandoned).

With fewer than ``SMALL_SAMPLE`` tagged games the page says it may be chance, and shows the range the real loss rate could
be in (a 95% Wilson interval), so "lost 7 of 9" reads as "could be anywhere from 45% to 94%".
"""

from __future__ import annotations

import json
import math
import time
import unicodedata
from typing import Any, Iterable, Mapping

from .coach import did_win, select_games
from .store import Store, register_table

MAX_BODY = 500
MAX_TAGS = 6
MAX_CUSTOM_TAGS = 3
MAX_TAG_LENGTH = 20
MAX_NOTES_PER_OWNER = 2000
MIN_TAGGED = 5
SMALL_SAMPLE = 20
RECENT_NOTES = 50
CLEAR_GAP = 0.10  # at 20 or more tagged games, a loss rate this far from your overall one is worth saying out loud

SCOPES = ("match", "player")
MAX_ACCOUNT_ID = 4_294_967_295
MAX_MATCH_ID = 2**63 - 1

FIXED_TAGS = (
    "tilted", "bad lane", "good lane", "bad team", "good team",
    "new hero", "warm up", "tired", "smurf", "great game",
)

register_table(
    "notes",
    """
    CREATE TABLE IF NOT EXISTS notes (
        owner      TEXT NOT NULL,
        scope      TEXT NOT NULL,
        target_id  INTEGER NOT NULL,
        account_id INTEGER NOT NULL DEFAULT 0,
        tags       TEXT NOT NULL,
        body       TEXT NOT NULL,
        updated    INTEGER NOT NULL,
        PRIMARY KEY (owner, scope, target_id, account_id)
    );
    CREATE INDEX IF NOT EXISTS notes_by_owner_time ON notes (owner, updated);
    """,
)


class NoteError(ValueError):
    """Something about the note was refused. ``status`` is the HTTP status the route answers with."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- cleaning


def clean_text(value: Any) -> str:
    """Plain text: whitespace of any kind becomes one space, control and invisible characters are dropped."""
    if not isinstance(value, str):
        return ""
    out: list[str] = []
    for ch in value:
        if ch.isspace():
            out.append(" ")
        elif unicodedata.category(ch)[0] != "C":  # control, format (zero width, bidi), surrogate, private, unassigned
            out.append(ch)
    return " ".join("".join(out).split())


def clean_tags(raw: Iterable[Any]) -> list[str]:
    """Lower case, trimmed, no repeats, in the order given. Raises NoteError when the rules are broken."""
    seen: list[str] = []
    for item in raw:
        tag = clean_text(item).lower()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LENGTH:
            raise NoteError(f"A tag can be at most {MAX_TAG_LENGTH} characters. \"{tag[:MAX_TAG_LENGTH]}...\" is longer.")
        if tag not in seen:
            seen.append(tag)
    if len(seen) > MAX_TAGS:
        raise NoteError(f"A note can have at most {MAX_TAGS} tags.")
    custom = [t for t in seen if t not in FIXED_TAGS]
    if len(custom) > MAX_CUSTOM_TAGS:
        raise NoteError(f"A note can have at most {MAX_CUSTOM_TAGS} tags of your own. The rest must come from the list.")
    return seen


def clean_body(raw: Any) -> str:
    body = clean_text(raw)
    if len(body) > MAX_BODY:
        raise NoteError(f"A note can be at most {MAX_BODY} characters. This one is {len(body)}.")
    return body


def check_target(scope: str, target_id: int, account_id: int) -> int:
    """The account id to store: 0 for a player note, the viewing account for a match note."""
    if scope not in SCOPES:
        raise NoteError("A note is about a match or a player.")
    if scope == "player":
        if not 1 <= target_id <= MAX_ACCOUNT_ID:
            raise NoteError("That is not a valid player id.")
        return 0
    if not 1 <= target_id <= MAX_MATCH_ID:
        raise NoteError("That is not a valid match id.")
    if not 1 <= account_id <= MAX_ACCOUNT_ID:
        raise NoteError("A match note needs the player whose side of the match you are looking at.")
    return account_id


# --------------------------------------------------------------------------- storage


def _row(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        tags = json.loads(row["tags"])
    except (TypeError, ValueError):
        tags = []
    return {
        "scope": row["scope"],
        "target_id": row["target_id"],
        "account_id": row["account_id"] or None,
        "tags": [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else [],
        "body": row["body"],
        "updated": row["updated"],
    }


def get_note(store: Store, owner: str, scope: str, target_id: int, account_id: int = 0) -> dict[str, Any] | None:
    account = check_target(scope, target_id, account_id)
    with store.connection() as db:
        row = db.execute(
            "SELECT * FROM notes WHERE owner = ? AND scope = ? AND target_id = ? AND account_id = ?",
            (owner, scope, target_id, account),
        ).fetchone()
    return _row(row) if row else None


def count_notes(store: Store, owner: str) -> int:
    with store.connection() as db:
        (count,) = db.execute("SELECT COUNT(*) FROM notes WHERE owner = ?", (owner,)).fetchone()
    return int(count)


def delete_note(store: Store, owner: str, scope: str, target_id: int, account_id: int = 0) -> bool:
    account = check_target(scope, target_id, account_id)
    with store.connection() as db, db:
        cursor = db.execute(
            "DELETE FROM notes WHERE owner = ? AND scope = ? AND target_id = ? AND account_id = ?",
            (owner, scope, target_id, account),
        )
    return cursor.rowcount > 0


def put_note(
    store: Store,
    owner: str,
    scope: str,
    target_id: int,
    account_id: int,
    tags: Iterable[Any],
    body: Any,
    *,
    now: int | None = None,
) -> dict[str, Any] | None:
    """Save a note, or delete it when it has no tags and no text. Returns the saved note, or None when it was removed."""
    account = check_target(scope, target_id, account_id)
    clean_t = clean_tags(tags)
    clean_b = clean_body(body)
    if not clean_t and not clean_b:
        delete_note(store, owner, scope, target_id, account)
        return None
    stamp = int(time.time() if now is None else now)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")  # the count and the insert must not interleave with another writer
        try:
            exists = db.execute(
                "SELECT 1 FROM notes WHERE owner = ? AND scope = ? AND target_id = ? AND account_id = ?",
                (owner, scope, target_id, account),
            ).fetchone()
            if not exists:
                (count,) = db.execute("SELECT COUNT(*) FROM notes WHERE owner = ?", (owner,)).fetchone()
                if count >= MAX_NOTES_PER_OWNER:
                    raise NoteError(
                        f"You have {MAX_NOTES_PER_OWNER:,} notes, the most Lodestar keeps. Remove some before adding more.",
                        status=409,
                    )
            db.execute(
                "INSERT INTO notes (owner, scope, target_id, account_id, tags, body, updated) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (owner, scope, target_id, account_id) DO UPDATE SET "
                "tags = excluded.tags, body = excluded.body, updated = excluded.updated",
                (owner, scope, target_id, account, json.dumps(clean_t, separators=(",", ":")), clean_b, stamp),
            )
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return {
        "scope": scope,
        "target_id": target_id,
        "account_id": account or None,
        "tags": clean_t,
        "body": clean_b,
        "updated": stamp,
    }


def recent_notes(store: Store, owner: str, limit: int = RECENT_NOTES) -> list[dict[str, Any]]:
    with store.connection() as db:
        rows = db.execute(
            "SELECT * FROM notes WHERE owner = ? ORDER BY updated DESC, target_id DESC LIMIT ?", (owner, limit)
        ).fetchall()
    return [_row(r) for r in rows]


def purge_notes(store: Store, owner: str) -> int:
    """Remove everything this person wrote. (The store's own purge covers this table too; this is the direct way.)"""
    with store.connection() as db, db:
        return db.execute("DELETE FROM notes WHERE owner = ?", (owner,)).rowcount


# --------------------------------------------------------------------------- what the tags say


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% range a true rate could be in, given ``successes`` out of ``total`` games."""
    if total <= 0:
        return 0.0, 1.0
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _percent(value: float) -> int:
    return int(round(value * 100))


def _saved_results(store: Store, account_id: int) -> dict[int, bool]:
    """match id -> won, for the saved games Lodestar grades everywhere (normal matchmaking, not abandoned)."""
    games = select_games(store.load_games(account_id), max_matches=10**9, min_duration_s=0, max_duration_s=10**9)
    return {int(g["match_id"]): did_win(g) for g in games if g.get("match_id") is not None}


def tag_analysis(store: Store, owner: str, account_id: int, *, allowed: bool = True) -> dict[str, Any]:
    """How the games you tagged went, one entry per tag used on at least MIN_TAGGED of this account's saved games."""
    base: dict[str, Any] = {"account_id": account_id, "min_tagged": MIN_TAGGED, "small_sample": SMALL_SAMPLE, "tags": []}
    if not allowed:
        return {
            **base,
            "available": False,
            "reason": "Lodestar only keeps the game history of the player you signed in as, so it can't tell which of "
                      "another player's tagged games were won. Open your own account to see this.",
        }
    results = _saved_results(store, account_id)
    if not results:
        return {
            **base,
            "available": False,
            "reason": "There are no saved games for this player yet. Analyse the player first; every analysis saves the games it finds.",
        }
    with store.connection() as db:
        rows = db.execute(
            "SELECT target_id, tags FROM notes WHERE owner = ? AND scope = 'match' AND account_id = ?", (owner, account_id)
        ).fetchall()
    games = len(results)
    losses_all = sum(1 for won in results.values() if not won)
    overall = losses_all / games
    counts: dict[str, list[int]] = {}  # tag -> [tagged games, lost]
    tagged_matches = 0
    for row in rows:
        won = results.get(int(row["target_id"]))
        if won is None:
            continue  # a note on a game that isn't saved (or isn't a normal game): we can't know how it went
        try:
            tags = json.loads(row["tags"])
        except (TypeError, ValueError):
            continue
        tagged_matches += 1
        for tag in tags if isinstance(tags, list) else []:
            if isinstance(tag, str):
                tally = counts.setdefault(tag, [0, 0])
                tally[0] += 1
                tally[1] += 0 if won else 1
    most_used = max((c[0] for c in counts.values()), default=0)
    entries: list[dict[str, Any]] = []
    for tag, (n, lost) in counts.items():
        if n < MIN_TAGGED:
            continue
        rate = lost / n
        low, high = wilson_interval(lost, n)
        gap = rate - overall
        small = n < SMALL_SAMPLE
        if small:
            verdict = "too_few"
        elif gap >= CLEAR_GAP:
            verdict = "loses_more"
        elif gap <= -CLEAR_GAP:
            verdict = "loses_less"
        else:
            verdict = "no_difference"
        entries.append({
            "tag": tag,
            "games": n,
            "lost": lost,
            "won": n - lost,
            "loss_rate": rate,
            "overall_loss_rate": overall,
            "gap": gap,
            "range_low": low,
            "range_high": high,
            "small_sample": small,
            "verdict": verdict,
            "sentence": f"{tag}: lost {lost} of {n}, you lose {_percent(overall)}% overall",
            "caution": (
                f"Only {n} tagged games, so this could be chance: the real loss rate could be anywhere from "
                f"{_percent(low)}% to {_percent(high)}%."
                if small else None
            ),
        })
    entries.sort(key=lambda e: (-e["gap"], -e["games"], e["tag"]))
    out = {**base, "available": True, "games": games, "overall_loss_rate": overall, "tagged_matches": tagged_matches,
           "most_used": most_used, "tags": entries, "reason": None}
    if not entries:
        out["reason"] = (
            f"Not enough tagged games yet. You have {tagged_matches} tagged "
            f"{'game' if tagged_matches == 1 else 'games'} among this player's saved games and the busiest tag is on "
            f"{most_used}. A tag needs {MIN_TAGGED} games before it says anything."
        )
    return out


def limits() -> dict[str, Any]:
    return {
        "body": MAX_BODY, "tags": MAX_TAGS, "custom_tags": MAX_CUSTOM_TAGS, "tag_length": MAX_TAG_LENGTH,
        "notes": MAX_NOTES_PER_OWNER, "min_tagged": MIN_TAGGED, "small_sample": SMALL_SAMPLE,
    }
