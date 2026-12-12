"""Reading agent transcripts: a checked cursor, and the update vocabulary every agent's
normalizer writes. Each agent's own normalizer is in its own module.

Every agent here writes newline-delimited JSON and appends as it works, so one reader
serves all of them; what differs is only how a record becomes an ACP `session/update`.

Two things this file exists to get right:

- **A cursor is only valid over the prefix it read.** Transcripts are not purely
  append-only — `omp` rewrites a fixed 256-byte title slot at line 1, files rotate, and
  compaction rewrites history outright. So the cursor carries the inode, the size it
  saw, and a hash of the head *after* that title slot, and a read that fails the check
  starts over and says so.
- **A bounded read is never reported as a complete one.** The fleet measured ~113 MB,
  `omp`'s median session 22 MB. Reads stop at a byte budget and mark themselves
  `truncated`.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any, Literal, NamedTuple

from .base import Cursor, ReadResult

# `omp` keeps a fixed-width title slot at the very start of the file and rewrites it in
# place, so a hash over byte 0 would break on every re-title. Past this, the bytes are
# immutable until the agent compacts.
TITLE_SLOT = 256
HEAD_SAMPLE = 4096
DEFAULT_BUDGET = 2 * 1024 * 1024
LAST_WROTE_WINDOW = 256 * 1024
LAST_WROTE_STEP = 16 * 1024
# Who wrote a `user_message_chunk`, and why a `turn_end` was emitted (#93). The last two
# reasons are set by the turn scan, never by a normalizer.
PROVENANCE = (
    "human",
    "steering",
    "skill",
    "scheduled",
    "follow-up",
    "subagent",
    "compaction",
    "injected",
    "unknown",
)
TURN_END_REASONS = (
    "completed",
    "interrupted",
    "error",
    "inferred",
    "not closed",
    "session stopped",
)
# What a tool call does, for the message feed: each normalizer maps its own tool names.
EFFECTS = ("write", "read", "run", "fetch", "search", "other")
# A write made the `whole` file, or changed a `part` of it.
WRITES = ("whole", "part")
RAW_OUTPUT_LIMIT = 64 * 1024


class Effect(NamedTuple):
    """A tool's effect; for a write, the input keys that name what it wrote."""

    effect: str
    keys: tuple[str, ...] = ()
    write: str | None = None
    # More paths, from the input as a whole.
    more: Callable[[dict[str, Any]], list[str]] | None = None


def whole(key: str) -> Effect:
    return Effect("write", (key,), "whole")


def part(key: str, more: Callable[[dict[str, Any]], list[str]] | None = None) -> Effect:
    return Effect("write", (key,), "part", more)


READ, RUN, FETCH, SEARCH, OTHER = (
    Effect("read"),
    Effect("run"),
    Effect("fetch"),
    Effect("search"),
    Effect("other"),
)


def head_window(offset: int) -> int:
    """Where the integrity sample ends, for a cursor at `offset`.

    Bounded by the cursor itself, not only by a fixed size: on a session smaller than
    the sample the window would otherwise grow with every append, and every append would
    look like a rewrite. Both sides of the comparison derive the window the same way, so
    it stays stable as the file grows.
    """
    return min(TITLE_SLOT + HEAD_SAMPLE, max(offset, TITLE_SLOT))


def head_hash(path: str, upto: int) -> str:
    with open(path, "rb") as fh:
        fh.seek(TITLE_SLOT)
        return _digest(fh.read(max(0, upto - TITLE_SLOT)))


def _digest(head: bytes) -> str:
    return hashlib.sha256(head).hexdigest()[:32]


def _ends_line(path: str, offset: int) -> bool:
    """Whether a record ends right before `offset`, as it did where a read stopped. A record
    rewritten shorter in place, past the head sample, moves the cursor into another record."""
    with open(path, "rb") as fh:
        fh.seek(offset - 1)
        return fh.read(1) == b"\n"


