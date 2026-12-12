"""agy's approval hook: a hook that decides first.

agy runs `PreToolUse` before its own permission check and waits for it, so the terminal
cannot answer while hage waits. hage asks only about the tools on its list; empty stdout
is "no decision", and a reply of `{}` would deny.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from conftest import asks_about, call, running_daemon

from hage import hook_shim
from hage.cli import RemoteError
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy import policy as agy_policy
from hage.extensions.agy.adapter import AgyAdapter

HERDR = {
    "PreInvocation": [
        {"command": "bash herdr-agent-state.sh session", "timeout": 10, "type": "command"}
    ]
}
ORCA = {
    "PostToolUse": [
        {"hooks": [{"command": "orca.sh", "timeout": 10, "type": "command"}], "matcher": "*"}
    ]
}


@pytest.fixture
def hooks_file(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "hooks.json"
    path.write_text(json.dumps({"herdr": HERDR, "orca-status": ORCA}))
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(path))
    return path


def test_prune_removes_only_the_groups_whose_shim_is_gone(
    hooks_file, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    live, dead, default = tmp_path / "live", tmp_path / "dead", tmp_path / ".hage"
    for home in (live, dead, default):
        home.mkdir()
        agy_hook.install(home, home / "d.sock")
    agy_hook.shim_path(dead).unlink()
    agy_hook.shim_path(default).unlink()
    assert agy_hook.dead_homes() == sorted([dead, default])
    result = agy_hook.prune()
    assert result["removed"] == 2 and Path(result["backup"]).exists()
    written = json.loads(hooks_file.read_text())
    assert sorted(written) == sorted(["herdr", "orca-status", agy_hook.group_name(live)])
    assert written["herdr"] == HERDR and written["orca-status"] == ORCA
    assert agy_hook.state(live)["available"] is True
    again = agy_hook.prune()
    assert again["removed"] == 0 and again["backup"] is None


def test_install_adds_one_group_and_keeps_every_other(hooks_file, tmp_path) -> None:
    sock = tmp_path / "daemon.sock"
    result = agy_hook.install(tmp_path, sock)
    written = json.loads(hooks_file.read_text())
    assert written["herdr"] == HERDR and written["orca-status"] == ORCA
    ours = written[agy_hook.group_name(tmp_path)]
    assert sorted(ours) == [
        "PostInvocation",
        "PostToolUse",
        "PreInvocation",
        "PreToolUse",
        "SessionStart",
        "Stop",
    ]
    [pre] = ours["PreToolUse"]
    assert pre["matcher"] == "*"
    [handler] = pre["hooks"]
    assert handler["type"] == "command" and handler["timeout"] == 3600
    assert "--agent agy" in handler["command"] and "--event PreToolUse" in handler["command"]
    assert str(sock) in handler["command"]
    assert result["backup"] and Path(result["backup"]).exists()
    shim = Path(result["shim"])
    assert shim.read_text() == Path(hook_shim.__file__).read_text()
    assert os.access(shim, os.X_OK)


def test_install_twice_is_still_one_group(hooks_file, tmp_path) -> None:
    agy_hook.install(tmp_path, tmp_path / "a.sock")
    agy_hook.install(tmp_path, tmp_path / "b.sock")
    written = json.loads(hooks_file.read_text())
    assert sorted(written) == sorted([agy_hook.group_name(tmp_path), "herdr", "orca-status"])
    assert "b.sock" in written[agy_hook.group_name(tmp_path)]["Stop"][0]["command"]


def test_uninstall_removes_exactly_its_own(hooks_file, tmp_path) -> None:
    agy_hook.install(tmp_path, tmp_path / "daemon.sock")
    result = agy_hook.uninstall(tmp_path)
    assert result["removed"] == 1
    assert json.loads(hooks_file.read_text()) == {"herdr": HERDR, "orca-status": ORCA}
    assert not agy_hook.shim_path(tmp_path).exists()


def test_state_says_whether_an_ask_would_reach_hage(hooks_file, tmp_path) -> None:
    assert agy_hook.state(tmp_path)["available"] is False
    agy_hook.install(tmp_path, tmp_path / "daemon.sock")
    state = agy_hook.state(tmp_path)
    assert state["installed"] and state["available"] and not state["stale"]
    agy_hook.shim_path(tmp_path).write_text("# old\n")
    assert agy_hook.state(tmp_path)["stale"] is True


def test_another_home_never_touches_the_live_group(hooks_file, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    live, test = tmp_path / ".hage", tmp_path / "hgtest"
    live.mkdir(), test.mkdir()
    assert agy_hook.group_name(live) == "hage"
    agy_hook.install(live, live / "daemon.sock")
    assert agy_hook.state(test)["installed"] is False
    agy_hook.install(test, test / "daemon.sock")
    agy_hook.uninstall(test)
    written = json.loads(hooks_file.read_text())
    assert sorted(written) == ["hage", "herdr", "orca-status"]
    assert str(live / "daemon.sock") in written["hage"]["Stop"][0]["command"]


async def test_install_over_the_socket(paths, adapter, hooks_file) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        installed = await call(paths, "hook.install", {"agent": "agy"})
        assert installed["state"]["available"] is True
        assert (await call(paths, "hook.status"))["hooks"]["agy"]["installed"] is True
        removed = await call(paths, "hook.uninstall", {"agent": "agy"})
        assert removed["removed"] == 1 and removed["state"]["installed"] is False


# -- the daemon's half -------------------------------------------------------

CONVERSATION = "7d64ef81-0000-4000-8000-000000000001"


def event(name: str, step: int | None = None, tool: str | None = None, **args) -> dict:
    """What agy writes on the hook's stdin (agy-approvals.md, section 3)."""
    payload = {
        "conversationId": CONVERSATION,
        "workspacePaths": ["/tmp/agy-ws"],
        "transcriptPath": f"/tmp/brain/{CONVERSATION}/transcript_full.jsonl",
        "artifactDirectoryPath": f"/tmp/brain/{CONVERSATION}",
        "modelName": "gemini-3.7-flash-high",
    }
    if step is not None:
        payload["stepIdx"] = step
    if tool is not None:
        payload["toolCall"] = {"name": tool, "args": args}
    return {"agent": "agy", "event": name, "payload": payload}


