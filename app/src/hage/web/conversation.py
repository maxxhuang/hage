"""The Conversation tab: Toad, served by textual-serve, behind hage web.

One Toad server per session, on a random loopback port that only the bridge talks to. textual-serve
runs one Toad, and so one `hage acp-proxy`, per WebSocket. hage web keeps that WebSocket open when
the browser leaves: the Toad is a view, parked until a browser takes it again or hage web ends it.
The browser reaches a view under `/conversation/<key>/`, where the key is handed out only to a
holder of hage's token. A server stops when it has no view for `IDLE` seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
from typing import Any

import websockets

from ..open_trace import OpenTrace
from ..open_trace import from_env as trace_from_env
from ..paths import Paths
from ..toad import PACKAGE as TOAD_PACKAGE
from ..toad import argv as toad_argv
from ..toad import proxy_command
from .retention import (
    PRESSURE_SETTLE,
    PROBE_EVERY,
    REPORT_STALE,
    Live,
    Retention,
    _mb,
    physical_ram_bytes,
    pressure,
    process_table,
)
from .servers import (
    Entry,
    end,
    read_records,
    started_at,
    toad_children,
    web_alive,
    write_records,
)
from .spare import SPARE_SESSION, SpareRefill
from .views import (
    Launch,
    NoToad,
    Report,
    Round,
    Served,
    ToadServer,
    View,
    free_port,
    launch,
    toad_env,
)

log = logging.getLogger(__name__)

IDLE = 30.0
READY_WAIT = 60.0

# How many ended views are remembered until a tab that kept them reports them.
ENDED_KEPT = 256

# The modes textual's web driver sets once, at start: a reattached view's xterm.js has none.
MODES = b"\x1b[?1049h\x1b[?1000h\x1b[?1003h\x1b[?1015h\x1b[?1006h\x1b[?25l\x1b[?2004h"

# textual ignores a size it already has, so a redraw goes to a size it lacks first.
REDRAW_GAP = 0.1

HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade"}


def window_size(query: Any) -> tuple[int, int]:
    """The size the browser's socket asks for (textual-serve's defaults when it does not)."""

    def number(name: str, default: int) -> int:
        try:
            return int(query.get(name, default))
        except TypeError, ValueError:
            return default

    return number("width", 80), number("height", 24)


def is_ready(message: str) -> bool:
    """Toad's word that it takes input: the `open_url` its patch sends once (#560)."""
    return message.startswith('["open_url"') and '"#hage:ready"' in message


def app_pid_of(message: str) -> int | None:
    """The pid of the Toad app, from the `open_url` its patch sends at start (`#hage:pid?pid=N`)."""
    if '"#hage:pid?pid=' not in message:
        return None
    found = re.search(r"#hage:pid\?pid=(\d+)", message)
    return int(found[1]) if found else None


