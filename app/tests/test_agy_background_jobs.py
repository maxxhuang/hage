"""An agy conversation's background jobs, read from disk (#372).

Records as agy 1.4.10 writes them (measured 2026-10-30 on 120 conversations): the GENERIC step
"Tool is running as a background task with task id: <cid>/task-<step>" after a `run_command`
call, and the end as `.system_generated/messages/<uuid>.json` from sender `<cid>/task-<step>`.
"""

from __future__ import annotations

import json
from pathlib import Path

from hage.extensions.agy.adapter import AgyAdapter

CID = "ea6329c6-7083-41da-a54d-a6c7b8c7817e"
CHILD = "50036534-b78e-424c-a160-04761eff6f57"


def own(root: Path, cid: str = CID) -> Path:
    return root / "brain" / cid / ".system_generated"


def transcript(root: Path, steps: list[dict], cid: str = CID) -> Path:
    path = own(root, cid) / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(s) + "\n" for s in steps))
    return path


def called(index: int, at: str, *calls: tuple[str, dict]) -> dict:
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "created_at": at,
        "tool_calls": [
            {"name": name, "args": {k: json.dumps(v) for k, v in args.items()}}
            for name, args in calls
        ],
    }


def command(line: str, summary: str | None = None) -> tuple[str, dict]:
    args = {"CommandLine": line, "WaitMsBeforeAsync": "10000"}
    if summary:
        args["toolSummary"] = summary
    return "run_command", args


def backgrounded(index: int, at: str, description: str, cid: str = CID) -> dict:
    """The step stays RUNNING after the command ends (measured)."""
    log = (
        f"file:///home/.gemini/antigravity-cli/brain/{cid}/.system_generated/tasks/task-{index}.log"
    )
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "GENERIC",
        "status": "RUNNING",
        "created_at": at,
        "content": f"Created At: {at}\nTool is running as a background task with task id: "
        f"{cid}/task-{index}\nTask Description: {description}\n"
        f"Task logs are available at: {log}\nYOU MUST TAKE ONE OF THE FOLLOWING",
    }


def done_step(index: int, at: str) -> dict:
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "GENERIC",
        "status": "DONE",
        "created_at": at,
        "content": f"Created At: {at}\nCommand exited with code 0.",
    }


def message(
    root: Path, name: str, sender: str, at: str, content: str, title: str | None = None
) -> None:
    folder = own(root) / "messages"
    folder.mkdir(parents=True, exist_ok=True)
    body = {
        "id": name,
        "recipient": CID,
        "sender": sender,
        "priority": "MESSAGE_PRIORITY_HIGH",
        "timestamp": at,
        "content": content,
    }
    if title:
        body["renderDetails"] = {"messageTitle": title}
    (folder / f"{name}.json").write_text(json.dumps(body))


def finished(root: Path, step: int, at: str, code: int, wording: str = "Command") -> None:
    task = f"{CID}/task-{step}"
    message(
        root,
        f"m{step}",
        task,
        at,
        f'Task id "{task}" finished with result:\n{wording} exited with code {code}.\n\n'
        "Command output:\nok",
        "Some command finished",
    )


def jobs(root: Path, path: Path | None = None) -> list[dict] | None:
    return AgyAdapter(home=str(root)).background_jobs(str(path) if path else None, CID)


