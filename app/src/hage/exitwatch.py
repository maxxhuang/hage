"""Learn of a process's exit at the exit, also for a process hage did not start (#157).

macOS: a kqueue `NOTE_EXIT` watch. Linux: a pidfd. Both see a zombie as gone, which
`kill(pid, 0)` does not. A pid that is already gone (ESRCH, ENOENT) is reported as an exit.
"""

from __future__ import annotations

import asyncio
import logging
import os
import select
from collections.abc import Callable

log = logging.getLogger(__name__)


class ExitWatch:
    """One watch per pid, on the running event loop. `on_exit` gets each pid once."""

    def __init__(self, on_exit: Callable[[int], None]) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_exit = on_exit
        # pid -> its pidfd on Linux, None under kqueue.
        self._watched: dict[int, int | None] = {}
        self._waiters: dict[int, set[asyncio.Future[bool]]] = {}
        self._kq = select.kqueue() if hasattr(select, "kqueue") else None
        if self._kq is not None:
            self._loop.add_reader(self._kq.fileno(), self._drain)

    def watch(self, pid: int) -> None:
        if pid in self._watched:
            return
        try:
            if self._kq is not None:
                self._kq.control(
                    [
                        select.kevent(
                            pid,
                            select.KQ_FILTER_PROC,
                            select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                            select.KQ_NOTE_EXIT,
                        )
                    ],
                    0,
                    0,
                )
                self._watched[pid] = None
            else:
                fd = os.pidfd_open(pid)
                self._watched[pid] = fd
                self._loop.add_reader(fd, self._exited, pid)
        except ProcessLookupError, FileNotFoundError:
            self._watched[pid] = None
            self._loop.call_soon(self._exited, pid)

    async def wait(self, pid: int, timeout: float) -> bool:
        """True when `pid` has exited within `timeout` seconds."""
        future: asyncio.Future[bool] = self._loop.create_future()
        self._waiters.setdefault(pid, set()).add(future)
        self.watch(pid)
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout)
        except TimeoutError:
            return False
        finally:
            waiters = self._waiters.get(pid)
            if waiters is not None:
                waiters.discard(future)
                if not waiters:
                    del self._waiters[pid]

    def close(self) -> None:
        if self._kq is not None:
            self._loop.remove_reader(self._kq.fileno())
            self._kq.close()
        for fd in self._watched.values():
            if fd is not None:
                self._loop.remove_reader(fd)
                os.close(fd)
        self._watched.clear()
        for waiters in self._waiters.values():
            for future in waiters:
                if not future.done():
                    future.set_result(False)
        self._waiters.clear()

    def _drain(self) -> None:
        for event in self._kq.control(None, 64, 0):
            self._exited(event.ident)

    def _exited(self, pid: int) -> None:
        if pid not in self._watched:
            return
        fd = self._watched.pop(pid)
        if fd is not None:
            self._loop.remove_reader(fd)
            os.close(fd)
        for future in self._waiters.pop(pid, ()):
            if not future.done():
                future.set_result(True)
        try:
            self._on_exit(pid)
        except Exception:  # noqa: BLE001 - one bad handler must not stop the watch
            log.exception("exit of pid %d", pid)