def head_records(path: str, limit: int = 8) -> Iterator[dict[str, Any]]:
    """The first few records. Identity lives here; activity lives in the tail."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for _ in range(limit):
            line = fh.readline()
            if not line:
                return
            try:
                yield json.loads(line)
            except ValueError:
                continue


def read_delta(
    path: str,
    cursor: Cursor | None,
    normalize: Any,
    budget: int | None = None,
    *,
    activity: bool = True,
    strict_budget: bool = False,
) -> ReadResult:
    """Read normalized records, optionally without activity work or budget overshoot.

    A strict read leaves an over-budget record unread rather than parsing part of it.
    Normal conversation reads retain their whole-record, soft-budget behavior.
    """
    budget = budget or DEFAULT_BUDGET
    read_at = _now()
    st = os.stat(path)
    reset = False
    offset = cursor.offset if cursor else 0
    if cursor and cursor.offset:
        # Any of these means the bytes before the cursor are not the bytes it read.
        same_prefix = cursor.head_hash == head_hash(path, head_window(cursor.offset))
        if (
            cursor.inode != st.st_ino
            or st.st_size < cursor.size
            or not same_prefix
            or not _ends_line(path, cursor.offset)
        ):
            reset, offset = True, 0

    updates: list[dict[str, Any]] = []
    stream = open(path, "rb") if strict_budget else open(path, encoding="utf-8", errors="replace")
    with stream as fh:
        fh.seek(offset)
        consumed = 0
        truncated = False
        while True:
            if strict_budget and consumed >= budget:
                truncated = offset < st.st_size
                break
            start = offset
            raw = fh.readline(budget - consumed) if strict_budget else fh.readline()
            line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
            if not line:
                break
            if not line.endswith("\n"):
                # A partial final line is the agent mid-write. Leave it for next time
                # rather than parsing half a record.
                if strict_budget and consumed + len(raw) >= budget:
                    truncated = True
                break
            consumed += len(raw) if isinstance(raw, bytes) else len(line.encode("utf-8"))
            offset = fh.tell()
            try:
                record = json.loads(line)
            except ValueError:
                continue
            updates.extend(_stamped(record, normalize(record), start))
            if consumed >= budget:
                truncated = True
                break

    return ReadResult(
        updates=updates,
        cursor=Cursor(
            offset=offset,
            inode=st.st_ino,
            size=st.st_size,
            head_hash=head_hash(path, head_window(offset)),
        ),
        read_at=read_at,
        activity_at=last_wrote(path, normalize) if activity else st.st_mtime,
        reset=reset,
        truncated=truncated,
    )


def read_records(path: str, normalize: Any, upto: int | None = None) -> list[dict[str, Any]]:
    """The whole file, or its records before byte `upto`, record by record. `said` comes
    from the normalizer, so a reader of the agent's own format and the updates agree on who
    wrote a message."""
    out: list[dict[str, Any]] = []
    with open(path, "rb") as fh:
        at = 0
        for raw in fh:
            at += len(raw)
            if upto is not None and at > upto:
                break
            line = raw.decode("utf-8", errors="replace")
            if not line.endswith("\n"):
                break
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            try:
                updates = normalize(record)
            except AttributeError, TypeError:
                updates = []
            said = next(
                (
                    u.get("provenance")
                    for u in updates
                    if u.get("sessionUpdate") == "user_message_chunk"
                ),
                None,
            )
            out.append({"record": record, "said": said})
    return out


def read_tail(
    path: str, normalize: Any, budget: int | None = None, *, activity: bool = True
) -> ReadResult:
    """The last `budget` bytes, for the agent's last words.

    Never moves a cursor, so it is always a peek. `truncated` means the read did not
    start at byte 0.
    """
    budget = budget or DEFAULT_BUDGET
    read_at = _now()
    st = os.stat(path)
    start = max(0, st.st_size - budget)
    # One byte early, so a seek that lands on a record boundary keeps that record:
    # the first piece is then empty rather than the record itself.
    origin = max(0, start - 1)
    with open(path, "rb") as fh:
        fh.seek(origin)
        chunk = fh.read(st.st_size - origin)
    lines = chunk.split(b"\n")
    # The last element is either empty or a half-written record.
    end = st.st_size - len(lines.pop())
    at = origin
    if start:
        at += len(lines.pop(0)) + 1

    updates: list[dict[str, Any]] = []
    for line in lines:
        line_at, at = at, at + len(line) + 1
        try:
            record = json.loads(line)
        except ValueError:
            continue
        updates.extend(_stamped(record, normalize(record), line_at))

    return ReadResult(
        updates=updates,
        cursor=Cursor(
            offset=end,
            inode=st.st_ino,
            size=st.st_size,
            head_hash=head_hash(path, head_window(end)),
        ),
        read_at=read_at,
        activity_at=last_wrote(path, normalize) if activity else st.st_mtime,
        truncated=start > 0,
    )


CompactionKind = Literal["summary", "stub", "mixed", "empty", "none"]
_NEWLINE = (b"\n",)
_MARKER_CHUNK = 1024 * 1024
_LINE_CHUNK = 64 * 1024


def latest_compaction(path: str, markers: tuple[bytes, ...], normalize: Any) -> Cursor | None:
    """A cursor where a forward read finds the latest compaction (`summarized`, with the
    compaction records just before it), searched from the end of the file for the agent's
    record `markers`. Each found line is normalized: a marker in a tool result does not count.
    A line with a compaction and other updates is no place to start: the search goes on
    before it. None: no compaction, or the file got shorter during the search."""
    if not markers:
        return None
    with open(path, "rb") as fh:
        fd = fh.fileno()
        st = os.fstat(fd)
        try:
            offset = _compaction_start(fd, st.st_size, markers, normalize)
            if offset is None:
                return None
            head = _pread(fd, max(0, head_window(offset) - TITLE_SLOT), TITLE_SLOT)
        except _Shortened:
            return None
    return Cursor(offset=offset, inode=st.st_ino, size=offset, head_hash=_digest(head))


def _compaction_start(fd: int, size: int, markers: tuple[bytes, ...], normalize: Any) -> int | None:
    end = _rfind(fd, _NEWLINE, 0, size, _LINE_CHUNK) + 1
    while end:
        hit = _rfind(fd, markers, 0, end, _MARKER_CHUNK)
        if hit < 0:
            return None
        start = _rfind(fd, _NEWLINE, 0, hit, _LINE_CHUNK) + 1
        stop = _find_newline(fd, hit, end)
        if _compaction_kind(_pread(fd, stop - start, start), normalize) != "summary":
            end = start
            continue
        cut = probe = start
        while probe:
            prev = _rfind(fd, _NEWLINE, 0, probe - 1, _LINE_CHUNK) + 1
            kind = _compaction_kind(_pread(fd, probe - 1 - prev, prev), normalize)
            if kind == "mixed":
                break
            if kind in ("summary", "stub"):
                cut = prev
            elif kind != "empty":
                return cut
            probe = prev
        else:
            return cut
        end = prev
    return None


class _Shortened(Exception):
    """A read found fewer bytes than the file had when the search began."""


def _pread(fd: int, size: int, at: int) -> bytes:
    data = os.pread(fd, size, at)
    if len(data) < size:
        raise _Shortened
    return data


def _rfind(fd: int, needles: tuple[bytes, ...], lo: int, hi: int, chunk: int) -> int:
    """Where the last of the `needles` that lies whole in [lo, hi) starts, or -1. Chunks
    overlap, so a needle across a chunk edge is found."""
    overlap = max(map(len, needles)) - 1
    while hi - lo > overlap:
        at = max(lo, hi - chunk)
        data = _pread(fd, hi - at, at)
        hit = max(data.rfind(needle) for needle in needles)
        if hit >= 0:
            return at + hit
        hi = at + overlap
    return -1


def _find_newline(fd: int, lo: int, hi: int) -> int:
    while lo < hi:
        data = _pread(fd, min(_LINE_CHUNK, hi - lo), lo)
        hit = data.find(b"\n")
        if hit >= 0:
            return lo + hit
        lo += len(data)
    raise _Shortened


def _compaction_kind(line: bytes, normalize: Any) -> CompactionKind:
    """`summary` or `stub`: the line is only compaction updates; `mixed`: one with others;
    `empty`: no update; `none`: no compaction."""
    try:
        record = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:
        return "empty"
    try:
        updates = normalize(record)
    except AttributeError, TypeError:
        return "mixed"
    compactions = [u for u in updates if u.get("sessionUpdate") == "compaction"]
    if not updates:
        return "empty"
    if not compactions:
        return "none"
    if len(compactions) < len(updates):
        return "mixed"
    return "summary" if any(summarized(u) for u in compactions) else "stub"


_last_wrote: dict[str, tuple[tuple[int, int, int], float]] = {}


def last_wrote(path: str, normalize: Any) -> float:
    """When the agent last said or did something: the newest conversation record's own
    timestamp, and the mtime only when the tail has none.

    The mtime is not that. `claude` appends untimestamped bookkeeping (`cost-state`,
    `last-prompt`, `atis-latch`, …) to sessions idle for days, and timestamped records
    the normalizer drops (hook attachments, `away_summary`) are not the agent working.
    """
    st = os.stat(path)
    key = (st.st_ino, st.st_size, st.st_mtime_ns)
    cached = _last_wrote.get(path)
    if cached and cached[0] == key:
        return cached[1]
    at = _newest_stamp(path, st.st_size, normalize)
    if at is None:
        at = st.st_mtime
    if len(_last_wrote) > 4096:
        _last_wrote.clear()
    _last_wrote[path] = (key, at)
    return at


def _newest_stamp(path: str, size: int, normalize: Any) -> float | None:
    for record in newest_records(path, size):
        stamped = _stamped(record, normalize(record))
        at = (stamped[0].get("_meta") or {}).get("timestamp") if stamped else None
        if at is not None:
            return at
    return None


def newest_records(path: str, size: int | None = None) -> Iterator[dict[str, Any]]:
    """The tail's records, newest first. Backward in small steps: what a reader wants is
    nearly always in the last few records."""
    if size is None:
        size = os.path.getsize(path)
    end, tail = size, b""
    with open(path, "rb") as fh:
        while end > max(0, size - LAST_WROTE_WINDOW):
            start = max(0, end - LAST_WROTE_STEP)
            fh.seek(start)
            lines = (fh.read(end - start) + tail).split(b"\n")
            # The first piece may be cut; it is completed by the next step back.
            tail = lines.pop(0) if start else b""
            for line in reversed(lines):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield record
            end = start


def _stamped(
    record: dict[str, Any], updates: list[dict[str, Any]], offset: int | None = None
) -> list[dict[str, Any]]:
    """ACP's `_meta` carries the record's ISO `timestamp` and its start byte in the file,
    which is the evidence a turn points back to."""
    meta: dict[str, Any] = {}
    stamp = record.get("timestamp")
    if isinstance(stamp, str):
        try:
            meta["timestamp"] = datetime.fromisoformat(stamp).timestamp()
        except ValueError:
            pass
    if offset is not None:
        meta["offset"] = offset
    if not meta:
        return updates
    return [{**u, "_meta": {**(u.get("_meta") or {}), **meta}} for u in updates]


def _now() -> float:
    import time

    return time.time()


def title_update(title: Any) -> list[dict[str, Any]]:
    if not isinstance(title, str) or not title.strip():
        return []
    return [{"sessionUpdate": "session_info_update", "title": title}]


def text_update(kind: str, text: str) -> dict[str, Any]:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


def said_update(text: str, provenance: str) -> dict[str, Any]:
    """A `user_message_chunk`, with who wrote it: one of `PROVENANCE`."""
    return {**text_update("user_message_chunk", text), "provenance": provenance}


def turn_end_update(reason: str, stop_reason: str | None = None) -> dict[str, Any]:
    """The agent stopped answering: one of `TURN_END_REASONS`, and the agent's own value
    when it writes one. Not an ACP kind."""
    end = {"sessionUpdate": "turn_end", "reason": reason}
    return end if stop_reason is None else {**end, "stopReason": stop_reason}


def effect_of(effects: dict[str, Effect], name: Any, args: Any) -> dict[str, Any]:
    """`effect`, one of `EFFECTS`; a write also has `write` (one of `WRITES`) and `paths`,
    as the agent named them."""
    found = effects.get(name, OTHER) if isinstance(name, str) else OTHER
    if found.effect != "write":
        return {"effect": found.effect}
    args = args if isinstance(args, dict) else {}
    paths = [args[k] for k in found.keys if isinstance(args.get(k), str) and args[k]]
    return {
        "effect": found.effect,
        "write": found.write,
        "paths": paths + (found.more(args) if found.more else []),
    }


def raw_output_of(content: Any) -> dict[str, Any]:
    """A tool result's text, cut at `RAW_OUTPUT_LIMIT` bytes."""
    if isinstance(content, list):
        content = "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    if not isinstance(content, str):
        return {}
    raw = content.encode("utf-8")
    if len(raw) <= RAW_OUTPUT_LIMIT:
        return {"rawOutput": content}
    return {
        "rawOutput": raw[:RAW_OUTPUT_LIMIT].decode("utf-8", errors="ignore"),
        "rawOutputTruncated": True,
    }


