"""cursor-agent's full chat, read from `chats/<md5(cwd)>/<chat-id>/store.db` (#787).

The store is a SQLite blob store (`blobs(id, data)`, `meta(key, value)`). The root blob
(`meta` key `0`, `latestRootBlobId`) is a protobuf `agent.v1.ConversationStateStructure`. A
reference to another blob is the 32 raw bytes of its SHA-256; the blob's id is that hash in
hex. The field numbers are the bundled descriptors of cursor-agent 2026.11.22-e9042b2
(`docs/research/cursor-column.md` §3, §6, §8). Undocumented: the guard below raises
`StoreFormatError` on anything this reader does not know, and the adapter then reads the
transcript instead.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import logging
import os
import sqlite3
from typing import Any

from hage.agent_api import (
    Cursor,
    compaction_update,
    effect_of,
    raw_output_of,
    said_update,
    text_update,
    turn_end_update,
)

from .transcripts import EFFECTS_BY_TOOL, QUERY, cursor_updates, user_query

log = logging.getLogger(__name__)
STORE = "store.db"
# Tested on cursor-agent 2026.12.04 and 2026.12.15 (2026-12-19): meta.json and store markers.
SCHEMA_VERSION = 1
USER_VERSION = 1
# The state key of a store cursor: a snapshot of the store, not a byte offset.
STORE_KEY = "store:"
# The offsets of one turn: turn k's updates start at (k + 1) * TURN_SPAN, before turn k + 1.
TURN_SPAN = 1 << 20
ROOT_TODOS = 3
ROOT_SUMMARY = 6
ROOT_TURNS = 8
ROOT_ARCHIVES = 13
ROOT_SUBAGENTS = 16
TURN_AGENT = 1
TURN_USER = 1
TURN_STEPS = 2
USER_TEXT, USER_MODE, USER_SIMULATED, USER_STARTED = 1, 4, 5, 25
MODE_TYPED = 1
STEP_ASSISTANT, STEP_TOOL, STEP_THINKING = 1, 2, 3
TOOL_SHELL, TOOL_READ, TOOL_TASK = 1, 8, 19
ASSISTANT_TEXT, ASSISTANT_STARTED = 1, 2
TOOL_CUSTOM = 2
TOOL_ID, TOOL_STARTED, TOOL_DONE = 57, 59, 60
# The typed calls of `ToolCall`, by field number (the oneof of cursor-agent's descriptor).
TOOL_NAMES = {
    1: "Shell",
    3: "Delete",
    4: "Glob",
    5: "Grep",
    8: "Read",
    9: "UpdateTodos",
    10: "ReadTodos",
    12: "Edit",
    13: "Ls",
    14: "ReadLints",
    15: "Mcp",
    16: "SemSearch",
    18: "WebSearch",
    19: "Task",
    23: "AskQuestion",
    24: "Fetch",
    31: "WriteShellStdin",
    37: "WebFetch",
    42: "AwaitShell",
    44: "GetMcpTools",
}
SUCCESS = 1


class StoreFormatError(Exception):
    """The store holds something this reader does not know, or is not readable."""


def _varint(data: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if i >= len(data) or shift > 63:
            raise StoreFormatError("a varint runs past its message")
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, i


class Message:
    """One protobuf message, parsed strictly: a field past its end is a format error."""

    def __init__(self, data: bytes) -> None:
        self._fields: dict[int, list[tuple[int, Any]]] = {}
        i = 0
        while i < len(data):
            key, i = _varint(data, i)
            number, wire = key >> 3, key & 7
            if number == 0:
                raise StoreFormatError("a field number of 0")
            if wire == 0:
                value, i = _varint(data, i)
            elif wire == 2:
                size, i = _varint(data, i)
                if i + size > len(data):
                    raise StoreFormatError("a field runs past its message")
                value, i = data[i : i + size], i + size
            elif wire in (1, 5):
                size = 8 if wire == 1 else 4
                if i + size > len(data):
                    raise StoreFormatError("a fixed field runs past its message")
                value, i = data[i : i + size], i + size
            else:
                raise StoreFormatError(f"wire type {wire}")
            self._fields.setdefault(number, []).append((wire, value))

    def has(self, number: int) -> bool:
        return number in self._fields

    def numbers(self) -> list[int]:
        return list(self._fields)

    def _first(self, number: int, wire: int) -> Any | None:
        for found, value in self._fields.get(number, []):
            if found == wire:
                return value
        return None

    def varint(self, number: int) -> int | None:
        return self._first(number, 0)

    def message(self, number: int) -> Message | None:
        value = self._first(number, 2)
        return None if value is None else Message(value)

    def messages(self, number: int) -> list[Message]:
        return [Message(value) for wire, value in self._fields.get(number, []) if wire == 2]

    def text(self, number: int) -> str | None:
        value = self._first(number, 2)
        if value is None:
            return None
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StoreFormatError(f"field {number} is not text") from exc

    def refs(self, number: int) -> list[str]:
        return [_ref(value) for wire, value in self._fields.get(number, []) if wire == 2]

    def ref(self, number: int) -> str | None:
        value = self._first(number, 2)
        return None if value is None else _ref(value)

    def texts(self) -> str:
        """Every text field, joined: what a result holds when its layout is not known."""
        parts = []
        for wire, value in (pair for pairs in self._fields.values() for pair in pairs):
            if wire == 2:
                with contextlib.suppress(UnicodeDecodeError):
                    parts.append(value.decode("utf-8"))
        return "\n".join(part for part in parts if part)


def _ref(value: bytes) -> str:
    if len(value) != 32:
        raise StoreFormatError("a blob reference is not 32 bytes")
    return value.hex()


class Store:
    """The store, opened read-only. A live chat keeps its WAL, so it is read in place."""

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise StoreFormatError(f"cannot open it: {exc}") from exc

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self._db.close()

    def user_version(self) -> int:
        return self._db.execute("PRAGMA user_version").fetchone()[0]

    def meta(self) -> dict[str, Any]:
        try:
            row = self._db.execute("select value from meta where key = '0'").fetchone()
        except sqlite3.Error as exc:
            raise StoreFormatError(f"no meta row: {exc}") from exc
        if row is None:
            raise StoreFormatError("no meta row")
        try:
            meta = json.loads(bytes.fromhex(row[0]))
        except (ValueError, TypeError) as exc:
            raise StoreFormatError("the meta row is not hex JSON") from exc
        if not isinstance(meta, dict):
            raise StoreFormatError("the meta row is not an object")
        return meta

    def blob(self, ref: str) -> bytes:
        try:
            row = self._db.execute("select data from blobs where id = ?", (ref,)).fetchone()
        except sqlite3.Error as exc:
            raise StoreFormatError(f"cannot read a blob: {exc}") from exc
        if row is None or not isinstance(row[0], bytes):
            raise StoreFormatError(f"blob {ref[:12]} is missing or not bytes")
        if hashlib.sha256(row[0]).hexdigest() != ref:
            raise StoreFormatError(f"blob {ref[:12]} is not its SHA-256")
        return row[0]

    def message(self, ref: str) -> Message:
        return Message(self.blob(ref))

    def root(self) -> Message:
        ref = self.meta().get("latestRootBlobId")
        if not isinstance(ref, str):
            raise StoreFormatError("no latestRootBlobId")
        return self.message(ref)


def chat_updates(
    path: str, chat_id: str, end: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """The whole chat as normalized updates. `end` is the transcript's `turn_ended` record: the
    store has none, so it ends the last turn (#807). Raises `StoreFormatError` for any surprise."""
    with Store(path) as store:
        meta = store.meta()
        if meta.get("agentId") != chat_id:
            raise StoreFormatError("agentId is not the folder's chat id")
        root = store.root()
        agents = turns(store, root)
        summary = _compaction(store, root, agents)
        updates: list[dict[str, Any]] = []
        for index, agent in enumerate(agents):
            last = index == len(agents) - 1
            own = _turn(store, agent, last=last)
            if summary is not None and summary[0] == index:
                own += _summarized(summary[1], updates + own)
            if last and end is not None:
                own += _stamped(cursor_updates(end), _last_ms(updates + own))
            updates += _placed(own, index)
        if summary is not None and not agents:
            updates += _placed(_summarized(summary[1], updates), -1)
        return updates


def next_turn_offset(path: str, chat_id: str) -> int:
    """The offset the next turn's updates start at: past every update the store holds now.
    A journal's turn starts stand at it (#868). Raises `StoreFormatError` for any surprise."""
    with Store(path) as store:
        if store.meta().get("agentId") != chat_id:
            raise StoreFormatError("agentId is not the folder's chat id")
        return (len(turns(store, store.root())) + 1) * TURN_SPAN


def _placed(updates: list[dict[str, Any]], turn: int) -> list[dict[str, Any]]:
    """Each update's offset: its turn's base plus its place. A base does not move as turns grow."""
    if len(updates) > TURN_SPAN:
        raise StoreFormatError("a turn holds more updates than its offsets")
    base = (turn + 1) * TURN_SPAN
    return [
        {**u, "_meta": {**(u.get("_meta") or {}), "offset": base + place}}
        for place, u in enumerate(updates)
    ]


def turns(store: Store, root: Message) -> list[Message]:
    """Each agent turn in order. A `!` shell turn has no agent part; no agent reads it."""
    found = []
    for ref in root.refs(ROOT_TURNS):
        agent = store.message(ref).message(TURN_AGENT)
        if agent is not None:
            found.append(agent)
    return found


def calls_of(store: Store, agent: Message) -> list[Message]:
    """The tool calls of a turn, in step order."""
    calls = []
    for ref in agent.refs(TURN_STEPS):
        call = store.message(ref).message(STEP_TOOL)
        if call is not None:
            calls.append(call)
    return calls


def user_text(store: Store, agent: Message) -> str:
    ref = agent.ref(TURN_USER)
    if ref is None:
        raise StoreFormatError("a turn has no user message")
    text = store.message(ref).text(USER_TEXT)
    if text is None:
        raise StoreFormatError("a user message has no text")
    return text


def ms_to_s(ms: int | None) -> float | None:
    return ms / 1000 if ms else None


def _compaction(store: Store, root: Message, agents: list[Message]) -> tuple[int, str] | None:
    """The root's summary, and the turn it follows: the last turn whose query the summary
    archives, matched in order. A summary that archives no known query follows the last turn."""
    ref = root.ref(ROOT_SUMMARY)
    if ref is None:
        return None
    summary = store.message(ref).text(1)
    if summary is None:
        raise StoreFormatError("the summary has no text")
    archive = root.ref(ROOT_ARCHIVES)
    archived = []
    if archive is not None:
        for message_ref in store.message(archive).refs(1):
            query = _archived_query(store.blob(message_ref))
            if query is not None:
                archived.append(query)
    queries = [user_query(user_text(store, agent)) for agent in agents]
    at, last = 0, None
    for query in archived:
        for index in range(at, len(queries)):
            if queries[index] == query:
                last, at = index, index + 1
                break
    return (len(agents) - 1 if last is None else last), summary


def _archived_query(body: bytes) -> str | None:
    """The `<user_query>` of an archived user message: a model message, as JSON."""
    try:
        message = json.loads(body)
    except ValueError as exc:
        raise StoreFormatError("an archived message is not JSON") from exc
    if not isinstance(message, dict) or message.get("role") != "user":
        return None
    content = message.get("content")
    for part in content if isinstance(content, list) else [content]:
        if isinstance(part, dict) and part.get("type") == "text":
            body_text = part.get("text") or ""
            if QUERY.search(body_text):
                return user_query(body_text)
    return None


def _summarized(summary: str, updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _stamped([compaction_update(summary)], _last_ms(updates))


def _last_ms(updates: list[dict[str, Any]]) -> int | None:
    stamps = [
        u["_meta"]["timestamp"]
        for u in updates
        if isinstance((u.get("_meta") or {}).get("timestamp"), int | float)
    ]
    return round(stamps[-1] * 1000) if stamps else None


def _turn(store: Store, agent: Message, *, last: bool) -> list[dict[str, Any]]:
    user_ref = agent.ref(TURN_USER)
    if user_ref is None:
        raise StoreFormatError("a turn has no user message")
    user = store.message(user_ref)
    text = user.text(USER_TEXT)
    if text is None:
        raise StoreFormatError("a user message has no text")
    started = user.varint(USER_STARTED)
    updates = _stamped([said_update(user_query(text), _provenance(user))], started)
    latest = started
    for step_ref in agent.refs(TURN_STEPS):
        step = store.message(step_ref)
        kinds = [n for n in (STEP_ASSISTANT, STEP_TOOL, STEP_THINKING) if step.has(n)]
        if len(kinds) != 1:
            raise StoreFormatError("a step is none of, or several of, the known kinds")
        if kinds[0] == STEP_ASSISTANT:
            said = step.message(STEP_ASSISTANT)
            body = said.text(ASSISTANT_TEXT) if said else None
            if body:
                at = said.varint(ASSISTANT_STARTED)
                updates += _stamped([text_update("agent_message_chunk", body)], at)
                latest = at or latest
        elif kinds[0] == STEP_TOOL:
            calls, at = _tool_updates(step.message(STEP_TOOL))
            updates += _stamped(calls, at)
            latest = at or latest
    if not last:
        updates += _stamped([turn_end_update("inferred")], latest)
    return updates


def _provenance(user: Message) -> str:
    if user.varint(USER_SIMULATED) == 1:
        return "injected"
    if user.varint(USER_MODE) == MODE_TYPED:
        return "human"
    return "unknown"


def _tool_updates(call: Message | None) -> tuple[list[dict[str, Any]], int | None]:
    if call is None:
        raise StoreFormatError("a tool step has no call")
    call_id = call.text(TOOL_ID)
    if not call_id:
        raise StoreFormatError("a tool call has no tool_call_id")
    started, done = call.varint(TOOL_STARTED), call.varint(TOOL_DONE)
    typed = [n for n in call.numbers() if n not in (TOOL_ID, TOOL_STARTED, TOOL_DONE)]
    if len(typed) != 1:
        raise StoreFormatError("a tool call holds no single typed call")
    number = typed[0]
    running = False
    if number == TOOL_CUSTOM:
        custom = call.message(number) or Message(b"")
        name = custom.text(1) or "Custom"
        args = _json_object(custom.text(2))
        ok, output = True, ""
    else:
        name = TOOL_NAMES.get(number, f"Tool{number}")
        body = call.message(number) or Message(b"")
        args = _args(name, body.message(1))
        result = body.message(2)
        variant = None
        running = result is None or not result.numbers()
        if not running:
            variant_number = result.numbers()[0]
            variant = result.message(variant_number) or Message(b"")
            ok = variant_number == SUCCESS
        else:
            ok = False
        output = _output(name, variant) if variant is not None else ""
    status = "in_progress" if running else "completed" if ok else "failed"
    start = {
        "sessionUpdate": "tool_call",
        "toolCallId": call_id,
        "title": name,
        "status": "in_progress",
        "rawInput": args,
        **effect_of(EFFECTS_BY_TOOL, name, args),
    }
    end = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": status,
        **raw_output_of(output),
    }
    return [start, end], done or started


def _args(name: str, args: Message | None) -> dict[str, Any]:
    if args is None:
        return {}
    keys = {
        "Shell": {"command": 1, "working_directory": 2, "description": 15},
        "Read": {"path": 1},
        "Edit": {"path": 1},
        "Delete": {"path": 1},
        "Grep": {"pattern": 1, "path": 2, "glob": 3},
    }.get(name, {})
    return {key: value for key, number in keys.items() if (value := args.text(number))}


def _output(name: str, variant: Message) -> str:
    fields = {
        "Shell": (5, 6),
        "Read": (2,),
        "Edit": (5, 8),
    }.get(name)
    if fields is None:
        return variant.texts()
    return "\n".join(part for part in (variant.text(n) for n in fields) if part)


def _json_object(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return {"params": text}
    return value if isinstance(value, dict) else {"params": value}


def _stamped(updates: list[dict[str, Any]], ms: int | None) -> list[dict[str, Any]]:
    """The store's epoch milliseconds, as the epoch seconds of `_meta.timestamp`."""
    if not ms:
        return updates
    return [{**u, "_meta": {**(u.get("_meta") or {}), "timestamp": ms / 1000}} for u in updates]


def store_path(chats: str, chat_id: str) -> str | None:
    """The newest store of a chat id under the chats root (a copy in another folder has the
    same id: the newest `meta.json` wins, #787 fact 5)."""
    found = glob.glob(os.path.join(glob.escape(chats), "*", glob.escape(chat_id), STORE))
    return max(found, key=mtime, default=None)


def chat_meta(chats: str, chat_id: str) -> dict[str, Any] | None:
    """The `meta.json` of a chat id with the newest `updatedAtMs`, else None. A `schemaVersion`
    other than SCHEMA_VERSION is logged once; the meta is returned all the same."""
    best: dict[str, Any] | None = None
    for path in glob.glob(os.path.join(glob.escape(chats), "*", glob.escape(chat_id), "meta.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except OSError, ValueError:
            continue
        if isinstance(meta, dict) and (best is None or _updated(meta) > _updated(best)):
            best = meta
    if best is not None and best.get("schemaVersion") != SCHEMA_VERSION:
        _warn_schema(chat_id, schema_version(best))
    return best


_warned: set[str] = set()


def _warn_schema(chat_id: str, found: object) -> None:
    if chat_id not in _warned:
        _warned.add(chat_id)
        log.warning(
            "cursor chat %s meta.json schemaVersion %r, tested %d", chat_id, found, SCHEMA_VERSION
        )


def chat_cwd(chats: str, chat_id: str) -> str | None:
    """The folder a chat was made in (its `meta.json` `cwd`), else None."""
    meta = chat_meta(chats, chat_id)
    cwd = meta.get("cwd") if meta else None
    return cwd if isinstance(cwd, str) else None


def schema_version(meta: dict[str, Any]) -> int | None:
    value = meta.get("schemaVersion")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _updated(meta: dict[str, Any]) -> float:
    value = meta.get("updatedAtMs")
    return float(value) if isinstance(value, int | float) else 0.0


def mtime(path: str) -> float:
    """The file's modification time, or 0.0 when it cannot be read."""
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def store_cursor(path: str, transcript: str | None = None) -> Cursor:
    """A snapshot key of the store, its WAL and the transcript: any write to one changes it."""
    parts = []
    for name in (path, path + "-wal", *([transcript] if transcript else [])):
        try:
            st = os.stat(name)
        except OSError:
            parts.append("-")
            continue
        parts.append(f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}")
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    st = os.stat(path)
    return Cursor(
        offset=0,
        inode=st.st_ino,
        size=st.st_size,
        head_hash=STORE_KEY + digest,
        snapshot=True,
    )
