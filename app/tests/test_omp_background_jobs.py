"""An omp session's background jobs, read from its session file and omp's daemon records (#373).

Measured on omp 17.4.0, 2026-10-30, in 298 session files. A `bash` call with `async: true`
returns at once: its result has `details.async = {state: "running", jobId: "bg_N", type: "bash"}`.
`bg_N` is reused in one file, so a start pairs with the next end of that id. The end is an
`async-result` message (`details.jobs[]`, no status: a failure adds "Command exited with code N"
to the job's text), or a `hub` `wait`/`jobs` result (`status` `completed`/`failed`), or a `hub`
`cancel` (`cancelled`). omp's exit kills a job and writes no end, only `session_exit`.
`hub op:"start"` runs a named process under omp's daemon broker: its result has
`details.daemon`; later `hub` results and a `launch-completion` message carry the same `id`. The
broker keeps each process's newest state in `<runtime>/daemons/<name>/meta.json`.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from hage.extensions.omp import jobs as omp_jobs

AT = "2026-10-29T10:00:00.000Z"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def call(call_id: str, tool: str, at: str = AT, **arguments) -> dict:
    return {
        "type": "message",
        "timestamp": at,
        "message": {
            "role": "assistant",
            "content": [{"type": "toolCall", "id": call_id, "name": tool, "arguments": arguments}],
        },
    }


def result(
    call_id: str, name: str, details: dict, text: str = "", at: str = AT, error: bool = False
) -> dict:
    return {
        "type": "message",
        "timestamp": at,
        "message": {
            "role": "toolResult",
            "toolCallId": call_id,
            "toolName": name,
            "content": [{"type": "text", "text": text}],
            "details": details,
            "isError": error,
        },
    }


def bash(
    call_id: str, job: str, command: str, at: str = AT, asked: bool = True, **arguments
) -> list[dict]:
    if asked:
        arguments["async"] = True
    return [
        call(call_id, "bash", at, command=command, **arguments),
        result(
            call_id,
            "bash",
            {"async": {"state": "running", "jobId": job, "type": "bash"}, "timeoutSeconds": 300},
            f"Backgrounded as job {job}; result will be delivered automatically.",
            at,
        ),
    ]


def delivered(jobs: list[tuple[str, str, int, str]], at: str) -> dict:
    """An `async-result` message: (job id, type, duration ms, text of the job) each."""
    if len(jobs) == 1:
        text = f"Background job {jobs[0][0]} has completed.\n{jobs[0][3]}"
    else:
        text = "".join(f"── Job {j} (label) ──\n\n{body}\n" for j, _, _, body in jobs)
    return {
        "type": "custom_message",
        "customType": "async-result",
        "timestamp": at,
        "content": f"<system-notice>\n{text}</system-notice>",
        "display": True,
        "details": {
            "jobs": [
                {"jobId": j, "type": t, "label": "label", "durationMs": ms} for j, t, ms, _ in jobs
            ]
        },
    }


def write(tmp_path: Path, records: list[dict]) -> str:
    main = tmp_path / "sess.jsonl"
    main.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(main)


def jobs(transcript: str, daemons: Path | None = None) -> list[dict]:
    return omp_jobs.background_jobs(transcript, daemons or Path("/nonexistent"))


def only(transcript: str, daemons: Path | None = None) -> dict:
    found = jobs(transcript, daemons)
    assert len(found) == 1, found
    return found[0]


def test_an_async_bash_call_is_a_job_until_its_result_comes(tmp_path) -> None:
    path = write(tmp_path, bash("c1", "bg_1", "make test", i="Running the tests"))
    job = only(path)
    assert job == {
        "id": "bg_1",
        "toolUseId": "c1",
        "kind": "bash",
        "label": "Running the tests",
        "command": "make test",
        "how": "asked",
        "state": "running",
        "exitCode": None,
        "output": None,
        "startedAt": epoch(AT),
        "endedAt": None,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_an_async_result_without_an_exit_line_is_done_at_start_plus_duration(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "make test"),
            delivered(
                [("bg_1", "bash", 30500, "OK\nWall time: 30.50 seconds")],
                "2026-10-29T10:01:00.000Z",
            ),
        ],
    )
    job = only(path)
    assert (job["state"], job["exitCode"], job["endedAt"]) == ("done", 0, epoch(AT) + 30.5)


def test_one_async_result_ends_several_jobs_each_with_its_own_exit(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "make a"),
            *bash("c2", "bg_2", "make b"),
            *bash("c3", "bg_3", "make c"),
            delivered(
                [
                    (
                        "bg_2",
                        "bash",
                        1000,
                        "[raw output: artifact://7]\n\nCommand exited with code 2",
                    ),
                    ("Probe", "task", 1000, "a subagent's report"),
                    ("bg_1", "bash", 2000, "fine\nWall time: 2.00 seconds"),
                ],
                "2026-10-29T10:01:00.000Z",
            ),
        ],
    )
    assert [(j["id"], j["state"], j["exitCode"]) for j in jobs(path)] == [
        ("bg_1", "done", 0),
        ("bg_2", "failed", 2),
        ("bg_3", "running", None),
    ]


def test_a_timed_out_job_failed(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "sleep 999"),
            delivered([("bg_1", "bash", 300000, "Command timed out after 300 seconds")], AT),
        ],
    )
    job = only(path)
    assert (job["state"], job["exitCode"]) == ("failed", None)


def test_a_hub_wait_result_ends_a_job_and_a_running_one_does_not(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "make a"),
            *bash("c2", "bg_2", "gdu -xsh /"),
            result(
                "h1",
                "hub",
                {
                    "op": "wait",
                    "jobs": [
                        {"id": "bg_1", "type": "bash", "status": "running", "durationMs": 100}
                    ],
                },
            ),
            result(
                "h2",
                "hub",
                {
                    "op": "jobs",
                    "jobs": [
                        {
                            "id": "bg_2",
                            "type": "bash",
                            "status": "failed",
                            "durationMs": 4000,
                            "resultText": "Error: boom\n\nCommand exited with code 1",
                        },
                        {"id": "bg_1", "type": "task", "status": "completed"},
                    ],
                },
            ),
        ],
    )
    assert [(j["id"], j["state"], j["exitCode"]) for j in jobs(path)] == [
        ("bg_1", "running", None),
        ("bg_2", "failed", 1),
    ]


def test_a_cancelled_job_is_stopped(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "tail -f log"),
            result(
                "h1",
                "hub",
                {
                    "op": "cancel",
                    "jobs": [{"id": "bg_1", "type": "bash", "status": "cancelled"}],
                    "cancelled": [{"id": "bg_1", "status": "cancelled"}],
                },
            ),
        ],
    )
    assert only(path)["state"] == "stopped"


def test_omp_exit_with_a_job_running_ends_it(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "sleep 15"),
            {
                "type": "custom",
                "customType": "session_exit",
                "timestamp": "2026-10-29T10:00:05.000Z",
                "data": {"reason": "dispose", "kind": "normal"},
            },
        ],
    )
    job = only(path)
    assert (job["state"], job["endedAt"]) == ("ended", epoch("2026-10-29T10:00:05.000Z"))


def test_a_reused_id_pairs_each_start_with_the_next_end(tmp_path) -> None:
    later = "2026-10-29T11:00:00.000Z"
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "make a"),
            delivered([("bg_1", "bash", 1000, "Command exited with code 1")], AT),
            *bash("c2", "bg_1", "make b", at=later),
        ],
    )
    assert [(j["toolUseId"], j["state"]) for j in jobs(path)] == [
        ("c1", "failed"),
        ("c2", "running"),
    ]


def test_a_command_omp_moved_to_the_background_is_moved(tmp_path) -> None:
    path = write(tmp_path, bash("c1", "bg_1", "make all", asked=False))
    job = only(path)
    assert (job["how"], job["label"]) == ("moved", "make all")


def test_an_async_task_subagent_is_not_a_job(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            call("t1", "task", tasks=[{"name": "Probe"}]),
            result("t1", "task", {"async": {"state": "running", "jobId": "Probe", "type": "task"}}),
            delivered([("Probe", "task", 1000, "report")], AT),
        ],
    )
    assert jobs(path) == []


def test_the_output_is_the_artifact_the_end_cites(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            *bash("c1", "bg_1", "make"),
            delivered([("bg_1", "bash", 10, "[raw output: artifact://27]")], AT),
        ],
    )
    (tmp_path / "sess").mkdir()
    (tmp_path / "sess" / "27.bash-original.log").write_text("all of it")
    assert only(path)["output"] == str(tmp_path / "sess" / "27.bash-original.log")


DAEMON = "586917a0-a194-44f3-b4e2-c98bcfbb7a89"
EXITED_MS = 1793089100000


def snapshot(state: str, daemon_id: str = DAEMON, **more) -> dict:
    return {
        "name": "forward",
        "id": daemon_id,
        "state": state,
        "createdAt": 1793089038551,
        "startedAt": 1793089038551,
        "restartCount": 0,
        "owner": "019f-sess",
        "persist": False,
        "detached": False,
        **more,
    }


def started(state: str = "ready", **more) -> list[dict]:
    return [
        call(
            "s1",
            "hub",
            op="start",
            name="forward",
            application="kubectl",
            args=["port-forward", "svc/q", "19090:9090"],
            i="Forwarding the query",
        ),
        result(
            "s1",
            "hub",
            {"op": "start", "daemon": snapshot(state, pid=91907, **more), "timedOut": False},
            "Started forward: ready pid=91907",
        ),
    ]


def hub(op: str, daemon: dict, at: str = "2026-10-29T10:05:00.000Z") -> dict:
    return result("h1", "hub", {"op": op, "daemon": daemon}, at=at)


def completion(daemon: dict) -> dict:
    return {
        "type": "custom_message",
        "customType": "launch-completion",
        "timestamp": AT,
        "content": "Supervised process forward exited.",
        "details": {"daemons": [daemon]},
    }


def record(root: Path, daemon: dict, scope: str = "3be2058ac24d33bf") -> Path:
    folder = root / scope / "daemons" / daemon["name"]
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"daemon": daemon, "spec": {}}))
    (folder / "output.log").write_text("Forwarding from 127.0.0.1:19090\n")
    return folder


def test_a_hub_start_is_a_process_job(tmp_path) -> None:
    root = tmp_path / "run"
    folder = record(root, snapshot("ready", pid=os.getpid()))
    job = only(write(tmp_path, started()), root)
    assert job == {
        "id": "forward",
        "toolUseId": "s1",
        "kind": "process",
        "label": "forward",
        "command": "kubectl port-forward svc/q 19090:9090",
        "how": "asked",
        "state": "running",
        "exitCode": None,
        "output": str(folder / "output.log"),
        "startedAt": epoch(AT),
        "endedAt": None,
        "outlivesSession": True,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_omps_record_of_a_process_outlives_the_session_file(tmp_path) -> None:
    root = tmp_path / "run"
    record(root, snapshot("failed", exitCode=1, exitedAt=EXITED_MS))
    job = only(write(tmp_path, started()), root)
    assert (job["state"], job["exitCode"], job["endedAt"]) == ("failed", 1, EXITED_MS / 1000)


def test_a_process_whose_pid_is_gone_ended(tmp_path) -> None:
    root = tmp_path / "run"
    record(root, snapshot("ready", pid=2**22 + 12345))
    assert only(write(tmp_path, started()), root)["state"] == "ended"


def test_a_process_the_next_broker_reaped_ended(tmp_path) -> None:
    root = tmp_path / "run"
    record(root, snapshot("exited", exitedAt=EXITED_MS, exitReason="previous broker exited"))
    assert only(write(tmp_path, started()), root)["state"] == "ended"


def test_a_global_scope_record_is_read_too(tmp_path) -> None:
    root = tmp_path / "run"
    record(root, snapshot("exited", exitCode=0, exitedAt=EXITED_MS), scope="global/relay")
    assert only(write(tmp_path, started()), root)["state"] == "done"


def test_with_no_record_a_hub_stop_in_the_session_stops_it(tmp_path) -> None:
    path = write(
        tmp_path, [*started(), hub("stop", snapshot("exited", exitCode=143, exitedAt=EXITED_MS))]
    )
    job = only(path, tmp_path / "run")
    assert (job["state"], job["exitCode"], job["outlivesSession"]) == ("stopped", 143, False)


def test_with_no_record_a_launch_completion_ends_it(tmp_path) -> None:
    path = write(
        tmp_path, [*started(), completion(snapshot("failed", exitCode=255, exitedAt=EXITED_MS))]
    )
    job = only(path, tmp_path / "run")
    assert (job["state"], job["exitCode"]) == ("failed", 255)


def test_with_no_record_a_running_process_says_so(tmp_path) -> None:
    job = only(write(tmp_path, started()), tmp_path / "run")
    assert (job["state"], job["note"], job["outlivesSession"]) == (
        "running",
        "omp's daemon keeps no record of it",
        False,
    )


def test_a_name_that_holds_a_newer_process_means_this_one_ended(tmp_path) -> None:
    root = tmp_path / "run"
    record(root, snapshot("ready", daemon_id="another-start", pid=os.getpid()))
    job = only(write(tmp_path, started()), root)
    assert (job["state"], "note" in job) == ("ended", False)


def test_the_omp_adapter_reads_omps_daemon_records(tmp_path, monkeypatch) -> None:
    from hage.extensions.omp import adapter as omp

    root = tmp_path / "run"
    record(root, snapshot("exited", exitCode=0, exitedAt=EXITED_MS))
    monkeypatch.setattr(omp, "DAEMONS_ROOT", str(root))
    adapter = omp.OmpAdapter()
    assert adapter.background_jobs(None) is None
    assert [j["state"] for j in adapter.background_jobs(write(tmp_path, started()))] == ["done"]


def test_another_sessions_process_in_a_list_is_not_a_job(tmp_path) -> None:
    path = write(
        tmp_path,
        [
            result(
                "h1",
                "hub",
                {"op": "list", "daemons": [snapshot("ready", daemon_id="not-mine", pid=1)]},
            )
        ],
    )
    assert jobs(path, tmp_path / "run") == []
