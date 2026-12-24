"""Each agent's hook part alone: recorded payloads in, `HookCall` and facts out, no daemon."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import test_agy_hook as agy
import test_claude_ask_ends as claude
import test_codex_hook as codex
import test_omp_observe as omp
import test_pi_liveness as pi
from conftest import every_adapter

from hage.adapters.base import HookCall, UnsupportedOperation
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy import policy as agy_policy

PARTS = {key: adapter.hook for key, adapter in every_adapter().items()}
ALLOW = {"optionId": "allow_once", "name": "Allow", "kind": "allow_once"}


@pytest.mark.parametrize(
    "key,message,action,session",
    [
        ("claude", claude.hook("PermissionRequest"), "ask", claude.SESSION),
        ("agy", agy.run_command(), "ask", agy.CONVERSATION),
        ("omp", omp.requested(), "observe", omp.SESSION),
        ("pi", {"event": "session_start", "payload": pi.payload()}, "hold", pi.SESSION),
        ("codex", {"payload": codex.permission()}, "ask", codex.SESSION),
    ],
)
def test_each_part_reads_its_agents_recorded_event(key, message, action, session) -> None:
    hook = PARTS[key].read(message.get("event"), message["payload"], None)
    assert (hook.action, hook.agent_session_id) == (action, session)


@pytest.mark.parametrize(
    "key,message,session",
    [
        ("claude", claude.hook("Stop"), claude.SESSION),
        ("agy", agy.event("Stop"), agy.CONVERSATION),
        ("omp", {"event": "agent_end", "payload": omp.payload()}, omp.SESSION),
        ("pi", {"event": "agent_end", "payload": pi.payload()}, pi.SESSION),
    ],
)
def test_each_part_reads_its_agents_turn_end(key, message, session) -> None:
    hook = PARTS[key].read(message.get("event"), message["payload"], None)
    assert (hook.turn_end, hook.agent_session_id) == (True, session)


def test_a_tool_event_is_no_turn_end() -> None:
    message = claude.hook("PreToolUse", tool_use_id="t1")
    assert PARTS["claude"].read(None, message["payload"], None).turn_end is False


@pytest.mark.parametrize(
    "key,message,agent_pid",
    [
        ("claude", claude.hook("PermissionRequest"), None),
        ("agy", agy.run_command(), 4242),
        ("omp", omp.requested(), None),
        ("pi", {"event": "session_start", "payload": pi.payload()}, None),
        ("codex", {"payload": codex.permission()}, None),
    ],
)
def test_only_an_agent_that_starts_its_hook_itself_is_the_hook_s_parent(
    key, message, agent_pid
) -> None:
    assert PARTS[key].read(message.get("event"), message["payload"], 4242).agent_pid == agent_pid


def test_agy_s_ask_comes_with_agy_s_policy(agy_policy_files, monkeypatch) -> None:
    monkeypatch.setattr(agy_policy, "_argv", lambda pid: ["agy"])
    (agy_policy_files / "settings.json").write_text(json.dumps({agy_policy.KEY: "request-review"}))
    message = agy.run_command()
    hook = PARTS["agy"].read(message["event"], message["payload"], 4242)
    assert hook.options == [agy_hook.DENY]
    assert hook.tool_call["agentPolicy"]["policy"] == "request-review"
    assert "own dialog" in hook.foreign_pass


@pytest.mark.parametrize(
    "key,facts",
    [
        (
            "claude",
            dict(
                ask_tools=None,
                ask_deadline=None,
                gated_in_band=True,
                hands_back_to_dialog=True,
                drop_wait=1.0,
            ),
        ),
        (
            "agy",
            dict(
                ask_tools=agy_hook.ASK_TOOLS,
                ask_deadline=agy_hook.ASK_DEADLINE,
                gated_in_band=False,
                hands_back_to_dialog=False,
                drop_wait=None,
            ),
        ),
        (
            "omp",
            dict(
                ask_tools=None,
                ask_deadline=None,
                gated_in_band=True,
                hands_back_to_dialog=False,
                drop_wait=None,
            ),
        ),
        (
            "pi",
            dict(
                ask_tools=None,
                ask_deadline=None,
                gated_in_band=True,
                hands_back_to_dialog=False,
                drop_wait=None,
            ),
        ),
        (
            "codex",
            dict(
                ask_tools=None,
                ask_deadline=60,
                gated_in_band=True,
                hands_back_to_dialog=True,
                drop_wait=1.0,
            ),
        ),
    ],
)
def test_each_part_states_every_hook_fact(key, facts) -> None:
    assert {name: getattr(PARTS[key], name) for name in facts} == facts


def test_only_opencode_s_part_declares_a_held_server_and_an_end_that_may_come_first() -> None:
    assert {k for k, part in PARTS.items() if part.held_process_writes_many} == {"opencode"}
    assert {k for k, part in PARTS.items() if part.end_may_precede_ask} == {"opencode"}


def test_an_observe_only_part_has_the_defaults_of_an_agent_that_lacks_them(tmp_path) -> None:
    part, call = PARTS["omp"], HookCall(action="ask")
    with pytest.raises(UnsupportedOperation):
        part.decision(ALLOW, call)
    assert part.watch_dialog(123) is None
    assert part.dropped("/tmp/t.jsonl", "t1") is None
    assert part.gone(tmp_path, 1.0, True) == ("unknown", "the agent's hook is no longer listening")


def test_the_parts_that_answer_give_their_agents_reply() -> None:
    claude_reply = PARTS["claude"].decision(ALLOW, HookCall(action="ask"))
    assert claude_reply["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    assert PARTS["agy"].decision(ALLOW, HookCall(action="ask"))["decision"] == "allow"
    assert PARTS["agy"].closed("stopped") == {"decision": "deny", "reason": "hage: stopped"}


def test_the_default_refresh_copies_the_shim_again(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(tmp_path / "hooks.json"))
    part = PARTS["agy"]
    part.install(tmp_path, tmp_path / "d.sock")
    Path(part.state(tmp_path)["shim"]).write_text("# an older shim\n")
    assert part.state(tmp_path)["stale"] is True
    part.refresh(tmp_path, tmp_path / "d.sock")
    assert part.state(tmp_path)["stale"] is False
