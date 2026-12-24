"""The message feed: a session's transcript, as typed messages, in batches to extractors.

A message comes from the transcript only, for every session hage holds. One record gives one
or more: `text`, `tool` or `result`. The feed reads normalized updates and has no code for
any one agent.
"""

from __future__ import annotations

import asyncio
import bisect
import concurrent.futures
import contextlib
import functools
import inspect
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from .adapters.base import Cursor
from .extension_api import Batch, Finds, local_path
from .store import SessionRow, Store

log = logging.getLogger(__name__)

# Apart from the event pool: a slow extractor must not hold back event handlers. Plain
# handlers get all but one; that one is kept for reading transcripts.
FEED_THREADS = 4
BATCH_TIMEOUT = 120.0
# A failed batch is tried again after each delay; when the last try fails, it is a gap.
RETRY_DELAYS = (30.0, 120.0, 180.0)
BATCH_BUDGET = 1024 * 1024
# How far into a transcript to look for its first timestamp: when the session started.
START_BUDGET = 64 * 1024

# An extractor's health since the last load, before anything went wrong.
NO_TROUBLE: dict[str, Any] = {"failures": 0, "timeouts": 0, "last": None, "lastAt": None}

_TEXT_ROLES = {"user_message_chunk": "user", "agent_message_chunk": "agent"}


class FeedCore(Protocol):
    """What the daemon gives the feed. Called on the event loop."""

    store: Store

    def session(self, session_id: str) -> SessionRow | None: ...

    async def transcript(self, session_id: str) -> tuple[Any, str] | None: ...

    async def turn_starts(self, session_id: str) -> list[int]: ...

    def live(self) -> set[str]: ...


class _Late(Exception):
    pass


class _Busy(Exception):
    """Not called: its threads are held by batches past their timeout."""


@dataclass
class _Pair:
    """One (extractor, session): one task at a time, so its batches go in order."""

    dirty: bool = False
    rewind: bool = False
    task: asyncio.Task[None] | None = None
    looked_new: int = 0


