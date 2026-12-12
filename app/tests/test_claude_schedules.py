"""A claude session's own schedules, read from its transcript and its folder's durable file (#716).

A session cron is a `CronCreate` tool_use whose result's `toolUseResult` carries the task id; a
wakeup is a `ScheduleWakeup`; a durable cron is in `<cwd>/.claude/scheduled_tasks.json`. A fire
is a user record with `turnOrigin: "scheduled"` and `scheduledTaskId`. Text that only looks like
a cron (a prompt, a tool result's text) is not one. Shapes measured on claude 2.1.311, 2026-11-20.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from hage.extensions.claude import schedules as claude_schedules


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def ms(stamp: str) -> int:
    return int(epoch(stamp) * 1000)


def write(path: Path, records: list[dict]) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def assistant_call(call: str, name: str, at: str, tool_input: dict) -> dict:
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": call, "name": name, "input": tool_input}],
        },
    }


def tool_result(call: str, at: str, result: dict | None, error: bool = False) -> dict:
    record = {
        "type": "user",
        "timestamp": at,
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": call, "content": "ok", "is_error": error}
            ],
        },
    }
    if result is not None:
        record["toolUseResult"] = result
    return record


def cron_create(call: str, at: str, cron: str, prompt: str, *, recurring=True, next_at=None):
    result = {"id": f"id-{call}", "humanSchedule": cron, "recurring": recurring, "durable": False}
    if next_at:
        result["nextFireAt"] = ms(next_at)
    return [
        assistant_call(
            call,
            "CronCreate",
            at,
            {"cron": cron, "prompt": prompt, "recurring": recurring, "durable": False},
        ),
        tool_result(call, at, result),
    ]


def fire(task: str, at: str, fire_id: str) -> dict:
    return {
        "type": "user",
        "uuid": f"u-{fire_id}",
        "timestamp": at,
        "turnOrigin": "scheduled",
        "scheduledTaskId": task,
        "scheduledFireId": fire_id,
        "message": {"role": "user", "content": "check build"},
    }


def fire_by_prompt(at: str, uuid: str, prompt: str) -> dict:
    """A fire of claude under claude-agent-acp: no task id, the prompt as its content (2.1.293)."""
    return {
        "type": "user",
        "uuid": uuid,
        "timestamp": at,
        "turnOrigin": "scheduled",
        "promptSource": "system",
        "isMeta": True,
        "message": {"role": "user", "content": prompt},
    }


def read(path: str, cwd: str | None = None, session: str = "a1") -> list[dict]:
    return claude_schedules.schedules(path, session, cwd) or []


def test_a_session_cron_is_listed_with_its_agent_next_fire(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create(
            "c1", "2026-11-20T10:00:00", "*/5 * * * *", "check build", next_at="2026-11-20T10:05:00"
        ),
    )
    [found] = read(path)
    assert found["id"] == "id-c1"
    assert found["source"] == "session-cron"
    assert found["cron"] == "*/5 * * * *"
    assert found["prompt"] == "check build"
    assert found["recurring"] is True
    assert found["createdAt"] == epoch("2026-11-20T10:00:00")
    assert found["nextFireAt"] == epoch("2026-11-20T10:05:00")
    assert found["endState"] is None and found["fires"] == []


def test_a_cron_that_is_only_text_is_not_a_cron(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2026-11-20T10:00:00",
                "message": {"role": "user", "content": "CronCreate cron 0 9 * * *"},
            },
            tool_result(
                "x9",
                "2026-11-20T10:01:00",
                None,
            ),
        ],
    )
    assert read(path) == []


def test_a_failed_cron_create_is_not_listed(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        [
            assistant_call(
                "c1", "CronCreate", "2026-11-20T10:00:00", {"cron": "*/5 * * * *", "prompt": "x"}
            ),
            tool_result("c1", "2026-11-20T10:00:01", None, error=True),
        ],
    )
    assert read(path) == []


def test_cron_delete_ends_the_cron_as_cancelled(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create("c1", "2026-11-20T10:00:00", "*/5 * * * *", "check build")
        + [
            assistant_call("d1", "CronDelete", "2026-11-20T10:30:00", {"id": "id-c1"}),
            tool_result("d1", "2026-11-20T10:30:01", {"id": "id-c1"}),
        ],
    )
    [found] = read(path)
    assert found["endState"] == "cancelled"
    assert found["endedAt"] == epoch("2026-11-20T10:30:01")


def test_a_fires_are_the_scheduled_user_records_of_each_cron(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create("c1", "2026-11-20T10:00:00", "*/5 * * * *", "check build")
        + [
            fire("id-c1", "2026-11-20T10:05:00", "f1"),
            fire("id-c1", "2026-11-20T10:10:00", "f2"),
            fire("id-c1", "2026-11-20T10:10:00", "f2"),
        ],
    )
    [found] = read(path)
    assert found["fires"] == [
        {"at": epoch("2026-11-20T10:05:00"), "turnId": "u-f1"},
        {"at": epoch("2026-11-20T10:10:00"), "turnId": "u-f2"},
    ]


def test_a_fire_that_names_no_task_is_the_open_schedule_with_its_prompt(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create("c1", "2026-11-20T10:00:00", "*/5 * * * *", "check build")
        + cron_create("c2", "2026-11-20T10:00:01", "*/7 * * * *", "check disk")
        + [fire_by_prompt("2026-11-20T10:05:00", "u-f1", "check build")],
    )
    found = {s["id"]: s for s in read(path)}
    assert [f["turnId"] for f in found["id-c1"]["fires"]] == ["u-f1"]
    assert found["id-c2"]["fires"] == []


def test_a_fire_that_names_no_task_with_two_open_schedules_of_its_prompt_is_none(
    tmp_path: Path,
) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create("c1", "2026-11-20T10:00:00", "*/5 * * * *", "check build")
        + cron_create("c2", "2026-11-20T10:00:01", "*/7 * * * *", "check build")
        + [fire_by_prompt("2026-11-20T10:05:00", "u-f1", "check build")],
    )
    assert all(s["fires"] == [] for s in read(path))


def test_a_one_shot_cron_is_done_after_it_fires(tmp_path: Path) -> None:
    path = write(
        tmp_path / "t.jsonl",
        cron_create("c1", "2026-11-20T10:00:00", "30 10 20 11 *", "remind", recurring=False)
        + [fire("id-c1", "2026-11-20T10:30:00", "f1")],
    )
    [found] = read(path)
    assert found["endState"] == "done"


def test_the_newest_wakeup_is_the_active_one_and_stop_cancels_it(tmp_path: Path) -> None:
    def wake(call: str, at: str, when: str) -> list[dict]:
        result = {"scheduledFor": ms(when), "clampedDelaySeconds": 60, "wasClamped": False}
        return [
            assistant_call(call, "ScheduleWakeup", at, {"delaySeconds": 60, "prompt": "next"}),
            tool_result(call, at, result),
        ]

    path = write(
        tmp_path / "t.jsonl",
        wake("w1", "2026-11-20T10:00:00", "2026-11-20T10:01:00")
        + wake("w2", "2026-11-20T10:01:00", "2026-11-20T10:02:00"),
    )
    old, new = read(path)
    assert old["endState"] == "done"
    assert new["source"] == "wakeup"
    assert new["nextFireAt"] == epoch("2026-11-20T10:02:00")
    assert new["recurring"] is False

    stopped = write(
        tmp_path / "s.jsonl",
        wake("w1", "2026-11-20T10:00:00", "2026-11-20T10:01:00")
        + [
            assistant_call("w2", "ScheduleWakeup", "2026-11-20T10:00:30", {"stop": True}),
            tool_result("w2", "2026-11-20T10:00:31", {"stopped": True, "cancelledWakeups": 1}),
        ],
    )
    [only] = read(stopped)
    assert only["endState"] == "cancelled"


def durable_file(cwd: Path, holder: str | None) -> None:
    (cwd / ".claude").mkdir(parents=True, exist_ok=True)
    (cwd / ".claude" / "scheduled_tasks.json").write_text(
        json.dumps(
            {
                "tasks": [
                    {
                        "id": "1a2b3c4d",
                        "cron": "0 9 * * 1-5",
                        "prompt": "triage",
                        "createdAt": ms("2026-11-18T09:00:00"),
                        "lastFiredAt": ms("2026-11-19T09:00:00"),
                        "recurring": True,
                        "createdBySessionId": "a1",
                    },
                    {
                        "id": "9z8y7x6w",
                        "cron": "0 8 * * *",
                        "prompt": "someone else",
                        "createdAt": ms("2026-11-18T09:00:00"),
                        "recurring": True,
                        "createdBySessionId": "other",
                    },
                ]
            }
        )
    )
    if holder is not None:
        (cwd / ".claude" / "scheduled_tasks.lock").write_text(
            json.dumps({"sessionId": holder, "pid": 1, "procStart": "x", "acquiredAt": 1})
        )


def test_a_durable_cron_is_fired_by_the_session_that_holds_the_folder_lock(tmp_path: Path) -> None:
    cwd = tmp_path / "project"
    durable_file(cwd, holder="a1")
    transcript = write(tmp_path / "t.jsonl", [])
    assert sorted(t["id"] for t in read(transcript, cwd=str(cwd), session="a1")) == [
        "1a2b3c4d",
        "9z8y7x6w",
    ]
    assert read(transcript, cwd=str(cwd), session="other") == []


def test_with_no_lock_a_durable_cron_belongs_to_the_session_that_made_it(tmp_path: Path) -> None:
    cwd = tmp_path / "project"
    durable_file(cwd, holder=None)
    transcript = write(tmp_path / "t.jsonl", [])
    [found] = read(transcript, cwd=str(cwd), session="a1")
    assert found["id"] == "1a2b3c4d"
    assert found["source"] == "durable-cron"
    assert found["cron"] == "0 9 * * 1-5"
    assert found["fires"] == [{"at": epoch("2026-11-19T09:00:00"), "turnId": None}]


def test_the_durable_file_is_checked_at_most_every_thirty_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = tmp_path / "project"
    (cwd / ".claude").mkdir(parents=True)
    file = cwd / ".claude" / "scheduled_tasks.json"
    task = {"id": "t1", "cron": "* * * * *", "prompt": "p", "createdBySessionId": "a1"}
    file.write_text(json.dumps({"tasks": [task]}))
    transcript = write(tmp_path / "t.jsonl", [])
    now = [1000.0]
    monkeypatch.setattr(claude_schedules, "_clock", lambda: now[0])

    assert len(read(transcript, cwd=str(cwd))) == 1
    file.write_text(json.dumps({"tasks": [task, {**task, "id": "t2"}]}))
    now[0] += 29.0
    assert len(read(transcript, cwd=str(cwd))) == 1
    now[0] += 2.0
    assert len(read(transcript, cwd=str(cwd))) == 2


def test_the_transcript_is_read_again_only_from_where_it_grew(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    write(path, cron_create("c1", "2026-11-20T10:00:00", "*/5 * * * *", "one"))
    assert len(read(str(path))) == 1
    with path.open("a") as f:
        for record in cron_create("c2", "2026-11-20T10:01:00", "*/7 * * * *", "two"):
            f.write(json.dumps(record) + "\n")
    assert [s["prompt"] for s in read(str(path))] == ["one", "two"]


def test_no_transcript_gives_none() -> None:
    assert claude_schedules.schedules(None, None, "/tmp") is None


def test_only_a_session_cron_is_offered_a_cancel_by_cron_delete() -> None:
    from hage.extensions.claude.adapter import ClaudeAdapter

    adapter = ClaudeAdapter()
    cron = {"id": "c1", "source": "session-cron"}
    assert adapter.cancel_schedule_prompt(cron) == (
        'Call the CronDelete tool once with id "c1", then reply OK.'
    )
    assert adapter.cancel_schedule_prompt({"id": "d1", "source": "durable-cron"}) is None
    assert adapter.cancel_schedule_prompt({"id": "w1", "source": "wakeup"}) is None


async def test_each_claude_process_of_a_session_says_when_it_started() -> None:
    """#873: a wakeup lives in claude's process, so the view needs the current one's start."""
    from hage.extensions.claude.adapter import ClaudeAdapter

    fake = Path(__file__).with_name("fake_claude_acp.py")
    adapter = ClaudeAdapter(command=sys.executable, args=(str(fake),))
    before = time.time()
    created = await adapter.create_session(
        cwd=str(fake.parent), mode="auto", on_update=lambda e: None
    )
    try:
        first = created.process_started_at
        assert before <= first <= time.time()
    finally:
        await created.stop()
    resumed = await adapter.resume_session(
        agent_session_id=created.agent_session_id,
        cwd=str(fake.parent),
        mode="auto",
        config=None,
        on_update=lambda e: None,
    )
    try:
        assert resumed.process_started_at > first
    finally:
        await resumed.stop()
