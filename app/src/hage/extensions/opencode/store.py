from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from hage.agent_api import Cursor, title_update

from .transcripts import Message, Part, message_updates, session_title

STORE = "opencode.db"
TESTED_MARKER = "20261218030000_session_doorbell"
STORE_KEY = "opencode:"
TURN_SHIFT = 32
INDEX_SHIFT = 12
PLACES = 1 << INDEX_SHIFT
INDEXES = 1 << (TURN_SHIFT - INDEX_SHIFT)
TURN_SPAN = 1 << TURN_SHIFT
SESSION_LIMIT = 2000

# `time_updated` is the turn start; the newest write is a message or `time_idle`.
ACTIVITY = (
    "max(coalesce(s.time_updated, 0), coalesce(s.time_idle, 0), coalesce((select"
    " max(m.time_created) from session_message m where m.session_id = s.id), 0))"
)
SESSIONS_SQL = (
    f"select id, directory, title, activity from (select s.id, s.directory, s.title,"
    f" s.parent_id, {ACTIVITY} as activity from session_v2 s)"
    " where parent_id is null and activity >= ?"
    " order by activity desc, id desc limit ?"
)
SESSION_SQL = f"select s.id, s.directory, s.title, {ACTIVITY} from session_v2 s where s.id = ?"
TOP_SESSION_SQL = SESSION_SQL + " and s.parent_id is null"
# A `kill -9` of the writer leaves `time_busy` standing.
BUSY_SQL = (
    f"select id, directory, title, activity from (select s.id, s.directory, s.title,"
    f" s.parent_id, s.time_busy, s.time_idle, {ACTIVITY} as activity from session_v2 s)"
    " where parent_id is null and time_busy is not null and time_busy > coalesce(time_idle, -1)"
    " order by activity desc, id desc"
)

REQUIRED = {
    "migration": ("id",),
    "session_v2": (
        "id",
        "parent_id",
        "directory",
        "title",
        "time_created",
        "time_updated",
        "time_busy",
        "time_idle",
    ),
    "session_message": (
        "id",
        "session_id",
        "type",
        "seq",
        "time_created",
        "time_updated",
        "data",
    ),
    "session_part": (
        "message_id",
        "session_id",
        "ordinal",
        "type",
        "call_id",
        "time_created",
        "time_updated",
        "data",
    ),
}


class StoreFormatError(Exception):
    """The store holds something this reader does not know, or is not readable."""


@dataclass(frozen=True)
class SessionRow:
    id: str
    directory: str
    title: str | None
    activity_ms: int


def store_path() -> str | None:
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    folder = os.path.join(data, "opencode")
    override = os.environ.get("OPENCODE_DB")
    if override == ":memory:":
        return None
    if override:
        return override if os.path.isabs(override) else os.path.join(folder, override)
    return os.path.join(folder, STORE)


def holds_session(path: str, session_id: str) -> bool:
    """Whether the store at `path` has a session row: false when it is missing or unreadable."""
    try:
        db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        return (
            db.execute("select 1 from session_v2 where id = ?", (session_id,)).fetchone()
            is not None
        )
    except sqlite3.Error:
        return False
    finally:
        db.close()


def has_credential(path: str) -> bool | None:
    """Whether the store has a stored sign-in; None when it is missing or cannot be read. A
    provider that the environment or a config file names is not a row, so it does not count."""
    if not os.path.isfile(path):
        return None
    try:
        db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        return (
            db.execute("select 1 from credential where active = 1 limit 1").fetchone() is not None
        )
    except sqlite3.Error:
        return None
    finally:
        db.close()


def member_path(store: str, session_id: str) -> str:
    return f"{store}/{session_id}"


def split_member(path: str) -> tuple[str, str]:
    store, session_id = os.path.split(path)
    return store, session_id


# An offset is `(turn + 1) << 32 | message index << 12 | place`: a later row never moves an earlier one.
def offset_of(turn: int, index: int, place: int) -> int:
    if index >= INDEXES or place >= PLACES:
        raise StoreFormatError("a turn or a message holds more than its offsets")
    return ((turn + 1) << TURN_SHIFT) | (index << INDEX_SHIFT) | place


