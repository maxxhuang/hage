"""What a stopped `cursor-agent acp` leaves behind (#878): its worker-server and what the worker
started end with it, unless another cursor-agent in the folder still uses the worker (concern 18).

A fake `index.js` (`fake_cursor_agent.py`) stands in for cursor-agent: an `acp` starts a worker,
the worker starts a child, and a second `acp` in the folder reuses the worker. The real binary is
checked in `test_real_agents.py`.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import call, running_daemon

from hage.adapters.base import OperationUnavailable
from hage.extensions.cursor import processes
from hage.extensions.cursor.adapter import CursorAdapter
from hage.paths import Paths

FAKE = Path(__file__).parent / "fake_cursor_agent.py"
INDEX = "cursor-agent/versions/9.9/index.js"
ACP_ARGV = (
    "/opt/cursor-agent/bin/cursor-agent",
    "--disable-sigusr1",
    "--use-system-ca",
    "/opt/cursor-agent/versions/2026.12.04-3564be9/index.js",
    "acp",
)
WORKER_ARGV = (
    "/opt/cursor-agent/versions/2026.12.04-3564be9/node",
    "/opt/cursor-agent/versions/2026.12.04-3564be9/index.js",
    "worker-server",
)
LSP_ARGV = ("npm", "exec", "typescript-language-server", "--stdio")


@pytest.fixture
def fake(tmp_path, monkeypatch) -> Iterator[Path]:
    """The command: a shell script that execs the fake's `index.js` under a cursor-agent path."""
    index = tmp_path / INDEX
    index.parent.mkdir(parents=True)
    shutil.copy(FAKE, index)
    command = tmp_path / "bin" / "cursor-agent"
    command.parent.mkdir()
    command.write_text(f'#!/bin/sh\nexec {sys.executable} {index} "$@"\n')
    command.chmod(0o700)
    monkeypatch.setenv("FAKE_CURSOR_PIDS", str(tmp_path / "pids"))
    yield command
    end_leftovers(tmp_path)


def end_leftovers(tmp_path: Path) -> None:
    """Ends what the fake started and a failed test left. Only a process whose command names this
    test's folder is ended, and only under the PID the fake wrote down."""
    by_pid = {proc.pid: proc for proc in processes.table()}
    for pids in started(tmp_path).values():
        for pid in pids:
            proc = by_pid.get(pid)
            if proc is not None and str(tmp_path) in " ".join(proc.argv):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


def adapter_for(command: Path, tmp_path: Path) -> CursorAdapter:
    adapter = CursorAdapter(chats="/none", projects="/none", command=str(command))
    adapter.hage_home = tmp_path / "hage"
    return adapter


def started(tmp_path: Path) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    log = tmp_path / "pids"
    for line in log.read_text().splitlines() if log.exists() else []:
        role, pid = line.split()
        found.setdefault(role, []).append(int(pid))
    return found


async def until_child(tmp_path: Path, workers: int = 1) -> dict[str, list[int]]:
    """Waits until `workers` workers have each started their child."""
    for _ in range(600):
        found = started(tmp_path)
        if len(found.get("worker", [])) >= workers and len(found.get("child", [])) >= workers:
            return found
        await asyncio.sleep(0.05)
    raise AssertionError(f"the worker never started its child: {started(tmp_path)}")


def alive(pid: int) -> bool:
    stat = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


@pytest.fixture
def folder(tmp_path) -> str:
    work = tmp_path / "work"
    work.mkdir()
    return str(work)


async def test_a_stop_ends_the_worker_and_what_the_worker_started(fake, tmp_path, folder) -> None:
    session = await adapter_for(fake, tmp_path).create_session(
        cwd=folder, mode="auto", on_update=lambda _: None
    )
    found = await until_child(tmp_path)
    await session.stop()
    assert not alive(found["acp"][0])
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])


async def test_a_worker_another_chat_in_the_folder_uses_is_left_running(
    fake, tmp_path, folder
) -> None:
    adapter = adapter_for(fake, tmp_path)
    first = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    second = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    assert "worker" in found and len(found["worker"]) == 1, "the second chat must reuse the worker"

    await first.stop()
    assert alive(found["worker"][0]), "the second chat still uses the worker"
    assert alive(found["child"][0])

    await second.stop()
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])


