"""The render of an agent's own schedules (#716): state and next fire, computed at each read.

The readers give facts (source, cron, the agent's next fire, fires, end). The state follows the
session's liveness and the clock; a session cron comes back on resume, a wakeup or an agy timer
does not. The next fire is the agent's value while it is ahead, else the cron's next time.
"""

from __future__ import annotations

from datetime import datetime

from hage.agent_schedules import view

DAY = 86400.0


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def found(**more) -> dict:
    return {
        "id": "t1",
        "source": "session-cron",
        "cron": "0 9 * * *",
        "prompt": "triage",
        "recurring": True,
        "createdAt": epoch("2026-11-18T08:00:00"),
        "nextFireAt": None,
        "endState": None,
        "endedAt": None,
        "fires": [],
        **more,
    }


NOW = epoch("2026-11-20T08:00:00")


def test_a_live_session_cron_is_active_with_the_agents_next_fire() -> None:
    [row] = view([found(nextFireAt=epoch("2026-11-20T08:30:00"))], alive=True, now=NOW)
    assert row["state"] == "active"
    assert row["nextFireAt"] == epoch("2026-11-20T08:30:00")
    assert row["nextFireApprox"] is False


def test_a_session_cron_of_a_session_that_is_gone_is_asleep_and_says_it_returns() -> None:
    [row] = view([found(nextFireAt=epoch("2026-11-20T08:30:00"))], alive=False, now=NOW)
    assert row["state"] == "asleep"
    assert "resume" in row["resumeNote"]


def test_a_stale_agent_next_fire_falls_back_to_the_cron() -> None:
    [row] = view([found(nextFireAt=epoch("2026-11-19T09:00:00"))], alive=True, now=NOW)
    assert row["nextFireAt"] == epoch("2026-11-20T09:00:00")
    assert row["nextFireApprox"] is True


def test_a_recurring_session_cron_expires_after_seven_days() -> None:
    old = found(createdAt=NOW - 8 * DAY)
    [row] = view([old], alive=True, now=NOW)
    assert row["state"] == "ended"
    assert row["nextFireAt"] is None


def test_a_cancelled_cron_is_ended_whatever_the_session_does() -> None:
    [row] = view([found(endState="cancelled", endedAt=NOW - 60)], alive=True, now=NOW)
    assert row["state"] == "ended"
    assert row["nextFireAt"] is None


def test_a_wakeup_of_a_session_that_is_gone_is_ended_not_asleep() -> None:
    wake = found(
        source="wakeup",
        cron=None,
        recurring=False,
        nextFireAt=epoch("2026-11-20T08:30:00"),
    )
    [row] = view([wake], alive=False, now=NOW)
    assert row["state"] == "ended"


def test_an_agy_timer_of_a_session_that_is_gone_is_ended() -> None:
    timer = found(
        source="agy-timer",
        cron=None,
        recurring=False,
        nextFireAt=epoch("2026-11-20T08:30:00"),
    )
    [row] = view([timer], alive=False, now=NOW)
    assert row["state"] == "ended"


def test_an_agy_cron_made_before_the_agents_process_started_is_ended() -> None:
    """#798: a resume starts a new agy process, and agy's crons do not come back."""
    cron = found(source="agy-cron", cron="*/1 * * * *", createdAt=NOW - 60)
    [row] = view([cron], alive=True, now=NOW, process_started=NOW - 10)
    assert row["state"] == "ended"
    assert row["nextFireAt"] is None


def test_an_agy_cron_made_by_the_running_process_is_active() -> None:
    cron = found(source="agy-cron", cron="*/1 * * * *", createdAt=epoch("2026-11-20T07:59:30"))
    [row] = view([cron], alive=True, now=NOW, process_started=epoch("2026-11-20T07:59:30.6"))
    assert row["state"] == "active"


def test_a_claude_wakeup_made_before_the_agents_process_started_is_ended() -> None:
    """#873: a resume starts a new claude process, and a wakeup does not come back."""
    wakeup = found(source="wakeup", cron=None, recurring=False, createdAt=NOW - 60)
    [row] = view([wakeup], alive=True, now=NOW, process_started=NOW - 10)
    assert (row["state"], row["nextFireAt"]) == ("ended", None)


def test_a_session_cron_made_before_the_process_started_comes_back_and_is_active() -> None:
    [row] = view([found()], alive=True, now=NOW, process_started=NOW - 10)
    assert row["state"] == "active"


def test_a_durable_cron_of_a_session_that_is_gone_is_asleep_and_fires_in_its_folder() -> None:
    [row] = view([found(source="durable-cron")], alive=False, now=NOW)
    assert row["state"] == "asleep"
    assert "folder" in row["resumeNote"]


def test_an_unknown_cron_text_gives_no_next_fire() -> None:
    [row] = view([found(cron="not a cron", nextFireAt=None)], alive=True, now=NOW)
    assert row["nextFireAt"] is None


def test_a_fire_links_to_the_stored_turn_that_its_record_started() -> None:
    turns = [
        {"id": "s:100", "recordId": "u-1", "state": "completed"},
        {"id": "s:900", "recordId": "u-2", "state": "running"},
    ]
    fire = {"at": epoch("2026-11-20T08:00:00"), "turnId": "u-2"}
    [row] = view([found(fires=[fire])], alive=True, now=NOW, turns=turns)
    assert row["fires"][0]["hageTurnId"] == "s:900"
    assert row["fires"][0]["turnState"] == "running"


def test_a_fire_with_no_stored_turn_links_to_none() -> None:
    fire = {"at": epoch("2026-11-20T08:00:00"), "turnId": "gone"}
    [row] = view([found(fires=[fire])], alive=True, now=NOW, turns=[])
    assert row["fires"][0]["hageTurnId"] is None
    assert row["fires"][0]["turnState"] is None