# omp's provider-side compaction keeps the real summary off disk (#148).
REMOTE_STUB = "Remote compaction"


def compaction_update(summary: Any = None) -> dict[str, Any]:
    """The agent compacted its context. Not an ACP kind: ACP has none for it. The summary is
    the model's, so it is never a `user_message_chunk`, whatever record the agent files it as."""
    if not isinstance(summary, str):
        return {"sessionUpdate": "compaction"}
    return text_update("compaction", summary)


def summarized(update: dict[str, Any]) -> bool:
    """A compaction a replay can start at: an omp stub has no summary of the turns before it."""
    text = (update.get("content") or {}).get("text")
    return update.get("sessionUpdate") == "compaction" and not (
        isinstance(text, str) and text.startswith(REMOTE_STUB)
    )


def in_flight(updates: list[dict[str, Any]]) -> list[str]:
    """Tool calls started and never resolved.

    Measured across all three agents: a call is written to disk *before* it executes,
    with gaps of 11.87 s (claude) and 10.02 s (omp) on a `sleep 10` probe. So an
    unmatched call is a live "running now" signal — and a matched one is not, which is
    the bug that once reported a finished session as stalled for five hours.
    """
    started: list[str] = []
    done: set[str] = set()
    for update in updates:
        call_id = update.get("toolCallId")
        if not call_id:
            continue
        if update.get("sessionUpdate") == "tool_call":
            started.append(call_id)
        elif update.get("status") in ("completed", "failed", "stopped"):
            done.add(call_id)
    return [c for c in started if c not in done]


def lines_backwards(path: str, chunk: int = 1 << 16) -> Iterator[bytes]:
    """A file's lines from its end: a reader of the newest record stops early."""
    try:
        file = open(path, "rb")
    except OSError:
        return
    with file:
        end = file.seek(0, os.SEEK_END)
        rest = b""
        while end > 0:
            start = max(0, end - chunk)
            file.seek(start)
            lines = (file.read(end - start) + rest).split(b"\n")
            rest = lines.pop(0) if start else b""
            yield from reversed(lines)
            end = start
