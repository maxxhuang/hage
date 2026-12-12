"""cursor-agent's plan approval over the stdio wire (#808): `cursor/create_plan` is taken out of
the stream below the SDK's routing and answered as a Question ask; every other frame passes.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from hage.adapters.acp_client import Wire
from hage.adapters.base import Choice
from hage.extensions.cursor import session as cursor_session
from hage.extensions.cursor.session import CREATE_PLAN, CursorClient


class FakeWriter:
    def __init__(self) -> None:
        self.written: list[dict[str, Any]] = []

    def write(self, data: bytes) -> None:
        self.written.append(json.loads(data))

    async def drain(self) -> None:
        pass


def frames(*messages: dict[str, Any], limit: int = 1 << 16) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=limit)
    for message in messages:
        reader.feed_data((json.dumps(message) + "\n").encode())
    reader.feed_eof()
    return reader


def plan_request(request_id: int = 7) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": CREATE_PLAN,
        "params": {
            "toolCallId": "plan-1",
            "name": "Add hello",
            "overview": "one file",
            "plan": "# Plan\n\n1. write hello.txt",
            "todos": [],
        },
    }


async def test_the_wire_takes_a_plan_out_and_passes_every_other_frame() -> None:
    asked: list[dict[str, Any]] = []

    async def approve(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        asked.append(tool_call)
        return Choice("answer", {cursor_session.PLAN_QUESTION: cursor_session.PLAN_APPROVE})

    reply = {"jsonrpc": "2.0", "id": 1, "result": {"stopReason": "end_turn"}}
    writer = FakeWriter()
    wire = Wire(
        frames(plan_request(), reply), writer, CursorClient(lambda frame: None, approve).intercept
    )

    assert await wire.receive() == reply
    assert await wire.receive() is None
    await asyncio.sleep(0.01)
    assert asked[0]["title"] == "Plan: Add hello"
    assert writer.written == [
        {"jsonrpc": "2.0", "id": 7, "result": {"outcome": {"outcome": "accepted"}}}
    ]


async def test_an_approve_is_accepted_and_the_plan_is_asked_as_a_question() -> None:
    asked: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        asked.append((tool_call, options))
        return Choice("answer", {cursor_session.PLAN_QUESTION: cursor_session.PLAN_APPROVE})

    client = CursorClient(lambda frame: None, gate)
    reply = await client.create_plan(plan_request()["params"])

    assert reply == {"outcome": {"outcome": "accepted"}}
    tool_call, options = asked[0]
    assert tool_call["title"] == "Plan: Add hello"
    assert tool_call["rawInput"]["plan"].startswith("# Plan")
    [answer, decline] = options
    assert answer["kind"] == "answer"
    assert answer["questions"][0]["question"] == cursor_session.PLAN_QUESTION
    assert answer["questions"][0]["choices"] == [
        cursor_session.PLAN_APPROVE,
        cursor_session.PLAN_REJECT,
    ]
    assert decline["kind"] == "reject_once"


async def test_a_reject_or_a_decline_is_rejected_with_a_reason() -> None:
    async def reject(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        return Choice("answer", {cursor_session.PLAN_QUESTION: cursor_session.PLAN_REJECT})

    async def decline(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        return "decline"

    for gate in (reject, decline):
        reply = await CursorClient(lambda frame: None, gate).create_plan({"name": "p"})
        assert reply["outcome"]["outcome"] == "rejected"
        assert reply["outcome"]["reason"]


async def test_an_answer_without_the_approve_text_is_never_an_approval() -> None:
    async def bare(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        return "answer"

    reply = await CursorClient(lambda frame: None, bare).create_plan({"name": "p"})
    assert reply["outcome"]["outcome"] == "rejected"


async def test_no_decision_or_no_gate_is_cancelled() -> None:
    async def gone(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> None:
        return None

    assert await CursorClient(lambda frame: None, gone).create_plan({}) == {
        "outcome": {"outcome": "cancelled"}
    }
    assert await CursorClient(lambda frame: None, None).create_plan({}) == {
        "outcome": {"outcome": "cancelled"}
    }


async def test_the_stderr_of_the_agent_is_kept_for_a_refused_spawn() -> None:
    client = CursorClient(lambda frame: None)
    stderr = asyncio.StreamReader()
    stderr.feed_data(b"Cannot use this model\nmore\n")
    stderr.feed_eof()
    await client.watch_stderr(SimpleNamespace(stderr=stderr))
    assert await client.stderr_said() == "Cannot use this model | more"
