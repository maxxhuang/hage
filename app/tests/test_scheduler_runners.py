"""The four actions and the run lifecycle (#713), at the `Runners` port: a fake hage with a fake
clock, and real command processes for the command action."""

from __future__ import annotations

import signal
import threading
import time
from types import SimpleNamespace

import pytest
from scheduler_fakes import ID, NOW, THREAD_ERRORS_FAIL, Clock, FakeHage, stop_and_close

from hage.extension_api import AskClosed, AskOpened, SessionEnded, TurnEnded, TurnStarted
from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler import command as command_module
from hage.extensions.scheduler.command import KILL_AFTER, CommandRun, Output
from hage.extensions.scheduler.runners import EXCERPT_BYTES, MESSAGE_STATE_LIMIT, Runners
from hage.extensions.scheduler.store import Store
from hage.extensions.scheduler.timer import Timer

ID = "scheduler"
pytestmark = THREAD_ERRORS_FAIL

NOW = 1_800_000_000.0
HOUR = 3600


def build(tmp_path, command_timeout: float = 60, agent_timeout: float = 3600, **settings):
    clock = Clock()
    db = StateStore(tmp_path / "hage.db")
    store = Store(_StateView(db, ID), clock=clock)
    hage = FakeHage(tmp_path / "home", **settings)
    runners = Runners(
        hage, store, clock=clock, command_timeout=command_timeout, agent_timeout=agent_timeout
    )
    timer = Timer(store, runners, clock=clock)
    runners.attach(timer)
    world = SimpleNamespace(clock=clock, store=store, hage=hage, runners=runners, timer=timer)
    world.close = lambda: stop_and_close(runners, db)
    return world


@pytest.fixture
def w(tmp_path):
    world = build(tmp_path)
    known(world, "s-docs", name="docs")
    yield world
    world.close()


PROMPT = {"kind": "prompt", "sessionId": "s-target", "text": "go"}
SPAWN = {"kind": "prompt", "target": "new", "agent": "fake", "cwd": "/tmp", "text": "do it"}
KEPT = {**SPAWN, "target": "kept"}
MESSAGE = {"kind": "message", "to": "docs", "text": "hi"}


def add(w, action, *, name="nightly", owner=None, when=None):
    fields = {
        "name": name,
        "when": when or {"kind": "once", "at": NOW, "zone": "UTC"},
        "action": action,
    }
    if owner:
        fields["owner"] = owner
    made = w.store.add(fields)
    w.timer.poke()
    return made


def known(w, sid, **form):
    w.hage.sessions.live[sid] = {"id": sid, "live": True, "taskId": None, **form}


def runs(w, s):
    return w.store.runs(s["id"])


def end_turn(w, sid, *, ended="completed", final=None):
    w.hage.sessions.turns.pop(sid, None)
    run = next((r for r in w.store.running() if r["sessionId"] == sid), None)
    sender = f"schedule {run['name']}" if run else None
    w.runners.turn_ended(
        TurnEnded(
            sessionId=sid,
            source="extension",
            extension=ID,
            sender=sender,
            ended=ended,
            finalText=final,
        )
    )


