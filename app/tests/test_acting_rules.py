"""Acting rules in a daemon (#501, decided in #262, ADR 0006): only the human writes them, in hage
web or `hage assistant rules`; they are matched on recorded turns and Question asks. No real
model: a fake driver answers."""

from __future__ import annotations

import asyncio
import shutil

import pytest
from conftest import call, running_daemon
from test_extension_asks_answer import COLOUR, PERMISSION, QUESTION, SIZES
from test_loose_end_feed import GATE, Driver, checked, turn_ended

from hage import extension_host
from hage.cli import RemoteError, _main
from hage.extension_host import BUILTINS
from hage.inference import Inference

ID = "assistant"
PUSH = {
    "kind": "approval",
    "condition": "the agent waits to push a branch",
    "answer": "Yes, push it.",
}


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def new(paths) -> dict:
    return await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})


async def web(paths, method, params):
    return await call(
        paths, "extensions.fromWeb", {"method": f"ext.{ID}.{method}", "params": params}
    )


async def hage(paths, capsys, monkeypatch, *argv, as_=None) -> tuple[int, str, str]:
    if as_ is None:
        monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("FAKE_SESSION_ID", as_)
    capsys.readouterr()
    code = await _main(["--home", str(paths.home), *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


async def test_the_human_writes_acting_rules_in_hage_web_only(paths, adapter):
    async with running_daemon(paths, adapter):
        saved = await web(paths, "setActingRules", {"rules": [PUSH]})
        with pytest.raises(RemoteError, match="human"):
            await call(paths, f"ext.{ID}.setActingRules", {"rules": []})
        with pytest.raises(RemoteError, match="human"):
            await call(paths, f"ext.{ID}.addActingRule", PUSH)
        added = await web(paths, "addActingRule", {**PUSH, "act": "never", "scope": "task:k_1"})
        listed = await call(paths, f"ext.{ID}.actingRules", {})
    [rule] = saved["rules"]
    assert rule["id"].startswith("r_") and rule["on"] and rule["act"] == "act"
    assert [r["act"] for r in added["rules"]] == ["act", "never"]
    assert listed == added


async def test_the_human_adds_and_turns_rules_on_and_off_from_the_shell(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "w"}))[
            "sessionId"
        ]
        code, out, _ = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "rules",
            "add",
            "--scope",
            "session:w",
            "--kind",
            "approval",
            "--condition",
            "push a branch",
            "--answer",
            "Yes, push it.",
            "--off",
        )
        rule_id = out.split()[1]
        assert code == 0 and " off " in out
        code, out, _ = await hage(paths, capsys, monkeypatch, "assistant", "rules", "on", rule_id)
        assert code == 0 and " on " in out
        code, out, _ = await hage(paths, capsys, monkeypatch, "assistant", "rules")
        assert code == 0 and rule_id in out and "push a branch" in out
        assert f"session:{sid}" in out
        code, _, err = await hage(paths, capsys, monkeypatch, "assistant", "rules", "off", "r_no")
        assert code == 1 and "no acting rule" in err


async def test_an_agent_session_cannot_add_or_turn_on_a_rule_but_can_list_them(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter):
        await web(paths, "setActingRules", {"rules": [{**PUSH, "on": False}]})
        [rule] = (await call(paths, f"ext.{ID}.actingRules", {}))["rules"]
        agent = (await new(paths))["agentSessionId"]
        add = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "rules",
            "add",
            "--kind",
            "approval",
            "--condition",
            "c",
            "--answer",
            "a",
            as_=agent,
        )
        on = await hage(
            paths, capsys, monkeypatch, "assistant", "rules", "on", rule["id"], as_=agent
        )
        listed = await hage(paths, capsys, monkeypatch, "assistant", "rules", "list", as_=agent)
        after = (await call(paths, f"ext.{ID}.actingRules", {}))["rules"]
    assert [add[0], on[0]] == [1, 1]
    assert all("only the human" in r[2] for r in (add, on))
    assert listed[0] == 0 and rule["id"] in listed[1]
    assert after == [rule]


def act_reply(*numbers):
    return {
        "leaves": True,
        "items": [
            {"kind": "approval", "words": "Say the word and I will push.", "act": list(numbers)}
        ],
        "reply": "Yes, push.",
    }


async def test_a_turn_end_in_scope_gets_the_match_and_a_rule_out_of_scope_is_not_read(
    paths, adapter
):
    driver = Driver(act_reply(1))
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid = (await new(paths))["sessionId"]
        other = (await new(paths))["sessionId"]
        await web(
            paths,
            "setActingRules",
            {
                "rules": [
                    {**PUSH, "scope": f"session:{sid}"},
                    {**PUSH, "condition": "elsewhere only", "scope": f"session:{other}"},
                    {**PUSH, "condition": "a rule that is off", "on": False},
                ]
            },
        )
        turn_ended(daemon, sid, GATE)
        [item] = await checked(paths, daemon)
        [rule_id] = [r["id"] for r in (await call(paths, f"ext.{ID}.actingRules", {}))["rules"]][:1]
    system = driver.calls[0][1]
    assert "the agent waits to push a branch" in system
    assert "elsewhere only" not in system and "a rule that is off" not in system
    assert item["acting"] == {"state": "act", "rule": rule_id, "answer": "Yes, push it."}


async def item_matched(paths, daemon, item_id, limit=3.0) -> dict:
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while True:
        await daemon.extensions.drain()
        got = (await call(paths, f"ext.{ID}.item", {"id": item_id}))["item"]
        if got and got.get("acting"):
            return got
        if loop.time() > end:
            raise AssertionError(f"no match: {got}")
        await asyncio.sleep(0.02)


async def test_a_question_ask_covered_by_a_rule_gets_its_own_model_call_and_the_answers(
    paths, adapter
):
    reply = {"matches": [{"rule": 1, "answers": {COLOUR: "Blue", SIZES: ["S"]}}]}
    driver = Driver(reply)
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid = (await new(paths))["sessionId"]
        await web(
            paths,
            "setActingRules",
            {
                "rules": [
                    {"kind": "decision", "condition": "colour and size", "answer": "Blue, small"}
                ]
            },
        )
        ask_id = daemon.asks.open_gate(sid, {"toolCallId": "t1", "title": "asks"}, QUESTION)
        got = await item_matched(paths, daemon, f"ask/{ask_id}")
    assert got["acting"]["state"] == "act"
    assert got["acting"]["answers"] == {COLOUR: "Blue", SIZES: ["S"]}
    assert COLOUR in driver.calls[0][2] and "colour and size" in driver.calls[0][1]


async def test_no_model_call_for_an_ask_without_a_rule_or_for_a_permission_ask(paths, adapter):
    driver = Driver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid = (await new(paths))["sessionId"]
        daemon.asks.open_gate(sid, {"toolCallId": "t1", "title": "asks"}, QUESTION)
        await checked(paths, daemon)
        await web(paths, "setActingRules", {"rules": [{**PUSH, "kind": "approval"}]})
        daemon.asks.open_gate(sid, {"toolCallId": "t2", "title": "run?"}, PERMISSION)
        items = await checked(paths, daemon)
    assert len(items) == 2 and all(i["acting"] is None for i in items)
    assert driver.calls == []
