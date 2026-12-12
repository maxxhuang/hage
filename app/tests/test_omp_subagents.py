"""An omp session's subagents, read from disk (#220, #223).

Records as omp 17.4.0 writes them (measured 2026-10-17, `/tmp/omp-sub-measure`): the `task`
call's result in the main transcript lists each subagent (`details.progress` for a background
call at once, `details.results` for an inline one after its last subagent). A subagent's end is
a `yield` result in its own file `<transcript stem>/<id>.jsonl`, else an `async-result` custom
message in the main transcript. Its `session_exit` comes only when the parent exits.
"""

from __future__ import annotations

import json

import pytest

from hage.extensions.omp.subagents import subagents as omp_subagents

CALL = "call_1|fc_1"


def line(record: dict) -> str:
    return json.dumps(record, separators=(",", ":")) + "\n"


def task_result(details: dict) -> dict:
    return {
        "type": "message",
        "message": {
            "role": "toolResult",
            "toolCallId": CALL,
            "toolName": "task",
            "details": details,
        },
    }


BACKGROUND = task_result(
    {
        "async": {"state": "running", "jobId": "SleepyA", "type": "task"},
        "progress": [
            {"id": "SleepyA", "agent": "task", "status": "pending"},
            {"id": "SleepyB", "agent": "task", "status": "pending"},
        ],
    }
)


def async_result(agent_id: str, status: str) -> dict:
    return {
        "type": "custom_message",
        "customType": "async-result",
        "content": f"<system-notice>\nBackground job {agent_id} has completed.\n"
        f'<task-result id="{agent_id}" agent="task" status="{status}" '
        f'duration="19.2s">\n<output>\n"done"\n</output>\n</task-result>\n'
        "</system-notice>",
    }


def yielded(status: str, at: str = "2026-10-17T09:00:37.295Z") -> dict:
    return {
        "type": "message",
        "timestamp": at,
        "message": {
            "role": "toolResult",
            "toolName": "yield",
            "details": {"data": "done", "status": status},
        },
    }


def header(at: str = "2026-10-17T09:00:30.568Z") -> list[dict]:
    return [
        {"type": "title", "v": 1, "title": ""},
        {"type": "session", "version": 3, "id": "01a1", "timestamp": at, "cwd": "/tmp/x"},
    ]


def started(tool: str, intent: str | None, at: str, args: dict | None = None) -> dict:
    data = {"toolCallId": f"call_{tool}", "toolName": tool, "startedAt": at, "args": args or {}}
    if intent:
        data["intent"] = intent
    return {"type": "custom", "customType": "tool_execution_start", "data": data, "timestamp": at}


def task_call(call: str, *names: str) -> dict:
    return {
        "type": "message",
        "timestamp": "2026-10-17T09:00:30.549Z",
        "message": {
            "role": "assistant",
            "content": [
                {
                    "type": "toolCall",
                    "id": call,
                    "name": "task",
                    "arguments": {
                        "tasks": [{"name": n, "agent": "task", "task": "…"} for n in names]
                    },
                }
            ],
        },
    }


def exited(kind: str) -> dict:
    return {
        "type": "custom",
        "customType": "session_exit",
        "timestamp": "2026-10-17T09:02:10Z",
        "data": {
            "reason": "sigint" if kind == "signal" else "dispose",
            "kind": kind,
            "recordedAt": "2026-10-17T09:02:10.000Z",
        },
    }


def session(tmp_path, records: list[dict], **children: list[dict]) -> str:
    main = tmp_path / "sess.jsonl"
    main.write_text("".join(line(r) for r in records))
    (tmp_path / "sess").mkdir()
    for agent_id, child in children.items():
        (tmp_path / "sess" / f"{agent_id}.jsonl").write_text("".join(line(r) for r in child))
    return str(main)


def test_a_background_task_lists_each_subagent_running(tmp_path):
    empty = {"lastStep": None, "startedAt": None, "endedAt": None, "lastAt": None}
    assert omp_subagents(session(tmp_path, [BACKGROUND])) == [
        {
            "id": "SleepyA",
            "toolUseId": CALL,
            "type": "task",
            "description": "SleepyA",
            "background": True,
            "state": "running",
            **empty,
        },
        {
            "id": "SleepyB",
            "toolUseId": CALL,
            "type": "task",
            "description": "SleepyB",
            "background": True,
            "state": "running",
            **empty,
        },
    ]


def test_an_async_result_ends_its_subagent(tmp_path):
    found = omp_subagents(session(tmp_path, [BACKGROUND, async_result("SleepyB", "failed")]))
    assert [s["state"] for s in found] == ["running", "failed"]


def test_a_yield_in_the_childs_file_ends_it(tmp_path):
    """A `hub wait` can take the result before an `async-result` is written. A yield
    `aborted` is the subagent giving up with an error: failed."""
    transcript = session(
        tmp_path, [BACKGROUND], SleepyA=[yielded("success")], SleepyB=[yielded("aborted")]
    )
    assert [s["state"] for s in omp_subagents(transcript)] == ["done", "failed"]


