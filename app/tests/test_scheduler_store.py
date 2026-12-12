"""The scheduler's store (#711): schedules, runs and the Schedules switch in `hage.state`."""

from __future__ import annotations

from datetime import datetime

import pytest
from conftest import running_daemon
from pydantic import ValidationError

from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler.model import Schedule, default_grace
from hage.extensions.scheduler.store import KEEP_RUNS, NameTaken, Store
from hage.schedule_time import local_zone, parse_cron, wall_time

ID = "scheduler"
NOW = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def state(tmp_path):
    store = StateStore(tmp_path / "hage.db")
    yield _StateView(store, ID)
    store.close()


@pytest.fixture
def removed():
    return []


@pytest.fixture
def store(state, clock, removed):
    return Store(state, clock=clock, remove_output=removed.append)


def every_hour(**over):
    return {
        "when": {"kind": "interval", "every": 3600, "zone": "Europe/Berlin"},
        "action": {"kind": "prompt", "sessionId": "sess-1a2b3c4d", "text": "Fix the failing test"},
        "owner": {"kind": "global"},
        **over,
    }


def test_a_schedule_added_is_read_back_with_its_defaults(store):
    s = store.add(every_hour(name="nightly"))
    got = store.get(s["id"])
    assert got == s
    assert (got["name"], got["paused"], got["done"], got["missed"], got["timeout"]) == (
        "nightly",
        None,
        None,
        {"policy": "catchUp", "grace": None},
        None,
    )
    assert (got["createdAt"], got["anchor"], got["madeBy"]["kind"]) == (NOW, NOW, "human")
    assert (got["lastFireTime"], got["runCount"], got["failedInRow"]) == (None, 0, 0)
    assert [x["id"] for x in store.list()] == [s["id"]]


async def test_schedules_runs_and_the_switch_survive_a_daemon_restart(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        (row,) = [r for r in daemon.extensions.current.rows if r.id == ID]
        assert row.status == "loaded"
        before = Store(_StateView(daemon.extensions.state_store(), ID))
        s = before.add(every_hour(name="nightly"))
        before.pause(s["id"], "owner gone", by={"kind": "hage"})
        run = before.record(s["id"], "clock", "running", fireTime=NOW, startedAt=NOW)
        before.switch(False)
    async with running_daemon(paths, adapter) as daemon:
        after = Store(_StateView(daemon.extensions.state_store(), ID))
        got = after.get(s["id"])
        runs = after.runs(s["id"])
        on = after.schedules_on()
    assert (got["name"], got["paused"]["reason"], got["paused"]["by"]) == (
        "nightly",
        "owner gone",
        {"kind": "hage", "id": None},
    )
    assert [r["id"] for r in runs] == [run["id"]]
    assert on is False


def test_a_message_schedule_has_no_timeout(store):
    fields = every_hour(action={"kind": "message", "to": "s-x", "text": "hi"}, timeout=600)
    with pytest.raises(ValueError, match="no timeout"):
        store.add(fields)


def test_the_switch_is_on_until_turned_off(store):
    assert store.schedules_on() is True
    store.switch(False)
    assert store.schedules_on() is False
    store.switch(True)
    assert store.schedules_on() is True


# -- when -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "when, says",
    [
        ({"kind": "interval", "every": 59, "zone": "UTC"}, "greater than or equal to 60"),
        ({"kind": "interval", "every": 60, "zone": "Mars/Base"}, "unknown timezone"),
        ({"kind": "cron", "cron": "0 9 * *", "zone": "UTC"}, "5 fields"),
        ({"kind": "cron", "cron": "0 24 * * *", "zone": "UTC"}, "outside 0-23"),
        ({"kind": "once", "at": NOW, "zone": "UTC", "maxRuns": 2}, "Extra inputs"),
    ],
)
def test_a_when_that_is_not_valid_is_refused_at_save(store, when, says):
    with pytest.raises(ValidationError, match=says):
        store.add(every_hour(when=when))
    assert store.list() == []


def test_a_cron_reads_ranges_steps_lists_and_names():
    spec = parse_cron("*/15 9-17 1,15 jan-mar mon-fri")
    assert spec.minutes == {0, 15, 30, 45}
    assert spec.hours == set(range(9, 18))
    assert spec.days == {1, 15}
    assert spec.months == {1, 2, 3}
    assert spec.weekdays == {1, 2, 3, 4, 5}
    assert (spec.days_star, spec.weekdays_star) == (False, False)
    assert parse_cron("0 0 * * 7").weekdays == {0}


