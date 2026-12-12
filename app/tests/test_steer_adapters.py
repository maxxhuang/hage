"""Each agent's own fact for a Send during a turn (#158): claude steers over ACP."""

from __future__ import annotations

from contextlib import AsyncExitStack

from acp.schema import InitializeResponse

from hage.adapters.base import Capabilities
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
    assert await claude(conn).steer("also") is True
    method, params = conn.calls[0]
    assert method == "session/steering"
    assert params == {
        "sessionId": "agent-1",
        "prompt": [{"type": "text", "text": "also"}],
        "_meta": {"steering": {"idleBehavior": "promptRequired"}},
    }
    assert await claude(Conn("promptRequired")).steer("also") is False


def test_each_agent_states_what_a_send_during_a_turn_does_without_a_steer():
    assert ClaudeAdapter.send_during_turn == "interrupt"
    assert OmpAdapter.send_during_turn == "interrupt"
    assert OmpAdapter.steers_through_extension is True
    assert AgyAdapter.send_during_turn == "queue"
    assert PiAdapter.send_during_turn == "queue"
