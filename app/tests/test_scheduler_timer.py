"""The schedule timer (#712): fire times, missed fire times, overlap, waits and auto-pause,
on a fake clock with a fake runner."""

from __future__ import annotations

from datetime import datetime
from itertools import islice
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler.store import Store
from hage.extensions.scheduler.timer import RESCAN, Timer
from hage.schedule_time import cron_fire_times, parse_cron

BERLIN = ZoneInfo("Europe/Berlin")
NOW = 1_800_000_000.0
HOUR = 3600


def at(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=BERLIN).timestamp()


def wall(t: float) -> str:
    return datetime.fromtimestamp(t, BERLIN).strftime("%Y-%m-%d %H:%M %Z")


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class Runner:
    def __init__(self) -> None:
        self.started: list[dict] = []
        self.hold: str | None = None
        self.gone_reason: str | None = None
        self.fail: Exception | None = None
        self.retired_schedules: list[str] = []

    def gone(self, schedule: dict) -> str | None:
        return self.gone_reason

    def held(self, schedule: dict) -> str | None:
        return self.hold

    def start(self, schedule: dict, run: dict) -> None:
        if self.fail:
            raise self.fail
        self.started.append(run)

    def retired(self, schedule: dict) -> None:
        self.retired_schedules.append(schedule["id"])

    def settle(self) -> None:
        pass


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    db = StateStore(tmp_path / "hage.db")
    yield Store(_StateView(db, "scheduler"), clock=clock)
    db.close()


@pytest.fixture
def runner():
    return Runner()


@pytest.fixture
def timer(store, runner, clock):
    return Timer(store, runner, clock=clock)


def every(seconds: int, **over) -> dict:
    return {
        "when": {"kind": "interval", "every": seconds, "zone": "Europe/Berlin", **over},
        "action": {"kind": "command", "command": "true", "cwd": "/tmp"},
    }


def at_time(t: float, **missed) -> dict:
    return {
        "when": {"kind": "once", "at": t, "zone": "Europe/Berlin"},
        "action": {"kind": "command", "command": "true", "cwd": "/tmp"},
        **({"missed": missed} if missed else {}),
    }


def on_cron(expr: str) -> dict:
    return {
        "when": {"kind": "cron", "cron": expr, "zone": "Europe/Berlin"},
        "action": {"kind": "command", "command": "true", "cwd": "/tmp"},
    }


def runs(store, sid) -> list[tuple]:
    return [(r["trigger"], r["state"], r["reason"], r["count"]) for r in store.runs(sid)]


def advance(timer, clock, seconds: float, step: float = 1.0) -> None:
    end = clock.now + seconds
    while clock.now < end:
        clock.now = min(end, clock.now + step)
        timer.tick()


def finish_all(timer, runner, state="succeeded") -> None:
    for run in runner.started:
        timer.ended(run["id"], state)
    runner.started.clear()


# -- fire times ----------------------------------------------------------------------


def test_an_interval_fires_on_its_grid_from_the_anchor_with_no_drift(timer, store, clock, runner):
    s = store.add(every(600))
    clock.now += 600 + 40  # a slow tick: 40 s late, still on time
    timer.tick()
    clock.now += 570  # 10 s past the second fire time
    timer.tick()
    assert [r["fireTime"] for r in store.runs(s["id"])] == [NOW + 600, NOW + 1200]
    assert [r["trigger"] for r in store.runs(s["id"])] == ["clock", "clock"]


def test_a_fire_time_is_never_fired_twice_after_the_clock_goes_back(timer, store, clock, runner):
    s = store.add(every(600))
    clock.now += 600
    timer.tick()
    finish_all(timer, runner)
    clock.now -= 300
    for _ in range(3):
        clock.now += 100
        timer.tick()
    assert len(store.runs(s["id"])) == 1


def test_a_change_made_without_a_poke_is_seen_within_30_seconds(timer, store, clock, runner):
    s = store.add(every(HOUR))
    timer.tick()
    store.update(s["id"], {"when": {"kind": "interval", "every": 60, "zone": "Europe/Berlin"}})
    advance(timer, clock, 60 + RESCAN)
    (run,) = runner.started
    assert run["fireTime"] == NOW + 60
    assert run["startedAt"] - run["fireTime"] <= RESCAN