def run_command(step: int = 2) -> dict:
    return event(
        "PreToolUse",
        step,
        "run_command",
        CommandLine="rm -rf build",
        Cwd="/tmp/agy-ws",
        toolSummary="clean the build",
    )


async def pending(paths) -> list[dict]:
    return (await call(paths, "ask.pending"))["asks"]


async def first_ask(paths) -> dict:
    for _ in range(400):
        if asks := await pending(paths):
            return asks[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no ask ever appeared")


async def test_a_listed_tool_waits_for_a_human_and_allow_lets_it_run(paths, adapter) -> None:
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        assert ask["kinds"] == ["allow_once", "reject_once"]
        row = next(
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["sessionId"] == ask["sessionId"]
        )
        assert row["agent"] == "agy" and row["cwd"] == "/tmp/agy-ws"
        assert row["attention"] == "blocked-on-you"
        await call(
            paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "max"}
        )
        stdout = (await asking)["stdout"]
        assert stdout["decision"] == "allow"


async def test_deny_gives_the_model_a_reason(paths, adapter) -> None:
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(
            paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once", "answeredBy": "max"}
        )
        stdout = (await asking)["stdout"]
        assert stdout == {"decision": "deny", "reason": "The user denied this tool call in hage."}


async def test_a_tool_off_the_list_gets_no_decision_at_once(paths, adapter) -> None:
    """Empty stdout, never `{}`: agy reads `{}` as a deny."""
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        result = await asyncio.wait_for(
            call(
                paths,
                "hook.permission",
                event("PreToolUse", 2, "view_file", AbsolutePath="/tmp/agy-ws/a.txt"),
            ),
            2,
        )
        assert result["stdout"] is None
        assert await pending(paths) == []