class Conversations(SpareRefill, Retention):
    def __init__(
        self,
        paths: Paths,
        *,
        launch: Launch = launch,
        toad: Callable[[], list[str] | None] = toad_argv,
        idle: float = IDLE,
        ready_wait: float = READY_WAIT,
        measure: Callable[[], Awaitable[str | None]] = process_table,
        limit_mb: int | None = None,
        ram_bytes: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        trace: OpenTrace | None = None,
    ) -> None:
        self.paths = paths
        self.launch = launch
        self.toad = toad
        self.idle = idle
        self.ready_wait = ready_wait
        self.measure = measure
        self.limit_mb = limit_mb
        self.ram_bytes = physical_ram_bytes() if ram_bytes is None else ram_bytes
        self.env_limit = os.environ.get("HAGE_CONV_PRESSURE_MB", "")
        self.spare_on = os.environ.get("HAGE_CONV_SPARE", "1") != "0"
        self.sweep_on = os.environ.get("HAGE_CONV_SWEEP", "1") != "0"
        self.clock = clock
        self.trace = trace if trace is not None else trace_from_env(paths.home / "trace")
        self.reports: dict[str, Report] = {}
        self._settled_at = 0.0
        self._round: Round | None = None
        self._round_at = 0.0
        self._round_medians: list[float] = []
        # Why each view ended, while a browser still kept it: the tab says so at its next report.
        self._gone: dict[str, str] = {}
        # Why each session's view was last recycled, for the next open record of the session (#747).
        self._causes: dict[str, dict[str, Any]] = {}
        self.by_session: dict[str, Served] = {}
        self.views: dict[str, View] = {}
        self._starting: dict[str, asyncio.Task[Served]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        # Count checks of hidden views, each waiting out a silence or an age limit.
        self._timers: set[asyncio.Task[None]] = set()
        self.log_path = paths.home / "toad" / "serve.log"
        self.records_path = paths.home / "toad" / "servers.json"
        # Pids a launch or a stop holds: a sweep judges no server in that state.
        self._busy: set[int] = set()
        # A launch and its record, and a sweep's scan of the children, never interleave.
        self._spawn_lock = asyncio.Lock()
        self._record_lock = asyncio.Lock()
        self._sweep_task: asyncio.Task[None] | None = None
        self._sweep_at = 0.0
        # Clicks in progress: a refill waits for them between its views.
        self._opening = 0
        # Each click's view that is not ready yet, until when it counts (a Toad that never says so).
        self._loading: dict[View, float] = {}
        self._opened: list[str] | None = None
        self._opened_lock = asyncio.Lock()
        self._refill_task: asyncio.Task[None] | None = None
        self.spare: View | None = None
        self._spare_task: asyncio.Task[None] | None = None
        self._spare_launch: asyncio.Task[None] | None = None
        # Servers stopped off the caller (a bound spare's end): `stop_all` waits for them.
        self._stops: set[asyncio.Task[None]] = set()

    async def open(
        self,
        row: dict[str, Any],
        *,
        full_history: bool = False,
        replaces: str | None = None,
        trace_open: str | None = None,
    ) -> tuple[View, bool]:
        """A Toad replays once, when it starts: another history needs another Toad. A parked view
        of the session is handed back as it is, with no replay. `replaces`: the view the tab is
        leaving, which is handed back even while its socket has not closed yet (#743). Returns the
        view and whether it was handed back. The session becomes the most recent opened (#744)."""
        self._opening += 1
        try:
            found = await self._open(
                row, full_history=full_history, replaces=replaces, trace_open=trace_open
            )
        finally:
            self._opening -= 1
        await self._remember(row["sessionId"])
        return found

    async def _open(
        self,
        row: dict[str, Any],
        *,
        full_history: bool = False,
        replaces: str | None = None,
        trace_open: str | None = None,
    ) -> tuple[View, bool]:
        sid = row["sessionId"]
        served = self.by_session.get(sid)
        # A bound spare starts apps with its own env only for its one view: a second tab gets a
        # server of its own (#745).
        if served is not None and served.from_spare and any(v.browser for v in served.views):
            served = None
        if (
            served is None
            and not full_history
            and self.spare is not None
            and sid not in self._starting
        ):
            return await self._bind_spare(row, trace_open)
        replaced = None
        if served and served.process.returncode is None and not served.stopping:
            # A Toad that just crashed may not have been reaped yet: its port tells first.
            if served.full_history == full_history and await answers(served.port):
                return await self._open_view(served, replaces)
            replaced = served
        start = self._starting.get(sid)
        if start is None:
            start = self._starting[sid] = asyncio.create_task(self._start(row, full_history))
            start.add_done_callback(lambda _: self._starting.pop(sid, None))
        started = await asyncio.shield(start)
        if replaced is not None:
            await self.stop(replaced)
        self._refill_spare()
        return await self._open_view(started, replaces)

    def _served(self) -> list[Served]:
        found: dict[int, Served] = {}
        for served in [*self.by_session.values(), *(v.served for v in self.views.values())]:
            found[id(served)] = served
        return list(found.values())

    async def _open_view(self, served: Served, replaces: str | None = None) -> tuple[View, bool]:
        taken = self.views.get(replaces) if replaces else None
        parked = [v for v in served.views if v.browser is None]
        if taken is not None and taken.served is served:
            view = taken
            view.used = self.clock()
            reused = True
        elif parked:
            view = max(parked, key=lambda v: v.used)
            view.used = self.clock()
            reused = True
        else:
            now = self.clock()
            view = View(secrets.token_urlsafe(24), served, created=now, used=now)
            self._register(view)
            reused = False
        await self._enforce(protect=view)
        return view, reused

    def kept_view(self, sid: str, replaces: str | None = None) -> bool:
        """Whether a view of the session is kept for it: the view a tab leaves, or a parked one."""
        taken = self.views.get(replaces) if replaces else None
        if taken is not None and taken.served.session_id == sid:
            return True
        return any(
            v.browser is None and not v.spare and v.served.session_id == sid
            for v in self.views.values()
        )

    def _register(self, view: View) -> None:
        view.served.views.add(view)
        self.views[view.key] = view
        if view.served.idle:
            view.served.idle.cancel()
            view.served.idle = None

    async def report(
        self, tab: str, shown: str | None, views: Iterable[str], leaving: bool = False
    ) -> dict[str, Any]:
        """One browser tab's views (their keys) and the one on show. Returns the views this tab
        keeps that the bridge ended, and the memory of the owned Toads. A tab that is `leaving`
        keeps none on show and ends nothing: its view on show becomes the most recently used, so
        that its page can take it back (#743)."""
        now = self.clock()
        kept = frozenset(views)
        shown_before = self._shown()
        self.reports[tab] = Report(None if leaving else shown, kept, now)
        for other in [t for t, r in self.reports.items() if now - r.at > REPORT_STALE]:
            del self.reports[other]
        for key in self._shown() - shown_before:
            if view := self.views.get(key):
                self._restart_probe(view)
        for key in kept:
            if view := self.views.get(key):
                view.seen = True
        if shown and (view := self.views.get(shown)):
            view.used = now
        enforce = bool(kept) and not leaving
        if enforce:
            await self._enforce()
        owned = await self._owned()
        # An unread process table measures nothing, so memory ends no view.
        usage, apps = owned if owned is not None else ({}, {})
        limit = await self.memory_limit()
        recycled: list[dict[str, Any]] = []
        if enforce:
            self._expire_round()
            for view, cause in self._worn(apps, self._shown()):
                await self._end(view, "recycled")
                self._settled_at = now + PRESSURE_SETTLE
                sid = view.served.session_id
                self._causes[sid] = cause
                while len(self._causes) > ENDED_KEPT:
                    del self._causes[next(iter(self._causes))]
                recycled.append({"view": view.key, "cause": cause})
            self._start_round(self._shown())
        if enforce and now >= self._settled_at:
            live = [Live(v.key, v.served.session_id, v.rank()) for v in self.views.values()]
            keep = self._shown() | {v.key for v in self.views.values() if not self._may_end(v, now)}
            ends = pressure(live, keep, usage, limit * 1024)
            for key in ends:
                if view := self.views.get(key):
                    await self._end(view, None if view.spare else "evicted-pressure")
            if ends:
                self._settled_at = now + PRESSURE_SETTLE
        if enforce and now >= self._sweep_at:
            self._sweep_at = now + PROBE_EVERY
            self._sweep_once("probe")
        evict = [{"view": key, "reason": self._gone.pop(key)} for key in kept if key in self._gone]
        owned = self._owned_pids()
        servers = [
            {"pid": e.pid, "session": e.session, "web": e.web, "owned": e.pid in owned}
            for e in (await self._read_records()).values()
        ]
        return {
            "evict": evict,
            "servers": servers,
            "recycled": recycled,
            "limitMb": limit,
            "views": {
                key: self._own(view, apps)
                for key in kept
                if (view := self.views.get(key)) and view.app_pid in apps
            },
            "usedMb": _mb(sum(u.total for u in usage.values() if u.views)),
            "usage": {
                sid: {
                    "serverMb": _mb(u.server),
                    "appsMb": _mb(u.apps),
                    "proxiesMb": _mb(u.proxies),
                    "apps": u.app_count,
                    "views": u.views,
                }
                for sid, u in usage.items()
                if sid != SPARE_SESSION
            },
        }

    async def _start(self, row: dict[str, Any], full_history: bool) -> Served:
        toad = self.toad()
        if not toad:
            raise NoToad(
                "Toad is not installed and uvx is not on PATH: install uv, or Toad"
                f" (uv tool install {TOAD_PACKAGE.replace('@', '==')})"
            )
        port = free_port()
        proxy = proxy_command(self.paths, row["sessionId"], full_history=full_history)
        argv = [*toad, "acp", proxy, row["cwd"], "--serve", "-H", "127.0.0.1", "-p", str(port)]
        spawned_at = time.time()
        process = await self._spawn(
            argv, row["cwd"], toad_env(self.paths, row["sessionId"], self.trace), row["sessionId"]
        )
        served = Served(row["sessionId"], port, process, full_history)
        served.spawned_at = spawned_at
        try:
            await self._ready(served)
            served.listened_at = time.time()
        except BaseException:
            await self._kill(served)
            raise
        self.by_session[served.session_id] = served
        self._busy.discard(process.pid)
        self._wait_for_socket(served)
        return served

    async def _ready(self, served: Served) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.ready_wait
        while loop.time() < deadline:
            if served.process.returncode is not None:
                raise NoToad(
                    f"Toad ended before it served (exit {served.process.returncode});"
                    f" see {self.log_path}"
                )
            if await answers(served.port):
                return
            await asyncio.sleep(0.2)
        raise NoToad(f"Toad did not serve within {self.ready_wait:.0f} s")

    def find(self, key: str) -> View | None:
        view = self.views.get(key)
        return view if view and not view.served.stopping else None

    async def attach(
        self, view: View, browser: Any, upstream_url: str, size: tuple[int, int]
    ) -> None:
        """Gives the view to a browser's socket. The first attach starts its Toad app. A later
        one takes a parked app back: the modes, Toad's ready word, then a redraw at the socket's
        size (#743). A socket that takes a view from another one ends that one's socket."""
        reattach = view.started
        if view.upstream is None:
            try:
                await self._connect(view, upstream_url)
            except OSError, websockets.WebSocketException, ValueError:
                await self._end(view)
                raise
        if view.ready is None:
            self._loading[view] = self.clock() + self.ready_wait
        view.seen = True
        view.refilled = False
        view.detached = None
        view.size = size
        self._restart_probe(view)
        previous, view.browser = view.browser, None
        if previous is not None:
            with contextlib.suppress(Exception):
                await previous.close()
        if reattach:
            await browser.send_bytes(MODES)
            if view.ready:
                await browser.send_text(view.ready)
        view.browser = browser
        view.used = self.clock()
        if reattach:
            self._background(self._redraw(view, *size))

    async def _connect(self, view: View, upstream_url: str) -> None:
        """Opens the view's socket to its Toad, which starts the app. Output with no browser is
        dropped (`_pump_down`). The socket sends no pings, so a pause of hage web or of the Toad,
        such as a wake from sleep, does not end the view."""
        view.upstream = await websockets.connect(upstream_url, max_size=None, ping_interval=None)
        view.started = True
        view.pump = asyncio.create_task(self._pump_down(view))

    async def _close_upstream(self, view: View) -> None:
        upstream, view.upstream = view.upstream, None
        if upstream is not None:
            with contextlib.suppress(Exception):
                await upstream.close()

    def detach(self, view: View, browser: Any) -> None:
        """The browser's socket is gone: the view parks, and its age limit starts."""
        if view.browser is not browser:
            return
        view.browser = None
        view.detached = self.clock()
        self._timer(self._age_out(view))

    def take_cause(self, sid: str) -> dict[str, Any] | None:
        """The cause of the last recycle of the session's view, given once to its next open record."""
        return self._causes.pop(sid, None)

    async def end(self, key: str) -> bool:
        """Ends the view a browser asks to end. False when there is no such view."""
        view = self.views.get(key)
        if view is None:
            return False
        await self._end(view)
        return True

    async def _pump_down(self, view: View) -> None:
        """The app's output to the attached browser. A parked view's output is dropped, so the app
        never waits on a full pipe."""
        try:
            async for message in view.upstream:
                if isinstance(message, str) and is_ready(message):
                    view.ready = message
                    self._loading.pop(view, None)
                if isinstance(message, str) and (pid := app_pid_of(message)):
                    view.app_pid = pid
                if view.probe.sent is not None:
                    self._probed(view)
                browser = view.browser
                if browser is not None:
                    with contextlib.suppress(Exception):
                        if isinstance(message, bytes):
                            await browser.send_bytes(message)
                        else:
                            await browser.send_text(message)
        except OSError, websockets.WebSocketException:
            pass
        finally:
            await self._end(view)

    async def _redraw(self, view: View, width: int, height: int) -> None:
        await self._resize(view, width, height + 1)
        await asyncio.sleep(REDRAW_GAP)
        await self._resize(view, width, height)

    def _stop_later(self, served: Served) -> None:
        task = asyncio.ensure_future(self.stop(served))
        self._stops.add(task)
        task.add_done_callback(self._stops.discard)

    def _background(self, coro: Awaitable[Any]) -> asyncio.Task[None]:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _timer(self, coro: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._timers.add(task)
        task.add_done_callback(self._timers.discard)

    async def _resize(self, view: View, width: int, height: int) -> None:
        with contextlib.suppress(Exception):
            await view.upstream.send(json.dumps(["resize", {"width": width, "height": height}]))

    async def _end(self, view: View, reason: str | None = None) -> None:
        """Ends a view: its app quits when its socket closes. A view ended by the bridge's own
        choice (`reason`) keeps its browser's socket open, so that the tab drops it at its next
        report. Otherwise (the app ended, a server stopped), the browser's socket closes too."""
        if self.views.get(view.key) is not view:
            return
        del self.views[view.key]
        self._leave_round(view)
        self._loading.pop(view, None)
        served = view.served
        served.views.discard(view)
        if view.spare:
            if self.spare is view:
                self.spare = None
        elif not served.views and not served.from_spare:
            self._wait_for_socket(served)
        if reason:
            detached = (
                "not detached"
                if view.detached is None
                else f"{self.clock() - view.detached:.0f} s ago"
            )
            log.info(
                "ending a view: session %s, reason %s, rank %s, detached %s",
                served.session_id,
                reason,
                view.rank(),
                detached,
            )
            # No tab has been told of a refilled view, so it has nothing to forget.
            if not view.refilled:
                self._gone[view.key] = reason
                while len(self._gone) > ENDED_KEPT:
                    del self._gone[next(iter(self._gone))]
        elif view.browser is not None:
            browser, view.browser = view.browser, None
            with contextlib.suppress(Exception):
                await browser.close()
        await self._close_upstream(view)
        if view.spare or (served.from_spare and not served.views):
            if self.by_session.get(served.session_id) is served:
                del self.by_session[served.session_id]
            self._stop_later(served)

    def _wait_for_socket(self, served: Served) -> None:
        if served.views or served.idle:
            return
        served.idle = asyncio.get_running_loop().call_later(self.idle, self._stop_soon, served)

    def _stop_soon(self, served: Served) -> None:
        served.idle = None
        if not served.views and not served.stopping:
            served.stopping = asyncio.create_task(self.stop(served))

    async def stop(self, served: Served) -> None:
        pid = served.process.pid
        self._busy.add(pid)
        try:
            if self.by_session.get(served.session_id) is served:
                del self.by_session[served.session_id]
            await asyncio.gather(*(self._end(v) for v in list(served.views)))
            if served.idle:
                served.idle.cancel()
                served.idle = None
            await self._kill(served)
        finally:
            self._busy.discard(pid)

    def warm(self) -> None:
        super().warm()
        self._sweep_once("start")

    def _sweep_once(self, reason: str) -> None:
        if self.sweep_on and (self._sweep_task is None or self._sweep_task.done()):
            self._sweep_task = self._background(self._sweep(reason))

    def _owned_pids(self) -> set[int]:
        return {s.process.pid for s in self._served()} | self._busy

    async def _spawn(
        self, argv: list[str], cwd: str, env: dict[str, str], session: str
    ) -> ToadServer:
        """Starts a server and records it. The lock keeps a sweep from reading the new child
        between its start and its record."""
        async with self._spawn_lock:
            process = await self.launch(argv, cwd, env, self.log_path)
            pid = process.pid
            self._busy.add(pid)
            started = (await started_at([pid])).get(pid)
            entry = Entry(pid, started, session, " ".join(argv), os.getpid())
            await self._change(lambda records: records.__setitem__(pid, entry))
        return process

    async def _rename_record(self, pid: int, session: str) -> None:
        def rename(records: dict[int, Entry]) -> None:
            if (entry := records.get(pid)) is not None:
                records[pid] = replace(entry, session=session)

        await self._change(rename)

    async def _forget(self, pid: int) -> None:
        await self._change(lambda records: records.pop(pid, None))

    async def _read_records(self) -> dict[int, Entry]:
        async with self._record_lock:
            return await asyncio.to_thread(read_records, self.records_path)

    async def _change(self, change: Callable[[dict[int, Entry]], object]) -> None:
        """Applies `change` to the record file in one step. Entries of other `hage web`s on this
        home are kept as they are."""
        async with self._record_lock:
            records = await asyncio.to_thread(read_records, self.records_path)
            change(records)
            try:
                await asyncio.to_thread(write_records, self.records_path, list(records.values()))
            except OSError as exc:
                log.warning("the Toad server record could not be written: %s", exc)

    async def _sweep(self, reason: str) -> None:
        """Ends the Toad servers no view owns: a record of this process with no view, a record of
        a `hage web` that no longer runs, and each child of this process that is a Toad server
        with no record. A server is ended only while its pid and start time still match (see
        `servers.end`)."""
        me = os.getpid()
        async with self._spawn_lock:
            owned = self._owned_pids()
            records = await self._read_records()
            table = await self.measure()
            found = {} if table is None else toad_children(table, me)
            stray = [pid for pid in found if pid not in owned and pid not in records]
            starts = await started_at(stray)
            candidates = [
                e
                for e in records.values()
                if e.pid not in owned and (e.web == me or not web_alive(e.web))
            ]
            candidates += [
                Entry(pid, starts[pid], "", found[pid], me) for pid in stray if pid in starts
            ]
        for entry in candidates:
            if await end(entry, reason):
                await self._forget(entry.pid)

    async def stop_all(self) -> None:
        if self._spare_task is not None:
            self._spare_task.cancel()
        if self._refill_task is not None:
            self._refill_task.cancel()
        for task in [*self._tasks, *self._timers]:
            task.cancel()
        # A cancelled refill, spare or click leaves its launch running: it ends with a server to stop.
        launches = (self._spare_launch, self._refill_task, *self._starting.values())
        await asyncio.gather(*(t for t in launches if t is not None), return_exceptions=True)
        spare = [self.spare] if self.spare is not None else []
        await asyncio.gather(
            *(self._end(v) for v in spare), *(self.stop(s) for s in self._served())
        )
        while self._stops:
            await asyncio.gather(*list(self._stops), return_exceptions=True)

    async def _kill(self, served: Served) -> None:
        process = served.process
        ended = False
        try:
            entry = (await self._read_records()).get(process.pid) or Entry(
                pid=process.pid,
                started=None,
                session=served.session_id,
                command="",
                web=os.getpid(),
            )
            ended = await end(entry, "stop", process)
        finally:
            self._busy.discard(process.pid)
            if ended:
                await self._forget(process.pid)


async def answers(port: int) -> bool:
    with contextlib.suppress(OSError):
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.close()
        return True
    return False


async def fetch(port: int, target: str) -> tuple[int, list[tuple[str, str]], bytes]:
    """One GET to textual-serve, read to the end: `Connection: close`."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(
            f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
        raw = await reader.read()
    finally:
        writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    if not head:
        raise OSError("Toad closed the connection with no reply")
    status_line, *lines = head.decode("latin-1").split("\r\n")
    fields = [(k.strip(), v.strip()) for k, _, v in (line.partition(":") for line in lines)]
    if any(k.lower() == "transfer-encoding" and "chunked" in v.lower() for k, v in fields):
        body = _dechunk(body)
    headers = [(k, v) for k, v in fields if k.lower() not in HOP_BY_HOP]
    return int(status_line.split()[1]), headers, body


def _dechunk(body: bytes) -> bytes:
    out = bytearray()
    while body:
        size_line, _, body = body.partition(b"\r\n")
        size = int(size_line.split(b";")[0], 16)
        if size == 0:
            break
        out += body[:size]
        body = body[size + 2 :]
    return bytes(out)


# Before textual-serve's own script, which opens the socket: it holds keys until Toad takes
# input (#560).
VIEW_SCRIPT = b'<script src="/static/toad-view.js"></script>'


def edges_style(colours: dict[str, str]) -> bytes:
    """Around Toad's grid textual-serve shows its own body colour and xterm.js its default black
    (an inline style) and, with classic scrollbars, an empty native one (no scrollback). They
    take the grid colour of the Toad theme, as hage's recent text does."""
    bg = colours["bg"]
    return (
        f"<style>body{{background:{bg} !important}}"
        f".xterm .xterm-viewport{{background-color:{bg} !important;scrollbar-width:none}}</style>"
    ).encode()


def rewrite_index(html: bytes, view: View, host: str, colours: dict[str, str]) -> bytes:
    """textual-serve writes absolute URLs to its own port; the browser must come through hage."""
    origin = f"127.0.0.1:{view.served.port}".encode()
    base = f"/conversation/{view.key}".encode()
    html = html.replace(b"ws://" + origin, f"ws://{host}".encode() + base).replace(
        b"http://" + origin, base
    )
    injected = edges_style(colours) + VIEW_SCRIPT
    at = html.find(b"<script")
    return injected + html if at < 0 else html[:at] + injected + html[at:]
