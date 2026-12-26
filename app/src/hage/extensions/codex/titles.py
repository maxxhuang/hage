"""codex's own thread names (#380): the last line for the id in `session_index.jsonl`, else
`threads.name` in `state_5.sqlite`, read-only.

Neither is documented. The index is a plain append-only file. The database is kept by sqlx
(migration 62 on 0.164.0, `user_version` 0) in WAL mode, so it is opened in place with
`mode=ro`. A missing table or column, or a read error, is no title, never a crash.
"""

from __future__ import annotations

import contextlib
import glob
import json
import logging
import os
import sqlite3

from hage.agent_api import Found, format_marker

log = logging.getLogger(__name__)

INDEX = "session_index.jsonl"
STATE_DB = "state_5.sqlite"
COLUMNS = ("id", "name")
# sqlx's newest migration on codex-cli 0.172.0 (measured 2026-12-19).
TESTED_MIGRATION = "64"
_warned: set[str] = set()
_cache: dict[str, tuple[object, dict[str, str]]] = {}


def title(home: str, thread_id: str) -> str | None:
    return names(home).get(thread_id) or None


def names(home: str) -> dict[str, str]:
    """Every named thread, cached until the index, the database or its `-wal` changes."""
    index, db = os.path.join(home, INDEX), os.path.join(home, STATE_DB)
    key = (_stat(index), _stat(db), _stat(db + "-wal"))
    cached = _cache.get(home)
    if cached and cached[0] == key:
        return cached[1]
    found = {**_from_db(db), **_from_index(index)} if key[0] or key[1] else {}
    _cache[home] = (key, found)
    return found


def _from_index(path: str) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    found[entry["id"]] = str(entry.get("thread_name") or "")
    except OSError:
        return {}
    return {k: v for k, v in found.items() if v}


def _from_db(path: str) -> dict[str, str]:
    if not os.path.exists(path):
        return {}
    try:
        with _read_only(path) as db:
            missing = _missing(db)
            if missing:
                raise sqlite3.DatabaseError(f"threads has no {', '.join(missing)}")
            rows = db.execute("SELECT id, name FROM threads WHERE name != ''").fetchall()
    except (sqlite3.Error, OSError) as exc:
        if path not in _warned:
            _warned.add(path)
            log.warning("codex titles from %s off: %s", path, exc)
        return {}
    return {thread_id: name for thread_id, name in rows if isinstance(name, str)}


def _read_only(path: str) -> contextlib.closing[sqlite3.Connection]:
    return contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0))


def _missing(db: sqlite3.Connection) -> list[str]:
    have = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
    return [c for c in COLUMNS if c not in have]


def _stat(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def db_found(home: str) -> Found:
    """The diagnosis: whether names can be read from the database, not the names."""
    path = os.path.join(home, STATE_DB)
    if not os.path.exists(path):
        others = sorted(
            os.path.basename(p)
            for p in glob.glob(os.path.join(glob.escape(home), "state_[0-9]*.sqlite"))
        )
        reason = f"{STATE_DB} is missing; codex has {', '.join(others)}" if others else None
        return Found("missing", path, reason=reason)
    try:
        with _read_only(path) as db:
            missing = _missing(db)
            migration = _migration(db)
    except sqlite3.Error as exc:
        return Found("broken", path, path, reason=str(exc))
    if missing:
        note = (
            f"migration {migration} found, {TESTED_MIGRATION} tested"
            if migration
            else "no _sqlx_migrations table"
        )
        return Found("broken", path, path, reason=f"threads has no {', '.join(missing)}; {note}")
    return format_marker(path, migration, TESTED_MIGRATION, migration == TESTED_MIGRATION)


def _migration(db: sqlite3.Connection) -> str | None:
    """The newest migration sqlx applied, or None when the table is not there."""
    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_sqlx_migrations'"
    ).fetchone()
    if table is None:
        return None
    newest = db.execute("SELECT MAX(version) FROM _sqlx_migrations").fetchone()[0]
    return None if newest is None else str(newest)
