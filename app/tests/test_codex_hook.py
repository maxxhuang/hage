"""codex's approval hook: a hook that decides first (#378, measured in #377 on 0.164.0).

hage's entries live in `config.toml` with trust keys hage computes; `hooks.json` is not
touched. `PermissionRequest` carries no call id: the `PreToolUse` just before it binds one.
"""

from __future__ import annotations

import asyncio
import json
import os
import tomllib
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage.adapters.base import OperationUnavailable
from hage.extensions.codex import hook as codex_hook
from hage.extensions.codex.adapter import CodexAdapter

SESSION = "019a2c4e-0000-7000-8000-00000000c0de"
TURN = "019a2c4e-0000-7000-8000-0000000071a1"
ROLLOUT = f"/tmp/cxh/sessions/2026/10/30/rollout-2026-10-30T18-00-00-{SESSION}.jsonl"
TOUCH = {
    "command": "touch t1.txt",
    "description": "Allow creating t1.txt outside the read-only sandbox?",
}


def payload(event: str, **extra) -> dict:
    """What codex 0.164.0 writes on the hook's stdin (codex-permission-hook.md §3)."""
    return {
        "session_id": SESSION,
        "turn_id": TURN,
        "cwd": "/tmp/cxh/work",
        "hook_event_name": event,
        "permission_mode": "default",
        "model": "gpt-5.5",
        "transcript_path": ROLLOUT,
        **extra,
    }


def permission(tool_input: dict = TOUCH, tool: str = "Bash", **extra) -> dict:
    return payload("PermissionRequest", tool_name=tool, tool_input=tool_input, **extra)


def pre(call_id: str = "exec-1", tool_input: dict | None = None) -> dict:
    command = (tool_input or TOUCH)["command"]
    return payload(
        "PreToolUse", tool_name="Bash", tool_input={"command": command}, tool_use_id=call_id
    )


def read(message: dict, parent: int | None = None):
    return codex_hook.CodexHook().read(None, message, parent)


def test_a_permission_request_is_an_ask_with_allow_and_deny_with_feedback() -> None:
    hook = read(permission())
    assert (hook.action, hook.agent_session_id, hook.cwd) == ("ask", SESSION, "/tmp/cxh/work")
    assert [o["kind"] for o in hook.options] == ["allow_once", "reject_once"]
    assert hook.options[1].get("takesFeedback") is True
    assert hook.tool_call["title"] == "Bash(touch t1.txt)"
    assert hook.tool_call["kind"] == "execute"
    assert hook.tool_call["description"] == TOUCH["description"]


def test_the_pre_tool_use_before_it_binds_its_call_id() -> None:
    ask, bind = read(permission()), read(pre("exec-7"))
    assert (bind.action, bind.call_key) == ("bind", "exec-7")
    assert bind.match_key == ask.match_key


def test_the_same_command_in_another_turn_does_not_bind() -> None:
    other = {**pre(), "turn_id": "another-turn"}
    assert read(other).match_key != read(permission()).match_key


def test_post_tool_use_says_the_bound_call_ran() -> None:
    hook = read(
        payload(
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": "touch t1.txt"},
            tool_use_id="exec-7",
            tool_response="",
        )
    )
    [ending] = hook.endings
    assert (hook.action, ending.call_key, ending.result, ending.ended_by) == (
        "end",
        "exec-7",
        "ran",
        "dialog",
    )


def test_interrupt_ends_the_turn_s_asks_as_not_run() -> None:
    hook = read(payload("Interrupt"))
    assert (hook.action, hook.endings, hook.end_result) == ("end", (), "not-run")
    assert "Esc or Ctrl-C" in hook.end_note


@pytest.mark.parametrize("event", ["SessionStart", "Stop", "UserPromptSubmit"])
def test_other_events_are_no_decision(event) -> None:
    assert read(payload(event)).action == "pass"


