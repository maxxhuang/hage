"""agy's own confirmation dialog, seen only in agy's debug log (#161, #175).

The log lines are copied from agy 1.3.3 (`docs/research/agy-approvals.md` §8.6). A line that
does not match exactly shows nothing: the log has no contract, and a guess would be a false
"waiting on you".
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from conftest import asks_about, call, running_daemon

from hage.cli import RemoteError
from hage.extensions.agy import dialog as agy_dialog
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy.adapter import AgyAdapter

CONVERSATION = "3526cbc4-3c13-4043-978a-060868151b4a"
OPEN = (
    "I1011 13:41:32.372379    1214 tool_confirmation_manager.go:226] Surfacing tool"
    ' confirmation: "{tool}" at step {step}'
)
ANSWER = (
    "I1011 13:42:05.111749     261 input_loop.go:706] Responding to tool confirmation:"
    " convID=" + CONVERSATION + ", stepIdx={step}, approved={ok}, sandboxOverride=false,"
    " persistGrants=[]"
)
ESC = (
    "I1011 13:43:09.307089     261 input_loop.go:423] Interrupt cleared pending tool"
    ' confirmation: "{tool}"'
)


def test_the_three_dialog_lines_are_read() -> None:
    assert agy_dialog.parse(OPEN.format(tool="WriteToFile", step=2)) == agy_dialog.DialogEvent(
        "open", tool="write_to_file", step="2"
    )
    answer = agy_dialog.parse(ANSWER.format(step=6, ok="false"))
    assert (answer.kind, answer.step, answer.approved, answer.conversation_id) == (
        "answer",
        "6",
        False,
        CONVERSATION,
    )
    assert agy_dialog.parse(ESC.format(tool="RunCommand")).tool == "run_command"


@pytest.mark.parametrize(
    "line",
    [
        "I1011 13:41:32.3 1214 server.go:2570] Tool confirmation for conversation x step 2",
        'I1011 accept-edits mode: auto-approving file write "WriteToFile" at step 3',
        'I1011 x.go:1] Print mode: soft-denying tool confirmation "RunCommand" at step 4',
        'I1011 x.go:1] Surfacing tool confirmation: "RunCommand" at step two',
        "",
    ],
)
def test_any_other_line_is_not_a_dialog(line) -> None:
    assert agy_dialog.parse(line) is None


def test_agy_display_names_become_hook_tool_names() -> None:
    assert [agy_dialog.tool_name(n) for n in ("RunCommand", "ReadUrlContent", "WriteToFile")] == [
        "run_command",
        "read_url_content",
        "write_to_file",
    ]


@pytest.mark.parametrize(
    "fd1,found",
    [
        ("/u/.gemini/antigravity-cli/log/cli-20261011_134002.log", True),
        ("/u/.gemini/antigravity-cli/log/other.log", False),
        ("/u/.gemini/antigravity-cli/cli-20261011_134002.log", False),
        ("pipe", False),
        (None, False),
    ],
)
def test_only_agy_s_own_log_file_on_fd_1_is_read(monkeypatch, fd1, found) -> None:
    monkeypatch.setattr(agy_dialog, "_fd1", lambda pid: fd1)
    assert (agy_dialog.log_of(1234) is not None) is found


def test_a_tail_reads_only_whole_lines_written_after_it_began(tmp_path) -> None:
    path = tmp_path / "cli.log"
    path.write_text("old line\n")
    tail = agy_dialog.Tail(str(path))
    with path.open("a") as f:
        f.write("one\ntw")
    assert tail.lines() == ["one"]
    with path.open("a") as f:
        f.write("o\n")
    assert tail.lines() == ["two"]
    assert tail.lines() == []


# -- the daemon's half -----------------------------------------------------------


def event(
    name: str, step: int | None = None, tool: str | None = None, transcript: str = "", **args
) -> dict:
    payload = {
        "conversationId": CONVERSATION,
        "workspacePaths": ["/tmp/agy-ws"],
        "transcriptPath": transcript or f"/tmp/brain/{CONVERSATION}/transcript_full.jsonl",
    }
    if step is not None:
        payload["stepIdx"] = step
    if tool is not None:
        payload["toolCall"] = {"name": tool, "args": args}
    return {"agent": "agy", "event": name, "payload": payload}


class LoggedHook(agy_hook.AgyHook):
    def __init__(self, log: Path | None) -> None:
        self.log = log

    def watch_dialog(self, agent_pid: int):
        return agy_dialog.DialogLog(str(self.log)) if self.log else None


class LoggedAgy(AgyAdapter):
    """An agy whose log is a file the test writes."""

    def __init__(self, log: Path | None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.hook = LoggedHook(log)


@pytest.fixture
async def agy_pid():
    agy = await asyncio.create_subprocess_exec("sleep", "60")
    yield agy
    if agy.returncode is None:
        agy.kill()
        await agy.wait()


@pytest.fixture
def log(tmp_path) -> Path:
    path = tmp_path / "cli-20261011_134002.log"
    path.write_text("I1011 13:40:02.000000 1 main.go:1] start\n")
    return path


def say(log: Path, line: str) -> None:
    with log.open("a") as f:
        f.write(line + "\n")


async def a_call(paths, pid: int, step: int, tool: str = "write_to_file", **kw) -> dict:
    args = (
        {"TargetFile": "/tmp/agy-ws/t1.txt"}
        if tool == "write_to_file"
        else {"CommandLine": "echo hi"}
    )
    return await call(
        paths,
        "hook.permission",
        {**event("PreToolUse", step, tool, **kw, **args), "parentPid": pid},
    )


async def the_ask(paths, limit: float = 2.0) -> dict:
    for _ in range(int(limit / 0.02)):
        if asks := (await call(paths, "ask.pending"))["asks"]:
            return asks[0]
        await asyncio.sleep(0.02)
    raise AssertionError("no ask appeared")


async def until_ended(d, ask_id: str, limit: float = 2.0):
    for _ in range(int(limit / 0.02)):
        row = d.store.get_ask(ask_id)
        if row.state != "pending":
            return row
        await asyncio.sleep(0.02)
    raise AssertionError("the ask is still pending")


def daemon_for(paths, adapter, log):
    return running_daemon(paths, adapter, adapters={"agy": LoggedAgy(log, home=str(paths.home))})


async def opened(paths, d, log, pid, step=2, tool="write_to_file", display="WriteToFile", **kw):
    await a_call(paths, pid, step, tool, **kw)
    assert (await call(paths, "ask.pending"))["asks"] == []
    say(log, OPEN.format(tool=display, step=step))
    return await the_ask(paths)


async def test_a_dialog_for_a_call_hage_did_not_ask_about_is_waiting_on_you(
    paths, adapter, log, agy_pid
) -> None:
    asks_about(paths, "agy", "run_command")
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid)
        assert ask["name"] == "write_to_file" and ask["handedBackAt"] and ask["kinds"] == []
        row = d.store.get_ask(ask["askId"])
        assert row.tool_call_id == "2" and row.tool_call["agentDialog"]["pid"] == agy_pid.pid
        listed = (await call(paths, "session.list"))["sessions"]
        assert [r["attention"] for r in listed] == ["blocked-on-you"]
        with pytest.raises(RemoteError) as refused:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "handed back" in str(refused.value) and "agy's terminal" in str(refused.value)
        say(log, ANSWER.format(step=2, ok="true"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("ended-elsewhere", "dialog", "ran")
        assert ended.note == "Yes at agy's own dialog (agy's log)"


async def test_no_at_the_dialog_is_not_run(paths, adapter, log, agy_pid) -> None:
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid, step=6)
        say(log, ANSWER.format(step=6, ok="false"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result) == ("dialog", "not-run")


async def test_no_shows_in_the_transcript_when_the_log_says_nothing(
    paths, adapter, log, agy_pid, tmp_path
) -> None:
    transcript = tmp_path / "transcript_full.jsonl"
    transcript.write_text(json.dumps({"step_index": "5", "type": "PLANNER_RESPONSE"}) + "\n")
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid, step=6, transcript=str(transcript))
        with transcript.open("a") as f:
            f.write(
                json.dumps(
                    {
                        "step_index": "6",
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": 'permission check failed for write_file "t2": user'
                        " denied permission for write_file(t2)",
                    }
                )
                + "\n"
            )
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result) == ("dialog", "not-run")
        assert ended.note == "No at agy's own dialog (agy's transcript)"


async def test_esc_at_the_dialog_is_not_run(paths, adapter, log, agy_pid) -> None:
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid, step=9)
        say(log, ESC.format(tool="WriteToFile"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result, ended.note) == (
            "dialog",
            "not-run",
            "Esc at agy's own dialog (agy's log)",
        )


async def test_a_post_tool_use_first_ends_it_as_ran(paths, adapter, log, agy_pid) -> None:
    asks_about(paths, "agy")
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(
            paths, d, log, agy_pid.pid, step=12, tool="run_command", display="RunCommand"
        )
        await call(paths, "hook.permission", event("PostToolUse", 12, "run_command"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("ended-elsewhere", "dialog", "ran")


async def test_esc_with_no_log_line_ends_at_the_next_model_call(
    paths, adapter, log, agy_pid
) -> None:
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid)
        await call(paths, "hook.permission", event("PreInvocation"))
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == (
            "ended-elsewhere",
            "nobody",
            "unknown",
        )


async def test_agy_exiting_at_its_dialog_ends_the_wait(paths, adapter, log, agy_pid) -> None:
    async with daemon_for(paths, adapter, log) as d:
        ask = await opened(paths, d, log, agy_pid.pid)
        agy_pid.kill()
        await agy_pid.wait()
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result) == ("nobody", "not-run")


@pytest.mark.parametrize(
    "line",
    [
        OPEN.format(tool="RunCommand", step=2),  # the hook saw write_to_file at step 2
        OPEN.format(tool="WriteToFile", step=3),  # the hook saw no step 3
        'I1011 x.go:1] Surfacing confirmation for "WriteToFile" (step 2)',  # format drift
    ],
)
async def test_a_line_that_matches_no_seen_call_shows_nothing(
    paths, adapter, log, agy_pid, line
) -> None:
    async with daemon_for(paths, adapter, log) as d:
        await a_call(paths, agy_pid.pid, 2)
        say(log, line)
        await d.asks.poll_dialogs()
        await asyncio.sleep(0.3)
        assert (await call(paths, "ask.pending"))["asks"] == []


async def test_an_agy_with_no_log_shows_nothing(paths, adapter, agy_pid) -> None:
    async with daemon_for(paths, adapter, None) as d:
        await a_call(paths, agy_pid.pid, 2)
        assert d.asks._dialog_logs == {agy_pid.pid: None} and d.asks._dialog_calls == {}


async def test_an_ask_already_waiting_for_the_call_is_not_made_twice(
    paths, adapter, log, agy_pid, agy_policy_files
) -> None:
    """An unknown policy, handed back to agy ("Let agy decide"): the dialog is that ask."""
    (agy_policy_files / "settings.json").write_text("{broken")
    asks_about(paths, "agy", "run_command")
    async with daemon_for(paths, adapter, log) as d:
        asking = asyncio.create_task(a_call(paths, agy_pid.pid, 7, "run_command"))
        ask = await the_ask(paths)
        await call(paths, "ask.handBack", {"askId": ask["askId"]})
        await asyncio.wait_for(asking, 2)
        say(log, OPEN.format(tool="RunCommand", step=7))
        await d.asks.poll_dialogs()
        assert [a["askId"] for a in (await call(paths, "ask.pending"))["asks"]] == [ask["askId"]]
        say(log, ANSWER.format(step=7, ok="false"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result) == ("dialog", "not-run")


async def test_a_gating_policy_shows_the_dialog_it_leaves_to_agy(
    paths, adapter, log, agy_pid, agy_policy_files
) -> None:
    (agy_policy_files / "settings.json").write_text(
        json.dumps({"toolPermission": "request-review"})
    )
    asks_about(paths, "agy", "run_command")
    async with daemon_for(paths, adapter, log) as d:
        result = await a_call(paths, agy_pid.pid, 4, "run_command")
        assert result["stdout"] is None and "request-review" in result["declined"]
        say(log, OPEN.format(tool="RunCommand", step=4))
        ask = await the_ask(paths)
        assert ask["handedBackAt"] and ask["agentPolicy"] is None
        say(log, ANSWER.format(step=4, ok="true"))
        ended = await until_ended(d, ask["askId"])
        assert (ended.ended_by, ended.result) == ("dialog", "ran")
