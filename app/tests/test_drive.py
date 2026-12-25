"""Drive a session hage drives: prompt, steer, interrupt and stop (#158, decided in #145).

A Send during a turn never waits for a turn: it steers where the agent can, else it queues
or interrupts, by the agent's declared fact, and says which. Interrupt gives back the
prompts an agent queued and never ran.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, FakeAgentSession, call, running_daemon
from test_turn_index import FileAdapter, calls, ends, said, write

from hage import turns as turn_index
from hage.adapters.base import Discovered, OperationUnavailable, SteerResult
from hage.cli import RemoteError, _print_activity
from hage.daemon import ClientGone, Daemon, _move_max_hops_settings
from hage.extensions.pi import hook as pi_hook
from hage.inference import Inference
from hage.jsonrpc import UNAVAILABLE
from hage.paths import Paths


async def bounded(awaitable, seconds: float = 2.0):
    return await asyncio.wait_for(awaitable, seconds)


async def until(check, what: str) -> None:
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


async def row(paths: Paths, sid: str) -> dict:
    listed = await call(paths, "session.list", {"tempCwd": "show"})
    return next(r for r in listed["sessions"] if r["sessionId"] == sid)


async def session(paths: Paths, adapter: FakeAdapter) -> tuple[str, FakeAgentSession]:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    return created["sessionId"], adapter.created[-1]


async def running(paths: Paths, agent: FakeAgentSession, sid: str) -> asyncio.Future[str]:
    """Start a turn that stays open, without waiting for it."""
    turn = agent.hold_turn()
    sent = await call(paths, "session.prompt", {"sessionId": sid, "text": "one", "wait": False})
    assert sent["sent"] == "started"
    await until(lambda: agent.prompts[-1:] == ["one"], "first prompt sent")
    return turn


class InterruptibleSession(FakeAgentSession):
    """An interrupt ends the turn in flight, as `session/cancel` does."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.in_flight: list[asyncio.Future[str]] = []

    async def prompt(self, text: str) -> str:
        if self.held:
            self.in_flight.append(self.held[0])
        return await super().prompt(text)

    async def cancel(self) -> None:
        self.cancelled = True
        for turn in self.in_flight:
            if not turn.done():
                turn.set_result("cancelled")


class SteeringSession(InterruptibleSession):
    """claude: a true steer over ACP, where the agent offers one."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.steers: list[str] = []
        self.steer_answer: SteerResult | None = "injected"

    @property
    def can_steer(self) -> bool:
        return self.steer_answer is not None

    async def steer(self, text: str) -> SteerResult:
        if self.steer_answer == "injected":
            self.steers.append(text)
        return self.steer_answer


class Interrupting(FakeAdapter):
    send_during_turn = "interrupt"
    session_class: type[FakeAgentSession] = InterruptibleSession

    async def create_session(self, **kwargs) -> FakeAgentSession:
        made = await super().create_session(**kwargs)
        session = self.session_class(
            made.agent_session_id, made.capabilities, made._on_update, made._on_permission
        )
        session.held = made.held
        self.created[-1] = session
        return session


class SteeringAdapter(Interrupting):
    session_class = SteeringSession


class SteeringQueueAdapter(SteeringAdapter):
    """A queue agent that steers: a Send it does not steer is queued as the next turn."""

    send_during_turn = "queue"


class RaisingSteerSession(SteeringSession):
    """codex: a steer that waits for the turn id raises when the session stops first."""

    async def steer(self, text: str) -> SteerResult:
        raise OperationUnavailable("the session was stopped")


class RaisingSteerAdapter(Interrupting):
    session_class = RaisingSteerSession


class Queueing(FakeAdapter):
    """agy: a message sent during a turn is queued as the next turn."""

    send_during_turn = "queue"


# -- the turn flag ------------------------------------------------------------


async def test_a_driven_session_says_whether_a_turn_runs(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)
    assert (await row(paths, sid))["turn"] == "idle"

    turn = await running(paths, agent, sid)
    assert (await row(paths, sid))["turn"] == "running"

    turn.set_result("end_turn")
    await until(lambda: not daemon.live[sid].turns, "turn ended")
    assert (await row(paths, sid))["turn"] == "idle"


async def test_a_session_hage_does_not_drive_has_no_turn_flag(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})
    assert (await row(paths, sid))["turn"] is None


async def test_a_prompt_that_does_not_wait_returns_when_the_turn_starts(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)
    turn = await running(paths, agent, sid)
    assert daemon.live[sid].turns
    turn.set_result("end_turn")


async def test_a_prompt_to_an_exited_session_resumes_it_without_waiting(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, _ = await session(paths, adapter)
    await call(paths, "session.stop", {"sessionId": sid})
    sent = await call(paths, "session.prompt", {"sessionId": sid, "text": "back", "wait": False})
    assert (sent["sent"], sent["resumed"]) == ("started", True)
    await until(lambda: adapter.resumed and adapter.resumed[-1].prompts == ["back"], "prompted")


async def test_stop_keeps_the_session(daemon: Daemon, paths: Paths, adapter: FakeAdapter):
    sid, agent = await session(paths, adapter)
    turn = await running(paths, agent, sid)
    stopped = await call(paths, "session.stop", {"sessionId": sid})
    assert stopped["liveness"] == "exited-clean"
    assert (await row(paths, sid))["liveness"] == "exited-clean"
    turn.cancel()


# -- a Send during a turn ------------------------------------------------------


async def test_a_steer_joins_the_running_turn_and_is_no_turn(paths: Paths):
    adapter = SteeringAdapter()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        assert (await row(paths, sid))["duringTurn"] == "steer"
        turn = await running(paths, agent, sid)
        seen: list[dict] = []
        watching = asyncio.create_task(
            call(
                paths,
                "session.watch",
                {"sessionId": sid, "replay": False, "follow": True},
                on_notification=lambda m, p: seen.append(p),
            )
        )
        await asyncio.sleep(0.05)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "also"}))

        assert sent["sent"] == "steered"
        assert agent.steers == ["also"] and agent.prompts == ["one"]
        assert len(d.live[sid].turns) == 1
        await until(
            lambda: any(u["update"].get("provenance") == "steering" for u in seen),
            "the steer is shown",
        )
        steer = next(u["update"] for u in seen if u["update"].get("provenance") == "steering")
        assert (steer["sessionUpdate"], steer["content"]["text"]) == ("user_message_chunk", "also")
        turn.set_result("end_turn")
        watching.cancel()


async def test_a_steer_after_the_turn_ended_starts_a_turn(paths: Paths):
    adapter = SteeringAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        turn = await running(paths, agent, sid)
        agent.steer_answer = "idle"

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "next"}))

        assert sent["sent"] == "started"
        assert agent.prompts == ["one", "next"]
        turn.set_result("end_turn")


async def test_an_idle_steer_on_a_queue_agent_starts_the_prompt_at_once(paths: Paths):
    adapter = SteeringQueueAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        turn = await running(paths, agent, sid)
        agent.steer_answer = "idle"

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "next"}))

        assert sent["sent"] == "started"
        assert agent.prompts == ["one", "next"]
        assert not agent.cancelled
        turn.set_result("end_turn")


async def test_a_refused_steer_on_an_interrupt_agent_interrupts_then_sends(paths: Paths):
    """claude's refused steer: never a plain prompt into the running turn (#1172)."""
    adapter = SteeringAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        agent.steer_answer = "refused"
        first = await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "instead"}))

        assert sent["sent"] == "interrupted"
        assert await first == "cancelled"
        assert agent.prompts == ["one", "instead"]


