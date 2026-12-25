"""Drives: hage drives a session while it runs the agent's process, wherever the session
was born; a conversation has one writer at a time (#160)."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import update
from hage.adapters.base import Discovered, ProcessHandle
from hage.cli import RemoteError
from hage.paths import Paths
from hage.store import Store


def _found(session_id="a-1", cwd="/work", pid=None):
    return Discovered(
        agent_session_id=session_id,
        path="/t/a.jsonl",
        cwd=cwd,
        last_activity_at=time.time(),
        pid=pid,
    )


async def _row(paths: Paths, session_id: str | None = None) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return rows[0] if session_id is None else next(r for r in rows if r["sessionId"] == session_id)


async def test_an_exited_foreign_session_is_resumed_and_driven(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = await _row(paths)
        assert row["resumable"] is True
        assert row["drives"] is False
        assert row["gate"]["coverage"] == "unobserved"

        result = await call(
            paths, "session.prompt", {"sessionId": row["sessionId"], "text": "go on"}
        )

        assert result["resumed"] is True
        assert adapter.resumed[0].prompts == ["go on"]
        row = await _row(paths)
        assert row["origin"] == "foreign", "origin is where it was born, and never changes"
        assert row["drives"] is True
        assert row["gate"]["coverage"] == "full", "hage is the client now, so the gate is hage's"

        await call(paths, "session.stop", {"sessionId": row["sessionId"]})
        assert (await _row(paths))["liveness"] == "exited-clean", "hage watched this exit"


async def test_a_foreign_session_live_in_a_terminal_is_refused_with_the_way_out(
    paths: Paths, live_pid
):
    adapter = FakeAdapter()
    adapter.processes[live_pid] = _found(pid=live_pid)
    handles = [ProcessHandle(pid=live_pid, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        await call(paths, "session.discover")
        row = await _row(paths)
        assert row["resumable"] is False
        for method in ("session.prompt", "session.resume", "session.stop", "session.cancel"):
            with pytest.raises(RemoteError, match="running in a terminal: Take over or Fork"):
                await call(paths, method, {"sessionId": row["sessionId"], "text": "hi"})
        assert adapter.resumed == []


async def test_a_resume_looks_again_for_a_terminal_and_refuses_a_second_writer(paths: Paths):
    """The sweep runs once a minute. A person can resume the conversation by hand in that
    minute, so each resume looks at the process table itself."""
    adapter = FakeAdapter()
    handles: list[ProcessHandle] = []
    async with running_daemon(paths, adapter, scan=lambda: handles):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
        adapter.processes[777] = _found(session_id="agent-1", pid=777)
        handles.append(ProcessHandle(pid=777, argv=("fake",)))

        with pytest.raises(RemoteError, match="running in a terminal"):
            await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hi"})
        assert adapter.resumed == []


async def test_a_resume_is_refused_when_the_process_table_cannot_be_read(paths: Paths):
    """A `ps` that fails does not show that no other process writes the conversation."""
    adapter = FakeAdapter()
    handles: list[ProcessHandle] | None = []
    async with running_daemon(paths, adapter, scan=lambda: handles):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
        handles = None

        with pytest.raises(RemoteError, match="ps did not answer"):
            await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hi"})
        assert adapter.resumed == []


async def test_a_pane_session_whose_pane_ended_is_handed_over_to_hage(paths: Paths, live_pid):
    adapter = FakeAdapter()
    handles: list[ProcessHandle] = []
    async with running_daemon(paths, adapter, scan=lambda: handles):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        adapter.processes[live_pid] = _found(session_id="pane-1", cwd="/w", pid=live_pid)
        handles.append(ProcessHandle(pid=live_pid, argv=("fake",)))
        await call(paths, "session.discover")
        assert (await _row(paths))["resumable"] is False

        handles.clear()
        await call(paths, "session.discover")
        row = await _row(paths)
        assert row["resumable"] is True
        assert row["livenessReason"] == "its pane process ended"

        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "go on"})
        row = await _row(paths)
        assert (row["origin"], row["runsIn"]) == ("created", "hage")
        assert adapter.resumed[0].prompts == ["go on"]


async def test_a_foreign_session_with_no_directory_is_not_resumed(paths: Paths):
    """agy can leave a conversation with no recorded directory; hage must not guess one."""
    adapter = FakeAdapter()
    adapter.on_disk = [_found(cwd="")]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = await _row(paths)
        assert row["resumable"] is False
        with pytest.raises(RemoteError, match="no directory"):
            await call(paths, "session.prompt", {"sessionId": row["sessionId"], "text": "hi"})
        assert adapter.resumed == []


async def test_a_session_hage_drives_and_a_terminal_also_runs_is_flagged(paths: Paths):
    """Flagged, not stopped: the terminal is a person's, and hage does not kill it."""
    adapter = FakeAdapter()
    hage = os.getpid()
    handles = [
        ProcessHandle(pid=901, argv=("fake",), ppid=hage),
        ProcessHandle(pid=902, argv=("fake",), ppid=901),
    ]
    adapter.processes[902] = _found(session_id="agent-1", pid=902)
    async with running_daemon(paths, adapter, scan=lambda: handles):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        await call(paths, "session.discover")
        assert (await _row(paths))["secondWriter"] is None, "hage's own agent process"

        adapter.processes[903] = _found(session_id="agent-1", pid=903)
        handles.append(ProcessHandle(pid=903, argv=("fake",), ppid=1))
        await call(paths, "session.discover")
        row = await _row(paths)
        assert row["secondWriter"] == 903
        assert row["liveness"] == "alive"
        assert not adapter.created[0].stopped


