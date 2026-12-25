"""Each agent's own fact for a Send during a turn (#158): claude steers over ACP."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import pytest
from acp.schema import InitializeResponse
from waits import until

from hage.adapters.base import Capabilities
from hage.agent_api import steer_result_of
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter, ClaudeSession, offers_steering
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter


class Conn:
    def __init__(self, outcome: str) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, dict]] = []

    async def ext_method(self, method: str, params: dict) -> dict:
        self.calls.append((method, params))
        return {"outcome": self.outcome}


def claude(conn: Conn) -> ClaudeSession:
    return ClaudeSession(
        conn, None, "agent-1", Capabilities(prompt=True), AsyncExitStack(), can_steer=True
    )


def test_claude_offers_steering_in_its_initialize_reply():
    offered = InitializeResponse.model_validate(
        {"protocolVersion": 1, "_meta": {"steering": {"supported": True}}}
    )
    assert offers_steering(offered)
    assert not offers_steering(InitializeResponse.model_validate({"protocolVersion": 1}))


async def test_claude_steers_the_running_turn_and_asks_for_a_prompt_when_idle():
    conn = Conn("injected")
    assert await claude(conn).steer("also") == "injected"
    method, params = conn.calls[0]
    assert method == "session/steering"
    assert params == {
        "sessionId": "agent-1",
        "prompt": [{"type": "text", "text": "also"}],
        "_meta": {"steering": {"idleBehavior": "promptRequired"}},
    }
    assert await claude(Conn("promptRequired")).steer("also") == "idle"
    assert await claude(Conn("idle")).steer("also") == "idle"
    assert await claude(Conn("refused")).steer("also") == "refused"


async def test_a_claude_process_that_refuses_the_steer_answers_refused():
    fake = Path(__file__).with_name("fake_claude_acp.py")
    adapter = ClaudeAdapter(
        command=sys.executable, args=(str(fake), "--steering", "--steer-refused")
    )
    seen: list[dict] = []
    created = await adapter.create_session(cwd=str(fake.parent), mode="auto", on_update=seen.append)
    turn = asyncio.ensure_future(created.prompt("hold"))
    try:
        await until(lambda: any("working" in json.dumps(u) for u in seen), what="the turn runs")
        assert await created.steer("instead") == "refused"
    finally:
        turn.cancel()
        await created.stop()


@pytest.mark.parametrize(
    ("reply", "result"),
    [
        ({"outcome": "injected"}, "injected"),
        ({"outcome": "idle"}, "idle"),
        ({"outcome": "promptRequired", "reason": "noRunningTurn"}, "idle"),
        ({"outcome": "refused"}, "refused"),
        ({"outcome": "something new"}, "refused"),
        (None, "refused"),
    ],
)
def test_a_steer_reply_maps_to_a_steer_result(reply, result):
    assert steer_result_of(reply) == result


def test_each_agent_states_what_a_send_during_a_turn_does_without_a_steer():
    assert ClaudeAdapter.send_during_turn == "interrupt"
    assert OmpAdapter.send_during_turn == "interrupt"
    assert OmpAdapter.steers_through_extension is True
    assert AgyAdapter.send_during_turn == "queue"
    assert PiAdapter.send_during_turn == "queue"
