"""A form elicitation is a Question ask (#425): each schema field by its type, the answers
back as the schema's values, and one reply per ending."""

from __future__ import annotations

import pytest

from hage.adapters import elicitation
from hage.adapters.base import Choice

# claude-agent-acp 0.89.1: AskUserQuestion with two questions, the second multi-select.
CLAUDE = {
    "type": "object",
    "properties": {
        "question_0": {
            "type": "string",
            "title": "Colour",
            "description": "Which colour?",
            "oneOf": [
                {"const": "Blue", "title": "Blue"},
                {"const": "Red", "title": "Red", "description": "warm"},
            ],
        },
        "question_0_custom": {"type": "string", "title": "Other"},
        "question_1": {
            "type": "array",
            "description": "Which sizes?",
            "items": {"anyOf": [{"const": "S", "title": "S"}, {"const": "M", "title": "M"}]},
        },
        "question_1_custom": {"type": "string", "title": "Other"},
    },
}
# A lone claude question: the message carries the text and the field is bare.
LONE = {
    "type": "object",
    "properties": {
        "question_0": {
            "type": "string",
            "oneOf": [{"const": "yes", "title": "Yes, go on"}, {"const": "no", "title": "No"}],
        },
        "question_0_custom": {"type": "string", "title": "Other"},
    },
}
# An MCP server's form: every primitive type.
MIXED = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "title": "Your name"},
        "age": {"type": "integer", "title": "Age"},
        "ratio": {"type": "number", "description": "A ratio"},
        "ok": {"type": "boolean", "title": "Proceed?"},
        "env": {"type": "string", "enum": ["dev", "prod"]},
    },
}


def test_each_schema_field_shows_by_its_type() -> None:
    shown = elicitation.questions(elicitation.fields(MIXED, "Fill this in"))
    assert [(q["question"], q["kind"], q["choices"], q["multiSelect"]) for q in shown] == [
        ("Your name", "text", [], False),
        ("Age", "integer", [], False),
        ("A ratio", "number", [], False),
        ("Proceed?", "boolean", ["Yes", "No"], False),
        ("env", "choice", ["dev", "prod"], False),
    ]


def test_claudes_custom_field_shows_beside_its_question_not_as_its_own() -> None:
    found = elicitation.fields(CLAUDE, "Please answer the following questions.")
    assert [(f.key, f.custom_key, f.multi) for f in found] == [
        ("question_0", "question_0_custom", False),
        ("question_1", "question_1_custom", True),
    ]
    shown = elicitation.questions(found)
    assert [(q["question"], q["header"], q["choices"]) for q in shown] == [
        ("Which colour?", "Colour", ["Blue", "Red"]),
        ("Which sizes?", "", ["S", "M"]),
    ]


def test_a_lone_field_takes_the_message_as_its_question() -> None:
    [only] = elicitation.fields(LONE, "Delete the branch?")
    assert (only.question, list(only.choices)) == ("Delete the branch?", ["Yes, go on", "No"])
    # Measured on claude-agent-acp 0.89.1: a lone question's field is titled by its header.
    titled = {"properties": {"question_0": {**LONE["properties"]["question_0"], "title": "Colour"}}}
    [only] = elicitation.fields(titled, "Which colour?")
    assert (only.question, only.header) == ("Which colour?", "Colour")


def test_the_ask_offers_answer_with_the_questions_and_a_decline() -> None:
    offered = elicitation.options(elicitation.fields(LONE, "Delete the branch?"))
    assert [(o["kind"], o["optionId"]) for o in offered] == [
        ("answer", "answer"),
        ("reject_once", "decline"),
    ]
    assert offered[0]["questions"][0]["question"] == "Delete the branch?"
    assert "takesFeedback" not in offered[1]


@pytest.mark.parametrize(
    "answers,expected",
    [
        (
            {"Which colour?": "Blue", "Which sizes?": "S, M"},
            {"question_0": "Blue", "question_1": ["S", "M"]},
        ),
        # Own words go to the custom field; a label goes back as its `const`.
        (
            {"Which colour?": "Teal", "Which sizes?": "S, XL"},
            {"question_0_custom": "Teal", "question_1": ["S"], "question_1_custom": "XL"},
        ),
        # A pick with a note: the pick stays the answer, the note rides in the custom field.
        (
            {"Which colour?": "Red, but darker", "Which sizes?": "M"},
            {"question_0": "Red", "question_0_custom": "but darker", "question_1": ["M"]},
        ),
    ],
)
def test_answers_go_back_as_the_schemas_values(answers, expected) -> None:
    found = elicitation.fields(CLAUDE, "Please answer the following questions.")
    assert elicitation.content(found, answers) == expected


def test_a_label_goes_back_as_its_const() -> None:
    found = elicitation.fields(LONE, "Delete the branch?")
    assert elicitation.content(found, {"Delete the branch?": "Yes, go on"}) == {"question_0": "yes"}


def test_numbers_booleans_and_enums_take_their_types() -> None:
    found = elicitation.fields(MIXED, "Fill this in")
    answers = {"Your name": "Ann", "Age": "42", "A ratio": "0.5", "Proceed?": "Yes", "env": "prod"}
    assert elicitation.content(found, answers) == {
        "name": "Ann",
        "age": 42,
        "ratio": 0.5,
        "ok": True,
        "env": "prod",
    }
    # Words where a number was asked stay the human's words rather than vanish.
    assert elicitation.content(found, {"Age": "forty"}) == {"age": "forty"}


def test_two_fields_with_one_text_get_distinct_questions() -> None:
    schema = {
        "properties": {
            "a": {"type": "string", "title": "Name"},
            "b": {"type": "string", "title": "Name"},
        }
    }
    assert [f.question for f in elicitation.fields(schema, "m")] == ["Name", "Name (b)"]