def turn_of(offset: int) -> int:
    return (offset >> TURN_SHIFT) - 1


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        try:
            self._db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise StoreFormatError(f"cannot open it: {exc}") from exc
        try:
            self._check()
        except sqlite3.Error as exc:
            self._db.close()
            raise StoreFormatError(f"cannot read it: {exc}") from exc
        except StoreFormatError:
            self._db.close()
            raise

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self._db.close()

    def _check(self) -> None:
        for table, columns in REQUIRED.items():
            found = {row[1] for row in self._db.execute(f"pragma table_info({table})")}
            if missing := [c for c in columns if c not in found]:
                what = "no table" if not found else "no column " + ", ".join(missing) + " in table"
                raise StoreFormatError(f"{what} {table}")

    def _rows(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        try:
            return self._db.execute(sql, args).fetchall()
        except sqlite3.Error as exc:
            raise StoreFormatError(f"cannot read it: {exc}") from exc

    def marker(self) -> str | None:
        [(newest,)] = self._rows("select max(id) from migration")
        return newest

    def sessions(self, since_ms: int | None = None, limit: int | None = None) -> list[SessionRow]:
        """A row with a `parent_id` is a subagent's session."""
        rows = self._rows(SESSIONS_SQL, since_ms or 0, -1 if limit is None else limit)
        return [_session_row(r) for r in rows]

    def session(self, session_id: str) -> SessionRow | None:
        rows = self._rows(SESSION_SQL, session_id)
        return _session_row(rows[0]) if rows else None

    def busy_sessions(self) -> list[SessionRow]:
        return [_session_row(r) for r in self._rows(BUSY_SQL)]

    def top_level_session(self, session_id: str) -> SessionRow | None:
        rows = self._rows(TOP_SESSION_SQL, session_id)
        return _session_row(rows[0]) if rows else None

    def first_prompt(self, session_id: str) -> str | None:
        rows = self._rows(
            "select data from session_message where session_id = ? and type = 'user'"
            " order by seq limit 1",
            session_id,
        )
        data = _json(rows[0][0]) if rows else {}
        text = data.get("text")
        return text if isinstance(text, str) and text.strip() else None

    def turn_start(self, session_id: str, turn: int) -> int | None:
        if turn <= 0:
            return -1
        rows = self._rows(
            "select seq from session_message where session_id = ? and type = 'idle'"
            " order by seq limit 1 offset ?",
            session_id,
            turn - 1,
        )
        return rows[0][0] if rows else None

    def turn_count(self, session_id: str) -> int:
        [(idles, last)] = self._rows(
            "select count(*), max(seq) from session_message where session_id = ? and type = 'idle'",
            session_id,
        )
        after = self._rows(
            "select 1 from session_message where session_id = ? and seq > ? limit 1",
            session_id,
            -1 if last is None else last,
        )
        return idles + (1 if after else 0)

    def version(self, session_id: str) -> tuple[str, int]:
        [message] = self._rows(
            "select count(*), max(time_updated) from session_message where session_id = ?",
            session_id,
        )
        [part] = self._rows(
            "select count(*), max(time_updated) from session_part where session_id = ?",
            session_id,
        )
        own = self._rows("select time_updated, title from session_v2 where id = ?", session_id)
        newest = max((t for t in (message[1], part[1], *(o[0] for o in own)) if t), default=0)
        digest = hashlib.sha256(json.dumps([message, part, own]).encode()).hexdigest()
        return digest, newest

    def messages(self, session_id: str, after_seq: int) -> list[Message]:
        rows = self._rows(
            "select id, type, seq, time_created, time_updated, data from session_message"
            " where session_id = ? and seq > ? order by seq",
            session_id,
            after_seq,
        )
        return [Message(r[0], r[1], r[2], r[3], r[4], _json(r[5])) for r in rows]

    def parts(self, session_id: str, after_seq: int) -> dict[str, list[Part]]:
        rows = self._rows(
            "select p.message_id, p.ordinal, p.type, p.call_id, p.time_created, p.time_updated,"
            " p.data from session_part p join session_message m on m.id = p.message_id"
            " where p.session_id = ? and m.session_id = ? and m.seq > ?"
            " order by m.seq, p.ordinal",
            session_id,
            session_id,
            after_seq,
        )
        found: dict[str, list[Part]] = {}
        for r in rows:
            found.setdefault(r[0], []).append(Part(r[1], r[2], r[3], r[4], r[5], _json(r[6])))
        return found

    def newest_compaction(self, session_id: str) -> tuple[int, int] | None:
        for seq, data in self._rows(
            "select seq, data from session_message where session_id = ? and type = 'compaction'"
            " order by seq desc",
            session_id,
        ):
            if _json(data).get("status") == "completed":
                [(idles,)] = self._rows(
                    "select count(*) from session_message"
                    " where session_id = ? and type = 'idle' and seq < ?",
                    session_id,
                    seq,
                )
                return seq, idles
        return None


def _session_row(r: tuple[Any, ...]) -> SessionRow:
    return SessionRow(r[0], r[1] or "", session_title(r[2]), r[3] or 0)


def _json(text: Any) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise StoreFormatError("a row's data is not JSON") from exc
    if not isinstance(value, dict):
        raise StoreFormatError("a row's data is not an object")
    return value


def session_updates(store: Store, session_id: str, from_turn: int = 0) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []
    row = store.session(session_id)
    if row is not None and row.title:
        updates += [{**u, "_meta": {"offset": 0}} for u in title_update(row.title)]
    after = store.turn_start(session_id, from_turn)
    if after is None:
        return updates
    parts = store.parts(session_id, after)
    turn, index = from_turn, 0
    for message in store.messages(session_id, after):
        for place, update in message_updates(message, parts.get(message.id, [])):
            meta = {**(update.get("_meta") or {}), "offset": offset_of(turn, index, place)}
            updates.append({**update, "_meta": meta})
        index += 1
        if message.type == "idle":
            turn, index = turn + 1, 0
    return updates


def snapshot(store: Store, session_id: str, path: str) -> tuple[Cursor, float]:
    st = os.stat(path)
    digest, newest = store.version(session_id)
    key = Cursor(
        offset=0, inode=st.st_ino, size=st.st_size, head_hash=STORE_KEY + digest, snapshot=True
    )
    return key, newest / 1000


def next_turn_offset(store: Store, session_id: str) -> int:
    return (store.turn_count(session_id) + 1) << TURN_SHIFT
