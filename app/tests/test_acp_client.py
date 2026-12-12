"""What the shared ACP client sees that the SDK does not route (#63)."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import AsyncExitStack
from typing import Any

from acp.connection import StreamDirection, StreamEvent

from hage.adapters.acp_client import AcpClient, Wire, spawn


def incoming(message: dict) -> StreamEvent:
    return StreamEvent(StreamDirection.INCOMING, message)


def outgoing(message: dict) -> StreamEvent:
    return StreamEvent(StreamDirection.OUTGOING, message)


ASK = {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "session/request_permission",
    "params": {"sessionId": "agent-1", "toolCall": {"toolCallId": "t1"}, "options": []},
}
WITHDRAW = {"jsonrpc": "2.0", "method": "$/cancel_request", "params": {"requestId": 7}}


def client() -> tuple[AcpClient, list[dict]]:
    updates: list[dict] = []
    return AcpClient(updates.append), updates


def test_a_withdrawn_request_is_reported_by_its_tool_call():
    acp, updates = client()
    acp.observe(incoming(ASK))
    acp.observe(incoming(WITHDRAW))
    assert updates == [
        {
            "sessionId": "agent-1",
            "update": {"sessionUpdate": "permission_withdrawn", "toolCallId": "t1"},
        }
    ]


def test_a_withdrawal_of_an_unknown_request_reports_nothing():
    acp, updates = client()
    acp.observe(incoming(WITHDRAW))
    assert updates == []


def test_a_request_already_answered_cannot_be_withdrawn():
    acp, updates = client()
    acp.observe(incoming(ASK))
    acp.observe(
        outgoing({"jsonrpc": "2.0", "id": 7, "result": {"outcome": {"outcome": "cancelled"}}})
    )
    acp.observe(incoming(WITHDRAW))
    assert updates == []


class Proc:
    def __init__(self) -> None:
        self.exited: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def wait(self) -> int:
        return await self.exited


async def test_an_agent_process_that_exits_is_reported_with_its_code():
    acp, updates = client()
    proc = Proc()
    watcher = asyncio.create_task(acp.watch_exit(proc))
    proc.exited.set_result(-9)
    await watcher
    assert updates == [
        {
            "sessionId": None,
            "update": {
                "sessionUpdate": "session_exit",
                "kind": "fatal",
                "reason": "the agent process exited (code -9)",
            },
        }
    ]


async def test_a_watcher_stopped_by_hage_reports_nothing():
    acp, updates = client()
    watcher = asyncio.create_task(acp.watch_exit(Proc()))
    await asyncio.sleep(0)
    watcher.cancel()
    await asyncio.gather(watcher, return_exceptions=True)
    assert updates == []


# -- a form elicitation (#425) ---------------------------------------------------

from acp.schema import ElicitationFormSessionMode  # noqa: E402

from hage.adapters.acp_client import CLIENT_CAPABILITIES  # noqa: E402
from hage.adapters.base import Choice  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {
        "question_0": {
            "type": "string",
            "oneOf": [{"const": "Blue", "title": "Blue"}, {"const": "Red", "title": "Red"}],
        },
        "question_0_custom": {"type": "string", "title": "Other"},
    },
}
FORM = {
    "jsonrpc": "2.0",
    "id": 9,
    "method": "elicitation/create",
    "params": {
        "sessionId": "agent-1",
        "toolCallId": "ask-1",
        "mode": "form",
        "message": "Which colour?",
        "requestedSchema": SCHEMA,
    },
}


def mode(tool_call_id: str | None = "ask-1") -> ElicitationFormSessionMode:
    return ElicitationFormSessionMode(
        session_id="agent-1", tool_call_id=tool_call_id, requested_schema=SCHEMA
    )


def test_hage_advertises_form_elicitation_and_not_url():
    advertised = CLIENT_CAPABILITIES.model_dump(by_alias=True, exclude_none=True)
    assert advertised["elicitation"] == {"form": {}}


async def test_a_form_is_a_question_ask_through_the_gate_and_the_answers_go_back():
    asked = []

    async def gate(tool_call, options):
        asked.append((tool_call, options))
        return Choice("answer", {"Which colour?": "Blue"})

    acp = AcpClient(lambda _u: None, gate)
    acp.observe(incoming(FORM))
    reply = await acp.create_elicitation("Which colour?", mode())
    [(tool_call, options)] = asked
    assert (tool_call["toolCallId"], tool_call["title"], tool_call["name"]) == (
        "ask-1",
        "Which colour?",
        "question",
    )
    assert [o["kind"] for o in options] == ["answer", "reject_once"]
    assert options[0]["questions"][0]["choices"] == ["Blue", "Red"]
    assert reply.model_dump(by_alias=True, exclude_none=True) == {
        "action": "accept",
        "content": {"question_0": "Blue"},
    }


async def test_a_declined_form_replies_decline_and_a_cancelled_one_cancel():
    async def declines(tool_call, options):
        return "decline"

    async def nobody(tool_call, options):
        return None

    assert (
        await AcpClient(lambda _u: None, declines).create_elicitation("m", mode())
    ).action == "decline"
    assert (
        await AcpClient(lambda _u: None, nobody).create_elicitation("m", mode())
    ).action == "cancel"
    assert (await AcpClient(lambda _u: None).create_elicitation("m", mode())).action == "cancel"


async def test_a_withdrawn_form_is_reported_by_its_tool_call():
    acp, updates = client()
    acp.observe(incoming(FORM))
    acp.observe(
        incoming({"jsonrpc": "2.0", "method": "$/cancel_request", "params": {"requestId": 9}})
    )
    assert updates == [
        {
            "sessionId": "agent-1",
            "update": {"sessionUpdate": "permission_withdrawn", "toolCallId": "ask-1"},
        }
    ]


async def test_a_form_with_no_tool_call_is_keyed_by_its_request_for_its_withdrawal():
    seen = []

    async def gate(tool_call, options):
        seen.append(tool_call["toolCallId"])
        return None

    acp = AcpClient(lambda _u: None, gate)
    form = {**FORM, "params": {k: v for k, v in FORM["params"].items() if k != "toolCallId"}}
    acp.observe(incoming(form))
    await acp.create_elicitation("m", mode(None))
    assert seen == ["elicitation-9"]
    assert acp._asking == {9: ("agent-1", "elicitation-9")}


class FakeWriter:
    def __init__(self) -> None:
        self.written: list[dict[str, Any]] = []

    def write(self, data: bytes) -> None:
        self.written.append(json.loads(data))

    async def drain(self) -> None:
        pass


def stream(*messages: dict[str, Any], limit: int = 1 << 16) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=limit)
    for message in messages:
        reader.feed_data((json.dumps(message) + "\n").encode())
    reader.feed_eof()
    return reader


async def test_a_frame_longer_than_the_line_limit_is_read_whole():
    long = {"jsonrpc": "2.0", "method": "session/update", "params": {"text": "x" * 5000}}
    wire = Wire(stream(long, limit=1024), FakeWriter(), lambda message: None)
    assert await wire.receive() == long


async def test_a_line_that_is_not_json_is_skipped():
    reader = asyncio.StreamReader()
    reader.feed_data(b"not json\n\n")
    reader.feed_data((json.dumps({"jsonrpc": "2.0", "id": 2, "result": {}}) + "\n").encode())
    reader.feed_eof()
    assert await Wire(reader, FakeWriter(), lambda message: None).receive() == {
        "jsonrpc": "2.0",
        "id": 2,
        "result": {},
    }


async def test_an_answer_the_intercept_gives_is_sent_back_and_the_sdk_never_sees_it():
    request = {"jsonrpc": "2.0", "id": 9, "method": "x/ask", "params": {}}
    reply = {"jsonrpc": "2.0", "id": 1, "result": {}}

    async def answer() -> dict[str, Any]:
        return {"done": True}

    def intercept(message: dict[str, Any]):
        return answer() if message.get("method") == "x/ask" else None

    writer = FakeWriter()
    wire = Wire(stream(request, reply), writer, intercept)
    assert await wire.receive() == reply
    await asyncio.sleep(0.01)
    assert writer.written == [{"jsonrpc": "2.0", "id": 9, "result": {"done": True}}]


async def test_the_intercept_sees_only_requests_and_a_notification_passes():
    seen: list[str] = []
    notification = {"jsonrpc": "2.0", "method": "x/note", "params": {}}

    def intercept(message: dict[str, Any]):
        seen.append(message["method"])
        return None

    assert await Wire(stream(notification), FakeWriter(), intercept).receive() == notification
    assert seen == []


async def test_spawn_sends_back_the_answer_an_intercept_gives(tmp_path):
    out = tmp_path / "answer.json"
    child = (
        "import json, sys\n"
        "sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': 5, 'method': 'x/ask', 'params': {}}) + chr(10))\n"
        "sys.stdout.flush()\n"
        "open(sys.argv[1], 'w').write(sys.stdin.readline())\n"
    )

    async def answer() -> dict[str, Any]:
        return {"done": True}

    def intercept(message: dict[str, Any]):
        return answer() if message.get("method") == "x/ask" else None

    async with AsyncExitStack() as stack:
        await spawn(
            stack,
            AcpClient(lambda frame: None),
            sys.executable,
            "-c",
            child,
            str(out),
            cwd=str(tmp_path),
            intercept=intercept,
        )
        for _ in range(200):
            if out.exists() and out.read_text():
                break
            await asyncio.sleep(0.05)
    assert json.loads(out.read_text()) == {"jsonrpc": "2.0", "id": 5, "result": {"done": True}}