def test_a_subagent_s_ask_names_the_subagent() -> None:
    hook = read(permission(agent_id="019a2c4e-0000-7000-8000-00000000ab01", agent_type="default"))
    assert hook.tool_call["subagent"]["id"] == "019a2c4e-0000-7000-8000-00000000ab01"
    assert hook.tool_call["subagent"]["type"] == "default"
    assert "subagent" not in read(permission()).tool_call


def test_an_apply_patch_ask_is_an_edit_titled_by_its_file() -> None:
    patch = {"command": "*** Begin Patch\n*** Add File: notes.txt\n+hi\n*** End Patch"}
    hook = read(permission(patch, tool="apply_patch"))
    assert hook.tool_call["kind"] == "edit"
    assert hook.tool_call["title"] == "apply_patch(*** Add File: notes.txt)"


def test_allow_and_deny_are_codex_s_reply_with_nothing_it_rejects() -> None:
    part, call = codex_hook.CodexHook(), read(permission())
    allow = part.decision(codex_hook.ALLOW, call)
    assert allow == {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow"},
        }
    }
    deny = part.decision(codex_hook.DENY, call, feedback="use a temp dir")
    assert deny["hookSpecificOutput"]["decision"] == {
        "behavior": "deny",
        "message": "The user denied this tool call in hage. The user said: use a temp dir",
    }
    assert (
        part.decision(codex_hook.DENY, call)["hookSpecificOutput"]["decision"]["message"]
        == "The user denied this tool call in hage."
    )


# -- install: hage's tables in config.toml ------------------------------------

USER = """# my codex
model = "gpt-5.5"
approvals_reviewer = "user"

[[hooks.PermissionRequest]]
[[hooks.PermissionRequest.hooks]]
type = "command"
command = "orca-hook.sh"
timeout = 10

[projects."/tmp/w"]
trust_level = "trusted"
"""


