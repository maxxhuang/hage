"""What an `opencode acp` process leaves behind is ended after it has gone."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import path_with_failing_ps
from opencode_rig import Rig, until

from hage.agent_api import process_table, read_process_record, write_process_record
from hage.extensions.opencode import tree as opencode_tree
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.tree import Records, Tree


@pytest.fixture
async def treed(opencode_rigs, tmp_path: Path) -> AsyncIterator[tuple[Rig, Path]]:
    listed = tmp_path / "tree.txt"
    yield opencode_rigs(f"--tree={listed}"), listed
    for pid in _pids(listed).values():
        if _running(pid):
            os.kill(pid, signal.SIGKILL)


def _pids(listed: Path) -> dict[str, int]:
    if not listed.exists():
        return {}
    return {
        name: int(pid) for name, pid in (line.split() for line in listed.read_text().splitlines())
    }


def _whole(listed: Path) -> dict[str, int] | None:
    pids = _pids(listed)
    return pids if {"acp", "child", "grandchild"} <= pids.keys() else None


def _running(pid: int) -> bool:
    return any(proc.pid == pid for proc in process_table())


def _record_of(rig: Rig) -> dict:
    return read_process_record(rig.adapter.home.processes)


async def test_a_stop_ends_what_the_session_started(treed) -> None:
    rig, listed = treed
    session = await rig.create(mode="auto")
    assert await session.prompt("tree") == "end_turn"
    pids = await until(lambda: _whole(listed), "the child and the grandchild")
    assert all(_running(pid) for pid in pids.values())
    await session.stop()
    assert not any(_running(pid) for pid in pids.values())
    assert _record_of(rig)["trees"] == []


async def test_a_sweep_records_the_live_tree_and_a_later_daemon_ends_what_a_dead_acp_left(
    treed,
) -> None:
    rig, listed = treed
    session = await rig.create(mode="auto")
    await session.prompt("tree")
    pids = await until(lambda: _whole(listed), "the child and the grandchild")
    assert session.pid == pids["acp"]

    await rig.adapter.sweep_processes()
    [tree] = _record_of(rig)["trees"]
    assert tree["pid"] == pids["acp"]
    assert {proc["pid"] for proc in tree["procs"]} == {pids["child"], pids["grandchild"]}

    os.kill(session.pid, signal.SIGKILL)
    await until(lambda: not _running(pids["acp"]), "the acp to be gone")
    assert _running(pids["child"]) and _running(pids["grandchild"])

    later = OpencodeAdapter(command=str(rig.root / "opencode"))
    later.hage_home = rig.adapter.hage_home
    await later.sweep_processes()
    assert not _running(pids["child"]) and not _running(pids["grandchild"])
    assert _record_of(rig)["trees"] == []


async def test_a_failed_ps_read_ends_nothing_and_drops_no_record(tmp_path, monkeypatch) -> None:
    left = subprocess.Popen(["sleep", "300"])
    try:
        owned = next(proc for proc in process_table() if proc.pid == left.pid)
        path = tmp_path / "processes.json"
        write_process_record(
            path,
            {
                "trees": [
                    {
                        "pid": 999_999,
                        "started": "Thu Jan  1 00:00:00 1970",
                        "procs": [
                            {
                                "pid": owned.pid,
                                "ppid": owned.ppid,
                                "started": owned.started,
                                "argv": list(owned.argv),
                            }
                        ],
                    }
                ]
            },
        )
        records = Records(lambda: path)
        real = opencode_tree.process_table
        failing = [True]
        monkeypatch.setattr(opencode_tree, "process_table", lambda: None if failing[0] else real())

        await records.sweep()
        assert _running(left.pid)
        assert len(json.loads(path.read_text())["trees"]) == 1

        failing[0] = False
        await records.sweep()
        await until(lambda: left.poll() is not None, "the leftover to be ended")
        assert json.loads(path.read_text())["trees"] == []
    finally:
        if left.poll() is None:
            left.kill()
        left.wait()


async def test_a_stop_ends_what_the_session_started_when_the_process_read_at_the_start_failed(
    treed, tmp_path, monkeypatch
) -> None:
    rig, listed = treed
    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_failing_ps(tmp_path))
        session = await rig.create(mode="auto")
    await session.prompt("tree")
    pids = await until(lambda: _whole(listed), "the child and the grandchild")

    await session.stop()
    assert not any(_running(pid) for pid in pids.values())


async def test_a_sweep_records_the_live_tree_when_the_process_read_at_the_start_failed(
    treed, tmp_path, monkeypatch
) -> None:
    rig, listed = treed
    with monkeypatch.context() as broken:
        broken.setenv("PATH", path_with_failing_ps(tmp_path))
        session = await rig.create(mode="auto")
    await session.prompt("tree")
    pids = await until(lambda: _whole(listed), "the child and the grandchild")
    await rig.adapter.sweep_processes()
    os.kill(session.pid, signal.SIGKILL)
    await until(lambda: not _running(pids["acp"]), "the acp to be gone")

    later = OpencodeAdapter(command=str(rig.root / "opencode"))
    later.hage_home = rig.adapter.hage_home
    await later.sweep_processes()
    assert not _running(pids["child"]) and not _running(pids["grandchild"])


async def test_a_later_read_takes_no_root_once_the_acp_has_exited(
    tmp_path, monkeypatch, foreign_process_and_child
) -> None:
    pid, child = foreign_process_and_child
    records = Records(lambda: tmp_path / "processes.json")
    async with contextlib.AsyncExitStack() as stack:
        tree = Tree(records, stack)
        acp = SimpleNamespace(pid=pid, returncode=None)
        with monkeypatch.context() as broken:
            broken.setattr(opencode_tree, "process_table", lambda: None)
            await tree.spawned(acp)
        acp.returncode = 0
    assert _running(child)
    assert not read_process_record(tmp_path / "processes.json").get("trees")


async def test_a_sweep_takes_no_root_from_a_process_read_that_began_before_the_spawn(
    tmp_path, monkeypatch, foreign_process_and_child
) -> None:
    pid, child = foreign_process_and_child
    before = process_table()
    loop = asyncio.get_running_loop()
    records = Records(lambda: tmp_path / "processes.json")
    async with contextlib.AsyncExitStack() as stack:
        tree = Tree(records, stack)
        acp = SimpleNamespace(pid=pid, returncode=None)

        def read_while_the_acp_spawns() -> list:
            with monkeypatch.context() as broken:
                broken.setattr(opencode_tree, "process_table", lambda: None)
                asyncio.run_coroutine_threadsafe(tree.spawned(acp), loop).result()
            return before

        with monkeypatch.context() as racing:
            racing.setattr(opencode_tree, "process_table", read_while_the_acp_spawns)
            await records.sweep()
        acp.returncode = 0
    assert _running(child), "the PID was another process's when that table was read"
    assert not read_process_record(tmp_path / "processes.json").get("trees")


async def test_a_sweep_leaves_an_acp_that_started_while_it_read_the_process_table(
    tmp_path, monkeypatch, foreign_process_and_child
) -> None:
    pid, child = foreign_process_and_child
    loop = asyncio.get_running_loop()
    path = tmp_path / "processes.json"
    records = Records(lambda: path)
    real = opencode_tree.process_table
    reads: list[None] = []

    def read_before_the_acp_starts() -> list:
        reads.append(None)
        if len(reads) > 1:
            return real()
        older = [proc for proc in real() if proc.pid not in {pid, child}]
        asyncio.run_coroutine_threadsafe(tree.spawned(acp), loop).result()
        return older

    async with contextlib.AsyncExitStack() as stack:
        tree = Tree(records, stack)
        acp = SimpleNamespace(pid=pid, returncode=None)
        monkeypatch.setattr(opencode_tree, "process_table", read_before_the_acp_starts)
        await records.sweep()
        assert _running(child), "the sweep ended a child of an acp that was running"
        assert [item["pid"] for item in json.loads(path.read_text())["trees"]] == [pid]


async def test_a_record_drops_a_descendant_that_has_ended(tmp_path) -> None:
    other = subprocess.Popen(["sh", "-c", "sleep 300 & sleep 300 & wait"], start_new_session=True)
    try:
        children = await until(lambda: _children_of(other.pid, 2), "two children")
        ended, kept = children
        path = tmp_path / "processes.json"
        records = Records(lambda: path)
        async with contextlib.AsyncExitStack() as stack:
            tree = Tree(records, stack)
            acp = SimpleNamespace(pid=other.pid, returncode=None)
            await tree.spawned(acp)
            assert _recorded_pids(path) == {ended, kept}

            os.kill(ended, signal.SIGKILL)
            await until(lambda: not _running(ended), "the first child to end")
            await tree.record()
            assert _recorded_pids(path) == {kept}
            acp.returncode = 0
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(other.pid, signal.SIGKILL)
        other.wait()


def _children_of(pid: int, count: int) -> list[int] | None:
    found = sorted(proc.pid for proc in process_table() if proc.ppid == pid)
    return found if len(found) == count else None


def _recorded_pids(path: Path) -> set[int]:
    return {proc["pid"] for tree in read_process_record(path)["trees"] for proc in tree["procs"]}