async def test_a_refused_session_ends_what_its_process_started(
    fake, tmp_path, folder, monkeypatch
) -> None:
    monkeypatch.setenv("FAKE_CURSOR_REFUSE", "1")
    with pytest.raises(OperationUnavailable):
        await adapter_for(fake, tmp_path).create_session(
            cwd=folder, mode="auto", on_update=lambda _: None
        )
    found = started(tmp_path)
    assert not alive(found["acp"][0])
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])


async def test_a_resumed_session_after_a_stop_ends_its_own_worker(fake, tmp_path, folder) -> None:
    adapter = adapter_for(fake, tmp_path)
    first = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    await first.stop()
    assert not alive(found["worker"][0])

    second = await adapter.resume_session(
        agent_session_id="fake-chat",
        cwd=folder,
        mode="auto",
        config=None,
        on_update=lambda _: None,
    )
    again = await until_child(tmp_path, workers=2)
    assert again["worker"][-1] != found["worker"][0]
    await second.stop()
    assert not alive(again["worker"][-1])
    assert not alive(again["child"][-1])


async def test_a_process_under_another_start_time_is_not_ended(tmp_path) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        await processes.end([replace(me, started="Mon Jan  1 00:00:00 2001")], "test")
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


@pytest.mark.parametrize(
    ("argv", "agent", "worker"),
    [
        (ACP_ARGV, True, False),
        (WORKER_ARGV, False, True),
        (LSP_ARGV, False, False),
    ],
)
def test_a_process_is_an_agent_or_a_worker_by_its_argv(argv, agent, worker) -> None:
    proc = processes.Proc(1, 0, "Sun Dec  6 20:19:00 2026", argv)
    assert proc.is_agent is agent
    assert proc.is_worker is worker


def test_descendants_come_parents_first() -> None:
    def proc(pid: int, ppid: int) -> processes.Proc:
        return processes.Proc(pid, ppid, "t", ())

    procs = [proc(2, 1), proc(3, 2), proc(4, 3), proc(5, 2), proc(9, 1)]
    assert [p.pid for p in processes.descendants(procs, 2)] == [3, 5, 4]
    assert processes.descendants(procs, 99) == []


async def until_dead(pid: int) -> None:
    for _ in range(200):
        if not alive(pid):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"process {pid} did not end")


async def test_a_sweep_ends_the_worker_of_an_acp_that_died_without_a_stop(
    fake, tmp_path, folder
) -> None:
    adapter = adapter_for(fake, tmp_path)
    session = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])
    assert alive(found["worker"][0]), "the worker outlives its acp until a sweep"

    await adapter.sweep_processes()
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])
    await session.stop()


async def test_a_later_daemon_ends_the_worker_of_an_acp_that_died_while_it_was_down(
    fake, tmp_path, folder
) -> None:
    first = adapter_for(fake, tmp_path)
    session = await first.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    await adapter_for(fake, tmp_path).sweep_processes()
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])
    await session.stop()


async def test_a_sweep_keeps_the_worker_of_a_dead_acp_while_another_chat_uses_it(
    fake, tmp_path, folder
) -> None:
    adapter = adapter_for(fake, tmp_path)
    first = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    second = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    await adapter.sweep_processes()
    assert alive(found["worker"][0]), "the second chat still uses the worker"
    assert alive(found["child"][0])

    await second.stop()
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])
    await first.stop()


def path_with_ps_that_drops_then_fails(directory: Path, missing_pid: int) -> str:
    real = shutil.which("ps")
    script = directory / "cut" / "ps"
    script.parent.mkdir()
    script.write_text(
        f"#!/bin/sh\n{real} \"$@\" | awk -v gone={missing_pid} '$1 != gone'\nexit 1\n"
    )
    script.chmod(0o755)
    return f"{script.parent}{os.pathsep}{os.environ['PATH']}"


def path_with_failing_ps(directory: Path) -> str:
    script = directory / "failing" / "ps"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\nexit 1\n")
    script.chmod(0o755)
    return f"{script.parent}{os.pathsep}{os.environ['PATH']}"


async def test_a_stop_ends_the_worker_when_the_process_read_at_the_start_failed(
    fake, tmp_path, folder, monkeypatch
) -> None:
    adapter = adapter_for(fake, tmp_path)
    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_failing_ps(tmp_path))
        session = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)

    await session.stop()
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])


async def test_a_sweep_records_the_worker_when_the_process_read_at_the_start_failed(
    fake, tmp_path, folder, monkeypatch
) -> None:
    adapter = adapter_for(fake, tmp_path)
    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_failing_ps(tmp_path))
        session = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    await adapter.sweep_processes()
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    await adapter_for(fake, tmp_path).sweep_processes()
    assert not alive(found["worker"][0]), "a later daemon knows the worker"
    assert not alive(found["child"][0])
    await session.stop()


