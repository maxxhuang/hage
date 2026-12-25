"""The process helpers every agent shares: only a process that still matches its PID, start time
and command is ever signalled."""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace

import pytest

from hage.adapters import processes
from hage.agent_api import (
    Proc,
    descendants_of,
    end_processes,
    process_table,
    read_process_record,
    still_running,
    write_process_record,
)


async def test_a_process_under_another_start_time_is_not_ended() -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in process_table() if proc.pid == sleeper.pid)
        await end_processes([replace(me, started="Mon Jan  1 00:00:00 2001")], "test")
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_nothing_is_signalled_while_ps_gives_no_table(monkeypatch) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in process_table() if proc.pid == sleeper.pid)
        monkeypatch.setattr(processes, "process_table", lambda: None)
        await end_processes([me], "test")
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


def test_descendants_come_parents_first() -> None:
    def proc(pid: int, ppid: int) -> Proc:
        return Proc(pid, ppid, "t", ())

    procs = [proc(2, 1), proc(3, 2), proc(4, 3), proc(5, 2), proc(9, 1)]
    assert [p.pid for p in descendants_of(procs, 2)] == [3, 5, 4]
    assert descendants_of(procs, 99) == []


async def test_a_process_ended_is_logged_with_its_command_and_why(caplog) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in process_table() if proc.pid == sleeper.pid)
        with caplog.at_level("INFO", logger="hage.adapters.processes"):
            await end_processes([me], "a test reason")
        assert f"ending pid {sleeper.pid} (sleep 30): a test reason" in caplog.text
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_process_is_not_signalled_once_it_is_no_longer_free() -> None:
    sleeper = subprocess.Popen(["sleep", "30"])

    async def shared() -> bool:
        return False

    try:
        me = next(proc for proc in process_table() if proc.pid == sleeper.pid)
        await end_processes([me], "test", still_free=shared)
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


async def test_a_process_whose_command_changed_is_not_signalled(monkeypatch) -> None:
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        me = next(proc for proc in process_table() if proc.pid == sleeper.pid)
        reused = replace(me, argv=("cursor-agent", "acp"))
        monkeypatch.setattr(processes, "process_table", lambda: [reused])
        signalled: list[int] = []
        monkeypatch.setattr(os, "kill", lambda pid, sig: signalled.append(pid))
        await end_processes([me], "test")
        assert signalled == []
    finally:
        sleeper.kill()
        sleeper.wait()


def test_the_start_time_is_read_in_the_c_locale(monkeypatch) -> None:
    seen: dict[str, str] = {}
    real = subprocess.run

    def spy(argv, **kwargs):
        seen.update(kwargs.get("env") or {})
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    assert process_table()
    assert seen["LC_ALL"] == "C"


def test_a_process_listing_that_times_out_is_no_table(monkeypatch) -> None:
    def broken(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 20)

    monkeypatch.setattr(subprocess, "run", broken)
    assert process_table() is None


def test_a_process_listing_cut_short_after_its_rows_is_no_table(monkeypatch) -> None:
    row = f"{os.getpid()} 1 S Sun Dec  6 20:19:00 2026 python\n"
    cut = subprocess.CompletedProcess(["ps"], 1, stdout=row, stderr="")
    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: cut)
    assert process_table() is None


def test_a_process_still_runs_only_under_its_pid_start_time_and_command() -> None:
    mine = Proc(os.getpid(), 1, "Sun Dec  6 20:19:00 2026", ("python",))
    assert still_running([mine], [mine]) == [mine]
    assert still_running([mine], [replace(mine, started="Mon Jan  1 00:00:00 2001")]) == []
    assert still_running([mine], [replace(mine, argv=("other",))]) == []
    assert still_running([mine], []) == []


def test_a_record_is_written_in_one_step_and_read_back(tmp_path) -> None:
    path = tmp_path / "deep" / "record.json"
    write_process_record(path, {"processes": [{"pid": 7}]})
    assert read_process_record(path) == {"processes": [{"pid": 7}]}
    assert [p.name for p in path.parent.iterdir()] == ["record.json"]


@pytest.mark.parametrize("text", ["", "not json", "[1, 2]"])
def test_a_record_that_is_missing_or_not_an_object_reads_as_empty(tmp_path, text) -> None:
    path = tmp_path / "record.json"
    assert read_process_record(path) == {}
    path.write_text(text)
    assert read_process_record(path) == {}