async def test_a_refused_steer_on_a_queue_agent_queues_behind_the_turn(paths: Paths):
    adapter = SteeringQueueAdapter()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        agent.steer_answer = "refused"
        first = await running(paths, agent, sid)
        second = agent.hold_turn()

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))

        assert sent["sent"] == "queued"
        assert not agent.cancelled
        assert len(d.live[sid].turns) == 2
        first.set_result("end_turn")
        second.set_result("end_turn")


async def test_a_steer_that_raises_restores_the_turn_cycle_and_fails_the_prompt(paths: Paths):
    adapter = RaisingSteerAdapter()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        turn = await running(paths, agent, sid)
        assert d.live[sid].cycle == "running"

        with pytest.raises(RemoteError, match="the session was stopped") as failed:
            await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "early"}))

        assert failed.value.code == UNAVAILABLE
        assert d.live[sid].cycle == "running"
        turn.set_result("end_turn")


async def test_with_no_steer_offered_a_send_interrupts_then_sends(paths: Paths):
    """claude without `_session/steering`: never a plain mid-turn prompt, which can fold."""
    adapter = SteeringAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        agent.steer_answer = None
        assert (await row(paths, sid))["duringTurn"] == "interrupt"
        turn = await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "instead"}))

        assert sent["sent"] == "interrupted"
        assert await turn == "cancelled"
        assert agent.prompts == ["one", "instead"]


async def test_omp_interrupts_the_turn_then_sends(paths: Paths):
    adapter = Interrupting()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        assert (await row(paths, sid))["duringTurn"] == "interrupt"
        first = await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))

        assert sent["sent"] == "interrupted"
        assert await first == "cancelled"
        assert agent.prompts == ["one", "two"]


async def test_agy_queues_a_send_as_the_next_turn_and_returns_at_once(paths: Paths):
    adapter = Queueing()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        assert (await row(paths, sid))["duringTurn"] == "queue"
        first = await running(paths, agent, sid)
        second = agent.hold_turn()

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))

        assert sent["sent"] == "queued"
        assert len(d.live[sid].turns) == 2
        first.set_result("end_turn")
        second.set_result("end_turn")


class RefusedSession(FakeAgentSession):
    """A plan refusal: the turn fails with the agent's text, and the agent sends no reply."""

    async def prompt(self, text: str) -> str:
        self.prompts.append(text)
        if self.held:
            await self.held.pop(0)
        raise OperationUnavailable("Upgrade your plan to continue")


class Refusing(FakeAdapter):
    async def create_session(self, **kwargs) -> FakeAgentSession:
        made = await super().create_session(**kwargs)
        session = RefusedSession(
            made.agent_session_id, made.capabilities, made._on_update, made._on_permission
        )
        self.created[-1] = session
        return session


async def refused_first_turn(paths: Paths, adapter: Refusing, d: Daemon) -> str:
    sid, _ = await session(paths, adapter)
    await call(paths, "session.prompt", {"sessionId": sid, "text": "Reply with OK", "wait": False})
    await until(lambda: not d.live[sid].turns, "refused turn ended")
    return sid


async def awaited_decided(d: Daemon, sid: str) -> None:
    """An errored turn is awaited for its store until its deadline (#898). The test shortens it."""
    for _ in range(300):
        if not d._awaited_turns(sid):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("an errored turn is still awaited")


async def turn_end_work_done(d: Daemon) -> None:
    await asyncio.gather(*list(d._turn_end_scans))
    await d.feed.drain()
    await d.extensions.drain()


async def refusal_decided(paths: Paths, sid: str) -> None:
    """A refused turn is open while its ACP end is polled for a store; wait until the poll gives
    up and it is refused (#897). The poll's wait is shortened by the test."""
    for _ in range(300):
        entries = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
        if not any(e["open"] for e in entries):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the refused turn is still open")


