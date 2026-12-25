"""The schedules page's methods (#717): `overview` and `preview`, and the web flag on every verb.
The verbs run over the fake world of test_scheduler_verbs; the daemon's status is a fake socket
answer, as in test_scheduler_doctor."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from scheduler_fakes import ID, THREAD_ERRORS_FAIL, build_world
from test_scheduler_doctor import LAUNCHD, fake_daemon
from test_scheduler_verbs import message_spec

from hage import extension_host, update
from hage.agent_api import local_zone
from hage.extension_api import TurnEnded
from hage.extension_host import ExtensionHost, StateStore, _StateView
from hage.extensions.scheduler.runners import SETTLE_TRIES
from hage.extensions.scheduler.store import SETTLE_MAX_WAIT
from hage.extensions.scheduler.verbs import METHODS, Refused

pytestmark = THREAD_ERRORS_FAIL


@pytest.fixture
def world(tmp_path, paths):
    w = build_world(tmp_path, delivery="held", maxRuns=2, maxSpawned=3)
    peek_db = StateStore(tmp_path / "hage.db")
    w.hage.state = SimpleNamespace(peek=lambda: _StateView(peek_db, ID))
    w.hage.daemon_status = lambda: update.daemon_status(paths)
    yield w
    peek_db.close()
    w.close()


def test_overview_lists_active_paused_and_done_schedules_with_their_last_run(world):
    world.verbs.add(None, message_spec("active"))
    world.verbs.add(None, message_spec("paused"))
    world.verbs.pause(None, "paused", "held by a person")
    done = world.verbs.add(None, message_spec("done"))
    world.store.finish(done["id"], "ended")
    world.verbs.run_now(None, "active")

    rows = {s["name"]: s for s in world.verbs.overview()["schedules"]}

    assert set(rows) == {"active", "paused", "done"}
    assert rows["paused"]["state"] == "paused"
    assert rows["done"]["state"] == "done"
    assert rows["active"]["lastRun"]["trigger"] == "runNow"
    assert rows["done"]["lastRun"] is None
    assert rows["active"]["whenWords"] == "every 1h UTC"
    assert rows["active"]["actionWords"] == "message s-alpha"


def test_overview_switch_follows_off_and_on(world):
    assert world.verbs.overview()["switch"] is True
    world.verbs.switch(None, False)
    assert world.verbs.overview()["switch"] is False
    world.verbs.switch(None, True)
    assert world.verbs.overview()["switch"] is True


def test_overview_caps_show_the_running_runs_and_the_two_settings(world):
    world.verbs.add(None, message_spec("ping"))
    world.verbs.run_now(None, "ping")

    out = world.verbs.overview()

    assert out["caps"] == {"runs": {"running": 1, "max": 2}, "spawned": {"live": 1, "max": 3}}
    assert out["zone"] == local_zone()
    assert abs(out["now"] - time.time()) < 60


def test_kept_up_is_ok_under_a_supervisor_and_not_without_one(world, paths):
    assert world.verbs.overview()["keptUp"] == {"ok": True, "text": "no schedule is active"}

    world.verbs.add(None, message_spec())
    with fake_daemon(paths, supervisor=LAUNCHD):
        assert world.verbs.overview()["keptUp"] == {"ok": True, "text": "launchd com.example.hage"}
    kept = world.verbs.overview()["keptUp"]

    assert kept["ok"] is False
    assert "nothing fires" in kept["text"]


def test_preview_gives_five_increasing_times_for_an_interval_and_saves_nothing(world):
    before = time.time()

    p = world.verbs.preview({"kind": "interval", "every": 3600, "zone": "UTC"})

    assert p == {"words": "every 1h UTC", "times": p["times"], "error": None}
    assert len(p["times"]) == 5
    assert p["times"] == sorted(p["times"])
    assert p["times"][0] > before
    assert p["times"][1] - p["times"][0] == 3600
    assert world.store.list() == []


def test_preview_gives_one_time_for_a_once_schedule(world):
    at = time.time() + 7200

    p = world.verbs.preview({"kind": "once", "at": at, "zone": "UTC"})

    assert p["times"] == [at]
    assert p["words"].startswith("once at ")


def test_preview_refuses_an_interval_under_a_minute_with_the_reason(world):
    with pytest.raises(Refused) as e:
        world.verbs.preview({"kind": "interval", "every": 30, "zone": "UTC"})

    assert "every" in e.value.text
    assert "60" in e.value.text


def test_every_verb_and_the_page_methods_are_callable_from_hage_web(paths):
    host = ExtensionHost(paths, builtins=extension_host.BUILTINS)
    host.load()
    rpcs = host.current.loaded[ID].rpcs

    assert {"overview", "preview"} <= set(METHODS)
    assert set(METHODS) <= set(rpcs)
    assert all(rpcs[name].web for name in METHODS)


def test_a_verb_answer_on_the_wire_is_an_object():
    from hage.extensions.scheduler.daemon import Wire, _wire

    assert _wire({"id": "s-1"}) == {"id": "s-1"}
    assert _wire([{"id": "s-1"}]) == {"items": [{"id": "s-1"}]}
    assert _wire("Deleted schedule nightly.") == {"text": "Deleted schedule nightly."}
    assert Wire.model_validate(_wire({"id": "s-1"})).model_dump() == {"id": "s-1"}


def test_overview_reads_the_last_runs_by_sequence_not_every_run(world, monkeypatch):
    s = world.verbs.add(None, message_spec("ping"))
    for fire in range(12):
        world.store.record(s["id"], "clock", "succeeded", fireTime=float(fire))

    def every_run(*_args):
        raise AssertionError("the overview reads every run of a schedule")

    monkeypatch.setattr(world.store, "runs", every_run)
    row = world.verbs.overview()["schedules"][0]

    assert row["lastRun"]["fireTime"] == 11.0
    assert [r["fireTime"] for r in row["recentRuns"]] == [float(n) for n in range(2, 12)]


def test_the_overview_lists_each_agents_modes_with_the_default_first(world):
    world.hage.agents._adapters["codex"] = SimpleNamespace(
        modes=("auto", "default", "bypassPermissions"), default_mode="default"
    )
    agents = world.verbs.overview()["agents"]
    assert agents["codex"]["modes"] == ["default", "auto", "bypassPermissions"]
    assert agents["fake"]["default"] == "auto"


# -- the Needs you problem of a schedule (#842, ADR 0015) -------------------------


def _problem_of(world, name: str):
    return next(s for s in world.verbs.overview()["schedules"] if s["name"] == name)["problem"]


def _failed(world, sid: str, problem: str, error: str):
    world.clock.now += 10
    return world.store.record(sid, "clock", "failed", error=error, problem=problem)


def test_a_run_that_failed_for_its_target_raises_a_problem_with_the_run_as_its_fingerprint(world):
    s = world.verbs.add(None, message_spec("active"))
    run = _failed(
        world,
        s["id"],
        "target-unpromptable",
        "the session did not take the prompt: not-driven: nothing to resume",
    )
    problem = _problem_of(world, "active")
    assert problem["code"] == "target-unpromptable"
    assert problem["fingerprint"] == run["id"]
    assert (
        problem["text"]
        == "Schedule active did not run: the session did not take the prompt: not-driven: nothing to resume."
    )


def test_a_turn_that_only_fails_raises_no_problem(world):
    s = world.verbs.add(None, message_spec("active"))
    _failed(world, s["id"], None, "the turn ended with error")
    assert _problem_of(world, "active") is None


def test_a_later_success_clears_the_problem(world):
    s = world.verbs.add(None, message_spec("active"))
    _failed(world, s["id"], "target-unpromptable", "not driven")
    world.clock.now += 10
    world.store.record(s["id"], "clock", "succeeded")
    assert _problem_of(world, "active") is None


def test_an_edit_after_the_failed_run_clears_the_problem(world):
    s = world.verbs.add(None, message_spec("active"))
    _failed(world, s["id"], "target-unpromptable", "not driven")
    world.clock.now += 10
    world.verbs.rename(None, s["id"], "renamed")
    assert _problem_of(world, "renamed") is None


def test_a_human_pause_clears_the_problem_and_a_resume_keeps_it_cleared(world):
    s = world.verbs.add(None, message_spec("active"))
    _failed(world, s["id"], "target-unpromptable", "not driven")
    world.clock.now += 10
    world.verbs.pause(None, s["id"], "held")
    assert _problem_of(world, "active") is None
    world.clock.now += 10
    world.verbs.resume(None, s["id"])
    assert _problem_of(world, "active") is None


def test_a_schedule_paused_by_hage_after_failed_runs_raises_a_problem(world):
    s = world.verbs.add(None, message_spec("active"))
    world.clock.now += 10
    world.store.pause(s["id"], "failed 5 times", by={"kind": "hage"})
    problem = _problem_of(world, "active")
    assert problem["code"] == "paused-after-failures"
    assert problem["text"] == "Schedule active is paused: failed 5 times."


def test_a_gone_target_raises_a_problem_until_the_schedule_is_edited(world):
    s = world.verbs.add(None, message_spec("active"))
    _failed(world, s["id"], "target-gone", "the target session is gone")
    world.store.pause(s["id"], "target gone", by={"kind": "hage"})
    assert _problem_of(world, "active")["code"] == "target-gone"
    world.clock.now += 10
    world.verbs.edit(None, s["id"], {"text": "new text"})
    assert _problem_of(world, "active") is None


def test_a_session_hage_cannot_end_raises_a_problem_only_after_the_last_try(world, tmp_path):
    world.verbs.add(
        None,
        {
            "name": "helper",
            "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
            "action": {
                "kind": "prompt",
                "target": "new",
                "text": "do it",
                "agent": "fake",
                "cwd": str(tmp_path),
                "end": "forget",
            },
        },
    )
    world.timer.tick()
    world.clock.now += 3600
    world.timer.tick()
    world.runners.turn_ended(
        TurnEnded(
            sessionId="s-new1",
            source="extension",
            extension=ID,
            sender="schedule helper",
            ended="completed",
        )
    )
    world.hage.sessions.refuse_stop = "not-driven"
    for _ in range(SETTLE_TRIES - 1):
        world.runners.sweep()
        world.clock.now += SETTLE_MAX_WAIT
    assert _problem_of(world, "helper") is None
    world.runners.sweep()
    problem = _problem_of(world, "helper")
    assert problem["code"] == "session-not-stopped"
    assert problem["fingerprint"] == "settle:s-new1"
    assert problem["text"] == (
        "Schedule helper could not end session s-new1: it runs in a terminal or pane that hage"
        " does not drive. hage keeps trying."
    )
    world.hage.sessions.refuse_stop = None
    world.clock.now += SETTLE_MAX_WAIT
    world.runners.sweep()
    assert _problem_of(world, "helper") is None


def test_a_kept_session_that_is_gone_raises_its_own_problem_and_pauses_nothing(world):
    world.hage.sessions.live = {}
    made = world.verbs.add(
        None,
        {
            "name": "kept",
            "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
            "action": {
                "kind": "prompt",
                "target": "kept",
                "text": "go",
                "agent": "fake",
                "cwd": "/tmp",
            },
        },
    )
    world.store.attach_session(made["id"], "s-gone")
    world.clock.now += 3600
    world.timer.tick()
    world.clock.now += 10
    s = world.store.find("kept")
    assert s["paused"] is None
    assert _problem_of(world, "kept")["code"] == "kept-session-gone"
