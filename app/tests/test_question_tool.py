"""hage's own question tool for created omp and pi sessions (#425).

`hage.ts` registers it only where the daemon set `HAGE_QUESTION_TOOL`. The tool opens a
Question ask straight with the daemon over its socket and waits for the answer; the Ask
module holds it like any hook ask, with no Deadline.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import acp_proxy
from hage.adapters import extension_hook
from hage.adapters.base import HookCall, UnsupportedOperation
from hage.adapters.extension_hook import ExtensionHook, ExtensionHookPart
from hage.daemon import Daemon
from hage.extensions.omp import hook as omp_hook
from hage.extensions.pi import hook as pi_hook

SESSION = "agent-1"
QUESTIONS = [
    {"question": "Which colour?", "header": "Colour", "options": ["Blue", "Red"]},
    {"question": "Which sizes?", "options": ["S", "M"], "multiSelect": True},
]


def payload(**more) -> dict:
    return {
        "sessionId": SESSION,
        "sessionFile": f"/tmp/omp/{SESSION}.jsonl",
        "cwd": "/tmp/omp-ws",
        "pid": os.getpid(),
        "toolCallId": "q1",
        "questions": QUESTIONS,
        **more,
    }


# -- the hook part alone --------------------------------------------------------------


@pytest.mark.parametrize("read", [omp_hook.read, pi_hook.read], ids=["omp", "pi"])
def test_a_question_event_is_an_ask_held_only_by_the_hook(read) -> None:
    hook = read("question", payload())
    assert (hook.action, hook.tool_name, hook.call_key, hook.hook_only) == (
        "ask",
        "ask_user",
        "q1",
        True,
    )
    assert hook.tool_call["title"] == "2 questions"
    assert [o["kind"] for o in hook.options] == ["answer", "reject_once"]
    assert hook.options[0]["questions"] == [
        {
            "question": "Which colour?",
            "header": "Colour",
            "choices": ["Blue", "Red"],
            "multiSelect": False,
        },
        {"question": "Which sizes?", "header": "", "choices": ["S", "M"], "multiSelect": True},
    ]
    assert hook.options[1]["takesFeedback"] is True


@pytest.mark.parametrize(
    "options",
    [
        ["Blue", "Red"],
        [{"label": "Blue"}, {"label": "Red", "description": "Warm"}],
        ["Blue", {"label": "Red"}, {"description": "no label"}],
    ],
    ids=["strings", "objects", "mixed"],
)
def test_a_choice_is_its_label_whether_the_agent_sends_a_string_or_an_object(options) -> None:
    hook = omp_hook.read(
        "question", payload(questions=[{"question": "Which colour?", "options": options}])
    )
    assert hook.options[0]["questions"][0]["choices"] == ["Blue", "Red"]
    assert hook.tool_call["rawInput"]["questions"][0]["options"] == options


def test_an_object_options_description_shows_in_the_question_dialog() -> None:
    options = [{"label": "Blue"}, {"label": "Red", "description": "Warm"}]
    hook = omp_hook.read(
        "question", payload(questions=[{"question": "Which colour?", "options": options}])
    )
    [question] = hook.options[0]["questions"]
    descriptions = acp_proxy._descriptions(hook.tool_call, question)
    card = acp_proxy._question_card("a1", question, 0, 1, question["choices"], descriptions, [])
    assert "- **Blue**\n- **Red**: Warm" in card["content"][0]["content"]["text"]


def test_a_question_with_nothing_to_ask_passes() -> None:
    assert omp_hook.read("question", payload(questions=[])).action == "pass"
    assert omp_hook.read("question", payload(toolCallId=None)).action == "pass"


def test_two_questions_with_one_text_get_distinct_texts() -> None:
    hook = pi_hook.read(
        "question", payload(questions=[{"question": "Go on?"}, {"question": "Go on?"}])
    )
    assert [q["question"] for q in hook.options[0]["questions"]] == ["Go on?", "Go on? (2)"]


def test_the_part_answers_only_the_question_tool() -> None:
    part = omp_hook.OmpHook()
    question = omp_hook.read("question", payload())
    answer, decline = question.options
    assert part.decision(answer, question, {"Which colour?": "Blue"}) == {
        "answers": {"Which colour?": "Blue"}
    }
    assert part.decision(decline, question, None, "later") == {
        "declined": True,
        "feedback": "later",
    }
    assert part.closed("the session was stopped") == {"cancelled": "the session was stopped"}
    with pytest.raises(UnsupportedOperation):
        part.decision({"kind": "allow_once"}, HookCall(action="ask", tool_name="bash"))


def test_a_created_process_gets_the_tools_name_and_the_standing_text() -> None:
    assert extension_hook.created_env("Be brief") == {
        "HAGE_STARTED": "1",
        "HAGE_QUESTION_TOOL": "ask_user",
        "HAGE_STANDING": "Be brief",
    }
    assert extension_hook.created_env(None) == {
        "HAGE_STARTED": "1",
        "HAGE_QUESTION_TOOL": "ask_user",
    }


# -- through the daemon: each ending ----------------------------------------------------


class FakeHook(ExtensionHookPart):
    """The fake agent with omp's and pi's hook part, so a driven fake session asks."""

    extension = ExtensionHook("fake", "~/.fake/extensions", "HAGE_FAKE_EXTENSIONS")

    def read(self, event, payload, parent_pid) -> HookCall:
        return pi_hook.read(event, payload)


class HookedFake(FakeAdapter):
    hook = FakeHook()


def daemon(paths, adapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter})


@pytest.fixture
def hooked() -> HookedFake:
    return HookedFake()


async def ask(paths, **more) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """The tool's request, on its own connection, as `hage.ts` sends it."""
    reader, writer = await asyncio.open_unix_connection(str(paths.socket))
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "hook.permission",
        "params": {"agent": "fake", "event": "question", "payload": payload(**more)},
    }
    writer.write((json.dumps(request) + "\n").encode())
    await writer.drain()
    return reader, writer