async def test_a_refused_first_turn_reads_its_prompt_and_error_with_no_transcript(
    paths: Paths,
) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        read = await call(paths, "session.read", {"sessionId": sid})
        again = await call(paths, "session.read", {"sessionId": sid})
    [started, ended] = read["updates"]
    assert started["sessionUpdate"] == "turn_started"
    assert started["prompt"] == "Reply with OK"
    assert ended["sessionUpdate"] == "turn_ended"
    assert ended["error"] == "Upgrade your plan to continue"
    assert read["journal"] is True
    assert again["updates"] == []


async def test_a_refused_first_turn_is_an_activity_entry_with_its_error(
    paths: Paths, capsys
) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        got = await call(paths, "session.activity", {"sessionId": sid})
    [entry] = got["entries"]
    assert entry["endReason"] == "error"
    assert entry["request"] == "Reply with OK"
    assert entry["error"] == "Upgrade your plan to continue"
    _print_activity(got)
    out = capsys.readouterr().out
    assert "  asked: Reply with OK\n" in out
    assert "  error: Upgrade your plan to continue\n" in out


async def test_a_refused_turn_with_no_stated_origin_is_an_unknown_source_not_a_human_one(
    paths: Paths,
) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        got = await call(paths, "session.activity", {"sessionId": sid})
    [entry] = got["entries"]
    assert entry["origin"] == "unknown"
    assert entry["source"] == "unknown"


async def test_a_journal_read_looks_for_the_store_and_the_journal_off_the_loop(
    paths: Paths, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.READ_PATH_MISS_SECONDS", 0.0)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    loop = threading.get_ident()
    looked: list[int] = []
    adapter.read_path_for = lambda chat: (looked.append(threading.get_ident()), None)[1]
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        real_read = d.journal.entries
        journal_threads: list[int] = []

        def counted(*args, **kwargs):
            journal_threads.append(threading.get_ident())
            return real_read(*args, **kwargs)

        d.journal.entries = counted
        await turn_end_work_done(d)
        looked.clear()
        await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.activity", {"sessionId": sid})
    assert looked, "the store lookup ran"
    assert journal_threads, "the journal was read"
    assert loop not in looked and loop not in journal_threads


async def test_a_missed_store_is_not_looked_for_again_on_every_journal_read(
    paths: Paths, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    looked: list[str] = []
    adapter.read_path_for = lambda chat: looked.append(chat) and None
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await turn_end_work_done(d)
        looked.clear()
        await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.activity", {"sessionId": sid})
    assert len(looked) <= 1


async def test_a_store_that_appears_after_a_journal_read_is_read_from_its_start(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.READ_PATH_MISS_SECONDS", 0.0)
    adapter = Refusing()
    store = tmp_path / "store.db"
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await call(paths, "session.read", {"sessionId": sid})
        store.write_text("store")
        adapter.records[str(store)] = [
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "one"}},
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "two"}},
        ]
        after = await call(paths, "session.read", {"sessionId": sid})
    assert after["journal"] is False
    assert "turn_started" not in [u["sessionUpdate"] for u in after["updates"]]
    assert [u["content"]["text"] for u in after["updates"] if "content" in u] == ["one", "two"]


async def test_a_journal_read_cut_inside_a_refused_turn_shows_its_end_when_the_store_appears(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.READ_PATH_MISS_SECONDS", 0.0)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    store = tmp_path / "store.db"
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter)
        prompt = "p" * 2_000
        await call(paths, "session.prompt", {"sessionId": sid, "text": prompt, "wait": False})
        await until(lambda: not d.live[sid].turns, "refused turn ended")
        await refusal_decided(paths, sid)
        cut = await call(paths, "session.read", {"sessionId": sid, "budget": 100})
        store.write_text("store")
        adapter.records[str(store)] = [
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "stored"}}
        ]
        after = await call(paths, "session.read", {"sessionId": sid})
    assert cut["journal"] is True and cut["truncated"] is True
    assert [u["sessionUpdate"] for u in cut["updates"]] == ["turn_started"]
    assert after["journal"] is False
    assert [u.get("error") for u in after["updates"] if u["sessionUpdate"] == "turn_ended"] == [
        "Upgrade your plan to continue"
    ]
    assert [u["content"]["text"] for u in after["updates"] if "content" in u] == ["stored"]


async def test_a_journal_read_inside_an_open_turn_shows_its_refused_end_when_the_store_appears(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.READ_PATH_MISS_SECONDS", 0.0)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    store = tmp_path / "store.db"
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        turn = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "prompt sent")
        during = await call(paths, "session.read", {"sessionId": sid})
        turn.set_result("end_turn")
        await until(lambda: not d.live[sid].turns, "refused turn ended")
        await refusal_decided(paths, sid)
        store.write_text("store")
        adapter.records[str(store)] = [
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "stored"}}
        ]
        after = await call(paths, "session.read", {"sessionId": sid})
    assert during["journal"] is True and during["truncated"] is False
    assert "turn_ended" not in [u["sessionUpdate"] for u in during["updates"]]
    assert after["journal"] is False
    assert [u.get("error") for u in after["updates"] if u["sessionUpdate"] == "turn_ended"] == [
        "Upgrade your plan to continue"
    ]
    assert [u["content"]["text"] for u in after["updates"] if "content" in u] == ["stored"]


