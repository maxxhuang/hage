"""The sessions a daemon stop ended: marked at the stop or found at the next start, listed,
resumed or dismissed (#214)."""

from __future__ import annotations

import asyncio
import json

from conftest import FakeAdapter, call, running_daemon

from hage.paths import Paths


async def _row(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def _new(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]


async def _held_turn(paths: Paths, adapter: FakeAdapter, sid: str) -> None:
    adapter.created[-1].hold_turn()
    await call(paths, "session.prompt", {"sessionId": sid, "text": "long", "wait": False})
    for _ in range(100):
        if adapter.created[-1].prompts:
            return
        await asyncio.sleep(0.01)


async def test_a_daemon_stop_marks_each_session_it_drove_and_the_cut_turn(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        idle = await _new(paths)
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        stopped = await _new(paths)
        await call(paths, "session.stop", {"sessionId": stopped})

    async with running_daemon(paths, adapter):
        assert (await _row(paths, idle))["interrupted"]["turnCut"] is False
        assert (await _row(paths, busy))["interrupted"]["turnCut"] is True
        assert (await _row(paths, stopped))["interrupted"] is None, "a person stopped it"


async def test_a_crashed_daemon_s_sessions_are_found_at_the_next_start(paths: Paths):
    """No shutdown ran, so the row still says alive and its journal has an open turn."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid = await _new(paths)
        await _held_turn(paths, adapter, sid)
        d.live.clear()

    async with running_daemon(paths, adapter):
        row = await _row(paths, sid)
        assert row["interrupted"]["turnCut"] is True
        assert "daemon" in row["livenessReason"]


async def test_a_resume_or_a_dismiss_clears_the_mark(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        first, second, third = await _new(paths), await _new(paths), await _new(paths)

    async with running_daemon(paths, adapter):
        await call(paths, "session.resume", {"sessionId": first})
        assert (await _row(paths, first))["interrupted"] is None

        one = await call(paths, "session.dismissInterrupted", {"sessionId": second})
        assert one["dismissed"] == [second]
        assert (await _row(paths, third))["interrupted"] is not None

        rest = await call(paths, "session.dismissInterrupted", {})
        assert rest["dismissed"] == [third]
        assert (await _row(paths, third))["interrupted"] is None


async def test_the_setting_resumes_them_at_start_but_not_a_cut_turn(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        assert (await call(paths, "settings.get"))["resumeInterrupted"] is False
        await call(paths, "settings.set", {"resumeInterrupted": True})
        idle = await _new(paths)
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
    assert json.loads(paths.settings.read_text())["resumeInterrupted"] is True

    async with running_daemon(paths, adapter):
        # The session drives before its resume ends and clears `interrupted`.
        for _ in range(200):
            row = await _row(paths, idle)
            if row["drives"] and row["interrupted"] is None:
                break
            await asyncio.sleep(0.01)
        assert (await _row(paths, idle))["interrupted"] is None
        row = await _row(paths, busy)
        assert row["drives"] is False
        assert row["interrupted"]["turnCut"] is True
    assert all(s.prompts == [] for s in adapter.resumed), "a resume sends no prompt"


async def test_the_cli_lists_and_resumes_them(paths: Paths, capsys):
    from hage.cli import _main

    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        idle = await _new(paths)
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        other = await _new(paths)
        await call(paths, "session.stop", {"sessionId": other})

    async with running_daemon(paths, adapter):
        home = ["--home", str(paths.home)]
        assert await _main([*home, "ls"]) == 0
        assert "2 session(s) a daemon stop ended" in capsys.readouterr().err

        assert await _main([*home, "ls", "--interrupted"]) == 0
        out = capsys.readouterr().out
        assert idle in out and busy in out and other not in out
        assert out.count("the daemon stop cut a turn") == 1

        assert await _main([*home, "resume", "--interrupted"]) == 0
        out = capsys.readouterr()
        assert idle in out.out and busy in out.out
        assert "the daemon stop cut a turn" in out.err
        assert (await _row(paths, busy))["interrupted"] is None
        assert all(s.prompts == [] for s in adapter.resumed)

        assert await _main([*home, "ls", "--interrupted"]) == 0
        assert "no session was ended by a daemon stop" in capsys.readouterr().out