def wait_for(predicate, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


# -- prompt ----------------------------------------------------------------------------


def test_a_prompt_run_sends_the_text_as_the_schedule_at_hop_0_and_ends_at_turn_end(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    (p,) = w.hage.sessions.prompts
    assert (p["text"], p["sender"], p["hop"]) == ("go", "schedule nightly", 0)
    assert (p["channel"], p["wake"]) == (False, True)
    (run,) = runs(w, s)
    assert (run["state"], run["sessionId"]) == ("running", "s-target")
    end_turn(w, "s-target", final="all done")
    (run,) = runs(w, s)
    assert (run["state"], run["excerpt"]) == ("succeeded", "all done")


def test_a_prompt_run_keeps_the_turn_id_its_turn_starts_with(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    w.runners.turn_started(
        TurnStarted(
            sessionId="s-target",
            source="extension",
            extension=ID,
            sender="schedule nightly",
            turnId="s-target:120",
        )
    )
    (run,) = runs(w, s)
    assert run["turnId"] == "s-target:120"


def test_a_spawn_run_keeps_the_turn_id_of_the_turn_the_spawn_starts(w):
    s = add(w, SPAWN)
    w.timer.tick()
    w.runners.turn_started(
        TurnStarted(
            sessionId="s-new1",
            source="extension",
            extension=ID,
            sender="schedule nightly",
            turnId="s-new1:0",
        )
    )
    (run,) = runs(w, s)
    assert (run["turnId"], run["sessionId"]) == ("s-new1:0", "s-new1")


def start_request_turn(w, s):
    """The spawn's turn, started with a request id: its session had no transcript then."""
    w.timer.tick()
    w.runners.turn_started(
        TurnStarted(
            sessionId="s-new1",
            source="extension",
            extension=ID,
            sender="schedule nightly",
            turnId="s-new1:r_0f3a",
        )
    )
    return runs(w, s)[0]["startedAt"]


def test_a_run_takes_the_turn_id_its_transcript_gives_when_its_turn_ends(w):
    s = add(w, SPAWN)
    began = start_request_turn(w, s)
    w.hage.sessions.stored["s-new1"] = [
        {"id": "s-new1:0", "startedAt": began + 5, "state": "completed"}
    ]
    end_turn(w, "s-new1", final="built")
    (run,) = runs(w, s)
    assert (run["state"], run["turnId"]) == ("succeeded", "s-new1:0")


def test_a_run_takes_its_own_turn_not_a_later_turn_the_session_started(w):
    s = add(w, SPAWN)
    began = start_request_turn(w, s)
    w.hage.sessions.stored["s-new1"] = [
        {"id": "s-new1:0", "startedAt": began + 5, "state": "completed"},
        {"id": "s-new1:50", "startedAt": began + 60, "state": "running"},
    ]
    end_turn(w, "s-new1", final="built")
    assert runs(w, s)[0]["turnId"] == "s-new1:0"


def test_a_run_skips_an_earlier_turn_of_its_session(w):
    s = add(w, SPAWN)
    began = start_request_turn(w, s)
    w.hage.sessions.stored["s-new1"] = [
        {"id": "s-new1:0", "startedAt": began - 100, "state": "completed"},
        {"id": "s-new1:40", "startedAt": began + 5, "state": "completed"},
    ]
    end_turn(w, "s-new1", final="built")
    assert runs(w, s)[0]["turnId"] == "s-new1:40"


def test_the_excerpt_of_a_reply_is_at_most_2_kib_and_whole_characters(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    end_turn(w, "s-target", final="é" * 2000)
    excerpt = runs(w, s)[0]["excerpt"]
    assert len(excerpt.encode()) <= EXCERPT_BYTES
    assert excerpt == "é" * (EXCERPT_BYTES // 2)


def test_a_turn_of_another_sender_in_the_session_does_not_end_the_run(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    w.runners.turn_ended(
        TurnEnded(
            sessionId="s-target",
            source="extension",
            extension=ID,
            sender="someone else",
            turnId="s-target:9",
            ended="completed",
            finalText="other",
        )
    )
    assert runs(w, s)[0]["state"] == "running"
    end_turn(w, "s-target", final="all done")
    assert runs(w, s)[0]["state"] == "succeeded"


def test_a_prompt_turn_that_errors_fails_the_run(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    end_turn(w, "s-target", ended="error")
    (run,) = runs(w, s)
    assert (run["state"], run["error"]) == ("failed", "the turn ended with error")


def test_a_refused_prompt_fails_the_run_with_the_reason(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.hage.sessions.refuse = "not-driven"
    w.timer.tick()
    (run,) = runs(w, s)
    assert run["state"] == "failed"
    assert "not-driven" in run["error"]


def test_a_refused_prompt_says_why_the_session_cannot_take_it(w):
    known(
        w,
        "s-target",
        resumable=False,
        notResumableReason="has nothing to resume: claude saved no conversation",
    )
    s = add(w, PROMPT)
    w.hage.sessions.refuse = "not-driven"
    w.timer.tick()
    (run,) = runs(w, s)
    assert run["error"].endswith("has nothing to resume: claude saved no conversation")
    assert run["problem"] == "target-unpromptable"


def test_a_failed_turn_raises_no_target_problem(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    end_turn(w, "s-target", ended="error")
    (run,) = runs(w, s)
    assert run["problem"] is None


def test_a_prompt_to_a_session_in_a_turn_waits_then_starts_when_it_ends(w):
    known(w, "s-target")
    first = add(w, PROMPT, name="first")
    w.timer.tick()
    second = add(w, PROMPT, name="second")
    w.timer.tick()
    (waiting,) = runs(w, second)
    assert (waiting["state"], waiting["reason"]) == ("waiting", "target busy")
    end_turn(w, "s-target")
    w.timer.tick()
    assert runs(w, first)[0]["state"] == "succeeded"
    assert runs(w, second)[0]["state"] == "running"


def test_two_prompt_runs_at_one_session_in_one_tick_each_keep_their_own_turn(w):
    known(w, "s-target")
    # Core does not report the first turn yet, as on a real daemon right after a prompt.
    w.hage.sessions.turn = lambda sid: None
    add(w, {**PROMPT, "text": "one"}, name="first")
    add(w, {**PROMPT, "text": "two"}, name="second")
    w.timer.tick()
    assert len(w.hage.sessions.prompts) == 1
    started, held = sorted(
        (w.store.find("first"), w.store.find("second")),
        key=lambda s: runs(w, s)[0]["state"] != "running",
    )
    assert (runs(w, held)[0]["state"], runs(w, held)[0]["reason"]) == ("waiting", "target busy")
    w.runners.turn_started(
        TurnStarted(
            sessionId="s-target",
            source="extension",
            extension=ID,
            sender=f"schedule {started['name']}",
            turnId="s-target:10",
        )
    )
    end_turn(w, "s-target", final="reply of the first")
    w.timer.tick()
    texts = {"first": "one", "second": "two"}
    assert [p["text"] for p in w.hage.sessions.prompts] == [
        texts[started["name"]],
        texts[held["name"]],
    ]
    w.runners.turn_started(
        TurnStarted(
            sessionId="s-target",
            source="extension",
            extension=ID,
            sender=f"schedule {held['name']}",
            turnId="s-target:20",
        )
    )
    end_turn(w, "s-target", final="reply of the second")
    (done_first,) = runs(w, started)
    (done_second,) = runs(w, held)
    assert (done_first["turnId"], done_first["excerpt"]) == ("s-target:10", "reply of the first")
    assert (done_second["turnId"], done_second["excerpt"]) == ("s-target:20", "reply of the second")
    assert (done_first["state"], done_second["state"]) == ("succeeded", "succeeded")


def test_the_run_cap_holds_a_firing_until_a_run_ends(tmp_path):
    w = build(tmp_path, maxRuns=1)
    try:
        known(w, "s-a")
        known(w, "s-b")
        add(w, {**PROMPT, "sessionId": "s-a"}, name="a")
        w.timer.tick()
        b = add(w, {**PROMPT, "sessionId": "s-b"}, name="b")
        w.timer.tick()
        assert runs(w, b)[0]["reason"] == "cap"
        end_turn(w, "s-a")
        w.timer.tick()
        assert runs(w, b)[0]["state"] == "running"
    finally:
        w.close()


def test_a_prompt_to_a_session_that_is_gone_pauses_the_schedule(w):
    s = add(w, PROMPT)
    w.timer.tick()
    paused = w.store.get(s["id"])["paused"]
    assert (paused["reason"], paused["by"]["kind"]) == ("target gone", "hage")
    assert [(r["state"], r["reason"]) for r in runs(w, s)] == [
        ("failed", None),
        ("skipped", "paused"),
    ]
    assert w.hage.sessions.prompts == []


# -- spawn -----------------------------------------------------------------------------


def test_a_blank_spawn_gets_the_schedule_marker_and_no_task_when_no_task_owns_it(w):
    known(w, "s-owner", taskId="t-1")
    s = add(w, SPAWN, owner={"kind": "session", "id": "s-owner"})
    w.timer.tick()
    (c,) = w.hage.sessions.creates
    assert c["startedBy"] == "schedule nightly"
    assert c["sender"] == "schedule nightly"
    assert (c["prompt"], c["task"], c["forkOf"]) == ("do it", None, None)
    (run,) = runs(w, s)
    assert (run["state"], run["sessionId"]) == ("running", "s-new1")


def test_a_spawn_of_a_schedule_a_task_owns_gets_that_task(w):
    w.hage.tasks = SimpleNamespace(get=lambda h: {"taskId": h})
    s = add(w, SPAWN, owner={"kind": "task", "id": "t-1"})
    w.timer.tick()
    (c,) = w.hage.sessions.creates
    assert c["task"] == "t-1"
    assert runs(w, s)[0]["state"] == "running"


def test_a_new_session_run_is_named_for_its_run_and_left_out_of_the_index(w):
    s = add(w, SPAWN)
    w.timer.tick()
    (c,) = w.hage.sessions.creates
    assert (c["name"], c["indexed"]) == ("nightly-1", False)
    assert runs(w, s)[0]["sessionId"] == "s-new1"


def test_a_succeeded_new_session_run_is_forgotten_after_the_run(w):
    s = add(w, {**SPAWN, "end": "forget"})
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    w.runners.sweep()
    assert (runs(w, s)[0]["state"], w.hage.sessions.forgets) == ("succeeded", ["s-new1"])


def test_a_succeeded_new_session_run_is_archived_when_the_schedule_says_so(w):
    add(w, {**SPAWN, "end": "archive"})
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    w.runners.sweep()
    assert (w.hage.sessions.archives, w.hage.sessions.forgets) == (["s-new1"], [])


def test_a_succeeded_new_session_run_is_left_open_when_the_schedule_says_so(w):
    add(w, {**SPAWN, "end": "leave"})
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    w.runners.sweep()
    assert (w.hage.sessions.stops, w.hage.sessions.forgets) == ([], [])
    assert w.hage.sessions.live["s-new1"]["live"] is True


def test_a_failed_new_session_run_stops_its_session_and_keeps_it(w):
    add(w, {**SPAWN, "end": "forget"})
    w.timer.tick()
    end_turn(w, "s-new1", ended="error")
    w.runners.sweep()
    assert w.hage.sessions.forgets == []
    assert w.hage.sessions.stops == ["s-new1"]
    assert w.hage.sessions.live["s-new1"]["live"] is False


def test_a_forgotten_per_run_session_is_not_stopped_while_its_run_is_open(w):
    s = add(w, {**SPAWN, "end": "forget"})
    w.timer.tick()
    w.runners.sweep()
    assert (runs(w, s)[0]["state"], w.hage.sessions.stops) == ("running", [])


def test_a_kept_session_is_started_at_its_first_run_and_prompted_at_the_next(w):
    s = add(w, KEPT, when={"kind": "interval", "every": HOUR, "zone": "UTC"})
    w.clock.now += HOUR
    w.timer.tick()
    end_turn(w, "s-new1", final="one")
    w.runners.sweep()
    assert w.store.get(s["id"])["action"]["sessionId"] == "s-new1"
    w.clock.now += HOUR
    w.timer.run_now(s["id"])
    assert [p["sessionId"] for p in w.hage.sessions.prompts] == ["s-new1"]
    assert len(w.hage.sessions.creates) == 1


def test_a_kept_session_that_is_gone_fails_the_run_with_its_own_reason_and_does_not_pause(w):
    s = add(w, {**KEPT, "sessionId": "s-gone"})
    w.timer.tick()
    (run,) = runs(w, s)
    assert (run["state"], run["problem"]) == ("failed", "kept-session-gone")
    assert "kept session is gone" in run["error"]
    assert w.store.get(s["id"])["paused"] is None


def test_five_kept_session_gone_runs_in_a_row_pause_the_schedule(w):
    every_hour = {"kind": "interval", "every": HOUR, "zone": "UTC"}
    s = add(w, {**KEPT, "sessionId": "s-gone"}, when=every_hour)
    for _ in range(5):
        w.clock.now += HOUR
        w.timer.tick()
    paused = w.store.get(s["id"])["paused"]
    assert (paused["by"]["kind"], paused["reason"]) == ("hage", "failed 5 times")
    assert [r["problem"] for r in runs(w, s)[-5:]] == ["kept-session-gone"] * 5


def test_deleting_a_schedule_stops_its_kept_session_and_applies_the_end(w):
    s = add(w, {**KEPT, "end": "archive"})
    w.timer.tick()
    end_turn(w, "s-new1", final="one")
    w.runners.retired(w.store.get(s["id"]))
    w.runners.sweep()
    assert (w.hage.sessions.stops, w.hage.sessions.archives) == (["s-new1"], ["s-new1"])


def test_a_kept_session_of_a_schedule_that_is_done_is_retired_after_its_run(w):
    s = add(w, {**KEPT, "end": "forget"}, when={"kind": "once", "at": NOW, "zone": "UTC"})
    w.timer.tick()
    w.runners.retired(w.store.get(s["id"]))
    w.runners.sweep()
    assert w.hage.sessions.stops == []
    end_turn(w, "s-new1", final="one")
    w.runners.sweep()
    assert (w.hage.sessions.stops, w.hage.sessions.forgets) == (["s-new1"], ["s-new1"])


def test_a_kept_session_with_end_leave_is_stopped_on_delete_and_kept_in_the_fleet(w):
    s = add(w, {**KEPT, "end": "leave"})
    w.timer.tick()
    end_turn(w, "s-new1", final="one")
    w.runners.retired(w.store.get(s["id"]))
    w.runners.sweep()
    assert (w.hage.sessions.stops, w.hage.sessions.archives, w.hage.sessions.forgets) == (
        ["s-new1"],
        [],
        [],
    )
    assert (w.hage.sessions.live["s-new1"]["live"], w.store.settles()) == (False, [])


def restart(w):
    """hage starts again on the same store: a new runner and timer, with nothing in memory."""
    w.runners = Runners(w.hage, w.store, clock=w.clock)
    w.timer = Timer(w.store, w.runners, clock=w.clock)
    w.runners.attach(w.timer)


def test_a_per_run_session_is_forgotten_when_hage_restarts_before_its_settle(w):
    add(w, {**SPAWN, "end": "forget"})
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    assert (w.hage.sessions.forgets, w.store.settle_of("s-new1")["end"]) == ([], "forget")
    restart(w)
    w.timer.tick()
    assert (w.hage.sessions.stops, w.hage.sessions.forgets) == (["s-new1"], ["s-new1"])
    assert w.store.settles() == []


def test_a_kept_session_retired_while_its_run_is_open_is_settled_after_a_restart(w):
    add(w, {**KEPT, "end": "archive"})
    w.timer.tick()
    assert w.store.settle_of("s-new1")["runId"] is not None
    restart(w)
    w.timer.tick()
    assert (w.hage.sessions.stops, w.hage.sessions.archives) == (["s-new1"], ["s-new1"])
    assert w.store.settles() == []


def test_a_refused_stop_keeps_the_settle_and_is_tried_again_after_a_doubling_wait(w):
    add(w, {**SPAWN, "end": "forget"})
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    w.hage.sessions.refuse_stop = "not-driven"
    w.runners.sweep()
    w.runners.sweep()
    assert w.hage.sessions.stops == ["s-new1"]
    w.clock.now += 5
    w.runners.sweep()
    assert w.hage.sessions.stops == ["s-new1", "s-new1"]
    w.clock.now += 9
    w.runners.sweep()
    assert len(w.hage.sessions.stops) == 2
    w.clock.now += 1
    w.runners.sweep()
    assert (len(w.hage.sessions.stops), w.store.settle_of("s-new1")["tries"]) == (3, 3)
    w.hage.sessions.refuse_stop = None
    w.clock.now += 20
    w.runners.sweep()
    assert (w.hage.sessions.forgets, w.store.settles()) == (["s-new1"], [])


def test_a_new_session_run_is_numbered_by_the_runs_that_started_a_session(w):
    s = add(w, SPAWN, when={"kind": "interval", "every": HOUR, "zone": "UTC"})
    w.clock.now += HOUR
    w.timer.tick()
    w.clock.now += HOUR
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    w.clock.now += HOUR
    w.timer.tick()
    assert [c["name"] for c in w.hage.sessions.creates] == ["nightly-1", "nightly-2"]
    assert [r["state"] for r in runs(w, s)] == ["succeeded", "skipped", "running"]


def test_a_fork_spawn_names_the_forked_session_and_no_task(w):
    known(w, "s-src")
    s = add(w, {**SPAWN, "forkOf": "s-src"})
    w.timer.tick()
    (c,) = w.hage.sessions.creates
    assert (c["forkOf"], c["task"]) == ("s-src", None)
    end_turn(w, "s-new1")
    assert runs(w, s)[0]["state"] == "succeeded"


def test_a_spawn_run_ends_at_the_first_turn_end(w):
    s = add(w, SPAWN)
    w.timer.tick()
    end_turn(w, "s-new1", final="built")
    (run,) = runs(w, s)
    assert (run["state"], run["excerpt"]) == ("succeeded", "built")


def test_a_spawned_session_that_exits_before_its_turn_ends_fails_the_run(w):
    s = add(w, SPAWN)
    w.timer.tick()
    w.runners.session_ended(SessionEnded(sessionId="s-new1", liveness="ended", reason="exit"))
    (run,) = runs(w, s)
    assert run["state"] == "failed"


def test_the_spawned_session_cap_holds_a_spawn_while_that_many_are_live(tmp_path):
    w = build(tmp_path, maxSpawned=1)
    try:
        w.hage.sessions.live["s-old"] = {
            "id": "s-old",
            "live": True,
            "startedBy": {"extension": ID},
        }
        s = add(w, SPAWN)
        w.timer.tick()
        assert runs(w, s)[0]["reason"] == "cap"
    finally:
        w.close()


# -- timeouts and asks -------------------------------------------------------------------


def test_the_agent_timeout_does_not_count_time_an_ask_waits(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    w.runners.ask_opened(AskOpened(sessionId="s-target", askId="a-1"))
    w.clock.now += HOUR + 60
    w.runners.sweep()
    assert runs(w, s)[0]["state"] == "running"
    assert runs(w, s)[0]["waitingOnYou"] is True
    w.runners.ask_closed(AskClosed(sessionId="s-target", askId="a-1", how="answered"))
    w.clock.now += 120
    w.runners.sweep()
    assert runs(w, s)[0]["state"] == "running"
    w.clock.now += HOUR
    w.runners.sweep()
    (run,) = runs(w, s)
    assert (run["state"], run["error"]) == ("failed", "timed out after 60 min")
    assert w.hage.sessions.cancels == [("s-target", "req-1")]


# -- cancel ----------------------------------------------------------------------------


def test_cancelling_a_prompt_run_stops_its_turn_and_says_the_session_stays(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    (run,) = runs(w, s)
    text = w.runners.cancel(run["id"])
    assert w.hage.sessions.cancels == [("s-target", "req-1")]
    assert "session stays" in text
    assert runs(w, s)[0]["state"] == "cancelled"


def test_a_cancel_after_the_run_ended_changes_nothing(w):
    known(w, "s-target")
    s = add(w, PROMPT)
    w.timer.tick()
    end_turn(w, "s-target", final="ok")
    (run,) = runs(w, s)
    w.runners.cancel(run["id"])
    assert runs(w, s)[0]["state"] == "succeeded"


# -- message ---------------------------------------------------------------------------


def test_a_message_that_is_delivered_at_once_succeeds_at_once(w):
    s = add(w, MESSAGE)
    w.timer.tick()
    (sent,) = w.hage.messages.sent
    assert (sent["name"], sent["to"], sent["text"]) == ("schedule nightly", "docs", "hi")
    assert runs(w, s)[0]["sessionId"] == "s-docs"
    assert runs(w, s)[0]["state"] == "succeeded"


def test_a_held_message_ends_when_agent_messages_delivers_it(w):
    w.hage.messages.next_delivery = "held"
    s = add(w, MESSAGE)
    w.timer.tick()
    assert runs(w, s)[0]["state"] == "running"
    w.hage.messages.items["m-1"]["delivery"] = "delivered"
    w.runners.sweep()
    assert runs(w, s)[0]["state"] == "succeeded"


def test_a_held_message_that_fails_fails_the_run(w):
    w.hage.messages.next_delivery = "held"
    s = add(w, MESSAGE)
    w.timer.tick()
    w.hage.messages.items["m-1"].update(delivery="failed", why="the recipient was forgotten")
    w.runners.sweep()
    (run,) = runs(w, s)
    assert (run["state"], run["error"]) == ("failed", "the recipient was forgotten")


def test_a_held_message_whose_state_cannot_be_read_for_the_limit_fails_with_the_reason(w):
    w.hage.messages.next_delivery = "held"
    s = add(w, MESSAGE)
    w.timer.tick()

    def broken(_):
        raise RuntimeError("agent-messages is down")

    w.hage.messages.state = broken
    w.runners.sweep()
    w.clock.now += MESSAGE_STATE_LIMIT - 1
    w.runners.sweep()
    assert runs(w, s)[0]["state"] == "running"
    w.clock.now += 1
    w.runners.sweep()
    (run,) = runs(w, s)
    assert (run["state"], run["error"]) == (
        "failed",
        "could not read the message's delivery state for 10 min: agent-messages is down",
    )


def test_a_readable_message_state_restarts_the_limit_clock(w):
    w.hage.messages.next_delivery = "held"
    s = add(w, MESSAGE)
    w.timer.tick()
    good = w.hage.messages.state

    def broken(_):
        raise RuntimeError("agent-messages is down")

    w.hage.messages.state = broken
    w.runners.sweep()
    w.clock.now += MESSAGE_STATE_LIMIT - 1
    w.hage.messages.state = good
    w.runners.sweep()
    w.hage.messages.state = broken
    w.clock.now += 1
    w.runners.sweep()
    assert runs(w, s)[0]["state"] == "running"


def test_cancelling_a_message_run_says_the_message_stays_and_the_run_keeps_going(w):
    w.hage.messages.next_delivery = "held"
    s = add(w, MESSAGE)
    w.timer.tick()
    text = w.runners.cancel(runs(w, s)[0]["id"])
    assert w.hage.messages.discarded == []
    assert "stays" in text and "Discard" in text
    assert runs(w, s)[0]["state"] == "running"


# -- command ---------------------------------------------------------------------------


def command(tmp_path, script: str, **extra) -> dict:
    return {"kind": "command", "command": script, "cwd": str(tmp_path), **extra}


def test_a_command_runs_in_the_login_shell_with_its_env_and_writes_its_output(w, tmp_path):
    s = add(w, command(tmp_path, 'echo "$FOO $HAGE_SCHEDULE_ID $HAGE_RUN_ID"', env={"FOO": "bar"}))
    w.timer.tick()
    assert wait_for(lambda: runs(w, s)[0]["state"] != "running")
    (run,) = runs(w, s)
    assert (run["state"], run["exitCode"]) == ("succeeded", 0)
    text = open(run["outputPath"]).read()
    assert text.strip() == f"bar {s['id']} {run['id']}"


def test_a_command_that_exits_non_zero_fails_with_its_exit_code(w, tmp_path):
    s = add(w, command(tmp_path, "exit 3"))
    w.timer.tick()
    assert wait_for(lambda: runs(w, s)[0]["state"] != "running")
    (run,) = runs(w, s)
    assert (run["state"], run["exitCode"]) == ("failed", 3)


def test_a_command_over_its_timeout_is_killed_and_fails(tmp_path):
    world = build(tmp_path, command_timeout=1)
    try:
        s = add(world, command(tmp_path, "sleep 30"))
        world.timer.tick()
        assert wait_for(lambda: runs(world, s)[0]["state"] != "running", 20)
        (run,) = runs(world, s)
        assert (run["state"], run["error"]) == ("failed", "timed out after 1 s")
    finally:
        world.close()


def test_cancelling_a_command_kills_it_and_its_run_is_cancelled(w, tmp_path):
    s = add(w, command(tmp_path, "sleep 30"))
    w.timer.tick()
    text = w.runners.cancel(runs(w, s)[0]["id"])
    assert "output so far stays" in text
    assert wait_for(lambda: runs(w, s)[0]["state"] != "running", 10)
    assert runs(w, s)[0]["state"] == "cancelled"


def test_stopping_the_daemon_kills_a_running_command(w, tmp_path):
    s = add(w, command(tmp_path, "sleep 30"))
    w.timer.tick()
    w.runners.stop()
    assert wait_for(lambda: runs(w, s)[0]["state"] != "running", 10)
    assert runs(w, s)[0]["state"] == "interrupted"


def test_a_command_that_cannot_start_fails_its_run_and_leaves_no_command_entry(w, tmp_path):
    s = add(w, command(tmp_path / "gone", "true"))
    w.timer.tick()
    (run,) = runs(w, s)
    assert run["state"] == "failed" and "cannot start the command" in run["error"]
    assert w.runners._commands == set()


@pytest.mark.parametrize("end", ["cancel", "stop"])
def test_a_command_ended_before_it_starts_is_killed_when_it_starts(tmp_path, end):
    ended: list[CommandRun] = []
    cmd = CommandRun(
        argv=["/bin/sh", "-c", "sleep 30"],
        cwd=str(tmp_path),
        env={},
        output=tmp_path / "out.log",
        timeout=60,
        on_end=ended.append,
    )
    getattr(cmd, end)()
    cmd.start()
    assert cmd.wait(10)
    assert (ended, cmd.exit_code) == ([cmd], -signal.SIGTERM)


@THREAD_ERRORS_FAIL
@pytest.mark.parametrize("paused_in", ["popen", "watcher start"])
def test_wait_during_a_start_holds_until_the_command_has_ended(tmp_path, monkeypatch, paused_in):
    ended: list[CommandRun] = []
    cmd = CommandRun(
        argv=["/bin/sh", "-c", "exit 0"],
        cwd=str(tmp_path),
        env={},
        output=tmp_path / "out.log",
        timeout=60,
        on_end=ended.append,
    )
    starter = threading.Thread(target=cmd.start)
    paused, release = threading.Event(), threading.Event()

    def pause() -> None:
        paused.set()
        assert release.wait(10)

    if paused_in == "popen":
        real_popen = command_module.subprocess.Popen

        def popen(*args, **kwargs):
            pause()
            return real_popen(*args, **kwargs)

        monkeypatch.setattr(command_module.subprocess, "Popen", popen)
    else:

        class Thread(threading.Thread):
            def start(self) -> None:
                if self._target == cmd._watch:
                    pause()
                super().start()

        monkeypatch.setattr(command_module.threading, "Thread", Thread)
    starter.start()
    assert paused.wait(10)
    try:
        assert not cmd.wait(0.2)
        assert ended == []
    finally:
        release.set()
    assert cmd.wait(10)
    assert ended == [cmd]
    starter.join(10)
    assert not starter.is_alive()


def test_the_output_keeps_the_first_and_the_last_bytes_and_says_what_it_left_out(tmp_path):
    path = tmp_path / "out.log"
    out = Output(path, head=10, tail=10, cap=20)
    for _ in range(20):
        out.write(b"0123456789")
    out.close()
    data = path.read_bytes()
    assert data.startswith(b"0123456789")
    assert data.endswith(b"0123456789")
    assert b"not shown" in data
    assert len(data) < 200


def test_the_stored_output_never_exceeds_one_mib_and_keeps_its_first_and_last_512_kib(tmp_path):
    path = tmp_path / "out.log"
    out = Output(path)
    raw = b""
    for i in range(40):
        chunk = bytes([65 + i % 26]) * 65536
        raw += chunk
        out.write(chunk)
        assert path.stat().st_size <= 1024 * 1024
    out.close()
    data = path.read_bytes()
    assert data[: 512 * 1024] == raw[: 512 * 1024]
    assert data.endswith(raw[-(512 * 1024 - 64) :])


def test_a_command_is_killed_ten_seconds_after_its_term():
    assert KILL_AFTER == 10.0


def test_a_held_message_has_no_run_timeout(tmp_path):
    world = build(tmp_path, agent_timeout=60)
    known(world, "s-docs", name="docs")
    try:
        world.hage.messages.next_delivery = "held"
        s = add(world, MESSAGE)
        world.timer.tick()
        world.clock.now += 3600
        world.runners.sweep()
        assert runs(world, s)[0]["state"] == "running"
    finally:
        world.close()


def test_a_message_poll_that_raises_does_not_stop_the_sweep_for_other_runs(tmp_path):
    world = build(tmp_path, agent_timeout=60)
    known(world, "s-docs", name="docs")
    known(world, "s-target")
    try:
        world.hage.messages.next_delivery = "held"
        add(world, MESSAGE)
        slow = add(world, PROMPT, name="slow")
        world.timer.tick()

        def broken(_):
            raise RuntimeError("agent-messages is down")

        world.hage.messages.state = broken
        world.clock.now += 3600
        world.runners.sweep()
        (run,) = runs(world, slow)
        assert (run["state"], run["error"]) == ("failed", "timed out after 1 min")
    finally:
        world.close()