async def test_a_zero_byte_store_is_the_journal_record(paths: Paths, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    store = tmp_path / "store.db"
    store.write_bytes(b"")
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await refusal_decided(paths, sid)
        read = await call(paths, "session.read", {"sessionId": sid})
        got = await call(paths, "session.activity", {"sessionId": sid})
    assert read["journal"] is True
    assert read["updates"][-1]["error"] == "Upgrade your plan to continue"
    assert got["entries"][0]["endReason"] == "error"


async def test_a_refused_turns_range_is_its_journal_entries(paths: Paths) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        [entry] = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
        rng = await call(
            paths,
            "session.range",
            {"sessionId": sid, "start": entry["startOffset"], "end": entry["endOffset"]},
        )
    assert [u["sessionUpdate"] for u in rng["updates"]] == ["turn_started", "turn_ended"]
    assert rng["updates"][-1]["error"] == "Upgrade your plan to continue"


async def test_a_journal_turn_still_running_is_ranged_to_its_end(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        turn = await running(paths, agent, sid)
        [entry] = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
        rng = await call(
            paths, "session.range", {"sessionId": sid, "start": entry["startOffset"], "end": None}
        )
        turn.set_result("end_turn")
    assert entry["open"] is True
    assert rng["updates"][0]["sessionUpdate"] == "turn_started"


async def test_a_journal_is_parsed_again_only_when_it_changed(paths: Paths) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await call(paths, "session.read", {"sessionId": sid})
        parsed: list[str] = []
        load = d.journal._load

        def counted(session_id: str):
            parsed.append(session_id)
            return load(session_id)

        d.journal._load = counted
        await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.read", {"sessionId": sid})
    assert parsed == []


class Summaries:
    """A model that is asked for nothing: a refused turn has no transcript to summarise."""

    def complete(self, system: str, user: str) -> str:
        raise AssertionError("no transcript text is asked of the model")


async def test_a_whole_session_read_of_a_journal_only_session_is_not_a_refusal(
    paths: Paths,
) -> None:
    adapter = Refusing()
    async with running_daemon(paths, adapter, inference=Inference(Summaries())) as d:
        sid = await refused_first_turn(paths, adapter, d)
        read = await call(paths, "session.activity.read", {"sessionId": sid})
    assert read["sessionId"] == sid
    assert read["estimate"]["calls"] == 0
    assert read["read"] is None


async def test_a_store_written_after_a_read_found_none_is_read_and_not_the_journal(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.READ_PATH_MISS_SECONDS", 0.0)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = Refusing()
    store = tmp_path / "store.db"
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await refusal_decided(paths, sid)
        first = await call(paths, "session.read", {"sessionId": sid})
        store.write_text("store")
        adapter.records[str(store)] = [
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "stored"}}
        ]
        second = await call(paths, "session.read", {"sessionId": sid, "rewind": True})
    assert first["journal"] is True
    assert second["journal"] is False
    assert [u["sessionUpdate"] for u in second["updates"]] == [
        "turn_started",
        "turn_ended",
        "agent_message_chunk",
    ]


async def test_a_failed_turn_keeps_the_error_text_on_its_journal_end(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        turn = await running(paths, agent, sid)
        turn.set_exception(OperationUnavailable("Upgrade your plan to continue"))
        await until(lambda: not d.live[sid].turns, "turn ended")
        ends = [
            e["update"]
            for e in d.journal.read(sid).entries
            if e["update"].get("sessionUpdate") == "turn_ended"
        ]
    assert ends[-1]["outcome"] == "unknown"
    assert ends[-1]["error"] == "Upgrade your plan to continue"


async def test_a_turn_that_fails_after_its_waiter_left_is_not_logged_twice(paths: Paths, caplog):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        turn = agent.hold_turn()
        waiting = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        )
        await until(lambda: agent.prompts[-1:] == ["one"], "prompt sent")
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await asyncio.sleep(0.05)
        turn.set_exception(ConnectionError("Connection closed"))
        await until(lambda: not d.live[sid].turns, "turn ended")
        await asyncio.sleep(0.05)
    assert [r.getMessage() for r in caplog.records if r.name == "asyncio"] == []


# -- Interrupt -----------------------------------------------------------------


async def test_an_interrupt_gives_back_the_prompts_that_never_ran(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)

    async def cancel() -> list[str]:
        agent.cancelled = True
        return ["queued one", "queued two"]

    agent.cancel = cancel
    turn = await running(paths, agent, sid)

    stopped = await call(paths, "session.cancel", {"sessionId": sid})

    assert stopped["notSent"] == ["queued one", "queued two"]
    turn.set_result("cancelled")


async def test_an_interrupt_with_nothing_queued_gives_back_nothing(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)
    turn = await running(paths, agent, sid)
    assert (await call(paths, "session.cancel", {"sessionId": sid}))["notSent"] == []
    turn.set_result("cancelled")


# -- omp: a true steer through hage's extension --------------------------------


class ExtensionSteering(Interrupting):
    """omp: the extension in the agent's own process holds a connection to the daemon."""

    steers_through_extension = True
    hook = pi_hook.PiHook()


class Extension:
    """The hage extension's side of its held connection."""

    def __init__(self, answer: str | None) -> None:
        self.answer = answer
        self.steers: list[str] = []
        self.writer: asyncio.StreamWriter | None = None
        self.reading: asyncio.Task | None = None

    async def hold(self, paths: Paths, agent_session_id: str) -> None:
        reader, self.writer = await asyncio.open_unix_connection(str(paths.socket))
        self.writer.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "hook.permission",
                        "params": {
                            "agent": "fake",
                            "event": "session_start",
                            "payload": {"sessionId": agent_session_id, "cwd": "/tmp", "pid": 4242},
                        },
                    }
                )
                + "\n"
            ).encode()
        )
        self.reading = asyncio.create_task(self._read(reader))

    async def _read(self, reader: asyncio.StreamReader) -> None:
        async for line in reader:
            message = json.loads(line)
            if message.get("method") != "session.steer" or self.answer is None:
                continue
            self.steers.append(message["params"]["text"])
            assert self.writer is not None
            self.writer.write(
                (
                    json.dumps(
                        {"jsonrpc": "2.0", "id": message["id"], "result": {"outcome": self.answer}}
                    )
                    + "\n"
                ).encode()
            )

    def close(self) -> None:
        if self.reading:
            self.reading.cancel()
        if self.writer:
            self.writer.close()


async def held(d: Daemon, sid: str) -> None:
    await until(lambda: sid in d.held_pids, "the extension holds its connection")


