from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any

from hage.agent_api import (
    AgentAdapter,
    AskSurface,
    Capabilities,
    Check,
    Cursor,
    Discovered,
    Feature,
    Fix,
    Found,
    Gate,
    OperationUnavailable,
    Origin,
    PaneStart,
    ProcessHandle,
    ReadResult,
    UnsupportedOperation,
    binary,
    needs,
    read_only,
)
from hage.agent_api import hook as hook_check

from . import hook as opencode_hook
from .processes import NAMES, STORE_FILES, OpencodeSignature, invocation
from .store import (
    SESSION_LIMIT,
    STORE_KEY,
    TESTED_MARKER,
    TURN_SPAN,
    Store,
    StoreFormatError,
    member_path,
    next_turn_offset,
    session_updates,
    snapshot,
    split_member,
    store_path,
    turn_of,
)
from .transcripts import (
    LABEL_CHARS,
    RECORD_UPDATES,
    opencode_records,
    store_record,
)

log = logging.getLogger(__name__)

TAIL_TURNS = 2

OPENCODE = binary(
    "opencode",
    Fix(
        "install opencode",
        ("curl -fsSL https://opencode.ai/install | bash",),
        override="HAGE_OPENCODE",
    ),
)
READ = Feature(
    "opencode-read",
    "See OpenCode sessions",
    "optional",
    "opencode",
    "hage cannot see the sessions OpenCode keeps in its store",
    (needs("opencode-db"),),
)
STORE_FEATURE = Feature(
    "opencode-store",
    "Read OpenCode sessions from a store format hage knows",
    "optional",
    "opencode",
    "a session of a store hage does not read shows no turns, or turns that are wrong",
    (needs("opencode-store"),),
)
PLUGIN = Feature(
    "opencode-plugin",
    "See OpenCode sessions hage did not start live, answer their asks and give them standing text",
    "optional",
    "opencode",
    "an OpenCode session started outside hage is seen live only from the process table, its asks"
    " stay at OpenCode's own dialog, and it gets no standing text",
    (needs("opencode-plugin"),),
)
VERSION = Feature(
    "opencode-version",
    "Check the installed OpenCode against the version hage was tested with",
    "optional",
    "opencode",
    "hage does not know which OpenCode is installed, so it cannot compare it with the tested one",
    (needs("opencode"),),
)