class MessageFeed:
    def __init__(self, host: Any, core: FeedCore) -> None:
        self.host = host
        self.core = core
        self._pool = ThreadPoolExecutor(FEED_THREADS, thread_name_prefix="hage-feed")
        self._pairs: dict[tuple[str, str], _Pair] = {}
        self.counts: dict[str, dict[str, Any]] = {}
        # Python cannot stop a thread: a plain handler past its timeout keeps its thread
        # until it returns. Each extractor has at most one such call.
        self._slots = max(1, FEED_THREADS - 1)
        self._in_use = 0
        self._stuck: dict[str, concurrent.futures.Future[Any]] = {}
        self._waiting: list[asyncio.Future[None]] = []
        self._closed = False

    def extractors(self) -> dict[str, Callable[..., Any]]:
        return {
            f"{x.manifest.id}.{key}": fn
            for x in self.host.current.loaded.values()
            for key, fn in x.extractors.items()
        }

    def loaded(self) -> None:
        """After each load: an extractor that is new is switched on now; one that is gone is
        switched off. The live sessions are read at once, so a new one starts at their end."""
        if self.host.loop is None:
            return
        store = self.core.store
        current, known = self.extractors(), store.feed_extractors()
        for gone in set(known) - set(current):
            store.switch_extractor(gone, None)
        now = time.time()
        for new in set(current) - set(known):
            store.switch_extractor(new, now)
        self.counts = {}
        for sid in self.core.live():
            self.poke(sid)

    def health(self, extractor: str) -> dict[str, Any]:
        return {
            **self.counts.get(extractor, NO_TROUBLE),
            "gaps": len(self.core.store.gaps(extractor=extractor)),
            "stuck": extractor in self._stuck,
        }

    # -- when ----------------------------------------------------------------------

    def tick(self, live: set[str]) -> None:
        """At each sweep: the open turns of live sessions."""
        for sid in live:
            self.poke(sid)

    def poke(
        self, session_id: str, extractors: list[str] | None = None, *, rewind: bool = False
    ) -> None:
        loop = self.host.loop
        if loop is None or self._closed:
            return
        if not self.host.in_loop_thread():
            loop.call_soon_threadsafe(
                functools.partial(self.poke, session_id, extractors, rewind=rewind)
            )
            return
        for e in extractors if extractors is not None else self.extractors():
            pair = self._pairs.setdefault((e, session_id), _Pair())
            pair.dirty = True
            pair.rewind = pair.rewind or rewind
            if pair.task is None or pair.task.done():
                pair.task = loop.create_task(self._run(e, session_id, pair))

    def look_back(self, session_id: str, extractor: str | None = None) -> list[str]:
        """Read one session again from its start, for one extractor or all; its gaps are
        tried again. KeyError for an extractor that is not loaded."""
        names = sorted(self.extractors())
        if extractor is not None:
            if extractor not in names:
                raise KeyError(extractor)
            names = [extractor]
        self.poke(session_id, names, rewind=True)
        return names

    def forget(self, session_id: str) -> None:
        for key in [k for k in self._pairs if k[1] == session_id]:
            task = self._pairs.pop(key).task
            if task is not None:
                task.cancel()

    async def drain(self) -> None:
        """Wait until no batch is due."""
        while True:
            tasks = [p.task for p in self._pairs.values() if p.task and not p.task.done()]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        self._closed = True
        tasks = [p.task for p in self._pairs.values() if p.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._pairs.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- one pair --------------------------------------------------------------------

    async def _run(self, extractor: str, session_id: str, pair: _Pair) -> None:
        try:
            while pair.dirty:
                pair.dirty = False
                look_back = False
                while True:
                    fn = self.extractors().get(extractor)
                    row = self.core.session(session_id)
                    where = await self.core.transcript(session_id) if row and fn else None
                    if where is None:
                        return
                    adapter, path = where
                    if pair.rewind:
                        pair.rewind, look_back, pair.looked_new = False, True, 0
                        self.core.store.clear_gaps(extractor, session_id)
                        cursor: dict[str, Any] | None = {}
                    else:
                        cursor = self.core.store.feed_cursor(extractor, session_id)
                    if cursor is None:
                        cursor = await self._first(extractor, row, adapter, path)
                        self.core.store.set_feed_cursor(extractor, session_id, cursor)
                    read = await self._off_loop(
                        adapter.read_session,
                        path,
                        Cursor(**cursor) if cursor else None,
                        BATCH_BUDGET,
                    )
                    if read.updates:
                        turns = await self.core.turn_starts(session_id)
                        messages = messages_of(read.updates, turns=turns, cwd=row.cwd)
                        if messages:
                            pair.looked_new += await self._deliver(
                                extractor, fn, session_id, messages, look_back
                            )
                    if self.core.session(session_id) is None:
                        return
                    if pair.rewind:
                        continue
                    self.core.store.set_feed_cursor(extractor, session_id, asdict(read.cursor))
                    if not read.truncated:
                        break
                if look_back:
                    self.host.notify(
                        "messages.lookedBack",
                        {"sessionId": session_id, "extractor": extractor, "new": pair.looked_new},
                    )
        except asyncio.CancelledError:
            raise
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001 - one session's trouble stays in it
            log.exception("message feed: %s for %s", extractor, session_id)
            self._count(extractor, "failures", f"the feed: {type(exc).__name__}: {exc}")

    async def _first(
        self, extractor: str, row: SessionRow, adapter: Any, path: str
    ) -> dict[str, Any]:
        """Real time: a session that started while the extractor was on comes from its first
        message; one that started before comes from its end."""
        on_at = self.core.store.feed_extractors().get(extractor, 0.0)
        head = await self._off_loop(adapter.read_session, path, None, START_BUDGET)
        started = next(
            (
                u["_meta"]["timestamp"]
                for u in head.updates
                if (u.get("_meta") or {}).get("timestamp") is not None
            ),
            row.created_at,
        )
        if started >= on_at:
            return {}
        end = await self._off_loop(adapter.read_tail, path, 1)
        return asdict(end.cursor)

    async def _deliver(
        self,
        extractor: str,
        fn: Callable[..., Any],
        session_id: str,
        messages: list[dict[str, Any]],
        look_back: bool,
    ) -> int:
        """The batch to its extractor, tried again on failure; how many new artifacts it wrote."""
        error = ""
        for attempt in range(len(RETRY_DELAYS) + 1):
            if attempt:
                await asyncio.sleep(RETRY_DELAYS[attempt - 1])
                if self.extractors().get(extractor) is not fn:
                    return 0
            finds = Finds(extractor)
            try:
                await self._call(extractor, fn, Batch(session_id, messages, look_back), finds)
            except asyncio.CancelledError:
                raise
            except _Late:
                error = f"the batch did not end in {BATCH_TIMEOUT:g} s"
                self._count(extractor, "timeouts", error)
                continue
            except _Busy as exc:
                error = str(exc)
                self._count(extractor, "timeouts", error)
                continue
            except Exception as exc:  # noqa: BLE001 - counted, tried again, then a gap
                error = f"{type(exc).__name__}: {exc}"
                log.warning("extractor %s failed on %s: %s", extractor, session_id, error)
                self._count(extractor, "failures", error)
                continue
            return self._write(extractor, session_id, _timed(finds.found, messages), look_back)
        self.core.store.add_gap(
            extractor,
            session_id,
            turn_from=_where(messages[0]),
            turn_to=_where(messages[-1]),
            error=error,
            at=time.time(),
        )
        return 0

    def _write(
        self, extractor: str, session_id: str, found: list[dict[str, Any]], look_back: bool
    ) -> int:
        if not found or self.core.session(session_id) is None:
            return 0
        new = self.core.store.put_artifacts(
            extractor, session_id, found, time.time(), look_back=look_back
        )
        self.host.notify(
            "artifacts.changed", {"sessionId": session_id, "extractor": extractor, "new": new}
        )
        return new

    async def _call(
        self, extractor: str, fn: Callable[..., Any], batch: Batch, finds: Finds
    ) -> None:
        plain = not inspect.iscoroutinefunction(fn)
        if plain:
            await self._take(extractor)
        running: concurrent.futures.Future[Any] | None = None
        try:
            async with asyncio.timeout(BATCH_TIMEOUT) as limit:
                if not plain:
                    await fn(batch, finds)
                else:
                    running = self._pool.submit(fn, batch, finds)
                    made = await asyncio.shield(asyncio.wrap_future(running))
                    if inspect.isawaitable(made):
                        await made
        except TimeoutError:
            if limit.expired():
                raise _Late() from None
            raise
        finally:
            if plain:
                self._give_back(extractor, running)

    async def _take(self, extractor: str) -> None:
        """A thread for one plain handler call. A call that is past its timeout and still
        runs holds its thread: its extractor gets no other, and when such calls hold all
        threads, no extractor gets one. Both are told as timeouts, and tried again later."""
        while True:
            if extractor in self._stuck:
                raise _Busy(
                    f"a batch of {extractor} still runs past its {BATCH_TIMEOUT:g} s timeout"
                )
            if len(self._stuck) >= self._slots:
                raise _Busy("the feed's threads are held by batches past their timeout")
            if self._in_use < self._slots:
                self._in_use += 1
                return
            wait = asyncio.get_running_loop().create_future()
            self._waiting.append(wait)
            await wait

    def _give_back(self, extractor: str, running: concurrent.futures.Future[Any] | None) -> None:
        if running is not None and not running.done() and not running.cancel():
            self._stuck[extractor] = running
            loop = asyncio.get_running_loop()

            def ended(_: Any) -> None:
                with contextlib.suppress(RuntimeError):  # the loop closed first
                    loop.call_soon_threadsafe(self._unstick, extractor, running)

            running.add_done_callback(ended)
        else:
            self._in_use -= 1
        self._wake()

    def _unstick(self, extractor: str, running: concurrent.futures.Future[Any]) -> None:
        if self._stuck.get(extractor) is running:
            del self._stuck[extractor]
            self._in_use -= 1
            self._wake()

    def _wake(self) -> None:
        waiting, self._waiting = self._waiting, []
        for wait in waiting:
            if not wait.done():
                wait.set_result(None)

    def _off_loop(self, fn: Callable[..., Any], *args: Any) -> asyncio.Future[Any]:
        return asyncio.wrap_future(self._pool.submit(fn, *args))

    def _count(self, extractor: str, kind: str, error: str) -> None:
        c = self.counts.setdefault(extractor, dict(NO_TROUBLE))
        c[kind] += 1
        c["last"], c["lastAt"] = error, time.time()


def messages_of(
    updates: list[dict[str, Any]], *, turns: list[int], cwd: str
) -> list[dict[str, Any]]:
    """The messages of complete records. `turns`: the start offsets of the session's turns,
    in order; `cwd`: the session's, for a record that names none."""
    out: list[dict[str, Any]] = []
    text: dict[str, Any] | None = None
    for u in updates:
        kind = u.get("sessionUpdate")
        meta = u.get("_meta") or {}
        offset = meta.get("offset")
        base = {
            "cwd": meta.get("cwd") or cwd,
            "ref": {"turn": _turn(turns, offset), "offset": offset},
            "at": meta.get("timestamp"),
        }
        role = _TEXT_ROLES.get(kind)
        if role is not None:
            said = (u.get("content") or {}).get("text") or ""
            if (
                text is not None
                and text["role"] == role
                and text["ref"]["offset"] == offset
                and said
            ):
                text["text"] += "\n" + said
                continue
            if not said.strip():
                continue
            text = {
                "type": "text",
                "role": role,
                "text": said,
                "said": u.get("provenance") if role == "user" else None,
                **base,
            }
            out.append(text)
            continue
        text = None
        if kind == "tool_call":
            write = u.get("effect") == "write"
            paths = [local_path(p, base["cwd"]) for p in u.get("paths") or []] if write else []
            out.append(
                {
                    "type": "tool",
                    "toolCallId": u.get("toolCallId"),
                    "name": u.get("title"),
                    "input": u.get("rawInput"),
                    "effect": u.get("effect") or "other",
                    "write": u.get("write") if write else None,
                    "paths": paths,
                    **base,
                }
            )
        elif kind == "tool_call_update" and u.get("status") in ("completed", "failed"):
            out.append(
                {
                    "type": "result",
                    "toolCallId": u.get("toolCallId"),
                    "text": u.get("rawOutput") or "",
                    "failed": u.get("status") == "failed",
                    "truncated": bool(u.get("rawOutputTruncated")),
                    **base,
                }
            )
    return out


def _timed(found: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each find with the time of the message its `ref` names; else of the batch's last
    message with a time; else none, and the store uses the write time."""
    times = {m["ref"]["offset"]: m["at"] for m in messages if m["at"] is not None}
    last = next((m["at"] for m in reversed(messages) if m["at"] is not None), None)
    out = []
    for f in found:
        ref = f.get("ref")
        offset = ref.get("offset") if isinstance(ref, dict) else None
        out.append({**f, "at": times.get(offset, last)})
    return out


def _where(message: dict[str, Any]) -> int:
    """A gap's bound: the start of the message's turn; before the first turn, the record's."""
    ref = message["ref"]
    return ref["turn"] if ref["turn"] is not None else ref["offset"] or 0


def _turn(turns: list[int], offset: int | None) -> int | None:
    if offset is None:
        return None
    i = bisect.bisect_right(turns, offset)
    return turns[i - 1] if i else None
