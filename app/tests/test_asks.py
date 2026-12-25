"""The Ask module on its own: an in-memory store, no daemon, no socket."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hage.adapters.base import Ending, HookCall, HookPart, OperationUnavailable
from hage.asks import Asks, StandingGrantTooWide
from hage.store import Store

ALLOW = {"optionId": "allow", "kind": "allow_once", "name": "Yes"}
ALWAYS = {"optionId": "always", "kind": "allow_always", "name": "Always"}
CALL = {"toolCallId": "t1", "kind": "execute", "title": "ls"}


class Deciding(HookPart):
    def read(self, event: str | None, payload: dict, parent_pid: int | None) -> HookCall:
        return HookCall(action="pass")

    def install(self, home: Path, socket_path: Path) -> dict:
        return {}

    def uninstall(self, home: Path) -> dict:
        return {}

    def state(self, home: Path) -> dict:
        return {}

    def decision(
        self, option: dict, call: HookCall, answers: Any = None, feedback: Any = None
    ) -> Any:
        return f"decided {option['kind']}"


class HookAgent:
    agent_type = "fake"
    hook = Deciding()

    def __init__(self, standing_grant: str = "agent-defined") -> None:
        self.standing_grant = standing_grant

    def gate(self, mode: str | None) -> Any:
        return SimpleNamespace(standing_grant=self.standing_grant)


@pytest.fixture
def driven() -> set[str]:
    return {"s1", "s2"}


@pytest.fixture
def live(driven: set[str]) -> set[str]:
    return set(driven)


@pytest.fixture
def asks(store: Store, driven: set[str], live: set[str]) -> Asks:
    for sid in ("s1", "s2", "s3"):
        store.create_session(
            session_id=sid,
            agent_type="fake",
            origin="created" if sid in driven else "foreign",
            cwd="/tmp",
            mode="default",
            created_at=1.0,
        )
        store.bind_agent_session(sid, f"agent-{sid}")

    async def session_for_hook(agent_type: str, hook: HookCall) -> Any:
        return store.find_binding(agent_type, hook.agent_session_id)

    return Asks(
        store,
        {"fake": HookAgent()},
        Path("/tmp"),
        drives=lambda row: row.session_id in driven,
        driving=lambda session_id: session_id in live,
        session_for_hook=session_for_hook,
        agent_pid_seen=lambda sid, pid: None,
    )


def hook(session: str = "s3", action: Any = "ask", **kw: Any) -> HookCall:
    kw.setdefault("options", [ALLOW, ALWAYS])
    return HookCall(
        action=action, agent_session_id=f"agent-{session}", tool_name="Bash", tool_call=CALL, **kw
    )


async def opened(store: Store, n: int = 1) -> list[str]:
    for _ in range(200):
        pending = store.pending_asks()
        if len(pending) >= n:
            return [a.ask_id for a in pending]
        await asyncio.sleep(0.005)
    raise AssertionError("no ask opened")


async def test_a_gate_ask_gets_the_option_the_human_chose(asks: Asks, store: Store) -> None:
    ask_id = asks.open_gate("s1", CALL, [ALLOW])
    waiting = asyncio.create_task(asks.wait_gate(ask_id))
    asks.answer(ask_id, "allow_once", answered_by="test")
    assert await waiting == "allow"
    assert store.get_ask(ask_id).state == "answered"
    assert not asks.gates_open()


async def test_a_gate_ask_in_a_session_hage_does_not_drive_cannot_be_answered(
    asks: Asks, store: Store, live: set[str]
) -> None:
    live.discard("s1")
    ask_id = asks.open_gate("s1", CALL, [ALLOW])
    waiting = asyncio.create_task(asks.wait_gate(ask_id))
    await asyncio.sleep(0)
    with pytest.raises(OperationUnavailable, match="no longer listening"):
        asks.answer(ask_id, "allow_once", answered_by="test")
    assert store.get_ask(ask_id).state == "pending"
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert store.get_ask(ask_id).note == "the turn was cancelled"


async def test_a_per_tool_standing_grant_is_refused(asks: Asks, store: Store) -> None:
    asks.adapters["fake"].standing_grant = "per-tool"
    ask_id = asks.open_gate("s1", CALL, [ALLOW, ALWAYS])
    with pytest.raises(StandingGrantTooWide):
        asks.answer(ask_id, "allow_always", answered_by="test")
    assert store.get_ask(ask_id).state == "pending"


async def test_cancelling_a_session_ends_only_its_own_asks(asks: Asks, store: Store) -> None:
    mine = asks.open_gate("s1", CALL, [ALLOW])
    other = asks.open_gate("s2", CALL, [ALLOW])
    waits = [asyncio.create_task(asks.wait_gate(a)) for a in (mine, other)]
    asks.cancel_session("s1", "the session was stopped")
    assert await waits[0] is None
    assert store.get_ask(mine).state == "cancelled"
    assert store.get_ask(other).state == "pending" and not waits[1].done()
    waits[1].cancel()


async def test_a_turn_end_closes_only_the_asks_raised_before_the_next_turn(
    asks: Asks, store: Store
) -> None:
    old = asks.open_gate("s1", CALL, [ALLOW])
    cut = store.get_ask(old).created_at + 1e-6
    await asyncio.sleep(0.01)
    new = asks.open_gate("s1", CALL, [ALLOW])
    waits = [asyncio.create_task(asks.wait_gate(a)) for a in (old, new)]
    asks.end_waiting("s1", result="not-run", note="the turn ended", before=cut)
    assert await waits[0] is None
    ended = store.get_ask(old)
    assert (ended.state, ended.ended_by, ended.result) == ("ended-elsewhere", "nobody", "not-run")
    assert store.get_ask(new).state == "pending"
    waits[1].cancel()


async def test_a_hook_ask_answered_in_hage_returns_the_agents_decision(
    asks: Asks, store: Store
) -> None:
    row = store.get("s3")
    reply = asyncio.create_task(
        asks.from_hook("fake", asks.adapters["fake"].hook, row, hook(), parent=None, deadline=None)
    )
    [ask_id] = await opened(store)
    asks.answer(ask_id, "allow_once", answered_by="test")
    assert (await reply)["stdout"] == "decided allow_once"


async def test_a_hook_ask_past_its_deadline_lets_the_agents_policy_decide(
    asks: Asks, store: Store
) -> None:
    reply = await asks.from_hook(
        "fake", asks.adapters["fake"].hook, store.get("s3"), hook(), parent=None, deadline=0.01
    )
    assert reply["ended"] == "policy" and reply["stdout"] is None
    [ask] = store.asks_for_session("s3")
    assert (ask.state, ask.ended_by) == ("cancelled", "policy")


async def test_turn_ends_leave_hook_asks_to_their_hook(asks: Asks, store: Store) -> None:
    reply = asyncio.create_task(
        asks.from_hook(
            "fake",
            asks.adapters["fake"].hook,
            store.get("s1"),
            hook("s1"),
            parent=None,
            deadline=None,
        )
    )
    [ask_id] = await opened(store)
    asks.end_waiting("s1", result="not-run", note="the turn ended")
    assert store.get_ask(ask_id).state == "pending" and asks.held(ask_id) is not None
    asks.end_waiting("s1", result="not-run", note="the agent exited", hooks=True)
    assert (await reply)["ended"] == "nobody"


async def test_a_gone_process_leaves_no_ask_waiting(asks: Asks, store: Store) -> None:
    reply = asyncio.create_task(
        asks.from_hook(
            "fake", asks.adapters["fake"].hook, store.get("s3"), hook(), parent=None, deadline=None
        )
    )
    [held] = await opened(store)
    observed = await asks.from_hook(
        "fake",
        asks.adapters["fake"].hook,
        store.get("s3"),
        hook(action="observe", options=[]),
        parent=None,
        deadline=None,
    )
    asks.process_gone("s3", "fake", None)
    assert (await reply)["unreachable"] is True
    assert store.get_ask(held).state == "unreachable"
    ended = store.get_ask(observed["askId"])
    assert (ended.state, ended.result) == ("ended-elsewhere", "not-run")


@pytest.mark.parametrize("bind_first", [True, False])
async def test_a_hook_ask_and_its_call_id_meet_in_either_order(
    asks: Asks, store: Store, bind_first: bool
) -> None:
    bind = HookCall(
        action="bind", agent_session_id="agent-s3", call_key="toolu_1", match_key="Bash:ls"
    )
    if bind_first:
        asks.bind_call("fake", bind)
    reply = asyncio.create_task(
        asks.from_hook(
            "fake",
            asks.adapters["fake"].hook,
            store.get("s3"),
            hook(match_key="Bash:ls"),
            parent=None,
            deadline=None,
        )
    )
    [ask_id] = await opened(store)
    if not bind_first:
        asks.bind_call("fake", bind)
    assert store.get_ask(ask_id).tool_call_id == "toolu_1"
    asks.end_calls(
        "fake",
        HookCall(
            action="end",
            agent_session_id="agent-s3",
            endings=(Ending("toolu_1", "ran", "dialog", "answered at its own dialog"),),
        ),
    )
    assert (await reply)["ended"] == "dialog"


@pytest.fixture
def ends_first(asks: Asks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asks.adapters["fake"].hook, "end_may_precede_ask", True, raising=False)


def ending(session: str = "s3") -> HookCall:
    return HookCall(
        action="end",
        agent_session_id=f"agent-{session}",
        endings=(Ending("per_1", "not-run", "dialog", "rejected at its own dialog"),),
    )


def opening(asks: Asks, store: Store, session: str = "s3", **kw: Any) -> asyncio.Task[dict]:
    return asyncio.create_task(
        asks.from_hook(
            "fake",
            asks.adapters["fake"].hook,
            store.get(session),
            hook(session, call_key="per_1", **kw),
            parent=None,
            deadline=None,
        )
    )


async def stays_open(asks: Asks, store: Store, reply: asyncio.Task[dict]) -> None:
    [opened_id] = await opened(store)
    assert store.get_ask(opened_id).state == "pending"
    asks.close_all("the test is over")
    await reply


@pytest.mark.parametrize("end_first", [True, False])
async def test_an_ask_and_its_end_meet_in_either_order(
    asks: Asks, store: Store, ends_first: None, end_first: bool
) -> None:
    if end_first:
        asks.end_calls("fake", ending())
    reply = opening(asks, store)
    if not end_first:
        [opened_id] = await opened(store)
        assert store.get_ask(opened_id).state == "pending"
        asks.end_calls("fake", ending())
    try:
        said = await asyncio.wait_for(reply, 2)
    except TimeoutError:
        asks.close_all("the ask never ended")
        raise AssertionError("the ask stays open although its end was seen") from None
    assert said["ended"] == "dialog" and store.pending_asks() == []
    done = store.get_ask(said["askId"])
    assert (done.state, done.ended_by, done.result) == ("ended-elsewhere", "dialog", "not-run")


async def test_an_end_that_came_first_ends_an_observed_ask_too(
    asks: Asks, store: Store, ends_first: None
) -> None:
    asks.end_calls("fake", ending())
    said = await asyncio.wait_for(opening(asks, store, action="observe", options=[]), 2)
    assert store.get_ask(said["askId"]).state == "ended-elsewhere"


async def test_an_end_before_the_session_is_known_still_ends_its_ask_when_it_opens(
    asks: Asks, store: Store, ends_first: None
) -> None:
    store.create_session(
        session_id="s4",
        agent_type="fake",
        origin="foreign",
        cwd="/tmp",
        mode="default",
        created_at=1.0,
    )
    asks.end_calls("fake", ending("s4"))
    store.bind_agent_session("s4", "agent-s4")
    reply = opening(asks, store, "s4")
    try:
        said = await asyncio.wait_for(reply, 2)
    except TimeoutError:
        asks.close_all("the ask never ended")
        raise AssertionError("the ask stays open although its end was seen") from None
    assert said["ended"] == "dialog"


async def test_a_part_that_does_not_declare_it_keeps_no_end_for_a_later_ask(
    asks: Asks, store: Store
) -> None:
    asks.end_calls("fake", ending())
    await stays_open(asks, store, opening(asks, store))


async def test_an_end_is_used_once_by_the_ask_it_names(
    asks: Asks, store: Store, ends_first: None
) -> None:
    asks.end_calls("fake", ending())
    first = await asyncio.wait_for(opening(asks, store), 2)
    assert first["ended"] == "dialog"
    await stays_open(asks, store, opening(asks, store))


async def test_a_stopping_daemon_closes_every_ask(asks: Asks, store: Store) -> None:
    gate = asks.open_gate("s1", CALL, [ALLOW])
    waiting = asyncio.create_task(asks.wait_gate(gate))
    reply = asyncio.create_task(
        asks.from_hook(
            "fake", asks.adapters["fake"].hook, store.get("s3"), hook(), parent=None, deadline=None
        )
    )
    await opened(store, 2)
    asks.close_all("the daemon stopped while this ask was open")
    assert await waiting is None
    assert (await reply)["unreachable"] is True
    assert store.pending_asks() == []
