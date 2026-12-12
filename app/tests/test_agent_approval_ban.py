"""An agent session cannot allow, deny, answer or hand back an ask."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import pytest
from conftest import call, gated

from hage.cli import RemoteError, _main
from hage.daemon import Daemon

QUESTION = [
    {
        "optionId": "answer",
        "kind": "answer",
        "name": "Answer the questions",
        "questions": [
            {
                "question": "Colour?",
                "header": "Colour",
                "choices": ["Blue", "Red"],
                "multiSelect": False,
            }
        ],
    },
    {"optionId": "reject_once", "kind": "reject_once", "name": "No"},
]


@dataclass
class Pending:
    daemon: Daemon
    session_id: str
    agent_session_id: str
    ask_id: str
    task: Any


async def pending(paths, adapter, daemon, **kw) -> Pending:
    created, task = await gated(paths, adapter, daemon, **kw)
    return Pending(
        daemon,
        created["sessionId"],
        created["agentSessionId"],
        daemon.store.pending_asks()[0].ask_id,
        task,
    )


@pytest.fixture
async def ask(paths, adapter, daemon):
    made = await pending(paths, adapter, daemon)
    yield made
    made.task.cancel()


@pytest.fixture
async def question(paths, adapter, daemon):
    made = await pending(
        paths,
        adapter,
        daemon,
        tool_call={"toolCallId": "q1", "kind": "other", "title": "AskUserQuestion", "rawInput": {}},
        options=QUESTION,
    )
    yield made
    made.task.cancel()


async def run(paths, *argv) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def refused(paths, *argv) -> str:
    with pytest.raises(RemoteError) as error:
        await run(paths, *argv)
    return str(error.value)


async def test_an_agent_session_cannot_allow_an_ask(paths, ask, monkeypatch):
    monkeypatch.setenv("FAKE_SESSION_ID", ask.agent_session_id)
    assert "only the human" in await refused(paths, "allow", ask.ask_id)
    assert ask.daemon.store.get_ask(ask.ask_id).state == "pending"


@pytest.mark.parametrize(
    "argv", [["deny"], ["deny", "--always"], ["deny", "-m", "use rg"], ["handback"]]
)
async def test_an_agent_session_cannot_deny_or_hand_back_an_ask(paths, ask, monkeypatch, argv):
    monkeypatch.setenv("FAKE_SESSION_ID", ask.agent_session_id)
    assert "only the human" in await refused(paths, argv[0], ask.ask_id, *argv[1:])
    row = ask.daemon.store.get_ask(ask.ask_id)
    assert row.state == "pending" and row.handed_back_at is None and row.feedback is None


async def test_an_agent_session_cannot_answer_a_question_with_hage_answer(
    paths, question, monkeypatch
):
    monkeypatch.setenv("FAKE_SESSION_ID", question.agent_session_id)
    assert "only the human" in await refused(paths, "answer", question.ask_id, "1=Blue")
    assert question.daemon.store.get_ask(question.ask_id).state == "pending"


async def test_an_agent_session_cannot_answer_a_question_on_the_socket(paths, question):
    with pytest.raises(RemoteError) as error:
        await call(
            paths,
            "ask.answer",
            {
                "askId": question.ask_id,
                "kind": "answer",
                "answers": {"Colour?": "Blue"},
                "env": {"FAKE_SESSION_ID": question.agent_session_id},
            },
        )
    assert "only the human" in str(error.value)


async def test_the_cli_sends_each_agents_own_session_variable(paths, adapter, ask, monkeypatch):
    """The daemon names the variables; the CLI keeps no list of its own."""
    adapter.session_env = "FAKE_CONVERSATION"
    monkeypatch.setenv("FAKE_CONVERSATION", ask.agent_session_id)
    assert "only the human" in await refused(paths, "allow", ask.ask_id)


async def test_an_agent_found_above_the_command_cannot_allow(paths, ask):
    ask.daemon.live_pids[ask.session_id] = os.getppid()
    assert "only the human" in await refused(paths, "allow", ask.ask_id)


async def test_a_caller_hage_cannot_identify_counts_as_the_human(paths, ask, monkeypatch):
    monkeypatch.setenv("FAKE_SESSION_ID", "not-a-session-hage-knows")
    assert await run(paths, "allow", ask.ask_id) == 0
    assert await ask.task == {"outcome": "selected", "optionId": "allow-once"}
