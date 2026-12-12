"""A codex thread's background jobs, read from its rollout (#395).

Rollouts as codex 0.164.0 writes them (measured 2026-10-31, `codex exec` in `/tmp/hage395`,
trimmed to what the reader uses). Code mode: the model's `exec` script calls
`tools.exec_command`; a command past its `yield_time_ms` gives a result with `session_id`
instead of `exit_code`. Its end is an `item_completed` `CommandExecution` with that
`process_id`. One run polled `sleep 4; echo first` (exit 0) and `sleep 5; exit 3` to their
ends; the other sent Ctrl-C to `sleep 300` (exit 1) and left `sleep 400`, which codex killed
at the end of `codex exec` (`exit_code: -1`). A thread with `history_mode: legacy` (one that
an older codex started) gets no `CommandExecution`: there the poll's chunk with `exit_code` is
the only end (measured: the head set to `legacy` by hand, then `codex exec resume`, 0.164.0).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from hage.extensions.codex.adapter import CodexAdapter

HOME = Path(__file__).parent / "fixtures" / "codex" / "jobs"
DAY = HOME / "sessions" / "2026" / "10" / "31"
POLLED = "01a18df9-26d9-7dd3-b981-c9d343dd44af"
LEFT = "01a18df9-f39b-7453-8fb5-baf420d04ada"
LEGACY_HISTORY = "01a19143-415f-7412-9d97-c4441cd5e2f5"


def rollout(thread_id: str) -> str:
    [path] = DAY.glob(f"rollout-*-{thread_id}.jsonl")
    return str(path)


def jobs(path: str | None, thread_id: str | None = None) -> list[dict] | None:
    return CodexAdapter(home=str(HOME)).background_jobs(path, thread_id)


def test_commands_past_their_yield_are_jobs_that_end_with_their_exit_code():
    found = jobs(rollout(POLLED), POLLED)
    assert found == [
        {
            "id": "21868",
            "toolUseId": "call_a3ad4c20a4624beeb9b9ed9d13a0fc2a",
            "kind": "bash",
            "label": "sleep 4; echo first",
            "command": "sleep 4; echo first",
            "how": "moved",
            "state": "done",
            "exitCode": 0,
            "output": None,
            "startedAt": 1793383285.076,
            "endedAt": 1793383288.982,
            "subagentId": None,
            "subagentLabel": None,
        },
        {
            "id": "66363",
            "toolUseId": "call_a3ad4c20a4624beeb9b9ed9d13a0fc2a",
            "kind": "bash",
            "label": "sleep 5; exit 3",
            "command": "sleep 5; exit 3",
            "how": "moved",
            "state": "failed",
            "exitCode": 3,
            "output": None,
            "startedAt": 1793383285.075,
            "endedAt": 1793383289.981,
            "subagentId": None,
            "subagentLabel": None,
        },
    ]


def test_a_command_that_ended_within_its_yield_is_no_job():
    commands = [j["command"] for j in jobs(rollout(POLLED), POLLED)]
    assert not any(c.startswith("pwd") or c.startswith("cat ") for c in commands)


def test_a_job_codex_killed_or_one_ended_by_ctrl_c_is_stopped():
    found = jobs(rollout(LEFT), LEFT)
    assert [(j["id"], j["command"], j["state"], j["exitCode"]) for j in found] == [
        ("57077", "sleep 300", "stopped", None),
        ("10592", "sleep 400", "stopped", None),
    ]


def test_in_a_legacy_history_thread_the_poll_that_saw_the_exit_code_ends_the_job():
    found = jobs(rollout(LEGACY_HISTORY), LEGACY_HISTORY)
    assert [
        (j["id"], j["command"], j["state"], j["exitCode"], j["startedAt"], j["endedAt"])
        for j in found
    ] == [("26807", "sleep 3; exit 5", "failed", 5, 1793438529.832, 1793438533.013)]


def cut(tmp_path: Path, thread_id: str, drop: str) -> str:
    """The rollout as it was before codex wrote the records that hold `drop`."""
    source = Path(rollout(thread_id))
    path = tmp_path / source.name
    path.write_text(
        "".join(line for line in source.read_text().splitlines(keepends=True) if drop not in line)
    )
    return str(path)


def test_a_job_with_no_end_yet_is_running_from_its_call(tmp_path):
    path = cut(tmp_path, LEFT, '"process_id":"10592"')
    found = jobs(path)
    assert [(j["id"], j["label"], j["state"], j["endedAt"]) for j in found] == [
        ("57077", "sleep 300", "stopped", 1793383341.553),
        ("10592", "sleep 400", "running", None),
    ]
    assert found[1]["startedAt"] == 1793383336.27


def legacy(tmp_path: Path, records: list[dict]) -> str:
    """Before code mode (codex 0.13x, measured on rollouts of 2026-06) the model called
    `exec_command` itself and its result was text."""
    path = tmp_path / "rollout-2026-06-04T18-26-28-019e922b.jsonl"
    head = {
        "timestamp": "2026-06-04T10:27:48.966Z",
        "type": "session_meta",
        "payload": {"id": "019e922b", "cwd": "/tmp"},
    }
    path.write_text("".join(json.dumps(r) + "\n" for r in [head, *records]))
    return str(path)


def call(call_id: str, name: str, at: str, **arguments) -> dict:
    return {
        "timestamp": at,
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": name,
            "call_id": call_id,
            "arguments": json.dumps(arguments),
        },
    }


def result(call_id: str, at: str, status: str, output: str = "") -> dict:
    return {
        "timestamp": at,
        "type": "response_item",
        "payload": {
            "type": "function_call_output",
            "call_id": call_id,
            "output": f"Chunk ID: 47c87a\nWall time: 1.0036 seconds\n{status}\n"
            f"Original token count: 21\nOutput:\n{output}",
        },
    }


def test_a_legacy_exec_command_past_its_yield_ends_at_the_poll_that_saw_its_exit(tmp_path):
    path = legacy(
        tmp_path,
        [
            call(
                "c1",
                "exec_command",
                "2026-06-04T10:28:00.000Z",
                cmd="rg --files",
                yield_time_ms=1000,
            ),
            result("c1", "2026-06-04T10:28:01.116Z", "Process running with session ID 48653"),
            call("c2", "exec_command", "2026-06-04T10:28:02.000Z", cmd="ls"),
            result("c2", "2026-06-04T10:28:02.100Z", "Process exited with code 0"),
            call("c3", "write_stdin", "2026-06-04T10:28:05.936Z", session_id=48653, chars=""),
            result("c3", "2026-06-04T10:28:06.000Z", "Process exited with code 2"),
        ],
    )
    assert [
        (
            j["id"],
            j["toolUseId"],
            j["command"],
            j["state"],
            j["exitCode"],
            j["startedAt"],
            j["endedAt"],
        )
        for j in jobs(path)
    ] == [("48653", "c1", "rg --files", "failed", 2, 1780568880.0, 1780568886.0)]


def test_a_legacy_job_still_polled_is_running(tmp_path):
    path = legacy(
        tmp_path,
        [
            call("c1", "exec_command", "2026-06-04T10:28:00.000Z", cmd="make", yield_time_ms=1000),
            result("c1", "2026-06-04T10:28:01.116Z", "Process running with session ID 48653"),
            call("c3", "write_stdin", "2026-06-04T10:28:05.936Z", session_id=48653, chars=""),
            result("c3", "2026-06-04T10:28:06.000Z", "Process running with session ID 48653"),
        ],
    )
    assert [(j["id"], j["state"]) for j in jobs(path)] == [("48653", "running")]


def test_the_status_lines_count_only_in_the_header_not_in_the_command_output(tmp_path):
    path = legacy(
        tmp_path,
        [
            call("c1", "exec_command", "2026-06-04T10:28:00.000Z", cmd="cat codex.log"),
            result(
                "c1",
                "2026-06-04T10:28:00.100Z",
                "Process exited with code 0",
                "Process running with session ID 777\n",
            ),
            call("c2", "exec_command", "2026-06-04T10:28:01.000Z", cmd="make", yield_time_ms=1000),
            result("c2", "2026-06-04T10:28:02.000Z", "Process running with session ID 48653"),
            call("c3", "write_stdin", "2026-06-04T10:28:05.000Z", session_id=48653, chars=""),
            result(
                "c3",
                "2026-06-04T10:28:06.000Z",
                "Process running with session ID 48653",
                "Process exited with code 0\n",
            ),
        ],
    )
    assert [(j["id"], j["command"], j["state"]) for j in jobs(path)] == [
        ("48653", "make", "running")
    ]


def test_a_legacy_job_ended_after_ctrl_c_is_stopped(tmp_path):
    path = legacy(
        tmp_path,
        [
            call("c1", "exec_command", "2026-06-04T10:28:00.000Z", cmd="npm run dev", tty=True),
            result("c1", "2026-06-04T10:28:01.000Z", "Process running with session ID 48653"),
            call("c2", "write_stdin", "2026-06-04T10:28:05.000Z", session_id=48653, chars="\u0003"),
            result("c2", "2026-06-04T10:28:05.200Z", "Process exited with code 130"),
        ],
    )
    assert [(j["id"], j["state"], j["exitCode"], j["endedAt"]) for j in jobs(path)] == [
        ("48653", "stopped", None, 1780568885.2)
    ]


def script(call_id: str, code: str, at: str, *values: dict) -> list[dict]:
    return [
        {
            "timestamp": at,
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "status": "completed",
                "call_id": call_id,
                "name": "exec",
                "input": code,
            },
        },
        {
            "timestamp": at,
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": call_id,
                "output": [
                    {
                        "type": "input_text",
                        "text": "Script completed\nWall time 1.6 seconds\nOutput:\n",
                    },
                    *({"type": "input_text", "text": json.dumps(v)} for v in values),
                ],
            },
        },
    ]


def test_a_script_whose_results_do_not_match_its_calls_gives_a_job_with_no_command(tmp_path):
    """A loop over commands: one call in the text, two results; which is which is unknown
    until codex writes the job's `CommandExecution`."""
    path = legacy(
        tmp_path,
        script(
            "s1",
            'for (const c of ["sleep 9", "sleep 8"]) text(await tools.exec_command({cmd:c}));',
            "2026-10-30T18:01:24.414Z",
            {"chunk_id": "a", "session_id": 111, "output": ""},
            {"chunk_id": "b", "session_id": 222, "output": ""},
        ),
    )
    assert [(j["id"], j["command"], j["label"], j["state"]) for j in jobs(path)] == [
        ("111", None, "background terminal 111", "running"),
        ("222", None, "background terminal 222", "running"),
    ]


