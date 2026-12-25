"""Turns found in the normalized stream, with no model (#124; the rules are #93's).

A **Turn** starts at a message that starts one (human, skill, scheduled, unknown) and ends
at the agent's `turn_end`, or when the next such message arrives, or when the session
stops. Steering and follow-ups join the latest turn, reopening it if it had closed.

The scan is incremental: `state()` is what a later `TurnScan` resumes from, so a live
session is read once, a slice per sweep. `changed` holds every turn row the slice
touched, keyed by its start offset.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from .adapters.base import AgentAdapter, Cursor
from .adapters.transcripts import head_hash, head_window
from .extension_api import store_file
from .store import Store

log = logging.getLogger(__name__)

STARTS = {"human": "human", "skill": "skill", "scheduled": "scheduled", "unknown": "unknown"}
AGENT_WORK = ("agent_message_chunk", "agent_thought_chunk", "tool_call", "tool_call_update")
# Ends a later record can prove wrong: agent work after them reopens the turn.
SOFT_ENDS = ("inferred", "session stopped")
STEERS_KEPT = 16
READ_BUDGET = 8 * 1024 * 1024
# What `turn.ended` keeps of the turn's final agent message.
FINAL_TEXT_KEPT = 8000
# A turn row's end reason, as `turn.ended`'s `ended`; any other reason is "unknown".
ENDED = {"completed": "completed", "interrupted": "interrupted", "error": "error"}
# An ACP stop reason, as `turn.ended`'s `ended`.
ACP_ENDED = {
    "end_turn": "completed",
    "cancelled": "interrupted",
    "refusal": "error",
    "max_tokens": "error",
    "max_turn_requests": "error",
}


def turn_id(session_id: str, start: int | str | None) -> str:
    return f"{session_id}:{start}"


def turn_state(turn: dict[str, Any]) -> str:
    """A stored turn's state for a reader: running while open, else its end reason as
    `turn.ended` gives it."""
    if turn["end_offset"] is None:
        return "running"
    return ENDED.get(turn.get("end_reason") or "", "unknown")


def public_turns(session_id: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stored turns as an extension reads them, oldest first (API level 104)."""
    return [
        {
            "id": turn_id(session_id, t["start_offset"]),
            "source": t["source"],
            "startedAt": t["started_at"],
            "endedAt": t["ended_at"],
            "state": turn_state(t),
            "recordId": t.get("record_id"),
        }
        for t in rows
    ]


def final_text(text: str, update: dict[str, Any]) -> str:
    """The turn's final agent message so far: a tool call starts a new one."""
    kind = update.get("sessionUpdate")
    if kind == "agent_message_chunk":
        said = (update.get("content") or {}).get("text") or ""
        return (text + said)[-FINAL_TEXT_KEPT:]
    if kind in ("tool_call", "tool_call_update"):
        return ""
    return text


def prior_text(prior: str, text: str, update: dict[str, Any]) -> str:
    """The agent message before the final one: a hook can make the agent work and close with one
    more line after its report."""
    if update.get("sessionUpdate") in ("tool_call", "tool_call_update") and text:
        return text
    return prior


@dataclass(frozen=True)
class PendingEnd:
    """The agent's end of a turn whose store records may still land. `key`: the awaited request
    id, None for a poll's own end. `since`: where the turn starts. `started_at` and `ended_at`:
    when it was prompted and when the agent ended it; a stamp outside them is not the turn's.
    `ended_at` is None for a transcript, whose stamps are minutes. `newer_start_of`: where a newer
    turn starts, once one has, for a record with no stamp."""

    reason: str
    stop_reason: str | None
    since: int | None
    started_at: float | None
    ended_at: float | None
    newer_start_of: Callable[[], int | None] | None = None
    key: str | None = None

    def newer(self) -> int | None:
        return self.newer_start_of() if self.newer_start_of else None

    def owns(self, start: int, stamp: float | None) -> bool:
        """Whether the turn that starts at offset `start`, stamped `stamp`, is this turn's."""
        if self.since is not None and start < self.since:
            return False
        if stamp is not None and self.ended_at is not None:
            return stamp <= self.ended_at and (self.started_at is None or stamp >= self.started_at)
        newer = self.newer()
        return newer is None or start < newer


