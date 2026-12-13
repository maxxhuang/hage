"""A claude session's background jobs, read from its main transcript (#371).

Measured on claude 2.1.285 and 2.1.293, 2026-10-30, in 600 main transcripts: a Bash call's
`tool_result` record carries `toolUseResult.backgroundTaskId`. Asked (`run_in_background`):
"Command running in background with ID: <id>. Output is being written to: <path>". Moved by the
timeout: `timedOutAfterMs` and "Command did not complete within its <N>s timeout and was moved to
the background (ID: <id>)". Moved so that a message can reach the model:
`backgroundedToDeliverMessage`. The end is a `<task-notification>` (in a `queue-operation`, a
`user` message or a `queued_command` attachment) with `<status>` `completed`, `failed` or
`killed`. A `TaskStop` gives no notification, only its own result.
"""

from __future__ import annotations

import json
from datetime import datetime

from hage.extensions.claude import jobs as claude_jobs
from hage.extensions.claude import subagents as claude_subagents

OUT = "/private/tmp/claude-1/-p/sess/tasks"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def bash(call_id: str, command: str, at: str = "2026-10-29T10:00:00.000Z", **more) -> dict:
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": call_id,
                    "name": "Bash",
                    "input": {"command": command, **more},
                }
            ]
        },
    }


def call(call_id: str, name: str, at: str = "2026-10-29T10:00:00.000Z", **raw) -> dict:
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {"content": [{"type": "tool_use", "id": call_id, "name": name, "input": raw}]},
    }


def result(
    call_id: str, text: str, at: str = "2026-10-29T10:00:01.000Z", error: bool = False, **outcome
) -> dict:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": text}
    if error:
        block["is_error"] = True
    return {
        "type": "user",
        "timestamp": at,
        "message": {"role": "user", "content": [block]},
        "toolUseResult": {"stdout": "", "stderr": "", "interrupted": False, **outcome},
    }


def asked(call_id: str, job: str, at: str = "2026-10-29T10:00:01.000Z") -> dict:
    return result(
        call_id,
        f"Command running in background with ID: {job}. Output is being "
        f"written to: {OUT}/{job}.output. You will be notified when it completes.",
        at,
        backgroundTaskId=job,
    )


def moved(call_id: str, job: str, at: str = "2026-10-29T10:02:00.000Z") -> dict:
    return result(
        call_id,
        f"Command did not complete within its 120s timeout and was moved to "
        f"the background (ID: {job}). Output is being written to: {OUT}/{job}.output. "
        "You will be notified when it completes. If it is still running after 30m in "
        "the background, it will be stopped and you will be notified.",
        at,
        backgroundTaskId=job,
        timedOutAfterMs=120000,
    )


def note(job: str, status: str, summary: str, call_id: str = "toolu_x") -> str:
    return (
        f"<task-notification>\n<task-id>{job}</task-id>\n<tool-use-id>{call_id}</tool-use-id>"
        f"\n<output-file>{OUT}/{job}.output</output-file>\n<status>{status}</status>\n"
        f"<summary>{summary}</summary>\n</task-notification>"
    )


def queued(text: str, at: str = "2026-10-29T10:05:00.000Z", operation: str = "enqueue") -> dict:
    return {"type": "queue-operation", "operation": operation, "timestamp": at, "content": text}


def write(tmp_path, records: list[dict]) -> str:
    main = tmp_path / "sess.jsonl"
    main.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(main)


def only(transcript: str) -> dict:
    found = claude_jobs.background_jobs(transcript)
    assert len(found) == 1, found
    return found[0]


def test_an_asked_job_runs_with_its_label_and_output(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash(
                    "toolu_1",
                    "uv run pytest -q\n  tests/",
                    run_in_background=True,
                    description="Run the tests",
                ),
                asked("toolu_1", "bq1"),
            ],
        )
    )
    assert job == {
        "id": "bq1",
        "toolUseId": "toolu_1",
        "kind": "bash",
        "label": "Run the tests",
        "command": "uv run pytest -q\n  tests/",
        "how": "asked",
        "state": "running",
        "exitCode": None,
        "output": f"{OUT}/bq1.output",
        "startedAt": epoch("2026-10-29T10:00:00.000Z"),
        "endedAt": None,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_job_with_no_description_is_labelled_by_its_command_on_one_line(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "sleep 5 &&\n echo hi", run_in_background=True),
                asked("toolu_1", "bq1"),
            ],
        )
    )
    assert job["label"] == "sleep 5 && echo hi"