def test_a_cron_fires_on_the_wall_clock_of_its_zone():
    spec = parse_cron("0 9 * * 1-5")
    times = list(islice(cron_fire_times(spec, "Europe/Berlin", at("2026-11-20T12:00")), 3))
    # Friday 20 November, then the weekend is passed over.
    assert [wall(t) for t in times] == [
        "2026-11-23 09:00 CET",
        "2026-11-24 09:00 CET",
        "2026-11-25 09:00 CET",
    ]


def test_a_cron_time_in_the_spring_gap_fires_at_the_first_minute_after_it():
    spec = parse_cron("30 2 * * *")
    times = list(islice(cron_fire_times(spec, "Europe/Berlin", at("2026-03-28T12:00")), 2))
    assert [wall(t) for t in times] == ["2026-03-29 03:00 CEST", "2026-03-30 02:30 CEST"]


def test_cron_times_in_the_spring_gap_fire_once_between_the_hours_around_it():
    spec = parse_cron("*/30 1-3 * * *")
    times = cron_fire_times(spec, "Europe/Berlin", at("2026-03-29T00:59"))
    assert [wall(t) for t in islice(times, 4)] == [
        "2026-03-29 01:00 CET",
        "2026-03-29 01:30 CET",
        "2026-03-29 03:00 CEST",
        "2026-03-29 03:30 CEST",
    ]


def test_a_cron_time_in_the_repeated_autumn_hour_fires_once():
    spec = parse_cron("30 2 * * *")
    times = list(islice(cron_fire_times(spec, "Europe/Berlin", at("2026-10-24T12:00")), 2))
    assert [wall(t) for t in times] == ["2026-10-25 02:30 CEST", "2026-10-26 02:30 CET"]


def test_cron_day_fields_both_restricted_match_either_one():
    spec = parse_cron("0 0 13 * 5")
    times = cron_fire_times(spec, "UTC", datetime(2026, 11, 1, tzinfo=ZoneInfo("UTC")).timestamp())
    days = [datetime.fromtimestamp(t, ZoneInfo("UTC")).day for t in islice(times, 4)]
    assert days == [6, 13, 20, 27]


def test_a_cron_that_never_matches_has_no_fire_times():
    assert list(cron_fire_times(parse_cron("0 0 30 2 *"), "UTC", NOW)) == []


def test_a_cron_grace_window_longer_than_its_period_is_refused(store):
    with pytest.raises(ValidationError, match="at most the period"):
        store.add({**on_cron("0 * * * *"), "missed": {"grace": 2 * HOUR}})
    store.add({**on_cron("0 * * * *"), "missed": {"grace": HOUR}})


# -- on time, missed and catch-up -----------------------------------------------------


def test_a_fire_time_a_minute_late_is_on_time(timer, store, clock):
    s = store.add(every(HOUR))
    clock.now += HOUR + 60
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "running", None, 1)]


def test_a_fire_time_more_than_a_minute_late_is_missed_and_caught_up(timer, store, clock):
    s = store.add(every(HOUR))
    clock.now += HOUR + 61
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 1), ("catchUp", "running", None, 1)]


def test_fire_times_missed_while_down_are_recorded_and_caught_up_once(timer, store, clock):
    s = store.add(every(600))
    clock.now += 5 * 600 + 120  # down for five fire times; the newest is 2 min late
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 5), ("catchUp", "running", None, 1)]
    missed = store.runs(s["id"])[0]
    assert (missed["firstFireTime"], missed["lastFireTime"]) == (NOW + 600, NOW + 3000)
    assert store.get(s["id"])["runCount"] == 1


def test_missed_fire_times_before_an_on_time_one_are_recorded_only(timer, store, clock):
    s = store.add(every(600))
    clock.now += 3 * 600 + 30
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 2), ("clock", "running", None, 1)]


def test_no_catch_up_when_the_newest_missed_fire_time_is_past_the_grace_window(timer, store, clock):
    s = store.add(every(600))  # default window: 5 min
    clock.now += 600 + 301
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 1)]


def test_skip_records_missed_fire_times_and_runs_none(timer, store, clock):
    s = store.add({**every(600), "missed": {"policy": "skip"}})
    clock.now += 600 + 120
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 1)]


def test_a_once_schedule_fires_late_with_no_limit_and_is_done(timer, store, clock):
    s = store.add(at_time(NOW + 60))
    clock.now += 10 * 86400
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 1), ("catchUp", "running", None, 1)]
    assert store.get(s["id"])["done"]["reason"] == "fired"


