"""The daemon: owns sessions, speaks newline-delimited JSON-RPC over a unix socket.

The socket is the only way in. Nothing but the daemon touches the store, which
is what keeps a future GUI on the same surface as the CLI.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import itertools
import json
import logging
import os
import re
import resource
import shutil
import signal
import socket
import sqlite3
import sys
import threading
import time
import uuid
from collections import Counter, OrderedDict
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, Literal, NamedTuple

from . import (
    agent_schedules,
    artifact_view,
    discovery,
    grants,
    handoff,
    herdr,
    history,
    hops,
    jsonrpc,
    launch_agent,
    ledger,
    live_channel,
    session_window,
    tasks,
    tempcwd,
    update_check,
    version_check,
)
from . import agents as agent_registry
from . import update as hage_update
from .adapters.base import (
    SESSION_ID_ENV,
    AgentAdapter,
    Choice,
    Cursor,
    Discovered,
    ForkSource,
    HookCall,
    HookPart,
    OperationUnavailable,
    PaneStart,
    ProcessHandle,
    ReadResult,
    SteerResult,
    UnsupportedOperation,
    install_hook,
    sessions_held,
)
from .adapters.models import (
    REPORTED_MODEL,
    ModelCatalog,
    newest_reported,
    newest_reported_in,
    reported_update,
)
from .adapters.transcripts import DEFAULT_BUDGET, in_flight, summarized
from .agent_skill import AgentSkill
from .asks import Asks, NoSuchOption, StandingGrantTooWide
from .client import TURN_FAILED
from .exitwatch import ExitWatch
from .extension_api import (
    API_LEVEL,
    CHANNEL_QUEUED,
    ORIGIN_ACTING_RULE,
    ORIGIN_PREPARED_REPLY,
    REFUSED_ACTING_OFF,
    REFUSED_BUSY,
    REFUSED_NO_CHANNEL,
    SENDER_FOR_HUMAN,
    SENDER_HUMAN,
    Call,
    Origin,
    _Model,
    change_key,
    stat_with_wal,
    store_file,
)
from .extension_host import ExtensionHost
from .feed import MessageFeed, messages_of
from .history import CALLS_KEPT, HistoryText, entries, shown
from .ids import new_request_id, new_session_id, new_task_id
from .inference import Inference, inference_from_env
from .inference import render as render_updates
from .journal import Journal, folded
from .jsonfile import read_object
from .jsonrpc import SESSION_NOT_FOUND, SESSION_RESUMING, UNAVAILABLE
from .live_channel import Channels
from .models import ModelCatalogs
from .paths import Paths, is_default_home
from .shown_model import MODEL_KEYS, PANE_CONFIG_REFUSAL
from .store import (
    AGENT,
    ARTIFACT_STATUSES,
    EXTENSION,
    HUMAN,
    SHOWN_STATUSES,
    AmbiguousAskPrefix,
    AmbiguousSessionPrefix,
    AmbiguousTaskPrefix,
    AskAlreadyResolved,
    ForgottenSession,
    SessionNameFixed,
    SessionNameRefused,
    SessionNameTaken,
    Store,
    StoreTooNew,
    TaskNameTaken,
    UnknownArtifact,
    UnknownAsk,
    UnknownSession,
    UnknownTask,
)
from .subagent_lists import Asked, SubagentLists, ended, ended_if_running, running_background
from .tail import Tail
from .tempcwd import is_temp_cwd
from .turns import (
    ACP_ENDED,
    ENDED,
    STARTS,
    PendingEnd,
    RangeGone,
    TurnIndex,
    final_text,
    prior_text,
    public_turns,
    read_range,
    snapshot_of,
    turn_id,
)

log = logging.getLogger(__name__)


class ClientGone(ConnectionError):
    """The client closed its connection while the daemon wrote to it: a view that leaves."""

    def __init__(self, send: Any) -> None:
        super().__init__("the client closed its connection")
        self.send = send


# How far back `ask.pending` reports asks that have stopped being answerable. Long
# enough to cover "I stepped away and came back", short enough to stay quiet.
RECENTLY_RESOLVED = 30 * 60
# How far back a sweep newly *adopts*. Retention is a separate thing: once adopted, a
# session stays until someone says otherwise. Measured on this machine: 7 days is ~100
# sessions and 182 MB, while everything on disk is ~5,000.
DEFAULT_SINCE = 7 * 24 * 3600
SWEEP_INTERVAL = 60.0
HEARTBEAT_INTERVAL = 15.0
# Seconds after a daemon stop's mark in which the stopped agent may still write its
# conversation. Measured: at most 0.19 s, three sessions mid-turn (#912).
STOP_WRITE_GRACE = 3.0
# A session.list asks each agent's probe once per row; this long, one answer serves them all.
PROBE_TTL = 5.0
# How many of the last missed hints `hints.missed` names.
MISSED_KEPT = 20
# A Deadline (Settings) stays below agy's hook timeout, which denies (#128).
ASK_DEADLINE_MIN, ASK_DEADLINE_MAX = 10, 3000
# How long a stopping daemon lets replies it already owes reach their callers.
REPLY_GRACE = 1.0
# The most of a transcript one `session.range` returns.
RANGE_BYTES = 1024 * 1024
# macOS starts the soft open-file limit at 256 (#1026).
OPEN_FILES_SOFT_LIMIT = 4096
# The kernel send buffer of a client connection. macOS gives a Unix socket 8 KiB, so a replay of
# a few MB went in hundreds of turns between two processes: seconds under machine load (#875).
SEND_BUFFER = 4 * 1024 * 1024
# How long the agent's extension has to answer a steer. One installed before #158 never does.
EXTENSION_REPLY = 2.0
# How long a Send waits for the turn it interrupted to end.
INTERRUPT_WAIT = 10.0
# omp writes each transcript record within 0.05 s (#231).
OWN_TURN_POLL = 0.25
# claude runs its Stop hook before it writes the turn's last records (measured, 2.1.316):
# a turn-end scan reads again until the turn is closed, then the sweep is the backstop.
TURN_END_WAIT = 10.0
# How long a prompt waits for a store scan in progress to tell the fires it read (#1157).
SCAN_WAIT = 1.0
ENDED_TURNS_KEPT = 4096
# The end lines on a session row: card G's trail shows three steps at most.
TRAIL_STEPS = 3
# omp's extension says hello during `session/new`, before hage has the agent's session id.
BIND_WAIT = 15.0
# How long a hold's drop waits for hook reads and hold registrations in flight; a busy
# service may always have one in flight.
SETTLE_WAIT = 1.0
# A hand-over waits this long for the terminal's process to exit after a SIGTERM, then asks
# the person before a SIGKILL (#156). Measured exits: claude 2.1 s, omp, pi and agy < 0.25 s.
END_WAIT = 10.0
FORCE_WAIT = 5.0
# `herdr agent start` refuses an argument with a control character (measured, 0.9.3).
# A pane session whose named agent Herdr does not list after this has ended: the bridge
# retries a new pane's start for 10 s, and `agent start` waits up to 30 s.
PANE_GRACE = 60.0
# A hook shim from before #198 does not say which Herdr pane, if any, its agent runs in.
UNSAID = object()
HERDR_ARGV_REFUSES = re.compile(r"[\x00-\x1f\x7f-\x9f]")
NOT_NAMED_REASON = (
    "Herdr names no session for this agent (its integration is not installed), so the first"
    " prompt was not typed"
)
PANE_NOT_NAMED = (
    "Herdr names no session for this agent (`hage doctor` says why), so Focus in Herdr can lose"
    " this pane when hage web restarts"
)

UNSUPPORTED = -32002
ASK_NOT_FOUND = -32004
ASK_ALREADY_RESOLVED = -32005
NO_SUCH_OPTION = -32006
GRANT_TOO_WIDE = -32007
TASK_NOT_FOUND = -32008
TASK_NAME_TAKEN = -32009
ARTIFACT_NOT_FOUND = -32010
SESSION_NAME_TAKEN = -32011
# An agent caller that the grant check refuses (#463); data `{operation, level, reason}`.
AGENT_NOT_GRANTED = -32012
# How long the process table read for a command's caller is kept: one command makes several calls.
CALLER_CACHE = 10.0
CALLER_UNREAD = "ps did not answer, so hage cannot tell who is calling: try again"


def rename_warning(old: str | None, new: str | None) -> str | None:
    """What a rename of a named session says (#363.9), in the CLI and in hage web; None when
    it is no rename."""
    if not (old and new and new != old):
        return None
    return (
        f"{old!r} stays an address of this session. Agents and people that know it can"
        f" still reach it, and text that names it does not change."
        f" `hage name {new} --release {old}` frees it."
    )


# The receipts of a queue-only channel that say the message is, or will be, in the agent.
QUEUE_KEPT = ("held", "delivered")
# Per session; above it the oldest whole turns are dropped. 0: no limit.
JOURNAL_LIMIT_MB = 20
# The part of a transcript before its journal, replayed to a view that starts from the start.
TRANSCRIPT_REPLAY_BUDGET = 64 * 1024 * 1024
# What one `hage read` by an agent caller reads, unless it passes `--budget` (#581).
AGENT_READ_BUDGET = 16 * 1024
# A journal turn's source: a turn an agent or an extension started is not a person's (#886).
_JOURNAL_SOURCES = {
    "agent": "unknown",
    "unknown": "unknown",
    "extension": "extension",
    "session": "session",
    "scheduled": "scheduled",
    "skill": "skill",
}
# The inode of a cursor over the journal: its offset is a journal seq, not a file position.
JOURNAL_CURSOR = -1
# Transcripts whose replay scan the daemon keeps, so the next open reads only what was appended.
# More than the kept Conversation views: a view the browser ended must find its scan.
REPLAY_SCANS = 10
# How long a session's missing file is looked for again, and how many sessions are kept.
READ_PATH_MISS_SECONDS = 5.0
READ_PATHS_KEPT = 4096
# The version and update notices that a ping or `session.list` carries, checked off the loop. The
# check stats the package and reads the install record: on the loop, a replay's GIL stalls it (#730).
NOTICE_REFRESH = 5.0


def _refused(reason: str, woke: bool = False) -> dict[str, Any]:
    return {"sent": None, "refused": reason, "woke": woke, "requestId": None}


NO_ADAPTER = AgentAdapter()


def _skill_of(part: Any) -> AgentSkill | None:
    """An adapter extension's hook need not subclass `HookPart`, so it may have no `skill`."""
    return getattr(part, "skill", None)


class DaemonAlreadyRunning(RuntimeError):
    pass


@dataclass
class MissedHints:
    """What the fleet page's full reads reported since the daemon started (#733)."""

    missed: int = 0
    failed_reads: int = 0
    last: list[dict[str, str]] = field(default_factory=list)

    def add(self, missed: list[dict[str, Any]], failed_reads: int) -> None:
        self.missed += len(missed)
        self.failed_reads += failed_reads
        kept = [{"sessionId": m["sessionId"], "field": m["field"]} for m in missed]
        self.last = [*self.last, *kept][-MISSED_KEPT:]

    def report(self) -> dict[str, Any]:
        return {"missed": self.missed, "failedReads": self.failed_reads, "last": list(self.last)}


def _file_id(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_dev, st.st_ino)


async def close_server(server: asyncio.Server, loop: asyncio.AbstractEventLoop) -> None:
    """No wait_closed(): that would block on any client still connected, which a shutdown
    must never depend on."""
    if isinstance(loop, asyncio.SelectorEventLoop):
        # Relies on asyncio's callback order: a selector loop's accept schedules the
        # attach one loop turn later, and a close in between drops that socket unclosed.
        for sock in server.sockets:
            loop.remove_reader(sock.fileno())
        await asyncio.sleep(0)
    server.close()
    server.close_clients()


_StatKey = tuple[Any, ...]


def _file_and_wal(st: os.stat_result, wal: os.stat_result | None) -> list[float]:
    """A SQLite store writes its WAL first, so the WAL counts too."""
    wal_key = [] if wal is None else [wal.st_size, wal.st_mtime_ns]
    return [st.st_ino, st.st_size, st.st_mtime_ns, *wal_key]


def _stat_key(path: str | None, activity_at: float | None) -> _StatKey | None:
    key = change_key(path, activity_at, _file_and_wal) if path else None
    return None if key is None else (path, *key)


def _task(t: Any) -> dict[str, Any]:
    return {
        "taskId": t.task_id,
        "name": t.name,
        "description": t.description,
        "roots": t.roots,
        "launchCwd": t.launch_cwd,
        "createdAt": t.created_at,
        "archived": t.archived_at is not None,
    }


def _artifact(a: Any) -> dict[str, Any]:
    return {
        "id": a.id,
        "sessionId": a.session_id,
        "extractor": a.extractor,
        "value": a.value,
        "body": a.body,
        "kind": a.kind,
        "mediaType": a.media_type,
        "how": a.how,
        "title": a.title,
        "status": a.status,
        "firstAt": a.first_at,
        "lastAt": a.last_at,
        "count": a.count,
        "ref": a.ref,
        "context": a.context,
        "description": a.description,
    }


def _artifact_ids(ids: Any) -> list[int]:
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "ids is a list of artifact ids")
    return ids


def _still_there(path: str | None) -> bool:
    return bool(path and os.path.exists(path))


def _artifact_row(a: Any) -> dict[str, Any]:
    """An artifact as `artifacts.list` gives it: a file that is not there is `gone`."""
    return {**_artifact(a), "gone": a.kind == "file" and not _still_there(a.value)}


def _read_settings(path: Path) -> dict[str, Any]:
    return read_object(path)


def _write_settings(path: Path, settings: dict[str, Any]) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(settings, indent=2) + "\n")
    os.replace(temp, path)


def _move_handoff_settings(path: Path) -> None:
    """The Handoff settings were core's until #304; they are the handoff extension's now."""
    stored = _read_settings(path)
    old = stored.pop("handoff", None)
    if old is None:
        return
    kept = stored.get("extensions") if isinstance(stored.get("extensions"), dict) else {}
    own = kept.get(handoff.ID) if isinstance(kept.get(handoff.ID), dict) else {}
    kept[handoff.ID] = {**(old if isinstance(old, dict) else {}), **own}
    stored["extensions"] = kept
    _write_settings(path, stored)


def _move_max_hops_settings(path: Path) -> None:
    """The hop limit was agent-messages' setting until #806; it is core's `maxHops` now. A value
    core already holds wins."""
    stored = _read_settings(path)
    kept = stored.get("extensions") if isinstance(stored.get("extensions"), dict) else {}
    own = kept.get("agent-messages") if isinstance(kept.get("agent-messages"), dict) else {}
    if "maxHops" not in own:
        return
    old = own.pop("maxHops")
    if "maxHops" not in stored:
        with contextlib.suppress(ValueError):
            stored["maxHops"] = hops.checked(old)
    _write_settings(path, stored)


def _raise_open_file_limit() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = (
        OPEN_FILES_SOFT_LIMIT
        if hard == resource.RLIM_INFINITY
        else min(hard, OPEN_FILES_SOFT_LIMIT)
    )
    if soft == resource.RLIM_INFINITY or soft >= wanted:
        return
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
    except (ValueError, OSError) as exc:
        log.warning("the open-file limit stays at %d: %s", soft, exc)
        return
    log.info("raised the open-file limit from %d to %d", soft, wanted)


def _is_compaction(update: dict[str, Any]) -> bool:
    return update.get("sessionUpdate") == "compaction"


def _offset(update: dict[str, Any]) -> int | None:
    offset = (update.get("_meta") or {}).get("offset")
    return offset if isinstance(offset, int) else None


def _latest_compaction(updates: list[dict[str, Any]]) -> int | None:
    """Where the latest compaction starts: claude writes a boundary, then the summary. An omp
    stub is passed over: the turns before it stay in the file, with no summary of them."""
    cut = next((i for i in range(len(updates) - 1, -1, -1) if summarized(updates[i])), None)
    while cut and _is_compaction(updates[cut - 1]):
        cut -= 1
    return cut


def _replay_limit(
    tail: list[dict[str, Any]], cut: int | None, size: int, *, budgeted: bool = True
) -> int:
    """Where a replay of `tail` stops: at the journal's start (`size`), and after one budget
    from its own start, the latest compaction or the file's start. A store's offsets are not
    bytes, so they are not budgeted: the store read itself is."""
    if not budgeted:
        return size
    origin = (_offset(tail[0]) or 0) if cut is not None and tail else 0
    return min(size, origin + TRANSCRIPT_REPLAY_BUDGET)


def _before(limit: int) -> Callable[[dict[str, Any]], bool]:
    return lambda u: (o := _offset(u)) is None or o < limit


def _replay_tail(
    updates: list[dict[str, Any]], size: int, from_compaction: bool, *, budgeted: bool = True
) -> list[dict[str, Any]]:
    """What of `updates` a replay can send, and what a later read needs to place a compaction
    it finds: the compaction records at the end, after the record that stopped the replay."""
    cut = _latest_compaction(updates) if from_compaction else None
    tail = updates[cut or 0 :]
    limit = _replay_limit(tail, cut, size, budgeted=budgeted)
    keep = sum(1 for _ in itertools.takewhile(_before(limit), tail))
    if cut is not None:
        keep = max(keep, sum(1 for _ in itertools.takewhile(_is_compaction, tail)))
    run = len(tail)
    while run > keep and _is_compaction(tail[run - 1]):
        run -= 1
    return tail[:keep] + tail[max(keep, run - 1) :]


def _with_news(kept: list[dict[str, Any]], news: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`kept` with a read's `news` in. An update the read sends again (changed at its offset)
    replaces the one kept, so the replay holds each offset once, in order (#861)."""
    again = {_offset(u) for u in news}
    merged = [u for u in kept if _offset(u) not in again] + news
    if all(_offset(u) is not None for u in merged):
        merged.sort(key=_offset)
    return merged


def _compaction_cursor(adapter: AgentAdapter, path: str) -> Cursor | None:
    """Where the adapter finds the latest compaction. Any failure of the search (a normalizer
    error included) falls back to the forward scan."""
    try:
        return adapter.latest_compaction(path)
    except Exception:
        log.warning("compaction search failed in %s; reading from the start", path, exc_info=True)
        return None


def _from_turn_at(entries: list[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
    """The journal from the latest turn that began at or before a transcript offset."""
    for i in range(len(entries) - 1, -1, -1):
        update = entries[i].get("update") or {}
        size = entries[i].get("transcriptSize")
        if (
            update.get("sessionUpdate") == "turn_started"
            and isinstance(size, int)
            and size <= offset
        ):
            return entries[i:]
    return entries


# A cut may start the replay at one of these, unless a tool call open across it would lose its card.
_CUT_AT = frozenset(
    {
        "turn_started",
        "user_message_chunk",
        "agent_message_chunk",
        "agent_thought_chunk",
        "tool_call",
        "compaction",
    }
)
# A `tool_call_update` may come after its turn ended; it must not open a new one.
_STARTS_AN_UNPROMPTED_TURN = frozenset(
    {"agent_message_chunk", "agent_thought_chunk", "tool_call", "plan"}
)


def _is_subagent_update(body: dict[str, Any]) -> bool:
    return bool(((body.get("_meta") or {}).get("hage") or {}).get("parentCall"))


def _latest_updates(updates: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """The last `limit` updates or a few more, from a point where a view can start."""
    if len(updates) <= limit:
        return updates
    spans: dict[Any, list[int]] = {}
    for i, u in enumerate(updates):
        update = u.get("update") or {}
        if update.get("sessionUpdate") in ("tool_call", "tool_call_update"):
            spans.setdefault(update.get("toolCallId"), [i, i])[1] = i
    inside = [0] * (len(updates) + 1)
    for first, last in spans.values():
        inside[first + 1] += 1
        inside[last + 1] -= 1
    open_calls = 0
    starts = []
    for i, u in enumerate(updates):
        open_calls += inside[i]
        if not open_calls and (u.get("update") or {}).get("sessionUpdate") in _CUT_AT:
            starts.append(i)
    cut = next((i for i in reversed(starts) if i <= len(updates) - limit), None)
    return updates[cut:] if cut else updates


def _within_bytes(
    updates: list[dict[str, Any]], max_bytes: int
) -> tuple[list[dict[str, Any]], bool]:
    """The latest updates whose JSON fits in `max_bytes`. An update that does not fit comes as a
    stub (`omitted`) with its kind and tool call, so a reader still sees where it was."""
    kept: list[dict[str, Any]] = []
    left, cut = max_bytes, False
    for u in reversed(updates):
        size = len(json.dumps(u))
        if size > left:
            update = u.get("update") or {}
            u = {
                **({"seq": u["seq"]} if "seq" in u else {}),
                "omitted": True,
                "update": {
                    k: update[k] for k in ("sessionUpdate", "toolCallId", "status") if k in update
                },
            }
            size, cut = len(json.dumps(u)), True
            if size > left:
                break
        kept.append(u)
        left -= size
    return kept[::-1], cut or len(kept) < len(updates)


# Views read a turn start's `handoffLine`; the whole seed stays in the journal (a Prompt-mode
# handoff can be large enough to push other updates out of a `maxBytes` replay).
def _without_seed(entry: dict[str, Any]) -> dict[str, Any]:
    body = entry.get("update") or {}
    if "seed" not in body:
        return entry
    return {**entry, "update": {k: v for k, v in body.items() if k != "seed"}}


def _is_commands(update: dict[str, Any]) -> bool:
    return (update.get("update") or {}).get("sessionUpdate") == "available_commands_update"


def _only_listed(cache: dict[str, Any], rows: list[Any]) -> dict[str, Any]:
    """A per-session cache with the entries of the sessions `rows` lists."""
    listed = {r.session_id for r in rows}
    return {sid: v for sid, v in cache.items() if sid in listed}


def _lap(phases: dict[str, float], name: str, since: float) -> float:
    """Add the seconds since `since` to a replay phase; returns the new mark (#810)."""
    now = time.perf_counter()
    phases[name] = phases.get(name, 0.0) + now - since
    return now


# The pure steps of a replay run here, not on the default executor that `_skills_for` and the
# stat walks share (#810).
_REPLAY_STEPS = ThreadPoolExecutor(1, thread_name_prefix="hage-replay")


def _replay_frames(
    session_id: str,
    prefix: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    commands: dict[str, Any] | None,
    *,
    fold: bool,
    limit: int,
    turn_identity: bool,
    max_bytes: int,
) -> tuple[bytes, bool, bool, dict[str, float]]:
    """The replay's updates after the transcript prefix, folded, limited and cut as asked, each
    encoded as its own line, and the ms its fold and encode took. Reads its inputs only, so it
    runs off the loop."""
    phases: dict[str, float] = {}
    t = time.perf_counter()
    updates = [_without_seed(u) for u in prefix + (folded(entries) if fold else entries)]
    trimmed = bytes_cut = False
    if limit:
        kept = _latest_updates(updates, limit)
        if turn_identity and kept and len(kept) < len(updates):
            for index in range(len(updates) - len(kept) - 1, -1, -1):
                previous = updates[index]
                body = previous.get("update") or {}
                if body.get("sessionUpdate") == "turn_started":
                    start = previous.get("transcriptSize")
                    start = body.get("requestId") if start is None else start
                elif (
                    body.get("sessionUpdate") == "user_message_chunk"
                    and (body.get("provenance") or "human") in STARTS
                ):
                    start = (body.get("_meta") or {}).get("offset")
                else:
                    continue
                if start is None:
                    continue
                kept[0] = {**kept[0], "turnIdentity": turn_id(session_id, start)}
                break
        trimmed, updates = len(kept) < len(updates), kept
    if max_bytes:
        updates, bytes_cut = _within_bytes(updates, max_bytes)
    if commands is not None and not any(_is_commands(e) for e in updates):
        updates = [*updates, commands]
    t = _lap(phases, "fold", t)
    frames = b"".join(jsonrpc.notification("session.update", u) for u in updates)
    _lap(phases, "encode", t)
    return frames, trimmed, bytes_cut, phases


def _timed(
    reply: dict[str, Any],
    params: dict[str, Any],
    started: float,
    clock: float,
    phases: dict[str, float],
    sent: int,
) -> dict[str, Any]:
    """The reply, with `timing` when the view asked: the handler's start (epoch seconds), its
    wall time and phases in ms, and the replay's size in bytes, for the open trace
    (`acp_proxy._replay`). `clock` is the perf_counter reading at the same start."""
    if params.get("timing"):
        reply["timing"] = {
            "started": started,
            "handler": round((time.perf_counter() - clock) * 1000, 2),
            **{name: round(ms * 1000, 2) for name, ms in phases.items()},
            "bytes": sent,
        }
    return reply


def _unstored_errors(
    journal_turns: list[dict[str, Any]], stored: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The journal's turns that ended in error and have no stored turn in their time. A fire's
    journal copy is at its stored turn's start, and is journaled after that turn (#1141)."""
    spans = [
        (t["started_at"], t["ended_at"] or t["started_at"])
        for t in stored
        if t["started_at"] is not None
    ]
    starts = {t["start_offset"] for t in stored}
    return [
        t
        for t in journal_turns
        if t["error"]
        and not (t["source"] == "scheduled" and t["transcript_size"] in starts)
        and not any(s <= t["ended_at"] and e >= t["started_at"] for s, e in spans)
    ]


def _split_unstored(
    journal_turns: list[dict[str, Any]], stored: list[dict[str, Any]], awaited: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The unstored errored turns, split into refused and open. An awaited turn is open while
    its store may still land (#897, #898). A refused turn writes nothing to the store, so the
    journal is its only record (#890)."""
    refused, opened = [], []
    for t in _unstored_errors(journal_turns, stored):
        if t["request_id"] in awaited:
            opened.append(_as_open(t))
        else:
            refused.append(t)
    return refused, opened


def _as_open(turn: dict[str, Any]) -> dict[str, Any]:
    return {**turn, "end_offset": None, "ended_at": None, "end_reason": None, "error": None}


def _with_refused(
    stored: list[dict[str, Any]], refused: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each refused turn goes before the first stored turn that starts at or after its transcript
    size, a position in the store (#890). A refused turn with no size goes first."""
    turns = list(stored)
    first = 0
    for r in refused:
        size = r.get("transcript_size")
        if size is None:
            turns.insert(first, r)
            first += 1
            continue
        at = next((i for i, t in enumerate(turns) if t["start_offset"] >= size), len(turns))
        turns.insert(at, r)
    return turns


def _interleaved(
    updates: list[dict[str, Any]], pending: list[tuple[int | None, list[dict[str, Any]]]]
) -> list[dict[str, Any]]:
    """The store's updates with each refused turn's updates before the first record at or after
    its transcript size (#890). `pending` is in turn order; a turn with no size goes first."""
    out: list[dict[str, Any]] = [u for size, ups in pending if size is None for u in ups]
    queue = [(size, ups) for size, ups in pending if size is not None]
    for u in updates:
        offset = (u.get("_meta") or {}).get("offset", -1)
        while queue and queue[0][0] <= offset:
            out.extend(queue.pop(0)[1])
        out.append(u)
    for _, turn_updates in queue:
        out.extend(turn_updates)
    return out


def _journal_turns_of(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The turns of these journal entries in the store's turn shape. An offset here is minus
    the journal's seq, so it is never a store offset (#886, #890)."""
    turns: dict[str, dict[str, Any]] = {}
    for entry in entries:
        update = entry.get("update") or {}
        kind, request_id = update.get("sessionUpdate"), update.get("requestId")
        if kind == "turn_started":
            turns[request_id] = {
                "start_offset": -entry["seq"],
                "transcript_size": entry.get("transcriptSize"),
                "end_offset": None,
                "started_at": entry["at"],
                "ended_at": None,
                "end_reason": None,
                "source": _JOURNAL_SOURCES.get(update.get("from"), "human"),
                "ext": update.get("extension"),
                "sender": update.get("sender"),
                "hop": update.get("hop", 0),
                "request_id": request_id,
                "origin": update.get("from"),
                "request": update.get("prompt"),
                "error": None,
                "journal": True,
            }
        elif kind == "turn_ended" and request_id in turns:
            turn = turns[request_id]
            turn.update(
                end_offset=-entry["seq"],
                ended_at=entry["at"],
                end_reason="error"
                if update.get("error")
                else ACP_ENDED.get(update.get("stopReason") or "", "unknown"),
                error=update.get("error"),
            )
    return list(turns.values())


def _journal_limit_ok(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _starter(
    extension: str | None,
    sender: str | None,
    hop: int,
    origin: Origin | None = None,
    rule: str | None = None,
) -> dict[str, Any]:
    """The origin of a turn an extension starts (`extension` names it), or of a prompt an agent
    session sends (no `extension`, #806)."""
    return {
        "from": "extension" if extension else "session",
        "extension": extension,
        "sender": sender,
        "hop": hop,
        "origin": origin,
        "rule": rule,
    }


def _session_starter(sender: str, hop: int) -> dict[str, Any]:
    return _starter(None, sender, hop)


def _starter_of(origin: dict[str, Any]) -> dict[str, Any] | None:
    if origin.get("from") not in ("extension", "session"):
        return None
    return {k: origin[k] for k in live_channel.STARTER}


def _turn_source(starter: dict[str, Any] | None) -> str:
    return history.source_of(starter["extension"]) if starter else "hage"


def _origin(params: dict[str, Any]) -> dict[str, str]:
    """Which client sent a prompt (web, cli, acp-proxy; `unknown` when it does not say), and
    which of its views, so that view can drop its own echo."""
    origin = params.get("from")
    sender = {"from": origin if isinstance(origin, str) and origin else "unknown"}
    if isinstance(params.get("view"), str) and params["view"]:
        sender["view"] = params["view"]
    return sender


def _started_by(row: Any) -> dict[str, str] | None:
    """`{extension, label}` of a session an extension created with `startedBy`, else None."""
    if row.started_by is None:
        return None
    return {"extension": row.started_by_ext, "label": row.started_by}


def _launchd_program(params: dict[str, Any]) -> tuple[str, str]:
    python, path_env = params.get("python"), params.get("path")
    if not isinstance(path_env, str) or not isinstance(python, str) or not python:
        raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "path and python are strings")
    return python, path_env


def _required_text(params: dict[str, Any], name: str) -> str:
    value = params.get(name)
    if not isinstance(value, str) or not value:
        raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, f"{name} must be a non-empty string")
    return value


def _config_changes(params: dict[str, Any]) -> dict[str, str | None]:
    """`config` of `session.setConfig`: model and effort, each a value or None (the agent's
    default)."""
    config = params.get("config")
    if not isinstance(config, dict) or not config:
        raise jsonrpc.RpcError(
            jsonrpc.INVALID_PARAMS, "config must be an object with model or effort"
        )
    unknown = sorted(set(config) - set(MODEL_KEYS))
    if unknown:
        raise jsonrpc.RpcError(
            jsonrpc.INVALID_PARAMS,
            f"a live session changes only {' and '.join(MODEL_KEYS)}, not {', '.join(unknown)}",
        )
    for key, value in config.items():
        if value is not None and (not isinstance(value, str) or not value):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"config.{key} must be a non-empty string or null"
            )
    return {k: config[k] for k in MODEL_KEYS if k in config}


def _resume_choice(params: dict[str, Any]) -> dict[str, str | None]:
    """`model` and `effort` of `session.resume`: each absent, or a non-empty string."""
    choice: dict[str, str | None] = {}
    for key in MODEL_KEYS:
        value = params.get(key)
        if value is not None and (not isinstance(value, str) or not value):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, f"{key} must be a non-empty string")
        choice[key] = value
    return choice


def _offered_efforts(
    catalog: ModelCatalog | None, listed: dict[str, Any], model: str | None
) -> tuple[str, ...] | None:
    """The efforts `model` offers: its own list, else every model's; None with no catalog."""
    if catalog is None:
        return None
    entry = listed.get(model) if model else None
    if entry is not None and entry.efforts is not None:
        return entry.efforts
    return catalog.efforts


def _effort_warning(who: str, effort: str, offered: tuple[str, ...]) -> str:
    if not offered:
        return f"{who} has no effort setting in its catalog; sent as typed"
    return (
        f"{who} offers no effort {effort!r} in its catalog; its efforts are {', '.join(offered)};"
        " sent as typed"
    )


def _changed(config: dict[str, str], changes: dict[str, str | None]) -> dict[str, str]:
    new = {**config, **changes}
    return {k: v for k, v in new.items() if v is not None}


def _ask_summary(a: Any) -> dict[str, Any]:
    raw = a.tool_call.get("rawInput") or {}
    return {
        "askId": a.ask_id,
        "sessionId": a.session_id,
        "kind": a.tool_call.get("kind"),
        "title": a.tool_call.get("title"),
        "name": a.tool_call.get("name"),
        "command": raw.get("command"),
        "kinds": [o.get("kind") for o in a.options],
        "askRule": a.tool_call.get("askRule"),
        "agentPolicy": a.tool_call.get("agentPolicy"),
        "subagent": a.tool_call.get("subagent"),
        "handedBackAt": a.handed_back_at,
        "createdAt": a.created_at,
        "deadlineAt": a.deadline_at,
    }


def _ask_detail(a: Any) -> dict[str, Any]:
    """Verbatim. The payload a human answers must be the payload the agent sent."""
    return {
        "askId": a.ask_id,
        "sessionId": a.session_id,
        "toolCallId": a.tool_call_id,
        "toolCall": a.tool_call,
        "options": a.options,
        "state": a.state,
        "chosenOptionId": a.chosen_option_id,
        "chosenKind": a.chosen_kind,
        "answeredBy": a.answered_by,
        "answeredAt": a.answered_at,
        "note": a.note,
        "outcome": a.outcome,
        "answers": a.answers,
        "feedback": a.feedback,
        "endedBy": a.ended_by,
        "result": a.result,
        "handedBackAt": a.handed_back_at,
        "createdAt": a.created_at,
        "deadlineAt": a.deadline_at,
    }


PANE_STARTING = "starting in its Herdr pane: answer any dialog there"
# Each caller words the hand-overs itself (`_hand_over_advice`).
IN_TERMINAL = ("runs in a terminal", "")


def _own_terminal(row: Any) -> bool:
    """The agent runs in its own terminal, with its own dialog, and hage does not drive it:
    started outside hage, or started by hage in a Herdr pane."""
    return row.origin == "foreign" or row.runs_in == "pane"


def _seat(row: Any) -> str:
    """The origin the adapter's capabilities and gate are asked for: a pane session is
    seen as a foreign one, because its terminal is the one writer."""
    return "foreign" if _own_terminal(row) else row.origin


def _descendants(root: int, parents: dict[int, int | None]) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        if ppid is not None:
            children.setdefault(ppid, []).append(pid)
    found, todo = set(), [root]
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


def _written_at(adapter: AgentAdapter, path: str) -> float | None:
    """When the session at a read path last wrote: the session's own time for a member path,
    else the newer of the file and its WAL. Raises OSError when the file is gone."""
    st, wal = stat_with_wal(path)
    mtime = st.st_mtime if wal is None else max(st.st_mtime, wal.st_mtime)
    if adapter.member_written_at is not None and store_file(path) != path:
        return adapter.member_written_at(path)
    return mtime


def _written_of(adapter: AgentAdapter, path: str) -> dict[str, Any]:
    """When the session at a read path last wrote (None: its store has no row for it), and
    whether a turn runs in it now."""
    if adapter.member_written_at is not None and store_file(path) != path:
        busy = adapter.member_busy is not None and adapter.member_busy(path)
        return {"writtenAt": adapter.member_written_at(path), "busy": busy}
    try:
        return {"writtenAt": _written_at(adapter, path), "busy": False}
    except OSError:
        return {"writtenAt": None, "busy": False}


def _writes(adapter: AgentAdapter, handle: Any, agent_session_id: str) -> Discovered | None:
    """How this process writes the session (`Discovered`), or None: a terminal that only
    shows it is not a writer."""
    try:
        found = sessions_held(adapter, handle)
    except Exception:  # noqa: BLE001 - one unreadable process must not block a resume
        log.exception("%s failed to recognize pid %s", adapter.agent_type, handle.pid)
        return None
    return next(
        (f for f in found if f.agent_session_id == agent_session_id and f.terminal != "view"), None
    )


class Writer(NamedTuple):
    handle: ProcessHandle
    claim: Discovered | None
    # The other processes that write the session too, read in the same scan.
    beside: tuple[Writer, ...] = ()


class HookWriter(NamedTuple):
    pid: int
    # When its hold dropped: a store write after it is another writer's.
    gone_at: float | None = None


class LiveSession:
    """A session the daemon is driving, plus everyone watching it."""

    def __init__(self, session_id: str, journal: Journal | None = None) -> None:
        self.session_id = session_id
        self.agent: Any = None
        self.journal = journal
        # From when hage holds the agent: what a resume replays is in the journal already.
        self.journaling = False
        # Turns in flight -> when each was sent. An agent may queue a prompt behind a turn.
        self.turns: dict[asyncio.Future[str], float] = {}
        self.request_ids: dict[asyncio.Future[str], str] = {}
        # Who started each turn in flight: the turn events and `hage.sessions.turn` say it.
        self.starters: dict[asyncio.Future[str], dict[str, Any]] = {}
        # Where each turn in flight started in the transcript (its position, or bytes).
        self.starts: dict[asyncio.Future[str], int | None] = {}
        # Prompts held until the agent's own turn ends (#231), and the last one's send: each
        # waits for the one before it.
        self.held_prompts = 0
        self.held_send: asyncio.Future[None] | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()
        # The agent's latest slash commands. claude-agent-acp sends them at session setup,
        # before the journal starts, and again only when they change.
        self.commands: dict[str, Any] | None = None
        # A turn the agent started by itself (#231): ACP shows nothing of it.
        self.own_turn: str | None = None
        self.own_turn_over = asyncio.Event()
        self.own_turn_over.set()
        self.follower: asyncio.Task[None] | None = None
        # Where the fire the own turn stands for starts in the store (#1163).
        self.fire: int | None = None
        # When the agent process started: an older open fire was cut off with its process.
        self.agent_at = 0.0
        # A turn hage did not prompt (#300), as (requestId, from): nothing waits on its end.
        self.unprompted_turn: tuple[str, str] | None = None
        # claude-agent-acp holds a prompt open after its run's end while a background
        # subagent runs (0.89.1, #923). The cycle a steer cuts off still sends its own cost
        # update.
        self.cycle: Literal["running", "held", "steered"] = "running"
        self.steered_by: dict[str, Any] | None = None
        # Where a scheduled prompt's record is looked for.
        self.transcript_tail: Tail | None = None
        # The `turnId` of each turn in flight, by request id, its final message so far, and
        # the message before it.
        self.turn_ids: dict[str, str] = {}
        self.final_text = ""
        self.prior_text = ""
        # A config change made during a turn, applied when it ends (#595): key -> value, or
        # None for the agent's default.
        self.held_config: dict[str, str | None] = {}
        # The stated value of each held key before its change: restored if the agent refuses.
        self.held_before: dict[str, str | None] = {}
        # A change a resume held (#705): the stated values before it, and the values the agent
        # runs. Set until its first prompt has run or been refused.
        self.resumed: tuple[dict[str, str | None], dict[str, str | None]] | None = None
        self.config_lock = asyncio.Lock()
        self.applying: asyncio.Future[None] | None = None

    @property
    def in_turn(self) -> bool:
        return bool(self.turns or self.own_turn or self.unprompted_turn)

    def publish(self, update: dict[str, Any], *, transcript_size: int | None = None) -> None:
        said = update.get("update") or {}
        self.prior_text = prior_text(self.prior_text, self.final_text, said)
        self.final_text = final_text(self.final_text, said)
        if _is_commands(update):
            self.commands = {k: v for k, v in update.items() if k not in ("seq", "at")}
        if self.journaling and self.journal is not None:
            entry = self.journal.append(self.session_id, update, transcript_size=transcript_size)
            if entry is None:
                return
            update = entry
        for q in list(self._subscribers):
            q.put_nowait(update)

    def subscribe(self) -> asyncio.Queue[dict[str, Any] | None]:
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any] | None]) -> None:
        self._subscribers.discard(q)

    def close_watchers(self) -> None:
        """The process is gone: a turn still open has no known end."""
        if self.follower is not None:
            self.follower.cancel()
            self.follower = None
        self.own_turn = self.fire = None
        self.own_turn_over.set()
        self.unprompted_turn = None
        if self.journaling and self.journal is not None:
            for entry in self.journal.end_open_turns(self.session_id):
                for q in list(self._subscribers):
                    q.put_nowait(entry)
            self.journaling = False
        for q in list(self._subscribers):
            q.put_nowait(None)


class _ExtensionCore:
    """What the extension host may reach in the daemon: no adapter; of the store, the
    artifacts to read and their description to write."""

    def __init__(self, daemon: Daemon) -> None:
        self._d = daemon

    async def warm_read_paths(self, ref: str) -> None:
        try:
            row = self._d.store.resolve(ref)
        except UnknownSession, AmbiguousSessionPrefix:
            return
        await self._d._warm_read_paths([row])

    def sessions(self, session_id: str | None) -> list[dict[str, Any]]:
        return self._d.extension_sessions(session_id)

    def resolve(self, handle: str) -> dict[str, Any]:
        return self._d.extension_resolve(handle)

    def forgotten(self) -> list[dict[str, Any]]:
        return self._d._forgotten_forms()

    def restore(self, handle: str) -> dict[str, Any]:
        return self._d._restore(handle)

    async def inventory(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._d._rpc_session_inventory(params, None)

    async def background_jobs(self, session_id: str) -> dict[str, Any]:
        return await self._d._rpc_session_backgroundJobs({"sessionId": session_id}, None)

    async def stored_turns(self, session_id: str) -> list[dict[str, Any]]:
        return await self._d._stored_turns(session_id)

    def adopt_inventory(
        self, inventory_id: str, agent: str, agent_session_id: str
    ) -> dict[str, Any]:
        return self._d._inventory_adopt(inventory_id, agent, agent_session_id)

    async def adopt_binding(self, agent: str, agent_session_id: str) -> dict[str, Any]:
        return await self._d._adopt_binding(agent, agent_session_id)

    async def disk_read(
        self, agent: str, agent_session_id: str, cursor: dict[str, Any] | None, budget: int
    ) -> dict[str, Any]:
        return await self._d._disk_read(agent, agent_session_id, cursor, budget)

    async def written(self, agent: str, path: str) -> dict[str, Any]:
        adapter = self._d.adapters.get(agent)
        if adapter is None:
            raise OperationUnavailable(f"no agent {agent!r}")
        return await asyncio.to_thread(_written_of, adapter, path)

    async def resume(
        self,
        session_id: str,
        model: str | None = None,
        effort: str | None = None,
        caller: str | None = None,
    ) -> dict[str, Any]:
        params = {"sessionId": session_id, "model": model, "effort": effort}
        return await self._d._rpc_session_resume(params, None, extension_caller=caller)

    def fold_name(self, text: str, session_id: str | None) -> str | None:
        return self._d.store.folded_name(text, session_id)

    def name_sources(self, session_id: str) -> list[dict[str, str]]:
        row = self._d.store.get(session_id)
        return [{"source": s, "text": t} for s, t in self._d._name_sources(row)]

    async def transcript_of(self, session_id: str) -> tuple[Any, str]:
        row = self._d.store.resolve(session_id)
        return await asyncio.to_thread(self._d._transcript_of_row, row)

    def transcript_held(self, session_id: str) -> tuple[Any, str]:
        """On the loop: a read path not held yet is looked for in a task, and this raises for it."""
        return self._d._held_transcript_of_row(self._d.store.resolve(session_id))

    def model(self, log: Callable[[str, Any], None] | None = None) -> _Model | None:
        inference = self._d.inference
        if inference is None:
            return None
        return _Model(inference.complete, render_updates, measured=inference.measured, log=log)

    def log_model_call(self, kind: str, measured: Any) -> None:
        cost, ms = measured
        self._d.store.add_history_call(kind, cost, ms, time.time(), keep=CALLS_KEPT)

    def artifacts(self, session_id: str | None, status: Any) -> list[dict[str, Any]]:
        return [
            _artifact(r) for r in self._d.store.list_artifacts(session_id=session_id, status=status)
        ]

    def artifact(self, artifact_id: int) -> dict[str, Any] | None:
        with contextlib.suppress(UnknownArtifact):
            return _artifact(self._d.store.get_artifact(artifact_id))
        return None

    def describe_artifact(self, artifact_id: int, text: str | None) -> dict[str, Any]:
        row = self._d.store.set_artifact_description(artifact_id, text)
        self._d._artifacts_changed(row.session_id)
        return _artifact(row)

    async def prompt(
        self,
        session_id: str,
        text: str,
        *,
        extension: str,
        sender: str | None,
        hop: int,
        if_idle: bool,
        wake: bool,
        wake_note: str | None,
        channel: bool,
        queue: bool,
        queue_only_channel: bool,
        origin: Origin | None = None,
        rule: str | None = None,
    ) -> dict[str, Any]:
        return await self._d.extension_prompt(
            session_id,
            text,
            extension=extension,
            sender=sender,
            hop=hop,
            if_idle=if_idle,
            wake=wake,
            wake_note=wake_note,
            channel=channel,
            queue=queue,
            queue_only_channel=queue_only_channel,
            origin=origin,
            rule=rule,
        )

    async def stop(self, session_id: str, *, extension: str, if_idle: bool) -> dict[str, Any]:
        return await self._d.extension_stop(session_id, extension, if_idle=if_idle)

    async def cancel(self, session_id: str, *, extension: str, request_id: str) -> dict[str, Any]:
        return await self._d.extension_cancel(session_id, extension, request_id)

    def turn(self, session_id: str) -> dict[str, Any] | None:
        return self._d.extension_turn(session_id)

    def turns(self) -> list[dict[str, Any]]:
        return self._d.extension_turns()

    def session_brief(self, active_since: float | None, ids: list[str]) -> list[dict[str, Any]]:
        return self._d.extension_session_brief(active_since, ids)

    def ask(self, ask_id: str) -> dict[str, Any] | None:
        try:
            row = self._d.store.resolve_ask(ask_id)
        except UnknownAsk, AmbiguousAskPrefix:
            return None
        return _ask_detail(row) if row.ask_id == ask_id else None

    def pending_asks(self) -> list[dict[str, Any]]:
        return [_ask_detail(a) for a in self._d.store.pending_asks()]

    def task(self, handle: str) -> dict[str, Any] | None:
        try:
            return _task(self._d.store.resolve_task(handle))
        except UnknownTask, AmbiguousTaskPrefix:
            return None

    def tasks(self) -> list[dict[str, Any]]:
        return [_task(t) for t in self._d.store.list_tasks()]

    def archive(self, session_id: str, archived: bool) -> None:
        self._d.store.set_session_archived(session_id, time.time() if archived else None)

    def forget(self, session_id: str) -> dict[str, Any]:
        try:
            return self._d._forget(session_id)
        except OperationUnavailable as exc:
            raise ValueError(str(exc)) from None

    def act_on_ask(self, ask_id: str, answers: Any, *, rule: str) -> dict[str, Any]:
        """Core, not only the extension, checks the switch (ADR 0006)."""
        if not self._d._assistant_acting():
            return {
                "answered": False,
                "refused": "acting-off",
                "reason": "acting for the human is off (assistantActing): only the human"
                " answers this ask",
                "askId": ask_id,
            }
        return self._d.asks.act(ask_id, answers, rule=rule)

    def agent(self, name: str) -> Any | None:
        return self._d.adapters.get(name)

    def agent_names(self) -> list[str]:
        return list(self._d.adapters)

    def models_seen(self, agent: str, catalog: ModelCatalog) -> None:
        self._d.models.seen(agent, catalog)

    async def create(
        self,
        agent: str,
        *,
        extension: str,
        cwd: str | None,
        name: str,
        model: str | None,
        standing: str | None,
        task: str | None,
        fixed_name: bool,
        effort: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
        sender: str | None = None,
        fork_of: str | None = None,
        started_by: str | None = None,
        indexed: bool = True,
    ) -> dict[str, Any]:
        return await self._d.extension_create(
            agent,
            extension=extension,
            cwd=cwd,
            name=name,
            model=model,
            standing=standing,
            task=task,
            fixed_name=fixed_name,
            effort=effort,
            mode=mode,
            prompt=prompt,
            sender=sender,
            fork_of=fork_of,
            started_by=started_by,
            indexed=indexed,
        )


def _inventory_row(rows: Any, agent: str, agent_session_id: str) -> Any:
    """The inventory row of one agent session, or None. `rows`: (agent, row) pairs."""
    return next(
        (row for kind, row in rows if kind == agent and row.agent_session_id == agent_session_id),
        None,
    )


class _FeedCore:
    """What the message feed may reach in the daemon."""

    def __init__(self, daemon: Daemon) -> None:
        self._d = daemon
        self.store = daemon.store

    def session(self, session_id: str) -> Any:
        with contextlib.suppress(UnknownSession):
            return self.store.get(session_id)
        return None

    async def transcript(self, session_id: str) -> tuple[Any, str] | None:
        row = self.session(session_id)
        if row is None or row.agent_type not in self._d.adapters:
            return None
        adapter = self._d.adapters[row.agent_type]
        transcript, path = await asyncio.to_thread(_locate_files, adapter, row)
        if transcript and not row.transcript_path:
            self.store.set_transcript(session_id, transcript)
        return (adapter, path) if path else None

    async def turn_starts(self, session_id: str) -> list[int]:
        """Scanned first, so a turn that just ended is there."""
        adapter, path = (await self.transcript(session_id)) or (None, None)
        if adapter is not None:
            with contextlib.suppress(FileNotFoundError):
                live = session_id in self.live() or self._d.turns.holds_live(session_id)
                await self._d.turns.scan(session_id, adapter, path, live=live)
        return [t["start_offset"] for t in self.store.turns(session_id)]

    def live(self) -> set[str]:
        return self._d.live_sessions()


def _read_key(row: Any) -> tuple[str, str | None]:
    """The key of a session's read path: its agent, and the agent's session id."""
    return (row.agent_type, row.agent_session_id)


def _transcript_of(adapter: Any, row: Any) -> str | None:
    """The row's transcript, else the one its agent names for the agent session (read only)."""
    if row.transcript_path:
        return row.transcript_path
    if adapter is None or not row.agent_session_id or adapter.transcript_for is None:
        return None
    return adapter.transcript_for(row.agent_session_id) or None


def _store_of(adapter: Any, row: Any) -> str | None:
    """The store the agent keeps for the session (a created Cursor chat has no transcript)."""
    if adapter is None or not row.agent_session_id or adapter.read_path_for is None:
        return None
    return adapter.read_path_for(row.agent_session_id)


def _read_on_disk(
    adapter: Any, found: Any, cursor: dict[str, Any] | None, budget: int
) -> tuple[str | None, Any]:
    """The path and one read of an On disk session. The store lookup and the read are file I/O,
    so they run off the loop."""
    path = found.path or _store_of(adapter, found)
    if path is None:
        return None, None
    return path, adapter.read_session(path, Cursor(**cursor) if cursor else None, budget)


def _locate_files(adapter: Any, row: Any) -> tuple[str | None, str | None]:
    """The row's transcript and its read path: the transcript, else the agent's store. Reads the
    agent's files: runs off the loop."""
    transcript = _transcript_of(adapter, row)
    return transcript, transcript or _store_of(adapter, row)


@contextlib.contextmanager
def _transcript_must_exist(row: Any, path: str) -> Iterator[None]:
    """A read that finds the session's own file missing is a refusal, not an internal error
    (#844). The adapter decides what it needs: a Cursor chat reads its store in its place."""
    try:
        yield
    except FileNotFoundError as exc:
        if exc.filename != path:
            raise
        raise OperationUnavailable(
            f"session {row.session_id}: its transcript is gone or not written yet ({path}),"
            " so there is nothing to read"
        ) from exc


def _position_or_bytes(adapter: Any, path: str | None, transcript: str | None) -> int | None:
    """The store's position for `path` when the adapter reads one, else the transcript's bytes."""
    if path and (position := adapter.journal_position(path)) is not None:
        return position
    try:
        return os.path.getsize(transcript) if transcript else None
    except OSError:
        return None


def _budgeted(adapter: Any, path: str) -> bool:
    """Whether a replay's budget counts bytes: a path the adapter reads as a store, whose
    positions are turn offsets (`journal_position`), does not."""
    return adapter.journal_position is None or adapter.journal_position(path) is None


def _replay_size(adapter: Any, path: str, size: int) -> tuple[int, bool]:
    """Where a replay reads to, and whether its budget counts bytes. A journal size that is no
    store position is an older hage's byte size: the whole store is read (#868)."""
    budgeted = _budgeted(adapter, path)
    if not budgeted and adapter.journal_legacy is not None and adapter.journal_legacy(size):
        return sys.maxsize, False
    return size, budgeted


def _resume_refused(adapter: Any, row: Any) -> str | None:
    refuse = adapter.refuse_resume
    if refuse is None or row.agent_session_id is None:
        return None
    # A pane's agent is the user's process, never hage's own session.
    origin = "foreign" if row.runs_in == "pane" else row.origin
    return refuse(row.agent_session_id, row.transcript_path, origin)


def _has_conversation(adapter: Any, row: Any, on_disk: dict[str, set[str]] | None) -> bool:
    """`has_conversation`, or with `on_disk` one walk of the agent's records for every row
    (#543): a lookup by id globs every project folder, which a list call made for each row."""
    walk = adapter.conversation_ids
    if on_disk is None or walk is None:
        return adapter.has_conversation(row.agent_session_id, row.transcript_path)
    if row.transcript_path and os.path.isfile(row.transcript_path):
        return True
    if row.agent_type not in on_disk:
        on_disk[row.agent_type] = walk()
    return row.agent_session_id in on_disk[row.agent_type]


class Daemon:
    def __init__(
        self,
        paths: Paths,
        store: Store,
        adapters: dict[str, AgentAdapter],
        scan: Any = None,
        inference: Inference | None = None,
        is_directory: Callable[[str], bool] = os.path.isdir,
        pane_agents: Callable[[], Awaitable[dict[str, herdr.PaneAgent] | None]] | None = None,
        extension_builtins: Path | None = None,
        extension_agents: bool = False,
    ) -> None:
        self.paths = paths
        # Take the agents that adapter extensions register at the start; else `adapters`
        # is the whole registry (a test's fakes).
        self._extension_agents = extension_agents
        # The extension that registered each agent the daemon took.
        self._agent_extensions: dict[str, str] = {}
        # Agents whose adapter extension was off, failed or skipped at the start, each with
        # its status: not seen; their rows stay.
        self.agents_off: dict[str, str] = {}
        self.journal = Journal(paths.journals, self._journal_limit_bytes)
        # Per (transcript, journal start, from compaction): where the last replay read stopped,
        # and what of the transcript a replay can still send (`_replay_tail`).
        self._replay_scans: OrderedDict[
            tuple[str, int, bool], tuple[Cursor, list[dict[str, Any]]]
        ] = OrderedDict()
        # The read in flight for each key: views that open together share it, and it goes on
        # when the view that started it leaves.
        self._replay_reads: dict[tuple[str, int, bool], asyncio.Future[list[dict[str, Any]]]] = {}
        # The size a replay reads to and whether its budget counts bytes, per replay key (#868).
        self._replay_modes: OrderedDict[tuple[str, int, bool], tuple[int, bool]] = OrderedDict()
        # Each agent session's file hage reads (`_read_path`), with when it was looked up.
        self._read_paths: dict[tuple[str, str | None], tuple[str | None, float]] = {}
        self._looking: set[tuple[str, str | None]] = set()
        self._look_tasks: set[asyncio.Task[None]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        # A store-backed session's position, as `_fresh_size` read it off the loop (#869).
        self._sizes: dict[str, int | None] = {}
        self._size_locks: dict[str, asyncio.Lock] = {}
        self.is_directory = is_directory
        self.store = store
        self.adapters = adapters
        for adapter in adapters.values():
            adapter.hage_home = paths.home
        # Injected so the process table is a seam rather than an import. Reading it costs
        # a `ps` and an `lsof`, which is the one part of a sweep that is not the app's own.
        self.scan = scan or (
            lambda: discovery.sweep(a.process_signature for a in adapters.values())
        )
        self.live: dict[str, LiveSession] = {}
        self.started_at = time.time()
        # The turn ids `turn.ended` was told for, with a hash of the final text told.
        self._ended_turns: OrderedDict[str, int] = OrderedDict()
        # The newest turn hage started in each session, kept after it ends: its start time and
        # its store offset (the turn index has a driven session's turns only once scanned).
        self._last_turn: dict[str, tuple[float, int | None]] = {}
        self._turn_end_scans: set[asyncio.Task[None]] = set()
        self._fire_tasks: dict[str, asyncio.Task[None]] = {}
        self._turn_end_polls: dict[str, asyncio.Task[None]] = {}
        # Each session's errored turns still awaited for their store, oldest first: request id to
        # (deadline, the turn's pending end).
        self._awaited_errors: dict[str, dict[str, tuple[float, PendingEnd]]] = {}
        # The reported model of pane and foreign sessions, from their records (#599): one read
        # at a time behind the sweep, and the file mtime each session was last read at.
        self._reported_reads: asyncio.Task[None] | None = None
        self._records_read_at: dict[str, float] = {}
        self._server: asyncio.Server | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._replies: set[asyncio.Task[None]] = set()
        self._stopped = False
        self._lock_file: Any = None
        self._heartbeat: threading.Thread | None = None
        self._heartbeat_stop = threading.Event()
        self._last_heartbeat: float | None = None
        self._socket_id: tuple[int, int] | None = None
        # Set in serve() before the sweeper starts.
        self._stop_future: asyncio.Future[None]
        self._resuming: dict[str, asyncio.Lock] = {}
        # Explicit historical inventory. Scanning never adopts a session.
        self._inventory_id: str | None = None
        self._inventory_at: float | None = None
        self._inventory_scan: asyncio.Task[Any] | None = None
        # Re-derived every sweep, never stored: which adopted session each live process
        # belongs to. A stored pid would be a cached derivation over mutable state.
        self.live_pids: dict[str, int] = {}
        # The pid an agent's extension named for its session, for as long as it holds
        # its connection: the only route from a pi process to its session (#69).
        self.held_pids: dict[str, int] = {}
        # The pid a hook last named for a session's turn; outlives the hold while a shared writer claims it (#1073).
        self.hook_writers: dict[str, HookWriter] = {}
        # pid → (when, the agent caller found above it): a command makes several calls.
        self._parents: tuple[float, dict[int, int]] | None = None
        # Live agent processes the sweep saw but could not attribute to a session.
        # Counted and reported rather than dropped — "I can see three I cannot name" is
        # a true statement, and silence would read as "there are none".
        self.unattributed: dict[str, int] = {}
        # A session hage drives that a process outside hage's own tree also runs, as of
        # the last sweep: flagged, never stopped.
        self.second_writers: dict[str, int] = {}
        # As of the last sweep: sessions whose writer has no terminal of its own (a shared
        # daemon), and the terminal that shows a session it does not write (#385).
        self.no_terminal: set[str] = set()
        self.terminal_pids: dict[str, int] = {}
        # When each recognized agent process started, as of the last sweep (#798).
        self.pid_starts: dict[int, float] = {}
        self.swept_at: float | None = None
        # Herdr's agents by name, read while a pane session waits for its id; None: no Herdr.
        self.read_pane_agents = pane_agents
        self._pane_agents: dict[str, herdr.PaneAgent] | None = None
        self._sweeping = asyncio.Lock()
        self._sweeper: asyncio.Task[None] | None = None
        # Every pid in `live_pids` is watched: its exit is seen at the exit, not at the sweep.
        self.exits: ExitWatch | None = None
        self.end_wait = END_WAIT
        self._dialog_watcher: asyncio.Task[None] | None = None
        self._update_check: asyncio.Task[None] | None = None
        self._notices: dict[str, Any] = {}
        self._notice_refresh: asyncio.Task[None] | None = None
        self._read_warm: asyncio.Task[None] | None = None
        self._resumer: asyncio.Task[None] | None = None
        # `hage update` (#687): the drain holds new prompts; the marker says the restart was
        # an update's, and what it resumes.
        self.drain = hage_update.Drain()
        self._drain_watch: asyncio.Task[None] | None = None
        self.instance = uuid.uuid4().hex
        self._update_marker: dict[str, Any] | None = None
        # The extension connection each session holds, to send it a steer, and the replies
        # owed on those sends, by request id.
        self._held_sends: dict[str, Any] = {}
        # Hook calls not read yet per agent type, and holds of a bound session not registered
        # yet: either may be the next turn of a process whose hold just dropped.
        self._unread_hooks: Counter[str] = Counter()
        self._unregistered_holds: Counter[str] = Counter()
        self._settle_waits: list[asyncio.Future[None]] = []
        # Live delivery through each held extension (#360).
        self._channels = Channels(store, self._transcript_size, self._turn_end)
        # Sessions with a channel send the agent has not answered yet: its turn has not started.
        self._channel_sends: set[str] = set()
        self._extension_replies: dict[str, asyncio.Future[Any]] = {}
        self._extension_calls = 0
        self._adopting = asyncio.Lock()
        self.turns = TurnIndex(store)
        self.turns.awaited_ends = self._awaited_ends
        self.turns.pending_settled = self._settle_awaited
        self.subagent_lists = SubagentLists()
        self.models = ModelCatalogs(store, self.adapters)
        self._branches_seen: dict[str, tuple[_StatKey, str | None]] = {}
        # session.list and the sweep read branches in threads, each for its own rows.
        self._branches_lock = threading.Lock()
        self._skills_seen: dict[str, tuple[_StatKey, list[dict[str, Any]]]] = {}
        self._skills_lock = threading.Lock()
        self._probed: dict[str, tuple[float, OperationUnavailable | None]] = {}
        # The world values each drawable row had at the last sweep, only to see a change (#733).
        self._world_seen: dict[str, tuple[Any, ...]] = {}
        self.missed_hints = MissedHints()
        self._plans_seen: dict[str, tuple[_StatKey, dict[str, Any] | None]] = {}
        self.history = HistoryText(inference, store, read_bytes=self._history_read_bytes)
        self.turns.after_live_scan = self._history_on_sweep
        self.turns.on_turn = self._transcript_turn
        self.turns.tells_quietly = self._store_wrote
        self.turns.before_tell = self._fresh_size
        self.inference = inference
        self.extensions = ExtensionHost(
            paths, core=_ExtensionCore(self), builtins=extension_builtins
        )
        if extension_agents:
            self.extensions.core_agents = frozenset(adapters)
        self.feed = MessageFeed(self.extensions, _FeedCore(self))
        self.extensions.feed = self.feed
        self.asks = Asks(
            store,
            adapters,
            paths.home,
            drives=self._drives,
            driving=lambda session_id: session_id in self.live,
            session_for_hook=self._session_for_hook,
            agent_pid_seen=self._agent_pid_seen,
            watch_asker=self._watch_asker,
            stream=self._ask_stream,
        )
        store.observe = self.extensions.notify

    @classmethod
    def create(cls, paths: Paths | None = None) -> Daemon:
        paths = (paths or Paths.resolve()).ensure()
        inference = inference_from_env(is_default_home(paths.home))
        store = Store.open(paths.db, migrate=False)
        return cls(paths, store, {}, inference=inference, extension_agents=True)

    # -- lifecycle -------------------------------------------------------

    def acquire_lock(self) -> None:
        """Exclusive flock. Two daemons would mean two gates over one fleet."""
        fd = self.paths.lock.open("a+")
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fd.close()
            raise DaemonAlreadyRunning(str(self.paths.lock)) from exc
        # Read before the pid write below resets the mtime.
        stat = os.fstat(fd.fileno())
        self._last_heartbeat = stat.st_mtime if stat.st_size else None
        fd.seek(0)
        fd.truncate()
        fd.write(str(os.getpid()))
        fd.flush()
        self._lock_file = fd
        self._heartbeat = threading.Thread(
            target=self._heartbeat_forever, name="hage-heartbeat", daemon=True
        )
        self._heartbeat.start()

    @property
    def holds_lock(self) -> bool:
        return self._lock_file is not None

    def release_lock(self) -> None:
        """Held by an open file description, not by the process, so a daemon that
        stops without exiting must hand it back or nothing can take its place."""
        if self._lock_file is None:
            return
        self._heartbeat_stop.set()
        if self._heartbeat is not None:
            self._heartbeat.join(1.0)
        with contextlib.suppress(Exception):
            fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(Exception):
            self._lock_file.close()
        self._lock_file = None

    def _load_agents(self) -> None:
        """The first load of the extensions gives the daemon its agents, until it stops: a
        reload or the off switch of an adapter extension needs a restart."""
        if self._extension_agents:
            every = agent_registry.load(self.extensions, dict(self.adapters))
            self.adapters.clear()
            self.adapters.update(every)
            for adapter in self.adapters.values():
                adapter.hage_home = self.paths.home
        else:
            self.extensions.load()
        self._agent_extensions = (
            {name: a.ext for name, a in self.extensions.agents().items()}
            if self._extension_agents
            else {}
        )
        self.agents_off = {
            name: r.status
            for r in self.extensions.current.rows
            if r.status in ("off", "failed", "skipped") and r.manifest
            for name in r.manifest.agents
            if name not in self.adapters
        }
        self.extensions.pin_agents()

    def reconcile(self) -> list[str]:
        """Re-adopt what the last daemon left behind. The agents died with it, so a row
        still claiming `alive` is a session whose exit nobody watched."""
        orphans = self.store.reconcile_orphans(crashed_by=self._crashed_by())
        if orphans:
            log.info("re-adopted %d session(s) left by a previous daemon", len(orphans))
        return [r.session_id for r in orphans]

    def _crashed_by(self) -> float:
        """A crash came before the next heartbeat, at most two intervals after the last one."""
        now = time.time()
        if self._last_heartbeat is None:
            return now
        return min(now, self._last_heartbeat + 2 * HEARTBEAT_INTERVAL)

    def _touch_lock(self) -> None:
        with contextlib.suppress(OSError):
            os.utime(self.paths.lock)

    def _heartbeat_forever(self) -> None:
        while not self._heartbeat_stop.is_set():
            self._touch_lock()
            self._heartbeat_stop.wait(HEARTBEAT_INTERVAL)

    async def serve(self, on_locked: Callable[[], Any] | None = None) -> None:
        self.acquire_lock()
        if on_locked is not None:
            on_locked()
        _raise_open_file_limit()
        try:
            migration = self.store.migrate()
        except StoreTooNew as exc:
            log.error("%s", exc)
            self.release_lock()
            raise
        if migration is not None:
            log.info(
                "store migrated from version %d to %d (backup: %s)",
                migration.from_version,
                migration.to_version,
                migration.backup or "none",
            )
        if self.inference is None:
            log.warning("model summaries are off (HAGE_INFERENCE=on turns them on)")
        _move_handoff_settings(self.paths.settings)
        _move_max_hops_settings(self.paths.settings)
        self._update_marker = hage_update.read_marker(self.paths)
        # Before the reconcile: the sessions it ends are core events too.
        self._loop = asyncio.get_running_loop()
        self.extensions.start(self._loop)
        self._load_agents()
        orphans = set(self.reconcile())
        # The agents died with the last daemon, mid-turn or not.
        for sid in {e["sessionId"] for e in self.journal.end_open_turns()} & orphans:
            self.store.set_interrupted(sid, {**self.store.get(sid).interrupted, "turnCut": True})
        await self._continued_elsewhere()
        # Safe now: holding the lock means no live daemon owns this socket.
        with contextlib.suppress(FileNotFoundError):
            self.paths.socket.unlink()
        self._notices = await asyncio.to_thread(self._compute_notices)
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self.paths.socket), limit=jsonrpc.STREAM_LIMIT
        )
        self.paths.socket.chmod(0o600)
        self._socket_id = _file_id(self.paths.socket)
        log.info("listening on %s", self.paths.socket)
        self._report_hooks()
        self._report_control()
        self.models.refresh_installed()
        self._sweeper = asyncio.create_task(self._sweep_forever())
        self._update_check = asyncio.create_task(update_check.watch(self.paths))
        self._notice_refresh = asyncio.create_task(self._refresh_notices_forever())
        self._read_warm = asyncio.create_task(self._warm_all_read_paths())
        self.exits = ExitWatch(self._pid_exited)
        self._dialog_watcher = asyncio.create_task(self.asks.watch_dialogs_forever())
        if (
            self._update_marker is not None
            or self._resume_interrupted_setting()
            or self.store.held_prompts()
        ):
            self._resumer = asyncio.create_task(self._resume_at_start())
        # Neither `async with self._server` nor `serve_forever()`: on cancel both wait for
        # every client to hang up, and a hook shim with an open ask waits for us.
        loop = asyncio.get_running_loop()
        stop = self._stop_future = loop.create_future()
        # `kill` is how a daemon is stopped; without this it dies before `shutdown` runs.
        loop.add_signal_handler(signal.SIGTERM, lambda: stop.done() or stop.set_result(None))
        try:
            await stop
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
            await self.shutdown()

    async def shutdown(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        # Before the first await: a system stop ends the agents too, and their exits and lost
        # connections must not decide which sessions the stop ended or which turns it cut.
        cuts = {
            live.session_id: bool(live.turns)
            for live in self.live.values()
            if live.agent is not None
        }
        for session_id, cut in cuts.items():
            with contextlib.suppress(Exception):
                self.store.set_interrupted(session_id, {"at": time.time(), "turnCut": cut})
        # Every open ask, hook, gate or observed, loses its route here. Recorded first, so
        # the agent exits that follow cannot record a cause other than the stop.
        # A gate too: an ACP connection that closes waits on its parked handler.
        self.asks.close_all("the daemon stopped while this ask was open")
        if self._replies:
            await asyncio.wait(set(self._replies), timeout=REPLY_GRACE)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(REPLY_GRACE):
                while self.asks.gates_open():
                    await asyncio.sleep(0.01)
        for task in (
            self._sweeper,
            self._dialog_watcher,
            self._update_check,
            self._notice_refresh,
            self._read_warm,
            self._resumer,
            self._drain_watch,
            self._inventory_scan,
            self._reported_reads,
            *self._turn_end_scans,
        ):
            if task is not None:
                task.cancel()
        looks = tuple(self._look_tasks)
        for task in looks:
            task.cancel()
        await asyncio.gather(*looks, return_exceptions=True)
        self._sweeper = self._dialog_watcher = self._update_check = self._notice_refresh = None
        self._read_warm = None
        self._resumer = self._drain_watch = None
        if self.exits is not None:
            self.exits.close()
            self.exits = None
        await self.models.close()
        await self.turns.close()
        await self.feed.close()
        await self.extensions.close()
        for adapter in self.adapters.values():
            await adapter.close()
        await self.history.close()

        async def stop_session(live: LiveSession) -> None:
            if live.agent is not None:
                try:
                    with contextlib.suppress(Exception):
                        await live.agent.stop()
                finally:
                    # Dated when the stop returns: a cancelled turn can take a while to end.
                    with contextlib.suppress(Exception):
                        self.store.set_interrupted(
                            live.session_id,
                            {
                                "at": time.time(),
                                "turnCut": cuts.get(live.session_id, bool(live.turns)),
                            },
                        )
            live.close_watchers()

        await asyncio.gather(
            *(stop_session(live) for live in list(self.live.values())), return_exceptions=True
        )
        if self._server is not None:
            await close_server(self._server, asyncio.get_running_loop())
            self._server = None
        for writer in list(self._clients):
            writer.close()
        self.release_lock()

    # -- discovery ---------------------------------------------------------

    def _socket_is_ours(self) -> bool:
        """False once the path is gone or names another socket: no client can reach this daemon."""
        try:
            return _file_id(self.paths.socket) == self._socket_id
        except FileNotFoundError:
            return False

    async def _sweep_forever(self) -> None:
        while True:
            # Sleeps first: a daemon that blocked its own startup on an `lsof` would
            # make every first CLI call wait for the fleet to be counted.
            await asyncio.sleep(SWEEP_INTERVAL)
            if not self._socket_is_ours():
                log.info("the socket file %s is gone; the daemon stops", self.paths.socket)
                if not self._stop_future.done():
                    self._stop_future.set_result(None)
                return
            try:
                await self.sweep()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a sweep that fails must not kill the daemon
                log.exception("sweep failed")

    def _compute_notices(self) -> dict[str, Any]:
        return {
            "versionMismatch": version_check.mismatch(
                version_check.RUNNING, version_check.LOADED_AT
            ),
            "updateNotice": update_check.notice(self.paths),
        }

    async def _refresh_notices(self) -> None:
        self._notices = await asyncio.to_thread(self._compute_notices)

    async def _refresh_notices_forever(self) -> None:
        while True:
            await asyncio.sleep(NOTICE_REFRESH)
            try:
                await self._refresh_notices()
            except Exception:  # noqa: BLE001 - a failed check must not kill the daemon
                log.exception("version and update notice check failed")

    def live_sessions(self) -> set[str]:
        """Driven, or with a process the last sweep saw or a pane holds."""
        return set(self.live) | set(self.live_pids) | set(self.held_pids)

    def _is_live(self, session_id: str) -> bool:
        return session_id in self.live or self._pid_of(session_id) is not None

    def _live(self, session_id: str, pid: int) -> None:
        self.live_pids[session_id] = pid
        if self.exits is not None:
            self.exits.watch(pid)
        self._resumed_elsewhere(session_id, pid)

    def _resumed_elsewhere(self, session_id: str, pid: int) -> None:
        """A process started after a daemon stop has resumed the conversation, so the stop's
        mark has nothing left to resume. An older one is the stopped agent still exiting."""
        started = self.pid_starts.get(pid)
        with contextlib.suppress(UnknownSession):
            mark = self.store.get(session_id).interrupted
            # `started` comes from `ps` etime: whole seconds, so up to 1 s early.
            if mark and started is not None and started > mark["at"] - 1:
                self.store.set_interrupted(session_id, None)

    async def _continued_elsewhere(self) -> None:
        rows = [
            row
            for row in self.store.interrupted()
            if row.session_id not in self.live and row.session_id not in self.live_pids
        ]
        if not rows:
            return
        for session_id in await asyncio.to_thread(self._written_after_stop, rows):
            with contextlib.suppress(UnknownSession):
                if self.store.get(session_id).interrupted and session_id not in self.live:
                    self.store.set_interrupted(session_id, None)

    def _written_after_stop(self, rows: list[Any]) -> list[str]:
        written = []
        for row in rows:
            adapter = self.adapters.get(row.agent_type)
            try:
                path = self._read_path(row) if adapter is not None else None
                if not path:
                    continue
                mtime = _written_at(adapter, path)
                linger = adapter.resume_linger
            except OSError:
                continue
            except Exception as exc:  # noqa: BLE001 - one adapter must not stop a start or a sweep
                log.warning("session %s: its conversation was not found: %r", row.session_id, exc)
                continue
            if mtime is not None and mtime > row.interrupted["at"] + linger + STOP_WRITE_GRACE:
                written.append(row.session_id)
        return written

    def _pid_exited(self, pid: int) -> None:
        for session_id, known in list(self.live_pids.items()):
            if known == pid:
                self.live_pids.pop(session_id, None)
                if session_id in self.held_pids:
                    continue
                self._process_ended(session_id)
                with contextlib.suppress(UnknownSession):
                    agent_type = self.store.get(session_id).agent_type
                    self.asks.process_gone(session_id, agent_type, pid)
        self.asks.asker_gone(pid)

    def _watch_asker(self, pid: int) -> None:
        if self.exits is not None:
            self.exits.watch(pid)

    def _agent_pid_seen(self, session_id: str, pid: int) -> None:
        if session_id not in self.live_pids:
            self._live(session_id, pid)

    def _process_ended(self, session_id: str) -> None:
        """A live process hage saw is gone. A row nothing marks is still `session.ended`."""
        self._ended_elsewhere(session_id)
        with contextlib.suppress(UnknownSession):
            row = self.store.get(session_id)
            if row.exited_at is None:
                self.extensions.notify(
                    "session.ended",
                    {
                        "sessionId": session_id,
                        "liveness": self._liveness(row)[0],
                        "reason": "its process ended",
                    },
                )

    def _ended_elsewhere(self, session_id: str) -> None:
        """A pane's process ended: from now hage may resume the session (#160)."""
        with contextlib.suppress(UnknownSession):
            row = self.store.get(session_id)
            if row.runs_in == "pane" and row.exited_at is None and not self._drives(row):
                self.store.mark_exited(
                    session_id,
                    liveness="unknown",
                    reason="its pane process ended",
                    exited_at=time.time(),
                )

    def _pid_of(self, session_id: str) -> int | None:
        return self.held_pids.get(session_id) or self.live_pids.get(session_id)

    def _shared_writer(self, session_id: str) -> bool:
        """Live, written by a process with no terminal of its own (#385)."""
        return session_id in self.no_terminal and session_id in self.live_pids

    def _no_known_terminal(self, session_id: str) -> bool:
        """A shared writer's session that no known terminal shows."""
        return self._shared_writer(session_id) and session_id not in self.terminal_pids

    async def sweep(self, since: float | None = None) -> dict[str, Any]:
        """Find agents the app never started: the live ones, and the recently active.

        Two passes that answer different questions. The process table says what is
        *running now* — the only liveness that is a fact. The file trees say what *ran*,
        which is where an unread result lives. Neither alone is the fleet.

        The scan runs off the event loop because `ps`, `lsof` and thousands of `stat`s
        are slow; the store stays on it, because a SQLite connection belongs to the
        thread that made it.
        """
        async with self._sweeping:
            now = time.time()
            dropped = await self._forget_gone_read_paths(list(self._read_paths))
            if dropped:
                await self._warm_read_paths(
                    [r for r in self.store.list() if _read_key(r) in dropped]
                )
            await self._settle_panes(now)
            cutoff = None if since == 0 else now - (since if since is not None else DEFAULT_SINCE)
            scanned = await asyncio.get_running_loop().run_in_executor(None, self._scan, cutoff)
            adopted: list[str] = []
            roots = self._matching_roots()
            # Without a read of the process table no process is known to be gone, so the
            # pid-based steps keep what the last read said.
            read = scanned["read"]
            live = self._recognize_running(scanned, now, adopted, roots) if read else {}
            for agent_type, found in scanned["enumerated"]:
                self._adopt(agent_type, found, now, adopted, roots)
            if read:
                await self._reconcile_running(live, scanned)
            else:
                live = dict(self.live_pids)
            self.swept_at = now
            self.extensions.notify(
                "sweep.done", {"adopted": adopted, "live": len(live), "sweptAt": now}
            )
            live_now = set(live) | set(self.live)
            self.turns.sweep(await self._turn_targets(live_now), live_now)
            self._read_reported_models()
            self.feed.tick(self.live_sessions())
            # Last: its await lets a pid exit land, and the steps above use this sweep's scan.
            await self._hint_world_changes(now)
            if adopted:
                log.info("adopted %d foreign session(s)", len(adopted))
            return {
                "adopted": adopted,
                "read": read,
                "live": len(live),
                "unattributed": self.unattributed,
                "sweptAt": now,
                "since": cutoff,
            }

    def _recognize_running(
        self, scanned: dict[str, Any], now: float, adopted: list[str], roots: dict[str, list[str]]
    ) -> dict[str, int]:
        """Adopts the sessions of the processes `ps` listed. Returns those that run and are
        not a second writer; sets the other writers, and the terminal each one shows."""
        live: dict[str, int] = {}
        second: dict[str, int] = {}
        no_terminal: set[str] = set()
        terminal_pids: dict[str, int] = {}
        shared_claims: set[str] = set()
        own_claims: dict[str, int] = {}
        for agent_type, found, pid in scanned["recognized"]:
            row = self._adopt(agent_type, found, now, adopted, roots)
            if row is None:
                continue
            shared = found.terminal == "none"
            if shared:
                shared_claims.add(row.session_id)
            elif found.terminal == "own" and self.adapters[agent_type].own_terminal_beats_shared:
                own_claims[row.session_id] = pid
            if found.terminal == "view":
                terminal_pids[row.session_id] = pid
            elif self._drives(row) and pid not in scanned["own"]:
                second[row.session_id] = pid
            elif shared and self._named_elsewhere(row.session_id, pid, found.last_activity_at):
                continue
            else:
                live[row.session_id] = pid
                if shared:
                    no_terminal.add(row.session_id)
        for session_id, pid in own_claims.items():
            if session_id in no_terminal:
                live[session_id] = pid
                no_terminal.discard(session_id)
        self.hook_writers = {
            s: p for s, p in self.hook_writers.items() if s in shared_claims or s in self.held_pids
        }
        self.second_writers = second
        self.no_terminal, self.terminal_pids = no_terminal, terminal_pids
        self.pid_starts = scanned["starts"]
        return live

    def _named_elsewhere(self, session_id: str, pid: int, activity_at: float) -> bool:
        named = self.hook_writers.get(session_id)
        return (
            named is not None
            and named.pid != pid
            and (named.gone_at is None or activity_at <= named.gone_at)
        )

    async def _reconcile_running(self, live: dict[str, int], scanned: dict[str, Any]) -> None:
        for r in self.store.list():
            # A transcript is written only after the process started.
            gone = r.session_id in self.live_pids or r.transcript_path
            if gone and r.session_id not in live and r.session_id not in self.held_pids:
                if r.session_id in self.live_pids:
                    self._process_ended(r.session_id)
                else:
                    self._ended_elsewhere(r.session_id)
        self.live_pids = {}
        for session_id, pid in live.items():
            self._live(session_id, pid)
        await self._continued_elsewhere()
        # A process below the daemon is tracked, or a helper of one that is (#418).
        known = set(self.held_pids.values()) | scanned["own"]
        self.unattributed = {}
        for agent_type, pid in scanned["unattributed"]:
            if pid not in known:
                self.unattributed[agent_type] = self.unattributed.get(agent_type, 0) + 1

    def _scan(self, cutoff: float | None) -> dict[str, Any]:
        """Everything that touches the world and nothing that touches the store."""
        recognized: list[tuple[str, Any, int]] = []
        unattributed: list[tuple[str, int]] = []
        starts: dict[int, float] = {}
        listed = self.scan()
        handles = [] if listed is None else list(listed)

        for handle in handles:
            for agent_type, adapter in self.adapters.items():
                try:
                    found = sessions_held(adapter, handle)
                except Exception:  # noqa: BLE001
                    log.exception("%s failed to recognize pid %s", agent_type, handle.pid)
                    continue
                if found:
                    recognized += [(agent_type, f, handle.pid) for f in found]
                    if handle.started_at is not None:
                        starts[handle.pid] = handle.started_at
                    break
            else:
                agent_type = self._looks_like_an_agent(handle)
                if agent_type:
                    unattributed.append((agent_type, handle.pid))

        enumerated: list[tuple[str, Any]] = []
        for agent_type, adapter in self.adapters.items():
            try:
                enumerated.extend((agent_type, f) for f in adapter.enumerate_sessions(cutoff))
            except Exception:  # noqa: BLE001
                log.exception("%s failed to enumerate sessions", agent_type)
        return {
            "read": listed is not None,
            "recognized": recognized,
            "enumerated": enumerated,
            "unattributed": unattributed,
            "starts": starts,
            "own": _descendants(os.getpid(), {h.pid: h.ppid for h in handles}),
        }

    def _looks_like_an_agent(self, handle: Any) -> str | None:
        """A process no adapter claimed. Only named where the argv is unambiguous — a
        guess here would inflate the count with unrelated processes."""
        for agent_type, adapter in self.adapters.items():
            if adapter.process_signature.matches(handle):
                return agent_type
        return None

    def _adopt(
        self,
        agent_type: str,
        found: Any,
        now: float,
        adopted: list[str],
        roots: dict[str, list[str]] | None = None,
    ) -> Any:
        """Idempotent: a session already known — adopted before, or created by the app —
        has its activity refreshed and is not adopted twice. Its transcript is attached
        once there is one, and replaced only when that file is gone: two files can name
        one session, and the row must not flip between them.

        A session someone forgot stays forgotten. Without that, `forget` would be undone
        by the next sweep a minute later, which is not an opinion but a delay.
        """
        if self._owned_elsewhere(agent_type, found.agent_session_id):
            return None
        existing = self.store.find_binding(agent_type, found.agent_session_id)
        if existing is not None:
            activity = found.last_activity_at
            if self.adapters.get(agent_type, NO_ADAPTER).member_written_at is not None:
                # A hook stamps a member's activity at its own time, newer than the store's.
                activity = max(activity or 0.0, existing.last_activity_at or 0.0)
            if activity and activity != existing.last_activity_at:
                self.store.set_activity(existing.session_id, activity)
            if found.path and not _still_there(existing.transcript_path):
                self.store.set_transcript(existing.session_id, found.path)
            # Only an empty cwd is filled: one source (agy's summary) can arrive after adoption.
            if found.cwd and not existing.cwd:
                self.store.set_cwd(existing.session_id, found.cwd)
                row = self.store.get(existing.session_id)
                return row if row.task_assigned_by else self._file_by_rule(row, now, roots)
            return existing
        if self.store.is_entombed(agent_type, found.agent_session_id):
            return None
        waiting = self._waiting_pane(
            agent_type, found.cwd, {found.agent_session_id, found.path}, by_folder=False
        )
        if waiting is not None:
            return self._bind_pane(waiting, found.agent_session_id, found.path)
        row = self.store.adopt(
            session_id=new_session_id(),
            agent_type=agent_type,
            agent_session_id=found.agent_session_id,
            cwd=found.cwd,
            transcript_path=found.path,
            last_activity_at=found.last_activity_at,
            discovered_at=now,
        )
        adopted.append(row.session_id)
        return self._file_by_rule(row, now, roots)

    def _claim(self, agent_type: str, agent_session_id: str) -> None:
        ledger.claim(self.paths.ledger, agent_type, agent_session_id, self.paths.home)

    def _owned_elsewhere(self, agent_type: str, agent_session_id: str) -> str | None:
        """The home of the other daemon that created this session, if one did.

        A row adopted as foreign before that daemon wrote its claim is removed with no
        tombstone: it was never foreign, and nobody chose to forget it.
        """
        owner = ledger.owner(self.paths.ledger, agent_type, agent_session_id)
        if owner is None or owner == str(self.paths.home.expanduser().resolve()):
            return None
        row = self.store.find_binding(agent_type, agent_session_id)
        if row is not None and row.origin == "foreign":
            self._drop_read_path(row.session_id)
            self.store.remove(row.session_id)
            self.live_pids.pop(row.session_id, None)
            log.info(
                "removed %s: session %s belongs to the hage daemon in %s",
                row.session_id,
                agent_session_id,
                owner,
            )
        return owner

    def _matching_roots(self) -> dict[str, list[str]]:
        """An archived task stops collecting. Archiving says someone is done looking at
        this, and filing fresh sessions into it would put it back on their screen."""
        return {
            t.task_id: t.roots for t in self.store.list_tasks() if t.roots and t.archived_at is None
        }

    def _file_by_rule(self, row: Any, now: float, roots: dict[str, list[str]] | None = None) -> Any:
        """File a discovered session under a task whose declared root contains it.

        Recorded as `rule`, never as `human`: "this is where it belongs" and "this is
        where nothing contradicted" are different claims, and only one of them is
        somebody's.
        """
        if self.store.missing_references(row.session_id).get("task") is not None:
            return row
        if roots is None:
            roots = self._matching_roots()
        task_id = tasks.file_under(row.cwd, roots) if roots else None
        if task_id is None:
            return row
        return self.store.assign_session(row.session_id, task_id, by="rule", at=now)

    # -- connection handling ---------------------------------------------

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        lock = asyncio.Lock()
        sock = writer.get_extra_info("socket")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)

        async def send(payload: bytes) -> None:
            async with lock:
                if writer.is_closing():
                    raise ClientGone(send)
                try:
                    writer.write(payload)
                    await writer.drain()
                except ConnectionError as exc:
                    raise ClientGone(send) from exc

        tasks: set[asyncio.Task[None]] = set()
        self._clients.add(writer)
        try:
            while True:
                message = await jsonrpc.read_message(reader)
                if message is None:
                    break
                task = asyncio.create_task(self._dispatch(message, send))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                self._replies.add(task)
                task.add_done_callback(self._replies.discard)
        except ConnectionError, asyncio.IncompleteReadError:
            log.debug("a client left mid-read")
        finally:
            self._clients.discard(writer)
            for task in tasks:
                task.cancel()
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    async def _dispatch(self, message: dict[str, Any], send: Any) -> None:
        try:
            await self._answer(message, send)
        except ClientGone:
            log.info("a client left during %s", message.get("method"))

    async def _answer(self, message: dict[str, Any], send: Any) -> None:
        id_ = message.get("id")
        if "method" not in message:
            reply = self._extension_replies.get(str(id_))
            if reply is not None and not reply.done():
                reply.set_result(message.get("result"))
            return
        method = message.get("method", "")
        params = message.get("params") or {}
        handler = getattr(self, "_rpc_" + method.replace(".", "_"), None)
        if method.startswith("ext."):
            ext_id, _, name = method[4:].partition(".")

            async def handler(params: Any, send: Any) -> Any:
                if isinstance(params, dict):
                    params = {k: v for k, v in params.items() if k not in ("env", "pid")}
                return await self.extensions.call(ext_id, name, params, Call("cli"))

        if handler is None:
            await send(jsonrpc.error(id_, jsonrpc.METHOD_NOT_FOUND, f"unknown method {method!r}"))
            return
        try:
            if method != "extensions.command":
                await self._grant_check(method, params)
            result = await handler(params, send)
            if id_ is not None:
                await send(jsonrpc.result(id_, result))
        except (UnknownSession, AmbiguousSessionPrefix) as exc:
            await send(jsonrpc.error(id_, SESSION_NOT_FOUND, str(exc)))
        except (UnknownTask, AmbiguousTaskPrefix) as exc:
            await send(jsonrpc.error(id_, TASK_NOT_FOUND, str(exc)))
        except SessionNameTaken as exc:
            await send(jsonrpc.error(id_, SESSION_NAME_TAKEN, str(exc), {"holder": exc.holder}))
        except SessionNameRefused as exc:
            await send(jsonrpc.error(id_, jsonrpc.INVALID_PARAMS, str(exc)))
        except TaskNameTaken as exc:
            await send(
                jsonrpc.error(
                    id_,
                    TASK_NAME_TAKEN,
                    f"a task named {exc} already exists; names are what you type, so they"
                    f" have to mean one thing",
                )
            )
        except (UnknownAsk, AmbiguousAskPrefix) as exc:
            await send(jsonrpc.error(id_, ASK_NOT_FOUND, str(exc)))
        except UnknownArtifact as exc:
            await send(jsonrpc.error(id_, ARTIFACT_NOT_FOUND, str(exc)))
        except AskAlreadyResolved as exc:
            await send(jsonrpc.error(id_, ASK_ALREADY_RESOLVED, str(exc)))
        except NoSuchOption as exc:
            await send(jsonrpc.error(id_, NO_SUCH_OPTION, str(exc)))
        except StandingGrantTooWide as exc:
            await send(jsonrpc.error(id_, GRANT_TOO_WIDE, str(exc)))
        except UnsupportedOperation as exc:
            await send(jsonrpc.error(id_, UNSUPPORTED, f"unsupported operation: {exc}"))
        except OperationUnavailable as exc:
            await send(jsonrpc.error(id_, UNAVAILABLE, exc.reason))
        except grants.NotGranted as exc:
            await send(jsonrpc.error(id_, AGENT_NOT_GRANTED, str(exc), exc.data()))
        except jsonrpc.RpcError as exc:
            await send(jsonrpc.error(id_, exc.code, exc.message))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller, never swallowed
            if isinstance(exc, ClientGone) and exc.send is send:
                raise
            log.exception("rpc %s failed", method)
            await send(jsonrpc.error(id_, jsonrpc.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"))

    # -- rpc methods ------------------------------------------------------

    # -- the gate ---------------------------------------------------------

    def _gate_for(self, session_id: str) -> Any:
        """Park an ACP gate's ask on a human."""

        async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str | None:
            ask_id = self.asks.open_gate(session_id, tool_call, options)
            option_id = await self.asks.wait_gate(ask_id)
            if option_id is None:
                return None
            return Choice(option_id, self.store.get_ask(ask_id).answers)

        return gate

    def _ask_stream(self, session_id: str) -> Callable[[dict[str, Any]], None] | None:
        """The stream of the session hage drives now; an ask closes on the one it opened on,
        even after the session leaves `self.live`."""
        live = self.live.get(session_id)
        if live is None:
            return None
        return lambda update: live.publish({"sessionId": session_id, "update": update})

    def _sink_for(self, live: LiveSession, adapter: Any) -> Any:
        """Publish to watchers, and tell the asks what the agent did with them."""
        # A store's position is read at a turn's start, off the loop: the sink cannot wait for it,
        # so only a byte transcript's unprompted turns are opened here (#869).
        unprompted = adapter.unprompted_turn_end is not None and adapter.journal_position is None

        def sink(update: dict[str, Any]) -> None:
            body = update.get("update") or {}
            if body.get("sessionUpdate") == REPORTED_MODEL:
                self._store_reported(live.session_id, body)
                return
            if unprompted and live.journaling:
                self._publish_unprompted(live, adapter, update)
            else:
                live.publish(update)
            if body.get("sessionUpdate") == "session_exit":
                self._exited(live, str(body.get("reason") or "the agent exited"))
                return
            if body.get("sessionUpdate") == "permission_withdrawn":
                self.asks.end_waiting(
                    live.session_id,
                    result="unknown",
                    tool_call_id=body.get("toolCallId"),
                    note=f"{self._agent_of(live)} withdrew its own request ($/cancel_request)",
                )
                return
            if body.get("sessionUpdate") == "tool_call_update":
                self.asks.tool_call_ended(live.session_id, body)

        return sink

    def _store_reported(self, session_id: str, body: dict[str, Any]) -> None:
        """The reported model, from a driven session or a hook. No push: the `session.list`
        poll brings it (#579)."""
        if not body.get("model"):
            return
        try:
            self.store.set_reported(
                session_id, str(body["model"]), body.get("effort") or None, time.time()
            )
        except sqlite3.Error as exc:  # a report after the store closed
            log.warning("%s: reported model not kept: %s", session_id, exc)

    def _publish_unprompted(self, live: LiveSession, adapter: Any, update: dict[str, Any]) -> None:
        """A turn hage did not prompt streams with no turn start (#300). Its output gets a turn,
        so the journal merges it at its end: a scheduled prompt's if the transcript has a new
        one, else a turn the agent started (as #231 writes one)."""
        body = update.get("update") or {}
        kind = body.get("sessionUpdate")
        main_stream = kind in _STARTS_AN_UNPROMPTED_TURN and not _is_subagent_update(body)
        ends = adapter.unprompted_turn_end(body, prompted=bool(live.turns))
        if live.turns and main_stream:
            live.cycle = "running"
        elif live.turns and live.cycle == "running" and ends:
            live.cycle, live.steered_by = "held", None
        if not live.in_turn and main_stream:
            self._open_unprompted_turn(live, self._new_scheduled_prompt(live, adapter))
        elif live.unprompted_turn is not None and kind == "usage_update":
            # A new run began: the open turn never got its end.
            if (found := self._new_scheduled_prompt(live, adapter)) is not None:
                self._end_unprompted_turn(live, outcome="unknown")
                self._open_unprompted_turn(live, found)
        live.publish(update)
        if live.unprompted_turn is not None and ends:
            self._end_unprompted_turn(live, stopReason=ends)

    def _new_scheduled_prompt(self, live: LiveSession, adapter: Any) -> tuple[int, str] | None:
        """The latest scheduled prompt the transcript got since the last look, and where its
        record starts."""
        tail = live.transcript_tail
        if tail is None:
            return None
        tail.path = tail.path or self._transcript_path(live, adapter)
        found = None
        for at, record in tail.records():
            if (text := adapter.scheduled_prompt(record)) is not None:
                found = (at, text)
        return found

    def _open_unprompted_turn(self, live: LiveSession, scheduled: tuple[int, str] | None) -> None:
        start: dict[str, Any] = {"sessionUpdate": "turn_started", "requestId": new_request_id()}
        if scheduled is None:
            start["from"] = "agent"
            size = self._transcript_size(live.session_id)
        else:
            size, start["prompt"] = scheduled
            start["from"] = "scheduled"
        live.unprompted_turn = (start["requestId"], start["from"])
        self._mark_turn(live, start, start["from"], transcript_size=size)

    def _end_unprompted_turn(self, live: LiveSession, **how: str) -> None:
        if live.unprompted_turn is None:
            return
        (request_id, source), live.unprompted_turn = live.unprompted_turn, None
        self._mark_turn(
            live, {"sessionUpdate": "turn_ended", "requestId": request_id, **how}, source
        )
        self._apply_held_soon(live)

    def _mark_turn(
        self,
        live: LiveSession,
        marker: dict[str, Any],
        source: str,
        *,
        transcript_size: int | None = None,
        at: float | None = None,
        starter: dict[str, Any] | None = None,
        ended: str | None = None,
    ) -> None:
        """Journal a turn's start or end, and tell the extensions."""
        live.publish(
            {"sessionId": live.session_id, "update": marker}, transcript_size=transcript_size
        )
        event = "turn.started" if marker["sessionUpdate"] == "turn_started" else "turn.ended"
        stop = marker.get("stopReason")
        self._notify_turn(
            live,
            event,
            source,
            at,
            starter,
            request_id=marker.get("requestId"),
            start=transcript_size,
            ended=ended or ACP_ENDED.get(stop or "", "unknown"),
            stop_reason=stop,
        )

    def _notify_turn(
        self,
        live: LiveSession,
        event: str,
        source: str,
        at: float | None = None,
        starter: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
        start: int | None = None,
        ended: str = "unknown",
        stop_reason: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "sessionId": live.session_id,
            "source": source,
            "at": time.time() if at is None else at,
            **(starter or {}),
        }
        if request_id is not None and event == "turn.started":
            live.final_text = live.prior_text = ""
            tid = turn_id(live.session_id, request_id if start is None else start)
            payload["turnId"] = live.turn_ids[request_id] = tid
        elif request_id is not None:
            payload["turnId"] = live.turn_ids.pop(request_id, None) or turn_id(
                live.session_id, request_id
            )
        if event == "turn.ended":
            payload |= {
                "finalText": live.final_text or None,
                "priorText": live.prior_text or None,
                "ended": ended,
                "stopReason": stop_reason,
                "late": False,
            }
        self._tell_turn(event, payload)

    def _exited(self, live: LiveSession, reason: str) -> None:
        """An exit the adapter watched and the app did not ask for. The next prompt
        resumes the conversation."""
        if self.live.get(live.session_id) is not live:
            return
        self.live.pop(live.session_id)
        self._forget_position(live.session_id)
        self._forget_turn_end(live.session_id)
        self.asks.end_waiting(
            live.session_id,
            result="not-run",
            hooks=True,
            note=f"{self._agent_of(live)} exited while this ask was open: {reason}",
        )
        live.close_watchers()
        if self._stopped:
            self._restamp_interrupted(live)
            return
        self.store.mark_exited(
            live.session_id, liveness="exited-crashed", reason=reason, exited_at=time.time()
        )

    def _restamp_interrupted(self, live: LiveSession) -> None:
        """The stop's mark, dated when an agent exits while the daemon stops: a later write is a
        resume elsewhere. A turn the stop found running stays cut."""
        with contextlib.suppress(Exception):
            mark = self.store.get(live.session_id).interrupted or {}
            cut = bool(mark.get("turnCut")) or bool(live.turns)
            self.store.set_interrupted(live.session_id, {"at": time.time(), "turnCut": cut})

    def _turn_ended(self, live: LiveSession, turn: asyncio.Future[str]) -> None:
        """No ask outlives its turn. One raised before the oldest turn still in flight
        belongs to a turn that is over."""
        started = live.turns.pop(turn, None)
        request_id = live.request_ids.pop(turn, None)
        starter = live.starters.pop(turn, None)
        start = live.starts.pop(turn, None)
        live.cycle, live.steered_by = "running", None
        if starter and request_id:
            self._end_origin(live.session_id, request_id, start)
        agent = self._agent_of(live)
        end: dict[str, Any] = {"sessionUpdate": "turn_ended", "requestId": request_id}
        ended = None
        if turn.cancelled():
            how = f"{agent}'s turn was stopped"
            end["outcome"], ended = "unknown", "interrupted"
        elif turn.exception() is not None:
            how = f"{agent}'s turn failed ({turn.exception()})"
            log.warning("%s: %s", live.session_id, how)
            end["outcome"], ended = "unknown", "error"
            end["error"] = str(turn.exception())
        else:
            how = f"{agent} ended the turn ({turn.result()})"
            end["stopReason"] = turn.result()
        self._mark_turn(live, end, _turn_source(starter), starter=starter, ended=ended)
        self.turns.note_end(live.session_id)
        stop = end.get("stopReason")
        self._end_unrecorded_turn(
            live, ended or ACP_ENDED.get(stop or "", "unknown"), stop, started, request_id, start
        )
        self._apply_held_soon(live)
        self.asks.end_waiting(
            live.session_id,
            result="not-run",
            before=min(live.turns.values(), default=None),
            note=f"{how} while this ask was open",
        )

    def _end_unrecorded_turn(
        self,
        live: LiveSession,
        reason: str,
        stop: str | None,
        started: float | None,
        request_id: str | None,
        since: int | None,
    ) -> None:
        """The ACP turn's end closes its last turn in the turn index, until a newer turn starts,
        when the file has no end record for it: a created chat's store, or a failed transcript
        turn (#894). A transcript turn that ended normally keeps its own end."""
        if self.live.get(live.session_id) is not live:
            return
        with contextlib.suppress(UnknownSession):
            row = self.store.get(live.session_id)
            adapter = self._adapter_of(row.agent_type)
            if row.transcript_path:
                if reason != "error":
                    return
            elif adapter.read_path_for is None:
                return
            awaited_id = (
                request_id if not row.transcript_path and reason == "error" and request_id else None
            )
            pending = PendingEnd(
                reason=reason,
                stop_reason=stop,
                since=since,
                started_at=started,
                ended_at=None if row.transcript_path else time.time(),
                newer_start_of=lambda: self._newer_turn_offset(live.session_id, started),
                key=awaited_id,
            )
            task = asyncio.create_task(
                self._scan_fresh_turn_end(
                    live.session_id, row, adapter, pending, started, awaited_id
                )
            )
            self._turn_end_scans.add(task)
            task.add_done_callback(self._turn_end_scans.discard)
            if awaited_id is None:
                if old := self._turn_end_polls.get(live.session_id):
                    old.cancel()
                self._turn_end_polls[live.session_id] = task
            else:
                entries = self._awaited_errors.setdefault(live.session_id, {})
                entries[awaited_id] = (time.monotonic() + TURN_END_WAIT, pending)

    def _forget_turn_end(self, session_id: str) -> None:
        """The session stopped or exited: its end poll ends, and its errored turns are no longer
        awaited for a store (#898)."""
        if task := self._turn_end_polls.pop(session_id, None):
            task.cancel()
        self._awaited_errors.pop(session_id, None)

    def _awaited_turns(self, session_id: str) -> set[str]:
        """The errored turns whose store is awaited: open, not refused, until their deadline. A
        newer turn does not end the wait (#897, #898). A transcript turn is never awaited: its
        records do not lag the ACP end the way a store does."""
        awaited = self._awaited_errors.get(session_id)
        if awaited is None:
            return set()
        now = time.monotonic()
        for request_id in [r for r, (due, _) in awaited.items() if due <= now]:
            del awaited[request_id]
        if not awaited:
            del self._awaited_errors[session_id]
            return set()
        return set(awaited)

    def _awaited_ends(self, session_id: str) -> list[PendingEnd]:
        """The pending ends of the session's awaited errored turns, oldest first (#899)."""
        self._awaited_turns(session_id)
        return [pending for _, pending in self._awaited_errors.get(session_id, {}).values()]

    def _settle_awaited(self, session_id: str, request_id: str) -> None:
        """The errored turn's end is applied: it is no longer awaited."""
        awaited = self._awaited_errors.get(session_id)
        if awaited is None:
            return
        awaited.pop(request_id, None)
        if not awaited:
            del self._awaited_errors[session_id]

    async def _scan_fresh_turn_end(
        self,
        session_id: str,
        row: Any,
        adapter: AgentAdapter,
        pending: PendingEnd,
        started: float | None,
        awaited_id: str | None,
    ) -> None:
        """The file is looked for again off the loop, and read again until it holds the turn's
        end: a store may be written since a miss, or after the ACP turn ended (#889, #892). A turn
        started after this one ended is not this one's, so the poll stops when one starts. An
        awaited errored turn (#898) is polled to its deadline past a newer start, and its end
        closes only its own records (#899)."""
        deadline = time.monotonic() + TURN_END_WAIT
        while self._turn_end_open(session_id, started, awaited_id):
            path = await asyncio.to_thread(self._read_path_fresh, row)
            if not self._turn_end_open(session_id, started, awaited_id):
                return
            if path is not None:
                applied = await self._scan_store_turn_end(session_id, adapter, path, pending)
                if applied is None or pending.key in applied:
                    return
            if time.monotonic() >= deadline:
                return
            await asyncio.sleep(OWN_TURN_POLL)

    def _turn_end_open(
        self, session_id: str, started: float | None, awaited_id: str | None
    ) -> bool:
        if awaited_id is not None:
            return awaited_id in self._awaited_turns(session_id)
        return self._newest_turn_at(session_id) == started

    async def _scan_store_turn_end(
        self,
        session_id: str,
        adapter: Any,
        path: str,
        pending: PendingEnd,
    ) -> tuple[str | None, ...] | None:
        """The keys of the ends the scan applied; None when the scan failed. A failed scan is
        logged and not read again: an awaited turn stays awaited until its deadline."""
        try:
            return await self.turns.scan(session_id, adapter, path, live=True, pending=pending)
        except Exception:
            log.exception("turn end of %s in its store", session_id)
            return None

    def _newest_turn_at(self, session_id: str) -> float | None:
        entry = self._last_turn.get(session_id)
        return entry[0] if entry else None

    def _newer_turn_offset(self, session_id: str, started: float | None) -> int | None:
        """Where the latest turn started, when that turn is not the one `started` names. A
        turn with no known offset starts at 0: no record of an older turn is before it."""
        entry = self._last_turn.get(session_id)
        if entry is None or entry[0] == started:
            return None
        return entry[1] or 0

    def _agent_of(self, live: LiveSession) -> str:
        with contextlib.suppress(Exception):
            return self.store.get(live.session_id).agent_type
        return "the agent"

    # -- rpc methods: asks -------------------------------------------------

    async def _rpc_ask_pending(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        session_id = None
        if params.get("sessionId"):
            session_id = self.store.resolve(params["sessionId"]).session_id
        return {
            "asks": [
                {
                    **_ask_summary(a),
                    "canHandBack": self.asks.why_not_hand_back(a) is None,
                    "held": self.asks.held(a.ask_id) is not None,
                }
                for a in self.store.pending_asks(session_id)
            ],
            # Never silently empty: an expired ask means an agent is probably still at
            # its own dialog, which "nothing waiting on you" would flatly contradict.
            "recentlyResolved": [
                {**_ask_summary(a), "state": a.state, "note": a.note}
                for a in self.store.recently_resolved(time.time() - RECENTLY_RESOLVED)
                if session_id is None or a.session_id == session_id
            ],
        }

    async def _rpc_ask_show(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return _ask_detail(self.store.resolve_ask(self._require_ask_id(params)))

    async def _rpc_ask_answer(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        answered = self.asks.answer(
            self._require_ask_id(params),
            params.get("kind"),
            answered_by=params.get("answeredBy") or "socket",
            answers=params.get("answers"),
            feedback=params.get("feedback"),
        )
        return {
            "askId": answered.ask_id,
            "sessionId": answered.session_id,
            "optionId": answered.chosen_option_id,
            "kind": answered.chosen_kind,
        }

    async def _rpc_ask_handBack(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        handed = self.asks.hand_back(self._require_ask_id(params))
        return {
            "askId": handed.ask_id,
            "sessionId": handed.session_id,
            "handedBackAt": handed.handed_back_at,
        }

    def _require_ask_id(self, params: dict[str, Any]) -> str:
        """Answering a *session* is the failure mode this design exists to avoid: it
        races the agent and approves something the human never read."""
        ask_id = params.get("askId")
        if not ask_id:
            raise UnknownAsk(
                "",
                reason="an ask is answered by its own id; answering a session would"
                " approve whatever it happens to be asking",
            )
        return str(ask_id)

    # -- rpc methods: the hook path ---------------------------------------

    async def _rpc_hook_permission(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """A permission prompt in a session the app never started.

        The agent consults its hook *before* showing its own dialog and falls through
        to the dialog when no decision comes back, so every path out of here that is
        not a human's answer returns `None` — which is not a decision, and lands the
        question back in the terminal it came from. Nothing here ever answers on its own.
        """
        agent_type = params.get("agent")
        if not agent_type:
            return {
                "stdout": None,
                "declined": "the hook entry names no agent:"
                " `hage hook install --agent <agent>` rewrites it",
            }
        if agent_type in self.agents_off:
            return {
                "stdout": None,
                "declined": f"the agent {agent_type} is {self._why_off(agent_type)} in hage",
            }
        part = self._adapter_for(agent_type).hook
        if part is None:
            raise UnsupportedOperation(f"{agent_type} has no approval hook")
        if self._other_home(params):
            return {
                "stdout": None,
                "declined": f"the agent runs for the hage daemon in {params['hageHome']}",
            }
        payload = params.get("payload")
        if not isinstance(payload, dict):
            raise OperationUnavailable("the hook sent no payload")
        if params.get("event") in live_channel.EVENTS:
            if params["event"] == live_channel.TURN_START:
                for session_id in self._channels.sessions():
                    await self._fresh_size(session_id)
            self._channels.event(params["event"], payload, send)
            return {"stdout": None}
        parent = params.get("parentPid")
        parent = parent if isinstance(parent, int) and parent > 1 else None
        # A part's read may read files and run `ps`.
        self._unread_hooks[agent_type] += 1
        try:
            hook = await asyncio.to_thread(part.read, params.get("event"), payload, parent)
        finally:
            self._settle(self._unread_hooks, agent_type)
        if hook.model is not None and hook.agent_session_id:
            if (seen := self.store.find_binding(agent_type, hook.agent_session_id)) is not None:
                self._store_reported(seen.session_id, reported_update(hook.model))
        if hook.turn_end:
            self._scan_on_turn_end(agent_type, hook)
            self._forget_hook_writer(agent_type, hook, send)
        if hook.action == "ask" and hook.agent_pid is not None:
            await self.asks.see_call(agent_type, part, hook.agent_pid, hook)
        if hook.action == "bind":
            self.asks.bind_call(agent_type, hook)
            return {"stdout": None}
        if hook.action == "end" and hook.endings:
            self.asks.end_calls(agent_type, hook)
            return {"stdout": None}
        if hook.driven and hook.action == "ask":
            return await self._driven_hook_ask(agent_type, part, hook, parent)
        if hook.action == "pass" or (
            hook.action == "ask" and not self._asks_about(agent_type, hook.tool_name)
        ):
            return {"stdout": None}
        if not hook.agent_session_id:
            raise OperationUnavailable("the hook payload named no session")
        if hook.action == "end":
            self.asks.end_observed(agent_type, hook)
            return {"stdout": None}

        if hook.action == "hold":
            bound = self.store.find_binding(agent_type, hook.agent_session_id or "")
            if bound is not None:
                self._unregistered_holds[bound.session_id] += 1
            try:
                await self._until_bound(agent_type, hook.agent_session_id)
                row = await self._session_for_hook(
                    agent_type, hook, params.get("herdrPane", UNSAID)
                )
            except OperationUnavailable as exc:
                return {"stdout": None, "declined": exc.reason}
            finally:
                # No await until `_hold` registers: a drop woken here sees it registered.
                if bound is not None:
                    self._settle(self._unregistered_holds, bound.session_id)
            await self._hold(
                agent_type, row.session_id, hook.payload.get("pid"), send, hook.payload
            )
            return {"stdout": None}
        try:
            row = await self._session_for_hook(agent_type, hook, params.get("herdrPane", UNSAID))
        except OperationUnavailable as exc:
            # Never an error back to the shim: it would be printed as a decision-shaped
            # failure when what is true is that this app is not answering.
            return {"stdout": None, "declined": exc.reason}
        if hook.hook_only and not self._drives(row):
            return {
                "stdout": None,
                "sessionId": row.session_id,
                "declined": "hage's question tool reaches the human only in a session hage drives",
            }
        if self._drives(row) and part.gated_in_band and not hook.hook_only:
            # The app drives this one and is already being asked on its own channel.
            # Answering here too would decide the same call twice.
            return {
                "stdout": None,
                "sessionId": row.session_id,
                "declined": "this session is driven by the app; it is gated in band",
            }
        if hook.agent_pid is not None:
            self._agent_pid_seen(row.session_id, hook.agent_pid)
        if hook.foreign_pass and not self._drives(row):
            return {"stdout": None, "sessionId": row.session_id, "declined": hook.foreign_pass}

        return await self.asks.from_hook(
            agent_type,
            part,
            row,
            hook,
            parent=parent,
            deadline=self._ask_deadlines().get(agent_type),
        )

    async def _driven_hook_ask(
        self, agent_type: str, part: HookPart, hook: HookCall, parent: int | None
    ) -> dict[str, Any]:
        row = self.store.find_binding(agent_type, hook.agent_session_id or "")
        if row is None or not self._drives(row):
            return {"stdout": None, "declined": "hage drives no session of this id"}
        if self.live[row.session_id].turns:
            log.info("hook ask on %s declined: a hage prompt carries it", row.session_id)
            return {
                "stdout": None,
                "sessionId": row.session_id,
                "declined": "a hage prompt is open: the agent asks on its control channel",
            }
        return await self.asks.from_hook(agent_type, part, row, hook, parent=parent, deadline=None)

    def _forget_hook_writer(self, agent_type: str, hook: HookCall, send: Any) -> None:
        """A turn that ended names no writer for the next one; the next turn's hold, on
        another connection, may have named it already."""
        pid = hook.payload.get("pid")
        if not hook.agent_session_id or pid is None:
            return
        row = self.store.find_binding(agent_type, hook.agent_session_id)
        if row is None or self._held_sends.get(row.session_id, send) is not send:
            return
        named = self.hook_writers.get(row.session_id)
        if named is not None and named.pid == pid:
            del self.hook_writers[row.session_id]

    async def _rpc_hook_channels(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Each held omp or pi extension and the frames it reads, for `hage doctor`: an agent
        process keeps the extension it loaded at its start."""
        return {
            "sessions": [
                {**h, "pid": self.held_pids.get(h["sessionId"])} for h in self._channels.frames()
            ]
        }

    def _asks_about(self, agent_type: str, tool_name: str | None) -> bool:
        tools = self._ask_tools().get(agent_type)
        return tools is None or tool_name in tools

    def _ask_tools(self) -> dict[str, list[str]]:
        """Per hook agent that asks about a list, the human's list or the adapter's."""
        chosen = _read_settings(self.paths.settings).get("askTools") or {}
        return {
            agent: list(chosen[agent] if agent in chosen else part.ask_tools)
            for agent, part in self._hook_parts().items()
            if part.ask_tools is not None
        }

    def _ask_deadlines(self) -> dict[str, float]:
        """Per agent whose hook decides first, the human's Deadline or the adapter's."""
        chosen = _read_settings(self.paths.settings).get("askDeadline") or {}
        deadlines = {}
        for agent, part in self._hook_parts().items():
            default = part.ask_deadline
            if default is None:
                continue
            seconds = chosen.get(agent) if isinstance(chosen, dict) else None
            usable = (
                isinstance(seconds, (int, float))
                and not isinstance(seconds, bool)
                and 0 < seconds <= ASK_DEADLINE_MAX
            )
            deadlines[agent] = seconds if usable else default
        return deadlines

    # -- rpc methods: hage extensions -------------------------------------

    async def _rpc_extensions_list(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return {"apiLevel": API_LEVEL, "extensions": self.extensions.rows()}

    async def _rpc_extensions_ui(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Badges, lines and header status from daemon halves, which the page draws."""
        return self.extensions.ui_snapshot()

    async def _rpc_extensions_reload(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return await self.extensions.reload(params.get("startedBy"))

    async def _rpc_extensions_setOn(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        id_, on = params.get("id"), params.get("on")
        if not isinstance(on, bool):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "on is true or false")
        if id_ not in {r["id"] for r in self.extensions.rows()}:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, f"no extension {id_!r}")
        self.extensions.set_disabled(id_, not on)
        return await self.extensions.reload(params.get("startedBy"))

    async def _rpc_extensions_command(self, params: dict[str, Any], send: Any) -> Any:
        """`hage <name> <argv…>`: an extension's command, with the caller core finds."""
        name, argv = params.get("name"), params.get("argv")
        if not isinstance(name, str) or not (
            isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        ):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "name is text, argv a list of text")
        stdin = params.get("stdin")
        if stdin is not None and not isinstance(stdin, str):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "stdin is text")
        caller = await self._caller_of(params)
        # A command no loaded extension has gets the usual "no command" error, not a refusal.
        if caller is not None and name in self.extensions.commands():
            self._command_check(name, argv)
        return await self.extensions.command(name, argv, caller, stdin, params.get("cursor"))

    async def _grant_check(self, method: str, params: Any) -> None:
        """The one grant check for a core or `ext.*` method; only an agent caller has one."""
        if (
            grants.is_hook_path(method)
            or method in grants.ALWAYS
            or method in grants.UNGATED
            or not isinstance(params, dict)
        ):
            return
        if await self._caller_of(params) is None:
            return
        if method.startswith("ext."):
            ext_id, _, name = method[4:].partition(".")
            level = self.extensions.method_level(ext_id, name)
            grants.check(method, level, self._agent_access())
            return
        level, command = grants.core_level(method)
        grants.check(command, level, self._agent_access())

    def _command_check(self, name: str, argv: list[str]) -> None:
        """An extension command's level is per verb, from its extension.json."""
        level, operation = self.extensions.command_level(name, argv)
        grants.check(operation, level, self._agent_access())

    async def _not_on_own_session(
        self,
        params: dict[str, Any],
        row: Any,
        command: str,
        extension_caller: str | None = None,
    ) -> None:
        """Drive target rule: an agent session does not prompt, cancel or stop itself."""
        caller = await self._caller_of(params)
        caller_id = caller["sessionId"] if caller is not None else extension_caller
        if caller_id == row.session_id:
            raise grants.NotGranted(command, grants.DRIVE, grants.OWN_SESSION)

    async def _only_own_session(
        self, params: dict[str, Any], session_id: str, command: str
    ) -> None:
        """Organise target rule: an agent session names and places only itself."""
        caller = await self._caller_of(params)
        if caller is not None and caller["sessionId"] != session_id:
            raise grants.NotGranted(command, grants.ORGANISE, grants.NOT_OWN_SESSION)

    async def _only_own_task(self, params: dict[str, Any], task_id: str, command: str) -> None:
        """Organise target rule: an agent session changes only the task of its session."""
        caller = await self._caller_of(params)
        if caller is not None and self.store.get(caller["sessionId"]).task_id != task_id:
            raise grants.NotGranted(command, grants.ORGANISE, grants.NOT_OWN_TASK)

    def _agent_access(self) -> dict[str, bool]:
        return grants.switches(_read_settings(self.paths.settings).get("agentAccess"))

    async def _caller_of(self, params: dict[str, Any]) -> dict[str, str] | None:
        """`_caller` for the `env` and `pid` that the CLI sends; a malformed one is ignored."""
        env, pid = params.get("env"), params.get("pid")
        return await self._caller(
            env if isinstance(env, dict) else {}, pid if isinstance(pid, int) else None
        )

    async def _caller(self, env: dict[str, Any], pid: int | None) -> dict[str, str] | None:
        """The session that runs the command; `None` for a human shell (#275)."""
        found = await self._resolve_caller(env, pid)
        return (
            None
            if found is None
            else {"sessionId": found[0].session_id, "agent": found[0].agent_type}
        )

    async def _resolve_caller(self, env: dict[str, Any], pid: int | None) -> tuple[Any, str] | None:
        """The session row and what picked it, from the first agent process above `pid` (#583).
        A shared process's sessions are told apart by `SESSION_ID_ENV` or the agent's own
        variable. With no agent process above (a foreign agent whose process hage does not
        know, #275), the agent's own variable alone. More than one match is an error. When ps
        did not answer, only the agent's own variable names a session: never the human."""
        rows = await self._nearest_sessions(pid)
        own_var = {
            row.session_id: (row, var)
            for agent_type, adapter in self.adapters.items()
            if (var := adapter.session_env) and isinstance(value := env.get(var), str)
            if (row := self.store.find_binding(agent_type, value)) is not None
        }
        if not rows:
            # Never `SESSION_ID_ENV` here: a pane's shell passes it to any agent started in it.
            if len(own_var) > 1:
                raise OperationUnavailable(
                    "the variables of more than one agent name a session ("
                    + ", ".join(sorted(own_var))
                    + "): name the session"
                )
            if own_var:
                return next(iter(own_var.values()))
            if rows is None:
                raise OperationUnavailable(CALLER_UNREAD)
            return None
        if len(rows) == 1:
            return rows[0], "process"
        by_id = {r.session_id: r for r in rows}
        # The variable is inherited by every process below its own agent; it counts only
        # among the sessions of the nearest agent process.
        own = env.get(SESSION_ID_ENV)
        if isinstance(own, str) and own in by_id:
            return by_id[own], SESSION_ID_ENV
        picked = [(by_id[sid], var) for sid, (_, var) in own_var.items() if sid in by_id]
        if len(picked) == 1:
            return picked[0]
        raise OperationUnavailable(
            "the agent process that runs this command runs more than one session ("
            + ", ".join(sorted(by_id))
            + "): name the session"
        )

    def _session_pids(self) -> dict[int, set[str]]:
        """The sessions each known agent process runs: one process can run many (#385)."""
        by_pid: dict[int, set[str]] = {}
        pairs = [
            *self.live_pids.items(),
            *self.held_pids.items(),
            *(
                (s, live.agent.pid)
                for s, live in self.live.items()
                if live.agent is not None and isinstance(live.agent.pid, int)
            ),
        ]
        for session_id, pid in pairs:
            by_pid.setdefault(pid, set()).add(session_id)
        return by_pid

    async def _nearest_sessions(self, pid: int | None) -> list[Any] | None:
        """The session rows of the first agent process at or above `pid`; empty for none, None
        when the process table could not be read."""
        if pid is None:
            return []
        agents = self._session_pids()
        try:
            parents = await self._parents_of(pid)
        except Exception:  # noqa: BLE001 - an unread table is an unknown caller
            log.exception("cannot read the process table for a command's caller")
            return None
        if parents is None:
            return None
        seen: set[int] = set()
        while pid is not None and pid > 1 and pid not in seen:
            rows = []
            for session_id in sorted(agents.get(pid, ())):
                with contextlib.suppress(UnknownSession):
                    rows.append(self.store.get(session_id))
            if rows:
                return rows
            seen.add(pid)
            pid = parents.get(pid)
        return []

    async def _parents_of(self, pid: int) -> dict[int, int] | None:
        """The process table, read again when it is old or does not have `pid` yet. None when
        ps did not answer twice: a cut-short read is most often a one-off."""
        now = time.monotonic()
        kept = self._parents
        if kept is None or now - kept[0] >= CALLER_CACHE or pid not in kept[1]:
            for _ in range(2):
                if (parents := await asyncio.to_thread(discovery.parents)) is not None:
                    break
            else:
                return None
            kept = self._parents = (now, parents)
        return kept[1]

    async def _rpc_session_caller(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """`_resolve_caller` for `hage describe` and `hage name` (#583); no session is
        `sessionId: None` with `why`."""
        env, pid = params.get("env"), params.get("pid")
        found = await self._resolve_caller(
            env if isinstance(env, dict) else {}, pid if isinstance(pid, int) else None
        )
        if found is None:
            return {
                "sessionId": None,
                "agent": None,
                "via": None,
                "why": "no hage session runs this command (no agent process of a session above it)",
            }
        row, via = found
        return {"sessionId": row.session_id, "agent": row.agent_type, "via": via}

    async def _rpc_extensions_contract(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        try:
            return self.extensions.contract(params.get("id"))
        except KeyError:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"no loaded extension {params.get('id')!r}"
            ) from None

    async def _rpc_extensions_pageFailed(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        id_, error = params.get("id"), params.get("error")
        if not isinstance(error, str):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "error is the text the page saw")
        try:
            self.extensions.page_failed(id_, error[:2000])
        except KeyError:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, f"no loaded extension {id_!r}") from None
        return {"id": id_}

    async def _rpc_extensions_fromWeb(self, params: dict[str, Any], send: Any) -> Any:
        """An `ext.*` call through hage web: only a method registered with `web=True`."""
        method = params.get("method")
        if not isinstance(method, str) or not method.startswith("ext."):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "method is ext.<id>.<method>")
        id_, _, name = method[4:].partition(".")
        return await self.extensions.call(id_, name, params.get("params"), Call("web"))

    async def _rpc_extensions_events(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Follow: each extension event and core hint as an `extensions.event`
        notification, until the client leaves. Hints, not state: no replay."""
        queue = self.extensions.subscribe()
        try:
            await send(
                jsonrpc.notification(
                    "extensions.event", {"event": "extensions.ready", "data": None}
                )
            )
            while True:
                await send(jsonrpc.notification("extensions.event", await queue.get()))
        finally:
            self.extensions.unsubscribe(queue)

    def _transcript_turn(
        self, session_id: str, event: str, at: float | None, turn: dict[str, Any] | None = None
    ) -> None:
        """A turn read from a transcript. A session hage drives tells its own turns, except a
        fire its store-backed agent wrote: nothing else tells that one."""
        foreign = session_id not in self.live
        if not foreign and not (turn and self._store_wrote(session_id, turn)):
            return
        if foreign:
            self._channels.transcript_turn(
                session_id,
                event,
                lambda offset: self._channel_record_since(session_id, offset),
                turn=turn,
                match_prompt=self._adapter_of(
                    self.store.get(session_id).agent_type
                ).channel_match_prompt,
            )
        payload: dict[str, Any] = {
            "sessionId": session_id,
            "source": "transcript" if foreign else "scheduled",
            "at": at,
        }
        if turn is not None:
            payload["turnId"] = turn_id(session_id, turn["start_offset"])
            payload |= self._channel_starter(session_id, turn)
        if event == "turn.ended" and turn is not None:
            payload |= {
                "finalText": turn.get("final_text"),
                "priorText": turn.get("prior_text"),
                "ended": ENDED.get(turn.get("end_reason") or "", "unknown"),
                "stopReason": turn.get("stop_reason"),
                "late": bool(turn.get("late")),
            }
        self._tell_turn(event, payload)
        if event == "turn.ended" and not foreign and turn is not None:
            self._journal_fire(session_id, turn)

    def _journal_fire(self, session_id: str, turn: dict[str, Any]) -> None:
        """The fire shows in its session's conversation: its agent sent no ACP update for it
        (#1141). The fires of a session are journaled in the order they were told."""
        task = asyncio.create_task(
            self._publish_fire(session_id, turn, self._fire_tasks.get(session_id))
        )
        self._fire_tasks[session_id] = task
        self._turn_end_scans.add(task)
        task.add_done_callback(self._turn_end_scans.discard)

        def forget(done: asyncio.Task[None]) -> None:
            if self._fire_tasks.get(session_id) is done:
                del self._fire_tasks[session_id]

        task.add_done_callback(forget)

    async def _publish_fire(
        self, session_id: str, turn: dict[str, Any], previous: asyncio.Task[None] | None
    ) -> None:
        """The fire's updates, journaled as one ACP turn once no driven turn runs: the sweep
        tells a fire up to a minute late, and inside a running turn it would mix with that
        turn. A fire the journal has already is not journaled again."""
        if previous is not None:
            await asyncio.wait([previous])
        live = self.live.get(session_id)
        start = turn["start_offset"]
        try:
            while live is not None and self.live.get(session_id) is live:
                if live.in_turn:
                    await asyncio.sleep(OWN_TURN_POLL)
                    continue
                row = self.store.get(session_id)
                stored = self.store.turns(session_id)
                snapshot = snapshot_of(self.store.turn_scan(session_id))
                path = await asyncio.to_thread(self._read_path, row)
                if not path or row.agent_type not in self.adapters:
                    return
                updates, _ = await asyncio.to_thread(
                    read_range,
                    self.adapters[row.agent_type],
                    path,
                    stored[0]["inode"] if stored else None,
                    start,
                    turn["end_offset"],
                    RANGE_BYTES,
                    snapshot,
                )
                entries = await asyncio.to_thread(self.journal.entries, session_id)
                if live.in_turn or self.live.get(session_id) is not live:
                    continue
                if any(
                    e.get("transcriptSize") == start
                    and (e.get("update") or {}).get("sessionUpdate") == "turn_started"
                    and e["update"].get("from") == "scheduled"
                    for e in entries
                ):
                    return
                self._publish_fire_turn(live, turn, updates)
                return
        except RangeGone:
            return
        except Exception:
            log.exception("journaling the fire of %s", session_id)

    def _publish_fire_turn(
        self, live: LiveSession, turn: dict[str, Any], updates: list[dict[str, Any]]
    ) -> None:
        start = turn["start_offset"]

        def prompts(u: dict[str, Any]) -> bool:
            return (
                u.get("sessionUpdate") == "user_message_chunk"
                and (u.get("_meta") or {}).get("offset") == start
            )

        prompt = next((u for u in updates if prompts(u)), {})
        request_id = new_request_id()
        live.publish(
            {
                "sessionId": live.session_id,
                "update": {
                    "sessionUpdate": "turn_started",
                    "requestId": request_id,
                    "from": "scheduled",
                    "prompt": (prompt.get("content") or {}).get("text"),
                },
            },
            transcript_size=start,
        )
        for u in updates:
            if not prompts(u) and u.get("sessionUpdate") != "turn_end":
                live.publish({"sessionId": live.session_id, "update": u})
        end: dict[str, Any] = {"sessionUpdate": "turn_ended", "requestId": request_id}
        reason = turn.get("end_reason")
        if reason in ("completed", "interrupted"):
            end["stopReason"] = "end_turn" if reason == "completed" else "cancelled"
        else:
            end["outcome"] = "unknown"
            if reason == "error":
                end["error"] = turn.get("stop_reason") or "the turn failed"
        live.publish({"sessionId": live.session_id, "update": end})

    def _store_wrote(self, session_id: str, turn: dict[str, Any]) -> bool:
        """A scheduled turn of a driven session whose agent keeps a store. Its stream is no
        turn (#869) and hage sent no prompt, so only the scan sees it (#1111). A fork copies its
        parent's fires, which started before the fork: those are history."""
        if session_id not in self.live or turn.get("source") != "scheduled":
            return False
        row = self.store.get(session_id)
        started = turn.get("started_at") or 0
        return (
            started >= row.created_at
            and self._adapter_of(row.agent_type).journal_position is not None
        )

    def _channel_starter(self, session_id: str, turn: dict[str, Any]) -> dict[str, Any]:
        """A turn a channel started is told as its starter's, as a driven one is."""
        (t,) = history.with_origins(
            [{"started_at": None, **turn}], self.store.turn_origins(session_id)
        )
        if t.get("source") not in ("extension", "session"):
            return {}
        return {
            "source": t["source"],
            "extension": t["ext"],
            "sender": t["sender"],
            "hop": t["hop"],
            "origin": t["origin"],
            "rule": t["rule"],
        }

    def _tell_turn(self, event: str, payload: dict[str, Any]) -> None:
        """A turn event for the extensions. A turn's second end is told only with a new
        final text: the rest of an end message read in two parts."""
        if event == "turn.ended" and (key := payload.get("turnId")):
            text = payload.get("finalText") or ""
            told = self._ended_turns.get(key)
            if told is not None and (not text or told == hash(text)):
                return
            self._ended_turns[key] = hash(text)
            self._ended_turns.move_to_end(key)
            while len(self._ended_turns) > ENDED_TURNS_KEPT:
                self._ended_turns.popitem(last=False)
            log.info(
                "turn.ended %s: final text %d chars%s",
                key,
                len(text),
                "" if told is None else ", told again",
            )
        self.extensions.notify(event, payload)

    def _channel_record_since(self, session_id: str, offset: int | None) -> bool:
        """The session's transcript has, after `offset`, a record of a message this daemon
        sent through a channel that only queues. Only the parent's transcript: a
        subagent's turn never starts the record."""
        with contextlib.suppress(UnknownSession):
            row = self.store.get(session_id)
            mine = self._adapter_of(row.agent_type).channel_record
            if mine is None or not row.transcript_path:
                return False
            with contextlib.suppress(OSError), open(row.transcript_path, "rb") as fh:
                fh.seek(offset or 0)
                for line in fh:
                    with contextlib.suppress(ValueError):
                        if isinstance(record := json.loads(line), dict) and mine(record):
                            return True
        return False

    def extension_resolve(self, handle: str) -> dict[str, Any]:
        try:
            return self._session_form(self.store.resolve(handle))
        except (UnknownSession, AmbiguousSessionPrefix) as exc:
            raise LookupError(str(exc)) from None

    def _seen_rows(self) -> list[Any]:
        return [r for r in self.store.list() if r.agent_type not in self.agents_off]

    def _rows_named(self, ids: list[str], window: str, waiting: set[str]) -> list[Any]:
        """The rows `ids` name, read by id, and what the page needs to draw them
        (`session_window.closure`)."""
        named: dict[str, Any] = {}
        for sid in ids:
            with contextlib.suppress(UnknownSession):
                row = self.store.get(sid)
                if row.agent_type not in self.agents_off:
                    named[sid] = row
        drawn = (
            set(named)
            if window == "all"
            else self._drawn(list(named.values()), window, waiting, time.time())
        )

        def members(task: str) -> list[Any]:
            return [
                m for m in self.store.sessions_for_task(task) if m.agent_type not in self.agents_off
            ]

        def lookup(sid: str) -> Any | None:
            with contextlib.suppress(UnknownSession):
                return self.store.get(sid)
            return None

        return list(session_window.closure(named, drawn, lookup, members).values())

    def _drawn(self, rows: list[Any], window: str, waiting: set[str], now: float) -> set[str]:
        """The rows the fleet page draws in `window` (`session_window.page_shows`)."""
        return {
            r.session_id
            for r in rows
            if session_window.page_shows(
                r,
                liveness=self._liveness(r)[0],
                waiting=r.session_id in waiting,
                window=window,
                now=now,
                margin=session_window.CLOCK_MARGIN,
            )
        }

    def extension_sessions(self, session_id: str | None) -> list[dict[str, Any]]:
        if session_id is None:
            on_disk: dict[str, set[str]] = {}
            rows = self._seen_rows()
            missing = self.store.missing_references_of(rows)
            asks = self.store.session_asks()
            pending = {a.session_id for a in self.store.pending_asks()}
            return [
                self._session_form(
                    r, on_disk=on_disk, missing=missing[r.session_id], asks=asks, pending=pending
                )
                for r in rows
            ]
        try:
            return [self._session_form(self.store.get(session_id))]
        except UnknownSession:
            return []

    def _session_form(
        self,
        r: Any,
        *,
        on_disk: dict[str, set[str]] | None = None,
        missing: dict[str, Any] | None = None,
        asks: dict[str, dict[str, str]] | None = None,
        pending: set[str] | None = None,
    ) -> dict[str, Any]:
        """The fixed session form of the extension API, plus the daemon-only fields."""
        live = self._is_live(r.session_id)
        # The `prose` extension's row fields; absent while it is off.
        ext = self.extensions.row_ext(r.session_id)
        prose = ext.get("prose", {})
        attention = self._attention(r, pending)
        waiting = attention == "blocked-on-you"
        turn = self._turn_flags(r)["turn"]
        retained = self._retained_label(r.session_id)
        if missing is None:
            missing = self.store.missing_references(r.session_id)
        if asks is None:
            asks = self.store.session_asks(r.session_id)
        return {
            "id": r.session_id,
            "agent": r.agent_type,
            "name": r.name,
            "line": r.description
            or ext.get("inferred", {}).get("subject")
            or retained.get("subject")
            or prose.get("title")
            or retained.get("agentTitle")
            or prose.get("firstMessage"),
            "said": prose.get("quote"),
            "state": (
                "waiting on you"
                if waiting
                else "running"
                if turn == "running"
                else "idle"
                if live
                else "ended"
            ),
            "attention": {"blocked-on-you": "you", "unseen-result": "unseen"}.get(attention),
            "liveness": self._liveness(r)[0],
            "lastActivityAt": r.last_activity_at,
            "createdAt": r.created_at,
            "taskId": r.task_id,
            "parentId": r.parent_id,
            "cwd": r.cwd,
            "transcript": self._read_path(r, look=on_disk is None),
            "live": live,
            "archived": r.archived_at is not None,
            "agentTitle": self._agent_title(self.adapters.get(r.agent_type), r.agent_session_id)
            or prose.get("title")
            or retained.get("agentTitle"),
            "questionTool": self._question_tool(r),
            "retained": retained,
            "missingParent": missing.get("parent"),
            "missingTask": missing.get("task"),
            "resumable": (why := self._not_resumable(r, on_disk=on_disk)) is None,
            "notResumableReason": why and why[0],
            "startedBy": _started_by(r),
            "indexed": not r.unindexed,
            "agentSessionId": r.agent_session_id,
            "sessionAsk": asks.get(r.session_id),
            "processStartedAt": self._process_started(r.session_id),
            "ownTerminal": _own_terminal(r) and not self._drives(r),
        }

    def _question_tool(self, r: Any) -> str | None:
        """The agent's question tool that reaches the human, in a session hage drives (#425);
        a session in a pane or a foreign one asks in its own terminal."""
        adapter = self.adapters.get(r.agent_type)
        if adapter is None or not self._drives(r):
            return None
        return adapter.question_tool("created")

    @staticmethod
    def _agent_title(adapter: Any, agent_session_id: str | None) -> str | None:
        """The title an agent keeps outside its transcript (`reported_title`)."""
        reported = adapter.reported_title if adapter is not None else None
        if not (reported and agent_session_id):
            return None
        with contextlib.suppress(Exception):
            return reported(agent_session_id) or None
        return None

    # -- rpc methods: settings ---------------------------------------------

    async def _rpc_settings_get(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return {
            "askTools": self._ask_tools(),
            "askDeadline": self._ask_deadlines(),
            "defaultAgent": self._default_agent(),
            "history": self._history_settings(),
            "journalLimitMb": self._journal_limit_mb(),
            "resumeInterrupted": self._resume_interrupted_setting(),
            "updateCheck": update_check.setting_on(self.paths),
            "assistantActing": self._assistant_acting(),
            "agentAccess": self._agent_access(),
            "maxHops": hops.limit(_read_settings(self.paths.settings)),
            "extensions": self.extensions.settings_values(),
        }

    async def _rpc_settings_set(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        tools = params.get("askTools")
        deadlines = params.get("askDeadline")
        default_agent = params.get("defaultAgent")
        history_changes = params.get("history")
        journal_limit = params.get("journalLimitMb")
        resume_interrupted = params.get("resumeInterrupted")
        update_check_on = params.get("updateCheck")
        assistant_acting = params.get("assistantActing")
        extension_values = params.get("extensions")
        agent_access = params.get("agentAccess")
        max_hops = params.get("maxHops")
        if all(
            v is None
            for v in (
                tools,
                deadlines,
                default_agent,
                history_changes,
                journal_limit,
                resume_interrupted,
                update_check_on,
                assistant_acting,
                extension_values,
                agent_access,
                max_hops,
            )
        ):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                "nothing to set: askTools, askDeadline, defaultAgent, history,"
                " journalLimitMb, resumeInterrupted, updateCheck, assistantActing, agentAccess,"
                " maxHops or extensions",
            )
        if max_hops is not None:
            try:
                max_hops = hops.checked(max_hops)
            except ValueError as exc:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from exc
        if extension_values is not None:
            try:
                extension_values = self.extensions.checked_settings(extension_values)
            except ValueError as exc:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from exc
        if resume_interrupted is not None and not isinstance(resume_interrupted, bool):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "resumeInterrupted is true or false")
        if update_check_on is not None and not isinstance(update_check_on, bool):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "updateCheck is true or false")
        if assistant_acting is not None and not isinstance(assistant_acting, bool):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "assistantActing is true or false")
        if journal_limit is not None and not _journal_limit_ok(journal_limit):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                "journalLimitMb must be a whole number of MB, 0 for no limit",
            )
        if agent_access is not None:
            try:
                agent_access = grants.checked_switches(agent_access)
            except ValueError as exc:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from exc
        if default_agent is not None:
            self._check_can_create(default_agent)
        if history_changes is not None:
            try:
                history_changes = history.checked(history_changes)
            except ValueError as exc:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from exc
        stored = _read_settings(self.paths.settings)
        if history_changes is not None:
            stored["history"] = {**(stored.get("history") or {}), **history_changes}
        if default_agent is not None:
            stored["defaultAgent"] = default_agent
        if journal_limit is not None:
            stored["journalLimitMb"] = journal_limit
        if resume_interrupted is not None:
            stored["resumeInterrupted"] = resume_interrupted
        if update_check_on is not None:
            stored[update_check.SETTING] = update_check_on
        if assistant_acting is not None:
            stored["assistantActing"] = assistant_acting
        if agent_access is not None:
            stored["agentAccess"] = {**self._agent_access(), **agent_access}
        if max_hops is not None:
            stored["maxHops"] = max_hops
        if extension_values is not None:
            kept = stored.get("extensions") if isinstance(stored.get("extensions"), dict) else {}
            for id_, values in extension_values.items():
                own = kept.get(id_) if isinstance(kept.get(id_), dict) else {}
                kept[id_] = {**own, **values}
            stored["extensions"] = kept
        if tools is not None:
            stored["askTools"] = {**(stored.get("askTools") or {}), **self._checked_tools(tools)}
        if deadlines is not None:
            stored["askDeadline"] = {
                **(stored.get("askDeadline") or {}),
                **self._checked_deadlines(deadlines),
            }
        _write_settings(self.paths.settings, stored)
        return await self._rpc_settings_get({}, send)

    async def _rpc_settings_acting(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The one switch for acting as the human (ADR 0006), and nothing else: the Assistant's
        page reads it and turns it with `on`. Never for an agent caller."""
        on = params.get("on")
        if on is not None:
            if not isinstance(on, bool):
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "on is true or false")
            stored = _read_settings(self.paths.settings)
            stored["assistantActing"] = on
            _write_settings(self.paths.settings, stored)
        return {"assistantActing": self._assistant_acting()}

    def _journal_limit_mb(self) -> int:
        stored = _read_settings(self.paths.settings).get("journalLimitMb")
        return stored if _journal_limit_ok(stored) else JOURNAL_LIMIT_MB

    def _resume_interrupted_setting(self) -> bool:
        return _read_settings(self.paths.settings).get("resumeInterrupted") is True

    def _assistant_acting(self) -> bool:
        return _read_settings(self.paths.settings).get("assistantActing") is True

    def _journal_limit_bytes(self) -> int:
        return self._journal_limit_mb() * 1024 * 1024

    def _default_agent(self) -> str:
        """The `defaultAgent` setting while its adapter is loaded, else the agent of the
        lowest order."""
        stored = _read_settings(self.paths.settings).get("defaultAgent")
        return stored if stored in self.adapters else next(iter(self.adapters), "")

    def _check_can_create(self, agent_type: Any) -> AgentAdapter:
        adapter = self.adapters.get(agent_type) if isinstance(agent_type, str) else None
        if adapter is None:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                f"no such agent {agent_type!r}; agents: {', '.join(self.adapters)}",
            )
        if not adapter.session_capabilities("created").create:
            raise UnsupportedOperation(
                f"{agent_type} cannot start sessions; its sessions can only be read"
            )
        return adapter

    def _checked_tools(self, changes: Any) -> dict[str, list[str]]:
        listed = self._ask_tools()
        if not isinstance(changes, dict):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "askTools must map an agent to tools")
        for agent, tools in changes.items():
            if agent not in listed:
                raise jsonrpc.RpcError(
                    jsonrpc.INVALID_PARAMS,
                    f"{agent} has no tool list; agents with one: {', '.join(listed) or 'none'}",
                )
            if not isinstance(tools, list) or not all(
                isinstance(t, str) and t.strip() for t in tools
            ):
                raise jsonrpc.RpcError(
                    jsonrpc.INVALID_PARAMS, f"the {agent} tool list must be a list of tool names"
                )
        return {a: [t.strip() for t in tools] for a, tools in changes.items()}

    def _checked_deadlines(self, changes: Any) -> dict[str, int]:
        listed = self._ask_deadlines()
        if not isinstance(changes, dict):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, "askDeadline must map an agent to seconds"
            )
        for agent, seconds in changes.items():
            if agent not in listed:
                raise jsonrpc.RpcError(
                    jsonrpc.INVALID_PARAMS,
                    f"{agent} has no deadline; agents with one: {', '.join(listed) or 'none'}",
                )
            if (
                not isinstance(seconds, int)
                or isinstance(seconds, bool)
                or not ASK_DEADLINE_MIN <= seconds <= ASK_DEADLINE_MAX
            ):
                raise jsonrpc.RpcError(
                    jsonrpc.INVALID_PARAMS,
                    f"the {agent} deadline must be whole seconds from {ASK_DEADLINE_MIN}"
                    f" to {ASK_DEADLINE_MAX}",
                )
        return dict(changes)

    async def _hold(
        self, agent_type: str, session_id: str, pid: Any, send: Any, hello: dict[str, Any]
    ) -> None:
        """Held while the agent process lives. The drop of this connection is a fact the
        daemon sees, also on SIGKILL, so it closes the waits and ends liveness at once and
        not at the sweep. hage sends a steer and a channel prompt down it."""
        if isinstance(pid, int) and pid > 0:
            self.held_pids[session_id] = pid
            self.hook_writers[session_id] = HookWriter(pid)
        else:
            pid = None
            self.held_pids.pop(session_id, None)
        self._held_sends[session_id] = send
        self._channels.hold(
            session_id,
            agent_type,
            send,
            hello.get("frames"),
            hello.get("channelTurn"),
            driven=session_id in self.live,
        )
        try:
            await asyncio.get_running_loop().create_future()
        except asyncio.CancelledError:
            settled = True
            if not self._stopped and self._held_sends.get(session_id) is send:
                with contextlib.suppress(asyncio.CancelledError):
                    settled = await self._until_settled(agent_type, session_id)
            # The next turn of the same server holds on a new connection: that process lives.
            current = self._held_sends.get(session_id)
            if current is not send and pid is not None and self.held_pids.get(session_id) == pid:
                raise
            if current is send:
                del self._held_sends[session_id]
            if session_id in self.held_pids and self.held_pids[session_id] == pid:
                del self.held_pids[session_id]
            named = self.hook_writers.get(session_id)
            if named is not None and named.pid == pid:
                self.hook_writers[session_id] = named._replace(gone_at=time.time())
            self.live_pids.pop(session_id, None)
            if not self._stopped:
                # At a daemon stop the agent's turn still runs: its next hello names it.
                self._channels.drop(session_id, send)
                # Unsettled, the pid's asks may be its next turn's: the asker's exit ends them.
                if settled or pid is None:
                    self.asks.process_gone(session_id, agent_type, pid)
                self._ended_elsewhere(session_id)
            raise

    def _settle(self, counts: Counter[str], key: str) -> None:
        counts[key] -= 1
        if counts[key] <= 0:
            del counts[key]
        waits, self._settle_waits = self._settle_waits, []
        for waiting in waits:
            if not waiting.done():
                waiting.set_result(None)

    async def _until_settled(self, agent_type: str, session_id: str) -> bool:
        try:
            async with asyncio.timeout(SETTLE_WAIT):
                while self._unread_hooks[agent_type] or self._unregistered_holds[session_id]:
                    waiting = asyncio.get_running_loop().create_future()
                    self._settle_waits.append(waiting)
                    await waiting
        except TimeoutError:
            return False
        return True

    async def _until_bound(self, agent_type: str, agent_session_id: str | None) -> None:
        """Wait while hage starts a session whose agent id it does not know yet, so the hello
        of the agent's extension joins that session and is not adopted as a foreign one."""
        deadline = time.monotonic() + BIND_WAIT
        while (
            agent_session_id
            and time.monotonic() < deadline
            and self.store.find_binding(agent_type, agent_session_id) is None
            and any(live.agent is None for live in self.live.values())
        ):
            await asyncio.sleep(0.05)

    def _scan_on_turn_end(self, agent_type: str, hook: HookCall) -> None:
        """A foreign session's agent ended a turn: read its transcript now, so `turn.ended`
        comes at once. A session hage drives tells its own turns; the sweep stays the
        backstop."""
        row = self.store.find_binding(agent_type, hook.agent_session_id or "")
        if row is None or row.session_id in self.live:
            return
        task = asyncio.create_task(self._scan_turn_end_at(row, agent_type, hook.transcript_path))
        self._turn_end_scans.add(task)
        task.add_done_callback(self._turn_end_scans.discard)

    async def _scan_turn_end_at(self, row: Any, agent_type: str, hook_path: str | None) -> None:
        """`_scan_turn_end` on the row's read path, looked for in a thread: a first turn's file is
        not held yet (#1170)."""
        path = await asyncio.to_thread(self._read_path, row) or hook_path
        if path:
            await self._scan_turn_end(row.session_id, agent_type, path)

    async def _scan_turn_end(self, session_id: str, agent_type: str, path: str) -> None:
        deadline = time.monotonic() + TURN_END_WAIT
        try:
            while True:
                await self.turns.scan(session_id, self._adapter_of(agent_type), path, live=True)
                turns = self.store.turns(session_id)
                closed = bool(turns) and turns[-1]["end_offset"] is not None
                if closed or time.monotonic() >= deadline:
                    break
                await asyncio.sleep(OWN_TURN_POLL)
        except FileNotFoundError:
            return
        except Exception:
            log.exception("turn scan for %s at its turn end", session_id)
        await self._read_reported(session_id, self._adapter_of(agent_type), path)

    def _read_reported_models(self) -> None:
        """The sweep's read of the reported model of each pane and foreign session whose
        records changed since the last read. A session hage drives reports on its own."""
        if self._reported_reads is not None and not self._reported_reads.done():
            return
        due = []
        for row in self.store.list():
            adapter = self.adapters.get(row.agent_type)
            if (
                adapter is not None
                and adapter.reported_model is not None
                and _own_terminal(row)
                and not self._drives(row)
                and (path := self._read_path(row))
            ):
                due.append((row, adapter, path))
        if due:
            self._reported_reads = asyncio.create_task(self._read_reported_all(due))

    async def _read_reported_all(self, due: list[tuple[Any, Any, str]]) -> None:
        for row, adapter, path in due:
            reported_at = (row.reported or {}).get("at") or 0.0
            await self._read_reported(row.session_id, adapter, path, reported_at)

    async def drain_reported(self) -> None:
        if self._reported_reads is not None:
            await asyncio.gather(self._reported_reads, return_exceptions=True)

    async def _read_reported(
        self, session_id: str, adapter: Any, path: str, newer_than: float | None = None
    ) -> None:
        """Read the records only when they changed since the last read, or since the stored
        report when `newer_than` is given (the first read after a daemon start)."""
        reader = adapter.reported_model if adapter is not None else None
        if reader is None:
            return
        try:
            if adapter.member_written_at is not None and store_file(path) != path:
                mtime = await asyncio.to_thread(adapter.member_written_at, path)
            else:
                mtime = os.stat(store_file(path)).st_mtime
        except OSError:
            return
        if mtime is None:
            return
        last = self._records_read_at.get(session_id)
        if (last is not None and mtime <= last) or (
            last is None and newer_than is not None and mtime <= newer_than
        ):
            return
        self._records_read_at[session_id] = mtime
        try:
            if adapter.records_backwards is None:
                found = await asyncio.to_thread(newest_reported, path, reader)
            else:
                records = adapter.records_backwards
                found = await asyncio.to_thread(lambda: newest_reported_in(records(path), reader))
        except Exception:
            log.exception("reported model of %s", session_id)
            return
        if found is not None:
            self._store_reported(session_id, reported_update(found))

    async def _session_for_hook(
        self, agent_type: str, hook: HookCall, herdr_pane: Any = UNSAID
    ) -> Any:
        """The session this prompt belongs to, adopting it if the sweep has not, and
        filing it by rule as the sweep would: a hook often gets there first.

        A hook firing is proof the session exists and is running right now, which is a
        better reason to adopt than any recency window — so the window does not apply
        here. Serialized, because two prompts arriving together would otherwise adopt
        the same agent session twice and leave the binding ambiguous.
        """
        async with self._adopting:
            agent_session_id = hook.agent_session_id
            now = time.time()
            owner = self._owned_elsewhere(agent_type, agent_session_id)
            if owner:
                raise OperationUnavailable(
                    f"session {agent_session_id} is driven by the hage daemon in {owner}"
                )
            existing = self.store.find_binding(agent_type, agent_session_id)
            if existing is not None:
                self.store.set_activity(existing.session_id, now)
                return self.store.get(existing.session_id)
            if self.store.is_entombed(agent_type, agent_session_id):
                # Someone said they did not want this session in the app. A prompt is
                # not a reason to overrule that; it goes to its own terminal.
                raise OperationUnavailable(
                    f"session {agent_session_id} was forgotten on purpose (hage unforget lifts it)"
                )
            if self.store.waiting_in_pane(agent_type):
                self._pane_agents = await self._read_pane_agents()
            waiting = self._waiting_pane(
                agent_type,
                hook.cwd,
                {agent_session_id, hook.transcript_path},
                pane=None if herdr_pane is UNSAID else herdr_pane or "",
                by_folder=herdr_pane is UNSAID,
            )
            if waiting is not None:
                self.store.set_activity(waiting.session_id, now)
                return self._bind_pane(waiting, agent_session_id, hook.transcript_path)
            row = self.store.adopt(
                session_id=new_session_id(),
                agent_type=agent_type,
                agent_session_id=agent_session_id,
                cwd=hook.cwd,
                transcript_path=hook.transcript_path,
                last_activity_at=now,
                discovered_at=now,
            )
            log.info("adopted %s from a permission hook", row.session_id)
            return self._file_by_rule(row, now)

    async def _rpc_hook_install(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        part = self._hook_part(params)
        result = install_hook(part, self.paths.home, self.paths.socket)
        return {"written": None, **result, "state": self._hook_state(part)}

    async def _rpc_hook_uninstall(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        part = self._hook_part(params, off_too=True)
        result = part.uninstall(self.paths.home)
        skill = s.uninstall(self.paths.home) if (s := _skill_of(part)) else None
        return {**result, "skill": skill, "state": self._hook_state(part)}

    async def _rpc_launchd_install(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        python, path_env = _launchd_program(params)
        job_of = partial(
            launch_agent.daemon_job,
            python=python,
            path_env=path_env,
            stderr=self.paths.daemon_stderr,
        )
        return await self._write_launchd_plist(params, job_of)

    async def _rpc_launchd_webInstall(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        python, path_env = _launchd_program(params)
        port = params.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "port is a number from 1 to 65535")
        job_of = partial(
            launch_agent.web_job,
            python=python,
            path_env=path_env,
            port=port,
            log=self.paths.web_stderr,
        )
        return await self._write_launchd_plist(params, job_of)

    async def _write_launchd_plist(
        self, params: dict[str, Any], job_of: Callable[..., launch_agent.Job]
    ) -> dict[str, Any]:
        if not launch_agent.supported():
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "a LaunchAgent is macOS only")
        if not launch_agent.serves(self.paths.home):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, launch_agent.DEFAULT_HOME_ONLY)
        agent_env = params.get("agentEnv") or {}
        if not isinstance(agent_env, dict) or not all(
            isinstance(v, str) for v in agent_env.values()
        ):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "agentEnv is a map of strings")
        job = job_of(env=launch_agent.agent_env(agent_env))
        try:
            written = await asyncio.to_thread(
                launch_agent.write, job, force=bool(params.get("force"))
            )
        except launch_agent.PlistConflict as exc:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from None
        backup = written["backup"]
        return {
            "plist": str(written["plist"]),
            "label": job.label,
            "backup": str(backup) if backup else None,
            "changed": written["changed"],
        }

    async def _rpc_setup_check(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The check of `hage setup` for its caller (grants: never for an agent)."""
        return {}

    async def _rpc_control_daemon(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The check of `hage daemon start|stop|restart` for its caller (grants: never for an agent)."""
        return {}

    async def _rpc_control_web(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The check of `hage web start|stop|restart` for its caller (grants: never for an agent)."""
        return {}

    async def _rpc_launchd_uninstall(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The check of `hage daemon uninstall` for its caller (grants: never for an agent). The
        CLI unloads the job and removes the plist (#764)."""
        return {}

    async def _rpc_launchd_webUninstall(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The check of `hage web uninstall` for its caller, as `launchd.uninstall` (#908)."""
        return {}

    async def _rpc_uninstall_agents(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What `hage uninstall` removes from each agent: the hook entry, its shim and the skill
        file. A dry run lists them and changes nothing."""
        dry = bool(params.get("dryRun"))
        agents = []
        for agent_type, part in self._all_hook_parts().items():
            found = self._hook_paths(part)
            if not found:
                continue
            if not dry:
                part.uninstall(self.paths.home)
                if skill := _skill_of(part):
                    skill.uninstall(self.paths.home)
            agents.append({"agent": agent_type, "paths": found})
        return {"dryRun": dry, "agents": agents}

    def _all_hook_parts(self) -> dict[str, HookPart]:
        """The adapters' hooks, and the hooks of an agent whose extension is off: its files stay."""
        parts = self._hook_parts()
        for agent_type in self.agents_off:
            off = self.extensions.off_agent(agent_type)
            if agent_type not in parts and off is not None and off.hook is not None:
                parts[agent_type] = off.hook
        return parts

    def _hook_paths(self, part: HookPart) -> list[dict[str, Any]]:
        """Each file, or each entry in a file the user keeps, that an uninstall touches."""
        state = part.state(self.paths.home)
        found: list[dict[str, Any]] = []
        if state.get("installed"):
            # An extension's own file is the entry; a settings file keeps the user's other entries.
            found.append({"path": state["settings"], "entry": state["settings"] != state["shim"]})
        if state.get("shimPresent"):
            found.append({"path": state["shim"], "entry": False})
        skill = _skill_of(part)
        if skill and (s := skill.state(self.paths.home))["present"] and s["owned"]:
            found.append({"path": s["path"], "entry": False})
        unique: dict[str, dict[str, Any]] = {}
        for item in found:
            unique.setdefault(item["path"], item)
        return list(unique.values())

    async def _rpc_hook_prune(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        parts = (
            {params["agent"]: self._hook_part(params, off_too=True)}
            if params.get("agent")
            else self._hook_parts()
        )
        return {"pruned": {agent: part.prune() for agent, part in sorted(parts.items())}}

    async def _rpc_hook_status(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return {"hooks": self.hook_status()}

    def _hook_part(self, params: dict[str, Any], *, off_too: bool = False) -> HookPart:
        agent_type = params.get("agent") or self._default_agent()
        if agent_type in self.agents_off:
            off = self.extensions.off_agent(agent_type) if off_too else None
            if off is None or off.hook is None:
                raise OperationUnavailable(
                    f"the agent {agent_type} is {self._why_off(agent_type)}: turn its extension"
                    " on (see `hage extensions`) and restart the daemon"
                )
            return off.hook
        part = self._adapter_for(agent_type).hook
        if part is None:
            raise UnsupportedOperation(f"{agent_type} has no approval hook to install")
        return part

    def _hook_parts(self) -> dict[str, HookPart]:
        return {
            agent: adapter.hook
            for agent, adapter in self.adapters.items()
            if adapter.hook is not None
        }

    def hook_status(self) -> dict[str, Any]:
        """Recomputed on every ask, never cached: the settings behind it are someone
        else's file and can change without this app hearing about it."""
        status: dict[str, Any] = {}
        for agent_type, part in self._hook_parts().items():
            try:
                status[agent_type] = self._hook_state(part)
            except Exception:  # noqa: BLE001 - a settings file this app does not own
                log.exception("%s could not read its hook state", agent_type)
        return status

    def _hook_state(self, part: HookPart) -> dict[str, Any]:
        state = part.state(self.paths.home)
        if skill := _skill_of(part):
            state["skill"] = skill.state(self.paths.home)
        return state

    def _report_hooks(self) -> None:
        """Said out loud at startup. A hook that is installed but switched off never
        fires, and the difference between that and 'nobody is asking' is invisible.

        A stale shim is replaced here: the agent's entry names the file, not its
        version, and an older shim speaks a message shape this daemon no longer reads."""
        for agent_type, state in self.hook_status().items():
            if state.get("installed") and state.get("stale"):
                self.adapters[agent_type].hook.refresh(self.paths.home, self.paths.socket)
                log.info("%s hook refreshed", agent_type)
            skill = state.get("skill")
            if state.get("installed") and skill and skill["owned"] and not skill["current"]:
                _skill_of(self.adapters[agent_type].hook).install(self.paths.home)
                log.info("%s hage skill refreshed in %s", agent_type, skill["path"])
            if state.get("disabledBy"):
                log.warning(
                    "%s approval hooks cannot run (%s): prompts in foreign %s sessions"
                    " will not reach this app",
                    agent_type,
                    state["disabledBy"],
                    agent_type,
                )
            elif not state.get("installed"):
                log.info(
                    "%s approval hook is not installed; prompts in foreign %s sessions"
                    " stay in their own terminal (hage hook install)",
                    agent_type,
                    agent_type,
                )

    def _report_control(self) -> None:
        """A missing control binary costs only create and resume, so the daemon runs on,
        and says so here rather than at the first create."""
        for adapter in self.adapters.values():
            try:
                adapter.probe()
            except OperationUnavailable as exc:
                log.warning("%s", exc.reason)

    # -- rpc methods: agents -----------------------------------------------

    async def _rpc_agent_sessionEnv(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The variable each agent sets in its commands: the CLI sends these (`_caller`)."""
        return {"names": sorted({a.session_env for a in self.adapters.values() if a.session_env})}

    def access_levels(self) -> list[str]:
        """The access levels that are on for an agent caller."""
        return [level for level, on in self._agent_access().items() if on]

    async def _rpc_session_whoami(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The agent session that runs the command, from `_caller`; `known` is false when
        hage cannot tell."""
        caller = await self._caller_of(params)
        if caller is None:
            return {"known": False}
        row = self.store.get(caller["sessionId"])
        return {
            "known": True,
            "sessionId": row.session_id,
            "name": row.name,
            "task": self.store.get_task(row.task_id).name if row.task_id else None,
            "access": self.access_levels(),
        }

    async def _rpc_agent_list(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What a spawn can choose: each agent, whether it can start a session, and
        whether a session of it can be forked."""
        out = []
        readable, why_none = await self._handoff_agents()
        for agent_type, adapter in self.adapters.items():
            create = adapter.session_capabilities("created").create
            fork = create and adapter.static_capabilities.fork
            seed = agent_type in readable
            seed_reason = (
                None
                if seed
                else why_none or f"hage cannot read a {agent_type} session for a handoff"
            )
            reason = None
            if not create:
                reason = f"hage cannot start {agent_type} sessions; it can only read them"
            elif not fork:
                reason = (
                    f"hage cannot fork a {agent_type} session; a child is seeded with"
                    " its context as text"
                    if seed
                    else f"hage cannot fork a {agent_type} session; a child starts blank"
                )
            pane, pane_reason = self._pane_offer(adapter, create)
            out.append(
                {
                    "agent": agent_type,
                    "create": create,
                    "fork": fork,
                    "seed": seed,
                    "seedReason": seed_reason,
                    "reason": reason,
                    "pane": pane,
                    "paneReason": pane_reason,
                    # Every agent hage starts takes a model in its config (`agent.models`).
                    "models": create,
                    "setConfig": adapter.session_capabilities("created").set_config,
                    "takeOver": adapter.session_capabilities("created").resume,
                    "moveToHerdr": self._move_offer(adapter),
                    "paneViewsSharedWriter": adapter.pane_views_shared_writer,
                    "form": agent_registry.form(
                        agent_type, adapter, self._agent_extensions.get(agent_type)
                    ),
                }
            )
        return {"agents": out, "defaultAgent": self._default_agent()}

    async def _rpc_agent_models(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The agent's model catalog as stored, at once; `refreshing` says a refresh runs."""
        return self.models.get(str(params.get("agent") or ""), refresh=bool(params.get("refresh")))

    @staticmethod
    def _move_offer(adapter: AgentAdapter) -> bool:
        """Whether a live session of this agent can be resumed in a Herdr pane."""
        try:
            return adapter.pane_start(mode=None, prompt=None, resume="x") is not None
        except OperationUnavailable:
            return False

    @staticmethod
    def _pane_offer(adapter: AgentAdapter, create: bool) -> tuple[bool, str | None]:
        """Whether a spawn can run this agent in a Herdr pane, and what it needs there."""
        try:
            pane = create and adapter.pane_start(mode=None, prompt="?") is not None
        except OperationUnavailable as exc:
            return False, exc.reason
        if not pane:
            return False, f"hage cannot start {adapter.agent_type} in a Herdr pane"
        try:
            adapter.pane_start(mode=None, prompt=None)
        except OperationUnavailable as exc:
            return True, exc.reason
        return True, None

    # -- rpc methods: tasks ------------------------------------------------

    async def _rpc_task_new(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The human writes the description; the app derives the handle from it and
        freezes it. Nothing stored here is anything the app made up."""
        description = (params.get("description") or "").strip()
        if not description:
            raise OperationUnavailable(
                "a task is declared, so it needs a description in your own words"
            )
        now = time.time()
        task_id = new_task_id()
        name = params.get("name") or tasks.unique(
            tasks.slug(description), self.store.task_names(), fallback=task_id
        )
        roots = [tasks.normalize_root(r) for r in (params.get("roots") or [])]
        if params.get("dryRun"):
            filed, ties = self._plan_refile(task_id, roots)
            return {"dryRun": True, "name": name, "roots": roots, "filed": filed, "ties": ties}
        row = self.store.create_task(
            task_id=task_id,
            name=name,
            description=description,
            roots=roots,
            launch_cwd=(tasks.normalize_root(params["cwd"]) if params.get("cwd") else None),
            created_at=now,
        )
        # Sessions already adopted predate the rule; a rule declared now should still
        # collect them, or a task created after a day's work would start empty.
        filed = self._refile(row, now)
        caller = await self._caller_of(params)
        joined = None
        # The caller's session joins the task it made; a spawned one follows its root.
        if (
            caller is not None
            and self.store.root_of(caller["sessionId"]).session_id == (caller["sessionId"])
        ):
            self.store.assign_session(caller["sessionId"], task_id, by=AGENT, at=now)
            joined = caller["sessionId"]
        return {**_task(row), "filed": filed, "joined": joined}

    async def _rpc_task_list(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        rows = self.store.list_tasks()
        if not params.get("archived"):
            rows = [r for r in rows if r.archived_at is None]
        return {
            "tasks": [
                {**_task(r), "sessions": len(self.store.sessions_for_task(r.task_id))} for r in rows
            ]
        }

    async def _rpc_task_show(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve_task(params["task"])
        return {
            **_task(row),
            "sessions": [s.session_id for s in self.store.sessions_for_task(row.task_id)],
            "events": [
                {"kind": e.kind, "detail": e.detail, "at": e.at, "sessionId": e.session_id}
                for e in self.store.task_events(row.task_id)
            ],
        }

    async def _rpc_task_rename(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve_task(params["task"])
        await self._only_own_task(params, row.task_id, "task rename")
        return _task(self.store.rename_task(row.task_id, params["name"], time.time()))

    async def _rpc_task_set(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Editing the description is allowed and never re-keys: the handle was frozen
        when the task was created, and re-deriving it would reshuffle grouping under
        whoever is looking at it."""
        row = self.store.resolve_task(params["task"])
        await self._only_own_task(params, row.task_id, "task set")
        now = time.time()
        add = [tasks.normalize_root(r) for r in (params.get("addRoots") or [])]
        drop = {tasks.normalize_root(r) for r in (params.get("rmRoots") or [])}
        roots = [r for r in row.roots if r not in drop]
        roots += [r for r in add if r not in roots]
        if params.get("dryRun"):
            filed, ties = self._plan_refile(row.task_id, roots, row.archived_at is not None)
            return {"dryRun": True, "name": row.name, "roots": roots, "filed": filed, "ties": ties}
        if params.get("description"):
            row = self.store.describe_task(row.task_id, params["description"], now)
        if add or drop:
            row = self.store.set_task_roots(row.task_id, roots, now)
        if params.get("cwd") or params.get("noCwd"):
            row = self.store.set_task_launch_cwd(
                row.task_id,
                None if params.get("noCwd") else tasks.normalize_root(params["cwd"]),
                now,
            )
        return {**_task(row), "filed": self._refile(row, now)}

    async def _rpc_task_archive(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve_task(params["task"])
        archived = not params.get("undo")
        return _task(self.store.set_task_archived(row.task_id, time.time() if archived else None))

    async def _rpc_task_remove(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Deleting a task never deletes sessions — they become unassigned."""
        row = self.store.resolve_task(params["task"])
        orphaned = self.store.remove_task(row.task_id, time.time())
        return {"task": row.name, "unassigned": orphaned}

    async def _rpc_session_assign(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Membership is an app-owned assignment and may change at any time.

        `release` hands the session back to the rules: the human claim is cleared and
        the declared roots get their say at once, rather than at the next root edit.
        """
        row = self.store.resolve(params["sessionId"])
        await self._only_own_session(params, row.session_id, "assign")
        if (
            row.parent_id is not None
            and self.store.root_of(row.session_id).session_id != row.session_id
        ):
            raise OperationUnavailable(
                f"session {row.session_id} was spawned and follows its root's task;"
                f" place the root, {self.store.root_of(row.session_id).session_id}"
            )
        now = time.time()
        if params.get("release"):
            updated = self._file_by_rule(
                self.store.assign_session(row.session_id, None, by=None, at=now), now
            )
        else:
            task = self.store.resolve_task(params["task"]) if params.get("task") else None
            updated = self.store.assign_session(
                row.session_id, task.task_id if task else None, by="human", at=now
            )
        task_row = self.store.get_task(updated.task_id) if updated.task_id else None
        return {
            "sessionId": updated.session_id,
            "task": task_row.name if task_row else None,
            "assignedBy": updated.task_assigned_by,
        }

    async def _rpc_session_archive(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Hidden, not retired. It keeps updating and stays queryable — the app never
        asserts that work is done."""
        row = self.store.resolve(params["sessionId"])
        archived = not params.get("undo")
        updated = self.store.set_session_archived(row.session_id, time.time() if archived else None)
        return {"sessionId": updated.session_id, "archived": updated.archived_at is not None}

    async def _rpc_session_describe(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The human's own words for a session, stored as written. A blank or missing
        description clears it, so there is never an empty string standing in for none.
        `read` changes nothing and gives the description."""
        row = self.store.resolve(params["sessionId"])
        if params.get("read"):
            return {"sessionId": row.session_id, "description": row.description}
        await self._only_own_session(params, row.session_id, "describe")
        description = params.get("description") or None
        if description is not None and not description.strip():
            description = None
        updated = self.store.describe_session(row.session_id, description)
        return {"sessionId": updated.session_id, "description": updated.description}

    async def _rpc_session_name(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Name a session (`name`), clear its name (`clear`), or free a former name
        (`release`). `warning` is set when a named session gets a new name. `dryRun` checks a
        name or clear and says the warning, and saves nothing."""
        if params.get("release"):
            try:
                stone = self.store.forgotten(params["sessionId"])
            except UnknownSession:
                pass
            else:
                await self._only_own_session(params, stone.session_id, "name")
                self.store.release_forgotten_name(stone.session_id, params["release"])
                saved = self._forgotten_form(self.store.forgotten(stone.session_id))
                return {
                    "sessionId": stone.session_id,
                    "name": saved.get("name"),
                    "formerNames": saved.get("formerNames", []),
                    "warning": None,
                }
        row = self.store.resolve(params["sessionId"])
        if params.get("advise"):
            return {"sessionId": row.session_id, "current": row.name, **self._name_advice(row)}
        await self._only_own_session(params, row.session_id, "name")
        asked = [k for k in ("name", "clear", "release") if params.get(k)]
        if len(asked) != 1:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "give one of name, clear and release")
        if params.get("dryRun") and not params.get("release"):
            if row.name_fixed:
                raise SessionNameFixed(row)
            name = (
                self.store.free_name(params["name"], row.session_id) if params.get("name") else None
            )
            return {
                "dryRun": True,
                "sessionId": row.session_id,
                "name": name,
                "formerNames": self.store.former_names(row.session_id),
                "warning": rename_warning(row.name, name),
            }
        warning = None
        if params.get("release"):
            self.store.release_name(row.session_id, params["release"])
        else:
            updated = self.store.name_session(row.session_id, params.get("name"), at=time.time())
            warning = rename_warning(row.name, updated.name)
        updated = self.store.get(row.session_id)
        return {
            "sessionId": updated.session_id,
            "name": updated.name,
            "formerNames": self.store.former_names(updated.session_id),
            "warning": warning,
        }

    def _name_advice(self, row: Any) -> dict[str, Any]:
        """The first source that folds to a name, made untaken (#406)."""
        for source, text in self._name_sources(row):
            if name := self.store.folded_name(text, row.session_id):
                return {"name": name, "source": source, "from": text}
        return {"name": None, "source": None, "from": None}

    def _name_sources(self, row: Any) -> list[tuple[str, str]]:
        """The short sources of a session name, in order, the empty ones left out."""
        ext = self.extensions.row_ext(row.session_id)
        prose, inferred = ext.get("prose", {}), ext.get("inferred", {})
        sources = (
            ("description", row.description),
            ("subject", inferred.get("subject")),
            (
                "reportedTitle",
                prose.get("title")
                or self._agent_title(self.adapters.get(row.agent_type), row.agent_session_id),
            ),
            ("firstMessage", prose.get("firstMessage")),
            ("directory", os.path.basename((row.cwd or "").rstrip("/"))),
        )
        return [(source, text) for source, text in sources if text]

    async def _rpc_session_dismissUnsentPrompt(
        self, params: dict[str, Any], send: Any
    ) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        self.store.set_unsent_prompt(row.session_id, None)
        return {"sessionId": row.session_id}

    async def _rpc_session_dismissInterrupted(
        self, params: dict[str, Any], send: Any
    ) -> dict[str, Any]:
        """Clear the mark a daemon stop left: on one session, or with no sessionId on all."""
        if params.get("sessionId"):
            rows = [self.store.resolve(params["sessionId"])]
        else:
            rows = self.store.interrupted()
        for row in rows:
            self.store.set_interrupted(row.session_id, None)
        return {"dismissed": [row.session_id for row in rows]}

    async def _resume_at_start(self) -> None:
        """At start: the resume that `hage update` asked for, else the setting's. Then the prompts
        the update held (#687)."""
        marker = self._update_marker
        if marker is None:
            if self._resume_interrupted_setting():
                await self._resume_interrupted()
        elif marker["resume"]:
            await self._resume_interrupted(cut_turns=True)
        await self._send_held_prompts()
        if marker is not None:
            hage_update.clear_marker(self.paths)

    async def _resume_interrupted(self, *, cut_turns: bool = False) -> None:
        """The setting's resume at start. A session whose turn was cut waits for a person:
        the cut prompt is never sent again, and only they know whether to go on. An update
        resumes those too, since its restart cut them (`cut_turns`)."""
        for row in self.store.interrupted():
            if row.interrupted.get("turnCut") and not cut_turns:
                continue
            try:
                await self._resume(row.session_id)
            except Exception as exc:
                log.warning("%s: not resumed after the daemon stop: %s", row.session_id, exc)

    async def _send_held_prompts(self) -> None:
        for held in self.store.held_prompts():
            try:
                await self._send_prompt(
                    self.store.resolve(held["sessionId"]), held["text"], held["origin"], False
                )
            except Exception as exc:  # noqa: BLE001 - one held prompt must not hold the rest
                log.warning("%s: a held prompt was not sent: %s", held["sessionId"], exc)
            self.store.release_held_prompt(held["id"])

    async def _end_drain(self) -> None:
        self.drain.end()
        await self._send_held_prompts()

    async def _watch_drain(self) -> None:
        while self.drain.active:
            await asyncio.sleep(hage_update.DRAIN_POLL)
            if self.drain.lapsed():
                log.warning("the update drain ended: no update renewed it")
                await self._end_drain()

    async def _rpc_update_begin(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        self.drain.begin()
        if self._drain_watch is None or self._drain_watch.done():
            self._drain_watch = asyncio.create_task(self._watch_drain())
        return self._update_status(params)

    async def _rpc_update_status(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        self.drain.renew()
        return self._update_status(params)

    async def _rpc_update_end(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        await self._end_drain()
        return {"draining": False}

    def _update_status(self, params: dict[str, Any]) -> dict[str, Any]:
        caller = params.get("caller")
        return {
            "draining": self.drain.active,
            "busy": self._busy_sessions(caller if isinstance(caller, str) else None),
            "pid": os.getpid(),
            "instance": self.instance,
            "restartedByUpdate": self._update_marker is not None,
            "supervisor": found.to_json() if (found := hage_update.supervisor()) else None,
        }

    def _busy_sessions(self, caller: str | None) -> list[dict[str, Any]]:
        """The sessions a restart would cut or leave open, but not the caller's own."""
        reasons: dict[str, list[str]] = {}
        for session_id, live in self.live.items():
            if session_id != caller and live.in_turn:
                reasons.setdefault(session_id, []).append("turn running")
        for ask in self.store.pending_asks():
            if ask.session_id != caller:
                reasons.setdefault(ask.session_id, []).append("ask open")
        return [
            {"sessionId": sid, "name": self.store.get(sid).name or sid, "reasons": why}
            for sid, why in reasons.items()
        ]

    def _retained_label(self, session_id: str) -> dict[str, Any]:
        metadata = self.store.retained_metadata(session_id)
        return (
            {
                **metadata.get("label", {}),
                "savedName": metadata.get("session", {}).get("name"),
                "nameConflicts": metadata.get("nameConflicts", []),
                "warnings": metadata.get("warnings", []),
                "missingMetadata": metadata.get("missingFields", []),
            }
            if metadata
            else {}
        )

    def _forgotten_form(self, stone: Any) -> dict[str, Any]:
        metadata = stone.metadata
        saved = metadata.get("session", {})
        name = saved.get("name")
        return {
            **stone.label,
            "sessionId": stone.session_id,
            "agent": stone.agent_type,
            "agentSessionId": stone.agent_session_id,
            "cwd": stone.cwd,
            "forgottenAt": stone.forgotten_at,
            "name": name,
            "formerNames": [n["name"] for n in metadata.get("names", []) if n["name"] != name],
            "description": saved.get("description"),
            "nameSource": stone.label.get("nameSource") or saved.get("name_source"),
            "createdAt": saved.get("created_at"),
            "lastActivityAt": saved.get("last_activity_at"),
            "parentId": saved.get("parent_id"),
            "parent": metadata.get("parent"),
            "taskId": saved.get("task_id"),
            "task": metadata.get("task"),
            "taskAssignedBy": saved.get("task_assigned_by"),
            "taskAssignedAt": saved.get("task_assigned_at"),
            "mode": saved.get("mode"),
            "config": saved.get("config", {}),
            "metadata": metadata,
            "missingReferences": {"parent": metadata.get("parent"), "task": metadata.get("task")},
            "warnings": metadata.get("warnings", []),
            "missingMetadata": metadata.get("missingFields", []),
        }

    def _forgotten_forms(self) -> list[dict[str, Any]]:
        return [self._forgotten_form(t) for t in self.store.tombstones()]

    async def _rpc_session_forgotten(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return {"tombstones": self._forgotten_forms()}

    def _restore(self, handle: str) -> dict[str, Any]:
        try:
            row = self.store.restore(handle)
        except ValueError as exc:
            raise OperationUnavailable(str(exc)) from exc
        metadata = self.store.retained_metadata(row.session_id)
        why = self._not_resumable(row)
        return {
            "sessionId": row.session_id,
            "agentSessionId": row.agent_session_id,
            "name": row.name,
            "cwd": row.cwd,
            "restored": True,
            "metadata": metadata,
            "missingReferences": self.store.missing_references(row.session_id),
            "warnings": metadata.get("warnings", []),
            "missingMetadata": metadata.get("missingFields", []),
            "resumable": why is None,
            "notResumableReason": why and why[0],
        }

    async def _rpc_session_unforget(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Restore saved identity and filing, independently of discovery or Resume."""
        return self._restore(params["sessionId"])

    def _scan_inventory(self) -> tuple[list[tuple[str, Discovered]], list[dict[str, str]]]:
        found: dict[tuple[str, str], Discovered] = {}
        errors = []
        own_home = str(self.paths.home.expanduser().resolve())
        for agent, adapter in self.adapters.items():
            try:
                for row in adapter.inventory_sessions():
                    if ledger.owner(self.paths.ledger, agent, row.agent_session_id) not in (
                        None,
                        own_home,
                    ):
                        continue
                    key = (agent, row.agent_session_id)
                    previous = found.get(key)
                    if previous is None or row.last_activity_at > previous.last_activity_at:
                        found[key] = row
            except Exception as exc:  # an unavailable root must not hide the other agents
                errors.append({"agent": agent, "error": str(exc)})
        rows = [(agent, row) for (agent, _), row in found.items()]
        rows.sort(key=lambda item: (-item[1].last_activity_at, item[0], item[1].agent_session_id))
        return rows, errors

    def _inventory_snapshot(self, inventory_id: str | None) -> Any:
        if not self._inventory_scan or not self._inventory_id:
            raise OperationUnavailable("no inventory: request an explicit scan first")
        if inventory_id is not None and inventory_id != self._inventory_id:
            raise OperationUnavailable("inventory expired: use the current inventory or scan again")
        return self._inventory_scan

    async def _rpc_session_inventory(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        offset, limit = params.get("offset", 0), params.get("limit", 50)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "offset is 0 or more; limit is 1..200")
        if params.get("scan"):
            if self._inventory_scan is not None and not self._inventory_scan.done():
                raise OperationUnavailable("an inventory scan is already running")
            self._inventory_id = new_request_id()
            self._inventory_at = time.time()
            self._inventory_scan = asyncio.create_task(asyncio.to_thread(self._scan_inventory))
        scan = self._inventory_snapshot(params.get("inventoryId"))
        inventory_id = self._inventory_id
        # Stay inside the extension deadline; slow scans are polled by snapshot id.
        await asyncio.wait({scan}, timeout=25)
        if not scan.done():
            return {
                "inventoryId": inventory_id,
                "scanning": True,
                "items": [],
                "total": None,
                "nextOffset": None,
                "errors": [],
            }
        rows, errors = scan.result()
        known = {
            (r.agent_type, r.agent_session_id)
            for r in (*self.store.list(), *self.store.tombstones())
            if r.agent_session_id is not None
        }
        rows = [(agent, row) for agent, row in rows if (agent, row.agent_session_id) not in known]

        def labels() -> list[dict[str, Any]]:
            items = []
            for agent, row in rows[offset : offset + limit]:
                try:
                    label = self.adapters[agent].inventory_label(row)
                except (OSError, ValueError) as exc:
                    label = {"agentTitle": None, "firstPrompt": None, "labelError": str(exc)}
                items.append(
                    {
                        "agent": agent,
                        "agentSessionId": row.agent_session_id,
                        "cwd": row.cwd,
                        "path": row.path or _store_of(self.adapters[agent], row),
                        "lastActivityAt": row.last_activity_at,
                        **label,
                    }
                )
            return items

        return {
            "inventoryId": inventory_id,
            "scanning": False,
            "items": await asyncio.to_thread(labels),
            "total": len(rows),
            "nextOffset": offset + limit if offset + limit < len(rows) else None,
            "errors": errors,
            "scannedAt": self._inventory_at,
        }

    def _inventory_adopt(
        self, inventory_id: str, agent: str, agent_session_id: str
    ) -> dict[str, Any]:
        scan = self._inventory_snapshot(inventory_id)
        if not scan.done():
            raise OperationUnavailable("inventory is still scanning")
        found = next(
            (
                row
                for kind, row in scan.result()[0]
                if kind == agent and row.agent_session_id == agent_session_id
            ),
            None,
        )
        if found is None:
            raise OperationUnavailable("session is not in this inventory")
        if self.store.is_entombed(agent, agent_session_id):
            raise OperationUnavailable("session is forgotten: use Restore instead")
        adopted: list[str] = []
        row = self._adopt(agent, found, time.time(), adopted)
        if row is None:
            raise OperationUnavailable("this inventory session belongs to another hage home")
        return {
            "sessionId": row.session_id,
            "agentSessionId": row.agent_session_id,
            "adopted": bool(adopted),
        }

    async def _rpc_session_inventoryAdopt(
        self, params: dict[str, Any], send: Any
    ) -> dict[str, Any]:
        return self._inventory_adopt(
            params["inventoryId"], params["agent"], params["agentSessionId"]
        )

    def _snapshot_found(self, agent: str, agent_session_id: str) -> Discovered:
        scan = self._inventory_snapshot(None)
        if not scan.done():
            raise OperationUnavailable("inventory is still scanning")
        found = _inventory_row(scan.result()[0], agent, agent_session_id)
        if found is None:
            raise OperationUnavailable("session is not in the last inventory: scan again")
        return found

    async def _disk_read(
        self, agent: str, agent_session_id: str, cursor: dict[str, Any] | None, budget: int
    ) -> dict[str, Any]:
        """The messages of an On disk session, read from its transcript without adopting it.
        The same messages the feed gives a session hage holds (no turn numbers)."""
        found = self._snapshot_found(agent, agent_session_id)
        adapter = self.adapters[agent]
        path, read = await asyncio.to_thread(_read_on_disk, adapter, found, cursor, budget)
        if path is None:
            raise OperationUnavailable("session has no transcript on disk")
        return {
            "path": path,
            "cwd": found.cwd,
            "messages": messages_of(read.updates, turns=[], cwd=found.cwd),
            "cursor": asdict(read.cursor),
            "reset": read.reset,
            "truncated": read.truncated,
        }

    async def _adopt_binding(self, agent: str, agent_session_id: str) -> dict[str, Any]:
        """Adopt one On disk session by its binding, after a fresh scan of its agent's roots."""
        if agent not in self.adapters:
            raise OperationUnavailable(f"no agent {agent!r}")
        if self.store.is_entombed(agent, agent_session_id):
            raise OperationUnavailable("session is forgotten: use Restore instead")
        rows, _ = await asyncio.to_thread(self._scan_inventory)
        found = _inventory_row(rows, agent, agent_session_id)
        if found is None:
            raise OperationUnavailable("no session on disk has this binding")
        adopted: list[str] = []
        row = self._adopt(agent, found, time.time(), adopted)
        if row is None:
            raise OperationUnavailable("this session belongs to another hage home")
        return {
            "sessionId": row.session_id,
            "agentSessionId": row.agent_session_id,
            "adopted": bool(adopted),
        }

    def _refile(self, task: Any, now: float) -> list[str]:
        """Apply a task's roots to sessions that are already known and unassigned."""
        filed, _ = self._plan_refile(task.task_id, task.roots, task.archived_at is not None)
        for session_id in filed:
            self.store.assign_session(session_id, task.task_id, by="rule", at=now)
        return filed

    def _plan_refile(
        self, task_id: str, roots: list[str], archived: bool = False
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """What this task's roots would file, and which sessions they would tie for.

        Only the unassigned, and never the kept out: a rule never overrules a
        placement, whoever made it. The other tasks' roots are weighed too, so a tie
        stays a tie whichever task is edited next. The dry run and the write both come
        from here, so a preview cannot disagree with what it previews.
        """
        if not roots or archived:
            return [], []
        all_roots = {**self._matching_roots(), task_id: roots}
        names = {t.task_id: t.name for t in self.store.list_tasks()}
        filed: list[str] = []
        ties: list[dict[str, Any]] = []
        for row in self.store.list():
            if (
                row.task_id is not None
                or row.task_assigned_by == "human"
                or row.parent_id is not None
                or self.store.missing_references(row.session_id).get("task") is not None
            ):
                continue
            found = tasks.contenders(row.cwd, all_roots)
            if task_id not in found:
                continue
            if len(found) == 1:
                filed.append(row.session_id)
            else:
                ties.append(
                    {
                        "sessionId": row.session_id,
                        "tasks": sorted(names.get(t, t) for t in found),
                    }
                )
        return filed, ties

    async def _rpc_daemon_ping(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        migration = self.store.migration
        return {
            "ok": True,
            "sessions": len(self.live),
            "drivenSessions": sum(1 for live in self.live.values() if live.agent is not None),
            "instance": self.instance,
            "restartedByUpdate": self._update_marker is not None,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
            "codePath": version_check.CODE_PATH,
            "draining": self.drain.active,
            "updateNotice": self._notices.get("updateNotice"),
            "pid": os.getpid(),
            "migration": None
            if migration is None
            else {
                "from": migration.from_version,
                "to": migration.to_version,
                "backup": str(migration.backup) if migration.backup else None,
            },
        }

    async def _rpc_session_new(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        if await self._caller_of(params) is None:
            return await self._new_session(params)
        if params.get("description") is not None:
            raise OperationUnavailable(
                "a session an agent starts takes no description: a Description is the human's"
                " own words, and the human sets it"
            )
        return await self._new_session(params, placer=AGENT)

    async def extension_create(
        self,
        agent: str,
        *,
        extension: str,
        cwd: str | None,
        name: str,
        model: str | None,
        standing: str | None,
        task: str | None,
        fixed_name: bool,
        effort: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
        sender: str | None = None,
        fork_of: str | None = None,
        started_by: str | None = None,
        indexed: bool = True,
    ) -> dict[str, Any]:
        """`hage.session.create` (#411): a driven session, headless, filed by `extension`.
        With `fork_of` (#710), a fork of that session, its lineage child. A first `prompt`
        starts a turn from the extension at hop 0. `indexed` False keeps it out of search."""
        try:
            adapter = self._adapter_for(agent)
            if standing and adapter.standing_route is None:
                raise UnsupportedOperation(f"{agent} takes no standing text")
            params: dict[str, Any] = {
                "agent": agent,
                "runsIn": "hage",
                "name": self.store.advised_name(name),
            }
            if cwd:
                params["cwd"] = cwd
            config = {k: v for k, v in (("model", model), ("effort", effort)) if v}
            if config:
                params["config"] = config
            if mode:
                params["mode"] = mode
            if task:
                params["task"] = task
            if prompt:
                params["prompt"] = prompt
            if fork_of:
                params["parent"] = fork_of
                params["start"] = "fork"
            made = await self._new_session(
                params,
                placer=EXTENSION,
                standing=standing,
                fixed_name=fixed_name,
                first_origin={
                    "from": "extension",
                    "extension": extension,
                    "sender": sender,
                    "hop": 0,
                    "origin": None,
                    "rule": None,
                },
                started_by=started_by,
                started_by_ext=extension,
                unindexed=not indexed,
            )
        except Exception as exc:
            # A refusal and an agent that did not start are one error to the extension.
            log.info("the extension %s could not create a session: %r", extension, exc)
            raise ValueError(str(exc) or type(exc).__name__) from exc
        log.info("%s: created by the extension %s", made["sessionId"], extension)
        return made

    async def _new_session(
        self,
        params: dict[str, Any],
        *,
        placer: str = HUMAN,
        standing: str | None = None,
        fixed_name: bool = False,
        first_origin: dict[str, Any] | None = None,
        started_by: str | None = None,
        started_by_ext: str | None = None,
        unindexed: bool = False,
    ) -> dict[str, Any]:
        runs_in = params.get("runsIn") or "hage"
        if runs_in not in ("hage", "pane"):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"runsIn is 'hage' or 'pane', not {runs_in!r}"
            )
        parent = self.store.resolve(params["parent"]) if params.get("parent") else None
        if params.get("name"):
            self.store.free_name(params["name"])
        if parent is not None and params.get("task"):
            raise OperationUnavailable(
                "a spawned session follows its root's task; place the root instead"
            )
        start, fork = (
            await self._spawn_start(parent, params) if parent is not None else ("blank", None)
        )
        agent_type = parent.agent_type if fork else params.get("agent") or self._default_agent()
        task = self.store.resolve_task(params["task"]) if params.get("task") else None
        # The daemon's own cwd is wherever it happened to be started and means nothing,
        # so it is never a fallback: the caller stated a directory, or the parent or the
        # task has one. The app does not pick a place to run an agent on your behalf.
        cwd = (
            params.get("cwd")
            or (parent.cwd if parent else None)
            or (task.launch_cwd if task else None)
        )
        if not cwd:
            raise OperationUnavailable(
                f"no directory to start in: task {task.name!r} declares no default"
                f" launch cwd, so this session needs an explicit one"
                if task
                else "no directory to start in"
            )
        # The page cannot expand `~`; a shell would have.
        cwd = os.path.expanduser(cwd)
        if not self.is_directory(cwd):
            raise OperationUnavailable(f"no such directory: {cwd}")
        mode = params.get("mode") or (parent.mode if fork else None)
        config = params.get("config") or {}
        adapter = self._adapter_for(agent_type)
        if not adapter.session_capabilities("created").create:
            raise UnsupportedOperation(
                f"{agent_type} cannot start sessions; its sessions can only be read"
            )
        if params.get("mode") and params["mode"] not in adapter.modes:
            raise OperationUnavailable(
                f"{agent_type} has no mode {params['mode']!r};"
                f" it offers: {', '.join(adapter.modes) or 'none'}"
            )
        if runs_in == "pane":
            return await self._new_in_pane(params, adapter, parent, start, fork, task, cwd, mode)
        self._refuse_prompt(agent_type, params.get("prompt") or "")
        adapter.probe()
        await adapter.check_create(config)

        # The app mints its own id first; the agent's is bound when it arrives.
        session_id = new_session_id()
        seeded = await self._handoff(session_id, parent) if start == "seed" else None
        seed, read_dirs = (seeded["prompt"], seeded["readDirs"]) if seeded else (None, [])
        self.store.create_session(
            session_id=session_id,
            agent_type=agent_type,
            origin="created",
            cwd=cwd,
            mode=mode,
            created_at=time.time(),
            parent_id=parent.session_id if parent else None,
            forked=fork is not None,
            seed=seed,
        )
        self._name_spawn(session_id, parent, params.get("name"), source=placer)
        if fixed_name:
            self.store.fix_name(session_id)
        if fork is not None:
            standing = standing or parent.standing
        if standing:
            self.store.set_standing(session_id, standing)
        live = LiveSession(session_id, self.journal)
        self.live[session_id] = live
        spawned = time.time()
        try:
            standing = await self._standing(
                adapter, session_id, task_id=self._spawn_task_id(parent, task)
            )
            if fork is not None:
                agent = await adapter.fork_session(
                    parent=fork,
                    mode=mode,
                    on_update=self._sink_for(live, adapter),
                    config=config,
                    on_permission=self._gate_for(session_id),
                    **standing,
                    **self._own_id(adapter, session_id),
                )
            else:
                agent = await adapter.create_session(
                    cwd=cwd,
                    mode=mode,
                    on_update=self._sink_for(live, adapter),
                    config=config,
                    on_permission=self._gate_for(session_id),
                    read_dirs=read_dirs,
                    **standing,
                    **self._own_id(adapter, session_id),
                )
        except Exception:
            self.live.pop(session_id, None)
            self._forget_position(session_id)
            if fork is not None or placer == EXTENSION:
                # A refused fork, or an extension's create, started nothing: no row stays
                # behind for it, so a retry gets the same name.
                self._drop_read_path(session_id)
                self.store.remove(session_id)
                self._drop_handoff(session_id)
            else:
                self.store.set_liveness(session_id, "exited-crashed")
            raise

        live.agent, live.agent_at = agent, spawned
        row = self._bind(self.store.get(session_id), agent.agent_session_id)
        await self._begin_journal(live, row)
        task = self._place_spawn(session_id, parent, task, params.get("description"), placer)
        effective = getattr(agent, "mode", None) or mode
        if effective:
            self.store.set_mode(session_id, effective)
        # Only what the app stated. What it never stated it must never re-state:
        # a config the app did not choose is not a setting it is entitled to pin.
        stated = dict(getattr(agent, "config", {}) or {})
        if stated:
            self.store.set_config(session_id, stated)
        if started_by and started_by_ext:
            self.store.set_started_by(session_id, extension=started_by_ext, label=started_by)
        if unindexed:
            self.store.set_unindexed(session_id)
        prompt = params.get("prompt") or ""
        request_id = None
        if prompt.strip():
            turn = self._start_turn(live, prompt, first_origin or _origin(params))
            request_id = live.request_ids[turn]
        return {
            "sessionId": session_id,
            "agentSessionId": row.agent_session_id,
            "agent": agent_type,
            "cwd": cwd,
            "mode": effective,
            "config": stated,
            "capabilities": agent.capabilities.__dict__,
            "gate": self._gate(agent_type, effective),
            "task": task.name if task else None,
            "parentId": parent.session_id if parent else None,
            "start": start,
            "forked": fork is not None,
            "seeded": start == "seed",
            "description": self.store.get(session_id).description,
            "name": self.store.get(session_id).name,
            "prompted": bool(prompt.strip()),
            "requestId": request_id,
        }

    def _name_spawn(
        self, session_id: str, parent: Any, name: str | None, *, source: str = HUMAN
    ) -> None:
        """Name a spawn as soon as its row exists, before its agent starts: a name taken in
        the meantime refuses the spawn, and no agent runs for it."""
        if not (name or parent is not None):
            return
        try:
            self.store.name_session(
                session_id,
                name or self.store.child_name(parent),
                at=time.time(),
                source=source if name else "spawn",
            )
        except SessionNameRefused:
            self._drop_read_path(session_id)
            self.store.remove(session_id)
            self._drop_handoff(session_id)
            raise

    def _spawn_task_id(self, parent: Any, task: Any) -> str | None:
        """The task `_place_spawn` files a new session under."""
        if parent is not None:
            return self.store.root_of(parent.session_id).task_id
        return task.task_id if task is not None else None

    def _place_spawn(
        self, session_id: str, parent: Any, task: Any, description: str | None, placer: str = HUMAN
    ) -> Any:
        """The spawn's description and task; returns the task it is filed under."""
        if (description or "").strip():
            self.store.describe_session(session_id, description)
        if parent is not None:
            root = self.store.root_of(parent.session_id)
            if root.task_id is not None or root.task_assigned_by is not None:
                self.store.assign_session(
                    session_id, root.task_id, by=root.task_assigned_by, at=time.time()
                )
            return self.store.get_task(root.task_id) if root.task_id else None
        if task is not None:
            # Stated, so `human` (or the `extension` that created it): a created session is
            # never filed by rule, as the one starting it said where it goes.
            self.store.assign_session(session_id, task.task_id, by=placer, at=time.time())
        return task

    async def _new_in_pane(
        self,
        params: dict[str, Any],
        adapter: AgentAdapter,
        parent: Any,
        start: str,
        fork: ForkSource | None,
        task: Any,
        cwd: str,
        mode: str | None,
    ) -> dict[str, Any]:
        """A session whose agent runs as its own CLI in a Herdr pane, the one writer.

        hage records it and returns the argv; the bridge opens the pane. A fork is made
        here over ACP first, and the pane resumes it: one writer at any time.
        """
        agent_type = adapter.agent_type
        # Only a stated config is passed: with none, the agent keeps its own defaults.
        stated = dict(params.get("config") or {})
        configured = {"config": stated} if stated else {}
        # A trailing line break alone would keep the prompt off argv.
        prompt = (params.get("prompt") or "").strip() or None
        session_id = new_session_id()
        read_dirs: list[str] = []
        first = prompt
        if fork is None and start == "seed":
            # hage sends nothing to a pane later, so the handoff goes in now: alone, when no
            # prompt of the person's comes with it.
            seeded = await self._handoff(session_id, parent, one_line=True)
            first = seeded["prompt"] + (prompt or seeded["alone"])
            read_dirs = seeded["readDirs"]
        on_argv, later = first, None
        if first is not None and (
            not adapter.pane_prompt_on_argv or HERDR_ARGV_REFUSES.search(first)
        ):
            # The bridge sends it with `herdr agent prompt` once the agent is ready.
            on_argv, later = None, first
        try:
            pane = adapter.pane_start(mode=mode, prompt=on_argv, read_dirs=read_dirs, **configured)
            if pane is None:
                raise UnsupportedOperation(f"{agent_type} cannot run in a Herdr pane")
            if fork is not None:
                # Refused before the fork exists: a pane that cannot resume would leave it behind.
                await asyncio.to_thread(
                    adapter.pane_start, mode=mode, prompt=None, resume=fork.agent_session_id
                )
                forked_id, forked_mode = await self._fork_and_let_go(adapter, fork, mode)
                pane = await asyncio.to_thread(
                    adapter.pane_start,
                    mode=forked_mode,
                    prompt=on_argv,
                    resume=forked_id,
                    **configured,
                )
        except Exception:
            self._drop_handoff(session_id)
            raise
        # Asked only now: Herdr can take 10 s, and a refused start must not wait for it.
        try:
            named = await asyncio.to_thread(adapter.herdr_names_sessions)
        except Exception:
            # A fork may exist by now: a failed check must not lose its row.
            log.warning("%s: the Herdr naming check failed", agent_type, exc_info=True)
            named = False
        unsent = None
        if later and adapter.pane_prompt_waits_for_session and not named:
            unsent, later = later, None
        self.store.create_session(
            session_id=session_id,
            agent_type=agent_type,
            origin="created",
            cwd=cwd,
            mode=pane.mode,
            created_at=time.time(),
            liveness="unknown",
            parent_id=parent.session_id if parent else None,
            forked=fork is not None,
            runs_in="pane",
            seeded=start == "seed",
        )
        if stated:
            self.store.set_config(session_id, stated)
        if unsent:
            self.store.set_unsent_prompt(
                session_id, {"text": unsent, "reason": NOT_NAMED_REASON, "at": time.time()}
            )
        self._name_spawn(session_id, parent, params.get("name"))
        if pane.agent_session_id:
            self._bind_pane(self.store.get(session_id), pane.agent_session_id, None)
        task = self._place_spawn(session_id, parent, task, params.get("description"))
        row = self.store.get(session_id)
        return {
            "sessionId": session_id,
            "agentSessionId": row.agent_session_id,
            "agent": agent_type,
            "cwd": cwd,
            "mode": pane.mode,
            "config": stated,
            "runsIn": "pane",
            "pane": {
                "argv": pane.argv,
                "kind": agent_type,
                "cwd": cwd,
                **({"prompt": later} if later else {}),
                **(
                    {"promptWaitsForSession": True}
                    if later and adapter.pane_prompt_waits_for_session
                    else {}
                ),
                **self._pane_env(adapter, session_id, pane),
            },
            "task": task.name if task else None,
            "parentId": parent.session_id if parent else None,
            "start": start,
            "forked": fork is not None,
            "seeded": start == "seed",
            "description": row.description,
            "name": row.name,
            "prompted": prompt is not None or start == "seed",
            # The unsent prompt's note says the same cause, where its text can be copied.
            **({} if named or unsent else {"paneNote": PANE_NOT_NAMED}),
        }

    async def _fork_and_let_go(
        self, adapter: AgentAdapter, fork: ForkSource, mode: str | None
    ) -> tuple[str, str | None]:
        """Fork over ACP, then end hage's process, so the pane can resume the fork."""

        async def nobody_answers(tool_call: Any, options: Any) -> None:
            return None

        adapter.probe()
        agent = await adapter.fork_session(
            parent=fork,
            mode=mode,
            on_update=lambda _: None,
            config={},
            on_permission=nobody_answers,
        )
        forked_mode = getattr(agent, "mode", None) or mode
        await agent.stop()
        # A dead process may still be writing; the pane must not start before it is done.
        await asyncio.sleep(adapter.resume_linger)
        return agent.agent_session_id, forked_mode

    def _bind(self, row: Any, agent_session_id: str) -> Any:
        """Give a session hage started its agent's id. A foreign row the sweep or a hook
        made for the same id first is this session, adopted in the race: it is removed."""
        other = self.store.find_binding(row.agent_type, agent_session_id)
        if other is not None and other.session_id != row.session_id:
            if other.origin != "foreign":
                raise OperationUnavailable(
                    f"{row.agent_type} session {agent_session_id} is already {other.session_id}"
                )
            self._drop_read_path(other.session_id)
            self.store.remove(other.session_id, into=row.session_id)
            self.live_pids.pop(other.session_id, None)
            log.info("removed %s: it is session %s", other.session_id, row.session_id)
        row = self.store.bind_agent_session(row.session_id, agent_session_id)
        self._claim(row.agent_type, agent_session_id)
        return row

    def _bind_pane(self, row: Any, agent_session_id: str, path: str | None) -> Any:
        self._bind(row, agent_session_id)
        if path:
            self.store.set_transcript(row.session_id, path)
        return self.store.get(row.session_id)

    def _waiting_pane(
        self,
        agent_type: str,
        cwd: str | None,
        names: set[Any],
        *,
        pane: str | None = None,
        by_folder: bool = True,
    ) -> Any:
        """The pane session waiting for this agent session. Herdr knows which pane runs it:
        its agent there names the session (`names`: the id or the file), or `pane` is that
        pane. Without Herdr, or from a hook that cannot say its pane, the oldest waiting
        session of this agent and directory."""
        rows = self.store.waiting_in_pane(agent_type)
        agents = self._pane_agents
        if agents is not None:
            for r in rows:
                agent = agents.get(herdr.agent_name(r.session_id))
                if agent and (agent.session in names - {None} or (pane and agent.pane_id == pane)):
                    return r
            if not by_folder:
                return None
        if not cwd:
            return None
        return next((r for r in rows if os.path.realpath(r.cwd) == os.path.realpath(cwd)), None)

    async def _read_pane_agents(self) -> dict[str, herdr.PaneAgent] | None:
        return await (self.read_pane_agents or herdr.pane_agents)()

    async def _settle_panes(self, now: float) -> None:
        """Herdr's agent list decides each waiting pane session: its agent named a session,
        so it is bound; or its agent is gone before it named one, so it ended."""
        waiting = self.store.waiting_in_pane()
        self._pane_agents = await self._read_pane_agents() if waiting else None
        if self._pane_agents is None:
            return
        for row in waiting:
            agent = self._pane_agents.get(herdr.agent_name(row.session_id))
            if agent is None:
                if now - row.created_at > PANE_GRACE and self._pid_of(row.session_id) is None:
                    log.info(
                        "%s: its agent left its pane before it named a session", row.session_id
                    )
                    self.store.mark_exited(
                        row.session_id,
                        liveness="unknown",
                        reason="its agent ended before its first prompt",
                        exited_at=now,
                    )
            elif agent.session:
                with contextlib.suppress(OperationUnavailable):
                    self._bind_seen(row, agent.session, agent.kind)

    def _bind_seen(self, row: Any, value: str, kind: str | None) -> Any:
        """Bind a pane session to the session Herdr saw its agent name: an id, or a file."""
        path = None
        if kind == "path":
            path = value if os.path.isfile(value) else None
            value = self.adapters[row.agent_type].files.identity(path)[0] if path else None
        return self._bind_pane(row, value, path) if value else row

    async def _rpc_session_paneStarted(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The bridge's report of `herdr agent start`: the session Herdr saw, or why no
        agent started. A start that ran nothing leaves no row, unless it failed after the
        page had its reply: then the row stays, exited, so the page can say why (#195)."""
        row = self.store.resolve(params["sessionId"])
        if row.runs_in != "pane":
            raise OperationUnavailable(f"session {row.session_id} does not run in a Herdr pane")
        if params.get("unsentPrompt"):
            unsent = params["unsentPrompt"]
            log.warning(
                "%s: its first prompt was not sent (%s)", row.session_id, unsent.get("reason")
            )
            self.store.set_unsent_prompt(
                row.session_id,
                {"text": unsent["text"], "reason": unsent.get("reason"), "at": time.time()},
            )
            return {"sessionId": row.session_id, "removed": False}
        if params.get("error"):
            # The process may run though no sweep has seen it yet: look before removing.
            swept = await self.sweep()
            row = self.store.get(row.session_id)
            if self._pid_of(row.session_id) is None:
                # A conversation moved here (#191) has a transcript: it stays, exited.
                if not row.transcript_path and swept["read"]:
                    self._drop_handoff(row.session_id)
                    log.warning("%s: its pane did not start (%s)", row.session_id, params["error"])
                    if not params.get("afterReply"):
                        self._drop_read_path(row.session_id)
                        self.store.remove(row.session_id)
                        return {"sessionId": row.session_id, "removed": True}
                self.store.mark_exited(
                    row.session_id,
                    liveness="unknown",
                    reason=f"its pane did not start: {params['error']}",
                    exited_at=time.time(),
                )
            return {"sessionId": row.session_id, "removed": False}
        seen = params.get("agentSession") or {}
        value = seen.get("value")
        if row.agent_session_id is None and value:
            row = self._bind_seen(row, value, seen.get("kind"))
        # The agent is ready in its pane: find its process and file now, not at the next sweep.
        await self.sweep()
        row = self.store.get(row.session_id)
        return {
            "sessionId": row.session_id,
            "agentSessionId": row.agent_session_id,
            "removed": False,
        }

    async def _spawn_start(
        self, parent: Any, params: dict[str, Any]
    ) -> tuple[str, ForkSource | None]:
        """How a child of `parent` starts: `fork`, `seed` (a text handoff of the parent's
        context, #176) or `blank`. Unstated: a fork where it can be one, else a seed where
        the parent has a conversation hage can read, else blank. `fork: false` is the
        older way to say "not a fork"."""
        start = params.get("start")
        if start not in (None, "fork", "seed", "blank"):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"start is 'fork', 'seed' or 'blank', not {start!r}"
            )
        if start is None and params.get("fork") is not None:
            start = "fork" if params["fork"] else None
            asked: bool | None = bool(params["fork"])
        else:
            asked = None if start is None else start == "fork"
        fork = await self._fork_source(parent, params, asked)
        if fork is not None:
            return "fork", fork
        if start == "blank":
            return "blank", None
        readable, why_none = await self._handoff_agents()
        if await asyncio.to_thread(self._read_path, parent) and parent.agent_type in readable:
            return "seed", None
        if start == "seed" and why_none:
            raise OperationUnavailable(why_none)
        if start == "seed" and parent.agent_type not in readable:
            raise OperationUnavailable(
                f"hage cannot read a {parent.agent_type} session for a handoff;"
                " start the child blank"
            )
        if start == "seed":
            raise OperationUnavailable(
                f"nothing to hand off yet: {parent.session_id} has no conversation on disk"
                " (it has had no reply); start the child blank"
            )
        return "blank", None

    async def _handoff(
        self, session_id: str, parent: Any, one_line: bool = False
    ) -> dict[str, Any]:
        """The handoff extension's `seed`: the preamble for the child's first prompt, the
        first prompt when the person gives none, and the directories the child reads."""
        try:
            seeded = await self.extensions.call(
                handoff.ID,
                "seed",
                {
                    "sessionId": parent.session_id,
                    "childId": session_id,
                    "dir": str(self._handoff_dir(session_id)),
                    "oneLine": one_line,
                },
                Call("daemon"),
            )
        except jsonrpc.RpcError as exc:
            if self.extensions.meta(handoff.ID) is None:
                raise OperationUnavailable(handoff.OFF) from exc
            raise OperationUnavailable(
                f"cannot hand off {parent.session_id}: {exc.message}"
            ) from exc
        if seeded["error"]:
            raise OperationUnavailable(f"cannot hand off {parent.session_id}: {seeded['error']}")
        return seeded

    async def _handoff_agents(self) -> tuple[set[str], str | None]:
        """The agents whose sessions the handoff extension reads, or why it reads none."""
        if self.extensions.meta(handoff.ID) is None:
            return set(), handoff.OFF
        try:
            found = await self.extensions.call(handoff.ID, "agents", None, Call("daemon"))
        except jsonrpc.RpcError as exc:
            if self.extensions.meta(handoff.ID) is None:
                return set(), handoff.OFF
            return set(), f"the handoff extension did not answer: {exc.message}"
        return set(found["agents"]), None

    def _handoff_dir(self, session_id: str) -> Path:
        return self.paths.handoffs / session_id

    def _read_dirs(self, row: Any) -> list[str]:
        folder = self._handoff_dir(row.session_id)
        return [str(folder)] if row.seeded and folder.is_dir() else []

    def _drop_handoff(self, session_id: str) -> None:
        shutil.rmtree(self._handoff_dir(session_id), ignore_errors=True)

    async def _fork_source(
        self, parent: Any, params: dict[str, Any], asked: bool | None
    ) -> ForkSource | None:
        """What a spawn from `parent` forks, or `None` for a child that is not a fork.

        Fork is on by default where the parent's agent can fork and no other agent was
        named. A fork locks the agent and the directory: it is the parent's
        conversation, and both agents that fork look the parent up by its `cwd`.
        """
        adapter = self.adapters.get(parent.agent_type)
        can = adapter is not None and adapter.static_capabilities.fork
        named = params.get("agent")
        if asked is None:
            asked = can and named in (None, parent.agent_type)
        if not asked:
            return None
        if not can:
            raise UnsupportedOperation(f"{parent.agent_type} cannot fork a session")
        if named not in (None, parent.agent_type):
            raise OperationUnavailable(
                f"a fork locks the agent: the parent is a {parent.agent_type} session"
            )
        if params.get("cwd") not in (None, parent.cwd):
            raise OperationUnavailable(f"a fork starts in its parent's directory, {parent.cwd}")
        path = await asyncio.to_thread(self._read_path, parent)
        if not parent.agent_session_id or not path:
            raise OperationUnavailable(
                f"nothing to fork yet: {parent.session_id} has no conversation on disk"
                " (it has had no reply); start the child blank"
            )
        return ForkSource(
            agent_session_id=parent.agent_session_id,
            cwd=parent.cwd,
            path=path,
            busy=await self._mid_turn(parent),
        )

    async def _mid_turn(self, row: Any) -> bool:
        live = self.live.get(row.session_id)
        if live is not None and live.agent is not None:
            return live.in_turn
        if self._pid_of(row.session_id) is None:
            return False
        adapter = self.adapters[row.agent_type]
        path = await asyncio.to_thread(self._read_path, row)
        turns = await self.turns.turns(row.session_id, adapter, path, live=True)
        return bool(turns) and turns[-1]["end_offset"] is None

    async def _rpc_session_prompt(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        await self._not_on_own_session(params, row, "prompt")
        origin = await self._prompt_origin(params)
        if origin.get("from") == "session" and origin["hop"] >= hops.limit(
            _read_settings(self.paths.settings)
        ):
            raise OperationUnavailable(hops.REFUSED)
        return await self._send_prompt(row, params["text"], origin, params.get("wait", True))

    async def _prompt_origin(self, params: dict[str, Any]) -> dict[str, Any]:
        """A prompt from an agent session starts its turn as an agent message does: the caller
        is the sender, at the hop of its running turn plus one (#757, #806). The human's stays
        `_origin`."""
        origin = _origin(params)
        caller = await self._caller_of(params)
        if caller is None:
            return origin
        sender = caller["sessionId"]
        hop = (turn["hop"] if (turn := self.extension_turn(sender)) else 0) + 1
        return {
            **origin,
            **_session_starter(sender, hop),
            "senderLabel": self._session_label(sender),
        }

    def _session_label(self, session_id: str) -> str:
        try:
            name = self.store.get(session_id).name
        except UnknownSession:
            return f"session {session_id}"
        return f'session "{name}"' if name else f"session {session_id}"

    async def _send_prompt(
        self, row: Any, text: str, origin: dict[str, Any], wait: bool
    ) -> dict[str, Any]:
        """`sent` says what the prompt did: `started` a turn, or, during a turn, `steered`
        it, `queued` behind it or `interrupted` it. Only a started turn is waited for, and
        only with `wait`."""
        await self._require_capability(row, "prompt")
        self._refuse_prompt(row.agent_type, text)
        await self._settle_fires(row)
        if self.drain.active:
            self.store.hold_prompt(row.session_id, text, origin)
            return {"sessionId": row.session_id, "sent": "held", "resumed": False}
        await self._fresh_size(row.session_id)
        live = self.live.get(row.session_id)
        if live is not None and live.agent is not None and (live.in_turn or live.held_prompts):
            sent = await self._send_during_turn(live, row, text, origin)
            return {"sessionId": live.session_id, "sent": sent, "resumed": False}
        resumed = False
        if live is None or live.agent is None:
            # Convenient, never silent: the caller is told a process was spawned.
            live = await self._resume(row.session_id)
            resumed = True
            await self._settle_fires(row)
            if live.in_turn:
                sent = await self._send_during_turn(live, row, text, origin)
                return {"sessionId": live.session_id, "sent": sent, "resumed": resumed}
        turn = self._start_turn(live, text, origin)
        reply = {"sessionId": live.session_id, "sent": "started", "resumed": resumed}
        if wait:
            # Unlike shield, wait() leaves no failure for asyncio to log once the caller has gone.
            await asyncio.wait({turn})
            try:
                reply["stopReason"] = turn.result()
            except Exception as exc:  # noqa: BLE001 - the agent's own failure, told as such
                raise jsonrpc.RpcError(TURN_FAILED, str(exc)) from exc
        return reply

    async def _settle_fires(self, row: Any) -> None:
        """A fire the store ended before this prompt goes to the journal before the prompt's
        turn: the sweep tells it up to a minute late, and a fire journaled after a later turn
        breaks the journal's transcript order, which a trim and a replay from a compaction
        read (#1157). A scan in progress tells the fires it read after its read, so the prompt
        waits a short while for it. The wait ends when a turn starts: the fire then goes after
        that turn. A fire still running is the agent's own turn, so the prompt waits for its
        end (#1163)."""
        live = self.live.get(row.session_id)
        adapter = self.adapters.get(row.agent_type)
        if live is None or live.in_turn or adapter is None or adapter.journal_position is None:
            return
        deadline = time.monotonic() + SCAN_WAIT
        while self.turns.scanning(row.session_id) and time.monotonic() < deadline:
            await asyncio.sleep(OWN_TURN_POLL / 5)
        path = await asyncio.to_thread(self._read_path, row)
        if path is None:
            return
        if not self.turns.scanning(row.session_id):
            try:
                await self.turns.scan(row.session_id, adapter, path, live=True)
            except FileNotFoundError:
                return
            except Exception:
                log.exception("fires of %s before a prompt", row.session_id)
                return
        fires = self._fire_tasks.get(row.session_id)
        while fires is not None and not fires.done() and not live.in_turn:
            await asyncio.wait([fires], timeout=OWN_TURN_POLL)
        running = self._running_fire(live)
        if running is not None and not live.in_turn and live.follower is None:
            live.own_turn, live.fire = turn_id(row.session_id, running), running
            live.own_turn_over.clear()
            live.follower = asyncio.ensure_future(self._follow_fire(live, adapter, path, running))

    def _running_fire(self, live: LiveSession) -> int | None:
        """Where the open fire of a driven session starts in its store, if its agent runs one."""
        return next(
            (
                t["start_offset"]
                for t in self.store.turns(live.session_id)
                if t.get("end_offset") is None
                and (t.get("started_at") or 0) >= live.agent_at
                and self._store_wrote(live.session_id, t)
            ),
            None,
        )

    async def _follow_fire(self, live: LiveSession, adapter: Any, path: str, start: int) -> None:
        """OpenCode folds a prompt into a running fire, so a prompt waits until a scan reads
        the fire's end: then the fire is told, and journaled before that prompt's turn."""
        try:
            while self.live.get(live.session_id) is live and live.own_turn is not None:
                await asyncio.sleep(OWN_TURN_POLL)
                await self.turns.scan(live.session_id, adapter, path, live=True)
                if self._running_fire(live) != start:
                    break
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("following the fire of %s", live.session_id)
        finally:
            live.follower = live.own_turn = live.fire = None
            live.own_turn_over.set()
            self._apply_held_soon(live)

    def _refuse_prompt(self, agent_type: str, text: str) -> None:
        refuse = self._adapter_of(agent_type).refuse_prompt
        if refuse is not None and (reason := refuse(text)):
            raise OperationUnavailable(reason)

    async def _send_during_turn(
        self, live: LiveSession, row: Any, text: str, origin: dict[str, str]
    ) -> str:
        """Never a plain prompt into a running turn where the agent could fold it in: a
        true steer, else the agent's own fact, `queue` or `interrupt`."""
        adapter = self.adapters[row.agent_type]
        if live.held_prompts and not live.in_turn:
            return self._hold_prompt(live, row, text, origin)
        # Set before the await: the steered cycle's updates can come before the steer's reply.
        before = live.cycle
        if live.turns:
            live.cycle = "steered"
        if before == "held":
            live.steered_by = _starter_of(origin)
        steered: SteerResult | None = None
        try:
            if live.fire is None and getattr(live.agent, "can_steer", False):
                steered = await live.agent.steer(text)
            elif adapter.steers_through_extension:
                steered = await self._steer_through_extension(row.session_id, text)
        finally:
            if steered != "injected":
                if live.cycle == "steered":
                    live.cycle = before
                if before == "held":
                    live.steered_by = None
        if steered == "injected":
            # Neither agent streams the steer back, so hage shows what it sent.
            live.publish(
                {
                    "sessionId": live.agent.agent_session_id,
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": text},
                        "provenance": "steering",
                        **origin,
                    },
                }
            )
            return "steered"
        if live.own_turn is not None and not live.turns:
            # A prompt into omp's own turn fails, and a cancel does not stop it (#231). OpenCode
            # folds a prompt or a steer into a running fire (#1163).
            return self._hold_prompt(live, row, text, origin)
        await self._fresh_size(live.session_id)
        if steered == "idle":
            # The agent runs no turn: an unprompted one still open missed its end.
            self._end_unprompted_turn(live, outcome="unknown")
        if steered == "idle" or not live.in_turn:
            self._start_turn(live, text, origin)
            return "started"
        if adapter.send_during_turn == "interrupt":
            running = list(live.turns)
            self.asks.cancel_session(
                live.session_id, "the turn was interrupted to send a new prompt"
            )
            await live.agent.cancel()
            if running:
                await asyncio.wait(running, timeout=INTERRUPT_WAIT)
            self._end_unprompted_turn(live, stopReason="cancelled")
            await self._fresh_size(live.session_id)
            self._start_turn(live, text, origin)
            return "interrupted"
        self._start_turn(live, text, origin)
        return "queued"

    def _hold_prompt(self, live: LiveSession, row: Any, text: str, origin: dict[str, str]) -> str:
        live.held_prompts += 1
        live.held_send = asyncio.ensure_future(
            self._send_after_own_turn(live, row, text, origin, live.held_send)
        )
        return "queued"

    async def _send_after_own_turn(
        self,
        live: LiveSession,
        row: Any,
        text: str,
        origin: dict[str, str],
        previous: asyncio.Future[None] | None,
    ) -> None:
        """Counted as held until its turn starts or it is held again: a prompt sent before
        then waits behind it."""
        try:
            await live.own_turn_over.wait()
            if previous is not None:
                await asyncio.wait([previous])
            if self.live.get(live.session_id) is not live or live.agent is None:
                log.warning(
                    "%s: a prompt queued behind the agent's own turn was not sent: the session"
                    " stopped",
                    live.session_id,
                )
                return
            await self._settle_fires(row)
            await self._fresh_size(live.session_id)
            if live.in_turn:
                await self._send_during_turn(live, row, text, origin)
            else:
                self._start_turn(live, text, origin)
        except Exception:
            log.exception("%s: a prompt held behind the agent's own turn", live.session_id)
        finally:
            live.held_prompts -= 1

    async def _steer_through_extension(self, session_id: str, text: str) -> SteerResult | None:
        """The extension's answer as a steer result; None when no extension answered."""
        send = self._held_sends.get(session_id)
        if send is None:
            return None
        outcome = await self._ask_extension(send, "session.steer", {"text": text})
        return {"queued": "injected", "failed": "refused", "idle": "idle"}.get(outcome)

    def _turn_flags(self, row: Any) -> dict[str, Any]:
        """Whether a turn runs, and what a Send during one does: only for a session hage
        drives now."""
        live = self.live.get(row.session_id)
        if live is None or live.agent is None:
            return {"turn": None, "duringTurn": None, "ownTurn": False}
        adapter = self._adapter_of(row.agent_type)
        steers = getattr(live.agent, "can_steer", False) or (
            adapter.steers_through_extension and row.session_id in self._held_sends
        )
        if steers and live.fire is None:
            during = "steer"
        elif live.own_turn and not live.turns:
            during = "queue"
        else:
            during = adapter.send_during_turn
        return {
            "turn": "running" if live.in_turn else "idle",
            "duringTurn": during,
            "ownTurn": bool(live.own_turn and not live.turns),
        }

    def _start_turn(
        self, live: LiveSession, text: str, origin: dict[str, Any]
    ) -> asyncio.Future[str]:
        idle = not live.in_turn
        request_id, at = new_request_id(), time.time()
        starter = _starter_of(origin)
        # Steps the agent holds back from before this turn must not land in it (agy, #545).
        if catch_up := getattr(live.agent, "catch_up", None):
            catch_up()
        size = self._transcript_size(live.session_id)
        if starter and size is not None:
            self.store.add_turn_origin(live.session_id, size, at, request_id=request_id, **starter)
        seed = self.store.take_seed(live.session_id)
        marker = {
            "sessionUpdate": "turn_started",
            "requestId": request_id,
            **origin,
            "prompt": text,
        }
        if seed is not None:
            marker["seed"], marker["handoffLine"] = seed, handoff.handoff_line(seed)
        self._mark_turn(
            live,
            marker,
            _turn_source(starter),
            transcript_size=size,
            at=at,
            starter=starter,
        )
        text = (seed or "") + text
        # The turn is the agent's: a client that goes away does not end it.
        turn = asyncio.ensure_future(self._prompt(live, text) if idle else live.agent.prompt(text))
        live.turns[turn] = at
        self._last_turn[live.session_id] = (at, size)
        live.request_ids[turn] = request_id
        live.starts[turn] = size
        if starter:
            live.starters[turn] = starter
        turn.add_done_callback(lambda t: self._turn_ended(live, t))
        return turn

    async def _prompt(self, live: LiveSession, text: str) -> str:
        """A held config change goes first: the next turn runs with it. A change a resume held
        is put back only when its prompt fails on the model or effort; another failure keeps
        it for the next prompt (#705, #720)."""
        await self._apply_held(live)
        if live.resumed is None:
            return await live.agent.prompt(text)
        try:
            reply = await live.agent.prompt(text)
        except Exception as exc:
            if self._config_refused(live, exc):
                stated, running = live.resumed
                live.resumed = None
                async with live.config_lock:
                    self._refuse_held(live, stated, str(exc))
                    await self._state_config(live, running)
            raise
        live.resumed = None
        return reply

    def _config_refused(self, live: LiveSession, exc: Exception) -> bool:
        """Whether the agent refused the model or effort. An adapter that cannot be read counts
        as no refusal, so the agent's own error still reaches the caller (#720)."""
        with contextlib.suppress(Exception):
            adapter = self._adapter_of(self.store.get(live.session_id).agent_type)
            return adapter.config_refusal(str(exc), getattr(exc, "code", None))
        return False

    async def _begin_journal(self, live: LiveSession, row: Any) -> None:
        """A journal for a session from before it (a resumed foreign one, or one from before
        journals) starts after the transcript it has: replay reads that part from there."""
        await self._fresh_size(row.session_id)
        self.journal.begin(live.session_id, transcript_size=self._transcript_size(row.session_id))
        live.journaling = True
        adapter = self._adapter_of(row.agent_type)
        if adapter.own_turns is not None and live.follower is None:
            live.follower = asyncio.ensure_future(self._follow_own_turns(live, adapter))
        if adapter.scheduled_prompt is not None and live.transcript_tail is None:
            live.transcript_tail = Tail(self._transcript_path(live, adapter), from_end=True)

    async def _follow_own_turns(self, live: LiveSession, adapter: Any) -> None:
        """Turns the agent starts by itself show only in its transcript (#231). A new
        session's file may come after the agent: it is read from its start."""
        reader = adapter.own_turns()
        tail = Tail(self._transcript_path(live, adapter), from_end=True)
        while True:
            await asyncio.sleep(OWN_TURN_POLL)
            tail.path = tail.path or self._transcript_path(live, adapter)
            for at, record in tail.records():
                stop = None
                for update in reader.feed(record):
                    live.publish(
                        {"sessionId": live.session_id, "update": update}, transcript_size=at
                    )
                    if update.get("sessionUpdate") == "turn_ended":
                        stop = update.get("stopReason")
                was, live.own_turn = live.own_turn, reader.request_id
                if live.own_turn is None:
                    live.own_turn_over.set()
                    self._apply_held_soon(live)
                else:
                    live.own_turn_over.clear()
                if (was is None) != (live.own_turn is None):
                    self._notify_turn(
                        live,
                        "turn.ended" if was else "turn.started",
                        "agent",
                        request_id=was or live.own_turn,
                        start=at,
                        ended=ACP_ENDED.get(stop or "", "unknown"),
                        stop_reason=stop,
                    )

    def _transcript_path(self, live: LiveSession, adapter: Any) -> str | None:
        with contextlib.suppress(UnknownSession):
            path = self.store.get(live.session_id).transcript_path
            if path:
                return path
        transcript_for = adapter.transcript_for
        return transcript_for(live.agent.agent_session_id) if transcript_for else None

    def _transcript_size(self, session_id: str) -> int | None:
        """Where the session's transcript stands: its bytes, or where the next turn's offsets
        start in the store the adapter reads (`journal_position`). A store's position is the one
        `_fresh_size` read last, so a turn boundary never reads the store on the loop (#869)."""
        with contextlib.suppress(Exception):
            row = self.store.get(session_id)
            adapter = self.adapters.get(row.agent_type)
            if adapter is not None and adapter.journal_position is not None:
                return self._sizes.get(session_id)
            path = row.transcript_path
            return os.path.getsize(path) if path else None
        return None

    async def _fresh_size(self, session_id: str) -> None:
        """Read a store-backed session's position off the loop, for the sync readers after it.
        One read at a time per session: the last read started is the one kept (#869)."""
        with contextlib.suppress(Exception):
            row = self.store.get(session_id)
            adapter = self.adapters.get(row.agent_type)
            if adapter is None or adapter.journal_position is None:
                return
            async with self._size_locks.setdefault(session_id, asyncio.Lock()):
                try:
                    size = await asyncio.to_thread(
                        lambda: _position_or_bytes(
                            adapter, self._read_path(row), row.transcript_path
                        )
                    )
                except Exception:
                    size = None
                self._sizes[session_id] = size

    def _turn_end(self, session_id: str, start: int | None) -> int | None:
        """Where a turn that started at `start` ends. A store's end is the next turn's start,
        which `start` alone gives: a read after the turn can already see the next turn (#869).
        A byte transcript's end is its size now."""
        with contextlib.suppress(Exception):
            adapter = self._adapter_of(self.store.get(session_id).agent_type)
            if adapter.journal_position is None:
                return self._transcript_size(session_id)
            if start is None or adapter.journal_turn_end is None:
                return None
            return adapter.journal_turn_end(start)
        return None

    def _end_origin(self, session_id: str, request_id: str, start: int | None) -> None:
        if (end := self._turn_end(session_id, start)) is not None:
            self.store.end_turn_origin(session_id, request_id, end)

    def _forget_position(self, session_id: str) -> None:
        """A session that left `self.live` gets its position read again when it starts (#869)."""
        self._sizes.pop(session_id, None)
        self._size_locks.pop(session_id, None)

    # -- session actions for an extension (D1, #347) -----------------------------------

    async def extension_prompt(
        self,
        session_id: str,
        text: str,
        *,
        extension: str,
        sender: str | None,
        hop: int,
        if_idle: bool,
        wake: bool,
        wake_note: str | None = None,
        channel: bool,
        queue: bool,
        queue_only_channel: bool = False,
        origin: Origin | None = None,
        rule: str | None = None,
    ) -> dict[str, Any]:
        """The idle check and the turn's start are one step on the loop: no await between.
        A live session hage does not drive gets it through its channel, whose agent process
        does the check and the send in one step (#360). `queue_only_channel`: the caller
        knows a channel that only queues (API level 24). `origin`: a prompt that counts as
        the human's; core sets its sender and hop."""
        row = self.store.get(session_id)
        if origin == ORIGIN_ACTING_RULE and not self._assistant_acting():
            return _refused(REFUSED_ACTING_OFF)
        self._refuse_prompt(row.agent_type, text)
        if origin == ORIGIN_PREPARED_REPLY:
            sender, hop = SENDER_HUMAN, 0
        elif origin == ORIGIN_ACTING_RULE:
            sender, hop, wake = SENDER_FOR_HUMAN, 1, False
        start = _starter(extension, sender, hop, origin, rule)
        live = self.live.get(row.session_id)
        if channel and if_idle and live is None and self._pid_of(row.session_id) is not None:
            adapter = self._adapter_of(row.agent_type)
            if adapter.queue_only_channel:
                if origin is not None:
                    queue = adapter.queue_prompt_is_human
                return await self._prompt_queue_only(
                    row.session_id, text, start, queue and queue_only_channel
                )
            return await self._prompt_through_channel(row.session_id, text, start, queue)
        woke = False
        not_driven = _refused("not-driven")
        if live is None or live.agent is None:
            if not wake:
                return not_driven
            try:
                await self._require_capability(row, "prompt")
                live = await self._resume(row.session_id)
            except (OperationUnavailable, UnsupportedOperation) as exc:
                log.info("%s: %s did not wake it: %s", session_id, extension, exc)
                return not_driven
            woke = True
            start["woken"] = wake_note or f"woken by the extension {extension}"
            row = self.store.get(session_id)
        await self._settle_fires(row)
        await self._fresh_size(session_id)
        if if_idle and (reason := self._not_idle(live, row, held_prompt_is_idle=True)):
            return _refused(reason, woke)
        request_id = None
        if live.in_turn or live.held_prompts:
            sent = await self._send_during_turn(live, row, text, start)
        else:
            request_id = live.request_ids[self._start_turn(live, text, start)]
            sent = "started"
        return {"sent": sent, "refused": None, "woke": woke, "requestId": request_id}

    async def _prompt_through_channel(
        self, session_id: str, text: str, origin: dict[str, Any], queue: bool
    ) -> dict[str, Any]:
        """The agent's own channel starts the turn; on `sent`, the turn record is the one a
        driven start writes, so the turn mark and the hop count work. With `queue`, a running
        turn gets it in the agent's follow-up queue; its record starts at its own turn."""
        send = self._channels.send_of(session_id)
        if send is None:
            return _refused(REFUSED_NO_CHANNEL)
        await self._fresh_size(session_id)
        if session_id in self._channel_sends:
            return _refused(REFUSED_BUSY)
        request_id = self._channels.request(
            session_id, text, {k: origin[k] for k in live_channel.STARTER}
        )
        params = {"text": text, "requestId": request_id, **({"queue": True} if queue else {})}
        self._channel_sends.add(session_id)
        try:
            outcome = await self._ask_extension(send, live_channel.PROMPT_FRAME, params)
        finally:
            self._channel_sends.discard(session_id)
        return self._channels.answered(request_id, outcome, queue)

    async def _prompt_queue_only(
        self, session_id: str, text: str, origin: dict[str, Any], queue: bool
    ) -> dict[str, Any]:
        """A channel that only queues (the adapter's `queue_prompt`, ADR 0003): every send is
        `queued`, idle or not. Its turn record starts at the next transcript turn that has the
        message's own record (`channel_record`)."""
        pid = self._pid_of(session_id)
        row = self.store.get(session_id)
        queue_prompt = self._adapter_of(row.agent_type).queue_prompt
        if not queue or pid is None or queue_prompt is None:
            return _refused(REFUSED_NO_CHANNEL)
        await self._fresh_size(session_id)
        request_id = self._channels.request(
            session_id,
            text,
            {k: origin[k] for k in live_channel.STARTER},
            by_transcript=True,
        )
        reason = await queue_prompt(
            row.agent_session_id,
            text,
            self.paths.home,
            pid=pid,
            receipt=lambda status: self._queue_only_receipt(session_id, request_id, status),
        )
        if reason:
            log.info("%s: no channel: %s", session_id, reason)
            return self._channels.answered(request_id, REFUSED_NO_CHANNEL, True)
        return self._channels.answered(request_id, CHANNEL_QUEUED, True)

    def _queue_only_receipt(self, session_id: str, request_id: str, status: str) -> None:
        if status not in QUEUE_KEPT:
            self._channels.forget(request_id)
        self.extensions.notify(
            "channel.receipt", {"sessionId": session_id, "requestId": request_id, "status": status}
        )

    async def _ask_extension(self, send: Any, method: str, params: dict[str, Any]) -> Any:
        """The extension's `outcome`, or None when it does not answer in time."""
        self._extension_calls += 1
        call_id = f"ext-{self._extension_calls}"
        reply = asyncio.get_running_loop().create_future()
        self._extension_replies[call_id] = reply
        try:
            await send(jsonrpc.request(call_id, method, params))
            answer = await asyncio.wait_for(reply, EXTENSION_REPLY)
        except TimeoutError, ConnectionError:
            return None
        finally:
            self._extension_replies.pop(call_id, None)
        return answer.get("outcome") if isinstance(answer, dict) else None

    def _not_idle(
        self, live: LiveSession, row: Any, *, held_prompt_is_idle: bool = False
    ) -> str | None:
        if self.store.pending_asks(row.session_id):
            return "ask"
        if len(live.turns) > 1 or live.held_prompts or row.unsent_prompt:
            return "queued"
        if held_prompt_is_idle and live.cycle == "held" and getattr(live.agent, "can_steer", False):
            return None
        return "busy" if live.in_turn else None

    async def extension_stop(
        self, session_id: str, extension: str, *, if_idle: bool = False
    ) -> dict[str, Any]:
        """The idle check and the stop are one step on the loop: `_stop_live` takes the
        session out of `self.live` before its first await, so no turn starts in between."""
        row = self.store.get(session_id)
        live = self.live.get(row.session_id)
        if live is None or live.agent is None:
            return {"stopped": False, "refused": "not-driven", "liveness": row.liveness}
        if if_idle and (reason := self._not_idle(live, row)):
            return {"stopped": False, "refused": reason, "liveness": row.liveness}
        liveness = await self._stop_live(
            row.session_id, live, f"stopped by the extension {extension}"
        )
        return {"stopped": True, "refused": None, "liveness": liveness}

    async def extension_cancel(
        self, session_id: str, extension: str, request_id: str
    ) -> dict[str, Any]:
        """Cancel the turn `request_id` that `extension` started, only while it is the turn
        that runs (#710): the session's open asks first (an ask has no link to its turn), then
        the turn, as `session.cancel` does."""
        row = self.store.get(session_id)
        live = self.live.get(row.session_id)

        def refused(reason: str) -> dict[str, Any]:
            return {"cancelled": False, "refused": reason, "asks": []}

        if live is None or live.agent is None:
            return refused("not-driven")
        turn = next((t for t, r in live.request_ids.items() if r == request_id), None)
        if turn is None:
            return refused("not-running")
        if (live.starters.get(turn) or {}).get("extension") != extension:
            return refused("not-yours")
        if turn is not min(live.turns, key=live.turns.__getitem__):
            return refused("not-running")
        asks = self.asks.cancel_session(
            live.session_id, f"the extension {extension} cancelled the turn"
        )
        await live.agent.cancel()
        log.info("%s: turn %s cancelled by the extension %s", session_id, request_id, extension)
        return {"cancelled": True, "refused": None, "asks": asks}

    def extension_turns(self) -> list[dict[str, Any]]:
        """The rows of `extension_sessions(None)` that are live, not archived and have a turn,
        as `{id, agent, turn}`, found from the live sessions and not from every row (#606)."""
        found = []
        for session_id in self.live.keys() | self._channels.with_turn():
            turn = self.extension_turn(session_id)
            if turn is None or (session_id not in self.live and self._pid_of(session_id) is None):
                continue
            try:
                r = self.store.get(session_id)
            except UnknownSession:
                continue
            if r.archived_at is None and r.agent_type not in self.agents_off:
                found.append((r, turn))
        found.sort(key=lambda f: f[0].created_at)
        return [{"id": r.session_id, "agent": r.agent_type, "turn": turn} for r, turn in found]

    def extension_session_brief(
        self, active_since: float | None, ids: list[str]
    ) -> list[dict[str, Any]]:
        """The sessions of `extension_sessions(None)`, without a form for each."""
        keep = ids if active_since is None else [*ids, *self.live_sessions()]
        brief = []
        for r in self.store.list_brief(active_since, keep):
            if r.agent_type in self.agents_off:
                continue
            brief.append(
                {
                    "id": r.session_id,
                    "agent": r.agent_type,
                    "cwd": r.cwd,
                    "archived": r.archived_at is not None,
                    "live": self._is_live(r.session_id),
                    "liveness": self._liveness(r)[0],
                    "lastActivityAt": r.last_activity_at,
                }
            )
        return brief

    def extension_turn(self, session_id: str) -> dict[str, Any] | None:
        live = self.live.get(session_id)
        if live is None or live.agent is None:
            return self._channels.turn(session_id) if live is None else None
        none = {"extension": None, "sender": None, "hop": 0, "origin": None, "rule": None}
        if live.turns:
            turn = min(live.turns, key=live.turns.__getitem__)
            starter = live.steered_by or live.starters.get(turn)
            return {
                "source": _turn_source(starter),
                **(starter or none),
                "startedAt": live.turns[turn],
                "requestId": live.request_ids.get(turn),
            }
        if live.own_turn:
            return {"source": "agent", **none, "startedAt": None, "requestId": None}
        if live.unprompted_turn:
            return {"source": live.unprompted_turn[1], **none, "startedAt": None, "requestId": None}
        return None

    async def _rpc_session_cancel(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        await self._not_on_own_session(params, row, "cancel")
        await self._require_capability(row, "cancel")
        live = self._require_live(params)
        if live.own_turn and not live.turns:
            raise OperationUnavailable(
                f"{self._agent_of(live)} started this turn by itself, and it cannot be"
                " interrupted: a Send waits for its end; Stop ends the session"
            )
        # Interrupting answers `cancelled`, never `reject_once`: rejection decides about
        # the tool and the agent keeps going; cancellation says nobody answered.
        self.asks.cancel_session(live.session_id, "the session was interrupted")
        not_sent = await live.agent.cancel()
        self._end_unprompted_turn(live, stopReason="cancelled")
        return {"sessionId": live.session_id, "notSent": list(not_sent or [])}

    async def _rpc_session_attach(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What a view (`hage acp-proxy`) needs to attach. Only to a session hage drives now:
        a view never resumes one (#179 item 12)."""
        row = self.store.resolve(params["sessionId"])
        live = self.live.get(row.session_id)
        if live is None and row.runs_in == "pane":
            raise OperationUnavailable(f"session {row.session_id} runs in a Herdr pane: Focus it")
        if live is None:
            raise OperationUnavailable(
                f"session {row.session_id} is not live in hage (liveness={row.liveness});"
                f" a view never resumes it: hage resume {row.session_id}"
            )
        if live.agent is None:
            raise jsonrpc.RpcError(
                SESSION_RESUMING,
                f"session {row.session_id} is starting in hage: a view attaches once its agent is up",
            )
        adapter = self._adapter_for(row.agent_type)
        settable = live.agent.capabilities.set_mode
        return {
            "sessionId": row.session_id,
            "agent": row.agent_type,
            "cwd": row.cwd,
            "mode": row.mode,
            "modes": list(adapter.modes) if settable else [],
            "config": row.config,
            "description": row.description,
            "commandKeys": list(adapter.command_keys),
            "openTurns": await asyncio.to_thread(self.journal.open_turns, row.session_id),
        }

    async def _rpc_session_subagents(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The subagents a session started, as its agent records them (#217, #222). An agent
        with no reader gives none. A subagent left running in a session that is not alive is
        `ended`: nothing records how it went."""
        row = self.store.resolve(params["sessionId"])
        reader = self._adapter_of(row.agent_type).subagents
        found = await self._read_by_path(row, reader) if reader else []
        readable = found is not None
        found = found or []
        if self._liveness(row)[0] != "alive":
            found = ended(found)
        return {"sessionId": row.session_id, "readable": readable, "subagents": found}

    async def _rpc_session_backgroundJobs(
        self, params: dict[str, Any], send: Any
    ) -> dict[str, Any]:
        """The commands a session runs in the background, as its agent records them (#371).
        Read-only. A job left running in a session that is not alive is `ended`, unless the
        agent read the process's own state (`outlivesSession`: an omp daemon process, #373)."""
        row = self.store.resolve(params["sessionId"])
        reader = self._adapter_of(row.agent_type).background_jobs
        found = await self._read_by_path(row, reader) if reader else []
        readable = found is not None
        found = found or []
        if self._liveness(row)[0] != "alive":
            found = [job if job.get("outlivesSession") else ended_if_running(job) for job in found]
        return {"sessionId": row.session_id, "readable": readable, "backgroundJobs": found}

    async def _rpc_session_skills(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The skills a session loaded, as its agent records them (#446): by the person, by the
        model, or by a schedule; a skill's use in a subagent has `subagentId`. Read-only, and
        read again from the record, so a session from before hage looked has them too."""
        row = self.store.resolve(params["sessionId"])
        reader = self._adapter_of(row.agent_type).skills
        found = await self._read_by_path(row, reader) if reader else []
        return {"sessionId": row.session_id, "readable": found is not None, "skills": found or []}

    async def _rpc_session_plan(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The root session's plan, as its agent records it (#573): `{done, total, current,
        items, at, stale}`, or None when it has none. Read-only."""
        row = self.store.resolve(params["sessionId"])
        plan = (await self._plans_for([row]))[row.session_id]
        return {"sessionId": row.session_id, "plan": plan}

    async def _rpc_session_setMode(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        await self._require_capability(row, "set_mode")
        live = self._require_live(params)
        mode = _required_text(params, "mode")
        await live.agent.set_mode(mode)
        self.store.set_mode(row.session_id, mode)
        live.publish(
            {
                "sessionId": live.session_id,
                "update": {"sessionUpdate": "current_mode_update", "currentModeId": mode},
            }
        )
        return {"sessionId": row.session_id, "mode": mode}

    async def _rpc_session_setConfig(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """A change applies at once with no turn running. During a turn it is held, and
        applied when the turn ends; a session that is not live takes it at its next resume.
        `row.config` has it at once either way, so every resume re-states it. `configAt` lets
        a view mark the change as applying before its next `session.list`."""
        row = self.store.resolve(params["sessionId"])
        if row.runs_in == "pane" and not self._drives(row):
            raise OperationUnavailable(PANE_CONFIG_REFUSAL)
        await self._require_capability(row, "set_config")
        changes = _config_changes(params)
        # Before the agent is told: what it reports while it takes the change is newer.
        at = time.time()
        live = self.live.get(row.session_id)
        if live is not None and live.agent is None:
            live = None
        if live is not None and not live.in_turn:
            async with live.config_lock:
                await self._state_config(live, changes)
            status = "applied"
        else:
            status = "held"
            if live is not None:
                for key in changes:
                    live.held_before.setdefault(key, row.config.get(key))
                live.held_config.update(changes)
        # Read again: the agent was awaited.
        stated = self.store.get(row.session_id).config
        config = self.store.set_config(
            row.session_id, _changed(stated, changes), changed_at=at
        ).config
        if live is not None:
            if live.resumed is not None:
                kept = tuple(
                    {k: v for k, v in part.items() if k not in changes} for part in live.resumed
                )
                live.resumed = kept if kept[0] else None
            self._publish_config(live, config, status)
        return {
            "sessionId": row.session_id,
            "config": config,
            "configAt": at,
            "status": status,
            "held": dict(live.held_config) if live is not None else {},
        }

    async def _rpc_session_config(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The config hage stated, and a change held for the end of the running turn."""
        row = self.store.resolve(params["sessionId"])
        return {
            "sessionId": row.session_id,
            "config": row.config,
            "configAt": row.config_at,
            "held": self._held_config(row.session_id),
            "reported": row.reported,
            "runsIn": row.runs_in,
            "origin": row.origin,
        }

    def _held_config(self, session_id: str) -> dict[str, str | None]:
        live = self.live.get(session_id)
        return dict(live.held_config) if live is not None else {}

    async def _state_config(self, live: LiveSession, changes: dict[str, str | None]) -> None:
        """Tell the agent, model first. "Agent default" states the default the catalog
        knows; with none known, the session drops the key (None)."""
        row = self.store.get(live.session_id)
        after = _changed(row.config, changes)
        catalog = None
        for key, value in changes.items():
            if value is None:
                if catalog is None:
                    stored = self.store.model_catalog(row.agent_type)["catalog"]
                    catalog = ModelCatalog.from_json(stored) if stored else ModelCatalog("")
                value = catalog.default_of(key, after)
            await live.agent.set_config_option(key, value)

    def _apply_held_soon(self, live: LiveSession) -> None:
        if live.held_config and not live.in_turn and self.live.get(live.session_id) is live:
            if live.applying is None or live.applying.done():
                live.applying = asyncio.ensure_future(self._apply_held(live))

    async def _apply_held(self, live: LiveSession) -> None:
        """A held change, at the end of its turn and before the next prompt. A failure is
        told in the journal: the turn after it still runs."""
        async with live.config_lock:
            if not live.held_config or live.agent is None:
                return
            changes, live.held_config = live.held_config, {}
            before, live.held_before = live.held_before, {}
            try:
                await self._state_config(live, changes)
            except Exception as exc:  # noqa: BLE001 - the agent's refusal, told, not raised
                log.warning("%s: held config not applied: %s", live.session_id, exc)
                live.resumed = None
                self._refuse_held(live, before, str(exc))
                return
            self._publish_config(live, None, "applied")

    def _refuse_held(self, live: LiveSession, before: dict[str, str | None], error: str) -> None:
        """The stated values before a refused change come back, and the journal says why."""
        config = self.store.get(live.session_id).config
        self.store.set_config(live.session_id, _changed(config, before))
        self._publish_config(live, None, "failed", error=error)

    async def _journal_refused_resume(self, live: LiveSession, exc: Exception) -> None:
        """An agent that takes the config at resume refused it: the stated value stays, and the
        journal records the refusal (#705)."""
        await self._fresh_size(live.session_id)
        self.journal.begin(live.session_id, transcript_size=self._transcript_size(live.session_id))
        live.journaling = True
        self._publish_config(live, None, "failed", error=str(exc))

    def _publish_config(
        self,
        live: LiveSession,
        config: dict[str, str] | None,
        status: str,
        *,
        error: str | None = None,
    ) -> None:
        if config is None:
            config = self.store.get(live.session_id).config
        update: dict[str, Any] = {
            "sessionUpdate": "config_update",
            "config": config,
            "status": status,
            "held": dict(live.held_config),
        }
        if error is not None:
            update["error"] = error
        live.publish({"sessionId": live.session_id, "update": update})

    async def _rpc_session_stop(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        await self._not_on_own_session(params, row, "stop")
        # Stopping a session the app never started would kill someone else's terminal.
        await self._require_capability(row, "cancel")
        live = self.live.get(row.session_id)
        if live is None or live.agent is None:
            raise OperationUnavailable(
                f"session {row.session_id} is not live in this daemon"
                f" (liveness={row.liveness}); there is nothing to stop"
            )
        liveness = await self._stop_live(row.session_id, live, "stopped by the app", stopped=True)
        return {"sessionId": row.session_id, "liveness": liveness}

    async def _stop_live(
        self, session_id: str, live: LiveSession, reason: str, *, stopped: bool = False
    ) -> str:
        self.live.pop(session_id)
        # A daemon stop under way may have marked it already. This stop is not the daemon's.
        self.store.set_interrupted(session_id, None)
        self._forget_position(session_id)
        self._forget_turn_end(session_id)
        self.asks.cancel_session(live.session_id, "the session was stopped")
        try:
            await live.agent.stop()
        except Exception as exc:
            log.warning("stopping %s failed: %r", session_id, exc)
            live.close_watchers()
            # When it died nobody saw, so no exit time either.
            self.store.mark_exited(
                session_id,
                liveness="unknown",
                reason=f"the agent was already gone when the app stopped it ({exc!r})",
                exited_at=None,
            )
            return "unknown"
        live.close_watchers()
        # An exit the daemon watched. Both agents exit 0 on disconnect, so only this
        # record distinguishes a session the app dismissed from one it abandoned.
        self.store.mark_exited(
            session_id,
            liveness="exited-clean",
            reason=reason,
            exited_at=time.time(),
            stopped=stopped,
        )
        return "exited-clean"

    async def _rpc_session_resume(
        self, params: dict[str, Any], send: Any, *, extension_caller: str | None = None
    ) -> dict[str, Any]:
        """A new process continuing the same conversation, never a reconnection. An extension
        names its caller's session (`extension_caller`); the socket's caller is in `params`."""
        row = self.store.resolve(params["sessionId"])
        await self._not_on_own_session(params, row, "resume", extension_caller)
        replay = bool(params.get("replay", False))
        choice = _resume_choice(params)
        if any(choice.values()) and self._is_driven(row.session_id):
            raise OperationUnavailable(
                f"session {row.session_id} is live: change its model and effort with hage config"
            )
        config, persist, warning = self._resume_config(row, **choice)
        hold = None
        if persist is not None and self._adapter_of(row.agent_type).config_at_next_prompt:
            changed = {k: persist.get(k) for k in MODEL_KEYS if persist.get(k) != row.config.get(k)}
            if changed:
                hold, config = changed, self._resume_config(row)[0]
        started = time.time()
        live = await self._resume(
            row.session_id, replay=replay, config=config, persist=persist, hold=hold
        )
        agent = live.agent
        reply = {
            "sessionId": row.session_id,
            "agentSessionId": agent.agent_session_id,
            "mode": getattr(agent, "mode", None),
            "config": dict(getattr(agent, "config", {}) or {}),
            "replayed": replay,
            "seconds": round(time.time() - started, 2),
        }
        if warning is not None:
            reply["warning"] = warning
        return reply

    def _is_driven(self, session_id: str) -> bool:
        live = self.live.get(session_id)
        return live is not None and live.agent is not None

    def _stored_catalog(self, agent_type: str) -> ModelCatalog | None:
        """The agent's stored catalog, when it lists a model; else None (nothing to check)."""
        stored = self.store.model_catalog(agent_type)["catalog"]
        catalog = ModelCatalog.from_json(stored) if stored else None
        return catalog if catalog is not None and catalog.models else None

    def _resume_config(
        self,
        row: Any,
        *,
        model: str | None = None,
        effort: str | None = None,
    ) -> tuple[dict[str, str], dict[str, str] | None, str | None]:
        """The config a `session.resume` states, what to store after it starts, and a warning
        when the stored catalog does not list the model or effort the caller gives (#705). The
        value is sent as typed either way.

        Without a choice, the stored config states the model when it was set after the
        session's last report (or the session was started, with no report yet). Else the model
        the session last reported; a reported model the catalog does not list is not used when
        there is one. An effort that the chosen model does not offer is not kept.
        """
        catalog = self._stored_catalog(row.agent_type)
        listed = {m.id: m for m in catalog.models} if catalog else {}
        stated = dict(row.config)
        reported = row.reported or {}
        reported_model = reported.get("model")
        if reported_model is not None and listed and reported_model not in listed:
            reported_model = None
        changed_at = row.config_at if row.config_at is not None else row.created_at
        config_wins = reported_model is None or changed_at > reported.get("at", 0.0)
        base_model = (stated.get("model") if config_wins else None) or reported_model
        chosen = model or base_model
        offered = _offered_efforts(catalog, listed, chosen)
        warnings: list[str] = []
        if model is not None and catalog is not None and model not in listed:
            warnings.append(
                f"{row.agent_type} has no model {model!r} in its catalog; sent as typed"
            )
        if effort is not None:
            if offered is not None and effort not in offered:
                who = f"{row.agent_type}'s model {chosen!r}" if chosen else row.agent_type
                warnings.append(_effort_warning(who, effort, offered))
            chosen_effort = effort
        else:
            fallback = stated.get("effort") if config_wins else None
            if fallback is None and chosen == reported_model:
                fallback = reported.get("effort")
            chosen_effort = fallback if offered is None or fallback in offered else None
        config = {k: v for k, v in stated.items() if k not in MODEL_KEYS}
        config.update({k: v for k, v in (("model", chosen), ("effort", chosen_effort)) if v})
        warning = "; ".join(warnings) or None
        if model is None and effort is None:
            return config, None, warning
        persist = dict(stated)
        if model is not None:
            persist["model"] = model
        if effort is not None:
            persist["effort"] = effort
        if chosen_effort is None:
            persist.pop("effort", None)
        return config, persist, warning

    async def _resume(
        self,
        session_id: str,
        *,
        replay: bool = False,
        mode: str | None = None,
        config: dict[str, str] | None = None,
        persist: dict[str, str] | None = None,
        hold: dict[str, str | None] | None = None,
    ) -> LiveSession:
        lock = self._resuming.setdefault(session_id, asyncio.Lock())
        async with lock:
            existing = self.live.get(session_id)
            if existing is not None and existing.agent is not None:
                return existing
            row = self.store.get(session_id)
            if config is None:
                config = self._resume_config(row)[0]
            try:
                return await self._resume_row(
                    row, replay=replay, mode=mode, config=config, persist=persist, hold=hold
                )
            except Exception as exc:
                if row.interrupted:
                    self.store.set_interrupted(
                        session_id,
                        {**row.interrupted, "at": time.time(), "notResumed": str(exc)},
                    )
                raise

    async def _resume_row(
        self,
        row: Any,
        *,
        replay: bool,
        mode: str | None,
        config: dict[str, str] | None = None,
        persist: dict[str, str] | None = None,
        hold: dict[str, str | None] | None = None,
    ) -> LiveSession:
        session_id = row.session_id
        self._refuse_not_resumable(row)
        adapter = await self._require_capability(row, "resume")
        await self._one_writer(row, adapter)
        live = self.live.get(session_id) or LiveSession(session_id, self.journal)
        self.live[session_id] = live
        self._claim(row.agent_type, row.agent_session_id)
        spawned = time.time()
        try:
            standing = await self._standing(adapter, session_id)
            agent = await adapter.resume_session(
                agent_session_id=row.agent_session_id,
                cwd=row.cwd,
                mode=mode or row.mode,
                config=row.config if config is None else config,
                on_update=self._sink_for(live, adapter),
                replay=replay,
                not_before=self._not_before(row),
                on_permission=self._gate_for(session_id),
                read_dirs=self._read_dirs(row),
                **standing,
                **self._own_id(adapter, session_id),
            )
        except Exception as exc:
            self.live.pop(session_id, None)
            self._forget_position(session_id)
            if persist is not None and not adapter.config_at_next_prompt:
                await self._journal_refused_resume(live, exc)
            raise
        live.agent, live.agent_at = agent, spawned
        if persist is not None:
            self.store.set_config(session_id, persist, changed_at=time.time())
        await self._begin_journal(live, row)
        if hold:
            live.held_config = dict(hold)
            live.held_before = {k: row.config.get(k) for k in hold}
            live.resumed = (dict(live.held_before), {k: (config or {}).get(k) for k in hold})
            self._publish_config(live, None, "held")
        if row.runs_in == "pane":
            self.store.set_runs_in(session_id, "hage")
        effective = getattr(agent, "mode", None) or mode or row.mode
        if effective:
            self.store.set_mode(session_id, effective)
        self.store.set_liveness(session_id, "alive")
        if row.interrupted:
            self.store.set_interrupted(session_id, None)
        return live

    def _refuse_not_resumable(self, row: Any, *, pane: bool = False) -> None:
        """The causes of `_not_resumable` but a terminal: each caller handles that itself."""
        why = self._not_resumable(row, terminal=False, pane=pane)
        if why is not None:
            reason, advice = why
            raise OperationUnavailable(f"session {row.session_id} {reason}{advice}")

    def _pane_env(self, adapter: AgentAdapter, session_id: str, pane: PaneStart) -> dict[str, Any]:
        env = {**(adapter.terminal_env(session_id, self.paths.home) or {}), **(pane.env or {})}
        return {"env": env} if env else {}

    @staticmethod
    def _own_id(adapter: AgentAdapter, session_id: str) -> dict[str, str]:
        """The hage session id, as the adapter's keyword, for an agent that takes it."""
        return {"hage_session_id": session_id} if adapter.driven_session_env else {}

    async def _standing(
        self, adapter: AgentAdapter, session_id: str, task_id: str | None = None
    ) -> dict[str, str]:
        """The extensions' standing text, as the adapter's keyword. An agent with no route
        gets none, and its extensions are not asked (#349). `task_id`: the task a create
        files the session under after its agent starts."""
        if adapter.standing_route is None:
            return {}
        session = next(iter(self.extension_sessions(session_id)), None)
        if session is None:
            return {}
        if task_id is not None:
            session = {**session, "taskId": task_id}
        joined = await self.extensions.standing(
            session, adapter.agent_type, self.store.get(session_id).standing
        )
        return {"standing": joined} if joined else {}

    async def _rpc_hints_report(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The fleet page's full read found a field that no hint brought, or a hint read
        failed (#733). Each one is a defect: logged, and counted for `hage doctor`."""
        missed = params.get("missed") or []
        failed = params.get("failedReads") or 0
        if not isinstance(missed, list) or not all(
            isinstance(m, dict)
            and isinstance(m.get("sessionId"), str)
            and isinstance(m.get("field"), str)
            for m in missed
        ):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "missed is a list of {sessionId, field}")
        if not isinstance(failed, int) or failed < 0:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "failedReads is a count")
        for m in missed:
            log.warning("missed hint: %s %s came only by a full read", m["sessionId"], m["field"])
        if failed:
            log.warning("%d hint read(s) failed on the fleet page", failed)
        self.missed_hints.add(missed, failed)
        return {}

    async def _rpc_hints_missed(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What the fleet page reported since the daemon started, for `hage doctor`."""
        return self.missed_hints.report()

    async def _rpc_standing_drops(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The extensions whose standing text dropped at the limit, for `hage doctor`."""
        return {"drops": list(self.extensions.standing_drops.values())}

    async def _rpc_hook_standing(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The standing text for a session hage did not start, asked by the agent's hook at
        session start (#531). Never an error back to the hook: no text is the answer."""
        agent_type = params.get("agent")
        payload = params.get("payload")
        adapter = self.adapters.get(agent_type) if isinstance(agent_type, str) else None
        part = adapter.hook if adapter is not None else None
        if part is None or not isinstance(payload, dict) or self._other_home(params):
            return {"stdout": None}
        agent_session_id = part.standing_session(payload)
        row = self.store.find_binding(agent_type, agent_session_id) if agent_session_id else None
        if row is not None and row.session_id in self.live and adapter.standing_route:
            # A session hage drives gets its text through its own route.
            return {"stdout": None}
        if row is not None:
            session = self._session_form(row)
        else:
            # A session hage does not know yet: no hage id to give.
            session = {"id": None, "agent": agent_type, "name": None, "line": None}
        text = await self.extensions.standing(session, agent_type, row.standing if row else None)
        return {"stdout": part.standing_reply(text) if text else None}

    def _other_home(self, params: dict[str, Any]) -> bool:
        """The hook's agent was started for another hage home: that daemon answers it."""
        home = params.get("hageHome")
        return (
            isinstance(home, str)
            and bool(home)
            and Path(home).expanduser().resolve() != self.paths.home.expanduser().resolve()
        )

    async def _one_writer(self, row: Any, adapter: AgentAdapter, *, pane: bool = False) -> None:
        """Refuse a resume while any process runs the conversation: two writers never see
        each other's turns and damage its record. The sweep is a minute old at worst, so
        the process table is read again. hage's own last process may still linger.

        `pane`: a shared writer that the pane's agent only views (`pane_views_writer`) is the
        pane's one writer, not a second one."""
        await asyncio.sleep(max(0.0, self._not_before(row) - time.time()))
        pid = self.held_pids.get(row.session_id)
        if pid is None:
            handles = await asyncio.get_running_loop().run_in_executor(None, self.scan)
            if handles is None:
                raise UnsupportedOperation(
                    f"resume: session {row.session_id} cannot be checked: ps did not answer,"
                    " so a terminal may still run it; try again"
                )
            viewed = pane and adapter.pane_views_shared_writer

            def second(h: ProcessHandle) -> bool:
                claim = _writes(adapter, h, row.agent_session_id)
                if claim is None:
                    return False
                return not (viewed and claim.terminal == "none" and adapter.pane_views_writer(h))

            pid = next((h.pid for h in handles if second(h)), None)
        if pid is not None:
            self._live(row.session_id, pid)
            advice = await asyncio.to_thread(self._hand_over_advice, row)
            raise UnsupportedOperation(
                f"resume: session {row.session_id} is running in a terminal (process {pid})"
                + advice
            )

    def _not_before(self, row: Any) -> float:
        """The previous process may still be flushing its transcript. How long that
        lasts is the adapter's fact, not the daemon's: `claude` is two processes and
        the inner one lingers, `omp` is one and does not.

        An exit this daemon watched has a timestamp; one it inherited does not, so the
        clock starts at this daemon's own birth rather than at a time nobody recorded.
        """
        linger = self._adapter_of(row.agent_type).resume_linger
        return (row.exited_at or self.started_at) + linger

    # -- rpc methods: hand over a live session (#156) ------------------------

    async def _rpc_session_handOverPlan(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What a hand-over would end and keep, for its dialog. Changes nothing."""
        row = self.store.resolve(params["sessionId"])
        adapter = self._adapter_for(row.agent_type)
        drives = self._drives(row)
        writer = None if drives else await self._writer_process(row, adapter)
        mode, kept_from = self._kept_mode(row, adapter, writer.handle if writer else None)
        views = self._pane_only_views(row, adapter, writer)
        refused = None if views else self._never_ended(row, adapter, writer, pane=True)
        pane_mode, pane_refused = mode, None
        if row.agent_session_id is not None:
            try:
                pane = await self._move_pane(row, adapter, mode, kept_from)
            except (OperationUnavailable, UnsupportedOperation) as exc:
                pane_refused = str(exc)
            else:
                if pane is None:
                    pane_refused = f"{row.agent_type} cannot run in a Herdr pane"
                else:
                    pane_mode = pane.mode or mode
        return {
            "sessionId": row.session_id,
            "drives": drives,
            "endsNothing": views,
            # A hand-over that will be refused ends nothing: no pid is named for a signal.
            "refused": refused,
            # Only a Move starts a pane: Take over's dialog reads the same plan.
            "paneRefused": pane_refused,
            "pid": None if views or refused or not writer else writer.handle.pid,
            "mode": mode,
            "paneMode": pane_mode,
            "modeFrom": kept_from,
            "turnRunning": await self._mid_turn(row),
        }

    async def _rpc_session_takeOver(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """End the terminal's process, wait for its exit, then resume the conversation in
        hage: one writer at every moment. With no exit in time nothing is resumed, and the
        caller asks the person before a call with `force` (SIGKILL)."""
        row = self.store.resolve(params["sessionId"])
        if self._drives(row):
            raise OperationUnavailable(f"hage drives session {row.session_id} already")
        if not self._in_terminal(row):
            raise OperationUnavailable(
                f"session {row.session_id} is not live in a terminal: Resume and send"
            )
        adapter = self._adapter_for(row.agent_type)
        adapter.session_capabilities("created").require("resume")
        self._refuse_not_resumable(row)
        writer = await self._writer_process(row, adapter)
        if writer is None and row.runs_in == "pane":
            raise OperationUnavailable(
                f"session {row.session_id} runs in a Herdr pane, and hage sees no process that"
                " writes it yet: try again when its agent runs"
            )
        ended, pid, mode = await self._end_terminal(row, adapter, writer, bool(params.get("force")))
        if not ended:
            return {"sessionId": row.session_id, "ended": False, "pid": pid}
        try:
            live = await self._resume(row.session_id, mode=mode)
        except Exception as exc:
            self.store.mark_exited(
                row.session_id,
                liveness="exited-clean",
                exited_at=time.time(),
                reason=f"hage ended its terminal to take it over, and the resume failed: {exc}",
            )
            raise
        return {
            "sessionId": row.session_id,
            "ended": True,
            "pid": pid,
            "mode": getattr(live.agent, "mode", None) or mode,
        }

    async def _rpc_session_moveToHerdr(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """End the process that runs the conversation (a terminal's, or hage's own when no
        turn runs) and return the argv that resumes it in a Herdr pane, which is then its
        one writer. The bridge opens the pane."""
        row = self.store.resolve(params["sessionId"])
        adapter = self._adapter_for(row.agent_type)
        drives = self._drives(row)
        if not drives and not self._in_terminal(row):
            raise OperationUnavailable(
                f"session {row.session_id} is not live: Open in Herdr resumes it in a pane"
            )
        if not drives and row.runs_in == "pane":
            raise OperationUnavailable(
                f"session {row.session_id} runs in a Herdr pane already: Focus in Herdr"
            )
        if row.agent_session_id is None:
            raise OperationUnavailable(f"session {row.session_id} has no conversation yet to move")
        self._refuse_not_resumable(row, pane=True)
        live = self.live.get(row.session_id)
        if drives and live.turns:
            raise OperationUnavailable(
                f"busy: a turn runs in {row.session_id}; move it when the turn ends"
            )
        writer = None if drives else await self._writer_process(row, adapter)
        mode, source = self._kept_mode(row, adapter, writer.handle if writer else None)
        views = self._pane_only_views(row, adapter, writer)
        # Refused before anything ends: the pane must be able to take the conversation.
        pane = await self._move_pane(row, adapter, mode, source)
        if pane is None:
            raise UnsupportedOperation(f"{row.agent_type} cannot run in a Herdr pane")
        if drives:
            await self._stop_live(row.session_id, live, "hage ended it to move it to Herdr")
        elif not views:
            ended, pid, _ = await self._end_terminal(
                row, adapter, writer, bool(params.get("force")), pane=True
            )
            if not ended:
                return {"sessionId": row.session_id, "ended": False, "pid": pid}
        if not views:
            await self._one_writer(self.store.get(row.session_id), adapter, pane=True)
        self.store.set_runs_in(row.session_id, "pane")
        if pane.mode:
            self.store.set_mode(row.session_id, pane.mode)
        # Not exited: the pane runs it from now, before its process is seen.
        self.store.mark_exited(
            row.session_id,
            liveness="unknown",
            reason="moved to a Herdr pane",
            exited_at=None,
            tell=False,
        )
        task = self.store.get_task(row.task_id) if row.task_id else None
        return {
            "sessionId": row.session_id,
            "ended": True,
            "agent": row.agent_type,
            "cwd": row.cwd,
            "mode": pane.mode,
            "runsIn": "pane",
            "pane": {
                "argv": pane.argv,
                "kind": row.agent_type,
                "cwd": row.cwd,
                **self._pane_env(adapter, row.session_id, pane),
            },
            "task": task.name if task else None,
        }

    async def _move_pane(
        self, row: Any, adapter: AgentAdapter, mode: str | None, source: str
    ) -> PaneStart | None:
        """Off the loop: opencode's may open hage's store to learn where the session lives."""
        return await asyncio.to_thread(
            adapter.pane_start,
            # The agent's pane default applies when nothing states the mode.
            mode=None if source == "default" else mode,
            prompt=None,
            resume=row.agent_session_id,
            read_dirs=self._read_dirs(row),
            **({"config": row.config} if row.config else {}),
        )

    async def _writer_process(self, row: Any, adapter: AgentAdapter) -> Writer | None:
        """The process that writes the conversation now, read from the process table at
        the call: the sweep may be a minute old."""
        held = self.held_pids.get(row.session_id)

        def find() -> Writer | None:
            handles = self.scan()
            if handles is None:
                if held is None:
                    raise OperationUnavailable(
                        f"ps did not answer: no process is known to write session {row.session_id}"
                    )
                return None
            found: list[Writer] = []
            for h in handles:
                claim = _writes(adapter, h, row.agent_session_id) if row.agent_session_id else None
                if h.pid == held or claim is not None:
                    found.append(Writer(h, claim))
            own = next((w for w in found if w.claim and w.claim.terminal == "own"), None)
            if own and adapter.own_terminal_beats_shared:
                return own._replace(beside=tuple(w for w in found if w is not own and w.claim))
            # A shared writer that a pane cannot view decides, else the pane views one writer
            # while that one goes on writing beside it.
            unviewed = next(
                (
                    w
                    for w in found
                    if adapter.pane_views_shared_writer
                    and w.claim
                    and w.claim.terminal == "none"
                    and not adapter.pane_views_writer(w.handle)
                ),
                None,
            )
            chosen = unviewed or next(iter(found), None)
            if chosen is None:
                return None
            beside = tuple(w for w in found if w is not chosen and w.claim is not None)
            return chosen._replace(beside=beside)

        found = await asyncio.get_running_loop().run_in_executor(None, find)
        if found is None and held is not None:
            return Writer(ProcessHandle(pid=held, argv=()), None)
        return found

    def _kept_mode(
        self, row: Any, adapter: AgentAdapter, handle: ProcessHandle | None
    ) -> tuple[str | None, str]:
        """The mode the new place keeps: hage's own, the terminal's from its argv, else the
        agent's default."""
        if self._drives(row) and row.mode:
            return row.mode, "hage"
        mode = adapter.terminal_mode(handle.argv) if handle else None
        if mode:
            return mode, "terminal"
        return adapter.default_mode, "default"

    def _pane_only_views(self, row: Any, adapter: AgentAdapter, writer: Writer | None) -> bool:
        """A move to a pane ends nothing: a shared writer keeps the session, and the pane's
        agent is a second view of it."""
        return (
            adapter.pane_views_shared_writer
            and writer is not None
            and self._writer_is_shared(row, adapter, writer)
            and adapter.pane_views_writer(writer.handle)
        )

    def _never_ended(
        self, row: Any, adapter: AgentAdapter, writer: Writer | None, *, pane: bool = False
    ) -> str | None:
        """Why a hand-over refuses to end this writer; `None` when it may."""
        if writer is None:
            return None
        if self._writer_is_shared(row, adapter, writer):
            if (
                pane
                and adapter.pane_views_shared_writer
                and not adapter.pane_views_writer(writer.handle)
            ):
                return (
                    f"is live with no known terminal: process {writer.handle.pid} is a server"
                    " that a Herdr pane cannot view (it holds the session's store), and hage"
                    " never ends it"
                )
            return (
                f"is live with no known terminal: process {writer.handle.pid} writes many"
                " sessions, and hage never ends it"
            )
        other = self._beside(adapter, writer, pane=pane)
        if other is not None:
            return (
                f"is also written by process {other}: ending process {writer.handle.pid}"
                " would leave the session to it"
            )
        return None

    def _beside(self, adapter: AgentAdapter, writer: Writer, *, pane: bool) -> int | None:
        """A second writer that outlives the end of this one: not its child, and not a shared
        writer the pane only views (`_one_writer`)."""
        viewed = pane and adapter.pane_views_shared_writer
        for w in writer.beside:
            if w.handle.ppid == writer.handle.pid:
                continue
            if (
                viewed
                and w.claim
                and w.claim.terminal == "none"
                and adapter.pane_views_writer(w.handle)
            ):
                continue
            return w.handle.pid
        return None

    def _writer_is_shared(self, row: Any, adapter: AgentAdapter, writer: Writer | None) -> bool:
        """The process writes many sessions or has no terminal of its own: hage never ends it."""
        if writer is None:
            return False
        part = adapter.hook
        held_server = (
            part is not None
            and part.held_process_writes_many
            and writer.handle.pid == self.held_pids.get(row.session_id)
        )
        return held_server or (writer.claim is not None and writer.claim.terminal == "none")

    async def _end_terminal(
        self,
        row: Any,
        adapter: AgentAdapter,
        writer: Writer | None,
        force: bool,
        *,
        pane: bool = False,
    ) -> tuple[bool, int | None, str | None]:
        """SIGTERM (SIGKILL with `force`) the process that writes the conversation, and
        wait for its exit. Returns whether it ended, its pid, and the mode it ran in."""
        mode, _ = self._kept_mode(row, adapter, writer.handle if writer else None)
        if writer is None:
            return True, None, mode
        if refusal := self._never_ended(row, adapter, writer, pane=pane):
            raise OperationUnavailable(f"session {row.session_id} {refusal}")
        pid = writer.handle.pid
        self._live(row.session_id, pid)
        try:
            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        except ProcessLookupError:
            pass
        if not await self.exits.wait(pid, FORCE_WAIT if force else self.end_wait):
            return False, pid, mode
        # An extension's held connection may drop after the exit is seen.
        if self.held_pids.get(row.session_id) == pid:
            del self.held_pids[row.session_id]
        self.live_pids.pop(row.session_id, None)
        self.store.mark_exited(
            row.session_id,
            liveness="exited-clean",
            reason=f"hage ended process {pid} to hand it over",
            exited_at=time.time(),
        )
        return True, pid, mode

    async def _rpc_session_discover(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        since = params.get("since")
        return await self.sweep(None if since is None else float(since))

    async def _rpc_session_read(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Content from the files, cursor plus delta, normalized into the same
        `session/update` vocabulary the live stream uses.

        The staleness is stated, never implied: when the app read, when the agent last
        wrote, and whether the read stopped short of the end.
        """
        row = self.store.resolve(params["sessionId"])
        journal_only, path = await asyncio.to_thread(self._read_source, row)
        adapter = None if journal_only else self._adapter_for(row.agent_type)
        if not journal_only and not path:
            raise OperationUnavailable(
                f"session {row.session_id} has no transcript on disk to read"
            )
        caller = await self._caller_of(params)
        reader = caller["sessionId"] if caller else None
        if params.get("rewind"):
            cursor = None
        elif reader is None:
            cursor = self._cursor_of(row)
        else:
            saved = self.store.read_cursor(reader, row.session_id)
            cursor = Cursor(**saved) if saved else None
        seen = cursor.journal if cursor else 0
        if not journal_only and cursor is not None and cursor.inode == JOURNAL_CURSOR:
            # A journal's seq is no position in the store that appeared since.
            cursor = None
        budget = params.get("budget") or (AGENT_READ_BUDGET if reader else None)
        loop = asyncio.get_running_loop()
        if journal_only:
            awaited = self._awaited_turns(row.session_id)
            result = await loop.run_in_executor(
                None, self._journal_read, row.session_id, cursor, awaited, budget
            )
        else:
            with _transcript_must_exist(row, path):
                result = await loop.run_in_executor(
                    None, adapter.read_session, path, cursor, budget
                )
                result = await self._with_refused_read(row, adapter, path, result, cursor, seen)
        if not params.get("peek"):
            if reader is None:
                self.store.set_cursor(row.session_id, result.cursor.__dict__)
            else:
                self.store.set_read_cursor(reader, row.session_id, result.cursor.__dict__)
            if result.activity_at:
                self.store.set_activity(row.session_id, result.activity_at)
        fidelity = (
            None
            if journal_only
            else (await asyncio.to_thread(self._fidelity, [row])).get(row.session_id)
        )
        return {
            "sessionId": row.session_id,
            "path": path,
            "updates": result.updates,
            "readAt": result.read_at,
            "activityAt": result.activity_at,
            "reset": result.reset,
            "truncated": result.truncated,
            "offset": result.cursor.offset,
            "size": result.cursor.size,
            "journal": journal_only,
            "fidelity": fidelity,
            "inFlight": in_flight(result.updates),
        }

    async def _with_refused_read(
        self,
        row: Any,
        adapter: AgentAdapter,
        path: str,
        result: ReadResult,
        cursor: Cursor | None,
        seen: int,
    ) -> ReadResult:
        """A store read with the refused turns it has not shown yet, each in its place. The
        cursor keeps the last journal seq passed: a refused turn shown, or an errored turn that
        the store holds (#890)."""
        if not await asyncio.to_thread(self.journal.exists, row.session_id):
            return result
        journal_turns = await asyncio.to_thread(self._journal_turns, row.session_id)
        fresh = [t for t in journal_turns if t["error"] and -t["start_offset"] > seen]
        if not fresh:
            return replace(result, cursor=replace(result.cursor, journal=seen))
        live = row.session_id in self.live or self._pid_of(row.session_id) is not None
        stored = await self.turns.turns(row.session_id, adapter, path, live=live)
        awaited = self._awaited_turns(row.session_id)
        refused_turns, _ = _split_unstored(fresh, stored, awaited)
        refused = {t["start_offset"] for t in refused_turns}
        pending: list[tuple[int | None, list[dict[str, Any]]]] = []
        for turn in fresh:
            if turn["request_id"] in awaited:
                break
            if turn["start_offset"] not in refused:
                seen = -turn["start_offset"]
                continue
            size = turn["transcript_size"]
            if result.truncated and (size is None or size > result.cursor.offset):
                break
            updates, _ = await asyncio.to_thread(
                self._journal_range, row.session_id, -turn["start_offset"], -turn["end_offset"]
            )
            pending.append((size, updates))
            seen = -turn["start_offset"]
        return replace(
            result,
            updates=_interleaved(result.updates, pending),
            cursor=replace(result.cursor, journal=seen),
        )

    async def _rpc_session_forget(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        return self._forget(params["sessionId"])

    def _forget(self, handle: str) -> dict[str, Any]:
        """Drop the app's record. The agent's own files are never touched — this app
        reads them and does not own them."""
        row = self.store.resolve(handle)
        if row.session_id in self.live:
            raise OperationUnavailable(
                f"session {row.session_id} is live in this daemon; stop it first"
            )
        ext = self.extensions.row_ext(row.session_id)
        cached = self.extensions.state_store().get("inferred", f"{row.session_id}:subject", {})
        label = {
            "subject": ext.get("inferred", {}).get("subject") or cached.get("text"),
            "subjectAt": cached.get("calculated_at"),
            "agentTitle": ext.get("prose", {}).get("title")
            or self._agent_title(self.adapters.get(row.agent_type), row.agent_session_id),
            "firstMessage": ext.get("prose", {}).get("firstMessage"),
            "nameSource": row.name_source,
        }
        self.live_pids.pop(row.session_id, None)
        self.held_pids.pop(row.session_id, None)
        self._records_read_at.pop(row.session_id, None)
        self.turns.forget(row.session_id)
        self.history.forget(row.session_id)
        self.journal.forget(row.session_id)
        self._drop_handoff(row.session_id)
        self._drop_read_path(row.session_id)
        return {
            "sessionId": self.store.forget(row.session_id, time.time(), label=label),
            "entombed": True,
        }

    # -- rpc methods: artifacts (#322) -------------------------------------

    def _artifact_session(self, handle: str) -> str:
        """A session hage holds, or a forgotten one whose kept artifacts stay."""
        try:
            return self.store.resolve(handle).session_id
        except ForgottenSession as exc:
            return exc.session_id
        except UnknownSession:
            matches = self.store.forgotten_artifact_sessions(handle)
            if len(matches) == 1 or handle in matches:
                return handle if handle in matches else matches[0]
            if matches:
                raise AmbiguousSessionPrefix(handle, matches) from None
            raise

    async def _rpc_messages_lookBack(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Read one session again from its start, for one extractor (`extractor`) or all;
        their gaps are tried again. It starts the work and answers at once."""
        if not params.get("sessionId"):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "name a sessionId")
        session_id = self.store.resolve(params["sessionId"]).session_id
        try:
            names = self.feed.look_back(session_id, params.get("extractor"))
        except KeyError:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"no extractor {params.get('extractor')!r} is loaded"
            ) from None
        return {"started": True, "sessionId": session_id, "extractors": names}

    async def _rpc_artifacts_list(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """One session (`sessionId`), one task (`task`), or all. `status`: one status, a
        list, or `all`; kept and found by default. Forgotten sessions are left out unless
        `forgotten` is true or the session is named. `hidden`: how many hidden artifacts the same
        filters match, whatever `status` is."""
        session_id = (
            self._artifact_session(params["sessionId"]) if params.get("sessionId") else None
        )
        task_id = self.store.resolve_task(params["task"]).task_id if params.get("task") else None
        status = params.get("status", list(SHOWN_STATUSES))
        if status == "all":
            status = None
        for s in [status] if isinstance(status, str) else status or []:
            if s not in ARTIFACT_STATUSES:
                raise jsonrpc.RpcError(
                    jsonrpc.INVALID_PARAMS,
                    f"status is one of {ARTIFACT_STATUSES} or all, not {s!r}",
                )
        scope = {
            "session_id": session_id,
            "task_id": task_id,
            "kind": params.get("kind"),
            "media_type": params.get("mediaType"),
            "text": params.get("text"),
            "forgotten": bool(params.get("forgotten") or session_id),
        }
        rows = self.store.list_artifacts(status=status, **scope)
        ids = list(dict.fromkeys(r.session_id for r in rows))
        if session_id and session_id not in ids:
            ids.append(session_id)
        # A forget or a remove drops a session's gaps: those left are of sessions hage holds.
        held = {s.session_id: s for s in self.store.list()}
        gaps = [
            g
            for g in self.store.gaps(session_id=session_id)
            if g.session_id in ids
            or (
                session_id is None
                and g.session_id in held
                and (task_id is None or held[g.session_id].task_id == task_id)
            )
        ]
        ids += [sid for sid in dict.fromkeys(g.session_id for g in gaps) if sid not in ids]
        return {
            "artifacts": [_artifact_row(r) for r in rows],
            "hidden": len(self.store.list_artifacts(status="hidden", **scope)),
            "sessions": {sid: self.store.artifact_label(sid) for sid in ids},
            "gaps": [
                {
                    "id": g.id,
                    "extractor": g.extractor,
                    "sessionId": g.session_id,
                    "turnFrom": g.turn_from,
                    "turnTo": g.turn_to,
                    "error": g.error,
                    "at": g.at,
                }
                for g in gaps
            ],
        }

    async def _rpc_artifacts_file(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """What the viewer pane may show of one file artifact (`id`): its path from the store,
        its viewer, size and time. With `read` (bytes), a text viewer's text when the file is
        not larger: `tooLarge` says when it is. A Markdown file also gives `sessionFiles`, unless
        `sessionFiles` is false."""
        if not isinstance(params.get("id"), int) or isinstance(params.get("id"), bool):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "id is an artifact id")
        row = self.store.get_artifact(params["id"])
        if row.kind != "file":
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, f"artifact {row.id} is not a file")
        view = await asyncio.to_thread(artifact_view.look, row.value, row.media_type)
        out = {"id": row.id, "mediaType": row.media_type, **artifact_view.describe(view)}
        if view.viewer == "markdown" and params.get("sessionFiles", True) is not False:
            # The targets of its relative links: the pane opens one of these, never another path.
            out["sessionFiles"] = [
                _artifact_row(r)
                for r in self.store.list_artifacts(
                    session_id=row.session_id, kind="file", status=None
                )
                if r.id != row.id
            ]
        asked = params.get("read")
        if view.viewer in artifact_view.TEXTUAL and isinstance(asked, int) and asked >= 0:
            limit = min(asked, self._artifact_text_limit())
            if (view.size or 0) > limit:
                out["tooLarge"] = True
            else:
                try:
                    out["text"] = await asyncio.to_thread(artifact_view.read_text, row.value, limit)
                except OSError as exc:
                    out["error"] = exc.strerror or str(exc)
        return out

    def _artifact_text_limit(self) -> int:
        """The artifacts extension's Text viewer limit, in bytes: a page cannot ask for more."""
        mb = self.extensions.settings_values().get("artifacts", {}).get("textLimit")
        if not isinstance(mb, int | float) or isinstance(mb, bool):
            mb = artifact_view.TEXT_LIMIT_MB
        return int(min(mb, artifact_view.TEXT_LIMIT_MB) * 1024 * 1024)

    async def _rpc_artifacts_status(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Keep or dismiss one artifact (`id`), many (`ids`, all or none), or keep all found
        of a session (`sessionId`)."""
        status = params.get("status")
        if status not in ARTIFACT_STATUSES:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, f"status is one of {ARTIFACT_STATUSES}, not {status!r}"
            )
        if params.get("ids") is not None:
            ids = _artifact_ids(params["ids"])
            newly = self._newly_kept(ids, status)
            changed = self.store.set_artifacts_status(ids, status)
            for session_id, ids in changed.items():
                self._artifacts_changed(session_id, [i for i in ids if i in newly])
            return {"changed": [i for ids in changed.values() for i in ids]}
        if params.get("id") is not None:
            newly = self._newly_kept([int(params["id"])], status)
            row = self.store.set_artifact_status(int(params["id"]), status)
            self._artifacts_changed(row.session_id, sorted(newly))
            return {"changed": [row.id], "artifact": _artifact(row)}
        if not params.get("sessionId"):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "name an artifact id or a sessionId")
        if status != "kept":
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, "a whole session can only be kept (Keep all)"
            )
        session_id = self._artifact_session(params["sessionId"])
        changed = self.store.keep_found(session_id)
        self._artifacts_changed(session_id, changed)
        return {"changed": changed}

    async def _rpc_artifacts_delete(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """One artifact (`id`), many (`ids`, all or none), or all of one forgotten session
        (`sessionId`)."""
        if params.get("ids") is not None:
            deleted = self.store.delete_artifacts(_artifact_ids(params["ids"]))
            for session_id in deleted:
                self._artifacts_changed(session_id)
            return {"deleted": sum(len(ids) for ids in deleted.values())}
        if params.get("id") is not None:
            session_id = self.store.get_artifact(int(params["id"])).session_id
            deleted = self.store.delete_artifact(int(params["id"]))
            self._artifacts_changed(session_id)
            return {"deleted": deleted}
        if not params.get("sessionId"):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "name an artifact id or a sessionId")
        session_id = self._artifact_session(params["sessionId"])
        try:
            deleted = self.store.delete_session_artifacts(session_id)
        except ValueError as exc:
            raise OperationUnavailable(str(exc)) from None
        self._artifacts_changed(session_id)
        return {"deleted": deleted}

    def _newly_kept(self, ids: list[int], status: str) -> set[int]:
        if status != "kept":
            return set()
        return {i for i in ids if self.store.get_artifact(i).status != "kept"}

    def _artifacts_changed(self, session_id: str, kept: list[int] | None = None) -> None:
        self.extensions.notify("artifacts.changed", {"sessionId": session_id, "kept": kept or []})

    # -- rpc methods: activity history (#125) ------------------------------

    def _history_settings(self) -> dict[str, int]:
        return history.settings(_read_settings(self.paths.settings).get("history"))

    def _history_read_bytes(self) -> int:
        return self._history_settings()["read"] * 1024

    def _history_on_sweep(self, session_id: str, adapter: AgentAdapter, path: str) -> None:
        turns = self.store.turns(session_id)
        page, _ = entries(turns, limit=self._history_settings()["count"])
        self.history.queue(
            session_id,
            adapter,
            path,
            shown(turns, page),
            gated=True,
            snapshot=snapshot_of(self.store.turn_scan(session_id)),
        )

    async def _turn_targets(self, live_now: set[str]) -> dict[str, tuple[AgentAdapter, str]]:
        """Each live session's file to scan for turns, and each session that stopped since the
        last sweep: a created chat's store included (#780 concern 22). The files not found yet
        are looked for off the loop first."""
        rows = [
            r
            for r in self.store.list()
            if r.agent_type in self.adapters
            and (r.session_id in live_now or self.turns.holds_live(r.session_id))
        ]
        await self._warm_read_paths(rows)
        targets: dict[str, tuple[AgentAdapter, str]] = {}
        for r in rows:
            if path := self._read_path(r, look=False):
                targets[r.session_id] = (self.adapters[r.agent_type], path)
        return targets

    def _on_loop(self) -> bool:
        """Whether this thread runs the daemon's own loop, not another thread's loop."""
        try:
            return asyncio.get_running_loop() is self._loop
        except RuntimeError:
            return False

    def _read_path(self, row: Any, *, look: bool = True) -> str | None:
        """The file hage reads a session from (#860): its transcript, else its agent's store.
        A store is never recorded as the row's transcript: replay and the journal count bytes.
        Found once per session: the agent's glob runs on a miss only, and a miss is looked for
        again after a while. `look=False` reads only what is found already (#780 concern 30).
        On the loop a miss returns None and is looked for in a task off the loop (#1170)."""
        if row.transcript_path:
            return row.transcript_path
        held, path = self._held_read_path(row)
        if held:
            return path
        if not look:
            return None
        if self._on_loop():
            self._look_later(row)
            return None
        at = time.monotonic()
        return self._remember_read_path(row, self._look_for(row), at)

    def _held_read_path(self, row: Any) -> tuple[bool, str | None]:
        """Whether a read path is held for the row, and it: a found path, which can be stale until
        the next sweep or warm; a read of a gone file is refused by `_transcript_must_exist`. Or a
        miss (None) for `READ_PATH_MISS_SECONDS`."""
        held = self._read_paths.get(_read_key(row))
        if held is None:
            return False, None
        path, at = held
        if path is not None:
            return True, path
        if time.monotonic() - at < READ_PATH_MISS_SECONDS:
            return True, None
        return False, None

    def _look_for(self, row: Any) -> str | None:
        """The file the agent names for the row. Reads the agent's files: runs off the loop."""
        adapter = self.adapters.get(row.agent_type)
        return _transcript_of(adapter, row) or _store_of(adapter, row)

    def _remember_read_path(self, row: Any, path: str | None, at: float) -> str | None:
        if len(self._read_paths) >= READ_PATHS_KEPT:
            self._read_paths.clear()
        self._read_paths[_read_key(row)] = (path, at)
        return path

    def _drop_read_path(self, session_id: str) -> None:
        """Forgets the read path of a session row that is about to go (#1184)."""
        with contextlib.suppress(UnknownSession):
            row = self.store.get(session_id)
            self._read_paths.pop(_read_key(row), None)

    def _look_later(self, row: Any) -> None:
        """Looks for the row's file in a task off the loop, once at a time per session (#1170)."""
        key = _read_key(row)
        if key in self._looking:
            return
        self._looking.add(key)
        task = asyncio.get_running_loop().create_task(self._look_off_loop(row))
        self._look_tasks.add(task)
        task.add_done_callback(self._look_tasks.discard)

    async def _look_off_loop(self, row: Any) -> None:
        key = _read_key(row)
        try:
            await self._warm_read_paths([row])
        except Exception:  # noqa: BLE001 - the next read on the loop looks again
            log.exception("the file of %s was not looked for", row.session_id)
        finally:
            self._looking.discard(key)

    async def _forget_gone_read_paths(
        self, keys: list[tuple[str, str | None]]
    ) -> set[tuple[str, str | None]]:
        """Drops the held found paths of `keys` whose file is gone, so the next read looks again,
        and returns the keys dropped. The stats run in a thread (#1099, concern 30)."""
        found = [
            (key, path)
            for key in keys
            if (held := self._read_paths.get(key)) and (path := held[0]) is not None
        ]
        if not found:
            return set()
        gone = await asyncio.to_thread(
            lambda: [(key, path) for key, path in found if not os.path.exists(store_file(path))]
        )
        dropped = set()
        for key, path in gone:
            held = self._read_paths.get(key)
            if held is not None and held[0] == path:
                self._read_paths.pop(key, None)
                dropped.add(key)
        return dropped

    async def _warm_read_paths(self, rows: list[Any]) -> None:
        """Looks for the files of the rows whose read path is not known yet, in a thread, so
        the loop's `_read_path` finds them held (#1062, concern 30)."""
        await self._forget_gone_read_paths([_read_key(r) for r in rows])
        todo = [r for r in rows if not r.transcript_path and not self._held_read_path(r)[0]]
        if not todo:
            return
        at = time.monotonic()
        found = await asyncio.to_thread(lambda: [self._look_for(r) for r in todo])
        for row, path in zip(todo, found, strict=True):
            if self._row_exists(row.session_id):
                self._remember_read_path(row, path, at)

    def _row_exists(self, session_id: str) -> bool:
        try:
            self.store.get(session_id)
        except UnknownSession:
            return False
        return True

    async def _read_by_path(self, row: Any, reader: Callable[..., Any]) -> Any:
        """`reader` on the row's read path, in one thread hop."""
        return await asyncio.to_thread(lambda: reader(self._read_path(row), row.agent_session_id))

    async def _warm_all_read_paths(self) -> None:
        """A restart holds no read path, so the first read of each row would look on the loop."""
        try:
            await self._warm_read_paths(self.store.list())
        except Exception:  # noqa: BLE001 - each read then looks for its own file
            log.exception("the files of the sessions were not looked for at the start")

    def _read_path_fresh(self, row: Any) -> str | None:
        """`_read_path` that looks again instead of holding a miss: a store written since is found
        now (#886, #889). A path already found is kept, so a poll does not glob for it."""
        held = self._read_paths.get(_read_key(row))
        if held is None or held[0] is None:
            self._read_paths.pop(_read_key(row), None)
        return self._read_path(row)

    def _transcript_of_row(self, row: Any) -> tuple[AgentAdapter, str]:
        path = self._read_path(row)
        if not path or row.agent_type not in self.adapters:
            raise OperationUnavailable(
                f"session {row.session_id} has no transcript on disk to read"
            )
        return self.adapters[row.agent_type], path

    def _held_transcript_of_row(self, row: Any) -> tuple[AgentAdapter, str]:
        """On the loop: the row's held read path. A path not looked for yet is looked for in a
        task, so this raises "not found yet" until that look holds it."""
        path = self._read_path(row)
        if path and row.agent_type in self.adapters:
            return self.adapters[row.agent_type], path
        if row.agent_type in self.adapters and not self._held_read_path(row)[0]:
            raise OperationUnavailable(
                f"session {row.session_id} transcript not found yet; try again"
            )
        raise OperationUnavailable(f"session {row.session_id} has no transcript on disk to read")

    def _read_source(self, row: Any) -> tuple[bool, str | None]:
        """Whether the journal is the record of the session, and else the file to read. Runs
        off the loop: it looks for the agent's file (#780 concern 30)."""
        journal_only = self._journal_only(row)
        return journal_only, None if journal_only else self._read_path(row)

    def _journal_only(self, row: Any) -> bool:
        """A session whose agent store has nothing (a refused first turn writes none), so
        the journal is what hage saw of it (#886). A miss is looked for again once its
        `READ_PATH_MISS_SECONDS` have passed."""
        if not self.journal.exists(row.session_id):
            return False
        path = self._read_path(row)
        file = store_file(path) if path else None
        return not file or (os.path.isfile(file) and os.path.getsize(file) == 0)

    def _journal_read(
        self,
        session_id: str,
        cursor: Cursor | None,
        awaited: set[str] | None = None,
        budget: int | None = None,
    ) -> ReadResult:
        """The journal's updates after the cursor. The cursor's offset is the last seq returned.
        Its `journal` mark is that seq, or the seq before the first turn the read did not finish,
        so a store read that follows shows each refused turn the reader has not seen whole. The
        journal stops before an errored turn in `awaited`: its store takes its place (#898)."""
        since = cursor.offset if cursor else 0
        logged = self.journal.entries(session_id)
        turns = _journal_turns_of(logged)
        held = min(
            (
                -t["start_offset"]
                for t in turns
                if awaited and t["error"] and t["request_id"] in awaited
            ),
            default=None,
        )
        window = [e for e in logged if e["seq"] > since and (held is None or e["seq"] < held)]
        budget = budget or DEFAULT_BUDGET
        taken, used = 0, 0
        while taken < len(window) and used < budget:
            used += len(json.dumps(window[taken].get("update") or {}))
            taken += 1
        entries = window[:taken]
        last = entries[-1] if entries else None
        seq = last["seq"] if last else since
        end = window[-1]["seq"] if window else since
        journal_mark = min(
            (
                -t["start_offset"] - 1
                for t in turns
                if -t["start_offset"] <= seq and (t["end_offset"] is None or -t["end_offset"] > seq)
            ),
            default=seq,
        )
        return ReadResult(
            updates=[e.get("update") or {} for e in entries],
            cursor=Cursor(offset=seq, size=end, inode=JOURNAL_CURSOR, journal=journal_mark),
            read_at=time.time(),
            activity_at=last["at"] if last else 0.0,
            truncated=taken < len(window),
        )

    def _journal_range(
        self, session_id: str, start: int, end: int | None
    ) -> tuple[list[dict[str, Any]], bool]:
        """The journal's updates from seq `start` to `end` (no end: to the last), within the
        range budget. A journal turn's offsets are its journal seqs (#886)."""
        updates: list[dict[str, Any]] = []
        used = 0
        for entry in self.journal.entries(session_id):
            if entry["seq"] < start:
                continue
            if end is not None and entry["seq"] > end:
                break
            update = entry.get("update") or {}
            used += len(json.dumps(update))
            if used > RANGE_BYTES and updates:
                return updates, True
            updates.append(update)
        return updates, False

    def _journal_turns(self, session_id: str) -> list[dict[str, Any]]:
        return _journal_turns_of(self.journal.entries(session_id))

    def _activity_source(self, row: Any) -> tuple[AgentAdapter | None, str | None]:
        """The adapter and store path of a session; no path when its journal is the record.
        Runs off the loop, so it takes the row the loop already read."""
        if self._journal_only(row):
            return None, None
        return self._transcript_of_row(row)

    async def _rpc_session_activity(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The newest entries, oldest first; text is inferred for these only, so a first
        read may show none yet."""
        row = self.store.resolve(params["sessionId"])
        adapter, path = await asyncio.to_thread(self._activity_source, row)
        limit = params.get("limit") or self._history_settings()["count"]
        before = params.get("before")
        if "limit" in params and (not isinstance(params["limit"], int) or params["limit"] < 1):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "limit is a whole number from 1")
        if before is not None and not isinstance(before, int):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "before is an entry's startOffset")
        if path is None:
            turns = await asyncio.to_thread(self._journal_turns, row.session_id)
            awaited = self._awaited_turns(row.session_id)
            turns = [_as_open(t) if t["error"] and t["request_id"] in awaited else t for t in turns]
        else:
            live = row.session_id in self.live or self._pid_of(row.session_id) is not None
            journaled = await asyncio.to_thread(self.journal.exists, row.session_id)
            journal_turns = (
                await asyncio.to_thread(self._journal_turns, row.session_id) if journaled else []
            )
            # No await between the store's turns and the refused ones: both see the same index.
            with _transcript_must_exist(row, path):
                turns = await self.turns.turns(row.session_id, adapter, path, live=live)
            turns = history.with_origins(turns, self.store.turn_origins(row.session_id))
            if journaled:
                refused, opened = _split_unstored(
                    journal_turns, turns, self._awaited_turns(row.session_id)
                )
                turns = _with_refused(turns, refused + opened)
        page, older = entries(turns, limit=limit, before=before, label=self._session_label)
        if path is not None:
            self.history.queue(
                row.session_id,
                adapter,
                path,
                shown(turns, page),
                gated=False,
                snapshot=snapshot_of(self.store.turn_scan(row.session_id)),
            )
        return {
            "sessionId": row.session_id,
            "entries": page,
            "olderUnread": older,
            "inferring": self.history.inference is not None,
            "wholeSession": self._whole_session(row.session_id, turns),
        }

    def _whole_session(self, session_id: str, turns: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "estimate": history.estimate(
                history.whole_session(turns), self.store.history_call_means()
            ),
            "read": self.history.whole_state(session_id),
        }

    async def _rpc_session_activity_read(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Starts a Whole-session read, or joins the one running; returns at once."""
        row = self.store.resolve(params["sessionId"])
        if self.history.inference is None:
            raise OperationUnavailable("model summaries are off (HAGE_INFERENCE=on turns them on)")
        journal_only, path = await asyncio.to_thread(self._read_source, row)
        if journal_only:
            # The journal's turns have no transcript to read a summary from: nothing is queued.
            return {"sessionId": row.session_id, **self._whole_session(row.session_id, [])}
        adapter, path = await asyncio.to_thread(self._transcript_of_row, row)
        live = row.session_id in self.live or self._pid_of(row.session_id) is not None
        with _transcript_must_exist(row, path):
            turns = await self.turns.turns(row.session_id, adapter, path, live=live)
        self.history.read_whole(
            row.session_id,
            adapter,
            path,
            history.whole_session(turns),
            snapshot_of(self.store.turn_scan(row.session_id)),
        )
        return {"sessionId": row.session_id, **self._whole_session(row.session_id, turns)}

    async def _rpc_session_activity_stop(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        row = self.store.resolve(params["sessionId"])
        return {"sessionId": row.session_id, "read": self.history.stop_whole(row.session_id)}

    async def _rpc_session_range(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """The records an entry was inferred from, as normalized updates. No end reads to
        the transcript's end, for an open turn."""
        row = self.store.resolve(params["sessionId"])
        start, end = params.get("start"), params.get("end")
        journal_turn = isinstance(start, int) and start < 0
        if journal_turn:
            valid = (end is None or isinstance(end, int)) and (end is None or end <= start)
        else:
            valid = (
                isinstance(start, int)
                and (end is None or isinstance(end, int))
                and 0 <= start <= (start if end is None else end)
            )
        if not valid:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                "start and end are byte offsets, start <= end; no end reads to the end; a "
                "journal turn's offsets are minus its journal seqs",
            )
        journal_only, path = await asyncio.to_thread(self._read_source, row)
        if journal_only or journal_turn:
            lo, hi = (-start, None if end is None else -end) if journal_turn else (start, end)
            updates, truncated = await asyncio.to_thread(
                self._journal_range, row.session_id, lo, hi
            )
        else:
            adapter, path = await asyncio.to_thread(self._transcript_of_row, row)
            stored = self.store.turns(row.session_id)
            inode = stored[0]["inode"] if stored else None
            try:
                with _transcript_must_exist(row, path):
                    updates, truncated = await asyncio.get_running_loop().run_in_executor(
                        None,
                        read_range,
                        adapter,
                        path,
                        inode,
                        start,
                        end,
                        RANGE_BYTES,
                        snapshot_of(self.store.turn_scan(row.session_id)),
                    )
            except RangeGone as exc:
                raise OperationUnavailable(f"{exc}; open the history again") from exc
        return {
            "sessionId": row.session_id,
            "start": start,
            "end": end,
            "updates": updates,
            "truncated": truncated,
        }

    def _cursor_of(self, row: Any) -> Cursor | None:
        return Cursor(**row.cursor) if row.cursor else None

    async def _rpc_session_list(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        # A daemon that has not swept yet knows nothing about the fleet, and `unknown`
        # for every live agent would be honest but useless. Sweep once, then let the
        # interval carry it — and report when the view was taken either way.
        if self.swept_at is None:
            await self.sweep()
        switch = params.get("tempCwd", "hide")
        if switch not in ("hide", "show"):
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                f"tempCwd is 'hide' or 'show', not {switch!r}",
            )
        window = params.get("window", "all")
        if window not in session_window.WINDOWS:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS,
                f"window is one of {', '.join(session_window.WINDOWS)}, not {window!r}",
            )
        keep = params.get("keep") or []
        if not isinstance(keep, list) or not all(isinstance(sid, str) for sid in keep):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "keep is a list of session ids")
        ids = params.get("ids")
        if ids is not None and (
            not isinstance(ids, list) or not all(isinstance(sid, str) for sid in ids)
        ):
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "ids is a list of session ids")
        names = {t.task_id: t.name for t in self.store.list_tasks()}
        waiting = {a.session_id for a in self.store.pending_asks()}
        rows = self._rows_named(ids, window, waiting) if ids is not None else self._seen_rows()
        roots = tempcwd.temp_roots()
        temp_cwds = {cwd for cwd in {r.cwd for r in rows} if is_temp_cwd(cwd, roots)}
        temp = {r.session_id for r in rows if r.cwd in temp_cwds}
        on_disk: dict[str, set[str]] = {}
        if switch == "hide":
            # Waiting on you beats the switch; alive does not, since a temp-folder
            # session is most often one an agent or a test is running right now.
            kept = [r for r in rows if r.session_id not in temp or r.session_id in waiting]
            hidden, rows = len(rows) - len(kept), kept
        else:
            hidden = 0
        # A hint's read holds only the rows it names: the subagent and plan caches of the rest stay.
        listed = None if ids is not None else rows
        agents = sorted({r.agent_type for r in rows})
        if ids is None and window != "all":
            wanted = session_window.needed(
                rows, self._drawn(rows, window, waiting, time.time()), set(keep)
            )
            rows = [r for r in rows if r.session_id in wanted]
        subagents = await self._subagents_for(rows, listed) if params.get("subagents") else None
        skills = await self._skills_for(rows, listed) if params.get("skills") else None
        own_page = ids is not None and len(ids) == 1
        schedules = await self._schedules_for(rows, own_page) if params.get("schedules") else None
        now = time.time()
        plans = await self._plans_for(rows) if params.get("plan") else None
        if plans is not None and listed is not None:
            self._forget_plans(listed)
        if listed is not None:
            self._forget_branches(listed)
            self._forget_skills(listed)
        turns = (subagents or {}).get("turns") or (self._turn_starts() if skills else {})
        branches = await asyncio.to_thread(self._branches, rows)
        fidelities = await asyncio.to_thread(self._fidelity, rows)
        wrote = self._you_wrote()
        asks = self.store.session_asks()
        trails = self.store.trails(TRAIL_STEPS)
        missing = self.store.missing_references_of(rows)
        grants = self.store.standing_grants()
        tasks = [
            {**_task(t), "sessions": len(self.store.sessions_for_task(t.task_id))}
            for t in self.store.list_tasks()
        ]
        read_paths = await asyncio.to_thread(
            lambda: {r.session_id: self._read_path(r) for r in rows}
        )
        hand_overs = await asyncio.to_thread(
            lambda: {r.session_id: self._hand_overs(r, on_disk) for r in rows}
        )
        sessions = [
            {
                "sessionId": r.session_id,
                "agent": r.agent_type,
                "origin": r.origin,
                "runsIn": r.runs_in,
                "cwd": r.cwd,
                "tempCwd": r.session_id in temp,
                "mode": r.mode,
                "agentSessionId": r.agent_session_id,
                "liveness": (liveness := self._liveness(r))[0],
                "livenessReason": liveness[1],
                "exitedAt": r.exited_at,
                "config": r.config,
                "configAt": r.config_at,
                "heldConfig": self._held_config(r.session_id),
                "reported": r.reported,
                "createdAt": r.created_at,
                "live": (pid := self._pid_of(r.session_id)) is not None
                or r.session_id in self.live,
                "pid": pid,
                "noTerminal": self._no_known_terminal(r.session_id),
                "sharedWriter": self._shared_writer(r.session_id),
                "terminalPid": self.terminal_pids.get(r.session_id),
                "lastActivityAt": r.last_activity_at,
                "transcript": read_paths[r.session_id],
                "readable": bool(read_paths[r.session_id]),
                "resumable": (why := hand_overs[r.session_id][0]) is None,
                "notResumableReason": why and why[0],
                "takeOver": hand_overs[r.session_id][1],
                "fork": hand_overs[r.session_id][2],
                "notForkableReason": (
                    None
                    if hand_overs[r.session_id][2]
                    else (free := hand_overs[r.session_id][3]) and free[0]
                ),
                "drives": (drives := self._drives(r)),
                "secondWriter": self.second_writers.get(r.session_id) if drives else None,
                "attention": self._attention(r, waiting),
                "standingGrant": r.session_id in grants,
                "gate": self._gate(r.agent_type, r.mode, self._gate_seat(r)),
                "taskId": r.task_id,
                "task": names.get(r.task_id),
                # Never collapsed into a boolean: a rule's placement is the app
                # saying nothing contradicted, which is not what a person saying so
                # means.
                "taskAssignedBy": r.task_assigned_by,
                "archived": r.archived_at is not None,
                "description": r.description,
                "sessionAsk": asks.get(r.session_id),
                "trail": trails.get(r.session_id),
                "name": r.name,
                "nameFixed": r.name_fixed,
                "startedBy": _started_by(r),
                "parentId": r.parent_id,
                "forked": r.forked,
                "seeded": r.seeded,
                "unsentPrompt": r.unsent_prompt,
                "interrupted": r.interrupted,
                "retained": self._retained_label(r.session_id),
                "missingParent": missing[r.session_id]["parent"],
                "missingTask": missing[r.session_id]["task"],
                **self._turn_flags(r),
                "branch": branches.get(r.session_id),
                "fidelity": fidelities.get(r.session_id),
                "youWroteAt": wrote.get(r.session_id),
                "ext": self.extensions.row_ext(r.session_id),
                **({"subagents": subagents["lists"].get(r.session_id, [])} if subagents else {}),
                **({"skills": skills.get(r.session_id, [])} if skills is not None else {}),
                **(
                    {
                        "schedules": agent_schedules.view(
                            schedules.get(r.session_id, []),
                            alive=self._liveness(r)[0] == "alive",
                            now=now,
                            turns=self._stored_turn_links(
                                r.session_id, schedules.get(r.session_id)
                            ),
                            process_started=self._process_started(r.session_id),
                        )
                    }
                    if schedules is not None
                    else {}
                ),
                **({"plan": plans.get(r.session_id)} if plans is not None else {}),
                **(
                    {"turnStartedAt": turns.get(r.session_id)}
                    if subagents or skills is not None
                    else {}
                ),
            }
            for r in rows
        ]
        if ids is not None:
            return {"sessions": sessions, "tasks": tasks}
        return {
            "sweptAt": self.swept_at,
            "unattributed": self.unattributed,
            "versionMismatch": self._notices.get("versionMismatch"),
            "updateNotice": self._notices.get("updateNotice"),
            "hiddenTempCwd": hidden,
            "hooks": self.hook_status(),
            "tasks": tasks,
            "sessions": sessions,
            "updating": self.drain.active,
            # Every agent with a row in the list, drawn or not: the page reads their catalogs.
            "agents": agents,
        }

    async def _subagents_for(self, rows: list[Any], listed: list[Any] | None) -> dict[str, Any]:
        """Asked for by a view that draws subagents (`subagents: true`, #225). `turnStartedAt`
        lets it keep ended ones until the session's next turn. `listed` is every row the
        view could draw; a row outside its window keeps its ended list."""
        asked = await asyncio.to_thread(self._asked_subagents, rows)
        lists = await asyncio.to_thread(self.subagent_lists.read, asked)
        if listed is not None:
            self.subagent_lists.forget({r.session_id for r in listed})
        return {"lists": lists, "turns": self._turn_starts()}

    def _asked_subagents(self, rows: list[Any]) -> list[Asked]:
        asked = []
        for r in rows:
            read = self._adapter_of(r.agent_type).subagents
            if read and not r.archived_at:
                alive = self._liveness(r)[0] == "alive"
                asked.append(
                    Asked(r.session_id, read, self._read_path(r), r.agent_session_id, alive)
                )
        return asked

    def _running_background_subagents(self, rows: list[Any]) -> dict[str, frozenset[str]]:
        """The Job glow reads them (#936). Only the subagent's own files record its end, so a
        live row is read again while the last list saw one run."""
        watched = [
            a
            for a in self._asked_subagents(rows)
            if a.alive and running_background(self.subagent_lists.last(a.session_id))
        ]
        return {
            sid: running_background(found)
            for sid, found in self.subagent_lists.read(watched).items()
        }

    def _forget_plans(self, rows: list[Any]) -> None:
        listed = {r.session_id for r in rows}
        self._plans_seen = {sid: v for sid, v in self._plans_seen.items() if sid in listed}

    def _forget_branches(self, rows: list[Any]) -> None:
        with self._branches_lock:
            self._branches_seen = _only_listed(self._branches_seen, rows)

    def _branches(self, rows: list[Any]) -> dict[str, str | None]:
        """Each row's git branch, read again only when its transcript changed. Callers read
        different rows, so this adds to the cache; a full session.list prunes it."""
        out: dict[str, str | None] = {}
        seen: dict[str, tuple[_StatKey, str | None]] = {}
        for r in rows:
            read = self._adapter_of(r.agent_type).branch
            key = _stat_key(self._read_path(r), r.last_activity_at)
            if not read or key is None or r.archived_at:
                continue
            kept = self._branches_seen.get(r.session_id)
            if kept and kept[0] == key:
                branch = kept[1]
            else:
                try:
                    branch = read(self._read_path(r), r.agent_session_id)
                except Exception:
                    log.exception("branch of %s", r.session_id)
                    branch = None
            seen[r.session_id] = (key, branch)
            out[r.session_id] = branch
        with self._branches_lock:
            self._branches_seen.update(seen)
        return out

    def _fidelity(self, rows: list[Any]) -> dict[str, str | None]:
        """Each row's fidelity: `reduced` when its agent reads a lossy copy of it (#807)."""
        out: dict[str, str | None] = {}
        for r in rows:
            read = self._adapter_of(r.agent_type).fidelity
            if not read or r.archived_at:
                continue
            try:
                out[r.session_id] = read(self._read_path(r), r.agent_session_id)
            except Exception:
                log.exception("fidelity of %s", r.session_id)
        return out

    async def _hint_world_changes(self, now: float) -> None:
        """Hint the drawable rows whose world values changed since the last sweep: what the
        process scan, the disk and PATH say, which no store write tells (#733). The rows are
        the widest window's (7d), with what a drawn row needs; the values stay derived at read."""
        rows = self._seen_rows()
        waiting = {a.session_id for a in self.store.pending_asks()}
        wanted = session_window.needed(rows, self._drawn(rows, "7d", waiting, now), set())
        rows = [r for r in rows if r.session_id in wanted]
        seen = await asyncio.to_thread(self._world_of, rows)
        for sid, values in seen.items():
            if self._world_seen.get(sid, values) != values:
                self.extensions.session_hint(sid)
        self._world_seen = seen

    def _world_of(self, rows: list[Any]) -> dict[str, tuple[Any, ...]]:
        on_disk: dict[str, set[str]] = {}
        branches = self._branches(rows)
        fidelities = self._fidelity(rows)
        subagents = self._running_background_subagents(rows)
        return {
            r.session_id: (
                self._liveness(r),
                self._pid_of(r.session_id),
                self.terminal_pids.get(r.session_id),
                self._shared_writer(r.session_id),
                *self._hand_overs(r, on_disk),
                branches.get(r.session_id),
                fidelities.get(r.session_id),
                self._read_path(r),
                subagents.get(r.session_id, frozenset()),
            )
            for r in rows
        }

    def _you_wrote(self) -> dict[str, float]:
        """When the human last started a turn: the turn index, and a prompt the human sent
        through hage that runs now and is not indexed yet."""
        wrote = self.store.last_written(history.ORIGIN_WINDOW)
        for sid, live in self.live.items():
            mine = [at for turn, at in live.turns.items() if turn not in live.starters]
            if mine:
                wrote[sid] = max(wrote.get(sid) or 0, *mine)
        return wrote

    def _turn_starts(self) -> dict[str, float]:
        turns = self.store.latest_turn_starts()
        for sid, live in self.live.items():
            if live.turns:
                turns[sid] = max(turns.get(sid) or 0, *live.turns.values())
        return turns

    async def _plans_for(self, rows: list[Any]) -> dict[str, dict[str, Any] | None]:
        """Asked for by a view that shows plan progress (`plan: true`, #573). `stale`: the
        newest turn started after the plan last changed. A plan is read again only when its
        transcript changed (agy's `task.md` edit is a tool call there too)."""
        turns = self._turn_starts()
        for sid, (at, _) in self._last_turn.items():
            turns[sid] = max(turns.get(sid) or 0, at)

        plans: dict[str, dict[str, Any] | None] = {}
        unread: list[tuple[Any, Any, Any]] = []
        for r in rows:
            read = self._adapter_of(r.agent_type).plan
            if not read or r.archived_at:
                plans[r.session_id] = None
                continue
            key = _stat_key(self._read_path(r), r.last_activity_at)
            kept = self._plans_seen.get(r.session_id)
            if key is not None and kept and kept[0] == key:
                plans[r.session_id] = kept[1]
            else:
                unread.append((r, read, key))

        def read_all() -> list[tuple[str, Any, dict[str, Any] | None]]:
            out = []
            for r, read, key in unread:
                try:
                    out.append((r.session_id, key, read(self._read_path(r), r.agent_session_id)))
                except Exception:
                    log.exception("plan of %s", r.session_id)
                    # No key: a failed read is not kept, so the next poll tries again.
                    out.append((r.session_id, None, None))
            return out

        for sid, key, plan in await asyncio.to_thread(read_all) if unread else []:
            plans[sid] = plan
            if key is not None:
                self._plans_seen[sid] = (key, plan)

        def staled(sid: str, plan: dict[str, Any] | None) -> dict[str, Any] | None:
            if not plan:
                return None
            started, at = turns.get(sid), plan.get("at")
            return {**plan, "stale": bool(started and at is not None and at < started)}

        return {r.session_id: staled(r.session_id, plans[r.session_id]) for r in rows}

    async def _skills_for(
        self, rows: list[Any], listed: list[Any] | None
    ) -> dict[str, list[dict[str, Any]]]:
        """Asked for by a view that draws skill uses (`skills: true`, #447). A row that has
        ended and is not archived keeps its last result until its transcript's stamp changes.
        A live or unknown row is read on every list: its subagent can load a skill while the
        parent's transcript does not change. All rows in one thread, so the loop gets one
        callback, not one for each row (#681)."""
        asked = [r for r in rows if self._adapter_of(r.agent_type).skills and not r.archived_at]
        state = {r.session_id: self._liveness(r)[0] for r in asked}

        def read(r: Any) -> list[dict[str, Any]] | None:
            reader = self._adapter_of(r.agent_type).skills
            try:
                return reader(self._read_path(r), r.agent_session_id) or []
            except Exception:
                # One unreadable session must not take the whole fleet view down.
                log.exception("skills of %s", r.session_id)
                return None

        def one(r: Any) -> list[dict[str, Any]]:
            if r.session_id not in state:
                return []
            ended = state[r.session_id] not in ("alive", "unknown")
            key = _stat_key(self._read_path(r), r.last_activity_at) if ended else None
            with self._skills_lock:
                kept = self._skills_seen.get(r.session_id)
            if key is not None and kept and kept[0] == key:
                found = kept[1]
            else:
                found = read(r)
                if found is None:
                    return []
                with self._skills_lock:
                    if key is None:
                        self._skills_seen.pop(r.session_id, None)
                    else:
                        self._skills_seen[r.session_id] = (key, found)
            return [dict(use) for use in found]

        return await asyncio.to_thread(lambda: {r.session_id: one(r) for r in rows})

    def _forget_skills(self, rows: list[Any]) -> None:
        with self._skills_lock:
            self._skills_seen = _only_listed(self._skills_seen, rows)

    def _stored_turn_links(
        self, session_id: str, items: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]]:
        """The stored turns a session's schedule fires link to; none when it has no fire."""
        if not any(item.get("fires") for item in items or []):
            return []
        return public_turns(session_id, self.store.turns(session_id))

    async def _schedules_for(
        self, rows: list[Any], own_page: bool = False
    ) -> dict[str, list[dict[str, Any]]]:
        """Asked for by a view that draws an agent's own schedules (`schedules: true`, #716). One
        thread for all rows, as `_skills_for`. An archived session is read on its own page only:
        `own_page` is set when the list asks for that one session."""

        def one(r: Any) -> list[dict[str, Any]]:
            adapter = self._adapter_of(r.agent_type)
            read, ask = adapter.schedules, adapter.cancel_schedule_prompt
            if not read or (r.archived_at and not own_page):
                return []
            try:
                found = read(self._read_path(r), r.agent_session_id, r.cwd) or []
                return [{**item, "cancellable": bool(ask and ask(item))} for item in found]
            except Exception:
                # One unreadable session must not take the whole fleet view down.
                log.exception("schedules of %s", r.session_id)
                return []

        return await asyncio.to_thread(lambda: {r.session_id: one(r) for r in rows})

    async def _stored_turns(self, session_id: str) -> list[dict[str, Any]]:
        """The turns of a session's transcript, scanned on this read (`storedTurns`, #736)."""
        row = self.store.resolve(session_id)
        path = await asyncio.to_thread(self._read_path, row)
        if not path or row.agent_type not in self.adapters:
            return []
        live = row.session_id in self.live or self._pid_of(row.session_id) is not None
        rows = await self.turns.turns(
            row.session_id, self.adapters[row.agent_type], path, live=live
        )
        return public_turns(row.session_id, rows)

    async def _rpc_session_watch(self, params: dict[str, Any], send: Any) -> dict[str, Any]:
        """Replay from the view's cursor (`since`, a `seq`), then follow: updates arrive as
        `session.update` notifications until the session ends or the client leaves. From the
        start (`since` 0), the transcript before the journal comes first, with no `seq`. With
        `lastTurn`, the replay starts at the latest turn instead; with `fromCompaction`, at the
        latest compaction. With `fold`, the replay is folded (`journal.folded`); with `limit`, it
        holds about that many updates and the reply says `trimmed`; with `maxBytes`, it holds the
        latest updates that fit (`_within_bytes`) and the reply says `bytesCut`. With `timing`, the
        reply holds where the daemon spent its time (`_timed`). An exited session replays
        its journal and ends."""
        started, clock, phases, sent = time.time(), time.perf_counter(), {}, 0
        row = self.store.resolve(params["sessionId"])
        live = self.live.get(row.session_id)
        if live is None and row.runs_in == "pane":
            raise OperationUnavailable(f"session {row.session_id} runs in a Herdr pane: Focus it")
        if self._in_terminal(row):
            advice = await asyncio.to_thread(partial(self._hand_over_advice, row, watch=True))
            raise OperationUnavailable(
                f"session {row.session_id} runs in a terminal hage does not drive" + advice
            )
        if live is None and not self.journal.exists(row.session_id):
            raise OperationUnavailable(f"session {row.session_id} is not live")
        follow = bool(params.get("follow", True)) and live is not None
        queue = live.subscribe() if follow and live is not None else None

        try:
            since = params.get("since", 0)
            if not isinstance(since, int) or isinstance(since, bool) or since < 0:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "since must be a seq, 0 or more")
            limit = params.get("limit", 0)
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "limit must be 0 or more")
            latest = bool(params.get("lastTurn"))
            t = time.perf_counter()
            replay = await asyncio.to_thread(self.journal.replay, row.session_id, since, latest)
            t = _lap(phases, "journal", t)
            since = replay.cursor
            last = replay.entries[-1]["seq"] if replay.entries else since
            entries, cut, trimmed, bytes_cut = replay.entries, False, False, False
            max_bytes = params.get("maxBytes", 0)
            if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
                raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "maxBytes must be 0 or more")
            if params.get("replay", True):
                before = None if latest else replay.transcript_size
                compacted = bool(params.get("fromCompaction")) and since == 0 and not latest
                t = time.perf_counter()
                prefix, entries, cut = await self._transcript_before(
                    row, before, entries, from_compaction=compacted
                )
                t = _lap(phases, "transcript", t)
                replayed = await asyncio.get_running_loop().run_in_executor(
                    _REPLAY_STEPS,
                    partial(
                        _replay_frames,
                        row.session_id,
                        prefix,
                        entries,
                        live.commands if live is not None else None,
                        fold=bool(params.get("fold")),
                        limit=limit,
                        turn_identity=bool(params.get("turnIdentity")),
                        max_bytes=max_bytes,
                    ),
                )
                frames, trimmed, bytes_cut, steps = replayed
                phases.update(steps)
                sent = len(frames)
                if frames:
                    t = time.perf_counter()
                    await send(frames)
                    _lap(phases, "send", t)
            ended = live is None
            if queue is not None:
                while True:
                    update = await queue.get()
                    if update is None:
                        break
                    if update.get("seq", last + 1) <= last:
                        continue
                    last = update.get("seq", last)
                    await send(jsonrpc.notification("session.update", _without_seed(update)))
                ended = True
        finally:
            if queue is not None and live is not None:
                live.unsubscribe(queue)
        return _timed(
            {
                "sessionId": row.session_id,
                "ended": ended,
                "seq": last,
                "fromCompaction": cut,
                "trimmed": trimmed,
                **({"bytesCut": bytes_cut} if max_bytes else {}),
            },
            params,
            started,
            clock,
            phases,
            sent,
        )

    async def _transcript_before(
        self,
        row: Any,
        size: int | None,
        entries: list[dict[str, Any]],
        *,
        from_compaction: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        """The transcript up to where the journal began, read the way `session.read` reads, and
        the journal entries to replay after it. From the latest compaction, nothing older: the
        compaction itself comes first, so the view shows its summary (#267)."""
        adapter = self.adapters.get(row.agent_type)
        path = await asyncio.to_thread(self._read_path, row) if adapter is not None else None
        if (not size and not from_compaction) or adapter is None or not path:
            return [], entries, False
        size = size or 0
        key = (path, size, from_compaction)
        read = self._replay_reads.get(key)
        if read is None:
            read = self._replay_reads[key] = asyncio.ensure_future(self._replay_scan(adapter, key))
            read.add_done_callback(lambda done: self._replay_read_done(key, done))
        try:
            updates = await asyncio.shield(read)
            size, budgeted = self._replay_modes.get(key, (size, True))
        except Exception:
            log.exception("transcript replay for %s", row.session_id)
            return [], entries, False
        head: list[dict[str, Any]] = []
        cut = _latest_compaction(updates) if from_compaction else None
        updates = updates[cut or 0 :]
        limit = _replay_limit(updates, cut, size, budgeted=budgeted)
        if cut is not None:
            start = _offset(updates[0])
            if start is not None and start >= size:
                head = list(itertools.takewhile(_is_compaction, updates))
                updates, entries = [], _from_turn_at(entries, start)
        out = []
        for update in head + list(itertools.takewhile(_before(limit), updates)):
            out.append({"sessionId": row.agent_session_id, "update": update, "replay": True})
        return out, entries, cut is not None

    def _replay_read_done(self, key: tuple[str, int, bool], read: asyncio.Future) -> None:
        self._replay_reads.pop(key, None)
        if not read.cancelled():
            read.exception()

    async def _replay_scan(
        self, adapter: AgentAdapter, key: tuple[str, int, bool]
    ) -> list[dict[str, Any]]:
        """The transcript a replay needs (`_replay_tail`), read on from where the last replay
        of it stopped. A changed prefix (`reset`) reads it again from the start. From a
        compaction, the read goes in budget-sized steps to the end, so it finds a compaction
        after the first budget; else it stops where the replay does. A first read from a
        compaction starts where the adapter finds the latest one from the end (#653)."""
        path, size, from_compaction = key
        loop = asyncio.get_running_loop()
        size, budgeted = await loop.run_in_executor(None, _replay_size, adapter, path, size)
        self._replay_modes[key] = (size, budgeted)
        while len(self._replay_modes) > REPLAY_SCANS:
            self._replay_modes.popitem(last=False)
        stop = None if from_compaction else min(size, TRANSCRIPT_REPLAY_BUDGET)
        cursor, updates = self._replay_scans.pop(key, (None, []))
        if cursor is None and from_compaction and adapter.latest_compaction is not None:
            cursor = await loop.run_in_executor(None, _compaction_cursor, adapter, path)
        while True:
            result = await loop.run_in_executor(
                None, adapter.read_session, path, cursor, TRANSCRIPT_REPLAY_BUDGET
            )
            kept = [] if result.reset else updates
            updates = _replay_tail(
                _with_news(kept, result.updates), size, from_compaction, budgeted=budgeted
            )
            cursor = result.cursor
            if not result.truncated or (stop is not None and cursor.offset >= stop):
                break
        self._replay_scans[key] = (cursor, updates)
        while len(self._replay_scans) > REPLAY_SCANS:
            self._replay_scans.popitem(last=False)
        return updates

    def _not_resumable(
        self,
        row: Any,
        *,
        terminal: bool = True,
        pane: bool = False,
        on_disk: dict[str, set[str]] | None = None,
    ) -> tuple[str, str] | None:
        """Why the session cannot be resumed, and what the refusal adds; `None` when it can.
        Derived, never stored: a stored answer would rot the moment an adapter or a binding
        changed under it. The one source of `resumable`, its reason and the refusals.

        A session live in a terminal is not: a resume would be a second writer. `on_disk`
        is one call's index of `conversation_ids` for each agent, filled as rows need it.
        `pane`: a Herdr pane's own agent will take the conversation, so the adapter's refusal of
        hage's own resume (`refuse_resume`) does not apply.
        """
        cannot = ". It cannot be resumed."
        adapter = self.adapters.get(row.agent_type)
        if adapter is None:
            return f"is {row.agent_type}, which no adapter here runs", cannot
        if terminal and self._terminal_stops(row):
            return IN_TERMINAL
        if not adapter.static_capabilities.resume:
            return f"is {row.agent_type}, which hage cannot resume", cannot
        if row.agent_session_id is None:
            return "never bound an agent session", cannot
        if not pane and (why := _resume_refused(adapter, row)):
            return why, cannot
        if not row.cwd:
            return "has no directory on record", cannot
        if not self.is_directory(row.cwd):
            return f"has a missing directory: {row.cwd}", cannot
        failure = self._probe_failure(row.agent_type, adapter)
        if failure is not None:
            return f"cannot start {row.agent_type}: {failure.reason}", cannot
        if not _has_conversation(adapter, row, on_disk):
            return (
                f"has nothing to resume: {row.agent_type} saved no conversation",
                "; no saved conversation is available, or its files are missing."
                " Restore keeps the session record; Resume needs the agent's conversation.",
            )
        return None

    def _probe_failure(self, agent_type: str, adapter: Any) -> OperationUnavailable | None:
        # A list asks once per row; a PATH lookup per row was most of its cost.
        now = time.monotonic()
        kept = self._probed.get(agent_type)
        if kept is not None and now - kept[0] < PROBE_TTL:
            return kept[1]
        try:
            adapter.probe()
            failure = None
        except OperationUnavailable as exc:
            failure = exc
        self._probed[agent_type] = (now, failure)
        return failure

    def _gate(self, agent_type: str, mode: str | None, origin: str = "created") -> dict[str, Any]:
        """What the agent's gate covers, asked of the adapter and only reported.

        The app must never imply a gate it does not have: `omp` in a gating mode stops
        only its `bash`, `delete` and `move` tools, while `eval` and its subagents start
        processes with no ask, and a human reading `default` would otherwise assume the
        coverage `claude` gives.
        """
        if origin == "foreign":
            # Not a permissive gate — no gate at all is in play, because the app is not
            # the client. Reporting `none` here would read as "wide open by choice".
            return {
                "coverage": "unobserved",
                "note": None,
                "standingGrant": "agent-defined",
            }
        adapter = self.adapters.get(agent_type)
        if adapter is None:
            return {"coverage": "unknown", "note": None, "standingGrant": "agent-defined"}
        gate = adapter.gate(mode)
        return {
            "coverage": gate.coverage,
            "note": gate.note,
            "standingGrant": gate.standing_grant,
        }

    def _attention(self, row: Any, waiting: set[str] | None = None) -> str:
        """The human's relationship to the session, derived at read time. An agent can
        be working *and* blocked on you, so this is not a liveness value."""
        if (
            row.session_id in waiting
            if waiting is not None
            else self.store.pending_asks(row.session_id)
        ):
            return "blocked-on-you"
        if self.extensions.unseen(row.session_id):
            return "unseen-result"
        return "none"

    def _liveness(self, row: Any) -> tuple[str, str | None]:
        """What the process is doing, derived at read time from the last sweep.

        `unknown` is a first-class answer and the default for anything foreign. Silence
        is never read as a crash: an agent can be alive and quiet for days, and the only
        exits this app calls facts are the ones it watched.
        """
        live = self.live.get(row.session_id)
        if live is not None and live.agent is not None:
            return "alive", None
        if live is not None:
            # A resume lists the session before its agent is ready, and a view cannot attach yet.
            return "unknown", "hage is resuming it"
        pid = self._pid_of(row.session_id)
        if pid is not None:
            return "alive", f"process {pid} is running"
        if (
            row.runs_in == "pane"
            and row.exited_at is None
            and not (row.agent_session_id and row.transcript_path)
        ):
            return "unknown", PANE_STARTING
        if _own_terminal(row) and row.exited_at is None:
            return "unknown", row.liveness_reason or "nobody watched this session end"
        return row.liveness, row.liveness_reason

    async def _require_capability(self, row: Any, name: str) -> AgentAdapter:
        """A session live in a terminal is read-only, whatever its origin: its terminal
        is the one writer. Any other session hage drives or may resume."""
        adapter = self._adapter_for(row.agent_type)
        if self._in_terminal(row):
            try:
                adapter.session_capabilities("foreign").require(name)
            except UnsupportedOperation:
                advice = await asyncio.to_thread(self._hand_over_advice, row)
                raise UnsupportedOperation(
                    f"{name}: session {row.session_id} is running in a terminal" + advice
                ) from None
        adapter.session_capabilities("created").require(name)
        if not self._drives(row) and (why := _resume_refused(adapter, row)):
            raise OperationUnavailable(f"session {row.session_id} {why}")
        return adapter

    def _drives(self, row: Any) -> bool:
        return row.session_id in self.live

    def _process_started(self, session_id: str) -> float | None:
        """When the agent's current process started (#798): a driven session says it, else the
        sweep saw the process."""
        live = self.live.get(session_id)
        if live:
            return live.agent.process_started_at if live.agent is not None else None
        pid = self._pid_of(session_id)
        return self.pid_starts.get(pid) if pid is not None else None

    def _hand_overs(
        self, row: Any, on_disk: dict[str, set[str]]
    ) -> tuple[tuple[str, str] | None, bool, bool, tuple[str, str] | None]:
        """`_not_resumable`, `_takes_over`, `_forks` and `free` (the first with no terminal
        check), from one full check: a row in a terminal stops the first, and any other row
        answers all alike."""
        free = self._not_resumable(row, terminal=False, on_disk=on_disk)
        why = IN_TERMINAL if self._terminal_stops(row) else free
        return why, self._takes_over(row, free), self._forks(row, free), free

    def _takes_over(self, row: Any, free: tuple[str, str] | None) -> bool:
        """Live in a terminal whose process hage sees, and resumable but for that (`free`, the
        `_not_resumable` answer with no terminal check): Take over passes its checks. A pane
        whose agent hage has not seen run yet is refused."""
        return not self._drives(row) and self._pid_of(row.session_id) is not None and free is None

    def _forks(self, row: Any, free: tuple[str, str] | None) -> bool:
        """Fork into hage passes the checks a row can make: the agent forks, and hage could
        resume the session but for a terminal (`free`). OpenCode refuses a fork of a session
        outside hage's store, as it refuses a resume."""
        adapter = self.adapters.get(row.agent_type)
        return adapter is not None and adapter.static_capabilities.fork and free is None

    def _hand_over_advice(self, row: Any, *, watch: bool = False) -> str:
        """What a write to a session live in a terminal is told to do instead. A watch is not
        helped by a Fork, which makes a new session."""
        free = self._not_resumable(row, terminal=False)
        hand_overs = [("Take over", self._takes_over)]
        if not watch:
            hand_overs.append(("Fork into hage", self._forks))
        offers = [said for said, passes in hand_overs if passes(row, free)]
        return f": {' or '.join(offers)}" if offers else ": use its terminal"

    def _terminal_stops(self, row: Any) -> bool:
        """A terminal stops the resume of a row whose agent has an adapter: an unknown agent
        gives its own reason first."""
        return row.agent_type in self.adapters and self._in_terminal(row)

    def _in_terminal(self, row: Any) -> bool:
        """Another process is, or may be, the writer now. A pane is, until hage sees its
        process end: just after a spawn the pane's process may not exist yet."""
        if self._drives(row):
            return False
        if self._pid_of(row.session_id) is not None:
            return True
        return row.runs_in == "pane" and row.exited_at is None

    def _gate_seat(self, row: Any) -> str:
        return "created" if self._drives(row) else _seat(row)

    def _why_off(self, agent_type: str) -> str:
        status = self.agents_off[agent_type]
        return {"off": "off", "failed": "not loaded (its extension failed)"}.get(
            status, "not loaded (its extension was skipped)"
        )

    def _adapter_of(self, agent_type: str | None) -> AgentAdapter:
        """The agent's adapter, or one with every default: an agent that is off or gone."""
        return self.adapters.get(agent_type or "") or NO_ADAPTER

    def _adapter_for(self, agent_type: str) -> AgentAdapter:
        adapter = self.adapters.get(agent_type)
        if adapter is None:
            raise UnsupportedOperation(f"no adapter for agent {agent_type!r}")
        return adapter

    def _require_live(self, params: dict[str, Any]) -> LiveSession:
        row = self.store.resolve(params["sessionId"])
        live = self.live.get(row.session_id)
        if live is None or live.agent is None:
            raise OperationUnavailable(
                f"session {row.session_id} is not live in this daemon (liveness={row.liveness})"
            )
        return live


async def run(paths: Paths | None = None, on_locked: Callable[[], Any] | None = None) -> None:
    daemon = Daemon.create(paths)
    try:
        await daemon.serve(on_locked)
    finally:
        # Without the lock, the store belongs to the running daemon: a shutdown here
        # would end its open asks.
        if daemon.holds_lock:
            await daemon.shutdown()