async def test_a_question_is_observed_until_its_post_tool_use(paths, adapter) -> None:
    question = {"questions": [{"question": "Go on?", "options": ["Yes", "No"]}]}
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        opened = await asyncio.wait_for(
            call(paths, "hook.permission", event("PreToolUse", 5, "ask_question", **question)), 2
        )
        assert opened["stdout"] is None
        [ask] = await pending(paths)
        assert ask["kinds"] == [] and "terminal" in ask["title"]
        other = await call(paths, "hook.permission", event("PostToolUse", 4, "view_file"))
        assert other["stdout"] is None and len(await pending(paths)) == 1
        await call(paths, "hook.permission", event("PostToolUse", 5, "ask_question", **question))
        assert await pending(paths) == []


async def test_a_session_adopted_from_a_hook_is_filed_under_its_task(paths, adapter) -> None:
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        made = await call(paths, "task.new", {"description": "agy work", "roots": ["/tmp/agy-ws"]})
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        row = next(
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["sessionId"] == ask["sessionId"]
        )
        assert row["taskId"] == made["taskId"] and row["taskAssignedBy"] == "rule"
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asking


async def test_stop_ends_a_question_with_no_post_tool_use(paths, adapter) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        await call(paths, "hook.permission", event("PreToolUse", 5, "ask_question", questions=[]))
        assert len(await pending(paths)) == 1
        await call(paths, "hook.permission", event("Stop"))
        assert await pending(paths) == []