@pytest.fixture
def config(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "codex" / "config.toml"
    path.parent.mkdir()
    path.write_text(USER)
    (path.parent / "hooks.json").write_text('{"hooks": {}}')
    monkeypatch.setenv(codex_hook.CONFIG_ENV, str(path))
    return path


def test_the_trust_hash_is_codex_s_own() -> None:
    """Hashes that codex 0.164.0's `hooks/list` gave as `currentHash` (measured, #382)."""
    command = "/tmp/cx382/bin/x.py --agent codex"
    assert codex_hook.trust_hash("PermissionRequest", command, 3600) == (
        "sha256:bc9a64133d31012adac3ab74e251161f21a89792c81b1b0d63b4c5d6d7c73838"
    )
    assert codex_hook.trust_hash("Interrupt", command, 3) == (
        "sha256:8edabb503e91df28d2c69645c11e97ed713c20ef620683ec6e237d59926a4a53"
    )


def test_install_appends_hage_s_tables_and_their_trust_and_keeps_the_rest(config, tmp_path) -> None:
    result = codex_hook.install(tmp_path, tmp_path / "d.sock")
    text = config.read_text()
    assert text.startswith(USER)
    loaded = tomllib.loads(text)
    assert loaded["hooks"]["PermissionRequest"][0]["hooks"][0]["command"] == "orca-hook.sh"
    [ours] = loaded["hooks"]["PermissionRequest"][1]["hooks"]
    assert ours["timeout"] == 3600 and "--agent codex" in ours["command"]
    assert str(tmp_path / "d.sock") in ours["command"]
    assert sorted(e for e in loaded["hooks"] if e != "state") == [
        "Interrupt",
        "PermissionRequest",
        "PostToolUse",
        "PreToolUse",
    ]
    key = f"{config.resolve()}:permission_request:1:0"
    assert loaded["hooks"]["state"][key]["trusted_hash"] == codex_hook.trust_hash(
        "PermissionRequest", ours["command"], 3600
    )
    assert f"{config.resolve()}:interrupt:0:0" in loaded["hooks"]["state"]
    assert (config.parent / "hooks.json").read_text() == '{"hooks": {}}'
    assert Path(result["backup"]).read_text() == USER
    assert Path(result["shim"]).exists()


def test_install_twice_is_one_set_of_tables(config, tmp_path) -> None:
    codex_hook.install(tmp_path, tmp_path / "a.sock")
    codex_hook.install(tmp_path, tmp_path / "b.sock")
    loaded = tomllib.loads(config.read_text())
    assert len(loaded["hooks"]["PermissionRequest"]) == 2
    assert "b.sock" in loaded["hooks"]["PermissionRequest"][1]["hooks"][0]["command"]


def test_uninstall_removes_exactly_hage_s_tables(config, tmp_path) -> None:
    codex_hook.install(tmp_path, tmp_path / "d.sock")
    removed = codex_hook.uninstall(tmp_path)
    assert config.read_text() == USER
    assert removed["removed"] == 4 and removed["shim"] is not None
    assert not Path(removed["shim"]).exists()
    assert codex_hook.uninstall(tmp_path)["removed"] == 0


def test_another_home_never_touches_the_first_one_s_tables(config, tmp_path) -> None:
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    codex_hook.install(first, first / "d.sock")
    codex_hook.install(second, second / "d.sock")
    codex_hook.uninstall(second)
    assert codex_hook.state(first)["installed"] is True
    assert codex_hook.state(second)["installed"] is False


def test_state_says_whether_codex_trusts_each_entry(config, tmp_path) -> None:
    assert codex_hook.state(tmp_path)["installed"] is False
    codex_hook.install(tmp_path, tmp_path / "d.sock")
    state = codex_hook.state(tmp_path)
    assert state["available"] is True and state["problem"] is None
    assert set(state["trust"].values()) == {"trusted"}
    config.write_text(config.read_text().replace("timeout = 3600", "timeout = 30"))
    state = codex_hook.state(tmp_path)
    assert state["trust"]["PermissionRequest"] == "modified"
    assert state["available"] is False and "PermissionRequest" in state["problem"]


def test_a_group_added_before_hage_s_moves_its_key_and_state_sees_it(config, tmp_path) -> None:
    codex_hook.install(tmp_path, tmp_path / "d.sock")
    config.write_text(
        config.read_text().replace(
            "[[hooks.PermissionRequest]]",
            '[[hooks.PermissionRequest]]\n[[hooks.PermissionRequest.hooks]]\ntype = "command"\n'
            'command = "first.sh"\n\n[[hooks.PermissionRequest]]',
            1,
        )
    )
    assert codex_hook.state(tmp_path)["trust"]["PermissionRequest"] == "untrusted"


def test_doctor_s_codex_hook_check_names_an_entry_codex_does_not_trust(
    config, tmp_path, paths
) -> None:
    [check] = [
        c
        for c in CodexAdapter(home=str(tmp_path), command=["/nonexistent/codex"]).checks()[0]
        if c.id == "codex-hook"
    ]
    assert check.probe(paths).state == "missing"
    codex_hook.install(paths.home, paths.socket)
    assert check.probe(paths).state == "ok"
    config.write_text(config.read_text().replace("timeout = 3\n", "timeout = 2\n"))
    found = check.probe(paths)
    assert found.state == "unknown" and "Interrupt" in found.reason


def test_hooks_turned_off_in_codex_s_features_make_it_unavailable(config, tmp_path) -> None:
    codex_hook.install(tmp_path, tmp_path / "d.sock")
    config.write_text("[features]\nhooks = false\n\n" + config.read_text())
    state = codex_hook.state(tmp_path)
    assert state["available"] is False and "hooks = false" in state["disabledBy"]


def test_a_config_that_is_not_toml_is_left_as_it_is(config, tmp_path) -> None:
    config.write_text("model = \n")
    with pytest.raises(OperationUnavailable, match="not valid TOML"):
        codex_hook.install(tmp_path, tmp_path / "d.sock")
    assert config.read_text() == "model = \n"


def test_install_with_no_config_yet_makes_one(config, tmp_path) -> None:
    config.unlink()
    codex_hook.install(tmp_path, tmp_path / "d.sock")
    loaded = tomllib.loads(config.read_text())
    assert f"{config.resolve()}:permission_request:0:0" in loaded["hooks"]["state"]


# -- codex's reviewer: an Agent policy ------------------------------------------


@pytest.fixture
def argv(monkeypatch) -> list[str]:
    words = ["codex"]
    monkeypatch.setattr(codex_hook, "_argv", lambda pid: words)
    return words


def asked(config: Path, text: str) -> tuple[str | None, str]:
    config.write_text(text)
    hook = read(permission(), parent=4242)
    return hook.foreign_pass, hook.action


@pytest.mark.parametrize(
    "text",
    [
        'approvals_reviewer = "auto_review"\n',
        'profile = "fast"\napprovals_reviewer = "user"\n[profiles.fast]\napprovals_reviewer = "auto_review"\n',
    ],
)
def test_auto_review_in_codex_s_config_is_no_ask(config, argv, text) -> None:
    foreign_pass, action = asked(config, text)
    assert action == "ask" and "auto_review" in foreign_pass


@pytest.mark.parametrize(
    "text",
    [
        'approvals_reviewer = "user"\n',
        "",
        "model = \n",
        'profile = "fast"\napprovals_reviewer = "auto_review"\n[profiles.fast]\napprovals_reviewer = "user"\n',
    ],
)
def test_a_person_as_reviewer_or_a_config_hage_cannot_read_is_an_ask(config, argv, text) -> None:
    assert asked(config, text)[0] is None


@pytest.mark.parametrize(
    "words,text,passes",
    [
        (["-c", 'approvals_reviewer="auto_review"'], 'approvals_reviewer = "user"\n', True),
        (["--approve-for-me"], 'approvals_reviewer = "user"\n', True),
        (["--config", 'approvals_reviewer="user"'], 'approvals_reviewer = "auto_review"\n', False),
    ],
)
def test_the_flags_of_the_codex_that_runs_the_hook_win(config, argv, words, text, passes) -> None:
    argv.extend(words)
    assert (asked(config, text)[0] is not None) is passes


def test_a_profile_file_on_the_argv_layers_over_the_config(config, argv) -> None:
    (config.parent / "work.config.toml").write_text('approvals_reviewer = "auto_review"\n')
    argv.extend(["-p", "work"])
    assert asked(config, 'approvals_reviewer = "user"\n')[0] is not None


def test_with_no_override_the_config_is_the_one_in_the_rollout_s_codex_home(
    tmp_path, argv, monkeypatch
) -> None:
    monkeypatch.delenv(codex_hook.CONFIG_ENV, raising=False)
    home = tmp_path / "cxhome"
    (home / "sessions" / "2026" / "10" / "30").mkdir(parents=True)
    (home / "config.toml").write_text('approvals_reviewer = "auto_review"\n')
    rollout = str(home / "sessions" / "2026" / "10" / "30" / f"rollout-x-{SESSION}.jsonl")
    hook = codex_hook.CodexHook().read(None, permission(transcript_path=rollout), 4242)
    assert hook.foreign_pass is not None


def turn_context(turn_id: str, reviewer: str) -> str:
    return json.dumps(
        {
            "type": "turn_context",
            "payload": {
                "turn_id": turn_id,
                "approval_policy": "on-request",
                "approvals_reviewer": reviewer,
            },
        }
    )


@pytest.mark.parametrize(
    "reviewer,config_reviewer,passes",
    [("auto_review", "user", True), ("user", "auto_review", False)],
)
def test_the_turn_s_own_reviewer_in_the_rollout_wins_over_the_daemon_s_argv_and_config(
    config, argv, tmp_path, reviewer, config_reviewer, passes
) -> None:
    # A shared daemon runs the hook with no flags of the TUI's; codex writes the turn's
    # reviewer before the hook fires (measured on 0.164.0).
    argv.extend(["app-server", "--listen", "unix://"])
    config.write_text(f'approvals_reviewer = "{config_reviewer}"\n')
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text(
        "\n".join(
            [
                turn_context("an-earlier-turn", config_reviewer),
                json.dumps({"type": "response_item", "payload": {"type": "message"}}),
                turn_context(TURN, reviewer),
            ]
        )
        + "\n"
    )
    hook = read(permission(transcript_path=str(rollout)), parent=4242)
    assert (hook.foreign_pass is not None) is passes


def test_a_subagent_s_rollout_gives_its_own_turn_s_reviewer(config, argv, tmp_path) -> None:
    config.write_text('approvals_reviewer = "user"\n')
    rollout = tmp_path / "child.jsonl"
    # A child's rollout starts with a copy of its parent's history.
    rollout.write_text(
        turn_context("the-parent-s-turn", "user") + "\n" + turn_context(TURN, "auto_review") + "\n"
    )
    hook = read(permission(transcript_path=str(rollout), agent_id="child"), parent=4242)
    assert "auto_review" in hook.foreign_pass and "rollout" in hook.foreign_pass


# -- the daemon's half: an ask's life ------------------------------------------


@pytest.fixture
def codex(paths) -> dict:
    return {"codex": CodexAdapter(home=str(paths.home / "codex"))}


def sent(message: dict, parent: int | None = None) -> dict:
    return {"agent": "codex", "payload": message, "parentPid": parent or os.getpid()}


async def first_ask(paths) -> dict:
    for _ in range(400):
        if asks := (await call(paths, "ask.pending"))["asks"]:
            return asks[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no ask ever appeared")


async def until_ended(d, ask_id: str, limit: float = 5.0):
    for _ in range(int(limit / 0.02)):
        row = d.store.get_ask(ask_id)
        if row.state != "pending":
            return row
        await asyncio.sleep(0.02)
    raise AssertionError("the ask is still pending")


async def asking(paths, message: dict | None = None) -> tuple[asyncio.Task, dict]:
    await call(paths, "hook.permission", sent(pre()))
    task = asyncio.create_task(call(paths, "hook.permission", sent(message or permission())))
    return task, await first_ask(paths)


async def dropped(paths, message: dict | None = None) -> dict:
    """codex SIGKILLs a waiting hook on Esc or Ctrl-C (#377 §5)."""
    from hage.cli import Client

    await call(paths, "hook.permission", sent(pre()))
    client = await Client.connect(paths)
    asyncio.ensure_future(client.call("hook.permission", sent(message or permission())))
    ask = await first_ask(paths)
    await client.close()
    return ask


def post(call_id: str = "exec-1") -> dict:
    return payload(
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "touch t1.txt"},
        tool_use_id=call_id,
        tool_response="",
    )


async def test_an_allowed_call_waits_for_a_person_and_its_post_tool_use_records_ran(
    paths, adapter, codex
) -> None:
    async with running_daemon(paths, adapter, adapters=codex) as d:
        task, ask = await asking(paths)
        assert ask["kinds"] == ["allow_once", "reject_once"]
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await task)["stdout"]["hookSpecificOutput"]["decision"] == {"behavior": "allow"}
        await call(paths, "hook.permission", sent(post()))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.tool_call_id, ended.result) == ("answered", "exec-1", "ran")