async def test_omp_steers_through_its_extension(paths: Paths):
    adapter = ExtensionSteering()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        extension = Extension("queued")
        await extension.hold(paths, agent.agent_session_id)
        await held(d, sid)
        assert (await row(paths, sid))["duringTurn"] == "steer"
        turn = await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "also"}))

        assert sent["sent"] == "steered"
        assert extension.steers == ["also"]
        assert agent.prompts == ["one"] and not agent.cancelled
        assert any(u["update"].get("provenance") == "steering" for u in d.journal.read(sid).entries)
        turn.set_result("end_turn")
        extension.close()


async def test_omp_idle_under_its_extension_gets_a_prompt(paths: Paths):
    """An idle steer would start a run ACP never shows."""
    adapter = ExtensionSteering()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        extension = Extension("idle")
        await extension.hold(paths, agent.agent_session_id)
        await held(d, sid)
        turn = await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "next"}))

        assert sent["sent"] == "started"
        assert agent.prompts == ["one", "next"]
        turn.set_result("end_turn")
        extension.close()


async def test_an_extension_that_does_not_answer_falls_back_to_interrupt(paths: Paths):
    """An extension installed before #158 does not know `session.steer`."""
    adapter = ExtensionSteering()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        extension = Extension(None)
        await extension.hold(paths, agent.agent_session_id)
        await held(d, sid)
        await running(paths, agent, sid)

        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}), 6)

        assert sent["sent"] == "interrupted"
        assert agent.cancelled
        extension.close()


async def test_a_steer_down_a_closed_extension_connection_still_answers_the_caller(paths: Paths):
    adapter = ExtensionSteering()
    async with running_daemon(paths, adapter) as d:
        sid, agent = await session(paths, adapter)
        extension = Extension("queued")
        await extension.hold(paths, agent.agent_session_id)
        await held(d, sid)
        await running(paths, agent, sid)

        # The extension's connection has closed, but the daemon has not dropped it yet.
        async def gone(payload: bytes) -> None:
            raise ClientGone(gone)

        d._held_sends[sid] = gone
        sent = await bounded(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))

        assert sent["sent"] == "interrupted"
        extension.close()


async def test_an_extension_that_says_hello_before_the_session_is_bound_joins_it(paths: Paths):
    """omp's extension starts with `session/new`, before hage has the agent's session id."""
    adapter = ExtensionSteering()
    gate: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    made = adapter.create_session

    async def slow_create(**kwargs):
        agent = await made(**kwargs)
        await gate
        return agent

    adapter.create_session = slow_create
    async with running_daemon(paths, adapter) as d:
        creating = asyncio.create_task(call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))
        await until(lambda: adapter.created, "the agent started")
        extension = Extension("queued")
        await extension.hold(paths, adapter.created[-1].agent_session_id)
        await asyncio.sleep(0.05)
        gate.set_result(None)
        sid = (await bounded(creating))["sessionId"]

        await held(d, sid)
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert [r["sessionId"] for r in rows] == [sid]
        extension.close()


# -- who sent a prompt (#757) -------------------------------------------------


async def drive_on(paths: Paths) -> None:
    await call(paths, "settings.set", {"agentAccess": {"drive": True}})


async def prompt_from(paths: Paths, target: str, text: str, caller_agent: str | None):
    """A prompt as the CLI sends it: from an agent shell when `caller_agent` is set."""
    env = {} if caller_agent is None else {"FAKE_SESSION_ID": caller_agent}
    return await call(
        paths, "session.prompt", {"sessionId": target, "text": text, "wait": False, "env": env}
    )