def test_a_once_time_in_a_spring_forward_gap_is_refused():
    # Europe/Berlin skipped 02:00-03:00 on 2026-03-29.
    with pytest.raises(ValueError, match="does not exist"):
        wall_time(datetime(2026, 3, 29, 2, 30), "Europe/Berlin")
    first = wall_time(datetime(2026, 10, 25, 2, 30), "Europe/Berlin")
    assert first == datetime.fromisoformat("2026-10-25T02:30:00+02:00").timestamp()


def test_the_zone_is_a_name_from_tz_or_the_localtime_link(tmp_path):
    link = tmp_path / "localtime"
    link.symlink_to("/usr/share/zoneinfo/Asia/Taipei")
    assert local_zone({"TZ": ":Europe/Berlin"}, link) == "Europe/Berlin"
    assert local_zone({}, link) == "Asia/Taipei"
    assert local_zone({}, tmp_path / "none") == "UTC"


def test_the_default_grace_window_is_half_the_period_from_2_min_to_2_h(store):
    s = store.add(every_hour())
    when = Schedule.model_validate(s).when
    assert default_grace(when) == 1800
    assert default_grace(when.model_copy(update={"every": 60})) == 120
    assert default_grace(when.model_copy(update={"every": 86400})) == 7200


def test_a_grace_window_longer_than_the_period_is_refused(store):
    with pytest.raises(ValidationError, match="at most the period"):
        store.add(every_hour(missed={"policy": "skip", "grace": 3601}))


# -- action and owner -------------------------------------------------------------------


def test_a_command_env_map_cannot_set_the_run_ids(store):
    command = {
        "kind": "command",
        "command": "make report",
        "cwd": "/tmp",
        "env": {"REPORT": "weekly", "HAGE_RUN_ID": "x"},
    }
    with pytest.raises(ValidationError, match="HAGE_RUN_ID: hage sets it"):
        store.add(every_hour(action=command))
    ok = store.add(every_hour(action={**command, "env": {"REPORT": "weekly"}}))
    assert ok["action"]["env"] == {"REPORT": "weekly"}


def test_a_schedule_session_keeps_its_agent_options_and_its_fork_source(store):
    session = {
        "kind": "prompt",
        "target": "new",
        "agent": "claude",
        "cwd": "/tmp",
        "text": "Summarise yesterday",
        "model": "opus",
        "effort": "high",
        "forkOf": "sess-9",
    }
    s = store.add(every_hour(action=session, owner={"kind": "task", "id": "task-1"}))
    assert (s["action"]["forkOf"], s["action"]["effort"], s["owner"]) == (
        "sess-9",
        "high",
        {"kind": "task", "id": "task-1"},
    )


def test_an_owner_task_or_session_needs_an_id(store):
    with pytest.raises(ValidationError, match="has an id"):
        store.add(every_hour(owner={"kind": "session"}))


def test_an_agent_made_schedule_records_its_session(store):
    s = store.add(every_hour(), made_by={"kind": "session", "id": "sess-7"})
    assert s["madeBy"] == {"kind": "session", "id": "sess-7"}


def test_an_agent_session_can_pause_a_schedule(store):
    s = store.add(every_hour())
    got = store.pause(s["id"], "the build is red", by={"kind": "session", "id": "sess-7"})
    assert got["paused"]["by"] == {"kind": "session", "id": "sess-7"}
    with pytest.raises(ValidationError, match="has an id"):
        store.pause(s["id"], "no id", by={"kind": "session"})


# -- name -------------------------------------------------------------------------------


def test_a_schedule_with_no_name_gets_one_from_its_action(store):
    a = store.add(every_hour(), label="docs-refresh")
    b = store.add(every_hour(), label="docs-refresh")
    c = store.add(
        every_hour(
            action={"kind": "command", "command": "make report", "cwd": "/tmp"},
            when={"kind": "cron", "cron": "0  9 * * 1-5", "zone": "UTC"},
        )
    )
    d = store.add(every_hour(when={"kind": "once", "at": NOW, "zone": "UTC"}))
    assert [x["name"] for x in (a, b, c, d)] == [
        "prompt docs-refresh every 1h",
        "prompt docs-refresh every 1h 2",
        "command make cron 0 9 * * 1-5",
        "prompt sess-1a2 at 2027-01-15 08:00",
    ]