def test_a_poll_that_names_a_running_job_again_adds_no_job(tmp_path):
    path = legacy(
        tmp_path,
        [
            *script(
                "s1",
                'text(await tools.exec_command({cmd:"sleep 9",yield_time_ms:1000}));',
                "2026-10-30T18:01:24.414Z",
                {"chunk_id": "a", "session_id": 111},
            ),
            *script(
                "s2",
                'text(await tools.write_stdin({session_id:111,chars:""}));',
                "2026-10-30T18:01:26.000Z",
                {"chunk_id": "b", "session_id": 111},
            ),
        ],
    )
    assert [(j["id"], j["command"], j["toolUseId"]) for j in jobs(path)] == [
        ("111", "sleep 9", "s1")
    ]


def test_a_script_poll_whose_chunk_has_the_exit_code_ends_its_session(tmp_path):
    path = legacy(
        tmp_path,
        [
            *script(
                "s1",
                'text(await tools.exec_command({cmd:"sleep 9",yield_time_ms:1000}));',
                "2026-10-30T18:01:24.414Z",
                {"chunk_id": "a", "session_id": 111},
            ),
            *script(
                "s2",
                'text(await tools.write_stdin({session_id:111,chars:""}));\n'
                'text(await tools.exec_command({cmd:"ls"}));',
                "2026-10-30T18:01:34.000Z",
                {"chunk_id": "b", "exit_code": 0},
                {"chunk_id": "c", "exit_code": 0},
            ),
        ],
    )
    assert [(j["id"], j["state"], j["exitCode"], j["endedAt"]) for j in jobs(path)] == [
        ("111", "done", 0, 1793383294.0)
    ]