async def test_a_prompt_from_the_human_records_no_sender(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        sid, agent = await session(paths, adapter)
        turn = agent.hold_turn()
        await prompt_from(paths, sid, "one", None)
        assert d.extension_turn(sid)["source"] == "hage"
        assert d.extension_turn(sid)["sender"] is None
        assert d.extension_turn(sid)["hop"] == 0
        turn.set_result("end_turn")


async def test_a_drive_prompt_from_an_agent_records_it_as_sender_at_hop_one(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        caller_sid, caller = await session(paths, adapter)
        target_sid, target = await session(paths, adapter)
        caller.hold_turn()
        await prompt_from(paths, caller_sid, "start", None)

        target.hold_turn()
        sent = await prompt_from(paths, target_sid, "hi", caller.agent_session_id)

        assert sent["sent"] == "started"
        turn = d.extension_turn(target_sid)
        assert (turn["source"], turn["extension"], turn["sender"], turn["hop"]) == (
            "session",
            None,
            caller_sid,
            1,
        )


async def test_a_drive_loop_stops_at_the_hop_limit_and_the_human_starts_again(paths: Paths):
    """Each prompt takes the hop of the caller's running turn plus one, so the loop climbs one
    hop a step. The prompt at the default `maxHops` (10) is refused and sends nothing; the
    human's prompt is not refused and starts at hop 0."""
    adapter = Interrupting()
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        a_sid, a = await session(paths, adapter)
        b_sid, b = await session(paths, adapter)
        agents = {a_sid: a, b_sid: b}
        a.hold_turn()
        await prompt_from(paths, a_sid, "start", None)

        sender, target = a_sid, b_sid
        hops = []
        for step in range(9):
            agents[target].hold_turn()
            sent = await prompt_from(paths, target, f"step {step}", agents[sender].agent_session_id)
            assert sent["sent"] in ("started", "interrupted")
            turn = d.extension_turn(target)
            assert turn["sender"] == sender
            hops.append(turn["hop"])
            sender, target = target, sender
        assert hops == list(range(1, 10))

        sent_before = list(agents[target].prompts)
        with pytest.raises(RemoteError, match="too many agent hops since the user last prompted"):
            await prompt_from(paths, target, "step 9", agents[sender].agent_session_id)
        assert agents[target].prompts == sent_before

        agents[target].hold_turn()
        await prompt_from(paths, target, "from the human", None)
        assert d.extension_turn(target)["hop"] == 0


async def test_the_hop_limit_is_a_core_setting_that_drive_reads(paths: Paths):
    adapter = Interrupting()
    async with running_daemon(paths, adapter):
        await drive_on(paths)
        assert (await call(paths, "settings.get", {}))["maxHops"] == 10
        with pytest.raises(RemoteError):
            await call(paths, "settings.set", {"maxHops": 1})
        await call(paths, "settings.set", {"maxHops": 3})
        a_sid, a = await session(paths, adapter)
        b_sid, b = await session(paths, adapter)
        a.hold_turn()
        await prompt_from(paths, a_sid, "start", None)
        b.hold_turn()
        await prompt_from(paths, b_sid, "hop one", a.agent_session_id)
        a.hold_turn()
        await prompt_from(paths, a_sid, "hop two", b.agent_session_id)
        b.hold_turn()
        with pytest.raises(RemoteError, match="too many agent hops"):
            await prompt_from(paths, b_sid, "hop three", a.agent_session_id)


async def test_a_drive_prompt_held_for_an_update_keeps_its_sender(paths: Paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        caller_sid, caller = await session(paths, adapter)
        target_sid, target = await session(paths, adapter)
        await call(paths, "update.begin", {})
        sent = await prompt_from(paths, target_sid, "later", caller.agent_session_id)
        assert sent["sent"] == "held"

        target.hold_turn()
        await call(paths, "update.end", {})
        await until(lambda: target.prompts == ["later"], "held prompt sent")
        turn = d.extension_turn(target_sid)
        assert (turn["sender"], turn["hop"]) == (caller_sid, 1)


async def test_a_drive_prompt_from_a_session_whose_turn_the_human_started_is_at_hop_one(
    paths: Paths,
):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        caller_sid, caller = await session(paths, adapter)
        target_sid, target = await session(paths, adapter)
        caller.hold_turn()
        await prompt_from(paths, caller_sid, "start", None)
        assert (d.extension_turn(caller_sid)["source"], d.extension_turn(caller_sid)["hop"]) == (
            "hage",
            0,
        )

        target.hold_turn()
        await prompt_from(paths, target_sid, "hi", caller.agent_session_id)
        assert d.extension_turn(target_sid)["hop"] == 1


async def test_a_drive_turn_from_an_agent_is_a_session_turn_at_its_start_and_its_end(paths: Paths):
    adapter = FakeAdapter()
    told: list[tuple[str, str]] = []
    async with running_daemon(paths, adapter) as d:
        await drive_on(paths)
        caller_sid, caller = await session(paths, adapter)
        target_sid, target = await session(paths, adapter)
        caller.hold_turn()
        await prompt_from(paths, caller_sid, "start", None)
        tell = d._tell_turn

        def record(event: str, payload: dict) -> None:
            if payload["sessionId"] == target_sid:
                told.append((event, payload["source"]))
            tell(event, payload)

        d._tell_turn = record
        turn = target.hold_turn()
        await prompt_from(paths, target_sid, "hi", caller.agent_session_id)
        turn.set_result("end_turn")
        await until(lambda: len(told) == 2, "the turn's start and end are told")
    assert told == [("turn.started", "session"), ("turn.ended", "session")]


def test_a_max_hops_the_agent_messages_extension_kept_moves_to_the_core_setting_once(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"extensions": {"agent-messages": {"maxHops": 4, "defaultOn": True}}})
    )
    _move_max_hops_settings(path)
    moved = {"maxHops": 4, "extensions": {"agent-messages": {"defaultOn": True}}}
    assert json.loads(path.read_text()) == moved
    _move_max_hops_settings(path)
    assert json.loads(path.read_text()) == moved


def test_a_max_hops_already_in_core_wins_over_the_extension_one(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"maxHops": 6, "extensions": {"agent-messages": {"maxHops": 4}}}))
    _move_max_hops_settings(path)
    assert json.loads(path.read_text()) == {"maxHops": 6, "extensions": {"agent-messages": {}}}


class MixedSession(FakeAgentSession):
    """A stored turn writes its records to the store; a refused turn writes none."""

    async def prompt(self, text: str) -> str:
        self.prompts.append(text)
        if text.startswith("refuse"):
            raise OperationUnavailable("Upgrade your plan to continue")
        if text.startswith("fail"):
            now = time.time()
            stamped = [{**u, "_meta": {"timestamp": now}} for u in (said(text), calls())]
            write(Path(self.store), *stamped)
            raise OperationUnavailable("the turn broke")
        write(Path(self.store), said(text), calls(), ends())
        return "end_turn"


class Mixed(FileAdapter):
    """A chat store that holds some turns of a session, and no record of its refused turns."""

    def __init__(self, store: Path) -> None:
        super().__init__()
        self.store = store
        self.read_path_for = lambda chat: str(store)

    def journal_position(self, path: str) -> int | None:
        return os.path.getsize(path) if os.path.exists(path) else 0

    async def create_session(self, **kwargs) -> FakeAgentSession:
        made = await super().create_session(**kwargs)
        session = MixedSession(
            made.agent_session_id, made.capabilities, made._on_update, made._on_permission
        )
        session.store = self.store
        self.created[-1] = session
        return session


async def store_one_refused_store(paths: Paths, store: Path, adapter: Mixed, d: Daemon) -> str:
    sid, _ = await session(paths, adapter)
    for text in ("one", "refuse two", "three"):
        await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
        await until(lambda: not d.live[sid].turns, f"{text} ended")
    return sid


def mixed(tmp_path: Path) -> Mixed:
    store = tmp_path / "chat.jsonl"
    store.touch()
    return Mixed(store)