def test_a_name_is_unique_and_a_rename_keeps_past_runs_under_the_old_name(store):
    s = store.add(every_hour(name="nightly"))
    with pytest.raises(NameTaken):
        store.add(every_hour(name="Nightly"))
    store.record(s["id"], "clock", "succeeded", fireTime=NOW)
    store.rename(s["id"], "  morning   report ")
    store.record(s["id"], "runNow", "succeeded")
    assert store.get(s["id"])["name"] == "morning report"
    assert [r["name"] for r in store.runs(s["id"])] == ["nightly", "morning report"]
    assert store.find("MORNING report")["id"] == s["id"]


# -- pause, resume and done -------------------------------------------------------------


def test_resume_restarts_the_grid_from_now_and_clears_the_failures(store, clock):
    s = store.add(every_hour())
    store.bookkeep(s["id"], failedInRow=5, lastFireTime=NOW)
    store.pause(s["id"], "failed 5 times", by={"kind": "hage"})
    clock.now = NOW + 7200
    got = store.resume(s["id"])
    assert (got["paused"], got["anchor"], got["failedInRow"], got["lastFireTime"]) == (
        None,
        NOW + 7200,
        0,
        NOW,
    )


def test_a_done_schedule_is_kept_behind_the_done_filter_and_cannot_resume(store):
    once = store.add(every_hour(when={"kind": "once", "at": NOW, "zone": "UTC"}))
    other = store.add(every_hour())
    store.finish(once["id"], "fired")
    assert [s["id"] for s in store.list(done=True)] == [once["id"]]
    assert [s["id"] for s in store.list(done=False)] == [other["id"]]
    with pytest.raises(ValueError, match="is done"):
        store.resume(once["id"])


def test_an_edit_changes_what_it_does_and_not_its_bookkeeping(store, clock):
    s = store.add(every_hour())
    store.bookkeep(s["id"], runCount=3)
    clock.now = NOW + 5
    got = store.update(s["id"], {"action": {**s["action"], "text": "Run the report"}})
    assert (got["action"]["text"], got["runCount"], got["updatedAt"]) == (
        "Run the report",
        3,
        NOW + 5,
    )
    with pytest.raises(ValueError, match="not editable: runCount"):
        store.update(s["id"], {"runCount": 0})


# -- runs -------------------------------------------------------------------------------


def test_a_run_keeps_a_snapshot_of_the_action_it_started_with(store):
    s = store.add(every_hour())
    run = store.record(s["id"], "clock", "running", fireTime=NOW, startedAt=NOW)
    store.update(s["id"], {"action": {**s["action"], "text": "Something else"}})
    got = store.update_run(
        run["id"], state="succeeded", sessionId="sess-1", turnId="t_4", excerpt="All green."
    )
    assert store.run(run["id"]) == got
    assert (got["action"]["text"], got["trigger"], got["endedAt"]) == (
        "Fix the failing test",
        "clock",
        NOW,
    )


def test_skipped_runs_with_the_same_reason_merge_into_one_record(store, clock):
    s = store.add(every_hour())
    store.record(s["id"], "clock", "skipped", reason="schedules off", fireTime=NOW)
    clock.now = NOW + 3600
    store.record(s["id"], "clock", "skipped", reason="schedules off", fireTime=NOW + 3600)
    store.record(s["id"], "clock", "skipped", reason="paused", fireTime=NOW + 7200)
    store.record(s["id"], "catchUp", "missed", firstFireTime=NOW, lastFireTime=NOW + 9, count=4)
    runs = store.runs(s["id"])
    assert [(r["state"], r["reason"], r["count"]) for r in runs] == [
        ("skipped", "schedules off", 2),
        ("skipped", "paused", 1),
        ("missed", None, 4),
    ]
    assert (runs[0]["firstFireTime"], runs[0]["lastFireTime"]) == (NOW, NOW + 3600)


