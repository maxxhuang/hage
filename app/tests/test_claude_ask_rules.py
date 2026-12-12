"""claude's `ask` permission rules beat a hook's allow, so hage must not offer one (#123).

Measured on claude 2.1.285: under a matching `ask` rule a hook `allow` is ignored and the
dialog stays; a hook `deny` still applies.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude import rules as claude_rules


@pytest.fixture
def files(tmp_path, monkeypatch):
    remote, managed, user = (
        tmp_path / "remote.json",
        tmp_path / "managed.json",
        tmp_path / "user.json",
    )
    monkeypatch.setenv(claude_rules.REMOTE_ENV, str(remote))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(managed))
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(user))
    return {"remote": remote, "managed": managed, "user": user, "project": tmp_path / "proj"}


def asks(path: Path, *rules: str, **extra) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"permissions": {"ask": list(rules)}, **extra}))


def bash(command: str, cwd: str = "/nowhere") -> dict:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": cwd,
        "permission_suggestions": [],
    }


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /tmp/x",
        "kill 87814; rm -rf /tmp/hg37",
        "ls && rm -rf build",
        "sudo rm -rf /opt/x",
        "echo $(rm -rf x)",
        "rm   -rf  spaced",
    ],
)
def test_a_bash_ask_rule_matches_anywhere_in_the_command(files, command):
    asks(files["remote"], "Bash(rm -rf *)")
    assert claude_rules.ask_rule_for(bash(command)) == ("Bash(rm -rf *)", str(files["remote"]))


@pytest.mark.parametrize("command", ["rm -r x", "echo rm", "git status"])
def test_a_command_the_rule_does_not_name_keeps_allow(files, command):
    asks(files["remote"], "Bash(rm -rf *)")
    assert claude_rules.ask_rule_for(bash(command)) is None


def test_the_legacy_prefix_form_and_an_exact_command_match(files):
    asks(files["user"], "Bash(gh pr create:*)", "Bash(npm publish)")
    assert claude_rules.ask_rule_for(bash("gh pr create --fill"))[0] == "Bash(gh pr create:*)"
    assert claude_rules.ask_rule_for(bash("npm publish"))[0] == "Bash(npm publish)"


def test_a_bare_tool_rule_and_an_mcp_server_rule_match_by_name(files):
    asks(files["managed"], "mcp__claude_ai_Slack__slack_send_message", "mcp__gmail")
    slack = {"tool_name": "mcp__claude_ai_Slack__slack_send_message", "tool_input": {}}
    gmail = {"tool_name": "mcp__gmail__create_draft", "tool_input": {}}
    other = {"tool_name": "mcp__claude_ai_Slack__slack_read_channel", "tool_input": {}}
    assert claude_rules.ask_rule_for(slack)[0] == "mcp__claude_ai_Slack__slack_send_message"
    assert claude_rules.ask_rule_for(gmail)[0] == "mcp__gmail"
    assert claude_rules.ask_rule_for(other) is None


def test_a_specifier_hage_does_not_read_counts_as_matched(files):
    """Unsure means matched: the cost is only a missing Allow button."""
    asks(files["user"], "Edit(/etc/**)")
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "/home/x"}}
    assert claude_rules.ask_rule_for(edit)[0] == "Edit(/etc/**)"


def test_project_rules_are_read_from_the_calls_cwd(files):
    asks(files["project"] / ".claude" / "settings.local.json", "Bash(make deploy*)")
    found = claude_rules.ask_rule_for(bash("make deploy prod", cwd=str(files["project"])))
    assert found == (
        "Bash(make deploy*)",
        str(files["project"] / ".claude" / "settings.local.json"),
    )


def test_managed_rules_only_drops_user_and_project_rules(files):
    asks(files["remote"], "Bash(npm publish*)", allowManagedPermissionRulesOnly=True)
    asks(files["user"], "Bash(make*)")
    assert claude_rules.ask_rule_for(bash("make all")) is None
    assert claude_rules.ask_rule_for(bash("npm publish"))[0] == "Bash(npm publish*)"


def test_an_unreadable_settings_file_is_skipped(files):
    files["user"].write_text("{not json")
    assert claude_rules.ask_rule_for(bash("rm -rf x")) is None


def test_a_matched_call_offers_deny_only_and_names_the_rule(files):
    asks(files["remote"], "Bash(rm -rf *)")
    payload = {
        **bash("rm -rf x"),
        "permission_suggestions": [
            {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "rm -rf x"}]}
        ],
    }
    tool_call, options = claude_hook.render_ask(payload)
    assert [o["kind"] for o in options] == ["reject_once"]
    assert tool_call["askRule"] == {"rule": "Bash(rm -rf *)", "file": str(files["remote"])}


def test_an_unmatched_call_keeps_its_options(files):
    asks(files["remote"], "Bash(rm -rf *)")
    tool_call, options = claude_hook.render_ask(bash("echo hi"))
    assert [o["kind"] for o in options] == ["allow_once", "reject_once"]
    assert "askRule" not in tool_call


async def test_hage_allow_on_a_rule_matched_ask_is_refused_with_the_rule(files, paths, adapter):
    """The ask stays answerable with a deny; an allow says where to answer instead."""
    import asyncio

    from conftest import call
    from test_claude_ask_ends import asked, daemon

    asks(files["remote"], "Bash(rm -rf *)")
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_1")
        assert ask["kinds"] == ["reject_once"]
        with pytest.raises(Exception) as refused:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "Bash(rm -rf *)" in str(refused.value)
        assert "own dialog" in str(refused.value)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        result = await asyncio.wait_for(parked, 5)
    assert result["stdout"]["hookSpecificOutput"]["decision"]["behavior"] == "deny"
