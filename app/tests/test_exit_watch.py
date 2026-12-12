"""The exit watch (#190): an agent's exit is seen at the exit, not at the next poll (#157)."""

from __future__ import annotations

import asyncio
import os
import signal
import sys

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