@pytest.fixture
async def foreign_process_and_child() -> AsyncIterator[tuple[int, int]]:
    other = subprocess.Popen(["sh", "-c", "sleep 30 & wait"], start_new_session=True)
    try:
        for _ in range(100):
            children = [proc for proc in processes.table() if proc.ppid == other.pid]
            if children:
                break
            await asyncio.sleep(0.05)
        assert children
        yield other.pid, children[0].pid
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(other.pid, signal.SIGKILL)
        other.wait()


async def test_a_later_read_takes_no_root_once_the_acp_has_exited(
    tmp_path, folder, monkeypatch, foreign_process_and_child
) -> None:
    pid, child = foreign_process_and_child
    reaper = processes.Reaper(lambda: tmp_path / "processes.json")
    async with contextlib.AsyncExitStack() as stack:
        tree = processes.Tree(reaper, stack, folder)
        acp = SimpleNamespace(pid=pid, returncode=None)
        with monkeypatch.context() as broken:
            broken.setattr(processes, "table", lambda: None)
            await tree.spawned(acp)
        acp.returncode = 0
    assert alive(child)


async def test_a_sweep_takes_no_root_from_a_process_read_that_began_before_the_spawn(
    tmp_path, folder, monkeypatch, foreign_process_and_child
) -> None:
    pid, child = foreign_process_and_child
    before = processes.table()
    loop = asyncio.get_running_loop()
    reaper = processes.Reaper(lambda: tmp_path / "processes.json")
    async with contextlib.AsyncExitStack() as stack:
        tree = processes.Tree(reaper, stack, folder)
        acp = SimpleNamespace(pid=pid, returncode=None)

        def read_while_the_acp_spawns() -> list[processes.Proc]:
            with monkeypatch.context() as broken:
                broken.setattr(processes, "table", lambda: None)
                asyncio.run_coroutine_threadsafe(tree.spawned(acp), loop).result()
            return before

        with monkeypatch.context() as racing:
            racing.setattr(processes, "table", read_while_the_acp_spawns)
            await reaper.sweep()
        acp.returncode = 0
    assert alive(child), "the PID was another process's when that table was read"


async def test_a_sweep_whose_process_read_fails_keeps_the_record_of_a_running_worker(
    fake, tmp_path, folder, monkeypatch
) -> None:
    adapter = adapter_for(fake, tmp_path)
    session = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_ps_that_drops_then_fails(tmp_path, found["worker"][0]))
        await adapter.sweep_processes()
    assert alive(found["worker"][0])

    await adapter_for(fake, tmp_path).sweep_processes()
    assert not alive(found["worker"][0]), "a later daemon still knows the worker"
    assert not alive(found["child"][0])
    await session.stop()


async def test_a_worker_kept_at_the_last_check_stays_recorded_for_a_later_sweep(
    fake, tmp_path, folder, monkeypatch
) -> None:
    adapter = adapter_for(fake, tmp_path)
    session = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    async def not_free(*_) -> bool:
        return False

    with monkeypatch.context() as kept:
        kept.setattr(processes.Reaper, "_free", not_free)
        await adapter.sweep_processes()
    assert alive(found["worker"][0])

    await adapter_for(fake, tmp_path).sweep_processes()
    assert not alive(found["worker"][0]), "a later daemon still knows the worker"
    assert not alive(found["child"][0])
    await session.stop()


async def test_a_sweep_whose_process_read_fails_keeps_a_worker_another_chat_uses(
    fake, tmp_path, folder, monkeypatch
) -> None:
    adapter = adapter_for(fake, tmp_path)
    first = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    second = await adapter.create_session(cwd=folder, mode="auto", on_update=lambda _: None)
    found = await until_child(tmp_path)
    os.kill(found["acp"][0], signal.SIGKILL)
    await until_dead(found["acp"][0])

    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_ps_that_drops_then_fails(tmp_path, found["acp"][1]))
        await adapter.sweep_processes()
    assert alive(found["worker"][0]), "the second chat still uses the worker"
    assert alive(found["child"][0])

    await second.stop()
    assert not alive(found["worker"][0])
    await first.stop()


async def test_a_recorded_worker_under_another_start_time_is_not_ended(tmp_path, folder) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        reaper = processes.Reaper(lambda: tmp_path / "processes.json")
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        await reaper.record_worker(replace(me, started="Mon Jan  1 00:00:00 2001"), folder)
        await reaper.sweep()
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