async def test_a_denied_call_records_not_run_at_once(paths, adapter, codex) -> None:
    """codex fires no `PostToolUse` for a denied call, and any deny wins (#377 §4)."""
    async with running_daemon(paths, adapter, adapters=codex) as d:
        task, ask = await asking(paths)
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "reject_once", "feedback": "not here"},
        )
        decision = (await task)["stdout"]["hookSpecificOutput"]["decision"]
        assert decision["behavior"] == "deny" and decision["message"].endswith("not here")
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.result) == ("answered", "not-run")


async def test_under_auto_review_codex_s_reviewer_decides_with_no_ask(
    paths, adapter, codex, monkeypatch, tmp_path
) -> None:
    config = tmp_path / "config.toml"
    config.write_text('approvals_reviewer = "auto_review"\n')
    monkeypatch.setenv(codex_hook.CONFIG_ENV, str(config))
    async with running_daemon(paths, adapter, adapters=codex) as d:
        reply = await call(paths, "hook.permission", sent(permission()))
        assert reply["stdout"] is None and "auto_review" in reply["declined"]
        assert [a for r in d.store.list() for a in d.store.asks_for_session(r.session_id)] == []


def deadline(paths, seconds: float) -> None:
    paths.settings.write_text(json.dumps({"askDeadline": {"codex": seconds}}))