@pytest.mark.parametrize("resumed_after_stop", [True, False])
async def test_a_terminal_that_resumed_an_interrupted_session_clears_its_mark(
    paths: Paths, live_pid, resumed_after_stop: bool
):
    """A daemon stop marks a session interrupted. A person who resumes it in a terminal has
    nothing left to resume in hage; a process older than the stop is the old agent lingering."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    stopped_at = time.time()
    started = stopped_at + 5 if resumed_after_stop else stopped_at - 60
    adapter.processes[live_pid] = _found(session_id=made["agentSessionId"], pid=live_pid)
    handles = [ProcessHandle(pid=live_pid, argv=("fake",), ppid=1, started_at=started)]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        await call(paths, "session.discover")
        row = await _row(paths, made["sessionId"])
        assert row["liveness"] == "alive"
        assert (row["interrupted"] is None) is resumed_after_stop


def _conversations(adapter: FakeAdapter, folder, found_by: str = "transcript_for") -> None:
    setattr(adapter, found_by, lambda agent_session_id: str(folder / f"{agent_session_id}.jsonl"))


def _mark(paths: Paths, session_id: str) -> dict | None:
    store = Store.open(paths.db, migrate=False)
    mark = store.get(session_id).interrupted
    store.close()
    return mark


def _conversation_written(
    paths: Paths, made: dict, folder, seconds_after_stop: float, suffix: str = ""
) -> None:
    at = _mark(paths, made["sessionId"])["at"] + seconds_after_stop
    path = folder / f"{made['agentSessionId']}.jsonl{suffix}"
    path.write_text("{}\n")
    os.utime(path, (at, at))


async def _until(check, limit: float = 3.0) -> None:
    for _ in range(int(limit / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


CONTINUED_SECONDS_AFTER_STOP, EXIT_WRITE_SECONDS_AFTER_STOP = 30.0, 2.0
BEFORE_STOP_SECONDS = -10.0


@pytest.mark.parametrize(
    ("found_by", "linger", "seconds_after_stop", "cleared"),
    [
        ("transcript_for", 5.0, CONTINUED_SECONDS_AFTER_STOP, True),
        ("transcript_for", 0.0, EXIT_WRITE_SECONDS_AFTER_STOP, False),
        ("transcript_for", 5.0, 6.0, False),
        ("transcript_for", 0.0, BEFORE_STOP_SECONDS, False),
        ("transcript_for", 0.0, None, False),
        ("read_path_for", 0.0, CONTINUED_SECONDS_AFTER_STOP, True),
    ],
    ids=[
        "continued",
        "exit-writes",
        "linger-writes",
        "unchanged",
        "no-file",
        "store-only-continued",
    ],
)
async def test_a_conversation_continued_outside_hage_after_a_stop_clears_its_mark_at_start(
    paths: Paths,
    tmp_path,
    monkeypatch,
    found_by: str,
    linger: float,
    seconds_after_stop: float | None,
    cleared: bool,
):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path, found_by)
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    monkeypatch.setattr(FakeAdapter, "resume_linger", linger)
    if seconds_after_stop is not None:
        _conversation_written(paths, made, tmp_path, seconds_after_stop)
    async with running_daemon(paths, adapter):
        row = await _row(paths, made["sessionId"])
        assert (row["interrupted"] is None) is cleared


async def test_a_store_written_only_in_its_wal_after_a_stop_clears_its_mark(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path, "read_path_for")
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    _conversation_written(paths, made, tmp_path, BEFORE_STOP_SECONDS)
    _conversation_written(paths, made, tmp_path, CONTINUED_SECONDS_AFTER_STOP, "-wal")
    async with running_daemon(paths, adapter):
        assert (await _row(paths, made["sessionId"]))["interrupted"] is None


async def test_a_sweep_clears_the_mark_of_a_conversation_continued_since_the_start(
    paths: Paths, tmp_path
):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    _conversation_written(paths, made, tmp_path, BEFORE_STOP_SECONDS)
    async with running_daemon(paths, adapter):
        assert (await _row(paths, made["sessionId"]))["interrupted"] is not None
        _conversation_written(paths, made, tmp_path, CONTINUED_SECONDS_AFTER_STOP)
        await call(paths, "session.discover")
        assert (await _row(paths, made["sessionId"]))["interrupted"] is None


class _WritesThenFails(FakeAdapter):
    async def resume_session(self, *, agent_session_id: str, **_):
        Path(self.transcript_for(agent_session_id)).write_text("{}\n")
        raise RuntimeError("the agent wrote the conversation, then failed")


async def test_a_resume_that_writes_the_conversation_and_fails_keeps_the_mark(
    paths: Paths, tmp_path
):
    adapter = _WritesThenFails()
    _conversations(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    store = Store.open(paths.db, migrate=False)
    stopped = store.get(made["sessionId"]).interrupted
    store.set_interrupted(made["sessionId"], {**stopped, "at": time.time() - 60})
    store.close()
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError):
            await call(paths, "session.resume", {"sessionId": made["sessionId"]})
        await call(paths, "session.discover")
        mark = (await _row(paths, made["sessionId"]))["interrupted"]
        assert mark is not None and "failed" in mark["notResumed"]


async def test_an_adapter_that_fails_to_find_one_conversation_does_not_stop_a_start(
    paths: Paths, tmp_path
):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        broken = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        continued = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    _conversation_written(paths, continued, tmp_path, CONTINUED_SECONDS_AFTER_STOP)
    found = adapter.transcript_for

    def fails_for_one(agent_session_id: str) -> str:
        if agent_session_id == broken["agentSessionId"]:
            raise RuntimeError("the adapter broke")
        return found(agent_session_id)

    adapter.transcript_for = fails_for_one
    async with running_daemon(paths, adapter):
        assert _mark(paths, broken["sessionId"]) is not None
        assert _mark(paths, continued["sessionId"]) is None


async def test_the_continued_check_looks_for_the_conversation_off_the_loop(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path, "read_path_for")
    store_of = adapter.read_path_for
    looked: list[int] = []
    adapter.read_path_for = lambda chat: (looked.append(threading.get_ident()), store_of(chat))[1]
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    _conversation_written(paths, made, tmp_path, BEFORE_STOP_SECONDS)
    looked.clear()
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
    assert looked, "the store was looked for"
    assert threading.get_ident() not in looked


async def test_an_update_does_not_resume_a_session_continued_outside_hage(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _conversations(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        continued = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        kept = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    _conversation_written(paths, continued, tmp_path, CONTINUED_SECONDS_AFTER_STOP)
    _conversation_written(paths, kept, tmp_path, BEFORE_STOP_SECONDS)
    update.write_marker(paths, resume=True)
    async with running_daemon(paths, adapter):
        await _until(lambda: not paths.update_marker.exists())
        assert [s.agent_session_id for s in adapter.resumed] == [kept["agentSessionId"]]
        assert (await _row(paths, continued["sessionId"]))["interrupted"] is None
        assert (await _row(paths, kept["sessionId"]))["interrupted"] is None


async def test_a_pane_that_ended_while_hage_was_away_is_ended_at_the_next_sweep(paths: Paths):
    """Its transcript exists, so its process did start; no process now means it ended."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        assert (await _row(paths))["resumable"] is False
    adapter.on_disk = [_found(session_id="pane-1", cwd="/w")]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = await _row(paths, made["sessionId"])
        assert row["resumable"] is True
        assert row["livenessReason"] == "its pane process ended"


async def test_a_session_whose_resume_runs_is_driven_but_not_yet_alive(paths: Paths):
    """A view attaches only to an alive row: until the agent is ready, an attach fails."""
    ready = asyncio.Event()

    class SlowAdapter(FakeAdapter):
        async def resume_session(self, **kwargs):
            await ready.wait()
            return await super().resume_session(**kwargs)

    adapter = SlowAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await _row(paths))["sessionId"]
        resume = asyncio.ensure_future(call(paths, "session.resume", {"sessionId": sid}))
        while not (row := await _row(paths))["drives"]:
            await asyncio.sleep(0.01)

        assert row["liveness"] != "alive"
        with pytest.raises(RemoteError, match="is starting in hage"):
            await call(paths, "session.attach", {"sessionId": sid})

        ready.set()
        await resume
        assert (await _row(paths))["liveness"] == "alive"
        await call(paths, "session.attach", {"sessionId": sid})