class TurnScan:
    def __init__(
        self,
        steers_by_position: bool = False,
        state: dict[str, Any] | None = None,
        pendings: Sequence[PendingEnd] = (),
    ) -> None:
        # The agent has no steering mark: a message after a tool result, before the end,
        # is a steer.
        self.steers_by_position = steers_by_position
        state = state or {}
        self.turn: dict[str, Any] | None = state.get("turn")
        self.last: tuple[int, float | None] | None = (
            tuple(state["last"]) if state.get("last") else None
        )
        self.error: dict[str, Any] | None = state.get("error")
        self.message_id: str | None = state.get("message_id")
        self.after_result: bool = state.get("after_result", False)
        self.steers: list[str] = state.get("steers", [])
        self.text: str = state.get("text", "")
        self.prior: str = state.get("prior", "")
        # The last agent chunk's offset and the text before it: a re-sent chunk replaces it.
        self.chunk: list[Any] | None = state.get("chunk")
        # A turn ended too early by the transcript, then work came inside it (until it ends again).
        self.reopened: dict[str, Any] | None = state.get("reopened")
        self.changed: dict[int, dict[str, Any]] = {}
        # The turns whose end a later record of the same end message moved (this scan only):
        # an agent may write one record for each block, so a read between them ended the
        # turn before its text.
        self.moved_ends: set[int] = set()
        # Not saved: the pending ends this scan may apply, oldest first, and the keys it applied.
        self.pending: list[PendingEnd] = list(pendings)
        self.applied: list[str | None] = []

    def state(self) -> dict[str, Any]:
        return {
            "turn": self.turn,
            "last": list(self.last) if self.last else None,
            "error": self.error,
            "message_id": self.message_id,
            "after_result": self.after_result,
            "steers": self.steers,
            "text": self.text,
            "prior": self.prior,
            "chunk": self.chunk,
            "reopened": self.reopened,
        }

    def feed(self, updates: list[dict[str, Any]]) -> None:
        for update in updates:
            self._one(update)

    def _end_open_turn(self) -> bool:
        """Closes the open turn with the oldest pending end that owns it (`PendingEnd.owns`)."""
        if not self._open():
            return False
        start, stamp = self.turn["start_offset"], self.turn["started_at"]
        for pending in self.pending:
            if pending.owns(start, stamp):
                self.pending.remove(pending)
                self._close(*self.last, pending.reason, pending.stop_reason)
                self.applied.append(pending.key)
                return True
        return False

    def end_pending(self) -> None:
        """The scan's last record: a pending end the open turn still owns closes it there."""
        self._end_open_turn()

    def _end_before_turn_start(self) -> None:
        """A newer turn starts: a pending end that owns the open turn closes it first."""
        if self.pending:
            self._end_open_turn()

    def settle(self) -> None:
        """A turn reopened by work inside it, and not ended again, ends where it did."""
        if self.reopened and self._open():
            self._close(*self.reopened["end"], self.reopened["reason"], self.reopened["stop"])

    def stop(self) -> None:
        """The session is no longer live: its open turn ends at its last record."""
        if self._open():
            self._close_open()
            if self.turn and self.turn["end_offset"] is None:
                self._close(*self.last, "session stopped")

    # -- one update ---------------------------------------------------------

    def _one(self, u: dict[str, Any]) -> None:
        kind = u.get("sessionUpdate")
        meta = u.get("_meta") or {}
        at = (meta.get("offset"), meta.get("timestamp"))
        if at[0] is None:
            return
        self.prior = prior_text(self.prior, self.text, u)
        self._final(u, at[0])

        if kind == "user_message_chunk":
            self._said(u, at)
        elif kind == "turn_end":
            self._ended(u, at)
        elif kind == "session_exit":
            if self._open():
                self._touch(at)
                self.stop()
        elif kind in AGENT_WORK:
            self._worked(u, at)
        elif self._open():
            self._touch(at)

    def _final(self, u: dict[str, Any], offset: int) -> None:
        if u.get("sessionUpdate") != "agent_message_chunk":
            self.text = final_text(self.text, u)
            if u.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                self.chunk = None
            return
        before = self.chunk[1] if self.chunk and self.chunk[0] == offset else self.text
        self.chunk = [offset, before]
        said = (u.get("content") or {}).get("text") or ""
        self.text = (before + said)[-FINAL_TEXT_KEPT:]

    def _said(self, u: dict[str, Any], at: tuple[int, float | None]) -> None:
        provenance = u.get("provenance") or "human"
        text = ((u.get("content") or {}).get("text") or "").strip()
        if provenance in STARTS and self.turn and self._steers(text):
            provenance = "steering"
        if provenance in STARTS:
            self._end_before_turn_start()
            self._close_open()
            if self.turn and self.turn["end_offset"] is None:
                self._close(*self.last, "not closed")
            self._start(at, STARTS[provenance], text, _record_of(u))
        elif provenance == "steering":
            if self.turn is None:
                self._start(at, "human", text, _record_of(u))
            else:
                self._join(at)
            self.steers = [*self.steers, prompt_key(text)][-STEERS_KEPT:]
        elif provenance == "follow-up" and self.turn is not None:
            self._join(at)
        elif self._open():
            self._touch(at)

    def _steers(self, text: str) -> bool:
        """Is this message one that joins the turn rather than starting one?"""
        if prompt_key(text) in self.steers:
            return True
        return self.steers_by_position and self._open() and self.after_result

    def _ended(self, u: dict[str, Any], at: tuple[int, float | None]) -> None:
        reason = u.get("reason") or "completed"
        message_id = u.get("messageId")
        if self.turn is None:
            return
        if not self._open():
            if message_id and message_id == self.message_id:
                self._close(*at, self.turn["end_reason"], self.turn.get("stop_reason"))
                self.moved_ends.add(self.turn["start_offset"])
            return
        self._touch(at)
        self.after_result = False
        if reason == "error":
            # Only an error no retry follows is an end; the next turn proves it.
            self.error = {"offset": at[0], "at": at[1], "stop_reason": u.get("stopReason")}
            return
        self.error = None
        self.message_id = message_id
        self._close(*at, reason, u.get("stopReason"))

    def _worked(self, u: dict[str, Any], at: tuple[int, float | None]) -> None:
        if self.turn is None:
            return
        if not self._open():
            if self.turn["end_reason"] not in SOFT_ENDS:
                if at[0] > self.turn["end_offset"]:
                    return
                self.reopened = {
                    "end": [self.turn["end_offset"], self.turn["ended_at"]],
                    "reason": self.turn["end_reason"],
                    "stop": self.turn.get("stop_reason"),
                }
                self.moved_ends.add(self.turn["start_offset"])
            self._reopen()
        self._touch(at)
        self.error = None
        self.after_result = u.get("sessionUpdate") == "tool_call_update" and u.get("status") in (
            "completed",
            "failed",
        )

    # -- turn rows ----------------------------------------------------------

    def _open(self) -> bool:
        return self.turn is not None and self.turn["end_offset"] is None

    def _start(
        self, at: tuple[int, float | None], source: str, text: str, record_id: str | None
    ) -> None:
        self.turn = {
            "start_offset": at[0],
            "end_offset": None,
            "started_at": at[1],
            "ended_at": None,
            "end_reason": None,
            "source": source,
            "prompt_key": prompt_key(text),
            "record_id": record_id,
        }
        self.last, self.error, self.message_id = at, None, None
        self.after_result, self.steers, self.text, self.prior = False, [], "", ""
        self._emit()

    def _join(self, at: tuple[int, float | None]) -> None:
        if not self._open():
            self._reopen()
        self._touch(at)
        self.after_result = False

    def _reopen(self) -> None:
        assert self.turn is not None
        self.turn = {**self.turn, "end_offset": None, "ended_at": None, "end_reason": None}
        self.message_id = None
        self._emit()

    def _touch(self, at: tuple[int, float | None]) -> None:
        assert self.turn is not None
        self.last = at
        if self.turn["started_at"] is None and at[1] is not None:
            self.turn = {**self.turn, "started_at": at[1]}
            self._emit()

    def _close_open(self) -> None:
        """A pending error becomes the turn's end once nothing retried it."""
        if self.error and self._open():
            self._close(
                self.error["offset"], self.error["at"], "error", self.error.get("stop_reason")
            )
        self.error = None

    def _close(
        self, offset: int, at: float | None, reason: str, stop_reason: str | None = None
    ) -> None:
        assert self.turn is not None
        self.turn = {
            **self.turn,
            "end_offset": offset,
            "ended_at": at,
            "end_reason": reason,
            "final_text": self.text or None,
            "prior_text": self.prior or None,
            "stop_reason": stop_reason,
        }
        self.after_result, self.reopened = False, None
        self._emit()

    def _emit(self) -> None:
        assert self.turn is not None
        self.changed[self.turn["start_offset"]] = dict(self.turn)