class Transcripted(Mixed):
    """A session with a transcript: hage drives it and reads its records from the file."""

    async def resume_session(self, **kwargs) -> FakeAgentSession:
        made = await super().resume_session(**kwargs)
        session = MixedSession(
            made.agent_session_id, made.capabilities, made._on_update, made._on_permission
        )
        session.store = self.store
        return session


def discovered_transcript(store: Path) -> Transcripted:
    """A chat that is discovered with its transcript: the store is the transcript."""
    store.touch()
    adapter = Transcripted(store)
    adapter.on_disk = [
        Discovered(
            agent_session_id="a-1", path=str(store), cwd="/work", last_activity_at=time.time()
        )
    ]
    return adapter


def no_turn_sweep(monkeypatch) -> None:
    """The index's background sweep would scan the chat too: the read under test scans by itself."""
    monkeypatch.setattr(turn_index.TurnIndex, "sweep", lambda self, targets, live: None)


async def discovered_id(paths: Paths) -> str:
    await call(paths, "session.discover")
    [row] = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return row["sessionId"]


async def test_a_stored_turn_is_in_the_activity_right_after_its_prompt_returns(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        got = await call(paths, "session.activity", {"sessionId": sid})
    assert [e["endReason"] for e in got["entries"]] == ["completed"]


async def test_a_stored_turn_is_in_the_read_right_after_its_prompt_returns(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        read = await call(paths, "session.read", {"sessionId": sid})
    assert [u["sessionUpdate"] for u in read["updates"]] == [
        "user_message_chunk",
        "tool_call",
        "turn_end",
    ]


async def test_an_errored_turn_with_stored_records_is_one_entry_right_after_its_prompt(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        with pytest.raises(RemoteError):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "fail two"})
        got = await call(paths, "session.activity", {"sessionId": sid})
    assert len(got["entries"]) == 1
    assert not any(e.get("journal") for e in got["entries"])


async def test_an_errored_transcript_turn_with_no_end_record_is_ended_at_its_acp_end(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        with pytest.raises(RemoteError):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "fail two"})
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
    assert [e["endReason"] for e in entries] == ["error"]


async def test_an_errored_turn_that_writes_nothing_does_not_end_an_older_open_turn(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)

    async def completed_without_end_or_refused(self, text: str) -> str:
        self.prompts.append(text)
        if text.startswith("refuse"):
            raise OperationUnavailable("Upgrade your plan to continue")
        write(Path(self.store), said(text), calls())
        return "end_turn"

    monkeypatch.setattr(MixedSession, "prompt", completed_without_end_or_refused)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        with pytest.raises(RemoteError):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "refuse two"})
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
            if len(entries) == 2 and not entries[-1]["open"]:
                break
            await asyncio.sleep(0.01)
    assert [e["endReason"] for e in entries] == [None, "error"]


async def test_a_refused_transcript_turn_is_not_held_open_for_its_end_poll(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        with pytest.raises(RemoteError):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "refuse two"})
        entries = []
        for _ in range(200):
            entries = (await call(paths, "session.activity", {"sessionId": sid}))["entries"]
            if entries and not any(e["open"] for e in entries):
                break
            await asyncio.sleep(0.01)
    assert [e["open"] for e in entries] == [False]


async def test_a_completed_transcript_turn_with_no_end_record_is_left_to_its_transcript(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)

    async def prompt_without_end(self, text: str) -> str:
        self.prompts.append(text)
        write(Path(self.store), said(text), calls())
        return "end_turn"

    monkeypatch.setattr(MixedSession, "prompt", prompt_without_end)
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter) as d:
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        await asyncio.gather(*list(d._turn_end_scans))
        got = await call(paths, "session.activity", {"sessionId": sid})
    assert [e["endReason"] for e in got["entries"]] == [None]


