"""A daemon ends on its own once its socket file or its home is gone (#734)."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, stop_leaked_daemon

from hage.daemon import Daemon
from hage.paths import Paths
from hage.store import Store

TICK = 0.05
# A sweep runs each tick, but one sweep can take longer than a tick on a slow CI runner.
END_WAIT = 5.0


def _mode(path: Path) -> int | None:
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        return None


@contextlib.asynccontextmanager
async def serving(paths: Paths, adapter: FakeAdapter):
    """A daemon's serve() task, as `running_daemon` runs it, but its end is observable."""
    d = Daemon(
        paths,
        Store.open(paths.db, migrate=False),
        {"fake": adapter},
        scan=lambda: [],
        inference=None,
        is_directory=lambda _: True,
    )
    task = asyncio.create_task(d.serve())
    try:
        # serve() makes the socket 0600 after the bind and yields next only once it serves.
        for _ in range(1000):
            if _mode(paths.socket) == 0o600:
                break
            await asyncio.sleep(0.01)
        yield task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.wait({task}, timeout=5)
        d.store.close()


async def test_a_daemon_ends_at_its_next_sweep_after_its_socket_file_is_removed(
    paths: Paths, adapter: FakeAdapter, monkeypatch
):
    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", TICK)
    async with serving(paths, adapter) as task:
        paths.socket.unlink()
        async with asyncio.timeout(END_WAIT):
            await task
        assert task.exception() is None


async def test_a_daemon_ends_at_its_next_sweep_after_its_home_is_removed(
    paths: Paths, adapter: FakeAdapter, monkeypatch
):
    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", TICK)
    async with serving(paths, adapter) as task:
        shutil.rmtree(paths.home)
        async with asyncio.timeout(END_WAIT):
            await task
        assert task.exception() is None


async def test_a_daemon_ends_when_its_socket_path_names_another_device(
    paths: Paths, adapter: FakeAdapter, monkeypatch
):
    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", TICK)
    real_stat = Path.stat
    other_device = False

    def stat(self, **kwargs):
        st = real_stat(self, **kwargs)
        if other_device and self == paths.socket:
            fields = tuple(st)
            return os.stat_result((fields[0], fields[1], fields[2] + 1, *fields[3:10]))
        return st

    monkeypatch.setattr(Path, "stat", stat)
    async with serving(paths, adapter) as task:
        await asyncio.sleep(TICK)
        other_device = True
        async with asyncio.timeout(END_WAIT):
            await task
        assert task.exception() is None


def test_a_daemon_left_on_a_test_home_is_found_by_its_lock_and_stopped(paths, tmp_path):
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "HAGE_HOME": str(paths.home),
        "HAGE_CODEX": "/nonexistent/agent",
    }
    daemon = subprocess.Popen(
        [sys.executable, "-m", "hage", "daemon"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    try:
        deadline = time.monotonic() + 15
        while not paths.socket.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert paths.lock.read_text().strip() == str(daemon.pid)
        assert stop_leaked_daemon(paths.home) == daemon.pid
        daemon.wait(timeout=15)
        assert stop_leaked_daemon(paths.home) is None
    finally:
        if daemon.poll() is None:
            daemon.kill()
            daemon.wait()


def test_a_lock_held_with_no_pid_fails_the_test_home_check(paths):
    with paths.lock.open("a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="names no pid"):
            stop_leaked_daemon(paths.home)


def test_a_lock_held_by_a_process_that_does_not_stop_fails_the_test_home_check(paths):
    other = subprocess.Popen(["sleep", "2"])
    try:
        paths.lock.write_text(str(other.pid))
        with paths.lock.open("a+") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(RuntimeError, match=f"pid {other.pid} still holds the lock"):
                stop_leaked_daemon(paths.home)
    finally:
        other.wait()
