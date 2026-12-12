"""The spare Toad and the refill of the kept views. A spare is a Toad with no session, waiting for a
cold open to bind it. The sessions opened last are started again after a restart. Nothing here
starts or resumes an agent."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import websockets

from ..jsonfile import read_object, write_atomic
from ..toad import proxy_command
from .views import NoToad, Served, View, free_port, toad_env

log = logging.getLogger(__name__)

# A refill waits this long between its views while a click is being opened.
REFILL_PAUSE = 0.05

# The spare is a Toad with no session: its env is set at start, and a bind replaces these (#745).
SPARE_ENV = "HAGE_TOAD_SPARE"
SPARE_SESSION = "_spare"
PER_SESSION_ENV = ("XDG_DATA_HOME", "TOAD_LOG", "HAGE_TOAD_DRAFT")

# The session row a refill may start: one hage drives now, else None.
Driven = Callable[[str], Awaitable[dict[str, Any] | None]]


def refill_room(kept: int, keep: int, used_kib: int, limit_kib: int) -> bool:
    """Whether a refill may start one more view: a free kept slot, and the owned Toad memory
    under the limit."""
    return kept < keep and used_kib < limit_kib


def read_opened(path: Path) -> list[str]:
    sessions = read_object(path).get("sessions")
    return [s for s in sessions if isinstance(s, str)] if isinstance(sessions, list) else []


def write_opened(path: Path, sessions: list[str]) -> None:
    write_atomic(path, {"sessions": sessions})


class SpareRefill:
    """The spare and the refill, methods of `Conversations`."""

    @property
    def refill_done(self) -> bool:
        return self._refill_task is not None and self._refill_task.done()

    async def _remember(self, sid: str) -> None:
        """The sessions a person opened last, most recent first, up to the views kept: they are
        refilled after a restart (#744)."""
        keep, _ = await self._keep()
        async with self._opened_lock:
            self._opened = [sid, *(s for s in await self._opened_list() if s != sid)][:keep]
            with contextlib.suppress(OSError):
                await asyncio.to_thread(write_opened, self.paths.opened_views, self._opened)

    async def _opened_sessions(self) -> list[str]:
        async with self._opened_lock:
            return list(await self._opened_list())

    async def _opened_list(self) -> list[str]:
        """The sessions opened last, read from the file once (the caller holds the lock)."""
        if self._opened is None:
            self._opened = await asyncio.to_thread(read_opened, self.paths.opened_views)
        return self._opened

    def refill_once(self, size: tuple[int, int], driven: Driven) -> None:
        """The first report of a start refills the free kept slots with the sessions opened last,
        once. `size`: the tab's screen (columns, rows)."""
        if self._refill_task is None:
            self._refill_task = asyncio.ensure_future(self._refill(size, driven))

    async def _refill(self, size: tuple[int, int], driven: Driven) -> None:
        """Starts a view for each session opened last, most recent first, while a kept slot is
        free and the owned Toad memory is under the limit. A started view has no browser yet: it
        is the first to end. A refill starts none while a click's Toad is opening or not ready yet.
        Nothing here starts or resumes an agent: `driven` decides."""
        for sid in await self._opened_sessions():
            await self._clicks_done()
            row = await driven(sid)
            if row is None:
                continue
            await self._clicks_done()
            keep, _ = await self._keep()
            usage, _ = await self._owned()
            used = sum(u.total for u in usage.values() if u.views)
            if not refill_room(self._kept(), keep, used, await self.memory_limit() * 1024):
                return
            if not self._has_views_or_start(sid):
                await self._refill_one(row, size, keep)

    async def _clicks_done(self) -> None:
        while True:
            now = self.clock()
            self._loading = {v: until for v, until in self._loading.items() if until > now}
            if not self._opening and not self._loading:
                return
            await asyncio.sleep(REFILL_PAUSE)

    def _kept(self) -> int:
        """The views kept by a tab or hidden: the spare is not one of them (#744)."""
        return sum(1 for v in self.views.values() if not v.spare)

    def _has_views_or_start(self, sid: str) -> bool:
        return (
            sid in self._starting
            or sid in self.by_session
            or any(v.served.session_id == sid for v in self.views.values())
        )

    async def _refill_one(self, row: dict[str, Any], size: tuple[int, int], keep: int) -> None:
        sid = row["sessionId"]
        start = self._starting[sid] = asyncio.create_task(self._start(row, False))
        start.add_done_callback(lambda _: self._starting.pop(sid, None))
        try:
            served = await asyncio.shield(start)
        except (NoToad, OSError, websockets.WebSocketException, ValueError) as exc:
            log.info("the refill of %s did not start: %s", sid, exc)
            return
        now = self.clock()
        view = View(secrets.token_urlsafe(24), served, created=now, used=now, refilled=True)
        try:
            await self._connect(
                view, f"ws://127.0.0.1:{served.port}/ws?width={size[0]}&height={size[1]}"
            )
        except (OSError, websockets.WebSocketException, ValueError) as exc:
            log.info("the refill of %s did not connect: %s", sid, exc)
            return
        # A click may have taken this server while the app started: its view stays, this one ends.
        if served.views or self._kept() >= keep:
            await self._close_upstream(view)
            return
        self._register(view)

    async def _bind_spare(self, row: dict[str, Any], trace_open: str | None) -> tuple[View, bool]:
        """The spare becomes the session's Toad: its env and cwd are written for the app to take,
        and the view is the session's from now on."""
        view, self.spare = self.spare, None
        assert view is not None
        sid = row["sessionId"]
        served = view.served
        served.session_id = sid
        served.from_spare = True
        self.by_session[sid] = served
        await self._rename_record(served.process.pid, sid)
        view.spare = False
        view.created = view.used = self.clock()
        try:
            await asyncio.to_thread(self._write_bind, served, row, trace_open)
        except BaseException:
            # With no bind file the app builds no screen: a later open would reattach a dead view.
            await self._end(view)
            raise
        await self._enforce(protect=view)
        self._refill_spare()
        return view, False

    def _write_bind(self, served: Served, row: dict[str, Any], trace_open: str | None) -> None:
        env = toad_env(self.paths, row["sessionId"])
        bind = {
            "sessionId": row["sessionId"],
            "cwd": row["cwd"],
            "env": {key: env[key] for key in PER_SESSION_ENV},
            "openId": trace_open,
        }
        assert served.bind is not None
        write_atomic(served.bind, bind)

    def _refill_spare(self) -> None:
        """The next spare starts off the request that used the last one."""
        launching = self._spare_launch is not None and not self._spare_launch.done()
        if self.spare is None and self._spare_task is None and not launching and self.spare_on:
            self._spare_task = asyncio.create_task(self.start_spare())
            self._spare_task.add_done_callback(self._spare_done)

    def _spare_done(self, _: asyncio.Task[None]) -> None:
        self._spare_task = None

    def warm(self) -> None:
        """Starts the spare when hage web starts, so the first cold open can take it."""
        self._refill_spare()

    async def start_spare(self) -> None:
        """Starts a Toad with no session, its app connected and waiting for a bind (#745). It runs
        no agent until a bind, so it never resumes a session before one is asked for."""
        toad = self.toad() if self.spare_on and self.spare is None else None
        if not toad:
            return
        # Shielded: a stop during the launch waits for it, and then ends the spare it made.
        self._spare_launch = asyncio.ensure_future(self._launch_spare(toad))
        await asyncio.shield(self._spare_launch)

    async def _launch_spare(self, toad: list[str]) -> None:
        port = free_port()
        bind = self.paths.home / "toad" / "spares" / f"{secrets.token_hex(8)}.json"
        await asyncio.to_thread(bind.parent.mkdir, parents=True, exist_ok=True)
        argv = [
            *toad,
            "acp",
            proxy_command(self.paths, None),
            str(self.paths.home),
            "--serve",
            "-H",
            "127.0.0.1",
            "-p",
            str(port),
        ]
        env = {**toad_env(self.paths, SPARE_SESSION, self.trace), SPARE_ENV: str(bind)}
        process = await self._spawn(argv, str(self.paths.home), env, SPARE_SESSION)
        served = Served(SPARE_SESSION, port, process, spawned_at=time.time(), bind=bind)
        view: View | None = None
        try:
            await self._ready(served)
            served.listened_at = time.time()
            view = View(secrets.token_urlsafe(24), served, created=self.clock(), used=float("-inf"))
            view.spare = True
            view.started = True
            served.views.add(view)
            self.views[view.key] = view
            self._busy.discard(process.pid)
            view.upstream = await websockets.connect(f"ws://127.0.0.1:{port}/ws", max_size=None)
            view.pump = asyncio.create_task(self._pump_down(view))
        except BaseException:
            if view is not None:
                self.views.pop(view.key, None)
            await self._kill(served)
            raise
        self.spare = view