def test_a_once_schedule_past_its_grace_window_is_done_missed(timer, store, clock):
    s = store.add(at_time(NOW + 60, grace=600))
    clock.now += 60 + 601
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "missed", None, 1)]
    assert store.get(s["id"])["done"]["reason"] == "missed"


# -- overlap, caps and busy targets ----------------------------------------------------


def test_a_fire_time_while_the_schedule_still_runs_is_skipped(timer, store, clock, runner):
    s = store.add(every(60))
    advance(timer, clock, 3 * 60)
    assert runs(store, s["id"]) == [
        ("clock", "running", None, 1),
        ("clock", "skipped", "still running", 2),
    ]


def test_a_held_firing_waits_and_starts_when_it_is_free(timer, store, clock, runner):
    s = store.add(every(HOUR))
    runner.hold = "cap"
    advance(timer, clock, HOUR + 5)
    assert runs(store, s["id"]) == [("clock", "waiting", "cap", 1)]
    runner.hold = "target busy"
    advance(timer, clock, 5)
    assert runs(store, s["id"]) == [("clock", "waiting", "target busy", 1)]
    runner.hold = None
    advance(timer, clock, 1)
    assert runs(store, s["id"]) == [("clock", "running", None, 1)]
    assert len(runner.started) == 1


def test_a_held_firing_is_skipped_at_the_end_of_its_grace_window(timer, store, clock, runner):
    s = store.add(every(600))  # default window: 5 min
    runner.hold = "cap"
    advance(timer, clock, 600 + 300)
    assert runs(store, s["id"]) == [("clock", "waiting", "cap", 1)]
    advance(timer, clock, 2)
    assert runs(store, s["id"]) == [("clock", "skipped", "cap", 1)]
    assert runner.started == []


def test_held_firings_start_in_fire_time_order(timer, store, clock, runner):
    listed_first = store.add(every(2 * HOUR))
    clock.now += 60
    fires_first = store.add({**every(HOUR), "missed": {"grace": HOUR}})
    runner.hold = "cap"
    clock.now = NOW + 2 * HOUR + 30  # one scan: an on-time firing and an older catch-up
    timer.tick()
    runner.hold = None
    timer.tick()
    assert [r["scheduleId"] for r in runner.started] == [fires_first["id"], listed_first["id"]]


# -- failures, pauses and the switch --------------------------------------------------


def test_five_failed_runs_in_a_row_pause_the_schedule(timer, store, clock, runner):
    s = store.add(every(60))
    for _ in range(4):
        advance(timer, clock, 60)
        finish_all(timer, runner, "failed")
    assert store.get(s["id"])["paused"] is None
    advance(timer, clock, 60)
    finish_all(timer, runner, "succeeded")
    assert store.get(s["id"])["failedInRow"] == 0
    for _ in range(5):
        advance(timer, clock, 60)
        finish_all(timer, runner, "failed")
    paused = store.get(s["id"])["paused"]
    assert (paused["by"], paused["reason"]) == ({"kind": "hage", "id": None}, "failed 5 times")


def test_run_now_failures_do_not_count_toward_the_pause(timer, store, clock, runner):
    s = store.add(every(60))
    for _ in range(5):
        timer.run_now(s["id"])
        finish_all(timer, runner, "failed")
    assert (store.get(s["id"])["failedInRow"], store.get(s["id"])["paused"]) == (0, None)


def test_a_run_now_does_not_reset_the_failed_count(timer, store, clock, runner):
    s = store.add(every(60))
    for _ in range(4):
        advance(timer, clock, 60)
        finish_all(timer, runner, "failed")
    timer.run_now(s["id"])
    finish_all(timer, runner, "succeeded")
    assert store.get(s["id"])["failedInRow"] == 4


def test_skipped_and_interrupted_runs_do_not_count_toward_the_pause(timer, store, clock, runner):
    s = store.add(every(60))
    for _ in range(6):
        advance(timer, clock, 60)
        finish_all(timer, runner, "interrupted")
    assert store.get(s["id"])["failedInRow"] == 0


def test_a_run_the_runner_cannot_start_fails(timer, store, clock, runner):
    s = store.add(every(60))
    runner.fail = RuntimeError("no such cwd")
    advance(timer, clock, 60)
    run = store.runs(s["id"])[0]
    assert (run["state"], run["error"]) == ("failed", "no such cwd")
    assert store.get(s["id"])["failedInRow"] == 1