def _record_of(update: dict[str, Any]) -> str | None:
    """The agent's own id of the record a message came from, when the normalizer gives it."""
    record = (update.get("_meta") or {}).get("recordId")
    return record if isinstance(record, str) else None


def prompt_key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Scanned:
    state: dict[str, Any]
    changed: list[dict[str, Any]]
    inode: int
    reset: bool
    moved_ends: frozenset[int] = frozenset()
    applied: tuple[str | None, ...] = ()


def scan_transcript(
    adapter: AgentAdapter,
    path: str,
    saved: dict[str, Any] | None,
    *,
    live: bool,
    pendings: Sequence[PendingEnd] = (),
) -> Scanned:
    """Read on from the saved cursor to the end. `pendings`: the ended turns' pending ends, oldest
    first. Each closes its turn at the first record of a newer turn, or at the last record, when
    it owns that turn (`PendingEnd.owns`). `applied` names the ends that closed a turn."""
    cursor = Cursor(**saved["cursor"]) if saved else None
    scan = TurnScan(adapter.steers_by_position, saved["scan"] if saved else None, pendings)
    reset = False
    while True:
        result = adapter.read_session(path, cursor, READ_BUDGET)
        if result.reset:
            reset, scan = True, TurnScan(adapter.steers_by_position, pendings=pendings)
        scan.feed(result.updates)
        cursor = result.cursor
        if not result.truncated:
            break
    scan.end_pending()
    scan.settle()
    if not live:
        scan.stop()
    return Scanned(
        state={"cursor": asdict(cursor), "scan": scan.state()},
        changed=list(scan.changed.values()),
        inode=cursor.inode,
        reset=reset,
        moved_ends=frozenset(scan.moved_ends),
        applied=tuple(scan.applied),
    )


