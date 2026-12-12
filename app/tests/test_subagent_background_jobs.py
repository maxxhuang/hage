"""A background job that a subagent starts is its session's job (#410), with `subagentId`: the
subagent that started it (None for the session's own). The agent's job reader reads the
subagent's own file.

Measured 2026-10-31. claude 2.1.285: the Bash result with `backgroundTaskId` is in
`subagents/agent-<id>.jsonl`; the `<task-notification>` is in that file (a `user` message or a
`queued_command` attachment) and in the main transcript (`queue-operation`), 3 of 3.
"""

from __future__ import annotations

import json
from pathlib import Path

import test_agy_background_jobs as aj
import test_claude_background_jobs as cj
import test_omp_background_jobs as oj
import test_omp_subagents as osub

from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp import adapter as omp

CODEX = Path(__file__).parent / "fixtures" / "codex" / "subagent-jobs"
CODEX_PARENT = "01a191dc-1ed8-7821-bc14-e2ff3c07bf2a"
CODEX_CHILD = "01a191dc-44a8-7903-8fbe-4a58245c5e73"


def codex_rollout(thread_id: str) -> str:
    [path] = (CODEX / "sessions" / "2026" / "10" / "31").glob(f"rollout-*-{thread_id}.jsonl")
    return str(path)


def claude_session(tmp_path, main: list[dict], **subagents: tuple[dict, list[dict]]) -> str:
    path = tmp_path / "sess.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in main))
    folder = tmp_path / "sess" / "subagents"
    folder.mkdir(parents=True)
    for agent_id, (meta, records) in subagents.items():
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta))
        (folder / f"agent-{agent_id}.jsonl").write_text(
            "".join(
                json.dumps({**r, "isSidechain": True, "agentId": agent_id}) + "\n" for r in records
            )
        )
    return str(path)


def sub_meta(description: str, tool_use: str = "toolu_9", **more) -> dict:
    return {
        "agentType": "general-purpose",
        "description": description,
        "toolUseId": tool_use,
        "spawnDepth": 1,
        "requestShape": "foreground",
        **more,
    }


def jobs(adapter, transcript: str) -> list[tuple]:
    return [
        (j["id"], j["subagentId"], j["state"], j["exitCode"])
        for j in adapter.background_jobs(transcript)
    ]


def labels(found: list[dict]) -> list[str | None]:
    return [j["subagentLabel"] for j in found]


def test_a_claude_subagents_job_is_the_sessions_job_named_by_its_subagent(tmp_path):
    transcript = claude_session(
        tmp_path,
        [
            cj.bash("toolu_1", "ls", run_in_background=True),
            cj.asked("toolu_1", "bq1"),
            cj.call("toolu_9", "Agent", description="Probe", prompt="look"),
        ],
        a1=(
            sub_meta("Probe"),
            [
                cj.bash("toolu_5", "sleep 5; exit 3", run_in_background=True),
                cj.asked("toolu_5", "bs1"),
                {
                    "type": "user",
                    "timestamp": "2026-10-29T10:05:00.000Z",
                    "message": {
                        "role": "user",
                        "content": cj.note("bs1", "failed", "failed with exit code 3"),
                    },
                },
            ],
        ),
    )
    assert jobs(ClaudeAdapter(), transcript) == [
        ("bq1", None, "running", None),
        ("bs1", "a1", "failed", 3),
    ]
    assert labels(ClaudeAdapter().background_jobs(transcript)) == [None, "Probe"]


def test_a_claude_subagents_job_with_no_tool_use_result_is_read_from_the_result_text(tmp_path):
    """claude 2.1.293 through claude-agent-acp writes a subagent's Bash result with no
    `toolUseResult`: only the text names the job."""
    started = cj.asked("toolu_5", "bs1")
    del started["toolUseResult"]
    transcript = claude_session(
        tmp_path,
        [],
        a1=(
            sub_meta("Probe"),
            [cj.bash("toolu_5", "sleep 5; exit 3", run_in_background=True), started],
        ),
    )
    assert jobs(ClaudeAdapter(), transcript) == [("bs1", "a1", "running", None)]


def test_a_claude_subagents_notice_after_partial_stdout_names_its_job(tmp_path):
    """When claude moves a running command, its notice follows the stdout so far (#823)."""
    started = cj.moved("toolu_5", "bs1")
    del started["toolUseResult"]
    block = started["message"]["content"][0]
    block["content"] = "ok\n" + block["content"]
    transcript = claude_session(
        tmp_path, [], a1=(sub_meta("Probe"), [cj.bash("toolu_5", "make"), started])
    )
    [job] = ClaudeAdapter().background_jobs(transcript)
    assert (job["id"], job["how"], job["output"]) == ("bs1", "moved", f"{cj.OUT}/bs1.output")


