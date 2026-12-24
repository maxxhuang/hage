"""A claude subagent's ask can be handed back to claude's own dialog (#134).

Measured on claude 2.1.285: for a subagent's call claude shows its dialog only after the
`PermissionRequest` hook ends with no decision. hage hands an ask-rule call back at once,
and any other held subagent ask on demand. A handed-back ask stays pending until claude's
own events end it.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_claude_ask_ends import asked, attention, daemon, hook, settings, shown  # noqa: F401

from hage.cli import _main
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude import rules as claude_rules
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.store import _MIGRATIONS, Store

SUBAGENT = {"agent_id": "a5a2424bde65dfec3", "agent_type": "general-purpose"}
SUBAGENT_NO = (
    "Permission for this tool use was denied. The tool use was rejected (eg. if it"
    " was a file edit, the new_string was NOT written to the file). Try a different"
    " approach or report the limitation to complete your task."
)


@pytest.fixture
def ask_rule() -> None:
    Path(os.environ[claude_rules.REMOTE_ENV]).write_text(
        json.dumps({"permissions": {"ask": ["Bash(rm -rf *)"]}})
    )


def batch(tool_use_id: str, response: str) -> dict:
    return hook(
        "PostToolBatch",
        **SUBAGENT,
        tool_calls=[
            {
                "tool_name": "Bash",
                "tool_input": {"command": "rm -rf /tmp/x"},
                "tool_use_id": tool_use_id,
                "tool_response": response,
            }
        ],
    )


async def refused(paths, method: str, params: dict) -> str:
    with pytest.raises(Exception) as raised:
        await call(paths, method, params)
    return str(raised.value)


def test_a_no_at_a_subagents_dialog_did_not_run():
    ending = claude_hook._batch_ending({"tool_use_id": "t1", "tool_response": SUBAGENT_NO})
    assert (ending.result, ending.ended_by) == ("not-run", "dialog")
    assert "(subagent)" in ending.note


def test_an_empty_batch_ends_nothing():
    assert claude_hook.read(batch("x", "")["payload"] | {"tool_calls": []}).action == "pass"


async def test_an_ask_rule_subagent_ask_is_handed_back_at_once(
    paths, adapter, settings, ask_rule
) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_1", **SUBAGENT)
        released = await asyncio.wait_for(parked, 2)
        assert released["stdout"] is None and released["handedBack"] is True
        pending = (await call(paths, "ask.pending"))["asks"]
        assert pending[0]["handedBackAt"] and not pending[0]["canHandBack"]
        assert pending[0]["subagent"]["type"] == "general-purpose"
        assert await attention(paths, ask) == "blocked-on-you"
        assert (await shown(paths, ask))["options"][0]["kind"] == "reject_once"

        message = await refused(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        assert "handed back" in message and "claude's terminal" in message

        await call(paths, "hook.permission", batch("toolu_1", SUBAGENT_NO))
        ended = await shown(paths, ask)
        assert (ended["state"], ended["endedBy"], ended["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )


async def test_a_held_subagent_ask_is_handed_back_on_demand(paths, adapter, settings) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_2", **SUBAGENT)
        assert ask["canHandBack"] and not ask["handedBackAt"]
        handed = await call(paths, "ask.handBack", {"askId": ask["askId"]})
        assert handed["handedBackAt"]
        released = await asyncio.wait_for(parked, 2)
        assert released["stdout"] is None and released["handedBack"] is True
        assert (await shown(paths, ask))["state"] == "pending"

        assert "already handed back" in await refused(
            paths, "ask.handBack", {"askId": ask["askId"]}
        )
        await call(
            paths,
            "hook.permission",
            hook("PostToolUse", tool_use_id="toolu_2", tool_response={"stdout": ""}, **SUBAGENT),
        )
        ended = await shown(paths, ask)
        assert (ended["state"], ended["endedBy"], ended["result"]) == (
            "ended-elsewhere",
            "dialog",
            "ran",
        )
        assert "ended at claude's own dialog" in await refused(
            paths, "ask.handBack", {"askId": ask["askId"]}
        )


async def test_a_main_agent_ask_is_not_handed_back(paths, adapter, settings) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_3")
        assert not ask["canHandBack"]
        assert "main agent" in await refused(paths, "ask.handBack", {"askId": ask["askId"]})
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await asyncio.wait_for(parked, 2))["stdout"] is not None


async def test_an_agent_with_no_dialog_after_the_hook_is_not_handed_back(
    paths, adapter, settings
) -> None:
    class NoDialog(claude_hook.ClaudeHook):
        hands_back_to_dialog = False

    no_dialog = ClaudeAdapter()
    no_dialog.hook = NoDialog()
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "claude": no_dialog}):
        parked, ask = await asked(paths, "toolu_4", **SUBAGENT)
        assert "shows no dialog" in await refused(paths, "ask.handBack", {"askId": ask["askId"]})
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asyncio.wait_for(parked, 2)


async def test_a_handed_back_ask_ends_when_the_agent_exits(
    paths, adapter, settings, ask_rule
) -> None:
    async with daemon(paths, adapter) as d:
        parked, ask = await asked(paths, "toolu_5", **SUBAGENT)
        await asyncio.wait_for(parked, 2)
        d.asks.process_gone(ask["sessionId"], "claude", None)
        ended = await shown(paths, ask)
        assert (ended["state"], ended["endedBy"], ended["result"]) == (
            "ended-elsewhere",
            "nobody",
            "not-run",
        )


async def test_pending_and_handback_on_the_command_line(paths, adapter, settings, capsys) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_6", **SUBAGENT)
        assert await _main(["--home", str(paths.home), "pending"]) == 0
        out = capsys.readouterr().out
        assert "asked by subagent: general-purpose" in out
        assert f"hage handback {ask['askId']}" in out
        assert await _main(["--home", str(paths.home), "handback", ask["askId"]]) == 0
        assert "handed back" in capsys.readouterr().out
        await asyncio.wait_for(parked, 2)
        assert await _main(["--home", str(paths.home), "pending"]) == 0
        out = capsys.readouterr().out
        assert "handed back: answer it at the agent's own dialog" in out
        assert "offers:" not in out


def test_an_old_store_gains_the_handed_back_column(tmp_path) -> None:
    path = tmp_path / "hage.db"
    before = next(i for i, m in enumerate(_MIGRATIONS) if "handed_back_at" in m)
    conn = sqlite3.connect(path, isolation_level=None)
    for i, script in enumerate(_MIGRATIONS[:before]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.close()
    store = Store.open(path)
    store.create_session(
        session_id="s1",
        agent_type="claude",
        origin="foreign",
        cwd="/tmp",
        mode=None,
        created_at=1.0,
    )
    store.create_ask(
        ask_id="a1", session_id="s1", tool_call_id=None, tool_call={}, options=[], created_at=2.0
    )
    assert store.hand_back("a1", 3.0).handed_back_at == 3.0
    store.close()
