"""`hage.asks.answer`: an extension answers a Question ask for the human (ADR 0006, #492)."""

from __future__ import annotations

import time

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage import extension_host

PROBE = """
from pydantic import RootModel

from hage.extension_api import Hage


class Anything(RootModel):
    root: object = None


def register(hage: Hage) -> None:
    def loose(name, fn):
        hage.rpc(name, lambda p, call: fn(p.root), params=Anything, result=Anything)

    loose("get", lambda p: hage.asks.get(p["askId"]))
    loose("answer", lambda p: hage.asks.answer(p["askId"], p["answers"], rule=p["rule"]))
"""

COLOUR = "Which colour?"
SIZES = "Which sizes?"
QUESTION = [
    {
        "optionId": "answer",
        "name": "Answer",
        "kind": "answer",
        "questions": [
            {"question": COLOUR, "header": "Colour", "choices": ["Blue", "Red"]},
            {
                "question": SIZES,
                "header": "Sizes",
                "choices": ["S", "M", "L"],
                "multiSelect": True,
            },
        ],
    },
    {"optionId": "decline", "name": "Decline to answer", "kind": "reject_once"},
]
PERMISSION = [
    {"optionId": "allow_once", "name": "Yes", "kind": "allow_once"},
    {"optionId": "reject_once", "name": "No", "kind": "reject_once"},
]
PLAN = [
    {"optionId": "allow_always", "name": "Yes, auto-accept edits", "kind": "allow_always"},
    {"optionId": "allow_once", "name": "Yes, manually approve edits", "kind": "allow_once"},
    {"optionId": "reject_once", "name": "No, keep planning", "kind": "reject_once"},
]
GOOD = {COLOUR: "Blue", SIZES: ["S", "L"]}


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


def _acting(paths, on: bool = True) -> None:
    paths.settings.write_text('{"assistantActing": %s}' % ("true" if on else "false"))


async def _held_ask(paths, daemon, options) -> tuple[str, str]:
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    ask_id = daemon.asks.open_gate(sid, {"toolCallId": "t1", "title": "asks"}, options)
    return sid, ask_id


async def _answer(paths, ask_id, answers=GOOD, rule="r_push"):
    return await call(
        paths, "ext.probe.answer", {"askId": ask_id, "answers": answers, "rule": rule}
    )


async def test_an_extension_answers_a_question_ask_for_the_human_with_the_rule(paths, adapter):
    write_ext(paths.home / "extensions", "probe", daemon=PROBE)
    _acting(paths)
    async with running_daemon(paths, adapter) as daemon:
        _, ask_id = await _held_ask(paths, daemon, QUESTION)
        result = await _answer(paths, ask_id)
        chosen = await daemon.asks._waiters[ask_id].future
        shown = await call(paths, "ask.show", {"askId": ask_id})
    assert result == {"answered": True, "refused": None, "reason": None, "askId": ask_id}
    assert chosen == "answer"
    assert shown["state"] == "answered"
    assert shown["answers"] == {COLOUR: "Blue", SIZES: "S, L"}
    assert shown["answeredBy"] == "the Assistant, for the human (rule r_push)"


async def test_an_extension_reads_the_ask_it_answers(paths, adapter):
    write_ext(paths.home / "extensions", "probe", daemon=PROBE)
    async with running_daemon(paths, adapter) as daemon:
        sid, ask_id = await _held_ask(paths, daemon, QUESTION)
        got = await call(paths, "ext.probe.get", {"askId": ask_id})
        missing = await call(paths, "ext.probe.get", {"askId": "a_nothing"})
    assert (got["askId"], got["sessionId"], got["state"]) == (ask_id, sid, "pending")
    assert got["options"][0]["questions"][0]["choices"] == ["Blue", "Red"]
    assert missing is None


@pytest.mark.parametrize(
    ("acting", "options", "answers", "refused", "says"),
    [
        (False, QUESTION, GOOD, "acting-off", "assistantActing"),
        (True, PERMISSION, GOOD, "not-a-question", "permission"),
        (True, PLAN, GOOD, "not-a-question", "plan approval"),
        (True, QUESTION, {COLOUR: "Green", SIZES: ["S"]}, "not-an-option", "Green"),
        (True, QUESTION, {COLOUR: "Blue", SIZES: ["S", "XL"]}, "not-an-option", "XL"),
        (True, QUESTION, {COLOUR: ["Blue", "Red"], SIZES: ["S"]}, "not-an-option", "one"),
        (True, QUESTION, {COLOUR: "Blue"}, "incomplete", SIZES),
        (True, QUESTION, {**GOOD, "Why?": "Blue"}, "incomplete", "Why?"),
    ],
)
async def test_each_refused_case_says_why_and_leaves_the_ask_to_the_human(
    paths, adapter, acting, options, answers, refused, says
):
    write_ext(paths.home / "extensions", "probe", daemon=PROBE)
    _acting(paths, acting)
    async with running_daemon(paths, adapter) as daemon:
        _, ask_id = await _held_ask(paths, daemon, options)
        result = await _answer(paths, ask_id, answers)
        shown = await call(paths, "ask.show", {"askId": ask_id})
        waiting = not daemon.asks._waiters[ask_id].future.done()
    assert (result["answered"], result["refused"]) == (False, refused)
    assert says in result["reason"]
    assert shown["state"] == "pending" and waiting


async def test_a_closed_or_unknown_ask_is_refused_with_the_reason(paths, adapter):
    write_ext(paths.home / "extensions", "probe", daemon=PROBE)
    _acting(paths)
    async with running_daemon(paths, adapter) as daemon:
        _, ask_id = await _held_ask(paths, daemon, QUESTION)
        await call(
            paths, "ask.answer", {"askId": ask_id, "kind": "reject_once", "answeredBy": "web"}
        )
        again = await _answer(paths, ask_id)
        unknown = await _answer(paths, "a_nothing")
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store.create_ask(
            ask_id="a_observed",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=QUESTION,
            created_at=time.time(),
        )
        unheld = await _answer(paths, "a_observed")
    assert (again["refused"], unknown["refused"], unheld["refused"]) == ("closed",) * 3
    assert all(r["reason"] for r in (again, unknown, unheld))


async def test_a_bad_rule_is_an_error(paths, adapter):
    write_ext(paths.home / "extensions", "probe", daemon=PROBE)
    _acting(paths)
    async with running_daemon(paths, adapter) as daemon:
        _, ask_id = await _held_ask(paths, daemon, QUESTION)
        with pytest.raises(Exception, match="rule"):
            await _answer(paths, ask_id, rule="  ")