async def test_a_question_left_open_ends_at_the_next_model_call(paths, adapter) -> None:
    """Esc sends no event; no model call runs while agy waits at a question (#121)."""
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        await call(paths, "hook.permission", event("PreToolUse", 5, "ask_question", questions=[]))
        [ask] = await pending(paths)
        await call(paths, "hook.permission", event("PreInvocation"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == (
            "ended-elsewhere",
            "nobody",
            "not-run",
        )
        assert "no answer" in ended.note


# -- a shim that ends with no hage answer (#121) -------------------------------


def from_parent(params: dict, pid: int) -> dict:
    return {**params, "parentPid": pid}


async def any_ask(d):
    """An ask in any state: the exit watch may end it before a poll sees it pending."""
    for _ in range(400):
        if asks := [a for r in d.store.list() for a in d.store.asks_for_session(r.session_id)]:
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


async def drop_shim(paths, params: dict):
    from hage.cli import Client

    client = await Client.connect(paths)
    asyncio.ensure_future(client.call("hook.permission", params))
    ask = await first_ask(paths)
    await client.close()
    return ask


async def test_an_interrupted_hook_ask_says_the_call_did_not_run(
    paths, adapter, hooks_file
) -> None:
    """agy blocks the call whenever its hook ends without a decision."""
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        ask = await drop_shim(paths, from_parent(run_command(), os.getpid()))
        ended = await until_ended(d, ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("unreachable", "nobody", "not-run")
        assert ended.note == "the turn was interrupted (Esc)"


async def test_a_hook_timeout_is_recorded_as_the_block_it_is(paths, adapter, hooks_file) -> None:
    agy_hook.install(paths.home, paths.socket)
    hooks = json.loads(hooks_file.read_text())
    hooks[agy_hook.group_name(paths.home)]["PreToolUse"][0]["hooks"][0]["timeout"] = 2
    hooks_file.write_text(json.dumps(hooks))
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        from hage.cli import Client

        client = await Client.connect(paths)
        asyncio.ensure_future(
            client.call("hook.permission", from_parent(run_command(), os.getpid()))
        )
        ask = await first_ask(paths)
        await asyncio.sleep(1.1)
        await client.close()
        ended = await until_ended(d, ask["askId"])
        assert (ended.state, ended.result) == ("unreachable", "not-run")
        assert ended.note == "agy's hook timeout (2 s) blocked the call"


async def test_an_agy_that_exits_ends_every_ask_it_left(paths, adapter, hooks_file) -> None:
    """The shim of an agy killed with SIGKILL can outlive it; the exit watch does not wait
    for it, and an observed question has no shim at all."""
    asks_about(paths, "agy", "run_command")
    agy = await asyncio.create_subprocess_exec("sleep", "30")
    try:
        async with running_daemon(
            paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
        ) as d:
            await call(
                paths,
                "hook.permission",
                from_parent(event("PreToolUse", 4, "ask_question", questions=[]), agy.pid),
            )
            asking = asyncio.create_task(
                call(paths, "hook.permission", from_parent(run_command(5), agy.pid))
            )
            for _ in range(200):
                if len(await pending(paths)) == 2:
                    break
                await asyncio.sleep(0.01)
            observed, parked = sorted(await pending(paths), key=lambda a: a["kinds"] != [])
            agy.kill()
            await agy.wait()
            assert (await asyncio.wait_for(asking, 2))["stdout"] is None
            hook = d.store.get_ask(parked["askId"])
            assert (hook.state, hook.result, hook.note) == ("unreachable", "not-run", "agy exited")
            question = d.store.get_ask(observed["askId"])
            assert (question.state, question.ended_by, question.result) == (
                "ended-elsewhere",
                "nobody",
                "not-run",
            )
    finally:
        if agy.returncode is None:
            agy.kill()
            await agy.wait()


async def test_the_shim_leaves_when_the_agent_that_ran_it_is_gone(
    paths, adapter, hooks_file, tmp_path
) -> None:
    """SIGKILL to agy leaves its hook under pid 1 (measured, agy 1.3.3)."""
    asks_about(paths, "agy", "run_command")
    stdin = tmp_path / "stdin.json"
    stdin.write_text(json.dumps(run_command()["payload"]))
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        parent = await asyncio.create_subprocess_exec(
            "sh",
            "-c",
            '"$0" "$1" --agent agy --event PreToolUse --socket "$2" < "$3" & sleep 0.5',
            sys.executable,
            hook_shim.__file__,
            str(paths.socket),
            str(stdin),
        )
        await parent.wait()
        ask = await any_ask(d)
        ended = await until_ended(d, ask.ask_id, 5)
        assert (ended.state, ended.result) == ("unreachable", "not-run")


async def test_an_event_from_an_unknown_session_adopts_nothing(paths, adapter) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        await call(paths, "hook.permission", event("PostInvocation"))
        assert (await call(paths, "session.list"))["sessions"] == []


@pytest.mark.parametrize("mode", [None, "default", "accept-edits", "plan"])
def test_the_gate_is_partial_in_every_mode(mode) -> None:
    """The mode does not change agy's policy, and hage gates only the tools on its list."""
    gate = AgyAdapter().gate(mode)
    assert gate.coverage == "partial" and gate.standing_grant == "agent-defined"


# -- the tool list -----------------------------------------------------------


async def test_by_default_agy_asks_about_commands_and_url_reads(paths, adapter) -> None:
    """File writes stay opt-in (#128). URL reads are what agy's own policy asked (#174)."""
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        assert (await call(paths, "settings.get"))["askTools"]["agy"] == [
            "run_command",
            "send_command_input",
            "read_url_content",
        ]
        passed = await asyncio.wait_for(
            call(
                paths,
                "hook.permission",
                event(
                    "PreToolUse",
                    3,
                    "write_to_file",
                    TargetFile="/tmp/agy-ws/a.txt",
                    CodeContent="x",
                ),
            ),
            2,
        )
        assert passed == {"stdout": None}
        assert await pending(paths) == []
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await asking)["stdout"]["decision"] == "allow"


async def test_a_changed_tool_list_changes_what_waits_and_outlives_the_daemon(
    paths, adapter
) -> None:
    agy = {"agy": AgyAdapter(home=str(paths.home / "agy"))}
    async with running_daemon(paths, adapter, adapters=agy):
        saved = await call(paths, "settings.set", {"askTools": {"agy": ["view_file"]}})
        assert saved["askTools"]["agy"] == ["view_file"]
    async with running_daemon(paths, adapter, adapters=agy):
        assert (await call(paths, "settings.get"))["askTools"]["agy"] == ["view_file"]
        passed = await asyncio.wait_for(call(paths, "hook.permission", run_command()), 2)
        assert passed["stdout"] is None
        asking = asyncio.create_task(
            call(
                paths,
                "hook.permission",
                event("PreToolUse", 3, "view_file", AbsolutePath="/tmp/agy-ws/a.txt"),
            )
        )
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await asking)["stdout"]["decision"] == "allow"


@pytest.mark.parametrize(
    "bad",
    [{"agy": "run_command"}, {"agy": [""]}, {"agy": [3]}, {"claude": ["Bash"]}, "run_command"],
)
async def test_a_bad_tool_list_is_refused_and_nothing_changes(paths, adapter, bad) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        before = await call(paths, "settings.get")
        with pytest.raises(RemoteError):
            await call(paths, "settings.set", {"askTools": bad})
        assert await call(paths, "settings.get") == before


async def test_an_empty_tool_list_asks_about_nothing(paths, adapter) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        await call(paths, "settings.set", {"askTools": {"agy": []}})
        assert (await call(paths, "settings.get"))["askTools"]["agy"] == []
        passed = await asyncio.wait_for(call(paths, "hook.permission", run_command()), 2)
        assert passed["stdout"] is None


# -- the deadline -------------------------------------------------------------


def deadline(paths, seconds: float) -> None:
    """Below the 10 s that Settings allows, so a test does not wait for it."""
    paths.settings.write_text(json.dumps({"askDeadline": {"agy": seconds}}))


async def test_an_ask_nobody_answers_ends_cancelled_at_its_deadline(paths, adapter) -> None:
    """No decision at the deadline: agy's own policy decides, not agy's hook timeout,
    which denies (#128)."""
    deadline(paths, 0.3)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        result = await asyncio.wait_for(asking, 2)
        assert result["stdout"] is None
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("cancelled", "policy", None)
        assert ended.note == "no answer in 0.3 s; agy's policy decided"


async def test_an_answer_before_the_deadline_is_the_decision(paths, adapter) -> None:
    deadline(paths, 0.4)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        assert (await asking)["stdout"]["decision"] == "deny"
        await asyncio.sleep(0.6)
        assert d.store.get_ask(ask["askId"]).state == "answered"


async def test_an_open_ask_keeps_the_deadline_it_opened_with(paths, adapter) -> None:
    deadline(paths, 0.4)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(paths, "settings.set", {"askDeadline": {"agy": 3000}})
        assert (await asyncio.wait_for(asking, 2))["stdout"] is None
        assert d.store.get_ask(ask["askId"]).ended_by == "policy"


async def test_the_deadline_is_60_s_until_changed_and_outlives_the_daemon(paths, adapter) -> None:
    agy = {"agy": AgyAdapter(home=str(paths.home / "agy"))}
    async with running_daemon(paths, adapter, adapters=agy):
        assert (await call(paths, "settings.get"))["askDeadline"] == {"agy": 60}
        saved = await call(paths, "settings.set", {"askDeadline": {"agy": 10}})
        assert saved["askDeadline"] == {"agy": 10}
        assert saved["askTools"]["agy"] == list(agy_hook.ASK_TOOLS)
    async with running_daemon(paths, adapter, adapters=agy):
        assert (await call(paths, "settings.get"))["askDeadline"] == {"agy": 10}


@pytest.mark.parametrize(
    "bad",
    [{"agy": 9}, {"agy": 3001}, {"agy": 30.5}, {"agy": "60"}, {"agy": True}, {"claude": 60}, 60],
)
async def test_a_deadline_out_of_bounds_is_refused_and_nothing_changes(paths, adapter, bad) -> None:
    """Under 10 s nobody can answer; past 3000 s agy's own hook timeout (3600 s) comes near."""
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        before = await call(paths, "settings.get")
        with pytest.raises(RemoteError):
            await call(paths, "settings.set", {"askDeadline": bad})
        assert await call(paths, "settings.get") == before


async def test_a_call_agy_runs_after_the_deadline_records_ran(paths, adapter) -> None:
    deadline(paths, 0.2)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command(7)))
        ask = await first_ask(paths)
        await asyncio.wait_for(asking, 2)
        await call(paths, "hook.permission", event("PostToolUse", 7, "run_command"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.result) == ("cancelled", "ran")


async def test_a_turn_that_ends_with_no_post_tool_use_after_the_deadline_records_unknown(
    paths, adapter
) -> None:
    deadline(paths, 0.2)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command(7)))
        ask = await first_ask(paths)
        await asyncio.wait_for(asking, 2)
        await call(paths, "hook.permission", event("Stop"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.result) == ("cancelled", "unknown")


async def test_pending_shows_the_seconds_left_before_agys_policy_decides(
    paths, adapter, capsys
) -> None:
    import re

    from hage.cli import _main

    deadline(paths, 30)
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        assert 29 <= ask["deadlineAt"] - ask["createdAt"] <= 30
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "pending"]) == 0
        assert re.search(
            r"no answer in (29|30) s: the agent's own policy decides", capsys.readouterr().out
        )
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await asking


