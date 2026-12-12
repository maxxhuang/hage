"""A claude ask raised by a subagent names that subagent (#133).

Measured on claude 2.1.285: only a subagent's `PermissionRequest` carries `agent_id` and
`agent_type`; its description and `requestShape` are in
`<transcript>/subagents/agent-<id>.meta.json`.

On ACP (claude-agent-acp 0.89.1, measured) the ask has no subagent field;
`toolCall._meta.claudeCode.parentToolUseId` is the `toolUseId` in that same `meta.json` (#138).
"""

from __future__ import annotations

import json

from acp.schema import ToolCallUpdate

from hage.adapters.acp_client import AcpClient
from hage.cli import _main
from hage.daemon import Daemon
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths


def payload(tmp_path, **extra) -> dict:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": "touch x"},
        "cwd": "/nowhere",
        "transcript_path": str(tmp_path / "sess.jsonl"),
        "permission_suggestions": [],
        **extra,
    }


def meta(tmp_path, agent_id: str, **fields) -> None:
    folder = tmp_path / "sess" / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps(fields))


def test_a_main_agent_ask_names_no_subagent(tmp_path):
    tool_call, _ = claude_hook.render_ask(payload(tmp_path))
    assert "subagent" not in tool_call


def test_a_background_subagent_ask_names_it_from_its_meta(tmp_path):
    meta(
        tmp_path,
        "a4dd23dc83851cefd",
        agentType="general-purpose",
        description="Probe omp approval-mode over ACP",
        requestShape="background",
    )
    tool_call, _ = claude_hook.render_ask(
        payload(tmp_path, agent_id="a4dd23dc83851cefd", agent_type="general-purpose")
    )
    assert tool_call["subagent"] == {
        "id": "a4dd23dc83851cefd",
        "type": "general-purpose",
        "description": "Probe omp approval-mode over ACP",
        "background": True,
    }


def test_a_subagent_with_no_meta_is_still_named_by_its_type(tmp_path):
    tool_call, _ = claude_hook.render_ask(payload(tmp_path, agent_id="a1", agent_type="Explore"))
    assert tool_call["subagent"] == {
        "id": "a1",
        "type": "Explore",
        "description": None,
        "background": None,
    }


def test_an_agent_id_that_is_not_a_plain_name_is_not_read_as_a_path(tmp_path):
    tool_call, _ = claude_hook.render_ask(payload(tmp_path, agent_id="../../etc"))
    assert "subagent" not in tool_call


SUBAGENT = {"id": "a1", "type": "general-purpose", "description": "Probe omp", "background": True}


async def test_pending_and_show_name_the_subagent(daemon: Daemon, paths: Paths, capsys):
    daemon.store.create_session(
        session_id="s_q", agent_type="fake", origin="foreign", cwd="/tmp", mode=None, created_at=1.0
    )
    daemon.store.create_ask(
        ask_id="a_q",
        session_id="s_q",
        tool_call_id=None,
        tool_call={"kind": "execute", "title": "Bash(touch x)", "subagent": SUBAGENT},
        options=[{"optionId": "n", "kind": "reject_once", "name": "No"}],
        created_at=2.0,
    )
    assert await _main(["--home", str(paths.home), "pending"]) == 0
    assert "asked by subagent: Probe omp (background)" in capsys.readouterr().out
    assert await _main(["--home", str(paths.home), "show", "a_q"]) == 0
    assert "asked by subagent: Probe omp (background)" in capsys.readouterr().out


def acp_call(parent: str | None) -> ToolCallUpdate:
    meta = {"claudeCode": {"toolName": "Bash", **({"parentToolUseId": parent} if parent else {})}}
    return ToolCallUpdate(tool_call_id="t1", title="touch x", field_meta=meta)


async def acp_ask(tmp_path, monkeypatch, parent: str | None) -> dict:
    adapter = ClaudeAdapter()
    monkeypatch.setattr(
        adapter,
        "transcript_for",
        lambda sid: str(tmp_path / f"{sid}.jsonl") if sid == "sess" else None,
    )
    asked: list[dict] = []

    async def gate(tool_call, options):
        asked.append(tool_call)
        return None

    client = AcpClient(lambda update: None, gate, annotate=adapter._name_subagent)
    await client.request_permission("sess", acp_call(parent), [])
    return asked[0]


async def test_an_acp_subagent_ask_names_it_by_its_parent_call(tmp_path, monkeypatch):
    meta(tmp_path, "aother", toolUseId="toolu_other", agentType="Explore")
    meta(
        tmp_path,
        "af9860084ad8204c1",
        toolUseId="toolu_01Vt",
        agentType="general-purpose",
        description="Run bash command to create file",
        requestShape="background",
    )
    tool_call = await acp_ask(tmp_path, monkeypatch, "toolu_01Vt")
    assert tool_call["subagent"] == {
        "id": "af9860084ad8204c1",
        "type": "general-purpose",
        "description": "Run bash command to create file",
        "background": True,
    }


async def test_an_acp_main_agent_ask_names_no_subagent(tmp_path, monkeypatch):
    meta(tmp_path, "a1", toolUseId="toolu_01Vt")
    tool_call = await acp_ask(tmp_path, monkeypatch, None)
    assert "subagent" not in tool_call


async def test_an_acp_subagent_with_no_meta_is_still_a_subagent(tmp_path, monkeypatch):
    tool_call = await acp_ask(tmp_path, monkeypatch, "toolu_gone")
    assert tool_call["subagent"] == {
        "id": None,
        "type": None,
        "description": None,
        "background": None,
    }