def test_a_claude_subagents_job_output_is_from_claudes_notice_not_from_quoted_stdout(tmp_path):
    """Stdout before claude's notice can quote an older notice (#823)."""
    started = cj.moved("toolu_5", "bs1")
    del started["toolUseResult"]
    block = started["message"]["content"][0]
    block["content"] = (
        f"Output is being written to: {cj.OUT}/old.output\n"
        "Command was moved to the background (ID: old)\nOutput is being written to: "
        f"{cj.OUT}/old2.output\n" + block["content"]
    )
    transcript = claude_session(
        tmp_path, [], a1=(sub_meta("Probe"), [cj.bash("toolu_5", "make"), started])
    )
    [job] = ClaudeAdapter().background_jobs(transcript)
    assert (job["id"], job["output"]) == ("bs1", f"{cj.OUT}/bs1.output")


def test_a_claude_subagents_result_with_an_id_inside_a_line_is_no_job(tmp_path):
    """Only claude's own notice at a line start names a job (#823)."""
    printed = cj.result(
        "toolu_5",
        "run 4 was moved to the background (ID: abc123)\n"
        "run 5: Command running in background with ID: def456",
    )
    del printed["toolUseResult"]
    transcript = claude_session(
        tmp_path, [], a1=(sub_meta("Probe"), [cj.bash("toolu_5", "cat notes.md"), printed])
    )
    assert ClaudeAdapter().background_jobs(transcript) == []


def test_a_claude_subagents_job_with_no_end_is_stopped_when_its_subagent_ended(tmp_path):
    """claude 2.1.293 terminates a subagent's job at the subagent's final response and writes
    no notification (measured: `sleep 30` left running, no end in any file)."""
    transcript = claude_session(
        tmp_path,
        [
            cj.call("toolu_9", "Agent", description="Leave probe", prompt="look"),
            cj.result("toolu_9", "launched", "2026-10-29T10:00:09.000Z", status="completed"),
        ],
        a1=(
            sub_meta("Leave probe"),
            [cj.bash("toolu_5", "sleep 30", run_in_background=True), cj.asked("toolu_5", "bs1")],
        ),
    )
    [job] = ClaudeAdapter().background_jobs(transcript)
    assert (job["state"], job["endedAt"], job["note"]) == (
        "stopped",
        cj.epoch("2026-10-29T10:00:09.000Z"),
        "claude stops a subagent's job at the subagent's end",
    )


def test_a_claude_subagents_job_ends_by_the_notification_in_the_main_transcript(tmp_path):
    transcript = claude_session(
        tmp_path,
        [
            cj.call("toolu_9", "Agent", description="Probe", prompt="look"),
            cj.queued(cj.note("bs1", "completed", "completed (exit code 0)", "toolu_5")),
        ],
        a1=(
            sub_meta("Probe"),
            [cj.bash("toolu_5", "sleep 20", run_in_background=True), cj.asked("toolu_5", "bs1")],
        ),
    )
    assert jobs(ClaudeAdapter(), transcript) == [("bs1", "a1", "done", 0)]


def test_a_codex_subagents_job_is_read_from_its_own_rollout_and_the_parents_job_once():
    """codex 0.166.0, `codex exec` (2026-10-31): the parent polled `sleep 3; echo parent` to
    its end, then spawned `jobprobe`, which polled `sleep 4; exit 2`. The child's rollout
    starts with a copy of the parent's history (to `subagent_history_start_ordinal` 17), with
    the parent's job in it."""
    found = CodexAdapter(home=str(CODEX)).background_jobs(codex_rollout(CODEX_PARENT))
    assert [(j["label"], j["subagentId"], j["state"], j["exitCode"]) for j in found] == [
        ("sleep 3; echo parent", None, "done", 0),
        ("sleep 4; exit 2", CODEX_CHILD, "failed", 2),
    ]
    assert labels(found) == [None, "jobprobe"]


