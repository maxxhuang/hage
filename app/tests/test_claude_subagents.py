"""A claude session's subagents, read from disk (#217, #222).

Measured on claude 2.1.293: each subagent has `<transcript>/subagents/agent-<id>.meta.json`
with the `Agent` call's `toolUseId`, and its own records in `agent-<id>.jsonl`. A background
subagent's end is a `queue-operation` `enqueue` record in the main transcript whose content is
a `<task-notification>`. A foreground one ends with its `Agent` call's `tool_result`.

A subagent's subagent is in the same folder; its `meta.json` has `parentAgentId` and
`spawnDepth` 2 (measured on 2.1.285, #253). A foreground one's `tool_result` is only in its
parent's `agent-<parent>.jsonl`; a background one's notification is in the main transcript too.
"""

from __future__ import annotations

import json
from datetime import datetime

from hage.adapters.hook_files import read_json
from hage.agent_api import STEP_LENGTH, by_stat
from hage.extensions.claude import subagents as claude_subagents


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def notification(tool_use_id: str, status: str, task_id: str = "a1") -> str:
    return (
        f"<task-notification>\n<task-id>{task_id}</task-id>\n<tool-use-id>{tool_use_id}</tool-use-id>"
        f'\n<status>{status}</status>\n<summary>Agent "x" finished</summary>\n'
        "</task-notification>"
    )


def notified(
    tool_use_id: str, status: str, at: str = "2026-10-17T10:05:00.000Z", task_id: str = "a1"
) -> dict:
    return {
        "type": "queue-operation",
        "operation": "enqueue",
        "timestamp": at,
        "content": notification(tool_use_id, status, task_id),
    }


def resumed(
    agent_id: str, tool_use_id: str = "toolu_9", at: str = "2026-10-17T10:06:00.000Z"
) -> dict:
    """The `SendMessage` result that starts an ended subagent again (measured, 2.1.293)."""
    return result(
        tool_use_id,
        f"Resuming agent {agent_id}",
        at=at,
        success=True,
        message=f"Resuming agent {agent_id}",
        resumedAgentId=agent_id,
        pin={"id": agent_id, "name": agent_id, "ref": "d436cb"},
    )


def result(
    tool_use_id: str,
    text: str = "the report",
    *,
    error: bool = False,
    at: str = "2026-10-17T10:04:00.000Z",
    **outcome,
) -> dict:
    block = {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": [{"type": "text", "text": text}],
    }
    if error:
        block["is_error"] = True
    return {
        "type": "user",
        "timestamp": at,
        "message": {"role": "user", "content": [block]},
        "toolUseResult": outcome or {"status": "completed"},
    }


def said(*blocks: dict, at: str = "2026-10-17T10:01:00.000Z") -> dict:
    return {"type": "assistant", "timestamp": at, "message": {"content": list(blocks)}}


def tool(name: str, **raw) -> dict:
    return {"type": "tool_use", "id": "toolu_x", "name": name, "input": raw}


def text(words: str) -> dict:
    return {"type": "text", "text": words}


def session(tmp_path, records: list[dict], steps: dict | None = None, **metas: dict) -> str:
    main = tmp_path / "sess.jsonl"
    main.write_text("".join(json.dumps(r) + "\n" for r in records))
    folder = tmp_path / "sess" / "subagents"
    folder.mkdir(parents=True)
    for agent_id, fields in metas.items():
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps(fields))
    for agent_id, lines in (steps or {}).items():
        (folder / f"agent-{agent_id}.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in lines)
        )
    return str(main)


BACKGROUND = {"toolUseId": "toolu_1", "requestShape": "background"}
FOREGROUND = {"toolUseId": "toolu_1"}


def only(transcript: str) -> dict:
    found = claude_subagents.subagents(transcript)
    assert len(found) == 1
    return found[0]


def test_a_running_background_subagent_is_running(tmp_path):
    transcript = session(
        tmp_path,
        [],
        a1={
            "agentType": "general-purpose",
            "description": "Probe",
            "toolUseId": "toolu_1",
            "requestShape": "background",
        },
    )
    assert claude_subagents.subagents(transcript) == [
        {
            "id": "a1",
            "toolUseId": "toolu_1",
            "type": "general-purpose",
            "description": "Probe",
            "background": True,
            "state": "running",
            "lastStep": None,
            "startedAt": None,
            "endedAt": None,
            "lastAt": None,
            "parentId": None,
            "depth": 1,
        }
    ]


def test_the_last_task_notification_gives_the_state(tmp_path):
    transcript = session(
        tmp_path, [notified("toolu_1", "failed"), notified("toolu_1", "completed")], a1=BACKGROUND
    )
    assert only(transcript)["state"] == "done"