def test_a_command_past_its_timeout_is_moved(tmp_path):
    job = only(write(tmp_path, [bash("toolu_1", "make all"), moved("toolu_1", "bm1")]))
    assert (job["how"], job["state"], job["output"]) == ("moved", "running", f"{OUT}/bm1.output")


def test_a_command_moved_so_a_message_can_reach_the_model_is_moved(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "make all"),
                result(
                    "toolu_1",
                    "Command was moved to the background (ID: bd1) so that a message that "
                    "arrived while it was running can reach you; it was not stopped.",
                    backgroundTaskId="bd1",
                    backgroundedToDeliverMessage=True,
                ),
            ],
        )
    )
    assert (job["id"], job["how"], job["state"]) == ("bd1", "moved", "running")


def test_a_completed_job_is_done_with_exit_code_0(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "ls", run_in_background=True),
                asked("toolu_1", "bq1"),
                queued(
                    note(
                        "bq1",
                        "completed",
                        'Background command "ls" completed (exit code 0)',
                        "toolu_1",
                    )
                ),
            ],
        )
    )
    assert (job["state"], job["exitCode"], job["endedAt"]) == (
        "done",
        0,
        epoch("2026-10-29T10:05:00.000Z"),
    )


def test_a_completed_job_with_no_exit_code_in_its_summary_has_no_code(tmp_path):
    """claude 2.1.293 writes "(exit code 0)" on every completed Bash job (518 of 518); a
    summary without it gives no code, as agy."""
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "ls", run_in_background=True),
                asked("toolu_1", "bq1"),
                queued(note("bq1", "completed", 'Background command "ls" completed')),
            ],
        )
    )
    assert (job["state"], job["exitCode"]) == ("done", None)


def test_a_failed_job_keeps_its_exit_code(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "false", run_in_background=True),
                asked("toolu_1", "bq1"),
                queued(
                    note("bq1", "failed", 'Background command "false" failed with exit code 144')
                ),
            ],
        )
    )
    assert (job["state"], job["exitCode"]) == ("failed", 144)


def test_a_job_stopped_at_its_time_limit_is_stopped(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "make all"),
                moved("toolu_1", "bm1"),
                queued(
                    note(
                        "bm1",
                        "killed",
                        'Background command "make all" was stopped after reaching '
                        "its background time limit",
                    )
                ),
            ],
        )
    )
    assert (job["state"], job["exitCode"]) == ("stopped", None)


def test_task_stop_on_the_job_stops_it(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "tail -f log", run_in_background=True),
                asked("toolu_1", "bq1"),
                call("toolu_2", "TaskStop", "2026-10-29T10:03:00.000Z", task_id="bq1"),
                result(
                    "toolu_2",
                    '{"message":"Successfully stopped task: bq1 (tail -f log)"}',
                    "2026-10-29T10:03:01.000Z",
                    message="Successfully stopped task: bq1",
                ),
            ],
        )
    )
    assert (job["state"], job["endedAt"]) == ("stopped", epoch("2026-10-29T10:03:01.000Z"))


def test_a_task_stop_that_failed_stops_nothing(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "tail -f log", run_in_background=True),
                asked("toolu_1", "bq1"),
                call("toolu_2", "TaskStop", task_id="bq1"),
                result("toolu_2", "No task found with ID: bq1", error=True),
            ],
        )
    )
    assert job["state"] == "running"