# -- the result of an ask answered in hage (#141) -----------------------------


async def answered(paths, kind: str, step: int = 7) -> str:
    asking = asyncio.create_task(call(paths, "hook.permission", run_command(step)))
    ask = await first_ask(paths)
    await call(paths, "ask.answer", {"askId": ask["askId"], "kind": kind})
    await asyncio.wait_for(asking, 2)
    return ask["askId"]


async def test_an_allowed_call_that_agy_runs_records_ran(paths, adapter) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        ask_id = await answered(paths, "allow_once")
        await call(paths, "hook.permission", event("PostToolUse", 7, "run_command"))
        await call(paths, "hook.permission", event("PostInvocation"))
        ended = d.store.get_ask(ask_id)
        assert (ended.state, ended.ended_by, ended.result) == ("answered", "hage", "ran")


@pytest.mark.parametrize("end", ["PostInvocation", "Stop", "PreInvocation"])
async def test_a_denied_call_records_not_run_when_its_invocation_ends(paths, adapter, end) -> None:
    """agy fires no `PostToolUse` for a call its hook denied."""
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        ask_id = await answered(paths, "reject_once")
        await call(paths, "hook.permission", event("PostToolUse", 6, "view_file"))
        assert d.store.get_ask(ask_id).result is None
        await call(paths, "hook.permission", event(end))
        ended = d.store.get_ask(ask_id)
        assert (ended.state, ended.ended_by, ended.result) == ("answered", "hage", "not-run")