def test_each_ending_has_one_reply() -> None:
    found = elicitation.fields(LONE, "Delete the branch?")
    accepted = elicitation.reply(found, Choice("answer", {"Delete the branch?": "No"}))
    assert accepted.model_dump(by_alias=True, exclude_none=True) == {
        "action": "accept",
        "content": {"question_0": "no"},
    }
    assert elicitation.reply(found, "decline").action == "decline"
    assert elicitation.reply(found, None).action == "cancel"


# -- through the daemon: each ending (#263 decision 2) ------------------------------

import asyncio  # noqa: E402

from conftest import FakeAdapter, FakeAgentSession, call  # noqa: E402

from hage.cli import RemoteError, _main  # noqa: E402
from hage.daemon import Daemon  # noqa: E402
from hage.paths import Paths  # noqa: E402


async def session(paths: Paths, adapter: FakeAdapter) -> tuple[str, FakeAgentSession]:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    return created["sessionId"], adapter.created[-1]


def form(agent: FakeAgentSession, call_id: str = "ask-1") -> asyncio.Task:
    return asyncio.create_task(
        agent.elicit("Please answer the following questions.", CLAUDE, call_id)
    )


async def pending(daemon: Daemon) -> list:
    for _ in range(200):
        asks = daemon.store.pending_asks()
        if asks:
            return asks
        await asyncio.sleep(0.01)
    raise AssertionError("expected a pending ask")


async def bounded(awaitable, seconds: float = 2.0):
    return await asyncio.wait_for(awaitable, seconds)


async def test_a_form_opens_a_question_ask_with_no_deadline(daemon, paths, adapter):
    sid, agent = await session(paths, adapter)
    asking = form(agent)
    [ask] = await pending(daemon)
    assert (ask.session_id, ask.tool_call_id, ask.deadline_at) == (sid, "ask-1", None)
    assert ask.tool_call["title"] == "Please answer the following questions."
    assert [o["kind"] for o in ask.options] == ["answer", "reject_once"]
    shown = await call(paths, "ask.pending")
    assert shown["asks"][0]["kinds"] == ["answer", "reject_once"]
    assert (await call(paths, "session.list"))["sessions"][0]["attention"] == "blocked-on-you"
    asking.cancel()


async def test_answered_accepts_with_the_content(daemon, paths, adapter):
    sid, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    answered = await call(
        paths,
        "ask.answer",
        {
            "askId": ask_id,
            "kind": "answer",
            "answers": {"Which colour?": "Teal", "Which sizes?": "S, M"},
        },
    )
    assert answered["kind"] == "answer"
    assert await bounded(asking) == {
        "action": "accept",
        "content": {"question_0_custom": "Teal", "question_1": ["S", "M"]},
    }
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.chosen_kind) == ("answered", "answer")
    assert record.answers == {"Which colour?": "Teal", "Which sizes?": "S, M"}


async def test_hage_answer_answers_a_form_by_number(daemon, paths, adapter, capsys):
    _, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    home = ["--home", str(paths.home)]
    assert await _main([*home, "show", ask_id]) == 0
    out = capsys.readouterr().out
    assert "1. Which colour?" in out and "- Blue" in out
    assert "2. Which sizes?  (pick one or more)" in out
    assert await _main([*home, "answer", ask_id, "1=Blue", "2=S,M"]) == 0
    assert await bounded(asking) == {
        "action": "accept",
        "content": {"question_0": "Blue", "question_1": ["S", "M"]},
    }


async def test_a_human_decline_is_answered_and_replies_decline(daemon, paths, adapter):
    _, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "reject_once"})
    assert await bounded(asking) == {"action": "decline"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.chosen_kind) == ("answered", "reject_once")


async def test_a_decline_takes_no_feedback(daemon, paths, adapter):
    _, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    with pytest.raises(RemoteError) as exc:
        await call(
            paths, "ask.answer", {"askId": ask_id, "kind": "reject_once", "feedback": "later"}
        )
    assert "cannot receive text" in str(exc.value)
    asking.cancel()


@pytest.mark.parametrize(
    "method,word", [("session.cancel", "interrupted"), ("session.stop", "stopped")]
)
async def test_an_interrupt_or_stop_cancels_the_ask_and_replies_cancel(
    daemon, paths, adapter, method, word
):
    sid, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    await call(paths, method, {"sessionId": sid})
    assert await bounded(asking) == {"action": "cancel"}
    record = daemon.store.get_ask(ask_id)
    assert record.state == "cancelled" and word in record.note


async def test_a_withdrawn_form_ends_elsewhere_by_nobody(daemon, paths, adapter):
    _, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    agent.emit({"sessionUpdate": "permission_withdrawn", "toolCallId": "ask-1"})
    assert await bounded(asking) == {"action": "cancel"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == (
        "ended-elsewhere",
        "nobody",
        "unknown",
    )
    with pytest.raises(RemoteError):
        await call(
            paths,
            "ask.answer",
            {
                "askId": ask_id,
                "kind": "answer",
                "answers": {"Which colour?": "Blue", "Which sizes?": "S"},
            },
        )


async def test_a_daemon_stop_leaves_the_ask_unreachable(daemon, paths, adapter):
    _, agent = await session(paths, adapter)
    asking = form(agent)
    ask_id = (await pending(daemon))[0].ask_id
    daemon.asks.close_all("the daemon stopped while this ask was open")
    assert await bounded(asking) == {"action": "cancel"}
    record = daemon.store.get_ask(ask_id)
    assert (record.state, record.ended_by, record.result) == ("unreachable", "nobody", "unknown")
