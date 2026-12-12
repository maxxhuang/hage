"""An agy conversation's own schedules, the `schedule` tool's timers and crons (#716).

The call is a `PLANNER_RESPONSE` tool call `schedule`; its result is a `RUNNING` step that names
a background task `<cid>/task-<step>`. A fire is a `SYSTEM_MESSAGE` step from that sender; a
cron that reached its maximum says "completed after reaching its maximum". Shapes measured on
agy 1.5.13, 2026-11-20 (from the research; the fire text is not measured on this machine).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from hage.extensions.agy import schedules as agy_schedules

CID = "conv-1"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def transcript(home: Path, steps: list[dict]) -> str:
    folder = home / "brain" / CID / ".system_generated" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "transcript.jsonl"
    path.write_text("".join(json.dumps(s) + "\n" for s in steps))
    return str(home)


def planner(index: int, calls: list[tuple[str, dict]]) -> dict:
    return {
        "step_index": index,
        "type": "PLANNER_RESPONSE",
        "created_at": "2026-11-20T10:00:00",
        "tool_calls": [{"name": name, "args": args} for name, args in calls],
    }


def started(index: int, at: str, task: int, description: str) -> dict:
    return {
        "step_index": index,
        "type": "GENERIC",
        "status": "RUNNING",
        "created_at": at,
        "content": f"Tool is running as a background task with task id: {CID}/task-{task}\n"
        f"Task Description: {description}",
    }


def system(sender_task: int, at: str, content: str) -> dict:
    return {
        "step_index": 90 + sender_task,
        "type": "SYSTEM_MESSAGE",
        "sender": f"{CID}/task-{sender_task}",
        "created_at": at,
        "content": content,
    }


def live_system(task: int, at: str, content: str) -> dict:
    """agy 1.5.19 (measured 2026-11-30): no top-level sender; the sender is in the content."""
    return {
        "step_index": 90 + task,
        "type": "SYSTEM_MESSAGE",
        "created_at": at,
        "content": "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
        f"<SYSTEM_MESSAGE>\n[Message] timestamp={at}Z sender={CID}/task-{task} "
        f"priority=MESSAGE_PRIORITY_HIGH content={content}\n</SYSTEM_MESSAGE>",
    }


def test_a_live_cron_fire_is_read_from_the_sender_in_its_content(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/1 * * * *", "IsDaemon": "true"})]),
            started(2, "2026-11-30T04:09:57", 2, "Cron: */1 * * * *, Prompt: PING"),
            live_system(2, "2026-11-30T04:10:39", "Reply with the single word PING (iteration 1)"),
            live_system(
                2,
                "2026-11-30T04:10:39",
                "Cron schedule completed after reaching its maximum of 1 iterations.",
            ),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    assert found["fires"] == [{"at": epoch("2026-11-30T04:10:39"), "turnId": "92"}]
    assert found["endState"] == "done"
    assert [t["source"] for t in scan_turns(home)] == ["scheduled"]


def restart_notice(index: int, at: str) -> dict:
    """agy 1.5.23 (measured 2026-12-04): a resumed process writes it at its first prompt."""
    return {
        "step_index": index,
        "type": "SYSTEM_MESSAGE",
        "created_at": at,
        "content": "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
        f"<SYSTEM_MESSAGE>\n[Message] timestamp={at}Z sender=system "
        "priority=MESSAGE_PRIORITY_LOW content=[Notice] All your subagents and background tasks"
        " have been stopped due to server restart. If you want a subagent to continue working,"
        " it needs to be revived by sending it a new message.\n</SYSTEM_MESSAGE>",
    }


def test_a_restart_notice_stops_the_schedules_made_before_it(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/1 * * * *", "IsDaemon": "true"})]),
            started(2, "2026-12-04T05:36:25", 2, "Cron: */1 * * * *, Prompt: PING"),
            restart_notice(5, "2026-12-04T05:37:51"),
            planner(6, [("schedule", {"CronExpression": "*/5 * * * *", "IsDaemon": "true"})]),
            started(7, "2026-12-04T05:38:00", 7, "Cron: */5 * * * *, Prompt: PONG"),
        ],
    )
    old, new = agy_schedules.schedules(home, CID)
    assert (old["endState"], old["endedAt"]) == ("stopped", epoch("2026-12-04T05:37:51"))
    assert old["fires"] == []
    assert new["endState"] is None


def test_a_timer_is_listed_with_its_next_fire_from_its_duration(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"DurationSeconds": 600, "Prompt": "check the build"})]),
            started(2, "2026-11-20T10:00:00", 2, "Timer: 10m, Prompt: check the build"),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    assert found["id"] == f"{CID}/task-2"
    assert found["source"] == "agy-timer"
    assert found["prompt"] == "check the build"
    assert found["createdAt"] == epoch("2026-11-20T10:00:00")
    assert found["nextFireAt"] == epoch("2026-11-20T10:00:00") + 600
    assert found["recurring"] is False and found["endState"] is None


def test_a_cron_that_reached_its_maximum_is_done(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/5 * * * *", "MaxIterations": 1})]),
            started(2, "2026-11-20T10:00:00", 2, "Cron: */5 * * * *, Prompt: standup"),
            system(2, "2026-11-20T10:05:00", "Scheduled fire: standup"),
            system(
                2,
                "2026-11-20T10:05:01",
                "Cron schedule completed after reaching its maximum of 1 iterations.",
            ),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    assert found["source"] == "agy-cron"
    assert found["cron"] == "*/5 * * * *"
    assert found["recurring"] is True
    assert found["fires"] == [{"at": epoch("2026-11-20T10:05:00"), "turnId": "92"}]
    assert found["endState"] == "done"
    assert found["endedAt"] == epoch("2026-11-20T10:05:01")


def test_a_plain_command_is_not_a_schedule(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("run_command", {"CommandLine": "sleep 60", "toolSummary": "wait"})]),
            started(2, "2026-11-20T10:00:00", 2, "sleep 60"),
        ],
    )
    assert agy_schedules.schedules(home, CID) == []


def test_no_transcript_gives_none(tmp_path: Path) -> None:
    assert agy_schedules.schedules(str(tmp_path), CID) is None


def scan_turns(home: str) -> list[dict]:
    from hage.extensions.agy.adapter import AgyAdapter
    from hage.turns import TurnScan

    path = str(Path(home) / "brain" / CID / ".system_generated" / "logs" / "transcript.jsonl")
    scan = TurnScan(steers_by_position=True)
    scan.feed(AgyAdapter(home=home).read_session(path, None).updates)
    return sorted(scan.changed.values(), key=lambda t: t["start_offset"])


def test_a_fire_starts_a_scheduled_turn_linked_to_its_step(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"DurationSeconds": 600, "Prompt": "check the build"})]),
            started(2, "2026-11-20T10:00:00", 2, "Timer: 10m, Prompt: check the build"),
            system(2, "2026-11-20T10:10:00", "check the build"),
            planner(93, []),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    [turn] = scan_turns(home)
    assert turn["source"] == "scheduled"
    assert turn["record_id"] == found["fires"][0]["turnId"] == "92"
    assert turn["end_reason"] == "inferred"


def test_a_background_job_notice_starts_no_turn(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("run_command", {"CommandLine": "sleep 60", "toolSummary": "wait"})]),
            started(2, "2026-11-20T10:00:00", 2, "sleep 60"),
            {
                "step_index": 92,
                "type": "SYSTEM_MESSAGE",
                "sender": f"{CID}/task-2",
                "created_at": "2026-11-20T10:01:00",
                "content": "job done",
            },
            planner(93, []),
        ],
    )
    assert [t["source"] for t in scan_turns(home)] == []


def test_a_cron_end_notice_starts_no_turn(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/5 * * * *", "MaxIterations": 1})]),
            started(2, "2026-11-20T10:00:00", 2, "Cron: */5 * * * *, Prompt: standup"),
            system(2, "2026-11-20T10:05:00", "Scheduled fire: standup"),
            system(
                2,
                "2026-11-20T10:05:01",
                "Cron schedule completed after reaching its maximum of 1 iterations.",
            ),
        ],
    )
    assert [t["source"] for t in scan_turns(home)] == ["scheduled"]


def test_a_fire_links_to_its_scheduled_turn_and_its_state(tmp_path: Path) -> None:
    from hage import agent_schedules
    from hage.turns import public_turns

    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"DurationSeconds": 600, "Prompt": "check the build"})]),
            started(2, "2026-11-20T10:00:00", 2, "Timer: 10m, Prompt: check the build"),
            system(2, "2026-11-20T10:10:00", "check the build"),
            planner(93, []),
        ],
    )
    [turn] = scan_turns(home)
    found = agy_schedules.schedules(home, CID)
    [row] = agent_schedules.view(
        found,
        alive=True,
        now=epoch("2026-11-20T10:11:00"),
        turns=public_turns(CID, [turn]),
    )
    [fire] = row["fires"]
    assert fire["hageTurnId"] == f"{CID}:{turn['start_offset']}"
    assert fire["turnState"] == "unknown"


def killed(index: int, task: int) -> dict:
    """A `manage_task` kill's result step (measured on agy 1.5.23 transcripts, 2026-12-03)."""
    return {
        "step_index": index,
        "type": "GENERIC",
        "status": "DONE",
        "created_at": "2026-12-03T16:45:38",
        "content": "Created At: 2026-12-03T16:45:38Z\nCompleted At: 2026-12-03T16:45:39Z\n"
        f'Task "{CID}/task-{task}" cancelled.',
    }


