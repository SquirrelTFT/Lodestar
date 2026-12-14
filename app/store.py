"""Local storage: a small SQLite file that keeps a player's history between visits.

What it keeps
-------------
* games     every match the API has ever returned for a player, so history grows past the API's window
* snapshots how a player compared with their rank at each analysis (the baselines move over time, so
            this cannot be worked out again later)
* focus     the one thing the player is working on, plus a log of past goals
* cache     parsed match details and death positions (finished matches never change)
* favorites players the user saved to check often (friends, pro players), with a group and a nickname
* settings  small named values; today only "me", the Steam account that signed in
* owner_kv  small named values for one person (a plan's state, when they last looked)
* owners    who has used the site and when they were last seen (public mode, to forget visitors who never came back)

Who owns what
-------------
Everything a person keeps for themselves (saved players, goals, settings, notes) carries an ``owner``. On one computer the
owner is always ``"local"``. On the public site it is ``"steam:<account id>"`` for someone signed in with Steam and
``"anon:<token>"`` for a visitor who has not signed in. Saved match history (games, snapshots, cache) belongs to a Deadlock
account, not to a visitor: it is the same history whoever looks. The public site only keeps it for the signed-in person's own
account (see main.py), and ``purge_account`` removes it all when that player opts out at the Deadlock API.

The file lives in the user's home folder, not in the project folder, so unpacking a newer version of
the app does not lose anything. Set DEADLOCK_COACH_DB to put it somewhere else.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable, Mapping

MAX_SNAPSHOTS = 200
MAX_CACHE_PER_KIND = 400
MAX_PAST_FOCUSES = 50
MAX_FAVORITES = 200  # per owner
MAX_OWNER_KEYS = 200  # small named values per owner (owner_kv)
DEFAULT_MAX_ROWS_PER_OWNER = 5000  # rows one owner may keep in one feature table
FAVORITE_GROUPS = ("friend", "pro", "other")
LOCAL_OWNER = "local"
ANON_PREFIX = "anon:"

# Tables added by feature modules. A module calls ``register_table`` once, at import, with its CREATE TABLE text.
# Every such table must have an ``owner TEXT NOT NULL`` column; the store uses that to delete one person's rows
# ("delete my data"), to keep a table from growing without bound, and to purge a visitor who never came back.
EXTRA_TABLES: dict[str, str] = {}
EXTRA_CAPS: dict[str, int] = {}
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")
_OWNER_COLUMN = re.compile(r"[\s(,]owner\s+TEXT\s+NOT\s+NULL", re.IGNORECASE)


def register_table(name: str, create_sql: str, *, max_rows_per_owner: int | None = None) -> None:
    """Declare a table a feature owns. ``create_sql`` is run with IF NOT EXISTS semantics when the store opens.

    The store adds an index on ``owner`` and a trigger that keeps each owner to ``max_rows_per_owner`` rows (the newest ones
    survive), so a feature cannot fill the disk however its routes are called. Do not use WITHOUT ROWID.
    """
    if not _IDENTIFIER.match(name):
        raise ValueError(f"table name {name!r} must be lower case letters, digits and underscores")
    if not _OWNER_COLUMN.search(create_sql):
        raise ValueError(f"table {name} must have an `owner TEXT NOT NULL` column")
    cap = DEFAULT_MAX_ROWS_PER_OWNER if max_rows_per_owner is None else int(max_rows_per_owner)
    if cap < 1:
        raise ValueError("max_rows_per_owner must be at least 1")
    EXTRA_TABLES[name] = create_sql
    EXTRA_CAPS[name] = cap


def default_db_path() -> Path:
    override = os.environ.get("DEADLOCK_COACH_DB")
    if override:
        return Path(override).expanduser()
    data_dir = os.environ.get("LODESTAR_DATA_DIR", "").strip()  # the public site's data folder (a mounted disk)
    if data_dir:
        return Path(data_dir).expanduser() / "coach.db"
    return Path.home() / ".deadlock-coach" / "coach.db"


_FOCUS_SQL = """
CREATE TABLE IF NOT EXISTS focus (
    owner      TEXT NOT NULL DEFAULT 'local',
    account_id INTEGER NOT NULL,
    body       TEXT NOT NULL,
    PRIMARY KEY (owner, account_id)
);
"""
_FAVORITES_SQL = """
CREATE TABLE IF NOT EXISTS favorites (
    owner      TEXT NOT NULL DEFAULT 'local',
    account_id INTEGER NOT NULL,
    grp        TEXT NOT NULL,
    nickname   TEXT,
    name       TEXT,
    avatar     TEXT,
    added_at   INTEGER NOT NULL,
    seen_at    INTEGER,
    PRIMARY KEY (owner, account_id)
);
"""
_SETTINGS_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    owner TEXT NOT NULL DEFAULT 'local',
    key   TEXT NOT NULL,
    body  TEXT NOT NULL,
    PRIMARY KEY (owner, key)
);
"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    account_id INTEGER NOT NULL,
    match_id   INTEGER NOT NULL,
    start_time INTEGER NOT NULL,
    row        TEXT NOT NULL,
    PRIMARY KEY (account_id, match_id)
);
CREATE INDEX IF NOT EXISTS games_by_time ON games (account_id, start_time);

CREATE TABLE IF NOT EXISTS snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL,
    taken_at        INTEGER NOT NULL,
    newest_match_id INTEGER,
    body            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_by_player ON snapshots (account_id, taken_at);
""" + _FOCUS_SQL + """
CREATE TABLE IF NOT EXISTS focus_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    owner      TEXT NOT NULL DEFAULT 'local',
    account_id INTEGER NOT NULL,
    ended_at   INTEGER NOT NULL,
    body       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS focus_log_by_player ON focus_log (account_id, ended_at);
CREATE INDEX IF NOT EXISTS focus_log_by_owner ON focus_log (owner);

CREATE TABLE IF NOT EXISTS cache (
    kind       TEXT NOT NULL,
    match_id   INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    saved_at   INTEGER NOT NULL,
    body       TEXT NOT NULL,
    PRIMARY KEY (kind, match_id, account_id)
);
""" + _FAVORITES_SQL + """
CREATE TABLE IF NOT EXISTS owner_kv (
    owner   TEXT NOT NULL,
    key     TEXT NOT NULL,
    body    TEXT NOT NULL,
    updated INTEGER NOT NULL,
    PRIMARY KEY (owner, key)
);
""" + _SETTINGS_SQL + """
CREATE TABLE IF NOT EXISTS owners (
    owner      TEXT PRIMARY KEY,
    first_seen INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS owners_by_seen ON owners (last_seen);
"""


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in db.execute(f"PRAGMA table_info({table})")]