async def reply(reader) -> dict:
    return json.loads(await asyncio.wait_for(reader.readline(), 5))["result"]


async def pending(paths) -> list[dict]:
    return (await call(paths, "ask.pending"))["asks"]


async def until(check, limit: float = 2.0) -> None:
    for _ in range(int(limit / 0.01)):
        if await check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never became true")


async def one_pending(paths) -> dict:
    async def asked() -> bool:
        return len(await pending(paths)) == 1

    await until(asked)
    [found] = await pending(paths)
    return found


async def test_the_tool_opens_a_question_ask_with_no_deadline_and_gets_the_answers(
    paths, hooked
) -> None:
    async with daemon(paths, hooked):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        reader, writer = await ask(paths)
        found = await one_pending(paths)
        assert (found["sessionId"], found["name"], found["title"], found["deadlineAt"]) == (
            created["sessionId"],
            "ask_user",
            "2 questions",
            None,
        )
        shown = await call(paths, "ask.show", {"askId": found["askId"]})
        assert shown["options"][0]["questions"][0]["choices"] == ["Blue", "Red"]
        await call(
            paths,
            "ask.answer",
            {
                "askId": found["askId"],
                "kind": "answer",
                "answers": {"Which colour?": "Blue", "Which sizes?": "S, M"},
            },
        )
        assert (await reply(reader))["stdout"] == {
            "answers": {"Which colour?": "Blue", "Which sizes?": "S, M"}
        }
        assert await pending(paths) == []
        writer.close()


async def test_a_decline_with_feedback_reaches_the_tool(paths, hooked) -> None:
    async with daemon(paths, hooked):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        reader, writer = await ask(paths)
        found = await one_pending(paths)
        await call(
            paths,
            "ask.answer",
            {"askId": found["askId"], "kind": "reject_once", "feedback": "not now"},
        )
        assert (await reply(reader))["stdout"] == {"declined": True, "feedback": "not now"}
        record = await call(paths, "ask.show", {"askId": found["askId"]})
        assert (record["state"], record["chosenKind"]) == ("answered", "reject_once")
        writer.close()


@pytest.mark.parametrize(
    "method,word", [("session.cancel", "interrupted"), ("session.stop", "stopped")]
)
async def test_an_interrupt_or_stop_cancels_the_question(paths, hooked, method, word) -> None:
    async with daemon(paths, hooked):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        reader, writer = await ask(paths)
        found = await one_pending(paths)
        await call(paths, method, {"sessionId": created["sessionId"]})
        said = (await reply(reader))["stdout"]
        assert "cancelled" in said and word in said["cancelled"]
        record = await call(paths, "ask.show", {"askId": found["askId"]})
        assert record["state"] == "cancelled"
        writer.close()


async def test_the_tools_connection_dropping_leaves_the_ask_unreachable(paths, hooked) -> None:
    async with daemon(paths, hooked):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        _, writer = await ask(paths)
        found = await one_pending(paths)
        writer.close()

        async def gone() -> bool:
            return await pending(paths) == []

        await until(gone)
        record = await call(paths, "ask.show", {"askId": found["askId"]})
        assert (record["state"], record["endedBy"]) == ("unreachable", "nobody")


async def stream_asks(paths, session_id: str, seen: list[dict]) -> asyncio.Task:
    """A view already attached to the session, as Toad's `hage acp-proxy` and `hage watch` are."""

    def seen_ask(method: str, params: dict) -> None:
        update = params["update"]
        if update["sessionUpdate"] in ("permission_requested", "permission_resolved"):
            seen.append(update)

    watch = asyncio.create_task(
        call(paths, "session.watch", {"sessionId": session_id}, on_notification=seen_ask)
    )
    await asyncio.sleep(0.05)
    return watch