def test_an_omp_subagents_async_bash_job_is_read_from_its_own_file(tmp_path, monkeypatch):
    """omp 17.4.0: a subagent `SleepyProbe` ran `bash` with `async: true` in its own file
    `<stem>/SleepyProbe.jsonl` (2 of 212 subagent files, 2026-10-31)."""
    monkeypatch.setattr(omp, "DAEMONS_ROOT", str(tmp_path / "run"))
    transcript = osub.session(
        tmp_path,
        [osub.task_call(osub.CALL, "SleepyProbe")],
        SleepyProbe=[
            *osub.header(),
            *oj.bash("c1", "bg_1", "sleep 3"),
            oj.delivered([("bg_1", "bash", 3000, "done")], "2026-10-29T10:00:03.000Z"),
        ],
    )
    found = omp.OmpAdapter().background_jobs(transcript)
    assert [(j["id"], j["subagentId"], j["state"]) for j in found] == [
        ("bg_1", "SleepyProbe", "done")
    ]


def agy_child_with_a_job(tmp_path) -> Path:
    """The parent's transcript; its child `Probe` ran `sleep 4; exit 2` in the background. The
    child's step 0 is the parent's message (agy 1.4.0, #232)."""
    path = aj.transcript(tmp_path, [])
    meta = aj.own(tmp_path) / "subagents" / f"{aj.CHILD}.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(
        json.dumps(
            {
                "conversationId": aj.CHILD,
                "state": "SUBAGENT_STATE_ALIVE",
                "spawnStepIndex": 2,
                "subagentDescriptor": {"typeName": "self", "role": "Probe"},
            }
        )
    )
    told = {
        "step_index": 0,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-10-29T06:38:20Z",
        "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp=2026-10-29T06:38:20Z sender="
        f"{aj.CID} priority=MESSAGE_PRIORITY_HIGH content=go\n</SYSTEM_MESSAGE>",
    }
    aj.transcript(
        tmp_path,
        [
            told,
            aj.called(3, "2026-10-29T06:38:27Z", aj.command("sleep 4; exit 2", "Sleep then fail")),
            aj.backgrounded(4, "2026-10-29T06:38:41Z", "sleep 4; exit 2", aj.CHILD),
        ],
        aj.CHILD,
    )
    task = f"{aj.CHILD}/task-4"
    end = aj.own(tmp_path, aj.CHILD) / "messages" / "m4.json"
    end.parent.mkdir(parents=True)
    end.write_text(
        json.dumps(
            {
                "id": "m4",
                "recipient": aj.CHILD,
                "sender": task,
                "timestamp": "2026-10-29T06:38:46Z",
                "content": f'Task id "{task}" finished with result:\nCommand exited with code 2.',
            }
        )
    )
    return path


def test_an_agy_subagents_command_is_read_from_its_child_conversation(tmp_path):
    """agy: a child conversation runs `run_command` past `WaitMsBeforeAsync` (5 of 13 child
    conversations, 2026-10-31); its end is in the child's own `messages/`."""
    path = agy_child_with_a_job(tmp_path)
    found = AgyAdapter(home=str(tmp_path)).background_jobs(str(path), aj.CID)
    assert [(j["label"], j["subagentId"], j["state"], j["exitCode"]) for j in found] == [
        ("Sleep then fail", aj.CHILD, "failed", 2)
    ]
    assert labels(found) == ["Probe"]


def test_a_codex_child_stored_as_a_session_lists_no_jobs_its_parent_lists():
    """Before #410 a child rollout could become a session through its writer's process: its
    job is in its parent's list, so it is not a second row in the child's."""
    adapter = CodexAdapter(home=str(CODEX))
    assert adapter.background_jobs(codex_rollout(CODEX_CHILD), CODEX_CHILD) == []


def test_an_agy_child_stored_as_a_session_lists_no_jobs_its_parent_lists(tmp_path):
    agy_child_with_a_job(tmp_path)
    child = aj.own(tmp_path, aj.CHILD) / "logs" / "transcript.jsonl"
    assert AgyAdapter(home=str(tmp_path)).background_jobs(str(child), aj.CHILD) == []


def test_a_job_of_a_claude_subagents_subagent_is_named_by_the_inner_subagent(tmp_path):
    transcript = claude_session(
        tmp_path,
        [],
        a1=(sub_meta("Outer"), [cj.call("toolu_8", "Agent", description="Inner", prompt="x")]),
        a2=(
            sub_meta("Inner", "toolu_8", parentAgentId="a1", spawnDepth=2),
            [cj.bash("toolu_5", "make", run_in_background=True), cj.asked("toolu_5", "bs2")],
        ),
    )
    assert jobs(ClaudeAdapter(), transcript) == [("bs2", "a2", "running", None)]