def _migrate(path: Path) -> None:
    """Bring a database written by version 4.6 or older up to date, in one transaction, keeping every row.

    Versions up to 4.6 had one person per database, so favorites, focus and settings were keyed without an owner. They are
    rebuilt keyed by (owner, ...) with every old row kept as owner "local". Nothing is dropped unless the rebuilt copy is
    complete; if anything fails the whole change is rolled back and the old database is left exactly as it was.
    """
    db = sqlite3.connect(path, timeout=30, isolation_level=None)  # manual transactions: DDL must roll back too
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            rebuilds = (
                ("favorites", _FAVORITES_SQL, "account_id, grp, nickname, name, avatar, added_at, seen_at"),
                ("focus", _FOCUS_SQL, "account_id, body"),
                ("settings", _SETTINGS_SQL, "key, body"),
            )
            for table, create_sql, columns in rebuilds:
                have = _columns(db, table)
                if not have or "owner" in have:
                    continue  # new database, or already rebuilt
                db.execute(f"ALTER TABLE {table} RENAME TO {table}_v46")
                db.execute(create_sql)
                db.execute(
                    f"INSERT INTO {table} (owner, {columns}) SELECT '{LOCAL_OWNER}', {columns} FROM {table}_v46"
                )
                db.execute(f"DROP TABLE {table}_v46")
            have = _columns(db, "focus_log")
            if have and "owner" not in have:
                db.execute(f"ALTER TABLE focus_log ADD COLUMN owner TEXT NOT NULL DEFAULT '{LOCAL_OWNER}'")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.close()


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