async def test_an_allowed_call_agy_did_not_run_is_not_hages_decision(paths, adapter) -> None:
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        ask_id = await answered(paths, "allow_once")
        await call(paths, "hook.permission", event("PostInvocation"))
        ended = d.store.get_ask(ask_id)
        assert (ended.state, ended.result, ended.chosen_kind) == (
            "ended-elsewhere",
            "not-run",
            None,
        )
        assert "hage's allow_once by" in ended.note


async def test_an_ask_answered_before_the_daemon_started_learns_nothing(paths, adapter) -> None:
    """Its call ended while nobody listened; a later end of another invocation says nothing."""
    agy = {"agy": AgyAdapter(home=str(paths.home / "agy"))}
    async with running_daemon(paths, adapter, adapters=agy):
        ask_id = await answered(paths, "allow_once")
    async with running_daemon(paths, adapter, adapters=agy) as d:
        await call(paths, "hook.permission", event("Stop"))
        ended = d.store.get_ask(ask_id)
        assert (ended.state, ended.result) == ("answered", None)


# -- agy's policy (#162, #173) -----------------------------------------------


def policy(
    root: Path, value: str | None = None, *, file: str = "settings.json", raw: str | None = None
) -> Path:
    path = root / file
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_text(raw)
    elif value is None:
        path.write_text(json.dumps({"model": "x"}))
    else:
        path.write_text(json.dumps({agy_policy.KEY: value}))
    return path


def test_the_key_in_no_file_is_agy_s_default_which_gates(agy_policy_files) -> None:
    policy(agy_policy_files)
    read = agy_policy.read()
    assert (read.value, read.gate) == ("request-review", "gating")
    assert "no toolPermission in any file" in read.source


def test_an_admin_file_wins_and_one_without_a_readable_value_is_unknown(agy_policy_files) -> None:
    policy(agy_policy_files, "always-proceed")
    admin = policy(agy_policy_files, "request-review", file="admin.json")
    assert agy_policy.read() == agy_policy.Policy("request-review", str(admin))
    policy(agy_policy_files, file="admin.json")
    assert agy_policy.read().gate == "unknown"


def test_a_project_file_does_not_change_the_policy(agy_policy_files, monkeypatch) -> None:
    """agy 1.3.3 with `--project p` and `toolPermission` in p's file still logs its global
    value (measured, #173)."""
    policy(agy_policy_files)
    monkeypatch.setattr(agy_policy, "_argv", lambda pid: ["agy", "--project", "p"])
    assert agy_policy.read(123).value == "request-review"