def test_the_end_is_found_in_a_user_message_and_in_an_attachment(tmp_path):
    found = claude_jobs.background_jobs(
        write(
            tmp_path,
            [
                bash("toolu_1", "a", run_in_background=True),
                asked("toolu_1", "bq1"),
                bash("toolu_2", "b", run_in_background=True),
                asked("toolu_2", "bq2"),
                {
                    "type": "user",
                    "timestamp": "2026-10-29T10:06:00.000Z",
                    "message": {
                        "role": "user",
                        "content": note("bq1", "completed", "done (exit code 0)"),
                    },
                    "origin": {"kind": "task-notification"},
                },
                {
                    "type": "attachment",
                    "timestamp": "2026-10-29T10:07:00.000Z",
                    "attachment": {
                        "type": "queued_command",
                        "prompt": note("bq2", "failed", "failed with exit code 2"),
                    },
                },
            ],
        )
    )
    assert [(j["id"], j["state"], j["exitCode"]) for j in found] == [
        ("bq1", "done", 0),
        ("bq2", "failed", 2),
    ]


def test_the_first_record_of_an_end_gives_its_time(tmp_path):
    end = note("bq1", "completed", "completed (exit code 0)")
    job = only(
        write(
            tmp_path,
            [
                bash("toolu_1", "ls", run_in_background=True),
                asked("toolu_1", "bq1"),
                queued(end),
                queued(end, "2026-10-29T10:09:00.000Z", "remove"),
            ],
        )
    )
    assert job["endedAt"] == epoch("2026-10-29T10:05:00.000Z")


def test_a_subagent_notification_stays_out_of_the_list(tmp_path):
    transcript = write(
        tmp_path,
        [
            call("toolu_9", "Agent", description="Probe", prompt="look", run_in_background=True),
            result("toolu_9", "Async agent launched", isAsync=True, agentId="a123"),
            queued(note("a123", "completed", 'Agent "Probe" finished', "toolu_9")),
            bash("toolu_1", "ls", run_in_background=True),
            asked("toolu_1", "bq1"),
            queued(note("bq1", "completed", "completed (exit code 0)", "toolu_1")),
        ],
    )
    assert [j["id"] for j in claude_jobs.background_jobs(transcript)] == ["bq1"]
    assert claude_subagents.subagents(transcript) == []


def test_a_plain_bash_call_is_not_a_job(tmp_path):
    transcript = write(tmp_path, [bash("toolu_1", "ls"), result("toolu_1", "a\nb")])
    assert claude_jobs.background_jobs(transcript) == []


MONITOR_STARTED = (
    "Monitor started (task {job}, expires in 30m unless the source ends first; you get one "
    "notice at expiry — re-arm if you still need the watch). You will be notified on each event."
)


def monitor(job: str = "bmon1") -> list[dict]:
    """A Monitor call and its start, measured on claude 2.1.311 (2026-12-12)."""
    return [
        call(
            "toolu_2", "Monitor", command="tail -f x", description="issue move", timeout_ms=1800000
        ),
        result(
            "toolu_2",
            MONITOR_STARTED.format(job=job),
            taskId=job,
            timeoutMs=1800000,
            persistent=False,
        ),
    ]


def event(job: str, text: str, at: str = "2026-10-29T10:05:00.000Z") -> dict:
    return queued(
        f'<task-notification>\n<task-id>{job}</task-id>\n<summary>Monitor event: "issue move"'
        f"</summary>\n<event>{text}</event>\n</task-notification>",
        at,
    )


def test_a_monitor_is_a_job_that_runs_through_its_events(tmp_path):
    """Each line a Monitor's command prints comes as a notification with no `<status>`."""
    job = only(write(tmp_path, [*monitor(), event("bmon1", "#100 transfer ok")]))
    assert {k: job[k] for k in ("id", "toolUseId", "kind", "label", "command", "how")} == {
        "id": "bmon1",
        "toolUseId": "toolu_2",
        "kind": "monitor",
        "label": "issue move",
        "command": "tail -f x",
        "how": "asked",
    }
    assert (job["state"], job["endedAt"]) == ("running", None)


def test_a_monitor_that_expires_is_stopped(tmp_path):
    expired = (
        "[Monitor expired after 30m with 1 event delivered. Re-arm it if you still need the watch.]"
    )
    last = event("bmon1", expired, "2026-10-29T10:30:00.000Z")
    job = only(write(tmp_path, [*monitor(), event("bmon1", "#100 transfer ok"), last]))
    assert (job["state"], job["exitCode"], job["endedAt"]) == (
        "stopped",
        None,
        epoch("2026-10-29T10:30:00.000Z"),
    )