def test_a_schedule_the_timer_cannot_fire_does_not_stop_the_others(timer, store, clock, runner):
    broken = store.add(every(60))
    fine = store.add(every(60))

    def gone(s: dict) -> str | None:
        if s["id"] == broken["id"]:
            raise OSError("no such task")
        return None

    runner.gone = gone
    advance(timer, clock, 60)
    assert [r["scheduleId"] for r in runner.started] == [fine["id"]]


def test_a_gone_target_pauses_the_schedule_and_its_fire_times_are_skipped(
    timer, store, clock, runner
):
    s = store.add(every(60))
    runner.gone_reason = "target gone"
    advance(timer, clock, 3 * 60)
    got = store.get(s["id"])
    assert (got["paused"]["by"]["kind"], got["paused"]["reason"]) == ("hage", "target gone")
    assert runs(store, s["id"]) == [("clock", "failed", None, 1), ("clock", "skipped", "paused", 3)]
    failed = store.runs(s["id"])[0]
    assert (failed["problem"], failed["error"]) == ("target-gone", "the target session is gone")
    assert runner.started == []


def test_a_gone_owner_pauses_the_schedule_with_no_run_record(timer, store, clock, runner):
    s = store.add(every(60))
    runner.gone_reason = "owner gone"
    advance(timer, clock, 3 * 60)
    assert store.get(s["id"])["paused"]["reason"] == "owner gone"
    assert runs(store, s["id"]) == [("clock", "skipped", "paused", 3)]


def test_resume_counts_fire_times_from_now(timer, store, clock, runner):
    s = store.add(every(600))
    store.pause(s["id"], "lunch")
    advance(timer, clock, 1000)
    store.resume(s["id"])
    timer.poke()
    advance(timer, clock, 599)
    assert runner.started == []
    advance(timer, clock, 1)
    assert [r["fireTime"] for r in runner.started] == [NOW + 1600]


def test_fire_times_while_schedules_are_off_are_skipped_and_never_fire_late(
    timer, store, clock, runner
):
    s = store.add(every(60))
    store.switch(False)
    advance(timer, clock, 120)
    store.switch(True)
    advance(timer, clock, 30)
    assert runs(store, s["id"]) == [("clock", "skipped", "schedules off", 2)]
    assert runner.started == []


def test_a_waiting_firing_is_skipped_when_its_schedule_is_paused(timer, store, clock, runner):
    s = store.add(every(HOUR))
    runner.hold = "cap"
    advance(timer, clock, HOUR)
    store.pause(s["id"], "not now")
    timer.tick()
    assert runs(store, s["id"]) == [("clock", "skipped", "paused", 1)]


# -- ends and restarts ---------------------------------------------------------------


def test_a_schedule_is_done_at_its_max_runs(timer, store, clock, runner):
    s = store.add(every(60, maxRuns=2))
    advance(timer, clock, 60)
    finish_all(timer, runner)
    advance(timer, clock, 60)
    assert store.get(s["id"])["done"]["reason"] == "max runs"


def test_a_schedule_is_done_after_its_end_date(timer, store, clock, runner):
    s = store.add(every(60, ends=NOW + 90))
    advance(timer, clock, 60)
    assert store.get(s["id"])["done"]["reason"] == "ended"
    assert runner.retired_schedules == [s["id"]]
    advance(timer, clock, 120)
    assert len(store.runs(s["id"])) == 1


def test_runs_still_running_at_start_become_interrupted_and_never_rerun(
    timer, store, clock, runner
):
    s = store.add(every(HOUR))
    advance(timer, clock, HOUR)
    runner.started.clear()
    Timer(store, runner, clock=clock).tick()
    assert runner.started == []
    assert runs(store, s["id"]) == [("clock", "interrupted", None, 1)]


def test_a_run_now_before_the_first_tick_is_not_interrupted(store, clock, runner):
    s = store.add(every(HOUR))
    timer = Timer(store, runner, clock=clock)
    timer.run_now(s["id"])
    timer.tick()
    assert runs(store, s["id"]) == [("runNow", "running", None, 1)]


def test_a_run_that_ends_and_a_gone_target_say_changed(store, clock):
    said: list[str] = []
    runner = Runner()
    timer = Timer(store, runner, clock=clock, changed=lambda: said.append("changed"))
    s = store.add(every(60))
    run = store.record(s["id"], "clock", "running", startedAt=clock.now)
    timer.ended(run["id"], "succeeded")
    assert said == ["changed"]
    runner.gone_reason = "target gone"
    advance(timer, clock, 60)
    assert said == ["changed", "changed"]