class Store:
    """Every method opens its own short-lived connection, so it is safe to call from any thread."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        parent_existed = self.path.parent.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix" and (not parent_existed or self.path.parent.name == ".deadlock-coach"):
            try:
                os.chmod(self.path.parent, 0o700)  # only this user needs to read it
            except OSError:
                pass
        _migrate(self.path)
        with closing(self._connect()) as db:
            try:
                db.execute("PRAGMA journal_mode=WAL")  # readers do not block the writer, so a busy site does not lock up
            except sqlite3.Error:
                pass  # a file system that cannot do it (some network drives) just keeps the default
        self.ensure_tables()
        if os.name == "posix":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)  # waits up to 10 s for another writer instead of failing at once
        db.row_factory = sqlite3.Row
        return db

    def connection(self) -> "closing[sqlite3.Connection]":
        """For feature modules: ``with store.connection() as db, db: db.execute(...)``. Rows come back as sqlite3.Row."""
        return closing(self._connect())

    def ensure_tables(self) -> None:
        """Create what is missing: the core tables and every table a feature registered. Safe to call again."""
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)
            for name, sql in EXTRA_TABLES.items():
                db.executescript(sql)
                db.executescript(
                    f"CREATE INDEX IF NOT EXISTS {name}_owner ON {name} (owner);\n"
                    f"DROP TRIGGER IF EXISTS {name}_cap;\n"
                    f"CREATE TRIGGER {name}_cap AFTER INSERT ON {name} BEGIN\n"
                    f"  DELETE FROM {name} WHERE owner = NEW.owner AND rowid IN (\n"
                    f"    SELECT rowid FROM {name} WHERE owner = NEW.owner ORDER BY rowid DESC LIMIT -1 OFFSET {EXTRA_CAPS[name]});\n"
                    f"END;"
                )

    @staticmethod
    def _extra_present(db: sqlite3.Connection) -> list[str]:
        have = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return [name for name in EXTRA_TABLES if name in have]

    # ------------------------------------------------------------------ per-person values

    def owner_get(self, owner: str, key: str) -> Any | None:
        """A small named value that belongs to one person (a plan's state, when they last looked, a preference)."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM owner_kv WHERE owner = ? AND key = ?", (owner, key)).fetchone()
        return json.loads(row["body"]) if row else None

    def owner_set(self, owner: str, key: str, value: Any, *, now: int | None = None) -> None:
        """Save one. A person keeps at most MAX_OWNER_KEYS of them; past that the least recently changed one goes."""
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO owner_kv (owner, key, body, updated) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (owner, key) DO UPDATE SET body = excluded.body, updated = excluded.updated",
                (owner, key, _dumps(value), int(time.time() if now is None else now)),
            )
            db.execute(
                "DELETE FROM owner_kv WHERE owner = ? AND key IN ("
                "SELECT key FROM owner_kv WHERE owner = ? ORDER BY updated DESC, key LIMIT -1 OFFSET ?)",
                (owner, owner, MAX_OWNER_KEYS),
            )

    def owner_delete(self, owner: str, key: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM owner_kv WHERE owner = ? AND key = ?", (owner, key))

    # ------------------------------------------------------------------ who has been here

    def touch_owner(self, owner: str, *, now: int | None = None, min_interval: int = 3600) -> bool:
        """Note that this visitor is still around. Writes at most once per ``min_interval`` seconds. True if it wrote."""
        stamp = int(time.time() if now is None else now)
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT last_seen FROM owners WHERE owner = ?", (owner,)).fetchone()
            if row is None:
                db.execute("INSERT INTO owners (owner, first_seen, last_seen) VALUES (?, ?, ?)", (owner, stamp, stamp))
                return True
            if stamp - row["last_seen"] >= min_interval:
                db.execute("UPDATE owners SET last_seen = ? WHERE owner = ?", (stamp, owner))
                return True
        return False

    def last_seen(self, owner: str) -> int | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT last_seen FROM owners WHERE owner = ?", (owner,)).fetchone()
        return row["last_seen"] if row else None

    # ------------------------------------------------------------------ games

    def save_games(self, account_id: int, games: Iterable[Mapping[str, Any]]) -> int:
        """Insert or refresh match-history rows. Returns how many the player now has saved."""
        rows = [
            (account_id, int(g["match_id"]), int(g.get("start_time") or 0), _dumps(dict(g)))
            for g in games
            if g.get("match_id") is not None
        ]
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO games (account_id, match_id, start_time, row) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (account_id, match_id) DO UPDATE SET start_time = excluded.start_time, row = excluded.row",
                rows,
            )
            (count,) = db.execute("SELECT COUNT(*) FROM games WHERE account_id = ?", (account_id,)).fetchone()
        return int(count)

    def load_games(self, account_id: int, limit: int | None = None) -> list[dict[str, Any]]:
        """Saved games, newest first."""
        sql = "SELECT row FROM games WHERE account_id = ? ORDER BY start_time DESC, match_id DESC"
        args: tuple[Any, ...] = (account_id,)
        if limit is not None:
            sql += " LIMIT ?"
            args += (limit,)
        with closing(self._connect()) as db:
            return [json.loads(r["row"]) for r in db.execute(sql, args)]

    # ------------------------------------------------------------------ snapshots

    def save_snapshot(self, account_id: int, snapshot: Mapping[str, Any], *, now: int | None = None) -> bool:
        """Keep a snapshot unless nothing changed since the last one (same newest match)."""
        taken = int(now if now is not None else time.time())
        newest = snapshot.get("newest_match_id")
        with closing(self._connect()) as db, db:
            last = db.execute(
                "SELECT newest_match_id FROM snapshots WHERE account_id = ? ORDER BY taken_at DESC, id DESC LIMIT 1",
                (account_id,),
            ).fetchone()
            if last is not None and newest is not None and last["newest_match_id"] == newest:
                return False
            db.execute(
                "INSERT INTO snapshots (account_id, taken_at, newest_match_id, body) VALUES (?, ?, ?, ?)",
                (account_id, taken, newest, _dumps({**snapshot, "taken_at": taken})),
            )
            db.execute(
                "DELETE FROM snapshots WHERE account_id = ? AND id NOT IN "
                "(SELECT id FROM snapshots WHERE account_id = ? ORDER BY taken_at DESC, id DESC LIMIT ?)",
                (account_id, account_id, MAX_SNAPSHOTS),
            )
        return True

    def snapshots(self, account_id: int, limit: int = 60) -> list[dict[str, Any]]:
        """The latest snapshots, oldest first (ready to draw as a line)."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT body FROM snapshots WHERE account_id = ? ORDER BY taken_at DESC, id DESC LIMIT ?",
                (account_id, limit),
            ).fetchall()
        return [json.loads(r["body"]) for r in reversed(rows)]

    def latest_snapshot(self, account_id: int) -> dict[str, Any] | None:
        found = self.snapshots(account_id, limit=1)
        return found[0] if found else None

    # ------------------------------------------------------------------ focus

    def get_focus(self, account_id: int, owner: str = LOCAL_OWNER) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM focus WHERE owner = ? AND account_id = ?", (owner, account_id)).fetchone()
        return json.loads(row["body"]) if row else None

    def set_focus(self, account_id: int, focus: Mapping[str, Any], owner: str = LOCAL_OWNER) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO focus (owner, account_id, body) VALUES (?, ?, ?) "
                "ON CONFLICT (owner, account_id) DO UPDATE SET body = excluded.body",
                (owner, account_id, _dumps(dict(focus))),
            )

    def end_focus(
        self, account_id: int, outcome: Mapping[str, Any], *, now: int | None = None, owner: str = LOCAL_OWNER
    ) -> bool:
        """Remove the current goal and keep it in the log with how it went."""
        ended = int(now if now is not None else time.time())
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT body FROM focus WHERE owner = ? AND account_id = ?", (owner, account_id)).fetchone()
            if row is None:
                return False
            db.execute("DELETE FROM focus WHERE owner = ? AND account_id = ?", (owner, account_id))
            db.execute(
                "INSERT INTO focus_log (owner, account_id, ended_at, body) VALUES (?, ?, ?, ?)",
                (owner, account_id, ended, _dumps({**json.loads(row["body"]), **dict(outcome), "ended_at": ended})),
            )
            db.execute(
                "DELETE FROM focus_log WHERE owner = ? AND account_id = ? AND id NOT IN "
                "(SELECT id FROM focus_log WHERE owner = ? AND account_id = ? ORDER BY ended_at DESC, id DESC LIMIT ?)",
                (owner, account_id, owner, account_id, MAX_PAST_FOCUSES),
            )
        return True

    def past_focuses(self, account_id: int, limit: int = 8, owner: str = LOCAL_OWNER) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT body FROM focus_log WHERE owner = ? AND account_id = ? ORDER BY ended_at DESC, id DESC LIMIT ?",
                (owner, account_id, limit),
            ).fetchall()
        return [json.loads(r["body"]) for r in rows]

    # ------------------------------------------------------------------ cache

    def cache_get(self, kind: str, match_id: int, account_id: int = 0) -> Any | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT body FROM cache WHERE kind = ? AND match_id = ? AND account_id = ?",
                (kind, match_id, account_id),
            ).fetchone()
        return json.loads(row["body"]) if row else None

    def cache_put(self, kind: str, match_id: int, body: Any, account_id: int = 0, *, now: int | None = None) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO cache (kind, match_id, account_id, saved_at, body) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (kind, match_id, account_id) DO UPDATE SET saved_at = excluded.saved_at, body = excluded.body",
                (kind, match_id, account_id, int(now if now is not None else time.time()), _dumps(body)),
            )
            db.execute(  # keep the newest entries of each kind so the cache cannot grow without limit
                "DELETE FROM cache WHERE kind = ? AND rowid NOT IN "
                "(SELECT rowid FROM cache WHERE kind = ? ORDER BY saved_at DESC, rowid DESC LIMIT ?)",
                (kind, kind, MAX_CACHE_PER_KIND),
            )

    # ------------------------------------------------------------------ favorites

    @staticmethod
    def _favorite(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "account_id": row["account_id"],
            "group": row["grp"],
            "nickname": row["nickname"],
            "name": row["name"],
            "avatar": row["avatar"],
            "added_at": row["added_at"],
            "seen_at": row["seen_at"],
        }

    def favorites(self, owner: str = LOCAL_OWNER) -> list[dict[str, Any]]:
        """Friends first, then pro players, then the rest; by name inside each group."""
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM favorites WHERE owner = ?", (owner,)).fetchall()
        items = [self._favorite(r) for r in rows]
        order = {g: i for i, g in enumerate(FAVORITE_GROUPS)}
        items.sort(key=lambda f: (order.get(f["group"], len(order)), (f["nickname"] or f["name"] or "").lower(), f["account_id"]))
        return items

    def get_favorite(self, account_id: int, owner: str = LOCAL_OWNER) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM favorites WHERE owner = ? AND account_id = ?", (owner, account_id)).fetchone()
        return self._favorite(row) if row else None

    def save_favorite(
        self,
        account_id: int,
        *,
        group: str,
        nickname: str | None,
        name: str | None,
        avatar: str | None,
        now: int | None = None,
        owner: str = LOCAL_OWNER,
    ) -> bool:
        """Add or update one. Returns False (and saves nothing) if this would pass the limit."""
        if group not in FAVORITE_GROUPS:
            raise ValueError(f"unknown group {group!r}")
        stamp = int(now if now is not None else time.time())
        with closing(self._connect()) as db, db:
            exists = db.execute("SELECT 1 FROM favorites WHERE owner = ? AND account_id = ?", (owner, account_id)).fetchone()
            if not exists:
                (count,) = db.execute("SELECT COUNT(*) FROM favorites WHERE owner = ?", (owner,)).fetchone()
                if count >= MAX_FAVORITES:
                    return False
            db.execute(
                # A player is saved from their card, so they were just looked at: that is the first "last analysed".
                "INSERT INTO favorites (owner, account_id, grp, nickname, name, avatar, added_at, seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (owner, account_id) DO UPDATE SET grp = excluded.grp, nickname = excluded.nickname, "
                "name = COALESCE(excluded.name, favorites.name), avatar = COALESCE(excluded.avatar, favorites.avatar)",
                (owner, account_id, group, nickname, name, avatar, stamp, stamp),
            )
        return True

    def delete_favorite(self, account_id: int, owner: str = LOCAL_OWNER) -> bool:
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM favorites WHERE owner = ? AND account_id = ?", (owner, account_id))
        return cursor.rowcount > 0

    def touch_favorite(
        self, account_id: int, *, name: str | None, avatar: str | None, now: int | None = None, owner: str = LOCAL_OWNER
    ) -> bool:
        """After an analysis: keep a saved player's name and picture current and note when they were last looked at."""
        stamp = int(now if now is not None else time.time())
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                "UPDATE favorites SET name = COALESCE(?, name), avatar = COALESCE(?, avatar), seen_at = ? "
                "WHERE owner = ? AND account_id = ?",
                (name, avatar, stamp, owner, account_id),
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------------------ settings

    def get_setting(self, key: str, owner: str = LOCAL_OWNER) -> Any | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM settings WHERE owner = ? AND key = ?", (owner, key)).fetchone()
        return json.loads(row["body"]) if row else None

    def set_setting(self, key: str, value: Any, owner: str = LOCAL_OWNER) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO settings (owner, key, body) VALUES (?, ?, ?) "
                "ON CONFLICT (owner, key) DO UPDATE SET body = excluded.body",
                (owner, key, _dumps(value)),
            )

    def delete_setting(self, key: str, owner: str = LOCAL_OWNER) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM settings WHERE owner = ? AND key = ?", (owner, key))

    # ------------------------------------------------------------------ forgetting people

    def purge_account(self, account_id: int) -> dict[str, int]:
        """Forget everything saved about one Deadlock account: games, snapshots, cached matches, goals.

        Called when the Deadlock API says the player opted out of tracking, so this site stops serving a saved copy of
        history they asked not to have shared. Saved-player lists (which belong to other people) are left alone.
        """
        gone: dict[str, int] = {}
        with closing(self._connect()) as db, db:
            for table in ("games", "snapshots", "cache", "focus", "focus_log"):
                gone[table] = db.execute(f"DELETE FROM {table} WHERE account_id = ?", (account_id,)).rowcount
            # Per-person values about this account by the naming convention "<what>:<account id>" (a practice plan, when
            # someone last looked at it), whoever owns them.
            gone["owner_kv"] = db.execute("DELETE FROM owner_kv WHERE key LIKE ?", (f"%:{int(account_id)}",)).rowcount
        return gone

    def _delete_owner_rows(self, db: sqlite3.Connection, owners: list[str]) -> dict[str, int]:
        gone: dict[str, int] = {}
        if not owners:
            return gone
        marks = ",".join("?" for _ in owners)
        for table in ("favorites", "focus", "focus_log", "settings", "owner_kv", "owners", *self._extra_present(db)):
            gone[table] = db.execute(f"DELETE FROM {table} WHERE owner IN ({marks})", owners).rowcount
        return gone

    def purge_owner(self, owner: str) -> dict[str, int]:
        """Delete every row one owner has, in every table that has an owner (feature tables and small values included).

        Unlike ``delete_owner`` this never touches saved match history, which belongs to a Deadlock account.
        """
        with closing(self._connect()) as db, db:
            return self._delete_owner_rows(db, [owner])

    def delete_owner(self, owner: str, *, account_id: int | None = None, everything: bool = False) -> dict[str, int]:
        """Delete everything stored for one person ("delete my data").

        Their own rows go from every table that has an owner, including feature tables. ``account_id`` (the account they are
        signed in as) also removes the saved history for that account. ``everything`` is for the one-person local app,
        where the whole database is that person's: it empties it.
        """
        with closing(self._connect()) as db, db:
            if everything:
                gone = {}
                for table in ("games", "snapshots", "cache", "favorites", "focus", "focus_log", "settings", "owner_kv", "owners",
                              *self._extra_present(db)):
                    gone[table] = db.execute(f"DELETE FROM {table}").rowcount
                return gone
            gone = self._delete_owner_rows(db, [owner])
            if account_id is not None:
                for table in ("games", "snapshots", "cache"):
                    gone[table] = db.execute(f"DELETE FROM {table} WHERE account_id = ?", (account_id,)).rowcount
        return gone

    def export_owner(self, owner: str, *, account_id: int | None = None, everything: bool = False) -> dict[str, Any]:
        """Everything stored for one person, as plain data a person can read and keep."""

        def plain(value: Any) -> Any:
            return value.hex() if isinstance(value, (bytes, bytearray)) else value

        scope = "" if everything else " WHERE owner = ?"
        args: tuple[Any, ...] = () if everything else (owner,)
        with closing(self._connect()) as db:
            out: dict[str, Any] = {
                "owner": owner,
                "exported_at": int(time.time()),
                "favorites": [self._favorite(r) for r in db.execute(f"SELECT * FROM favorites{scope}", args)],
                "settings": {r["key"]: json.loads(r["body"]) for r in db.execute(f"SELECT * FROM settings{scope}", args)},
                "values": {r["key"]: json.loads(r["body"]) for r in db.execute(f"SELECT * FROM owner_kv{scope}", args)}
                if not everything
                else {f'{r["owner"]}/{r["key"]}': json.loads(r["body"]) for r in db.execute("SELECT * FROM owner_kv")},
                "goals": {
                    "current": [
                        {"account_id": r["account_id"], **json.loads(r["body"])} for r in db.execute(f"SELECT * FROM focus{scope}", args)
                    ],
                    "past": [
                        {"account_id": r["account_id"], **json.loads(r["body"])}
                        for r in db.execute(f"SELECT * FROM focus_log{scope} ORDER BY ended_at DESC, id DESC", args)
                    ],
                },
                "tables": {
                    name: [{k: plain(r[k]) for k in r.keys()} for r in db.execute(f"SELECT * FROM {name}{scope}", args)]
                    for name in self._extra_present(db)
                },
            }
            accounts: list[int]
            if everything:
                accounts = [r[0] for r in db.execute("SELECT DISTINCT account_id FROM games ORDER BY account_id")]
            else:
                accounts = [account_id] if account_id is not None else []
            history = {}
            for acct in accounts:
                history[str(acct)] = {
                    "games": [json.loads(r["row"]) for r in db.execute(
                        "SELECT row FROM games WHERE account_id = ? ORDER BY start_time DESC, match_id DESC", (acct,))],
                    "snapshots": [json.loads(r["body"]) for r in db.execute(
                        "SELECT body FROM snapshots WHERE account_id = ? ORDER BY taken_at, id", (acct,))],
                }
            out["history"] = history
        return out

    def reassign_owner(self, old: str, new: str) -> dict[str, dict[str, int]]:
        """Move what one owner has saved to another (an anonymous visitor who then signs in with Steam).

        Where both have the same thing the one changed more recently stays and the other is dropped; nothing is overwritten
        blindly. Returns, per table, how many rows moved and how many were dropped because the new owner already had them.
        """
        report: dict[str, dict[str, int]] = {}
        if old == new:
            return report
        with closing(self._connect()) as db, db:
            def tally(table: str, moved: int, dropped: int) -> None:
                if moved or dropped:
                    report[table] = {"moved": moved, "dropped": dropped}

            # saved players: the row looked at or added most recently wins
            moved = dropped = 0
            for row in db.execute("SELECT * FROM favorites WHERE owner = ?", (old,)).fetchall():
                mine = db.execute("SELECT * FROM favorites WHERE owner = ? AND account_id = ?", (new, row["account_id"])).fetchone()
                if mine is not None:
                    if (mine["seen_at"] or mine["added_at"]) >= (row["seen_at"] or row["added_at"]):
                        dropped += 1
                        continue
                    db.execute("DELETE FROM favorites WHERE owner = ? AND account_id = ?", (new, row["account_id"]))
                    dropped += 1
                (count,) = db.execute("SELECT COUNT(*) FROM favorites WHERE owner = ?", (new,)).fetchone()
                if count >= MAX_FAVORITES:
                    dropped += 1
                    continue
                db.execute("UPDATE favorites SET owner = ? WHERE owner = ? AND account_id = ?", (new, old, row["account_id"]))
                moved += 1
            tally("favorites", moved, dropped)

            # small values: the more recently changed one wins
            moved = dropped = 0
            for row in db.execute("SELECT key, updated FROM owner_kv WHERE owner = ?", (old,)).fetchall():
                mine = db.execute("SELECT updated FROM owner_kv WHERE owner = ? AND key = ?", (new, row["key"])).fetchone()
                if mine is not None:
                    dropped += 1
                    if mine["updated"] >= row["updated"]:
                        continue
                    db.execute("DELETE FROM owner_kv WHERE owner = ? AND key = ?", (new, row["key"]))
                db.execute("UPDATE owner_kv SET owner = ? WHERE owner = ? AND key = ?", (new, old, row["key"]))
                moved += 1
            tally("owner_kv", moved, dropped)

            # goals and settings: keep the new owner's if it has one
            for table, keys in (("focus", "account_id"), ("settings", "key")):
                cursor = db.execute(f"UPDATE OR IGNORE {table} SET owner = ? WHERE owner = ?", (new, old))
                moved = cursor.rowcount
                dropped = db.execute(f"DELETE FROM {table} WHERE owner = ?", (old,)).rowcount
                tally(table, moved, dropped)
            moved = db.execute("UPDATE focus_log SET owner = ? WHERE owner = ?", (new, old)).rowcount
            tally("focus_log", moved, 0)

            for name in self._extra_present(db):
                moved = db.execute(f"UPDATE OR IGNORE {name} SET owner = ? WHERE owner = ?", (new, old)).rowcount
                dropped = db.execute(f"DELETE FROM {name} WHERE owner = ?", (old,)).rowcount
                tally(name, moved, dropped)

            db.execute("DELETE FROM owners WHERE owner = ?", (old,))
        return report

    # ------------------------------------------------------------------ keeping the database small

    def purge_idle_owners(self, ttl_days: int, *, now: int | None = None) -> int:
        """Forget anonymous visitors not seen for ``ttl_days`` days, with everything they saved. Returns how many."""
        cutoff = int(time.time() if now is None else now) - ttl_days * 86400
        with closing(self._connect()) as db, db:
            owners = [
                r["owner"]
                for r in db.execute("SELECT owner FROM owners WHERE owner LIKE ? AND last_seen < ?", (ANON_PREFIX + "%", cutoff))
            ]
            for i in range(0, len(owners), 500):
                self._delete_owner_rows(db, owners[i : i + 500])
        return len(owners)

    def limit_anonymous_owners(self, keep: int) -> int:
        """Keep at most ``keep`` anonymous visitors; the ones not seen for longest go first. Returns how many went."""
        with closing(self._connect()) as db, db:
            owners = [
                r["owner"]
                for r in db.execute(
                    "SELECT owner FROM owners WHERE owner LIKE ? ORDER BY last_seen DESC, owner LIMIT -1 OFFSET ?",
                    (ANON_PREFIX + "%", keep),
                )
            ]
            for i in range(0, len(owners), 500):
                self._delete_owner_rows(db, owners[i : i + 500])
        return len(owners)

    def evict_games(self, max_rows: int) -> int:
        """Keep the games table under ``max_rows``. Accounts nobody is signed in as go first, oldest games first.

        An account somebody signed in with Steam for (an ``owners`` row ``steam:<id>``) is never evicted here.
        Returns how many game rows were removed.
        """
        removed = 0
        with closing(self._connect()) as db, db:
            (total,) = db.execute("SELECT COUNT(*) FROM games").fetchone()
            if total <= max_rows:
                return 0
            candidates = db.execute(
                "SELECT account_id, COUNT(*) AS n, MAX(start_time) AS newest FROM games "
                "WHERE 'steam:' || account_id NOT IN (SELECT owner FROM owners) "
                "GROUP BY account_id ORDER BY newest ASC, account_id"
            ).fetchall()
            for row in candidates:
                if total - removed <= max_rows:
                    break
                for table in ("games", "snapshots", "cache"):
                    db.execute(f"DELETE FROM {table} WHERE account_id = ?", (row["account_id"],))
                removed += row["n"]
        return removed

    def enforce_caps(self) -> int:
        """Trim feature tables and small values that grew past their limits (the insert triggers do this as it happens;
        this catches rows written before a limit was lowered). Returns how many rows were removed."""
        removed = 0
        with closing(self._connect()) as db, db:
            for name in self._extra_present(db):
                cap = EXTRA_CAPS[name]
                owners = [r[0] for r in db.execute(f"SELECT owner FROM {name} GROUP BY owner HAVING COUNT(*) > ?", (cap,))]
                for owner in owners:
                    removed += db.execute(
                        f"DELETE FROM {name} WHERE owner = ? AND rowid IN "
                        f"(SELECT rowid FROM {name} WHERE owner = ? ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                        (owner, owner, cap),
                    ).rowcount
            owners = [r[0] for r in db.execute("SELECT owner FROM owner_kv GROUP BY owner HAVING COUNT(*) > ?", (MAX_OWNER_KEYS,))]
            for owner in owners:
                removed += db.execute(
                    "DELETE FROM owner_kv WHERE owner = ? AND key IN "
                    "(SELECT key FROM owner_kv WHERE owner = ? ORDER BY updated DESC, key LIMIT -1 OFFSET ?)",
                    (owner, owner, MAX_OWNER_KEYS),
                ).rowcount
        return removed

    def housekeeping(
        self, *, anon_ttl_days: int, max_game_rows: int, max_anonymous_owners: int, now: int | None = None
    ) -> dict[str, int]:
        """The hourly tidy-up for a public site. Each step is independent, so one failing does not stop the rest."""
        done: dict[str, int] = {}
        for label, step in (
            ("idle_owners", lambda: self.purge_idle_owners(anon_ttl_days, now=now)),
            ("extra_owners", lambda: self.limit_anonymous_owners(max_anonymous_owners)),
            ("capped_rows", self.enforce_caps),
            ("evicted_games", lambda: self.evict_games(max_game_rows)),
        ):
            try:
                done[label] = step()
            except sqlite3.Error:
                done[label] = -1
        return done