def test_a_monitor_whose_command_ends_has_its_exit_code(tmp_path):
    ends = {
        ("completed", 'Monitor "issue move" stream ended'): ("done", None),
        ("completed", 'Monitor "issue move" ended without producing output (exit 0)'): ("done", 0),
        ("failed", 'Monitor "issue move" script failed (exit 144)'): ("failed", 144),
    }
    for (status, summary), want in ends.items():
        end = queued(note("bmon1", status, summary, "toolu_2"), "2026-10-29T10:06:00.000Z")
        job = only(write(tmp_path, [*monitor(), event("bmon1", "x"), end]))
        assert (job["state"], job["exitCode"]) == want, summary


def test_task_stop_on_a_monitor_stops_it(tmp_path):
    job = only(
        write(
            tmp_path,
            [
                *monitor(),
                call("toolu_3", "TaskStop", task_id="bmon1"),
                result("toolu_3", "stopped task bmon1", at="2026-10-29T10:07:00.000Z"),
            ],
        )
    )
    assert job["state"] == "stopped"


def test_a_monitor_with_no_tool_use_result_is_named_by_its_text(tmp_path):
    """A subagent's Monitor result has no `toolUseResult` (2.1.293): its text names the task."""
    started = monitor("bmon2")
    del started[1]["toolUseResult"]
    assert only(write(tmp_path, started))["id"] == "bmon2"


def test_a_monitor_call_that_failed_is_no_job(tmp_path):
    failed = result("toolu_2", "<tool_use_error>InputValidationError</tool_use_error>", error=True)
    failed["toolUseResult"] = "InputValidationError: Monitor failed"
    assert claude_jobs.background_jobs(write(tmp_path, [monitor()[0], failed])) == []


def test_no_transcript_gives_no_jobs(tmp_path):
    assert claude_jobs.background_jobs(None) == []
    assert claude_jobs.background_jobs(str(tmp_path / "missing.jsonl")) == []


def test_a_job_added_later_is_read_from_where_the_last_read_stopped(tmp_path):
    transcript = write(
        tmp_path, [bash("toolu_1", "ls", run_in_background=True), asked("toolu_1", "bq1")]
    )
    assert [j["state"] for j in claude_jobs.background_jobs(transcript)] == ["running"]
    with open(transcript, "a") as f:
        f.write(json.dumps(queued(note("bq1", "failed", "failed with exit code 1"))) + "\n")
    assert [j["state"] for j in claude_jobs.background_jobs(transcript)] == ["failed"]


def test_a_result_with_no_background_task_id_that_quotes_a_notice_is_no_job(tmp_path):
    """A `cat` of a handoff or transcript can print claude's own notices (#823)."""
    quoted = (
        "Command was moved to the background (ID: abc123). Output is being written to: "
        f"{OUT}/abc123.output\n"
        f"Command running in background with ID: def456. Output is being written to: "
        f"{OUT}/def456.output"
    )
    for text in quoted.splitlines():
        transcript = write(tmp_path, [bash("toolu_1", "cat handoff.md"), result("toolu_1", text)])
        assert claude_jobs.background_jobs(transcript) == [], text


def test_a_failed_call_whose_result_is_text_is_no_job(tmp_path):
    """claude writes a failed Bash call's `toolUseResult` as the error text (#823)."""
    failed = result("toolu_1", "", error=True)
    failed["toolUseResult"] = failed["message"]["content"][0]["content"] = (
        "Error: Exit code 1\nCommand was moved to the background (ID: abc123)"
    )
    transcript = write(tmp_path, [bash("toolu_1", "cat handoff.md"), failed])
    assert claude_jobs.background_jobs(transcript) == []


def test_a_moved_jobs_output_is_from_claudes_notice_not_from_quoted_stdout(tmp_path):
    """claude writes its notice after the stdout so far (#823)."""
    started = moved("toolu_1", "bq1")
    block = started["message"]["content"][0]
    block["content"] = f"Output is being written to: {OUT}/old.output\n" + block["content"]
    [job] = claude_jobs.background_jobs(write(tmp_path, [bash("toolu_1", "make"), started]))
    assert job["output"] == f"{OUT}/bq1.output"
