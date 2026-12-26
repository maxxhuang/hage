"""The sessions a daemon stop ended: marked at the stop or found at the next start, listed,
resumed or dismissed (#214)."""

from __future__ import annotations

import asyncio
import json
import os
import time

from conftest import FakeAdapter, call, running_daemon
from waits import until

from hage import daemon
from hage.journal import FORMAT
from hage.paths import Paths


async def _row(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def _new(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]


async def _held_turn(paths: Paths, adapter: FakeAdapter, sid: str) -> asyncio.Future[str]:
    turn = adapter.created[-1].hold_turn()
    await call(paths, "session.prompt", {"sessionId": sid, "text": "long", "wait": False})
    for _ in range(100):
        if adapter.created[-1].prompts:
            break
        await asyncio.sleep(0.01)
    return turn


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


async def test_an_agent_that_exits_while_the_daemon_stops_is_marked_not_crashed(paths: Paths):
    """A system restart stops the daemon and its agents together: an exit seen mid-stop is the
    stop's, and a turn the lost connection failed first is still a cut turn."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        idle = await _new(paths)
        idle_agent = adapter.created[-1]
        busy = await _new(paths)
        busy_agent = adapter.created[-1]
        turn = await _held_turn(paths, adapter, busy)
        close_models = d.models.close

        async def agents_exit_mid_stop() -> None:
            turn.set_exception(ConnectionError("Connection closed"))
            for _ in range(5):
                await asyncio.sleep(0)
            for agent in (idle_agent, busy_agent):
                agent.emit({"sessionUpdate": "session_exit", "reason": "exited (code 0)"})
            await close_models()

        d.models.close = agents_exit_mid_stop

    async with running_daemon(paths, adapter):
        for sid, cut in ((idle, False), (busy, True)):
            row = await _row(paths, sid)
            assert row["liveness"] != "exited-crashed"
            assert row["interrupted"]["turnCut"] is cut


async def test_a_stop_longer_than_the_write_grace_keeps_the_mark_dated_at_its_end(
    paths: Paths, tmp_path, monkeypatch
):
    """A cancelled turn can take the agent seconds to end. Its write during the stop is the
    stop's, so the mark is dated when the stop returns and the next start keeps it."""
    monkeypatch.setattr(daemon, "STOP_WRITE_GRACE", 0.05)
    adapter = FakeAdapter()
    transcript = tmp_path / "busy.jsonl"
    transcript.write_text("{}\n")
    async with running_daemon(paths, adapter) as d:
        busy = await _new(paths)
        d.store.set_transcript(busy, str(transcript))
        turn = await _held_turn(paths, adapter, busy)
        agent = adapter.created[-1]

        async def slow_stop() -> None:
            began = d.store.get(busy).interrupted["at"]
            await until(lambda: time.time() > began + 0.3, what="the stop took its time")
            transcript.write_text("{}\n{}\n")
            turn.set_result("cancelled")
            for _ in range(5):
                await asyncio.sleep(0)
            agent.stopped = True

        agent.stop = slow_stop

    async with running_daemon(paths, adapter):
        assert agent.stopped
        row = await _row(paths, busy)
        assert row["interrupted"] is not None, "the stop's own write cleared its mark"
        assert row["interrupted"]["turnCut"] is True


async def test_two_sessions_stop_at_once_and_each_mark_is_dated_at_its_own_stop(paths: Paths):
    """Each stop waits on its own gate: both must be in flight before either returns, and a stop
    that fails does not hold up the other. Each mark is dated after its own release."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sids, agents = [], []
        for _ in range(2):
            sids.append(await _new(paths))
            agents.append(adapter.created[-1])
        began = {sid: asyncio.Event() for sid in sids}
        release = {sid: asyncio.Event() for sid in sids}
        released_at: dict[str, float] = {}

        def slow_stop(sid: str, fails: bool):
            async def stop() -> None:
                began[sid].set()
                await release[sid].wait()
                if fails:
                    raise ConnectionError("Connection closed")

            return stop

        agents[0].stop = slow_stop(sids[0], fails=True)
        agents[1].stop = slow_stop(sids[1], fails=False)

        stopping = asyncio.create_task(d.shutdown())
        try:
            await until(lambda: all(e.is_set() for e in began.values()), what="both stops began")
            for sid in sids:
                released_at[sid] = time.time()
                release[sid].set()
                await until(
                    lambda sid=sid: d.store.get(sid).interrupted["at"] >= released_at[sid],
                    what="the stop's mark",
                )
        finally:
            for event in release.values():
                event.set()
            await stopping

        first_at = d.store.get(sids[0]).interrupted["at"]
        second_at = d.store.get(sids[1]).interrupted["at"]
        assert released_at[sids[0]] <= first_at <= released_at[sids[1]] <= second_at


async def test_a_session_a_person_stops_while_the_daemon_stops_is_not_marked(paths: Paths):
    """The server still takes requests while it stops: Resume all must not start it again."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid = await _new(paths)
        close_models = d.models.close

        async def person_stops_mid_stop() -> None:
            await call(paths, "session.stop", {"sessionId": sid})
            await close_models()

        d.models.close = person_stops_mid_stop

    async with running_daemon(paths, adapter):
        row = await _row(paths, sid)
        assert row["liveness"] == "exited-clean"
        assert row["interrupted"] is None, "a person stopped it"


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


async def test_a_conversation_continued_while_the_daemon_was_down_clears_the_crash_mark(
    paths: Paths, tmp_path
):
    """A crash is dated at the lock's last heartbeat. A write after that bound clears the mark;
    an untouched conversation keeps it."""
    adapter = FakeAdapter()
    transcripts = {}
    async with running_daemon(paths, adapter) as d:
        continued, untouched = await _new(paths), await _new(paths)
        for sid in (continued, untouched):
            transcripts[sid] = tmp_path / f"{sid}.jsonl"
            transcripts[sid].write_text("{}\n")
            d.store.set_transcript(sid, str(transcripts[sid]))
        d.live.clear()

    heartbeat = time.time() - 600
    os.utime(paths.lock, (heartbeat, heartbeat))
    os.utime(transcripts[untouched], (heartbeat, heartbeat))
    transcripts[continued].write_text("{}\n{}\n")

    async with running_daemon(paths, adapter):
        assert (await _row(paths, continued))["interrupted"] is None
        assert (await _row(paths, untouched))["interrupted"] is not None


async def test_a_write_at_the_crash_keeps_the_mark_after_a_quiet_session(paths: Paths, tmp_path):
    """An idle agent writes its conversation when it exits with the daemon, long after its last
    journal event. The mark is dated at the heartbeat, so that write keeps it."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid = await _new(paths)
        transcript = tmp_path / "idle.jsonl"
        transcript.write_text("{}\n")
        d.store.set_transcript(sid, str(transcript))
        d.live.clear()

    heartbeat = time.time() - 600
    paths.journals.mkdir(parents=True, exist_ok=True)
    header = {"journal": FORMAT, "sessionId": sid, "transcriptSize": 0}
    event = {
        "sessionId": sid,
        "seq": 1,
        "at": heartbeat - 600,
        "update": {
            "sessionUpdate": "user_message_chunk",
            "content": {"type": "text", "text": "hi"},
        },
    }
    (paths.journals / f"{sid}.ndjson").write_text(
        json.dumps(header) + "\n" + json.dumps(event) + "\n"
    )
    os.utime(paths.lock, (heartbeat, heartbeat))
    os.utime(transcript, (heartbeat + 10, heartbeat + 10))

    async with running_daemon(paths, adapter):
        assert (await _row(paths, sid))["interrupted"] is not None


async def test_a_write_more_than_two_heartbeats_after_the_last_one_clears_the_crash_mark(
    paths: Paths, tmp_path
):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid = await _new(paths)
        transcript = tmp_path / "late.jsonl"
        transcript.write_text("{}\n")
        d.store.set_transcript(sid, str(transcript))
        d.live.clear()

    heartbeat = time.time() - 600
    os.utime(paths.lock, (heartbeat, heartbeat))
    os.utime(transcript, (heartbeat + 60, heartbeat + 60))

    async with running_daemon(paths, adapter):
        assert (await _row(paths, sid))["interrupted"] is None


async def test_the_heartbeat_touches_the_lock_while_the_event_loop_is_blocked(
    paths: Paths, monkeypatch
):
    monkeypatch.setattr("hage.daemon.HEARTBEAT_INTERVAL", 0.05)
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        old = time.time() - 600
        os.utime(paths.lock, (old, old))
        time.sleep(0.3)  # blocks the loop: only the heartbeat thread can touch the lock
        assert paths.lock.stat().st_mtime > old + 1


async def test_the_heartbeat_stops_with_the_daemon(paths: Paths, monkeypatch):
    monkeypatch.setattr("hage.daemon.HEARTBEAT_INTERVAL", 0.05)
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        beat = d._heartbeat
        assert beat is not None and beat.is_alive()
    beat.join(2)
    assert not beat.is_alive()
    old = time.time() - 600
    os.utime(paths.lock, (old, old))
    await asyncio.sleep(0.2)
    assert paths.lock.stat().st_mtime == old


async def test_a_lock_that_cannot_be_touched_does_not_stop_the_daemon(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        paths.lock.unlink()
        d._touch_lock()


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