class RangeGone(Exception):
    """The file at the path is not the one the offsets were read from."""


def snapshot_of(scan: dict[str, Any] | None) -> Cursor | None:
    """The saved scan's cursor when it is a snapshot (a store), else None: a range reads the
    file at its offsets."""
    cursor = (scan or {}).get("cursor")
    if not cursor or not cursor.get("snapshot"):
        return None
    return Cursor(**cursor)


def read_range(
    adapter: AgentAdapter,
    path: str,
    inode: int | None,
    start: int,
    end: int | None,
    budget: int,
    snapshot: Cursor | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """The updates of the records that start in [start, end]; to the file's end when `end`
    is None. A turn's end offset is its last record's start, so the range is inclusive. With
    a `snapshot` (a store), offsets are stable, so the range reads the chat as it is now; it
    is gone only when the file behind `inode` was replaced (#861)."""
    want = max(budget if end is None else min(end - start + 1, budget), 1)
    if snapshot is None:
        file = store_file(path)
        st = os.stat(file)
        if inode is not None and st.st_ino != inode:
            raise RangeGone(f"{path} was replaced since its turns were read")
        cursor = Cursor(
            offset=start,
            inode=st.st_ino,
            size=st.st_size,
            head_hash=head_hash(file, head_window(start)),
        )
        result = adapter.read_session(path, cursor, want)
        if result.reset:
            raise RangeGone(f"{path} was rewritten since its turns were read")
    else:
        result = adapter.read_session(path, None, None)
        if inode is not None and result.cursor.inode != inode:
            raise RangeGone(f"{path} was replaced since its turns were read")
    updates = [
        u
        for u in result.updates
        if start <= (u.get("_meta") or {}).get("offset", -1)
        and (end is None or u["_meta"]["offset"] <= end)
    ]
    truncated = result.truncated and (end is None or result.cursor.offset <= end)
    return updates, truncated


class TurnIndex:
    """Keeps each session's turns in the store: live sessions on the sweep, the others on
    their first read. Files are read off the event loop; the store stays on it."""

    def __init__(self, store: Store) -> None:
        self.store = store
        # Called after each scan of a live session, so its shown turns get their text.
        self.after_live_scan: Callable[[str, AgentAdapter, str], None] | None = None
        # Told `turn.started` and `turn.ended` for turns a later scan finds, with their time.
        self.on_turn: Callable[..., None] | None = None
        # A scan that tells nothing (a first read, a reset, an end the daemon tells itself) still
        # tells a turn this says is no one else's, when it started after this index did.
        self.tells_quietly: Callable[[str, dict[str, Any]], bool] | None = None
        # Awaited before `on_turn` is told, so the daemon's sync readers see the store as it is.
        self.before_tell: Callable[[str], Awaitable[None]] | None = None
        # The session's awaited pending ends (#899), oldest first, and told each one a scan applied.
        self.awaited_ends: Callable[[str], list[PendingEnd]] | None = None
        self.pending_settled: Callable[[str, str], None] | None = None
        self.started_at = time.time()
        # Sessions scanned since this index started: a turn end the first scan finds from
        # before the start ended while the daemon was down.
        self._scanned: set[str] = set()
        # Per live session: the ACP turn ends the daemon noted, and the count a saved scan began
        # after. A read scans first while a noted end is not yet covered by a saved scan.
        self._ends_noted: dict[str, int] = {}
        self._ends_covered: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._was_live: set[str] = set()
        self._task: asyncio.Task[None] | None = None

    def note_end(self, session_id: str) -> None:
        self._ends_noted[session_id] = self._ends_noted.get(session_id, 0) + 1

    def _ended_unread(self, session_id: str) -> bool:
        return self._ends_noted.get(session_id, 0) > self._ends_covered.get(session_id, 0)

    async def scan(
        self,
        session_id: str,
        adapter: AgentAdapter,
        path: str,
        *,
        live: bool,
        pending: PendingEnd | None = None,
    ) -> tuple[str | None, ...]:
        """Reads the session's turns. The awaited pending ends of its errored turns apply, oldest
        first, with `pending` (a poll's own end) last. Returns the keys of the ends that applied."""
        async with self._locks.setdefault(session_id, asyncio.Lock()):
            noted = self._ends_noted.get(session_id, 0)
            saved = self.store.turn_scan(session_id)
            pendings = self._pendings(session_id, pending)
            notify = not pendings
            done = await asyncio.get_running_loop().run_in_executor(
                None,
                lambda: scan_transcript(adapter, path, saved, live=live, pendings=pendings),
            )
            for key in done.applied:
                if key is not None and self.pending_settled is not None:
                    self.pending_settled(session_id, key)
            if done.changed or done.reset or done.state != saved:
                # A first scan or a reset reads history: its turns are not news. The daemon
                # tells an agent's own end when it sees it, so a scan that applies an end does
                # not tell it.
                quiet = saved is None or done.reset or not notify
                told = (
                    [t for t in done.changed if self._news_to_tell(session_id, t)]
                    if quiet
                    else done.changed
                )
                tell = self.on_turn and (not quiet or told)
                before = (
                    {t["start_offset"]: t for t in self.store.turns(session_id)} if tell else None
                )
                self.store.save_turns(
                    session_id, done.inode, done.state, done.changed, reset=done.reset
                )
                if before is not None:
                    if self.before_tell is not None:
                        await self.before_tell(session_id)
                    self._tell(
                        session_id,
                        before,
                        told,
                        session_id not in self._scanned,
                        done.moved_ends,
                    )
            self._ends_covered[session_id] = noted
            self._scanned.add(session_id)
        if live and self.after_live_scan:
            self.after_live_scan(session_id, adapter, path)
        return done.applied

    def _pendings(self, session_id: str, pending: PendingEnd | None) -> list[PendingEnd]:
        awaited = self.awaited_ends(session_id) if self.awaited_ends else []
        if pending is None or any(p.key == pending.key for p in awaited):
            return awaited
        return [*awaited, pending]

    def _tell(
        self,
        session_id: str,
        before: dict[int, dict[str, Any]],
        changed: list[dict[str, Any]],
        first: bool,
        moved_ends: frozenset[int] = frozenset(),
    ) -> None:
        for t in changed:
            old = before.get(t["start_offset"])
            if old is None:
                self.on_turn(session_id, "turn.started", t.get("started_at"), t)
            moved = t["start_offset"] in moved_ends and t.get("end_offset") != (old or {}).get(
                "end_offset"
            )
            if t.get("end_offset") is not None and (
                old is None or old["end_offset"] is None or moved
            ):
                ended_at = t.get("ended_at")
                late = first and (ended_at is None or ended_at < self.started_at)
                self.on_turn(session_id, "turn.ended", ended_at, {**t, "late": late})

    def _news_to_tell(self, session_id: str, turn: dict[str, Any]) -> bool:
        return (
            self.tells_quietly is not None
            and (turn.get("started_at") or 0) >= self.started_at
            and self.tells_quietly(session_id, turn)
        )

    async def turns(
        self, session_id: str, adapter: AgentAdapter, path: str, *, live: bool
    ) -> list[dict[str, Any]]:
        """A session the sweep does not keep is scanned on read: from 0 the first time. The read
        is not returned while an ACP turn end the daemon noted is not covered by a scan."""
        if not live or self.store.turn_scan(session_id) is None:
            await self.scan(session_id, adapter, path, live=live)
        while self._ended_unread(session_id):
            await self.scan(session_id, adapter, path, live=live)
        return self.store.turns(session_id)

    def sweep(self, targets: dict[str, tuple[AgentAdapter, str]], live: set[str]) -> None:
        """Scan the live sessions, and once more those that stopped being live, so their
        open turn closes. Runs behind the sweep, never inside it."""
        stopped = self._was_live - live
        self._was_live = live & targets.keys()
        due = [(sid, sid in live) for sid in targets if sid in live or sid in stopped]
        if not due or (self._task and not self._task.done()):
            self._was_live |= stopped
            return
        self._task = asyncio.create_task(self._scan_all(targets, due))

    async def _scan_all(
        self, targets: dict[str, tuple[AgentAdapter, str]], due: list[tuple[str, bool]]
    ) -> None:
        for session_id, live in due:
            adapter, path = targets[session_id]
            try:
                await self.scan(session_id, adapter, path, live=live)
            except FileNotFoundError:
                continue
            except Exception:
                # One unreadable transcript must not stop the fleet's other turns.
                log.exception("turn scan for %s", session_id)

    async def drain(self) -> None:
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)

    def scanning(self, session_id: str) -> bool:
        lock = self._locks.get(session_id)
        return lock is not None and lock.locked()

    def holds_live(self, session_id: str) -> bool:
        """Live at the last sweep: only the sweep closes its open turn."""
        return session_id in self._was_live

    def forget(self, session_id: str) -> None:
        self._was_live.discard(session_id)
        self._scanned.discard(session_id)
        self._ends_noted.pop(session_id, None)
        self._ends_covered.pop(session_id, None)
        self._locks.pop(session_id, None)

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