class OpencodeAdapter(AgentAdapter):
    agent_type = "opencode"
    records_reader = staticmethod(opencode_records)
    send_during_turn = "queue"
    session_env = "OPENCODE_SESSION_ID"
    standing_route = None
    herdr_join_field = None
    modes = ()
    static_capabilities = Capabilities()
    ask_surfaces = (
        AskSurface(
            "H",
            "foreign",
            "the plugin's `permission.replied` (OpenCode's own dialog answered first) or the end of"
            " the tool call, by request id; its held connection drops when the server exits",
            when="the hage plugin installed",
        ),
        AskSurface(
            "N",
            "foreign",
            "none: without the plugin hage never asks for OpenCode and does not drive its"
            " sessions yet (#1013)",
            when="the hage plugin not installed",
        ),
    )
    hook = opencode_hook.OpencodeHook()
    glyph, brand, icon = "▣", "#131010", "icon.svg"

    def __init__(self, store: str | None = None) -> None:
        self._store = store
        self._titles: dict[str, str | None] = {}
        self._warned: set[str] = set()

    @property
    def store(self) -> str | None:
        return self._store or store_path()

    @property
    def process_signature(self) -> OpencodeSignature:
        return OpencodeSignature(names=NAMES, live_files=(STORE_FILES,), store=self.store)

    def session_capabilities(self, origin: Origin) -> Capabilities:
        return read_only(self.static_capabilities)

    def gate(self, mode: str | None) -> Gate:
        return Gate(
            coverage="unobserved",
            note="hage does not drive OpenCode sessions yet; its own permissions decide",
        )

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        # Not measured whether a session with no message resumes; resume is not built (#1013).
        return True

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """Without `--standalone`, `-s` opens the session in the shared background service."""
        return ["opencode", "-s", row["agentSessionId"]]

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Any = None,
    ) -> PaneStart | None:
        return None

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        return None

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return next(iter(self.recognize_processes(handle)), None)

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        """The store names no writer, so a server that holds it writes every busy top-level
        session in it."""
        found = invocation(handle.argv)
        if found is None:
            return []
        signature = self.process_signature
        path = signature.store
        if path is None or not os.path.isfile(path):
            return []
        server = found.kind == "server" and signature.holds_store(handle)
        client = found.session is not None
        if not (server or client):
            return []
        try:
            with Store(path) as store:
                if server:
                    rows = store.busy_sessions()
                else:
                    row = store.top_level_session(found.session)
                    rows = [row] if row else []
        except StoreFormatError as exc:
            self._warn(path, exc)
            return []
        terminal = "none" if server else "view"
        return [
            Discovered(
                r.id,
                member_path(path, r.id),
                r.directory,
                r.activity_ms / 1000,
                handle.pid,
                terminal,
            )
            for r in rows
        ]

    async def create_session(self, **kwargs: object) -> Any:
        raise UnsupportedOperation("hage only reads OpenCode sessions")

    async def resume_session(self, **kwargs: object) -> Any:
        raise UnsupportedOperation("hage only reads OpenCode sessions")

    async def fork_session(self, **kwargs: object) -> Any:
        raise UnsupportedOperation("hage only reads OpenCode sessions")

    def read_path_for(self, agent_session_id: str) -> str | None:
        store = self.store
        return member_path(store, agent_session_id) if store and os.path.isfile(store) else None

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        return self._listed(None if since is None else int(since * 1000), SESSION_LIMIT)

    def inventory_sessions(self) -> Iterable[Discovered]:
        return self._listed(None, None)

    def _listed(self, since_ms: int | None, limit: int | None) -> list[Discovered]:
        path = self.store
        if path is None or not os.path.isfile(path):
            return []
        try:
            with Store(path) as store:
                rows = store.sessions(since_ms, limit)
                every = rows if since_ms is None and limit is None else store.sessions(None, limit)
        except StoreFormatError as exc:
            self._warn(path, exc)
            return []
        self._titles = {row.id: row.title for row in every}
        return [Discovered(r.id, None, r.directory, r.activity_ms / 1000) for r in rows]

    def inventory_label(self, found: Discovered) -> dict[str, str | None]:
        title = _excerpt(self._titles.get(found.agent_session_id))
        if title or not (path := self.store):
            return {"agentTitle": title, "firstPrompt": None}
        try:
            with Store(path) as store:
                prompt = store.first_prompt(found.agent_session_id)
        except StoreFormatError as exc:
            self._warn(path, exc)
            prompt = None
        return {"agentTitle": None, "firstPrompt": _excerpt(prompt)}

    def reported_title(self, agent_session_id: str) -> str | None:
        # Called on the daemon's loop: the cache `_listed` fills, never a store open.
        return self._titles.get(agent_session_id)

    def read_session(
        self, path: str, cursor: Cursor | None, budget: int | None = None
    ) -> ReadResult:
        return self._on_session(path, lambda s, sid, db: self._read(s, sid, db, cursor, budget))

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        return self._on_session(path, lambda s, sid, db: self._tail(s, sid, db, budget))

    def read_records(
        self, path: str, upto: int | None = None, depth: int = 0
    ) -> list[dict[str, Any]]:
        updates = self._on_session(path, lambda s, sid, db: session_updates(s, sid))
        return [store_record(u) for u in updates if u.get("sessionUpdate") in RECORD_UPDATES]

    def _on_session(self, path: str, read: Callable[[Store, str, str], Any]) -> Any:
        db, session_id = split_member(path)
        try:
            with Store(db) as store:
                return read(store, session_id, db)
        except StoreFormatError as exc:
            self._warn(db, exc)
            raise OperationUnavailable(
                f"opencode session {session_id}: its store cannot be read ({exc})"
            ) from exc

    def _read(
        self, store: Store, session_id: str, db: str, cursor: Cursor | None, budget: int | None
    ) -> ReadResult:
        """OpenCode rewrites a tool part in place when its call ends, so the open turn is read
        again."""
        key, activity = snapshot(store, session_id, db)
        if cursor is not None and cursor.head_hash == key.head_hash and not cursor.more:
            return ReadResult(updates=[], cursor=cursor, read_at=time.time(), activity_at=activity)
        mark, seen = (cursor.mark, cursor.seen) if cursor else (0, {})
        every = session_updates(store, session_id, max(turn_of(mark), 0))
        news = [u for u in every if _is_new(u, mark, seen)]
        taken, size = [], 0
        for u in news:
            if budget is not None:
                if taken and size >= budget:
                    break
                size += len(json.dumps(u))
            taken.append(u)
        truncated = len(taken) < len(news)
        pending = {_key(u) for u in news[len(taken) :]}
        next_mark = mark if truncated else _turn_base(every, mark)
        resume = replace(
            key,
            mark=next_mark,
            seen={
                _key(u): _digest(u)
                for u in every
                if _offset(u) >= next_mark or _is_title(u)
                if _key(u) not in pending
            },
            more=truncated,
        )
        return ReadResult(
            updates=taken,
            cursor=resume,
            read_at=time.time(),
            activity_at=activity,
            reset=cursor is not None and not cursor.head_hash.startswith(STORE_KEY),
            truncated=truncated,
        )

    def _tail(self, store: Store, session_id: str, db: str, budget: int | None) -> ReadResult:
        key, activity = snapshot(store, session_id, db)
        last = max(store.turn_count(session_id) - TAIL_TURNS, 0)
        updates = session_updates(store, session_id, last)
        if budget is not None:
            kept, size = [], 0
            for u in reversed(updates):
                size += len(json.dumps(u))
                if kept and size > budget:
                    break
                kept.append(u)
            updates = kept[::-1]
        return ReadResult(
            updates=updates,
            cursor=replace(key, more=True),
            read_at=time.time(),
            activity_at=activity,
        )

    def latest_compaction(self, path: str) -> Cursor | None:
        def latest(store: Store, session_id: str, db: str) -> Cursor | None:
            found = store.newest_compaction(session_id)
            if found is None:
                return None
            updates = session_updates(store, session_id, found[1])
            offset = next(
                (_offset(u) for u in reversed(updates) if u.get("sessionUpdate") == "compaction"),
                None,
            )
            return None if offset is None else Cursor(offset=offset)

        return self._quietly(path, latest)

    def journal_position(self, path: str) -> int | None:
        return self._quietly(path, lambda s, sid, db: next_turn_offset(s, sid))

    def _quietly(self, path: str, read: Callable[[Store, str, str], Any]) -> Any:
        db, session_id = split_member(path)
        try:
            with Store(db) as store:
                return read(store, session_id, db)
        except StoreFormatError as exc:
            self._warn(db, exc)
            return None

    def journal_turn_end(self, start: int) -> int:
        return start + TURN_SPAN

    def journal_legacy(self, size: int) -> bool:
        return size % TURN_SPAN != 0

    def _warn(self, store: str, exc: Exception) -> None:
        if store not in self._warned:
            self._warned.add(store)
            log.warning("opencode store %s: not read (%s)", store, exc)

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        unused = Fix("nothing to do if you do not use opencode")
        checks = (
            OPENCODE,
            Check("opencode-db", "file", unused, self._db_found),
            Check(
                "opencode-store",
                "file",
                Fix(
                    "hage shows no turn of a session until a hage that reads this store is installed"
                ),
                self._store_found,
            ),
            hook_check("opencode-plugin", "opencode", self.hook.state),
        )
        return checks, (READ, STORE_FEATURE, PLUGIN, VERSION)

    def _db_found(self, _: Any) -> Found:
        looked_for = "OpenCode's opencode.db"
        path = self.store
        if path is None:
            return Found(
                "missing",
                looked_for,
                reason="OPENCODE_DB is :memory:, which no other process reads",
            )
        if not os.path.isfile(path):
            return Found("missing", looked_for)
        return Found("ok", looked_for, path)

    def _store_found(self, _: Any) -> Found:
        looked_for = "the tables hage reads and the newest migration of opencode.db"
        path = self.store
        if path is None or not os.path.isfile(path):
            return Found("ok", looked_for, "none yet")
        try:
            with Store(path) as store:
                marker = store.marker()
        except StoreFormatError as exc:
            return Found(
                "broken",
                looked_for,
                path,
                reason=f"its format is not one hage reads ({exc}); hage shows no turn of it",
            )
        if marker is not None and marker > TESTED_MARKER:
            return Found(
                "unknown",
                looked_for,
                marker,
                reason=(
                    f"warn: its newest migration is newer than {TESTED_MARKER}, the one hage was"
                    " tested with; hage reads on"
                ),
            )
        return Found("ok", looked_for, f"readable, newest migration {marker}")


def _excerpt(text: str | None) -> str | None:
    if not text or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= LABEL_CHARS else text[: LABEL_CHARS - 1] + "…"


def _offset(update: dict[str, Any]) -> int:
    return update["_meta"]["offset"]


def _is_title(update: dict[str, Any]) -> bool:
    return update.get("sessionUpdate") == "session_info_update"


def _key(update: dict[str, Any]) -> str:
    return "title" if _is_title(update) else str(_offset(update))


def _digest(update: dict[str, Any]) -> str:
    meta = {k: v for k, v in (update.get("_meta") or {}).items() if k != "offset"}
    body = json.dumps({**update, "_meta": meta}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:24]


def _is_new(update: dict[str, Any], mark: int, seen: dict[str, str]) -> bool:
    if _is_title(update):
        return seen.get("title") != _digest(update)
    return _offset(update) >= mark and seen.get(str(_offset(update))) != _digest(update)


def _turn_base(updates: list[dict[str, Any]], mark: int) -> int:
    last = max((_offset(u) for u in updates if not _is_title(u)), default=mark)
    return max(last - last % TURN_SPAN, mark)