def kill(task: int) -> tuple[str, dict]:
    return ("manage_task", {"Action": '"kill"', "TaskId": f'"{CID}/task-{task}"'})


def test_a_cron_killed_by_manage_task_is_cancelled_at_the_kill(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/10 * * * *", "IsDaemon": "true"})]),
            started(2, "2026-12-03T15:35:04", 2, "Cron: */10 * * * *, Prompt: check"),
            live_system(2, "2026-12-03T15:45:26", "check"),
            planner(10, [("view_file", {}), kill(2)]),
            killed(12, 2),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    assert (found["endState"], found["endedAt"]) == ("cancelled", epoch("2026-12-03T16:45:38"))
    assert len(found["fires"]) == 1


def test_a_cancelled_line_in_a_command_output_ends_no_schedule(tmp_path: Path) -> None:
    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"DurationSeconds": 600, "Prompt": "check the build"})]),
            started(2, "2026-12-03T15:35:04", 2, "Timer: 10m, Prompt: check the build"),
            planner(10, [("run_command", {"CommandLine": "cat log"})]),
            killed(11, 2),
        ],
    )
    [found] = agy_schedules.schedules(home, CID)
    assert found["endState"] is None


def test_a_cron_cancel_prompt_names_manage_task_kill_with_the_task_id() -> None:
    from hage.extensions.agy.adapter import AgyAdapter

    adapter = AgyAdapter(home="/nonexistent")
    cron = {"id": f"{CID}/task-2", "source": "agy-cron", "isDaemon": True}
    assert adapter.cancel_schedule_prompt(cron) == (
        f'Call the manage_task tool once with Action "kill" and TaskId "{CID}/task-2",'
        " then reply OK."
    )
    assert adapter.cancel_schedule_prompt({"id": f"{CID}/task-3", "source": "agy-timer"}) is None


