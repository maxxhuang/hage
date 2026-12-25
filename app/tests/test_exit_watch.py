"""The exit watch (#190): an agent's exit is seen at the exit, not at the next poll (#157)."""

from __future__ import annotations

import asyncio
import errno
import os
import signal
import sys
from types import SimpleNamespace

import pytest

from hage import exitwatch
from hage.exitwatch import ExitWatch


async def spawn(*argv: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(*argv)


async def test_an_exit_is_seen_within_milliseconds() -> None:
    seen: list[int] = []
    watch = ExitWatch(seen.append)
    sleeper = await spawn("sleep", "30")
    try:
        watch.watch(sleeper.pid)
        sleeper.send_signal(signal.SIGTERM)
        assert await watch.wait(sleeper.pid, timeout=0.5)
        assert seen == [sleeper.pid]
    finally:
        watch.close()
        await sleeper.wait()


async def test_a_process_that_is_not_ours_is_watched() -> None:
    """The agents hage watches are a terminal's children, not hage's."""
    shell = await asyncio.create_subprocess_exec(
        "sh", "-c", "sleep 30 & echo $!; wait", stdout=asyncio.subprocess.PIPE
    )
    grandchild = int((await shell.stdout.readline()).decode())
    watch = ExitWatch(lambda pid: None)
    try:
        os.kill(grandchild, signal.SIGTERM)
        assert await watch.wait(grandchild, timeout=0.5)
    finally:
        watch.close()
        await shell.wait()


async def test_a_zombie_is_an_exit() -> None:
    """`kill(pid, 0)` calls an unreaped child alive; the watch does not."""
    seen: list[int] = []
    watch = ExitWatch(seen.append)
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    try:
        await asyncio.sleep(0.1)
        assert await watch.wait(pid, timeout=0.5)
        assert seen == [pid]
    finally:
        watch.close()
        os.waitpid(pid, 0)


async def test_a_wait_times_out_on_a_live_process() -> None:
    watch = ExitWatch(lambda pid: None)
    try:
        assert not await watch.wait(os.getpid(), timeout=0.05)
    finally:
        watch.close()


async def test_a_pid_is_reported_once_however_often_it_is_watched() -> None:
    seen: list[int] = []
    watch = ExitWatch(seen.append)
    sleeper = await spawn(sys.executable, "-c", "import time; time.sleep(30)")
    try:
        for _ in range(3):
            watch.watch(sleeper.pid)
        sleeper.kill()
        await sleeper.wait()
        await asyncio.sleep(0.05)
        assert seen == [sleeper.pid]
    finally:
        watch.close()


async def test_close_ends_every_wait() -> None:
    watch = ExitWatch(lambda pid: None)
    waiting = asyncio.create_task(watch.wait(os.getpid(), timeout=5))
    await asyncio.sleep(0.01)
    watch.close()
    assert not await asyncio.wait_for(waiting, 0.5)


@pytest.fixture
def pidfd_branch(monkeypatch):
    """Take the Linux branch: no kqueue, and a pidfd_open the test controls."""
    monkeypatch.setattr(exitwatch, "select", SimpleNamespace())

    def use(fake) -> None:
        monkeypatch.setattr(os, "pidfd_open", fake, raising=False)

    return use


@pytest.mark.parametrize("err", [errno.ESRCH, errno.ENOENT])
async def test_a_pid_the_pidfd_cannot_open_is_an_exit_on_linux(pidfd_branch, err) -> None:
    """A pid that is gone before the watch opens it is an exit, not an error (#1121)."""

    def gone(pid: int) -> int:
        raise OSError(err, os.strerror(err))

    pidfd_branch(gone)
    seen: list[int] = []
    watch = ExitWatch(seen.append)
    try:
        watch.watch(424242)
        assert await watch.wait(424242, timeout=0.5)
        assert seen == [424242]
    finally:
        watch.close()


async def test_a_pidfd_error_other_than_gone_is_raised_on_linux(pidfd_branch) -> None:
    def denied(pid: int) -> int:
        raise OSError(errno.EPERM, os.strerror(errno.EPERM))

    pidfd_branch(denied)
    watch = ExitWatch(lambda pid: None)
    try:
        with pytest.raises(PermissionError):
            watch.watch(424242)
    finally:
        watch.close()