async def test_the_scan_that_shows_a_turn_that_ended_runs_off_the_loop(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    scans: list[int] = []
    scan_file = turn_index.scan_transcript

    def recording(*args, **kwargs):
        scans.append(threading.get_ident())
        return scan_file(*args, **kwargs)

    monkeypatch.setattr(turn_index, "scan_transcript", recording)
    loop = threading.get_ident()
    adapter = discovered_transcript(tmp_path / "turns.jsonl")
    async with running_daemon(paths, adapter):
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        before = len(scans)
        await call(paths, "session.activity", {"sessionId": sid})
    assert len(scans) > before
    assert loop not in scans[before:]


async def test_a_read_is_not_returned_while_a_turn_end_noted_during_its_scan_is_uncovered(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    no_turn_sweep(monkeypatch)
    scan_file = turn_index.scan_transcript
    daemon: dict[str, Daemon] = {}
    armed = {"on": False}

    def scan_and_note(*args, **kwargs):
        done = scan_file(*args, **kwargs)
        if armed["on"]:
            armed["on"] = False
            daemon["d"].turns.note_end(sid)
        return done

    monkeypatch.setattr(turn_index, "scan_transcript", scan_and_note)
    path = tmp_path / "turns.jsonl"
    adapter = discovered_transcript(path)
    async with running_daemon(paths, adapter) as d:
        daemon["d"] = d
        sid = await discovered_id(paths)
        await call(paths, "session.activity", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        armed["on"] = True
        await d.turns.turns(sid, adapter, str(path), live=True)
        assert armed["on"] is False
        assert d.turns._ended_unread(sid) is False


async def test_a_refused_turn_between_stored_turns_is_read_in_its_place(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = mixed(tmp_path)
    async with running_daemon(paths, adapter) as d:
        sid = await store_one_refused_store(paths, adapter.store, adapter, d)
        await refusal_decided(paths, sid)
        read = await call(paths, "session.read", {"sessionId": sid})
    kinds = [
        (u["sessionUpdate"], u.get("prompt") or u.get("content", {}).get("text"))
        for u in read["updates"]
    ]
    assert kinds == [
        ("user_message_chunk", "one"),
        ("tool_call", None),
        ("turn_end", None),
        ("turn_started", "refuse two"),
        ("turn_ended", None),
        ("user_message_chunk", "three"),
        ("tool_call", None),
        ("turn_end", None),
    ]
    assert read["updates"][4]["error"] == "Upgrade your plan to continue"


async def test_a_refused_turn_between_stored_turns_is_an_activity_entry_in_its_place(
    paths: Paths, tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = mixed(tmp_path)
    async with running_daemon(paths, adapter) as d:
        sid = await store_one_refused_store(paths, adapter.store, adapter, d)
        await refusal_decided(paths, sid)
        got = await call(paths, "session.activity", {"sessionId": sid})
        older = await call(
            paths,
            "session.activity",
            {"sessionId": sid, "before": got["entries"][1]["startOffset"]},
        )
        rng = await call(
            paths,
            "session.range",
            {
                "sessionId": sid,
                "start": got["entries"][1]["startOffset"],
                "end": got["entries"][1]["endOffset"],
            },
        )
    assert [e["endReason"] for e in got["entries"]] == ["completed", "error", "completed"]
    assert [e["request"] for e in got["entries"]][1] == "refuse two"
    assert got["entries"][1]["error"] == "Upgrade your plan to continue"
    assert len(older["entries"]) == 1
    assert [u["sessionUpdate"] for u in rng["updates"]] == ["turn_started", "turn_ended"]
    _print_activity(got)
    assert "  error: Upgrade your plan to continue\n" in capsys.readouterr().out


async def test_a_refused_turn_at_the_end_is_read_once_then_only_what_follows(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = mixed(tmp_path)
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter)
        for text in ("one", "refuse two"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
            await until(lambda: not d.live[sid].turns, f"{text} ended")
        await refusal_decided(paths, sid)
        first = await call(paths, "session.read", {"sessionId": sid})
        again = await call(paths, "session.read", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "three", "wait": False})
        await until(lambda: not d.live[sid].turns, "three ended")
        after = await call(paths, "session.read", {"sessionId": sid})
    assert [u["sessionUpdate"] for u in first["updates"]][-2:] == ["turn_started", "turn_ended"]
    assert again["updates"] == []
    assert [u["sessionUpdate"] for u in after["updates"]] == [
        "user_message_chunk",
        "tool_call",
        "turn_end",
    ]


async def test_consecutive_refused_turns_keep_their_order_between_stored_turns(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = mixed(tmp_path)
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter)
        for text in ("one", "refuse a", "refuse b", "three"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
            await until(lambda: not d.live[sid].turns, f"{text} ended")
        await refusal_decided(paths, sid)
        read = await call(paths, "session.read", {"sessionId": sid})
        got = await call(paths, "session.activity", {"sessionId": sid, "limit": 4})
    prompts = [
        u.get("prompt") or u.get("content", {}).get("text")
        for u in read["updates"]
        if u["sessionUpdate"] in ("turn_started", "user_message_chunk")
    ]
    assert prompts == ["one", "refuse a", "refuse b", "three"]
    assert [e["endReason"] for e in got["entries"]] == ["completed", "error", "error", "completed"]
    assert [e["request"] for e in got["entries"]][1:3] == ["refuse a", "refuse b"]


async def test_an_errored_turn_with_stored_records_is_passed_once_by_the_reads(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    adapter = mixed(tmp_path)
    async with running_daemon(paths, adapter) as d:
        sid, _ = await session(paths, adapter)
        for text in ("one", "fail two"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
            await until(lambda: not d.live[sid].turns, f"{text} ended")
        for _ in range(300):
            turns = d.store.turns(sid)
            if len(turns) == 2 and turns[-1]["end_offset"] is not None:
                break
            await asyncio.sleep(0.01)
        await awaited_decided(d, sid)
        await call(paths, "session.read", {"sessionId": sid})
        looked: list[str] = []
        stored_turns = d.turns.turns

        async def counted(session_id, *args, **kwargs):
            looked.append(session_id)
            return await stored_turns(session_id, *args, **kwargs)

        d.turns.turns = counted
        await call(paths, "session.read", {"sessionId": sid})
    assert looked == []


class Asked:
    """A model that answers the Request and the line of a stored turn, and keeps what it was asked."""

    def __init__(self) -> None:
        self.users: list[str] = []

    def complete(self, system: str, user: str) -> str:
        self.users.append(user)
        return '{"request": "asked", "line": "line"}'


async def test_a_refused_turn_is_never_sent_to_the_model(paths: Paths, tmp_path) -> None:
    adapter = mixed(tmp_path)
    model = Asked()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        sid, _ = await session(paths, adapter)
        for text in ("one", "refuse two"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
            await until(lambda: not d.live[sid].turns, f"{text} ended")
        await call(paths, "session.activity", {"sessionId": sid})
        await d.history.drain()
        await call(paths, "session.activity", {"sessionId": sid})
    assert model.users
    assert not any("refuse two" in user for user in model.users)


async def test_a_mixed_session_reads_its_journal_off_the_loop(paths: Paths, tmp_path) -> None:
    adapter = mixed(tmp_path)
    loop = threading.get_ident()
    async with running_daemon(paths, adapter) as d:
        sid = await store_one_refused_store(paths, adapter.store, adapter, d)
        real_read, real_exists = d.journal.read, d.journal.exists
        threads: list[int] = []

        def counted(real):
            def wrapped(*args, **kwargs):
                threads.append(threading.get_ident())
                return real(*args, **kwargs)

            return wrapped

        d.journal.read = counted(real_read)
        d.journal.exists = counted(real_exists)
        await call(paths, "session.read", {"sessionId": sid, "rewind": True})
        await call(paths, "session.activity", {"sessionId": sid})
        d.journal.read, d.journal.exists = real_read, real_exists
    assert threads and loop not in threads