def test_the_childs_yield_wins_over_the_async_result(tmp_path):
    """omp writes `status="cancelled"` in the task result for a yield `aborted`."""
    transcript = session(
        tmp_path, [BACKGROUND, async_result("SleepyB", "cancelled")], SleepyB=[yielded("aborted")]
    )
    assert omp_subagents(transcript)[1]["state"] == "failed"


def test_a_session_exit_by_signal_is_a_stop_and_else_an_end(tmp_path):
    """omp writes it only when the parent exits, so it is an end with no outcome."""
    transcript = session(
        tmp_path, [BACKGROUND], SleepyA=[exited("signal")], SleepyB=[exited("normal")]
    )
    found = omp_subagents(transcript)
    assert [s["state"] for s in found] == ["stopped", "ended"]
    assert found[0]["endedAt"] == found[1]["endedAt"] is not None


def test_an_inline_task_lists_its_subagents_from_the_call_until_its_result(tmp_path):
    transcript = session(
        tmp_path,
        [task_call(CALL, "Sleeper", "Quick")],
        Sleeper=header(),
        Quick=header() + [yielded("success")],
    )
    found = omp_subagents(transcript)
    assert [(s["id"], s["background"], s["state"]) for s in found] == [
        ("Sleeper", False, "running"),
        ("Quick", False, "done"),
    ]
    assert found[1]["endedAt"] - found[1]["startedAt"] == pytest.approx(6.727)


def test_a_name_in_use_gets_omps_suffix(tmp_path):
    """omp names the second file `Dup-2.jsonl`; the asked name stays `Dup`."""
    first = task_result({"results": [{"id": "Dup", "agent": "task", "exitCode": 0}]})
    transcript = session(tmp_path, [task_call(CALL, "Dup"), first, task_call("call_2", "Dup")])
    assert [s["id"] for s in omp_subagents(transcript)] == ["Dup", "Dup-2"]


def test_the_last_step_is_the_newest_tool_calls_intent_and_not_the_yield(tmp_path):
    child = header() + [
        started(
            "bash",
            "Waiting requested duration",
            "2026-10-17T09:00:34.081Z",
            {"command": "sleep 30"},
        ),
        started("read", None, "2026-10-17T09:00:50.000Z", {"path": "/tmp/x/a.txt"}),
        started("yield", None, "2026-10-17T09:01:05.400Z"),
        yielded("success", "2026-10-17T09:01:05.448Z"),
        exited("normal"),
    ]
    found = omp_subagents(session(tmp_path, [BACKGROUND], SleepyA=child))[0]
    assert found["lastStep"] == "read(/tmp/x/a.txt)"
    assert found["lastAt"] == found["endedAt"]


def test_with_no_tool_call_the_last_step_is_the_newest_text(tmp_path):
    said = {
        "type": "message",
        "timestamp": "2026-10-17T09:00:35Z",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "Looking  at\nit"}]},
    }
    found = omp_subagents(session(tmp_path, [BACKGROUND], SleepyA=header() + [said]))[0]
    assert found["lastStep"] == "Looking at it"


def test_an_inline_task_gives_each_result(tmp_path):
    transcript = session(
        tmp_path,
        [
            task_result(
                {
                    "results": [
                        {"id": "A", "agent": "syncprobe", "exitCode": 0, "aborted": False},
                        {"id": "B", "agent": "syncprobe", "exitCode": 1, "aborted": False},
                        {"id": "C", "agent": "syncprobe", "exitCode": 0, "aborted": True},
                    ]
                }
            )
        ],
    )
    found = omp_subagents(transcript)
    assert [(s["id"], s["background"], s["state"]) for s in found] == [
        ("A", False, "done"),
        ("B", False, "failed"),
        ("C", False, "stopped"),
    ]


def test_no_transcript_has_no_subagents(tmp_path):
    assert omp_subagents(None) == []
    assert omp_subagents(str(tmp_path / "missing.jsonl")) == []


def test_a_subagents_own_subagents_are_listed_under_it(tmp_path):
    """omp 17.4.0 (measured 2026-10-19, #253): the children of `X.jsonl` are in `X/`, so the
    depth-2 file is `sess/Outer/Outer.Inner.jsonl`; only the folder links it to its parent."""
    from hage.extensions.omp.adapter import OmpAdapter

    outer = task_result(
        {
            "async": {"state": "running", "jobId": "Outer.Inner", "type": "task"},
            "progress": [{"id": "Outer.Inner", "agent": "task", "status": "pending"}],
        }
    )
    main = session(
        tmp_path,
        [
            task_result(
                {
                    "async": {"state": "running", "jobId": "Outer", "type": "task"},
                    "progress": [{"id": "Outer", "agent": "task", "status": "pending"}],
                }
            )
        ],
        Outer=[*header(), outer, yielded("success")],
    )
    (tmp_path / "sess" / "Outer").mkdir()
    (tmp_path / "sess" / "Outer" / "Outer.Inner.jsonl").write_text(
        "".join(line(r) for r in [*header(), yielded("success")])
    )
    found = OmpAdapter().subagents(main)
    assert [(s["id"], s["state"], s["parentId"], s["depth"]) for s in found] == [
        ("Outer", "done", None, 1),
        ("Outer.Inner", "done", "Outer", 2),
    ]