def test_each_notification_status_is_a_state(tmp_path):
    for status, state in [
        ("completed", "done"),
        ("failed", "failed"),
        ("killed", "stopped"),
        ("stopped", "stopped"),
        ("running", "running"),
        ("lost", "ended"),
    ]:
        folder = tmp_path / status
        folder.mkdir()
        assert (
            only(session(folder, [notified("toolu_1", status)], a1=BACKGROUND))["state"] == state
        ), status


def test_a_notification_quoted_in_a_tool_call_is_not_an_end(tmp_path):
    quoted = said(tool("Bash", command=f"echo '{notification('toolu_1', 'completed')}'"))
    transcript = session(tmp_path, [quoted], a1=BACKGROUND)
    assert only(transcript)["state"] == "running"


def test_a_subagent_resumed_after_its_end_is_running(tmp_path):
    transcript = session(tmp_path, [notified("toolu_1", "completed"), resumed("a1")], a1=BACKGROUND)
    found = only(transcript)
    assert (found["state"], found["endedAt"]) == ("running", None)


def test_a_resumed_subagent_ends_with_the_notification_of_the_resuming_call(tmp_path):
    """After a resume, claude names the `SendMessage` call in `<tool-use-id>`, not the
    `Agent` call; the `<task-id>` is still the subagent's id."""
    transcript = session(
        tmp_path,
        [
            notified("toolu_1", "failed"),
            resumed("a1"),
            notified("toolu_9", "completed", at="2026-10-17T10:09:00.000Z"),
        ],
        a1=BACKGROUND,
    )
    found = only(transcript)
    assert (found["state"], found["endedAt"]) == ("done", epoch("2026-10-17T10:09:00.000Z"))


def test_a_replayed_resume_older_than_the_end_leaves_the_subagent_ended(tmp_path):
    """Claude can write a conversation's records into its transcript again, with their old
    timestamps and without the queue operations (measured, 2.1.293)."""
    transcript = session(
        tmp_path,
        [
            notified("toolu_1", "completed"),
            resumed("a1"),
            notified("toolu_9", "completed", at="2026-10-17T10:09:00.000Z"),
            resumed("a1"),
        ],
        a1=BACKGROUND,
    )
    found = only(transcript)
    assert (found["state"], found["endedAt"]) == ("done", epoch("2026-10-17T10:09:00.000Z"))


def test_a_resumed_foreground_subagent_is_running(tmp_path):
    transcript = session(tmp_path, [result("toolu_1"), resumed("a1")], a1=FOREGROUND)
    assert only(transcript)["state"] == "running"


def test_resuming_another_subagent_leaves_this_one_ended(tmp_path):
    transcript = session(tmp_path, [notified("toolu_1", "completed"), resumed("a2")], a1=BACKGROUND)
    assert only(transcript)["state"] == "done"


def test_a_foreground_subagent_runs_until_its_agent_call_has_a_result(tmp_path):
    assert only(session(tmp_path, [], a1=FOREGROUND))["state"] == "running"


def test_a_foreground_subagent_ends_with_its_agent_calls_result(tmp_path):
    transcript = session(tmp_path, [result("toolu_1")], a1=FOREGROUND)
    found = only(transcript)
    assert (found["state"], found["background"], found["endedAt"]) == (
        "done",
        False,
        epoch("2026-10-17T10:04:00.000Z"),
    )


def test_a_foreground_subagent_whose_call_failed_failed(tmp_path):
    transcript = session(tmp_path, [result("toolu_1", "boom", error=True)], a1=FOREGROUND)
    assert only(transcript)["state"] == "failed"


def test_a_foreground_subagent_cut_by_an_interrupt_is_stopped(tmp_path):
    cut = result("toolu_1", "[Request interrupted by user for tool use]", error=True)
    assert only(session(tmp_path, [cut], a1=FOREGROUND))["state"] == "stopped"


def test_an_async_launch_is_a_background_start_not_an_end(tmp_path):
    """Before 2.1.293 a `meta.json` had no `requestShape` (measured on older transcripts)."""
    launched = result(
        "toolu_1", "Async agent launched successfully.", isAsync=True, status="async_launched"
    )
    found = only(session(tmp_path, [launched], a1=FOREGROUND))
    assert (found["background"], found["state"]) == (True, "running")
    ended = session(
        tmp_path / "x" if (tmp_path / "x").mkdir() is None else None,
        [launched, notified("toolu_1", "completed")],
        a1=FOREGROUND,
    )
    assert only(ended)["state"] == "done"


