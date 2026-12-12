"""The Assistant's Running tier: the sessions with a turn running now (#523)."""

from __future__ import annotations

import asyncio
import shutil
import time

import pytest
from conftest import call, running_daemon
from test_omp_own_turns import assistant, async_result, user
from test_own_turns import OwnTurnAdapter, write

from hage import daemon as daemon_module
from hage import extension_host
from hage.extension_host import BUILTINS
from hage.extensions.assistant.running import Running, TurnTold

ID = "assistant"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def until(check, what: str) -> None:
    for _ in range(500):
        if await check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


async def running(paths) -> list[dict]:
    reply = await call(paths, "extensions.fromWeb", {"method": f"ext.{ID}.running", "params": {}})
    return reply["items"]


async def test_a_session_is_running_while_its_turn_runs(paths, adapter):
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        idle = await running(paths)
        turn = adapter.created[-1].hold_turn()
        before = time.time()
        prompting = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "go"})
        )
        await until(lambda: _has(paths, sid), "the turn to run")
        during = await running(paths)
        turn.set_result("end_turn")
        await prompting
        after = await running(paths)
    assert idle == [] and after == []
    (row,) = during
    assert (row["sessionId"], row["agent"]) == (sid, "fake")
    assert before - 1 <= row["startedAt"] <= time.time()


async def _has(paths, sid) -> bool:
    return any(r["sessionId"] == sid for r in await running(paths))


async def test_the_page_hears_a_turn_start_and_end(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        heard = daemon.extensions.subscribe()
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        turn = adapter.created[-1].hold_turn()
        prompting = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "go"})
        )
        await until(lambda: _has(paths, sid), "the turn to run")
        turn.set_result("end_turn")
        await prompting
        await daemon.extensions.drain()
        told = []
        while not heard.empty():
            hint = heard.get_nowait()
            if hint["event"] == "assistant.running":
                told.append(hint["data"])
    # The 1 s re-check may tell a change once more; the start and the end are each told.
    assert len(told) >= 2
    assert all(t == {"sessionId": sid} for t in told)


class FakeHage:
    """Sessions whose turns the test starts and ends, and the `running` events told."""

    def __init__(self):
        self.open: dict[str, dict] = {}
        self.told: list[str] = []

    @property
    def sessions(self):
        return self

    def turns(self):
        return [{"id": sid, "agent": "fake", "turn": turn} for sid, turn in self.open.items()]

    def emit(self, event, payload):
        assert event == "running"
        self.told.append(payload["sessionId"])


def test_a_turn_start_not_yet_seen_when_told_is_told_at_the_next_tick():
    hage = FakeHage()
    r = Running(hage)
    r.told(TurnTold(sessionId="s1"))
    hage.open["s1"] = {"startedAt": 10.0}
    r.tick()
    assert hage.told == ["s1", "s1"]
    assert r.list(None, None) == {
        "items": [{"sessionId": "s1", "agent": "fake", "startedAt": 10.0}]
    }


def test_a_turn_end_not_heard_is_told_at_the_next_tick():
    hage = FakeHage()
    r = Running(hage)
    hage.open["s1"] = {"startedAt": 10.0}
    r.told(TurnTold(sessionId="s1"))
    del hage.open["s1"]
    r.tick()
    assert hage.told == ["s1", "s1"]
    assert r.list(None, None) == {"items": []}


def test_a_tick_with_no_change_tells_nothing():
    hage = FakeHage()
    r = Running(hage)
    hage.open["s1"] = {"startedAt": 10.0}
    r.told(TurnTold(sessionId="s1"))
    r.tick()
    r.tick()
    assert hage.told == ["s1"]


def test_a_turn_that_started_at_zero_keeps_its_start():
    hage = FakeHage()
    hage.open["s1"] = {"startedAt": 0}
    assert Running(hage).list(None, None)["items"][0]["startedAt"] == 0


def _prompt(paths, adapter_session, sid):
    turn = adapter_session.hold_turn()
    return turn, asyncio.create_task(
        call(paths, "session.prompt", {"sessionId": sid, "text": "go"})
    )


async def test_the_tier_never_builds_every_session_form(paths, adapter, monkeypatch):
    """The read each second costs the sessions with a turn, not every session (#606)."""
    async with running_daemon(paths, adapter) as daemon:
        whole = []
        forms = daemon.extension_sessions

        def counted(session_id):
            if session_id is None:
                whole.append(session_id)
            return forms(session_id)

        monkeypatch.setattr(daemon, "extension_sessions", counted)
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        turn, prompting = _prompt(paths, adapter.created[-1], sid)
        await until(lambda: _has(paths, sid), "the turn to run")
        await asyncio.sleep(1.5)
        turn.set_result("end_turn")
        await prompting
        await daemon.extensions.drain()
    assert whole == []


async def test_an_idle_session_and_an_archived_one_are_not_running(paths, adapter):
    async with running_daemon(paths, adapter):
        new = {"agent": "fake", "cwd": "/tmp"}
        idle = (await call(paths, "session.new", new))["sessionId"]
        hidden = (await call(paths, "session.new", new))["sessionId"]
        hidden_turn, hidden_prompt = _prompt(paths, adapter.created[-1], hidden)
        await until(lambda: _has(paths, hidden), "the turn to run")
        await call(paths, "session.archive", {"sessionId": hidden})
        shown = (await call(paths, "session.new", new))["sessionId"]
        shown_turn, shown_prompt = _prompt(paths, adapter.created[-1], shown)
        await until(lambda: _has(paths, shown), "the turn to run")
        during = await running(paths)
        hidden_turn.set_result("end_turn")
        shown_turn.set_result("end_turn")
        await asyncio.gather(hidden_prompt, shown_prompt)
    assert idle not in (hidden, shown)
    assert [r["sessionId"] for r in during] == [shown]


async def test_a_turn_the_agent_started_runs_from_when_it_was_first_seen(
    paths, tmp_path, monkeypatch
):
    monkeypatch.setattr(daemon_module, "OWN_TURN_POLL", 0.01)
    transcript = tmp_path / "t.jsonl"
    write(transcript, user("launch"), assistant("stop", "launched"))
    async with running_daemon(paths, OwnTurnAdapter(transcript)):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        before = time.time()
        write(transcript, async_result("SleepyProbe"))
        await until(lambda: _has(paths, sid), "the agent's turn to run")
        first = await running(paths)
        await asyncio.sleep(0.05)
        again = await running(paths)
        write(transcript, assistant("stop", "got it"))
        await until(lambda: _gone(paths, sid), "the agent's turn to end")
    (row,) = first
    assert (row["sessionId"], row["agent"]) == (sid, "fake")
    assert before <= row["startedAt"] <= time.time()
    assert again == first


async def _gone(paths, sid) -> bool:
    return not await _has(paths, sid)
