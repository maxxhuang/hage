"""Activity history: the stored turns as entries, and their inferred text (#125, shape from #91).

An entry is one turn, or a group of quiet loop turns: consecutive scheduled turns with
the same prompt and no other turn between them. A group counts as one entry, so the CLI
and the web page show the same entries for the same count.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .adapters.base import AgentAdapter, Cursor
from .inference import REQUEST_SOURCES, Inference, Measured, ModelUnavailable
from .store import Store
from .turns import READ_BUDGET, RangeGone, read_range

log = logging.getLogger(__name__)

# The first option of each is its default. `read` is the KB of a finished turn its end line
# reads: its head and its tail.
OPTIONS = {"count": (3, 1, 5, 8), "read": (48, 16, 32, 96, 192)}


def settings(stored: Any) -> dict[str, int]:
    """The stored History settings over the defaults; a value not in its options is ignored."""
    stored = stored if isinstance(stored, dict) else {}
    return {
        key: stored[key]
        if stored.get(key) in options and not isinstance(stored[key], bool)
        else options[0]
        for key, options in OPTIONS.items()
    }


def checked(changes: Any) -> dict[str, int]:
    if not isinstance(changes, dict) or not changes:
        raise ValueError(f"history takes some of {', '.join(OPTIONS)}")
    for key, value in changes.items():
        if key not in OPTIONS:
            raise ValueError(f"no history setting {key!r}; settings: {', '.join(OPTIONS)}")
        if value not in OPTIONS[key] or isinstance(value, bool):
            raise ValueError(
                f"history {key} cannot be {value!r}; choose {', '.join(map(str, OPTIONS[key]))}"
            )
    return dict(changes)


# A start with no end offset (the daemon stopped in its turn) has only its time to go by.
ORIGIN_WINDOW = 120.0


def source_of(extension: str) -> str:
    """A turn an extension started names it; a turn a session started has no extension (#806)."""
    return "extension" if extension else "session"


def with_origins(
    turns: list[dict[str, Any]], origins: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each turn an extension or a session started gets its source and its `ext`, `sender`, `hop`,
    `origin`, `rule` and `requestId`: the first turn that starts at or after the transcript's size at that
    start, and before its size at that turn's end."""
    out = [dict(t) for t in turns]
    for o in origins:
        t = next((t for t in out if t["start_offset"] >= o["transcript_offset"]), None)
        if t is None:
            continue
        end = o.get("end_offset")
        if end is not None and t["start_offset"] >= end:
            continue
        if (
            end is None
            and t["started_at"] is not None
            and abs(t["started_at"] - o["at"]) > ORIGIN_WINDOW
        ):
            continue
        t.update(
            source=source_of(o["extension"]),
            ext=o["extension"] or None,
            sender=o["sender"],
            hop=o["hop"],
            request_id=o.get("request_id"),
            origin=o.get("origin"),
            rule=o.get("rule"),
        )
    return out


def entries(
    turns: list[dict[str, Any]],
    *,
    limit: int,
    before: int | None = None,
    label: Callable[[str], str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """The newest `limit` entries older than `before`, oldest first, and how many are older."""
    grouped: list[list[dict[str, Any]]] = []
    for t in turns:
        last = grouped[-1][-1] if grouped else None
        if (
            last
            and t["source"] == "scheduled"
            and last["source"] == "scheduled"
            and t.get("prompt_key")
            and t.get("prompt_key") == last.get("prompt_key")
        ):
            grouped[-1].append(t)
        else:
            grouped.append([t])
    if before is not None:
        cut = next((i for i, g in enumerate(grouped) if g[0]["start_offset"] == before), None)
        if cut is None:
            # A refused turn's offset is negative, so it is cut by its place in the list (#890).
            cut = next(
                (
                    i
                    for i, g in enumerate(grouped)
                    if g[0]["start_offset"] >= 0 and g[0]["start_offset"] >= before
                ),
                len(grouped),
            )
        grouped = grouped[:cut]
    page = grouped[-limit:] if limit > 0 else []
    return [_entry(g, label) for g in page], len(grouped) - len(page)


def shown(turns: list[dict[str, Any]], page: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The turns whose text a page shows: each turn entry, and the latest of each group."""
    wanted = {
        e["latest"]["startOffset"] if e["kind"] == "group" else e["startOffset"] for e in page
    }
    return [t for t in turns if t["start_offset"] in wanted]


def _entry(members: list[dict[str, Any]], label: Callable[[str], str] | None) -> dict[str, Any]:
    if len(members) == 1:
        return _turn(members[0], label)
    latest = members[-1]
    return {
        "kind": "group",
        "startOffset": members[0]["start_offset"],
        "count": len(members),
        "from": members[0]["started_at"],
        "to": latest["ended_at"] or latest["started_at"],
        "members": [m["start_offset"] for m in members],
        "source": "scheduled",
        "request": latest.get("request"),
        "line": latest.get("line"),
        "latest": _turn(latest, label),
    }


def _turn(t: dict[str, Any], label: Callable[[str], str] | None = None) -> dict[str, Any]:
    entry = {
        "kind": "turn",
        "startOffset": t["start_offset"],
        "endOffset": t["end_offset"],
        "startedAt": t["started_at"],
        "endedAt": t["ended_at"],
        "endReason": t["end_reason"],
        "source": t["source"],
        "ext": t.get("ext"),
        "sender": t.get("sender"),
        "hop": t.get("hop", 0),
        "requestId": t.get("request_id"),
        "origin": t.get("origin"),
        "rule": t.get("rule"),
        "open": t["end_offset"] is None,
        "request": t.get("request"),
        "sessionAsk": t.get("session_ask"),
        "line": t.get("line"),
    }
    if label is not None and t.get("source") == "session":
        entry["senderLabel"] = label(t["sender"])
    if t.get("journal"):
        entry["journal"] = True
        entry["error"] = t.get("error")
    return entry


# Per call kind, the mean cost in USD and time in ms until calls are measured (2026-10-17).
ROUGH = {"request": (0.007, 5000.0), "line": (0.009, 5000.0)}
CALLS_KEPT = 200


def whole_session(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The closed turns of every entry that have no text yet: what a Whole-session read reads."""
    page, _ = entries(turns, limit=len(turns))
    return [t for t in shown(turns, page) if t["end_offset"] is not None and needs_text(t)]


def estimate(targets: list[dict[str, Any]], means: dict[str, Measured]) -> dict[str, Any]:
    """Counted from the stored turns only: nothing is read or called to make it.
    `costUsd` is None when a needed kind's mean cost is unknown."""
    counts = {
        "request": sum(t.get("request_key") is None for t in targets),
        "line": sum(t.get("line_key") != str(t["end_offset"]) for t in targets),
    }
    needed = {kind: (n, means.get(kind, ROUGH[kind])) for kind, n in counts.items() if n}
    costs = [n * cost if cost is not None else None for n, (cost, _) in needed.values()]
    cost = None if None in costs else round(sum(costs, 0.0), 4)
    ms = sum(n * mean_ms for n, (_, mean_ms) in needed.values())
    return {
        "calls": sum(counts.values()),
        "requests": counts["request"],
        "lines": counts["line"],
        "costUsd": cost,
        "seconds": round(ms / 1000),
        "rough": any(kind not in means for kind in needed),
    }


def needs_text(t: dict[str, Any]) -> bool:
    """No Request read yet, or a close with no end line for this end. A journal turn has no
    transcript to read (#890)."""
    if t.get("journal"):
        return False
    return t.get("request_key") is None or (
        t["end_offset"] is not None and t.get("line_key") != str(t["end_offset"])
    )


# Job tiers, most urgent first. A read is someone looking; a sweep job waits its gate.
READ, BULK, SWEEP = 0, 1, 2


@dataclass(frozen=True)
class _Job:
    session_id: str
    adapter: AgentAdapter
    path: str
    turn: dict[str, Any]
    tier: int
    snapshot: Cursor | None = None


@dataclass
class _Whole:
    total: int
    left: set[tuple[str, int]] = field(default_factory=set)
    done: int = 0
    failed: int = 0
    stopped: bool = False

    def state(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "done": self.done,
            "failed": self.failed,
            "running": bool(self.left),
            "stopped": self.stopped,
        }


class HistoryText:
    """Infers the Request and the end line of the turns that are shown (#91 answers 4, 9).

    The Request is read at a turn's open, and again at its close only if steering came
    after it. The line is read at close. Jobs the sweep queues for a live session run at
    most once per `min_interval` for that session, but are never dropped: they run late.
    Jobs from a read run at once. A Whole-session read's jobs run after those, on at most
    one worker.
    """

    def __init__(
        self,
        inference: Inference | None,
        store: Store,
        *,
        read_bytes: Callable[[], int],
        min_interval: float = 60.0,
        workers: int = 2,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.inference = inference
        self.store = store
        self.read_bytes = read_bytes
        self.min_interval = min_interval
        self.clock = clock
        self._workers = workers
        self._queue: dict[tuple[str, int], _Job] = {}
        self._running: set[tuple[str, int]] = set()
        self._running_bulk: set[tuple[str, int]] = set()
        self._called: dict[str, float] = {}
        self._failed: dict[tuple[str, int], float] = {}
        self._whole: dict[str, _Whole] = {}
        self._wake: asyncio.Event | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._pool: ThreadPoolExecutor | None = None

    def queue(
        self,
        session_id: str,
        adapter: AgentAdapter,
        path: str,
        turns: list[dict[str, Any]],
        *,
        gated: bool,
        snapshot: Cursor | None = None,
    ) -> None:
        if self.inference is None:
            return
        now = self.clock()
        for t in turns:
            key = (session_id, t["start_offset"])
            if not needs_text(t) or key in self._running:
                continue
            if now - self._failed.get(key, -self.min_interval) < self.min_interval:
                continue
            self._put(_Job(session_id, adapter, path, t, SWEEP if gated else READ, snapshot))
        self._wake_up()

    def read_whole(
        self,
        session_id: str,
        adapter: AgentAdapter,
        path: str,
        turns: list[dict[str, Any]],
        snapshot: Cursor | None = None,
    ) -> dict[str, Any]:
        """Starts a Whole-session read of `turns`, or joins the one running."""
        whole = self._whole.get(session_id)
        if whole and whole.left and not whole.stopped:
            return whole.state()
        whole = self._whole[session_id] = _Whole(total=len(turns))
        for t in turns:
            key = (session_id, t["start_offset"])
            whole.left.add(key)
            # Asked for in person: a recent failure does not hold it back.
            self._failed.pop(key, None)
            if key not in self._running:
                self._put(_Job(session_id, adapter, path, t, BULK, snapshot))
        self._wake_up()
        return whole.state()

    def whole_state(self, session_id: str) -> dict[str, Any] | None:
        whole = self._whole.get(session_id)
        return whole.state() if whole else None

    def stop_whole(self, session_id: str) -> dict[str, Any] | None:
        """Drops the queued bulk jobs; the running calls finish and keep their text."""
        whole = self._whole.get(session_id)
        if whole is None or not whole.left:
            return whole.state() if whole else None
        for key in list(whole.left):
            job = self._queue.get(key)
            if job and job.tier == BULK:
                del self._queue[key]
            if key not in self._running and key not in self._queue:
                whole.left.discard(key)
        whole.stopped = True
        return whole.state()

    def _put(self, job: _Job) -> None:
        key = (job.session_id, job.turn["start_offset"])
        was = self._queue.get(key)
        self._queue[key] = job if was is None or job.tier < was.tier else was

    def _wake_up(self) -> None:
        if self._queue:
            self._start()
            assert self._wake is not None
            self._wake.set()

    async def drain(self) -> None:
        while self._queue or self._running:
            await asyncio.sleep(0.01)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def forget(self, session_id: str) -> None:
        for key in [k for k in self._queue if k[0] == session_id]:
            del self._queue[key]
        self._called.pop(session_id, None)
        self._whole.pop(session_id, None)

    def _start(self) -> None:
        if self._tasks:
            return
        self._wake = asyncio.Event()
        self._pool = ThreadPoolExecutor(self._workers, thread_name_prefix="history")
        self._tasks = [asyncio.create_task(self._work()) for _ in range(self._workers)]

    def _ready_at(self, job: _Job) -> float:
        if job.tier != SWEEP:
            return 0.0
        return self._called.get(job.session_id, -self.min_interval) + self.min_interval

    def _next(self) -> tuple[tuple[str, int] | None, float | None]:
        """The job to run now, by tier; else how long until one is due."""
        now = self.clock()
        busy = {k[0] for k in self._running}
        bulk_busy = bool(self._running_bulk)
        due: list[tuple[float, int, tuple[str, int]]] = []
        for key, job in self._queue.items():
            if job.tier == SWEEP and job.session_id in busy:
                continue
            if job.tier == BULK and bulk_busy:
                continue
            due.append((self._ready_at(job), job.tier, key))
        if not due:
            return None, None
        at, _, key = min(due)
        return (key, None) if at <= now else (None, at - now)

    async def _work(self) -> None:
        assert self._wake is not None
        loop = asyncio.get_running_loop()
        while True:
            key, wait = self._next()
            if key is None:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), wait)
                continue
            job = self._queue.pop(key)
            self._running.add(key)
            if job.tier == BULK:
                self._running_bulk.add(key)
            try:
                asked_before = self.store.session_ask_before(
                    job.session_id, job.turn["start_offset"]
                )
                handoff = (
                    None
                    if asked_before
                    else self.store.handoff_before(job.session_id, job.turn["start_offset"])
                )
                text, calls = await loop.run_in_executor(
                    self._pool, self._infer, job, asked_before, handoff
                )
                if text:
                    self.store.put_turn_text(
                        job.session_id, job.turn["start_offset"], job.turn["end_offset"], text
                    )
                for kind, (cost, ms) in calls:
                    self.store.add_history_call(kind, cost, ms, self.clock(), keep=CALLS_KEPT)
            except ModelUnavailable as exc:
                self._fail(key)
                log.warning("turn text for %s: model unavailable: %s", key, exc)
            except FileNotFoundError, RangeGone:
                self._fail(key)
            except Exception:
                # One unreadable turn must not stop the others.
                self._fail(key)
                log.exception("turn text for %s", key)
            finally:
                self._running.discard(key)
                self._running_bulk.discard(key)
                whole = self._whole.get(job.session_id)
                if whole and key in whole.left and key not in self._queue:
                    whole.left.discard(key)
                    whole.done += 1
                # A gated job of this session may wait on this one.
                self._wake.set()

    def _fail(self, key: tuple[str, int]) -> None:
        self._failed[key] = self.clock()
        whole = self._whole.get(key[0])
        if whole and key in whole.left:
            whole.failed += 1

    def _infer(
        self, job: _Job, asked_before: str | None, handoff: str | None
    ) -> tuple[dict[str, Any], list[tuple[str, Measured]]]:
        """On a worker thread. Returns only the fields it inferred, and the measured calls.
        `asked_before` is the Session ask of the nearest earlier turn with one; `handoff` is
        the session's first pointer to a handoff, read while no ask is set."""
        assert self.inference is not None
        t = job.turn
        updates, _ = read_range(
            job.adapter,
            job.path,
            t.get("inode"),
            t["start_offset"],
            t["end_offset"],
            READ_BUDGET,
            job.snapshot,
        )
        asked = [
            u
            for u in updates
            if u.get("sessionUpdate") == "user_message_chunk"
            and u.get("provenance", "human") in REQUEST_SOURCES
        ]
        request_key = str(asked[-1]["_meta"]["offset"]) if asked else "none"
        out: dict[str, Any] = {}
        calls: list[tuple[str, Measured]] = []

        def measure(kind: str) -> None:
            measured = self.inference.measured()
            if measured:
                calls.append((kind, measured))

        if t.get("request_key") != request_key:
            self._called[job.session_id] = self.clock()
            out["request"], out["session_ask"], out["request_control"] = (
                self.inference.request_and_ask(updates, asked_before, handoff)
            )
            out["request_key"] = request_key
            measure("request")
        if t["end_offset"] is not None and t.get("line_key") != str(t["end_offset"]):
            self._called[job.session_id] = self.clock()
            out["line"] = self.inference.turn_line(updates, self.read_bytes())
            out["line_key"] = str(t["end_offset"])
            measure("line")
        if out:
            out["ran_at"] = self.clock()
        return out, calls