def test_the_last_step_is_the_newest_tool_call(tmp_path):
    steps = {
        "a1": [
            {
                "type": "user",
                "timestamp": "2026-10-17T10:00:00.000Z",
                "message": {"content": "do the thing"},
            },
            said(tool("Read", file_path="/a/b.py")),
            said(text("Now I run the tests."), tool("Bash", command="pytest -q\nmore")),
            said(text("All pass.")),
        ]
    }
    found = only(session(tmp_path, [], steps, a1=BACKGROUND))
    assert found["lastStep"] == "Bash(pytest -q)"
    assert found["startedAt"] == epoch("2026-10-17T10:00:00.000Z")
    assert found["lastAt"] == epoch("2026-10-17T10:01:00.000Z")


def test_handing_back_the_report_is_not_a_step(tmp_path):
    steps = {
        "a1": [
            said(tool("Grep", pattern="subagents")),
            said(tool("SubagentHandback", report="the report")),
        ]
    }
    assert only(session(tmp_path, [], steps, a1=BACKGROUND))["lastStep"] == "Grep(subagents)"


def test_with_no_tool_call_the_last_step_is_the_newest_text_on_one_line(tmp_path):
    steps = {"a1": [said(text("first")), said(text("Looking at\n  the  files " + "x" * 200))]}
    step = only(session(tmp_path, [], steps, a1=BACKGROUND))["lastStep"]
    assert step.startswith("Looking at the files x")
    assert len(step) == STEP_LENGTH and step.endswith("…")


def test_a_subagent_that_wrote_nothing_has_no_step(tmp_path):
    steps = {"a1": [{"type": "user", "message": {"content": "go"}}]}
    assert only(session(tmp_path, [], steps, a1=BACKGROUND))["lastStep"] is None


def test_no_transcript_has_no_subagents(tmp_path):
    assert claude_subagents.subagents(None) == []
    assert claude_subagents.subagents(str(tmp_path / "missing.jsonl")) == []


def test_a_session_with_no_bound_transcript_is_found_by_its_id(tmp_path, monkeypatch):
    from hage.extensions.claude import adapter as claude

    folder = tmp_path / "projects" / "-tmp-x"
    folder.mkdir(parents=True)
    session(folder, [], a1=BACKGROUND)
    (folder / "sess.jsonl").rename(folder / "uuid-1.jsonl")
    (folder / "sess").rename(folder / "uuid-1")
    monkeypatch.setattr(claude, "SESSIONS_ROOT", str(tmp_path / "projects"))
    adapter = claude.ClaudeAdapter()
    assert [s["id"] for s in adapter.subagents(None, "uuid-1")] == ["a1"]
    assert adapter.subagents(None, "uuid-2") is None
    assert adapter.subagents(None, None) is None


def test_a_subagents_subagent_names_its_parent_and_depth(tmp_path):
    inner = {
        "toolUseId": "toolu_2",
        "requestShape": "foreground",
        "parentAgentId": "a1",
        "spawnDepth": 2,
    }
    found = {
        s["id"]: s
        for s in claude_subagents.subagents(session(tmp_path, [], a1=BACKGROUND, a2=inner))
    }
    assert (found["a1"]["parentId"], found["a1"]["depth"]) == (None, 1)
    assert (found["a2"]["parentId"], found["a2"]["depth"]) == ("a1", 2)


def test_a_foreground_subagents_subagent_ends_in_its_parents_file(tmp_path):
    inner = {
        "toolUseId": "toolu_2",
        "requestShape": "foreground",
        "parentAgentId": "a1",
        "spawnDepth": 2,
    }
    steps = {"a1": [said(tool("Agent", description="inner")), result("toolu_2")]}
    found = {
        s["id"]: s
        for s in claude_subagents.subagents(
            session(tmp_path, [result("toolu_1")], steps, a1=FOREGROUND, a2=inner)
        )
    }
    assert (found["a2"]["state"], found["a2"]["endedAt"]) == (
        "done",
        epoch("2026-10-17T10:04:00.000Z"),
    )


def test_a_background_subagents_subagent_ends_with_the_main_notification(tmp_path):
    inner = {
        "toolUseId": "toolu_2",
        "requestShape": "background",
        "parentAgentId": "a1",
        "spawnDepth": 2,
    }
    transcript = session(tmp_path, [notified("toolu_2", "completed")], a1=BACKGROUND, a2=inner)
    assert {s["id"]: s["state"] for s in claude_subagents.subagents(transcript)}["a2"] == "done"


RESTART_AT = "2026-10-17T10:20:00.000Z"