def test_skipping_permissions_on_agy_s_argv_is_always_proceed(
    agy_policy_files, monkeypatch
) -> None:
    policy(agy_policy_files, "request-review")
    monkeypatch.setattr(agy_policy, "_argv", lambda pid: ["agy", "--dangerously-skip-permissions"])
    read = agy_policy.read(123)
    assert read.gate == "open" and "argv" in read.source
    assert agy_policy.read(None).gate == "gating"


@pytest.mark.parametrize(
    "raw,why",
    [
        ("{not json", "could not be read"),
        ("[]", "is not a JSON object"),
        ('{"toolPermission": "sometimes"}', "settings.json"),
    ],
)
def test_a_file_hage_cannot_read_or_a_value_it_does_not_know_is_unknown(
    agy_policy_files, raw, why
) -> None:
    policy(agy_policy_files, raw=raw)
    read = agy_policy.read()
    assert read.gate == "unknown" and why in read.source


async def test_a_gating_policy_lets_agy_s_dialog_ask_at_once_with_no_ask_row(
    paths, adapter, agy_policy_files
) -> None:
    policy(agy_policy_files, "request-review")
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        result = await asyncio.wait_for(call(paths, "hook.permission", run_command()), 2)
        assert result["stdout"] is None
        assert "request-review" in result["declined"] and "own dialog" in result["declined"]
        assert await pending(paths) == []


async def test_an_unknown_policy_offers_deny_and_letting_agy_decide(
    paths, adapter, agy_policy_files
) -> None:
    policy(agy_policy_files, raw="{broken")
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", run_command(7)))
        ask = await first_ask(paths)
        assert ask["kinds"] == ["reject_once"] and ask["agentPolicy"]["gate"] == "unknown"
        [listed] = (await call(paths, "ask.pending"))["asks"]
        assert listed["canHandBack"] is True
        with pytest.raises(RemoteError) as refused:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "is not known" in str(refused.value) and "hage handback" in str(refused.value)
        await call(paths, "ask.handBack", {"askId": ask["askId"]})
        assert (await asyncio.wait_for(asking, 2))["stdout"] is None
        await call(paths, "hook.permission", event("PostToolUse", 7, "run_command"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("ended-elsewhere", "policy", "ran")


async def test_an_unknown_policy_still_takes_a_deny(paths, adapter, agy_policy_files) -> None:
    policy(agy_policy_files, "sometimes")
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        assert (await asking)["stdout"]["decision"] == "deny"


async def test_always_proceed_offers_allow_and_deny_as_before(
    paths, adapter, agy_policy_files
) -> None:
    policy(agy_policy_files, "always-proceed")
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        assert ask["kinds"] == ["allow_once", "reject_once"] and ask["agentPolicy"] is None
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asking


# -- the reported model (#598) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "model", "effort"),
    [
        ("gemini-3.7-flash-high", "gemini-3.7-flash", "high"),
        ("gemini-4-hydrogen-xhigh", "gemini-4-hydrogen", "xhigh"),
        ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite", None),
    ],
)
def test_the_hook_reads_the_model_and_its_effort_suffix(name, model, effort) -> None:
    payload = {**event("Stop")["payload"], "modelName": name}
    found = agy_hook.read("Stop", payload).model
    assert (found.model, found.effort) == (model, effort)


def test_a_payload_with_no_model_reports_none() -> None:
    payload = {k: v for k, v in event("Stop")["payload"].items() if k != "modelName"}
    assert agy_hook.read("Stop", payload).model is None


async def test_a_hook_event_reports_the_model_of_its_session(paths, adapter) -> None:
    asks_about(paths, "agy", "run_command")
    async with running_daemon(
        paths, adapter, adapters={"agy": AgyAdapter(home=str(paths.home / "agy"))}
    ):
        asking = asyncio.create_task(call(paths, "hook.permission", run_command()))
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await asking
        await call(paths, "hook.permission", event("PostToolUse", 2, "run_command"))
        row = next(
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["sessionId"] == ask["sessionId"]
        )
        assert (row["reported"]["model"], row["reported"]["effort"]) == (
            "gemini-3.7-flash",
            "high",
        )
