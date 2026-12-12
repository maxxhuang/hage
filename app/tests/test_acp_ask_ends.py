"""An ACP ask ends when the agent stops waiting on it (#63, decided in #53).

Surface A: hage is the gate, but the agent can still leave the question. It exits, it
withdraws its request (`$/cancel_request`), or it ends the turn under the ask (omp, on a
second prompt). Each ends the ask as `ended-elsewhere` with `ended_by: nobody`, and a late
answer is refused.
"""

from __future__ import annotations

import asyncio

import pytest
from conftest import FakeAdapter, FakeAgentSession, call

from hage.cli import Client, RemoteError
from hage.daemon import Daemon
from hage.paths import Paths

OPTIONS = [
    {"optionId": "allow-once", "kind": "allow_once", "name": "Yes"},
    {"optionId": "reject", "kind": "reject_once", "name": "No"},
]


def ask(agent: FakeAgentSession, call_id: str = "t1") -> asyncio.Task:
    return asyncio.create_task(
        agent.request_permission(
            {
                "toolCallId": call_id,
                "kind": "execute",
                "title": "rm -rf .",
                "rawInput": {"command": "rm -rf ."},
            },
            OPTIONS,
        )
    )


async def pending(daemon: Daemon, count: int = 1) -> list:
    for _ in range(200):
        asks = daemon.store.pending_asks()
        if len(asks) >= count:
            return asks
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {count} pending asks")


async def bounded(awaitable, seconds: float = 2.0):
    return await asyncio.wait_for(awaitable, seconds)


async def until(check, what: str) -> None:
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


async def session(paths: Paths, adapter: FakeAdapter) -> tuple[str, FakeAgentSession]:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    return created["sessionId"], adapter.created[-1]


async def test_an_ask_ends_with_no_decision_when_its_agent_exits(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id

    agent.emit(
        {
            "sessionUpdate": "session_exit",
            "kind": "fatal",
            "reason": "the agent process exited (code -9)",
        }
    )

    assert await bounded(asking) == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == (
        "ended-elsewhere",
        "nobody",
        "not-run",
    )
    assert "exited" in record.note and "code -9" in record.note
    assert record.answered_by is None and record.chosen_kind is None
    assert daemon.store.get(sid).liveness == "exited-crashed"

    with pytest.raises(RemoteError) as exc:
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    assert "ended in fake with no decision" in str(exc.value)
    assert "not sent" in str(exc.value)
    assert daemon.store.get_ask(ask_id).answered_by is None


async def test_an_ask_the_agent_withdraws_ends_with_no_decision(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    sid, agent = await session(paths, adapter)
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id

    agent.emit({"sessionUpdate": "permission_withdrawn", "toolCallId": "t1"})

    assert await bounded(asking) == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == (
        "ended-elsewhere",
        "nobody",
        "unknown",
    )
    assert "withdrew" in record.note
    assert daemon.store.get(sid).liveness == "alive"
    with pytest.raises(RemoteError) as exc:
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    assert "not sent" in str(exc.value)


async def test_a_withdrawal_ends_only_the_call_it_names(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    _, agent = await session(paths, adapter)
    asking = ask(agent, "t1")
    ask_id = (await pending(daemon))[0].ask_id

    agent.emit({"sessionUpdate": "permission_withdrawn", "toolCallId": "t2"})
    await asyncio.sleep(0.05)

    assert daemon.store.get_ask(ask_id).state == "pending"
    assert not asking.done()
    asking.cancel()


async def test_an_ask_ends_when_the_agent_ends_its_turn_under_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """omp: a second prompt cancels the first turn and tells nobody about the ask."""
    sid, agent = await session(paths, adapter)
    first = agent.hold_turn()
    turn1 = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "one"}))
    await until(lambda: agent.prompts == ["one"], "first prompt sent")
    asking = ask(agent, "t1")
    ask_id = (await pending(daemon))[0].ask_id

    second = agent.hold_turn()
    turn2 = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))
    await until(lambda: agent.prompts == ["one", "two"], "second prompt sent")
    first.set_result("cancelled")
    assert (await bounded(turn1))["stopReason"] == "cancelled"

    assert await bounded(asking) == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == (
        "ended-elsewhere",
        "nobody",
        "not-run",
    )
    assert "cancelled" in record.note

    # An ask raised by the turn still running is that turn's, and stays open.
    later = ask(agent, "t2")
    later_id = next(a.ask_id for a in await pending(daemon) if a.ask_id != ask_id)
    await asyncio.sleep(0.05)
    assert daemon.store.get_ask(later_id).state == "pending"

    second.set_result("end_turn")
    await bounded(turn2)
    assert await bounded(later) == {"outcome": "cancelled"}
    assert daemon.store.get_ask(later_id).state == "ended-elsewhere"


async def test_an_ask_ends_when_its_turn_fails(daemon: Daemon, paths: Paths, adapter: FakeAdapter):
    sid, agent = await session(paths, adapter)
    turn = agent.hold_turn()
    prompting = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "go"}))
    await until(lambda: agent.prompts == ["go"], "prompt sent")
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id

    turn.set_exception(ConnectionError("Connection closed"))
    with pytest.raises(RemoteError):
        await bounded(prompting)

    assert await bounded(asking) == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == (
        "ended-elsewhere",
        "nobody",
        "not-run",
    )
    assert "Connection closed" in record.note


async def test_a_prompting_client_that_goes_away_leaves_the_ask_open(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The turn belongs to the agent, not to the client that sent it."""
    sid, agent = await session(paths, adapter)
    turn = agent.hold_turn()
    client = await Client.connect(paths)
    prompting = asyncio.create_task(client.call("session.prompt", {"sessionId": sid, "text": "go"}))
    await until(lambda: agent.prompts == ["go"], "prompt sent")
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id

    prompting.cancel()
    await client.close()
    await asyncio.sleep(0.05)

    assert daemon.store.get_ask(ask_id).state == "pending"
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    assert await bounded(asking) == {"outcome": "selected", "optionId": "allow-once"}
    turn.set_result("end_turn")


async def test_an_interrupt_stays_hages_own_cancellation(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The turn ends after `hage cancel`, but hage ended the ask first."""
    sid, agent = await session(paths, adapter)
    turn = agent.hold_turn()
    prompting = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "go"}))
    await until(lambda: agent.prompts == ["go"], "prompt sent")
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id

    await call(paths, "session.cancel", {"sessionId": sid})
    turn.set_result("cancelled")
    await bounded(prompting)
    await bounded(asking)

    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by) == ("cancelled", "hage")


async def test_a_stopping_daemon_releases_a_gate_ask_before_it_stops_the_agent(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """A real ACP connection waits on its handlers when it closes, and a handler parked on
    the gate never returns: the daemon hung with omp at its ask."""
    _, agent = await session(paths, adapter)
    asking = ask(agent)
    ask_id = (await pending(daemon))[0].ask_id
    released_first: list[bool] = []

    async def stop() -> None:
        released_first.append(asking.done())

    agent.stop = stop
    await bounded(daemon.shutdown())

    assert released_first == [True]
    assert asking.result() == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == ("unreachable", "nobody", "unknown")