def restarted(*task_ids: str, at: str = RESTART_AT) -> dict:
    """What a new claude process enqueues for the background subagents of the one that
    exited: their ids, no `<tool-use-id>` (measured)."""
    ids = "".join(f"<task-id>{task_id}</task-id>\n" for task_id in task_ids)
    return {
        "type": "queue-operation",
        "operation": "enqueue",
        "timestamp": at,
        "content": (
            f"<task-notification>\n{ids}<status>stopped</status>\n<summary>{len(task_ids)}"
            " background agents didn't finish before the previous session ended</summary>\n"
            "</task-notification>"
        ),
    }


INNER_BACKGROUND = {
    "toolUseId": "toolu_2",
    "requestShape": "background",
    "parentAgentId": "a1",
    "spawnDepth": 2,
}


def states(transcript: str) -> dict[str, tuple[str, float | None]]:
    return {s["id"]: (s["state"], s["endedAt"]) for s in claude_subagents.subagents(transcript)}


def test_a_notification_with_only_a_task_id_ends_that_subagent(tmp_path):
    transcript = session(tmp_path, [restarted("a1")], a1=BACKGROUND)
    assert states(transcript)["a1"] == ("stopped", epoch(RESTART_AT))


def test_a_subagent_resumed_after_a_restart_is_running(tmp_path):
    """Before the resumed subagent writes its first new record, too."""
    steps = {"a1": [said(tool("Bash", command="sleep 60"), at="2026-10-17T10:10:00.000Z")]}
    transcript = session(
        tmp_path,
        [restarted("a1"), resumed("a1", at="2026-10-17T10:21:00.000Z")],
        steps,
        a1=BACKGROUND,
    )
    assert states(transcript)["a1"] == ("running", None)


def test_a_subagent_that_last_wrote_before_a_restart_is_stopped(tmp_path):
    """The restart notice names only the main session's subagents; a subagent's own
    background subagent died with the process too, and no record says so."""
    steps = {"a2": [said(tool("Bash", command="sleep 60"), at="2026-10-17T10:10:00.000Z")]}
    transcript = session(tmp_path, [restarted("a1")], steps, a1=BACKGROUND, a2=INNER_BACKGROUND)
    assert states(transcript)["a2"] == ("stopped", epoch(RESTART_AT))


def test_a_subagent_that_writes_after_a_restart_is_running(tmp_path):
    steps = {"a2": [said(tool("Bash", command="sleep 60"), at="2026-10-17T10:30:00.000Z")]}
    transcript = session(tmp_path, [restarted("a1")], steps, a1=BACKGROUND, a2=INNER_BACKGROUND)
    assert states(transcript)["a2"] == ("running", None)


# -- the view's subagent facts (#423) --------------------------------------------------


# As claude-agent-acp 0.89.1 streams a background subagent into the root session (measured).
def test_claudes_subagent_calls_carry_the_facts_a_view_reads():
    from hage.extensions.claude.adapter import view_facts

    def update(**claude_code):
        return {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "toolu_agent",
            "rawInput": {"description": "Probe"},
            "_meta": {"claudeCode": claude_code},
        }

    assert view_facts(update(toolName="Agent"))["_meta"]["hage"] == {"subagent": "Probe"}
    launched = update(toolName="Agent", toolResponse={"isAsync": True, "status": "async_launched"})
    assert view_facts(launched)["_meta"]["hage"] == {"subagent": "Probe", "background": True}
    child = update(toolName="Bash", parentToolUseId="toolu_agent")
    assert view_facts(child)["_meta"]["hage"] == {"parentCall": "toolu_agent"}
    plain = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}
    assert view_facts(plain) == plain


def test_a_subagents_meta_file_is_read_again_only_when_it_changed(tmp_path, monkeypatch):
    main = tmp_path / "sess.jsonl"
    main.write_text("")
    folder = tmp_path / "sess" / "subagents"
    folder.mkdir(parents=True)
    meta = folder / "agent-a1.meta.json"
    meta.write_text(json.dumps({"agentType": "reviewer", "description": "Review"}))
    reads: list = []
    monkeypatch.setattr(
        claude_subagents,
        "_stored_meta",
        by_stat(lambda path: reads.append(path) or read_json(path)),
    )
    assert claude_subagents.subagents(str(main))[0]["description"] == "Review"
    claude_subagents.subagents(str(main))
    assert len(reads) == 1
    meta.write_text(json.dumps({"agentType": "reviewer", "description": "Audit the whole diff"}))
    assert claude_subagents.subagents(str(main))[0]["description"] == "Audit the whole diff"
    assert len(reads) == 2