def test_a_script_that_sends_ctrl_c_stops_the_job_it_ends(tmp_path):
    path = legacy(
        tmp_path,
        [
            *script(
                "s1",
                'text(await tools.exec_command({cmd:"sleep 300",tty:true}));',
                "2026-10-30T18:01:24.414Z",
                {"chunk_id": "a", "session_id": 111},
            ),
            *script(
                "s2",
                'text(await tools.write_stdin({session_id:111,chars:"\\u0003"}));',
                "2026-10-30T18:01:34.000Z",
                {"chunk_id": "b", "exit_code": 1, "output": "^C"},
            ),
        ],
    )
    assert [(j["id"], j["state"], j["exitCode"]) for j in jobs(path)] == [("111", "stopped", None)]


def test_no_rollout_yet_gives_none_and_the_rollout_is_found_by_thread_id(tmp_path):
    assert jobs(None) is None
    home = tmp_path / "home"
    shutil.copytree(HOME, home)
    found = CodexAdapter(home=str(home)).background_jobs(None, POLLED)
    assert [j["id"] for j in found] == ["21868", "66363"]


def executed(process_id: str, command: str, code: int, started: int, ended: int) -> dict:
    return {
        "timestamp": "2026-10-30T18:01:40.000Z",
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {
                "type": "CommandExecution",
                "process_id": process_id,
                "command": ["/bin/zsh", "-lc", command],
                "status": "completed",
                "exit_code": code,
            },
            "started_at_ms": started,
            "completed_at_ms": ended,
        },
    }


