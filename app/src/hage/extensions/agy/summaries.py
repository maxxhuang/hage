"""agy's own title and workspace for each conversation, from `conversation_summaries.db`.

Undocumented (`user_version` 3, `docs/research/agy-title-storage.md`). Live agy processes hold
it open in WAL mode, so it is opened in place with `mode=ro`: `immutable=1` would miss rows
still in the `-wal` file.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from typing import NamedTuple
from urllib.parse import unquote, urlparse

from hage.agent_api import Found, format_marker

log = logging.getLogger(__name__)

COLUMNS = ("conversation_id", "title", "workspace_uris")
# agy 1.2.17 to 1.6.1 (measured 2026-12-19): the table was rebuilt and the version stayed 3.
TESTED_USER_VERSION = 3
_warned: set[str] = set()
_cache: dict[str, tuple[tuple[object, ...], dict[str, Summary]]] = {}


class Summary(NamedTuple):
    title: str
    cwd: str


def read(home: str) -> dict[str, Summary]:
    """Every conversation in one query, cached until the `.db` or its `-wal` changes."""
    path = os.path.join(home, "conversation_summaries.db")
    key = (_stat(path), _stat(path + "-wal"))
    if key[0] is None:
        return {}
    cached = _cache.get(path)
    if cached and cached[0] == key:
        return cached[1]
    try:
        rows = _select(path)
    except (sqlite3.Error, OSError) as exc:
        if path not in _warned:
            _warned.add(path)
            log.warning("agy titles off: cannot read %s: %s", path, exc)
        rows = []
    found = {cid: Summary(title or "", _first_path(uris)) for cid, title, uris in rows}
    _cache[path] = (key, found)
    return found


def _stat(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def look(home: str) -> Found:
    """The diagnosis: whether the titles can be read, not the titles. The columns guard the
    read; `user_version` only warns."""
    path = os.path.join(home, "conversation_summaries.db")
    if not os.path.exists(path):
        return Found("missing", path)
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(conversation_summaries)")}
        version = db.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as exc:
        return Found("broken", path, path, reason=str(exc))
    finally:
        db.close()
    missing = [c for c in COLUMNS if c not in have]
    if missing:
        return Found(
            "broken", path, path, reason=f"conversation_summaries has no {', '.join(missing)}"
        )
    marker = format_marker(
        "PRAGMA user_version",
        str(version),
        str(TESTED_USER_VERSION),
        version == TESTED_USER_VERSION,
    )
    return Found(marker.state, path, path, reason=marker.reason)


def _select(path: str) -> list[tuple[str, str, str]]:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(conversation_summaries)")}
        missing = [c for c in COLUMNS if c not in have]
        if missing:
            raise sqlite3.DatabaseError(f"conversation_summaries has no {', '.join(missing)}")
        return db.execute(
            "SELECT conversation_id, title, workspace_uris FROM conversation_summaries"
        ).fetchall()
    finally:
        db.close()


def _first_path(workspace_uris: str | None) -> str:
    try:
        uri = (json.loads(workspace_uris or "[]") or [""])[0]
    except ValueError, TypeError, IndexError, KeyError:
        return ""
    if not isinstance(uri, str):
        return ""
    parsed = urlparse(uri)
    return unquote(parsed.path) if parsed.scheme == "file" else ""


CHILD_COLUMNS = (
    "conversation_id",
    "preview",
    "agent_name",
    "status",
    "not_fully_idle",
    "killed",
    "last_modified_time",
)


class Child(NamedTuple):
    preview: str
    agent_name: str
    status: str
    not_fully_idle: bool
    killed: bool
    modified_at: str


def children(home: str, parent: str) -> dict[str, Child]:
    """The subagent conversations `parent` started (`parent_conversation_id`). The row can
    come about 12 s after the child's first step (measured, agy 1.4.0)."""
    path = os.path.join(home, "conversation_summaries.db")
    if _stat(path) is None:
        return {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        try:
            have = {row[1] for row in db.execute("PRAGMA table_info(conversation_summaries)")}
            if not {"parent_conversation_id", *CHILD_COLUMNS} <= have:
                return {}
            rows = db.execute(
                f"SELECT {', '.join(CHILD_COLUMNS)} FROM conversation_summaries"
                " WHERE parent_conversation_id = ?",
                (parent,),
            ).fetchall()
        finally:
            db.close()
    except (sqlite3.Error, OSError) as exc:
        log.info("agy subagents: cannot read %s: %s", path, exc)
        return {}
    return {
        cid: Child(
            preview or "", name or "", status or "", bool(idle), bool(killed), modified or ""
        )
        for cid, preview, name, status, idle, killed, modified in rows
    }


_parents: dict[str, tuple[tuple[object, ...], dict[str, str]]] = {}


def parents(home: str) -> dict[str, str]:
    """Each subagent conversation to its parent, cached like `read`."""
    path = os.path.join(home, "conversation_summaries.db")
    key = (_stat(path), _stat(path + "-wal"))
    if key[0] is None:
        return {}
    cached = _parents.get(path)
    if cached and cached[0] == key:
        return cached[1]
    found: dict[str, str] = {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        try:
            have = {row[1] for row in db.execute("PRAGMA table_info(conversation_summaries)")}
            if "parent_conversation_id" in have:
                found = dict(
                    db.execute(
                        "SELECT conversation_id, parent_conversation_id FROM conversation_summaries"
                        " WHERE parent_conversation_id != ''"
                    ).fetchall()
                )
        finally:
            db.close()
    except (sqlite3.Error, OSError) as exc:
        log.info("agy subagents: cannot read %s: %s", path, exc)
    _parents[path] = (key, found)
    return found
