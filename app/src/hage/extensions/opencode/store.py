from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from enum import Enum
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
FIRES_KEPT = 50

# `time_updated` is the turn start; the newest write is a message or `time_idle`. A parent's own
# rows stop while its subagent works, so the newest write of a descendant counts too.
ACTIVITY = (
    "coalesce((with recursive tree(id) as (select s.id union select c.id from session_v2 c"
    " join tree t on c.parent_id = t.id) select max(max(x.time_updated, coalesce(x.time_idle, 0),"
    " coalesce((select max(m.time_created) from session_message m where m.session_id = x.id), 0)))"
    " from session_v2 x join tree on x.id = tree.id), 0)"
)
SESSIONS_SQL = (
    f"select id, directory, title, activity from (select s.id, s.directory, s.title,"
    f" s.parent_id, {ACTIVITY} as activity from session_v2 s)"
    " where parent_id is null and activity >= ?"
    " order by activity desc, id desc limit ?"
)
SESSION_SQL = f"select s.id, s.directory, s.title, {ACTIVITY} from session_v2 s where s.id = ?"
TOP_SESSION_SQL = SESSION_SQL + " and s.parent_id is null"
# A top-level session is busy while it or any descendant has a busy row. A `kill -9` of the
# writer leaves `time_busy` standing, and a standing `job` row alone counts for nothing.
BUSY_SQL = (
    f"select id, directory, title, activity from (select s.id, s.directory, s.title,"
    f" s.parent_id, {ACTIVITY} as activity,"
    " (with recursive tree(id) as (select s.id union select c.id from session_v2 c"
    " join tree t on c.parent_id = t.id) select count(*) from session_v2 x join tree"
    " on x.id = tree.id where x.time_busy is not null and x.time_busy > coalesce(x.time_idle, -1))"
    " as busy from session_v2 s)"
    " where parent_id is null and busy > 0"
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
class ChildRow:
    id: str
    agent: str | None
    title: str | None
    created_ms: int
    busy: bool
    activity_ms: int


@dataclass(frozen=True)
class SubagentCall:
    call_id: str | None
    child: str
    description: str | None


@dataclass(frozen=True)
class ShellCall:
    call_id: str | None
    shell_id: str
    command: str
    description: str | None
    created_ms: int


@dataclass(frozen=True)
class SyntheticMessage:
    created_ms: int
    data: dict[str, Any]


@dataclass(frozen=True)
class AutomationRow:
    id: str
    name: str
    trigger: dict[str, Any]
    action: dict[str, Any]
    status: str
    next_due_ms: int | None
    expires_ms: int | None
    last_run_ms: int | None
    created_ms: int
    updated_ms: int
    session_id: str
    tz: str | None = None


@dataclass(frozen=True)
class AutomationFire:
    automation_id: str
    message_id: str
    created_ms: int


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


def connect_read_only(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True)


def holds_session(path: str, session_id: str) -> bool:
    try:
        with closing(connect_read_only(path)) as db:
            row = db.execute("select 1 from session_v2 where id = ?", (session_id,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


class SignIn(Enum):
    SIGNED_IN = "signed in"
    NONE = "no active sign-in"
    NO_STORE = "no store"
    UNREADABLE = "unreadable"


def sign_in_of(path: str) -> SignIn:
    if not os.path.isfile(path):
        return SignIn.NO_STORE
    try:
        with closing(connect_read_only(path)) as db:
            row = db.execute("select 1 from credential where active = 1 limit 1").fetchone()
    except sqlite3.Error:
        return SignIn.UNREADABLE
    return SignIn.NONE if row is None else SignIn.SIGNED_IN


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
            self._db = connect_read_only(path)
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

    def children(self, session_id: str) -> list[ChildRow]:
        rows = self._rows(
            f"select s.id, s.agent, s.title, s.time_created,"
            f" s.time_busy is not null and s.time_busy > coalesce(s.time_idle, -1), {ACTIVITY}"
            " from session_v2 s where s.parent_id = ? order by s.time_created, s.id",
            session_id,
        )
        return [ChildRow(r[0], r[1], session_title(r[2]), r[3], bool(r[4]), r[5]) for r in rows]

    def job_rows(self, session_id: str) -> list[tuple[str, str | None]]:
        """The running `job` rows that stand for this session and everything under it, as `(id,
        child_session_id)`; none when the store has no `job` table."""
        if not self._rows("select 1 from pragma_table_info('job') limit 1"):
            return []
        return self._rows(
            "with recursive tree(id) as (select ? union select c.id from session_v2 c"
            " join tree t on c.parent_id = t.id)"
            " select j.id, j.child_session_id from job j"
            " where j.session_id in (select id from tree) or j.child_session_id in"
            " (select id from tree)",
            session_id,
        )

    def subagent_calls(self, session_id: str) -> list[SubagentCall]:
        found = []
        for call_id, data in self._tool_parts(session_id, "subagent"):
            state = data.get("state") or {}
            child = (state.get("metadata") or {}).get("sessionID")
            if isinstance(child, str) and child:
                description = (state.get("input") or {}).get("description")
                found.append(
                    SubagentCall(
                        call_id, child, description if isinstance(description, str) else None
                    )
                )
        return found

    def shell_calls(self, session_id: str) -> list[ShellCall]:
        found = []
        for call_id, data in self._tool_parts(session_id, "shell"):
            state = data.get("state") or {}
            args = state.get("input") or {}
            shell_id = (state.get("metadata") or {}).get("shellID")
            if args.get("background") is True and isinstance(shell_id, str) and shell_id:
                description = args.get("description")
                created = (data.get("time") or {}).get("created")
                found.append(
                    ShellCall(
                        call_id,
                        shell_id,
                        str(args.get("command") or ""),
                        description if isinstance(description, str) else None,
                        created if isinstance(created, int) else 0,
                    )
                )
        return found

    def _tool_parts(self, session_id: str, name: str) -> list[tuple[str | None, dict[str, Any]]]:
        rows = self._rows(
            "select p.call_id, p.data from session_part p"
            " join session_message m on m.id = p.message_id"
            " where p.session_id = ? and m.session_id = ? and p.type = 'tool'"
            " and json_extract(p.data, '$.name') = ? order by m.seq, p.ordinal",
            session_id,
            session_id,
            name,
        )
        return [(call_id, _json(data)) for call_id, data in rows]

    def synthetic_messages(self, session_id: str) -> list[SyntheticMessage]:
        rows = self._rows(
            "select time_created, data from session_message"
            " where session_id = ? and type = 'synthetic' order by seq",
            session_id,
        )
        return [SyntheticMessage(created, _json(data)) for created, data in rows]

    def automations(self, session_id: str) -> list[AutomationRow]:
        """The session's own automation rows; none when the store has no `automation` table."""
        columns = {
            name for (name,) in self._rows("select name from pragma_table_info('automation')")
        }
        if not columns:
            return []
        zone = "tz" if "tz" in columns else "null"
        rows = self._rows(
            "select id, name, trigger, action, status, next_due_at, expires_at, last_run_at,"
            f" time_created, time_updated, {zone} from automation where session_id = ?"
            " order by time_created, id",
            session_id,
        )
        found = []
        for r in rows:
            try:
                trigger, action = _json(r[2]), _json(r[3])
            except StoreFormatError:
                continue  # one unreadable row must not hide the others
            found.append(AutomationRow(*r[:2], trigger, action, *r[4:10], session_id, r[10]))
        return found

    def automation_fires(self, session_id: str) -> list[AutomationFire]:
        """The newest `FIRES_KEPT` automation messages of each automation, oldest first."""

        def field(path: str) -> str:
            # SQLite may evaluate a where term before another: guard each extract itself.
            return f"case when json_valid(data) then json_extract(data, '{path}') end"

        rows = self._rows(
            "select automation_id, id, time_created from ("
            f" select {field('$.metadata.automation.id')} as automation_id, id, time_created, seq,"
            f" row_number() over (partition by {field('$.metadata.automation.id')}"
            " order by seq desc) as newest from session_message"
            " where session_id = ? and type = 'synthetic'"
            f" and {field('$.metadata.source')} = 'automation'"
            ") where newest <= ? order by seq",
            session_id,
            FIRES_KEPT,
        )
        return [AutomationFire(*r) for r in rows]

    def last_step(self, session_id: str) -> tuple[str, Any] | None:
        """The newest tool call as `(name, input)`, or text as `("", text)`."""
        rows = self._rows(
            "select p.type, p.data from session_part p"
            " join session_message m on m.id = p.message_id"
            " where p.session_id = ? and m.session_id = ? and p.type in ('tool', 'text')"
            " order by m.seq desc, p.ordinal desc limit 1",
            session_id,
            session_id,
        )
        if not rows:
            return None
        kind, text = rows[0]
        data = _json(text)
        if kind == "text":
            return "", data.get("text")
        return str(data.get("name") or "tool"), (data.get("state") or {}).get("input")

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

    def turn_tail(self, session_id: str) -> tuple[int, int, int]:
        """Finished turns, the messages after the last one, and how many of those are a model
        or agent switch: a switch writes no record of a turn."""
        [(idles, last)] = self._rows(
            "select count(*), max(seq) from session_message where session_id = ? and type = 'idle'",
            session_id,
        )
        [(after, switches)] = self._rows(
            "select count(*), coalesce(sum(type in ('model-switched', 'agent-switched')), 0)"
            " from session_message where session_id = ? and seq > ?",
            session_id,
            -1 if last is None else last,
        )
        return idles, after, switches

    def version(self, session_id: str) -> str:
        [message] = self._rows(
            "select count(*), max(time_updated) from session_message where session_id = ?",
            session_id,
        )
        [part] = self._rows(
            "select count(*), max(time_updated) from session_part where session_id = ?",
            session_id,
        )
        own = self._rows("select time_updated, title from session_v2 where id = ?", session_id)
        return hashlib.sha256(json.dumps([message, part, own]).encode()).hexdigest()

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

    def newest_todos(self, session_id: str) -> tuple[list[tuple[Any, Any]], int] | None:
        """The list of the newest `todowrite` call that has one, and the call's `time_updated`."""
        rows = self._rows(
            "select p.data, p.time_updated from session_part p"
            " join session_message m on m.id = p.message_id"
            " where p.session_id = ? and m.session_id = ? and p.type = 'tool'"
            " and json_extract(p.data, '$.name') = 'todowrite'"
            " order by m.seq desc, p.ordinal desc",
            session_id,
            session_id,
        )
        for data, updated in rows:
            state = _json(data).get("state") or {}
            found = (state.get("input") or {}).get("todos")
            if state.get("status") != "error" and isinstance(found, list):
                return [
                    (t.get("content"), t.get("status")) for t in found if isinstance(t, dict)
                ], updated
        return None

    def skill_calls(self, session_id: str) -> list[tuple[int, str, int]]:
        """Each finished call of the `skill` tool: `(message seq, skill id, started ms)`."""
        rows = self._rows(
            "select m.seq, p.data, p.time_created from session_part p"
            " join session_message m on m.id = p.message_id"
            " where p.session_id = ? and m.session_id = ? and p.type = 'tool'"
            " and json_extract(p.data, '$.name') = 'skill' order by m.seq, p.ordinal",
            session_id,
            session_id,
        )
        calls = []
        for seq, data, created in rows:
            state = _json(data).get("state") or {}
            skill = (state.get("input") or {}).get("id")
            if state.get("status") != "error" and isinstance(skill, str) and skill:
                calls.append((seq, skill, created))
        return calls

    def person_skills(self, session_id: str) -> list[tuple[int, str, int]]:
        """Each skill a person picked: `(message seq, skill id, time ms)`, from a `user`
        message's `skills` and from a `skill` message."""
        rows = self._rows(
            "select seq, type, data, time_created from session_message"
            " where session_id = ? and (type = 'skill' or (type = 'user'"
            " and json_type(data, '$.skills') = 'array')) order by seq",
            session_id,
        )
        picks = []
        for seq, kind, data, created in rows:
            data = _json(data)
            if kind == "skill":
                names = [data.get("skill")]
            else:
                found = data.get("skills")
                names = (
                    [e.get("id") for e in found if isinstance(e, dict)]
                    if isinstance(found, list)
                    else []
                )
            picks += [(seq, n, created) for n in names if isinstance(n, str) and n]
        return picks

    def turn_ends(self, session_id: str) -> list[int]:
        """The `seq` of each `idle` message: a turn ends at each one."""
        rows = self._rows(
            "select seq from session_message where session_id = ? and type = 'idle' order by seq",
            session_id,
        )
        return [seq for (seq,) in rows]

    def model_record(self, session_id: str) -> dict[str, Any] | None:
        """The model the session runs now: the newest `assistant` or `model-switched` message
        that names one, else the `session_v2.model` column. Each names the whole model, with its
        `variant`, so one record is enough."""
        rows = self._rows(
            "select data from session_message where session_id = ?"
            " and type in ('assistant', 'model-switched')"
            " and json_extract(data, '$.model.id') is not null order by seq desc limit 1",
            session_id,
        )
        if rows:
            return _json(rows[0][0])
        if not self._rows("select 1 from pragma_table_info('session_v2') where name = 'model'"):
            return None
        column = self._rows("select model from session_v2 where id = ?", session_id)
        if not column or column[0][0] is None:
            return None
        return {"model": _json(column[0][0])}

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
    digest = store.version(session_id)
    key = Cursor(
        offset=0, inode=st.st_ino, size=st.st_size, head_hash=STORE_KEY + digest, snapshot=True
    )
    row = store.session(session_id)
    return key, row.activity_ms / 1000 if row else 0.0


def next_turn_offset(store: Store, session_id: str) -> int:
    """Where the scan puts the next prompt: after switches alone, the prompt is that turn's
    next message."""
    idles, after, switches = store.turn_tail(session_id)
    if after == switches:
        return offset_of(idles, after, 0)
    return (idles + 2) << TURN_SHIFT