def test_a_job_that_ends_before_its_script_returns_is_done(tmp_path):
    """A script that starts commands in parallel returns when the last one yields. A job that
    ends before that gets its `CommandExecution` before the script's result that starts it.
    Measured in a live rollout, codex 0.164.0, 2026-11-12."""
    call, output = script(
        "s1",
        "const rs=await Promise.allSettled([\n"
        'tools.exec_command({cmd:"sleep 3",yield_time_ms:1000}),\n'
        'tools.exec_command({cmd:"sleep 20",yield_time_ms:1000})\n'
        "]);for(const r of rs)text(JSON.stringify(r.value));",
        "2026-10-30T18:01:24.414Z",
        {"chunk_id": "a", "session_id": 111},
        {"chunk_id": "b", "session_id": 222},
    )
    poll, polled = script(
        "s2",
        "const rs=await Promise.allSettled([222].map(session_id=>"
        'tools.write_stdin({session_id,chars:""})));',
        "2026-10-30T18:01:50.000Z",
        {"chunk_id": "c", "exit_code": 0},
    )
    path = legacy(
        tmp_path,
        [
            call,
            executed("111", "sleep 3", 0, 1793383285000, 1793383288000),
            output,
            poll,
            executed("222", "sleep 20", 0, 1793383285000, 1793383305000),
            polled,
        ],
    )
    assert [
        (j["id"], j["command"], j["state"], j["exitCode"], j["endedAt"]) for j in jobs(path)
    ] == [
        ("111", "sleep 3", "done", 0, 1793383288.0),
        ("222", "sleep 20", "done", 0, 1793383305.0),
    ]


def test_an_earlier_end_of_the_same_process_id_does_not_end_a_new_job(tmp_path):
    """Codex can give a new job the process id of an older command."""
    first_call, first_output = script(
        "s1",
        'text(await tools.exec_command({cmd:"ls"}));',
        "2026-10-30T18:01:24.414Z",
        {"chunk_id": "a", "exit_code": 0},
    )
    call, output = script(
        "s2",
        'text(await tools.exec_command({cmd:"sleep 300",yield_time_ms:1000}));',
        "2026-10-30T18:02:00.000Z",
        {"chunk_id": "b", "session_id": 111},
    )
    path = legacy(
        tmp_path,
        [
            first_call,
            executed("111", "ls", 0, 1793383284500, 1793383284600),
            first_output,
            call,
            output,
        ],
    )
    assert [(j["id"], j["command"], j["state"]) for j in jobs(path)] == [
        ("111", "sleep 300", "running")
    ]


def test_json_command_output_with_a_session_id_is_not_a_background_job(tmp_path):
    path = legacy(
        tmp_path,
        script(
            "s1",
            'const r = await tools.exec_command({cmd:"example"}); text(r.output);',
            "2026-10-30T18:01:24.414Z",
            {"session_id": "01234567-89ab-cdef-0123-456789abcdef", "result": "error"},
        ),
    )
    assert jobs(path) == []