async def test_at_the_deadline_codex_s_dialog_decides_and_its_events_give_the_result(
    paths, adapter, codex
) -> None:
    deadline(paths, 0.2)
    async with running_daemon(paths, adapter, adapters=codex) as d:
        await call(paths, "hook.permission", sent(pre()))
        reply = await asyncio.wait_for(call(paths, "hook.permission", sent(permission())), 2)
        assert reply["stdout"] is None
        (ended,) = [a for r in d.store.list() for a in d.store.asks_for_session(r.session_id)]
        assert (ended.state, ended.ended_by) == ("cancelled", "policy")
        assert ended.note == "no answer in 0.2 s; codex's own dialog or reviewer decides"
        await call(paths, "hook.permission", sent(post()))
        assert d.store.get_ask(ended.ask_id).result == "ran"


async def test_the_deadline_is_60_s_until_changed(paths, adapter, codex) -> None:
    async with running_daemon(paths, adapter, adapters=codex):
        assert (await call(paths, "settings.get"))["askDeadline"]["codex"] == 60


@pytest.mark.parametrize(
    "end,by,result",
    [
        (post(), "dialog", "ran"),
        (payload("Interrupt"), "dialog", "not-run"),
    ],
)
async def test_a_handed_back_ask_ends_from_codex_s_own_events(
    paths, adapter, codex, end, by, result
) -> None:
    async with running_daemon(paths, adapter, adapters=codex) as d:
        task, ask = await asking(paths)
        await call(paths, "ask.handBack", {"askId": ask["askId"]})
        assert (await task)["handedBack"] is True
        assert d.store.get_ask(ask["askId"]).state == "pending"
        await call(paths, "hook.permission", sent(end))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("ended-elsewhere", by, result)