def test_a_command_past_its_wait_that_exited_0_is_a_done_moved_job(tmp_path):
    transcript(
        tmp_path,
        [
            called(
                37,
                "2026-10-29T06:38:27Z",
                command("ls", "List"),
                command("gh run download 171601", "Download CI artifacts"),
            ),
            done_step(38, "2026-10-29T06:38:39Z"),
            backgrounded(39, "2026-10-29T06:38:41Z", "gh run download 171601"),
        ],
    )
    finished(tmp_path, 39, "2026-10-29T06:38:59.834747Z", 0)
    [job] = jobs(tmp_path)
    assert job == {
        "id": f"{CID}/task-39",
        "toolUseId": None,
        "kind": "bash",
        "label": "Download CI artifacts",
        "command": "gh run download 171601",
        "how": "moved",
        "state": "done",
        "exitCode": 0,
        "output": str(own(tmp_path) / "tasks" / "task-39.log"),
        "startedAt": 1793255921.0,
        "endedAt": 1793255939.834747,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_exit_255_is_failed_and_older_wording_reads_the_same(tmp_path):
    transcript(
        tmp_path,
        [
            called(
                38,
                "2026-10-29T06:38:27Z",
                command("ssh host uptime", "Check host"),
                command("sleep 30", "Wait for build"),
            ),
            backgrounded(39, "2026-10-29T06:38:42Z", "ssh host uptime"),
            backgrounded(40, "2026-10-29T06:38:42Z", "sleep 30"),
        ],
    )
    finished(tmp_path, 39, "2026-10-29T06:39:09Z", 255)
    finished(tmp_path, 40, "2026-10-29T06:39:12Z", 0, wording="The command")
    assert [(j["label"], j["state"], j["exitCode"]) for j in jobs(tmp_path)] == [
        ("Check host", "failed", 255),
        ("Wait for build", "done", 0),
    ]


def test_a_job_with_no_end_is_running(tmp_path):
    """The daemon makes it `ended` when the session is not alive."""
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("sleep 900")),
            backgrounded(6, "2026-10-29T06:38:42Z", "sleep 900"),
        ],
    )
    [job] = jobs(tmp_path)
    assert (job["label"], job["state"], job["exitCode"], job["endedAt"]) == (
        "sleep 900",
        "running",
        None,
        None,
    )


def test_with_no_tool_summary_the_task_description_is_the_label(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("sleep 900; exit 3")),
            backgrounded(6, "2026-10-29T06:38:42Z", "Sleep, then exit 3"),
        ],
    )
    [job] = jobs(tmp_path)
    assert (job["label"], job["command"]) == ("Sleep, then exit 3", "sleep 900; exit 3")


def test_with_no_summary_and_no_description_the_command_is_the_label(tmp_path):
    step = backgrounded(6, "2026-10-29T06:38:42Z", "x")
    step["content"] = step["content"].replace("Task Description: x\n", "")
    transcript(tmp_path, [called(5, "2026-10-29T06:38:27Z", command("sleep 900")), step])
    assert jobs(tmp_path)[0]["label"] == "sleep 900"


def test_an_end_with_no_exit_code_is_done_with_no_code(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("ls", "List")),
            backgrounded(6, "2026-10-29T06:38:42Z", "ls"),
        ],
    )
    task = f"{CID}/task-6"
    message(
        tmp_path, "m6", task, "2026-10-29T06:39:00Z", f'Task id "{task}" finished with result:\nok'
    )
    [job] = jobs(tmp_path)
    assert (job["state"], job["exitCode"]) == ("done", None)


def test_a_canceled_job_is_stopped(tmp_path):
    """A `manage_task` kill by the agent, or the person, writes "was canceled"."""
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("poll", "Poll build")),
            backgrounded(6, "2026-10-29T06:38:42Z", "poll"),
        ],
    )
    task = f"{CID}/task-6"
    message(
        tmp_path,
        "c6",
        task,
        "2026-10-29T06:40:00Z",
        f'Task id "{task}" was canceled with result:\nTool execution was canceled',
    )
    [job] = jobs(tmp_path)
    assert (job["state"], job["exitCode"], job["endedAt"]) == ("stopped", None, 1793256000.0)