def test_a_process_folder_is_its_working_folder() -> None:
    assert processes.folder_of(os.getpid()) == os.path.realpath(os.getcwd())


async def test_a_process_ended_is_logged_with_its_command_and_why(caplog) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        with caplog.at_level("INFO", logger="hage.extensions.cursor.processes"):
            await processes.end([me], "a test reason")
        assert f"ending pid {sleeper.pid} (sleep 30): a test reason" in caplog.text
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_process_is_not_signalled_once_it_is_no_longer_free() -> None:
    sleeper = subprocess.Popen(["sleep", "30"])

    async def shared() -> bool:
        return False

    try:
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        await processes.end([me], "test", still_free=shared)
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_record_that_cannot_be_written_is_logged_and_does_not_fail(tmp_path, caplog):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the record's folder should be")
    reaper = processes.Reaper(lambda: blocked / "processes.json")
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        with caplog.at_level("WARNING", logger="hage.extensions.cursor.processes"):
            await reaper.record_worker(me, str(tmp_path))
        assert any(record.levelname == "WARNING" for record in caplog.records)
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_process_whose_command_changed_is_not_signalled(monkeypatch) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        reused = replace(me, argv=("cursor-agent", "acp"))
        monkeypatch.setattr(processes, "table", lambda: [reused])
        signalled: list[int] = []
        monkeypatch.setattr(processes.os, "kill", lambda pid, sig: signalled.append(pid))
        await processes.end([me], "test")
        assert signalled == []
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_recorded_pid_that_is_no_longer_a_worker_is_not_ended(tmp_path, folder) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        reaper = processes.Reaper(lambda: tmp_path / "processes.json")
        me = next(proc for proc in processes.table() if proc.pid == sleeper.pid)
        await reaper.record_worker(me, folder)
        await reaper.sweep()
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


def test_the_start_time_is_read_in_the_c_locale(monkeypatch) -> None:
    seen: dict[str, str] = {}
    real = subprocess.run

    def spy(argv, **kwargs):
        seen.update(kwargs.get("env") or {})
        return real(argv, **kwargs)

    monkeypatch.setattr(processes.subprocess, "run", spy)
    assert processes.table()
    assert seen["LC_ALL"] == "C"


def test_a_process_listing_that_times_out_is_no_table(monkeypatch) -> None:
    def broken(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 20)

    monkeypatch.setattr(processes.subprocess, "run", broken)
    assert processes.table() is None


def test_a_process_listing_that_fails_after_its_rows_is_no_table(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("PATH", path_with_ps_that_drops_then_fails(tmp_path, os.getpid()))
    assert processes.table() is None


def test_a_client_whose_folder_cannot_be_read_may_use_it_when_the_process_read_fails(
    monkeypatch, tmp_path
) -> None:
    client = processes.Proc(7, 1, "Sun Dec  6 20:19:00 2026", ACP_ARGV)
    monkeypatch.setattr(processes, "folder_of", lambda pid: None)
    monkeypatch.setattr(processes, "table", lambda: None)
    assert processes._used_elsewhere([client], str(tmp_path))


async def test_a_folder_is_not_free_when_the_process_read_fails(
    monkeypatch, tmp_path, folder
) -> None:
    monkeypatch.setattr(processes, "table", lambda: None)
    reaper = processes.Reaper(lambda: tmp_path / "processes.json")
    assert not await reaper._free(folder, set())


def test_a_worker_and_a_process_share_one_key_type() -> None:
    proc = processes.Proc(7, 1, "Sun Dec  6 20:19:00 2026", ())
    worker = processes.Worker(7, "Sun Dec  6 20:19:00 2026", "/w")
    assert isinstance(proc.key, processes.Key)
    assert proc.key == worker.key == processes.Key(7, "Sun Dec  6 20:19:00 2026")


async def test_a_daemon_shutdown_ends_the_worker_and_what_the_worker_started(
    fake, tmp_path, folder, paths: Paths
) -> None:
    adapter = adapter_for(fake, tmp_path)
    adapter.hage_home = paths.home
    async with running_daemon(paths, adapter, adapters={"cursor": adapter}):
        await call(paths, "session.new", {"agent": "cursor", "cwd": folder, "mode": "auto"})
        found = await until_child(tmp_path)
    assert not alive(found["acp"][0])
    assert not alive(found["worker"][0])
    assert not alive(found["child"][0])