def test_only_a_daemon_cron_gets_a_cancel_prompt(tmp_path: Path) -> None:
    """A cron without `IsDaemon` true holds its turn until its last run, so its session is
    never idle to take the ask (#768)."""
    from hage.extensions.agy.adapter import AgyAdapter

    home = transcript(
        tmp_path,
        [
            planner(1, [("schedule", {"CronExpression": "*/1 * * * *", "IsDaemon": "true"})]),
            started(2, "2026-12-03T15:35:04", 2, "Cron: */1 * * * *, Prompt: PING"),
            planner(3, [("schedule", {"CronExpression": "*/5 * * * *", "Prompt": '"PONG"'})]),
            started(4, "2026-12-03T15:36:04", 4, "Cron: */5 * * * *, Prompt: PONG"),
            planner(5, [("schedule", {"CronExpression": "*/9 * * * *", "IsDaemon": "false"})]),
            started(6, "2026-12-03T15:37:04", 6, "Cron: */9 * * * *, Prompt: PANG"),
        ],
    )
    adapter = AgyAdapter(home=home)
    asked = {
        row["id"]: adapter.cancel_schedule_prompt(row) is not None
        for row in agy_schedules.schedules(home, CID)
    }
    assert asked == {f"{CID}/task-2": True, f"{CID}/task-4": False, f"{CID}/task-6": False}