def test_other_notes_and_senders_are_not_an_end(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("ssh host", "Log in")),
            backgrounded(6, "2026-10-29T06:38:42Z", "ssh host"),
        ],
    )
    task = f"{CID}/task-6"
    message(
        tmp_path,
        "i6",
        task,
        "2026-10-29T06:38:50Z",
        "The command output has stabilized for 5s. The output delta since last check is:\n"
        "The command appears to be waiting for input",
    )
    message(
        tmp_path,
        "a1",
        CHILD,
        "2026-10-29T06:38:55Z",
        f'Task id "{task}" finished with result:\nCommand exited with code 0.',
    )
    (own(tmp_path) / "messages" / "read.json").write_text(json.dumps({"i6": True}))
    assert jobs(tmp_path)[0]["state"] == "running"


def test_a_schedule_timer_is_no_job_and_a_repeated_step_is_one(tmp_path):
    start = backgrounded(6, "2026-10-29T06:38:42Z", "jk log 1861 --follow")
    transcript(
        tmp_path,
        [
            called(
                3,
                "2026-10-29T06:38:20Z",
                ("schedule", {"DurationSeconds": "5", "Prompt": "Check status"}),
            ),
            backgrounded(4, "2026-10-29T06:38:21Z", "Timer: 5s, Prompt: Check status"),
            called(
                5, "2026-10-29T06:38:27Z", ("run_command", {"CommandLine": "jk log 1861 --follow"})
            ),
            start,
            start,
        ],
    )
    assert [j["id"] for j in jobs(tmp_path)] == [f"{CID}/task-6"]


def test_a_step_that_quotes_a_task_id_starts_no_job(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", command("cat notes")),
            {**backgrounded(2, "2026-10-29T06:38:42Z", "old"), "step_index": 6, "status": "DONE"},
        ],
    )
    assert jobs(tmp_path) == []


def test_a_subagent_is_no_job(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-10-29T06:38:27Z", ("invoke_subagent", {"Role": "Subagent A"})),
            {
                "step_index": 6,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-10-29T06:38:28Z",
                "content": f"Started subagent {CHILD}",
            },
        ],
    )
    assert jobs(tmp_path) == []


def test_no_transcript_yet_is_not_readable(tmp_path):
    assert jobs(tmp_path) is None
    assert AgyAdapter(home=str(tmp_path)).background_jobs(None, None) is None


def test_a_server_restart_notice_stops_earlier_unfinished_jobs(tmp_path):
    transcript(
        tmp_path,
        [
            called(5, "2026-11-12T05:00:00Z", command("done-before", "Done before")),
            backgrounded(6, "2026-11-12T05:00:01Z", "done-before"),
            called(7, "2026-11-12T05:47:30Z", command("watch", "Watch")),
            backgrounded(8, "2026-11-12T05:47:33Z", "watch"),
            called(9, "2026-11-12T07:10:00Z", command("between", "Between restarts")),
            backgrounded(10, "2026-11-12T07:10:05Z", "between"),
            called(11, "2026-11-18T05:50:00Z", command("after-restart", "After restart")),
            backgrounded(12, "2026-11-18T05:50:05Z", "after-restart"),
        ],
    )
    finished(tmp_path, 6, "2026-11-12T05:00:10Z", 0)
    notice = (
        "[Notice] All your subagents and background tasks have been stopped due to server restart."
        " If you want a subagent to continue working, it needs to be revived."
    )
    message(tmp_path, "r1", "system", "2026-11-12T07:05:56.774665Z", notice)
    message(tmp_path, "r2", "system", "2026-11-18T05:47:04.240325Z", notice)

    found = {j["label"]: j for j in jobs(tmp_path)}
    assert (found["Done before"]["state"], found["Done before"]["exitCode"]) == ("done", 0)
    assert (
        found["Watch"]["state"],
        found["Watch"]["exitCode"],
        found["Watch"]["endedAt"],
    ) == ("stopped", None, 1794467156.774665)
    assert (
        found["Between restarts"]["state"],
        found["Between restarts"]["exitCode"],
        found["Between restarts"]["endedAt"],
    ) == ("stopped", None, 1794980824.240325)
    assert (found["After restart"]["state"], found["After restart"]["endedAt"]) == (
        "running",
        None,
    )