@pytest.mark.parametrize("ending", ["answered", "dropped"])
async def test_a_view_attached_before_the_question_sees_it_open_and_close(
    paths, hooked, ending
) -> None:
    async with daemon(paths, hooked):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        seen: list[dict] = []
        watch = await stream_asks(paths, created["sessionId"], seen)
        reader, writer = await ask(paths)
        found = await one_pending(paths)

        async def opened() -> bool:
            return len(seen) == 1

        await until(opened)
        [requested] = seen
        assert (requested["sessionUpdate"], requested["askId"], requested["toolCall"]["title"]) == (
            "permission_requested",
            found["askId"],
            "2 questions",
        )
        assert requested["options"][0]["questions"][0]["choices"] == ["Blue", "Red"]

        if ending == "answered":
            await call(
                paths,
                "ask.answer",
                {
                    "askId": found["askId"],
                    "kind": "answer",
                    "answers": {"Which colour?": "Blue", "Which sizes?": "S"},
                },
            )
            await reply(reader)
        else:
            writer.close()

        async def closed() -> bool:
            return len(seen) == 2

        await until(closed)
        answered = requested["options"][0]["optionId"] if ending == "answered" else None
        assert seen[1] == {
            "sessionUpdate": "permission_resolved",
            "askId": found["askId"],
            "optionId": answered,
        }
        writer.close()
        await call(paths, "session.stop", {"sessionId": created["sessionId"]})
        await asyncio.wait_for(watch, 5)


async def test_a_question_from_a_session_hage_does_not_drive_is_declined(paths, hooked) -> None:
    async with daemon(paths, hooked):
        reader, writer = await ask(paths, sessionId="foreign-1")
        said = await reply(reader)
        assert said["stdout"] is None and "only in a session hage drives" in said["declined"]
        assert await pending(paths) == []
        writer.close()


# -- the real extension, under bun --------------------------------------------------------

HOST = Path(__file__).with_name("fake_omp_host.ts")


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_hage_ts_registers_the_tool_only_where_the_daemon_names_it(paths, tmp_path) -> None:
    extension = tmp_path / "hage.ts"
    extension.write_text(FakeHook.extension.render(paths.socket))

    async def tools(env: dict[str, str]) -> list:
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, **env},
        )
        try:
            host.stdin.write((json.dumps({"event": "tools", "data": {}}) + "\n").encode())
            await host.stdin.drain()
            return json.loads(await asyncio.wait_for(host.stdout.readline(), 10))["tools"]
        finally:
            host.kill()
            await host.wait()

    assert await tools({"HAGE_QUESTION_TOOL": ""}) == []
    [tool] = await tools({"HAGE_QUESTION_TOOL": "ask_user"})
    assert tool["name"] == "ask_user"
    assert tool["guidelines"] == [
        "When you need a decision or an approval from the user (which option to pick, whether"
        " to commit, push, merge, delete, or go on), do not ask it in prose at the end of your"
        " reply. Call `ask_user` with clear options instead. Only use prose for plain"
        " information."
    ]
    assert tool["parameters"]["required"] == ["questions"]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_hage_ts_asks_the_daemon_and_the_model_reads_the_answers(
    paths, hooked, tmp_path
) -> None:
    extension = tmp_path / "hage.ts"
    extension.write_text(FakeHook.extension.render(paths.socket))
    async with daemon(paths, hooked):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"})
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            SESSION,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "HAGE_QUESTION_TOOL": "ask_user"},
        )

        async def emit(event: str, **data) -> None:
            host.stdin.write((json.dumps({"event": event, "data": data}) + "\n").encode())
            await host.stdin.drain()

        try:
            await emit(
                "call_tool", name="ask_user", toolCallId="q1", params={"questions": QUESTIONS}
            )
            found = await one_pending(paths)
            assert found["title"] == "2 questions"
            await call(
                paths,
                "ask.answer",
                {
                    "askId": found["askId"],
                    "kind": "answer",
                    "answers": {"Which colour?": "Teal", "Which sizes?": "S"},
                },
            )
            result = json.loads(await asyncio.wait_for(host.stdout.readline(), 10))["result"]
            assert result["content"][0]["text"] == (
                "The user answered:\nWhich colour?\n→ Teal\nWhich sizes?\n→ S"
            )
            assert result.get("isError") is None

            await emit(
                "call_tool", name="ask_user", toolCallId="q2", params={"questions": QUESTIONS[:1]}
            )
            found = await one_pending(paths)
            await call(paths, "ask.answer", {"askId": found["askId"], "kind": "reject_once"})
            result = json.loads(await asyncio.wait_for(host.stdout.readline(), 10))["result"]
            assert result["content"][0]["text"] == "The user declined to answer."
        finally:
            host.kill()
            await host.wait()


# -- the fact in the session form ---------------------------------------------------------


async def test_the_session_form_names_the_question_tool_only_while_hage_drives(
    daemon: Daemon, paths
) -> None:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    [form] = daemon.extension_sessions(created["sessionId"])
    assert form["questionTool"] == "fake_ask"
    await call(paths, "session.stop", {"sessionId": created["sessionId"]})
    [form] = daemon.extension_sessions(created["sessionId"])
    assert form["questionTool"] is None