async def test_esc_while_the_hook_waits_ends_the_ask_elsewhere(paths, adapter, codex) -> None:
    """The shim is SIGKILLed and `Interrupt` fires within 0.1 s (#377 §5)."""
    async with running_daemon(paths, adapter, adapters=codex) as d:
        ask = await dropped(paths)
        await call(paths, "hook.permission", sent(payload("Interrupt")))
        ended = await until_ended(d, ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == (
            "ended-elsewhere",
            "nobody",
            "not-run",
        )
        assert "Interrupt" in ended.note


async def test_a_subagent_s_ask_with_no_interrupt_ends_on_the_shim_s_end(
    paths, adapter, codex
) -> None:
    """`Interrupt` is root-only (#377 §6)."""
    async with running_daemon(paths, adapter, adapters=codex) as d:
        ask = await dropped(paths, permission(agent_id="sub-1", agent_type="default"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("unreachable", "nobody", "not-run")
        assert "interrupted" in ended.note


async def test_an_app_created_codex_session_is_left_to_its_app_server_gate(
    paths, adapter, codex
) -> None:
    """codex's hooks also run on app-server threads (#376); hage asks there in band."""
    async with running_daemon(paths, adapter, adapters=codex) as d:
        d._drives = lambda row: True
        reply = await call(paths, "hook.permission", sent(permission()))
        assert reply["stdout"] is None and "gated in band" in reply["declined"]