def test_only_the_last_200_runs_are_kept_with_their_output(store):
    s = store.add(every_hour())
    for n in range(KEEP_RUNS + 2):
        store.record(s["id"], "runNow", "succeeded", outputPath=f"/out/{n}.log")
    runs = store.runs(s["id"])
    assert len(runs) == KEEP_RUNS
    assert runs[0]["outputPath"] == "/out/2.log"


def test_deleting_a_schedule_deletes_its_runs_and_their_output(store, removed):
    s = store.add(every_hour())
    keep = store.add(every_hour())
    run = store.record(s["id"], "runNow", "failed", outputPath="/out/a.log", exitCode=2)
    store.record(keep["id"], "runNow", "succeeded")
    store.delete(s["id"])
    assert (store.get(s["id"]), store.runs(s["id"]), store.run(run["id"])) == (None, [], None)
    assert removed == ["/out/a.log"]
    assert len(store.runs(keep["id"])) == 1


def test_runs_running_or_waiting_at_start_become_interrupted(store, clock):
    s = store.add(every_hour())
    running = store.record(s["id"], "clock", "running", waitingOnYou=True, startedAt=NOW)
    waiting = store.record(s["id"], "runNow", "waiting")
    ended = store.record(s["id"], "clock", "succeeded")
    clock.now = NOW + 60
    got = store.interrupt_running()
    assert [(r["id"], r["state"], r["waitingOnYou"], r["endedAt"]) for r in got] == [
        (running["id"], "interrupted", False, NOW + 60),
        (waiting["id"], "interrupted", False, NOW + 60),
    ]
    assert store.run(ended["id"])["state"] == "succeeded"


def stored_spawn(state, sid: str = "s-old1234") -> dict:
    """A schedule row as hage stored a spawn before ADR 0015: read raw, never validated."""
    row = {
        "id": sid,
        "name": "nightly",
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {
            "kind": "spawn",
            "agent": "fake",
            "cwd": "/work",
            "prompt": "do it",
            "model": "m1",
            "effort": "low",
            "mode": "auto",
            "sessionName": "nightly run",
            "forkOf": None,
        },
        "owner": {"kind": "global", "id": None},
        "missed": {"policy": "catchUp", "grace": None},
        "timeout": None,
        "madeBy": {"kind": "human", "id": None},
        "paused": None,
        "done": None,
        "createdAt": NOW,
        "updatedAt": NOW,
        "anchor": NOW,
        "lastFireTime": None,
        "runCount": 0,
        "failedInRow": 0,
    }
    state.put(f"s/{sid}", row)
    return row


def test_a_stored_spawn_becomes_a_prompt_to_a_new_session_for_each_run(store, state):
    stored_spawn(state)
    assert store.migrate() == 1
    action = store.get("s-old1234")["action"]
    assert action == {
        "kind": "prompt",
        "target": "new",
        "text": "do it",
        "end": "forget",
        "agent": "fake",
        "cwd": "/work",
        "model": "m1",
        "effort": "low",
        "mode": "auto",
        "sessionName": "nightly run",
        "forkOf": None,
        "sessionId": None,
    }


def test_a_schedule_stored_before_session_counts_starts_from_its_run_count(store, state):
    stored_spawn(state, "s-old5678")
    state.put("n/s-old5678", 3)
    store.migrate()
    assert store.get("s-old5678")["sessionRuns"] == 3


def test_a_migrated_spawn_is_stored_once(store, state):
    stored_spawn(state)
    store.migrate()
    before = store.get("s-old1234")
    assert store.migrate() == 0
    assert store.get("s-old1234") == before


def test_a_prompt_to_a_kept_session_names_no_session_until_it_starts(store):
    s = store.add(
        {
            **every_hour(name="kept"),
            "action": {
                "kind": "prompt",
                "target": "kept",
                "text": "t",
                "agent": "fake",
                "cwd": "/w",
            },
        }
    )
    assert s["action"]["sessionId"] is None
    got = store.attach_session(s["id"], "s-kept1")
    assert got["action"]["sessionId"] == "s-kept1"


def test_a_schedule_session_needs_an_agent_and_a_folder(store):
    with pytest.raises(ValueError, match="needs an agent and a folder"):
        store.add({**every_hour(), "action": {"kind": "prompt", "target": "new", "text": "t"}})
