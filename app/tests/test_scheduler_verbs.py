"""The scheduler's verbs (#714) at the `Verbs` seam: a fake hage with a fake clock, the real
store, timer and runners. A verb is called with the caller's session id, or None for the human."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from scheduler_fakes import (
    ID,
    NOW,
    THREAD_ERRORS_FAIL,
    Clock,
    FakeHage,
    build_world,
    seeded_sessions,
    wait_until_ended,
)

from hage.extension_api import Call
from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler.command import whole_chars
from hage.extensions.scheduler.runners import Runners
from hage.extensions.scheduler.store import Store
from hage.extensions.scheduler.timer import Timer
from hage.extensions.scheduler.verbs import INTERNAL, Refused, Verbs

pytestmark = THREAD_ERRORS_FAIL


@pytest.fixture
def w(tmp_path):
    world = build_world(tmp_path, delivery="held")
    yield world
    world.close()


def prompt_spec(name: str | None = "nightly", session: str = "alpha", text: str = "go") -> dict:
    spec = {
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {"kind": "prompt", "session": session, "text": text},
    }
    return {**spec, **({"name": name} if name else {})}


def message_spec(name: str = "ping", to: str = "alpha") -> dict:
    return {
        "name": name,
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {"kind": "message", "to": to, "text": "hi"},
    }


def command_spec(name: str = "tidy", command: str = "echo hi", cwd: str = "/tmp") -> dict:
    return {
        "name": name,
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {"kind": "command", "command": command, "cwd": cwd, "env": {}},
    }


# -- add, ls, show ---------------------------------------------------------------


def test_add_refuses_a_session_field_for_a_prompt_to_an_existing_session(w):
    spec = prompt_spec()
    spec["action"]["model"] = "gpt-other"
    with pytest.raises(Refused, match="only a prompt to a schedule session has --agent"):
        w.verbs.add(None, spec)
    assert w.store.list() == []


def test_a_prompt_added_by_the_human_is_read_back_by_id_and_by_name(w):
    s = w.verbs.add(None, prompt_spec())
    assert (s["action"]["kind"], s["action"]["target"], s["action"]["sessionId"]) == (
        "prompt",
        "existing",
        "s-alpha",
    )
    assert s["madeBy"]["kind"] == "human"
    assert w.verbs.show(None, s["id"])["id"] == s["id"]
    assert w.verbs.show(None, "NIGHTLY")["id"] == s["id"]


def test_a_schedule_with_no_name_gets_one_from_its_action(w):
    s = w.verbs.add(None, {**prompt_spec(name=None)})
    assert s["name"] == "prompt alpha every 1h"


def test_ls_lists_active_schedules_with_their_next_fire_and_state(w):
    w.verbs.add(None, prompt_spec())
    rows = w.verbs.ls(None)
    assert [r["name"] for r in rows] == ["nightly"]
    assert rows[0]["state"] == "active"
    assert rows[0]["next"] > NOW


def test_ls_done_and_all_filters(w):
    s = w.verbs.add(None, prompt_spec())
    w.verbs.add(None, message_spec())
    w.store.finish(s["id"], "ended")
    assert [r["name"] for r in w.verbs.ls(None, "done")] == ["nightly"]
    assert [r["name"] for r in w.verbs.ls(None, "active")] == ["ping"]
    assert len(w.verbs.ls(None, "all")) == 2


def test_a_name_taken_is_refused(w):
    w.verbs.add(None, prompt_spec())
    with pytest.raises(Refused, match="already"):
        w.verbs.add(None, prompt_spec())


def test_an_interval_under_a_minute_is_refused_with_the_reason(w):
    spec = prompt_spec()
    spec["when"]["every"] = 30
    with pytest.raises(Refused, match="60"):
        w.verbs.add(None, spec)


def test_an_unknown_session_is_refused(w):
    with pytest.raises(Refused, match="no session"):
        w.verbs.add(None, prompt_spec(session="nobody"))


def test_a_command_whose_cwd_is_missing_is_refused(w):
    with pytest.raises(Refused, match="does not exist"):
        w.verbs.add(None, command_spec(cwd="/no/such/folder/714"))


def test_an_unknown_schedule_is_refused(w):
    with pytest.raises(Refused, match="no schedule"):
        w.verbs.show(None, "ghost")


# -- run now, runs, run ---------------------------------------------------------


def test_run_now_starts_a_run_at_once_and_runs_lists_it(w):
    s = w.verbs.add(None, prompt_spec())
    run = w.verbs.run_now(None, "nightly")
    assert (run["trigger"], run["state"]) == ("runNow", "running")
    assert w.hage.sessions.prompts[0]["text"] == "go"
    assert [r["id"] for r in w.verbs.runs(None, s["id"])] == [run["id"]]


def test_run_now_is_refused_while_a_run_of_the_schedule_is_in_progress(w):
    w.verbs.add(None, prompt_spec())
    w.verbs.run_now(None, "nightly")
    with pytest.raises(Refused, match="in progress"):
        w.verbs.run_now(None, "nightly")


def test_run_now_is_refused_above_the_cap_and_does_not_wait(tmp_path):
    world = build_world(tmp_path, delivery="held", maxRuns=1)
    try:
        world.verbs.add(None, prompt_spec("one"))
        world.verbs.add(None, prompt_spec("two", session="alpha"))
        world.verbs.run_now(None, "one")
        with pytest.raises(Refused, match="most scheduled runs"):
            world.verbs.run_now(None, "two")
        assert world.verbs.runs(None, "two") == []
    finally:
        world.close()


def test_run_now_is_refused_while_schedules_are_off(w):
    w.verbs.add(None, prompt_spec())
    w.verbs.switch(None, False)
    with pytest.raises(Refused, match="switch is off"):
        w.verbs.run_now(None, "nightly")
    assert w.hage.sessions.prompts == []


def test_run_now_starts_a_run_of_a_done_schedule(w):
    s = w.verbs.add(None, prompt_spec())
    w.store.finish(s["id"], "ended")
    run = w.verbs.run_now(None, "nightly")
    assert (run["trigger"], run["state"]) == ("runNow", "running")
    assert len(w.hage.sessions.prompts) == 1


def test_run_now_waits_in_the_grace_window_while_the_target_session_has_a_turn(w):
    w.verbs.add(None, prompt_spec())
    w.timer.tick()
    w.hage.sessions.turns["s-alpha"] = {"requestId": "other"}
    run = w.verbs.run_now(None, "nightly")
    assert (run["state"], run["reason"]) == ("waiting", "target busy")
    w.hage.sessions.turns.pop("s-alpha")
    w.timer.tick()
    assert w.verbs.run(None, run["id"])["state"] == "running"


def test_run_shows_a_finished_command_run_and_its_output(w):
    w.verbs.add(None, command_spec())
    run = w.verbs.run_now(None, "tidy")
    wait_until_ended(w, run["id"])
    shown = w.verbs.run(None, run["id"])
    assert shown["state"] == "succeeded"
    assert shown["output"].strip() == "hi"


def test_closing_the_world_waits_for_a_command_run_that_writes_its_end(tmp_path):
    w = build_world(tmp_path, delivery="held")
    get, wrote, failed = w.store.get, threading.Event(), []

    def slow_get(schedule_id):
        if threading.current_thread() is threading.main_thread():
            return get(schedule_id)
        time.sleep(0.3)
        try:
            return get(schedule_id)
        except Exception as e:
            failed.append(e)
            raise
        finally:
            wrote.set()

    w.store.get = slow_get
    w.verbs.add(None, command_spec())
    run = w.verbs.run_now(None, "tidy")
    wait_until_ended(w, run["id"])
    w.close()
    assert wrote.wait(5)
    assert failed == []


def _follow_to_end(w, run_id: str, cursor: dict | None = None) -> tuple[str, dict]:
    """Call the follow step as the CLI does, until it is done: the text it streamed, and the
    last step."""
    text = ""
    for _ in range(2000):
        step = w.verbs.follow(None, run_id, cursor)
        text += step["text"]
        if step["done"]:
            return text, step
        cursor = step["cursor"]
        time.sleep(0.01)
    raise AssertionError("the run did not end")


def wait_until_ended(w, run_id: str) -> None:
    for _ in range(2000):
        if w.verbs.run(None, run_id)["state"] not in ("waiting", "running"):
            return
        time.sleep(0.01)
    raise AssertionError("the run did not end")


def test_follow_gives_a_finished_command_its_whole_output_and_is_done(w):
    w.verbs.add(None, command_spec())
    run = w.verbs.run_now(None, "tidy")
    text, last = _follow_to_end(w, run["id"])
    assert text == "hi\n"
    assert last["done"] and last["cursor"] is None
    assert last["run"]["state"] == "succeeded"


def test_follow_streams_what_a_running_command_writes_then_the_rest(w, tmp_path):
    gate = tmp_path / "gate"
    script = f"echo one; while [ ! -f {gate} ]; do sleep 0.05; done; echo two"
    w.verbs.add(None, command_spec(command=script))
    run = w.verbs.run_now(None, "tidy")
    cursor, seen = None, ""
    for _ in range(400):
        step = w.verbs.follow(None, run["id"], cursor)
        seen += step["text"]
        cursor = step["cursor"]
        if seen.startswith("one"):
            break
        time.sleep(0.02)
    assert seen == "one\n"
    assert not step["done"]
    gate.touch()
    text, last = _follow_to_end(w, run["id"], cursor)
    assert seen + text == "one\ntwo\n"
    assert last["done"]


def test_follow_of_an_agent_run_waits_until_it_ends_with_no_text(w):
    w.verbs.add(None, prompt_spec())
    run = w.verbs.run_now(None, "nightly")
    step = w.verbs.follow(None, run["id"])
    assert step["text"] == ""
    assert not step["done"] and step["cursor"] == {"offset": 0, "over": False}


def test_follow_says_what_is_kept_when_the_output_passed_one_mib(w):
    w.verbs.add(None, command_spec(command="head -c 1100000 /dev/zero | tr '\\0' a"))
    run = w.verbs.run_now(None, "tidy")
    wait_until_ended(w, run["id"])
    text, last = _follow_to_end(w, run["id"])
    assert text.startswith("[the output passed 1 MiB")
    assert "aaaa" not in text
    assert last["done"]


def test_whole_chars_leaves_a_partial_character_for_the_next_step():
    data = "é€😀".encode()
    for cut in range(len(data) + 1):
        part = data[:cut]
        n = whole_chars(part)
        part[:n].decode()
        assert len(part) - n < 4
    assert whole_chars("€".encode()[:2]) == 0
    assert whole_chars("€".encode()) == 3
    assert whole_chars(b"ab") == 2


def test_run_of_an_unknown_id_is_refused(w):
    with pytest.raises(Refused, match="no run"):
        w.verbs.run(None, "r-zzz-9")


# -- cancel ---------------------------------------------------------------------


def test_cancel_stops_a_prompt_run_through_the_runner_and_says_the_session_stays(w):
    w.verbs.add(None, prompt_spec())
    run = w.verbs.run_now(None, "nightly")
    text = w.verbs.cancel(None, run["id"])
    assert "session stays" in text
    assert w.hage.sessions.cancels == [("s-alpha", "req-1")]
    assert w.store.run(run["id"])["state"] == "cancelled"


def test_cancel_of_a_held_message_says_the_message_stays(w):
    w.verbs.add(None, message_spec())
    w.hage.messages.next_delivery = "held"
    run = w.verbs.run_now(None, "ping")
    assert "stays" in w.verbs.cancel(None, run["id"])
    assert w.hage.messages.items["m-1"]["delivery"] == "held"


def test_cancel_of_an_unknown_run_is_refused(w):
    with pytest.raises(Refused, match="no run"):
        w.verbs.cancel(None, "r-zzz-9")


# -- delete, pause, resume, rename, edit ------------------------------------------


def test_delete_cancels_the_run_in_progress_first_and_says_what_stays(w):
    s = w.verbs.add(None, prompt_spec())
    run = w.verbs.run_now(None, "nightly")
    text = w.verbs.delete(None, "nightly")
    assert "stays" in text
    assert w.hage.sessions.cancels == [("s-alpha", "req-1")]
    assert w.store.get(s["id"]) is None
    assert w.store.run(run["id"]) is None


def test_delete_works_on_a_done_schedule(w):
    s = w.verbs.add(None, prompt_spec())
    w.store.finish(s["id"], "ended")
    w.verbs.delete(None, s["id"])
    assert w.store.get(s["id"]) is None


def test_pause_and_resume_by_the_human(w):
    s = w.verbs.add(None, prompt_spec())
    paused = w.verbs.pause(None, "nightly", reason="holiday")
    assert paused["paused"]["reason"] == "holiday"
    assert paused["paused"]["by"]["kind"] == "human"
    assert w.verbs.resume(None, s["id"])["paused"] is None


def test_rename_changes_the_name(w):
    s = w.verbs.add(None, prompt_spec())
    assert w.verbs.rename(None, s["id"], "  morning  run ")["name"] == "morning run"


def test_edit_changes_the_text_the_timeout_and_the_when(w):
    s = w.verbs.add(None, prompt_spec())
    edited = w.verbs.edit(
        None,
        "nightly",
        {"text": "again", "timeout": 600, "when": {"every": 7200}},
    )
    assert edited["action"]["text"] == "again"
    assert edited["timeout"] == 600
    assert edited["when"]["every"] == 7200
    assert w.store.get(s["id"])["anchor"] == s["anchor"]


def test_edit_of_a_command_cwd_that_is_missing_is_refused(w):
    w.verbs.add(None, command_spec())
    with pytest.raises(Refused, match="does not exist"):
        w.verbs.edit(None, "tidy", {"cwd": "/no/such/folder/714"})


# -- the switch -------------------------------------------------------------------


def test_the_switch_is_the_humans_and_turning_it_off_keeps_a_run_going(w):
    w.verbs.add(None, prompt_spec())
    run = w.verbs.run_now(None, "nightly")
    w.verbs.switch(None, False)
    assert w.store.schedules_on() is False
    assert w.store.run(run["id"])["state"] == "running"
    assert w.verbs.switch(None, True)["on"] is True


# -- agent callers -----------------------------------------------------------------


def test_an_agent_adds_a_message_schedule_it_owns(w):
    s = w.verbs.add("s-agent", message_spec(to="alpha"))
    assert s["owner"] == {"kind": "session", "id": "s-agent"}
    assert s["madeBy"] == {"kind": "session", "id": "s-agent"}


def test_an_agent_without_drive_cannot_add_a_prompt(tmp_path):
    world = build_world(tmp_path, delivery="held", access={"drive": False})
    try:
        with pytest.raises(Refused, match="Drive is off"):
            world.verbs.add("s-agent", prompt_spec(session="alpha"))
    finally:
        world.close()


def test_an_agent_cannot_prompt_its_own_session(w):
    with pytest.raises(Refused, match="own session"):
        w.verbs.add("s-agent", prompt_spec(session="me"))


def test_an_agent_cannot_add_a_command_schedule(w):
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.add("s-agent", command_spec())


def test_a_session_a_schedule_spawned_cannot_add_a_schedule(w):
    with pytest.raises(Refused, match="cannot make schedules"):
        w.verbs.add("s-spawn", message_spec())


def test_an_agent_can_pause_a_command_schedule_but_not_resume_it_or_run_it(w):
    s = w.verbs.add(None, command_spec())
    paused = w.verbs.pause("s-agent", "tidy", reason="stop it")
    assert paused["paused"]["by"]["id"] == "s-agent"
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.resume("s-agent", s["id"])
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.run_now("s-agent", "tidy")


def test_an_agent_cannot_delete_rename_or_cancel_a_command_schedule(w):
    w.verbs.add(None, command_spec())
    run = w.verbs.run_now(None, "tidy")
    wait_until_ended(w, run["id"])
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.delete("s-agent", "tidy")
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.rename("s-agent", "tidy", "other")
    with pytest.raises(Refused, match="never allowed"):
        w.verbs.cancel("s-agent", run["id"])


def test_an_agent_reads_schedules_and_runs(w):
    w.verbs.add(None, prompt_spec())
    assert [r["name"] for r in w.verbs.ls("s-agent")] == ["nightly"]
    assert w.verbs.show("s-agent", "nightly")["name"] == "nightly"


def spawn_spec(mode: str | None = None, target: str = "new", **action) -> dict:
    """A prompt to a schedule session (a new one for each run, or a kept one)."""
    a = {"kind": "prompt", "target": target, "agent": "fake", "cwd": "/tmp", "text": "do it"}
    return {
        "name": "helper",
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {**a, **({"mode": mode} if mode else {}), **action},
    }


def test_an_agent_cannot_name_a_bypass_mode_for_a_schedule_session(w):
    with pytest.raises(Refused, match="bypass"):
        w.verbs.add("s-agent", spawn_spec(mode="bypassPermissions"))


def test_the_human_may_name_a_bypass_mode_for_a_schedule_session(w):
    made = w.verbs.add(None, spawn_spec(mode="bypassPermissions"))
    assert made["action"]["mode"] == "bypassPermissions"


def test_a_mode_the_agent_does_not_have_is_refused(w):
    with pytest.raises(Refused, match="has no mode 'plan'; it offers: "):
        w.verbs.add(None, spawn_spec(mode="plan"))


def test_an_empty_mode_is_the_agents_default_as_a_session_create_is(w):
    spec = spawn_spec()
    spec["action"]["mode"] = ""
    made = w.verbs.add(None, spec)
    assert made["action"]["mode"] is None


@pytest.mark.parametrize("target", ["new", "kept"])
def test_an_empty_session_field_on_add_is_not_set_for_a_new_or_kept_session(w, target):
    made = w.verbs.add(
        None,
        spawn_spec(target=target, model="", effort="", mode="", sessionName="", forkOf=""),
    )
    action = made["action"]
    assert (action["model"], action["effort"], action["mode"], action["sessionName"]) == (
        None,
        None,
        None,
        None,
    )
    assert action["forkOf"] is None


def test_an_empty_session_field_on_add_to_an_existing_session_is_not_set(w):
    spec = prompt_spec()
    spec["action"].update(model="", effort="", mode="", forkOf="", sessionName="")
    made = w.verbs.add(None, spec)
    action = made["action"]
    assert (action["target"], action["sessionId"]) == ("existing", "s-alpha")
    assert (action["model"], action["effort"], action["mode"], action["forkOf"]) == (
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize("target", ["new", "kept"])
def test_an_empty_session_field_on_edit_clears_it_for_a_new_or_kept_session(w, target):
    w.verbs.add(None, spawn_spec(target=target, model="m1", effort="high"))
    changed = w.verbs.edit(None, "helper", {"model": "", "effort": ""})
    assert (changed["action"]["model"], changed["action"]["effort"]) == (None, None)


def test_an_empty_session_field_on_edit_of_an_existing_session_is_not_set(w):
    w.verbs.add(None, prompt_spec())
    changed = w.verbs.edit(None, "nightly", {"model": "", "effort": "", "mode": ""})
    assert changed["action"]["sessionId"] == "s-alpha"
    assert (changed["action"]["model"], changed["action"]["mode"]) == (None, None)


def test_an_empty_end_on_edit_of_an_existing_session_is_not_set(w):
    w.verbs.add(None, prompt_spec())
    changed = w.verbs.edit(None, "nightly", {"end": ""})
    assert changed["action"]["sessionId"] == "s-alpha"


@pytest.mark.parametrize("target", ["new", "kept"])
def test_an_empty_end_on_edit_is_forget_for_a_new_or_kept_session(w, target):
    w.verbs.add(None, spawn_spec(target=target, end="archive"))
    changed = w.verbs.edit(None, "helper", {"end": ""})
    assert changed["action"]["end"] == "forget"


def test_a_new_session_prompt_stores_its_agent_folder_end_and_no_session(w):
    made = w.verbs.add(None, spawn_spec(end="archive"))
    action = made["action"]
    assert action == {
        "kind": "prompt",
        "target": "new",
        "text": "do it",
        "end": "archive",
        "agent": "fake",
        "cwd": "/tmp",
        "model": None,
        "effort": None,
        "mode": None,
        "sessionName": None,
        "forkOf": None,
        "sessionId": None,
    }


def test_a_spawn_spec_is_a_prompt_to_a_new_session(w):
    spec = spawn_spec()
    spec["action"] = {"kind": "spawn", "agent": "fake", "cwd": "/tmp", "prompt": "do it"}
    made = w.verbs.add(None, spec)
    assert (made["action"]["kind"], made["action"]["target"], made["action"]["text"]) == (
        "prompt",
        "new",
        "do it",
    )


def test_an_edit_changes_a_schedule_session_agent_model_effort_mode_fork_and_end(w):
    w.hage.agents._adapters["other"] = SimpleNamespace(modes=("plan", "auto"), default_mode="auto")
    w.verbs.add(None, spawn_spec())
    changed = w.verbs.edit(
        None,
        "helper",
        {
            "agent": "other",
            "model": "m2",
            "effort": "high",
            "mode": "plan",
            "fork": "alpha",
            "end": "archive",
        },
    )
    action = changed["action"]
    assert (action["agent"], action["model"], action["effort"]) == ("other", "m2", "high")
    assert (action["mode"], action["forkOf"], action["end"]) == ("plan", "s-alpha", "archive")


def test_an_edit_of_a_schedule_session_field_on_an_existing_session_is_refused(w):
    w.verbs.add(None, prompt_spec())
    with pytest.raises(Refused, match="schedule session"):
        w.verbs.edit(None, "nightly", {"model": "m2"})


def test_a_kept_session_refuses_a_new_agent_once_it_has_started(w):
    made = w.verbs.add(None, spawn_spec(target="kept"))
    w.store.attach_session(made["id"], "s-kept1")
    with pytest.raises(Refused, match="kept session is started"):
        w.verbs.edit(None, "helper", {"agent": "other"})


def test_an_agent_cannot_edit_a_schedule_session_to_a_bypass_mode(w):
    w.verbs.add(None, spawn_spec())
    with pytest.raises(Refused, match="bypass"):
        w.verbs.edit("s-agent", "helper", {"mode": "bypassPermissions"})


def test_a_verb_called_from_a_socket_client_is_refused(w):
    with pytest.raises(Refused, match="hage schedule"):
        w.verbs.call("add", {"spec": prompt_spec()}, Call("cli"))


# -- the owner (#169): the human sets any owner; an agent owns only its own session ----------


def _task_stub(world) -> None:
    tasks = {"t_release": {"taskId": "t_release", "name": "Release 0.9"}}
    world.hage.tasks = SimpleNamespace(
        get=lambda handle: next(
            (t for t in tasks.values() if handle in (t["taskId"], t["name"])), None
        )
    )


def test_the_human_adds_a_schedule_owned_by_a_task(w):
    _task_stub(w)
    s = w.verbs.add(None, {**prompt_spec(), "owner": {"kind": "task", "id": "Release 0.9"}})
    assert s["owner"] == {"kind": "task", "id": "t_release"}


def test_the_human_adds_a_schedule_owned_by_a_session_by_its_handle(w):
    s = w.verbs.add(None, {**prompt_spec(), "owner": {"kind": "session", "id": "alpha"}})
    assert s["owner"] == {"kind": "session", "id": "s-alpha"}


def test_an_owner_that_does_not_exist_is_refused(w):
    _task_stub(w)
    with pytest.raises(Refused, match="no task .nope."):
        w.verbs.add(None, {**prompt_spec(), "owner": {"kind": "task", "id": "nope"}})
    with pytest.raises(Refused, match="no session"):
        w.verbs.add(None, {**prompt_spec(), "owner": {"kind": "session", "id": "nope"}})


def test_an_agent_adds_a_schedule_owned_by_its_own_session_only(w):
    s = w.verbs.add("s-agent", {**message_spec(), "owner": {"kind": "session", "id": "me"}})
    assert s["owner"] == {"kind": "session", "id": "s-agent"}
    with pytest.raises(Refused, match="only the human"):
        w.verbs.add("s-agent", {**message_spec(name="x"), "owner": {"kind": "global"}})
    with pytest.raises(Refused, match="only the human"):
        w.verbs.add(
            "s-agent", {**message_spec(name="y"), "owner": {"kind": "session", "id": "alpha"}}
        )


def test_the_human_edits_the_owner_and_an_agent_cannot(w):
    _task_stub(w)
    s = w.verbs.add(None, prompt_spec())
    edited = w.verbs.edit(None, s["id"], {"owner": {"kind": "task", "id": "t_release"}})
    assert edited["owner"] == {"kind": "task", "id": "t_release"}
    with pytest.raises(Refused, match="only the human"):
        w.verbs.edit("s-agent", s["id"], {"owner": {"kind": "global"}})


# -- a prompt target that can never take a prompt (#842) ------------------------


def test_a_prompt_to_a_session_that_can_never_take_one_is_refused_with_the_reason(w):
    w.hage.sessions.live["s-gone-log"] = {
        "id": "s-gone-log",
        "name": "old",
        "line": "old",
        "live": False,
        "resumable": False,
        "notResumableReason": "has nothing to resume: claude saved no conversation",
    }
    with pytest.raises(Refused, match="transcript|nothing to resume") as got:
        w.verbs.add(None, prompt_spec(session="old"))
    assert "cannot take a prompt" in got.value.text
    assert w.verbs.ls(None) == []


def test_a_prompt_to_a_session_live_in_a_terminal_is_accepted(w):
    w.hage.sessions.live["s-term"] = {
        "id": "s-term",
        "name": "term",
        "line": "term",
        "live": True,
        "resumable": False,
        "notResumableReason": "runs in a terminal",
    }
    s = w.verbs.add(None, prompt_spec(session="term"))
    assert s["action"]["sessionId"] == "s-term"


def test_a_prompt_to_a_driven_session_with_no_saved_conversation_is_accepted(w):
    w.hage.sessions.live["s-new"] = {
        "id": "s-new",
        "name": "new",
        "line": "new",
        "live": True,
        "resumable": False,
        "notResumableReason": "has nothing to resume: claude saved no conversation",
    }
    s = w.verbs.add(None, prompt_spec(session="new"))
    assert s["action"]["sessionId"] == "s-new"


def test_a_message_to_a_session_that_can_never_take_a_prompt_is_not_refused_here(w):
    w.hage.sessions.live["s-gone-log"] = {
        "id": "s-gone-log",
        "name": "old",
        "line": "old",
        "live": False,
        "resumable": False,
        "notResumableReason": "has nothing to resume: claude saved no conversation",
    }
    s = w.verbs.add(None, message_spec(to="old"))
    assert s["action"]["kind"] == "message"


def test_a_change_says_changed_and_a_read_does_not(tmp_path):
    clock = Clock()
    db = StateStore(tmp_path / "hage.db")
    store = Store(_StateView(db, ID), clock=clock)
    hage = FakeHage(tmp_path / "home", sessions=seeded_sessions(), delivery="held")
    runners = Runners(hage, store, clock=clock, command_timeout=60)
    said: list[str] = []
    timer = Timer(store, runners, clock=clock, changed=lambda: said.append("timer"))
    runners.attach(timer)
    verbs = Verbs(hage, store, timer, runners, changed=lambda: said.append("verb"))
    try:
        verbs.call("add", {"spec": message_spec("ping")}, INTERNAL)
        assert said == ["verb"]
        verbs.call("ls", {}, INTERNAL)
        verbs.call("show", {"schedule": "ping"}, INTERNAL)
        assert said == ["verb"]
        verbs.call("pause", {"schedule": "ping", "reason": "held"}, INTERNAL)
        assert said == ["verb", "verb"]
    finally:
        runners.stop()
        db.close()


# -- edit changes the target of a prompt or a message (#843) ----------------------


def _beta(w) -> None:
    w.hage.sessions.live["s-beta"] = {"id": "s-beta", "name": "beta", "line": "beta", "live": True}


def test_edit_moves_a_prompt_to_another_session_and_resets_the_failed_count(w):
    _beta(w)
    s = w.verbs.add(None, prompt_spec())
    w.store.bookkeep(s["id"], failedInRow=2)
    edited = w.verbs.edit(None, "nightly", {"session": "beta"})
    assert (edited["action"]["kind"], edited["action"]["sessionId"], edited["action"]["text"]) == (
        "prompt",
        "s-beta",
        "go",
    )
    assert w.store.get(s["id"])["failedInRow"] == 0


def test_edit_moves_a_message_to_another_session(w):
    _beta(w)
    s = w.verbs.add(None, message_spec(to="alpha"))
    w.store.bookkeep(s["id"], failedInRow=1)
    edited = w.verbs.edit(None, "ping", {"session": "s-beta"})
    assert edited["action"] == {"kind": "message", "to": "s-beta", "text": "hi"}
    assert w.store.get(s["id"])["failedInRow"] == 0


def test_an_edit_that_keeps_the_target_keeps_the_failed_count(w):
    s = w.verbs.add(None, prompt_spec())
    w.store.bookkeep(s["id"], failedInRow=2)
    w.verbs.edit(None, "nightly", {"session": "s-alpha", "text": "again"})
    assert w.store.get(s["id"])["failedInRow"] == 2


def test_an_edit_that_keeps_a_gone_target_is_not_refused(w):
    s = w.verbs.add(None, prompt_spec())
    del w.hage.sessions.live["s-alpha"]
    edited = w.verbs.edit(None, "nightly", {"name": "renamed", "session": "s-alpha"})
    assert edited["name"] == "renamed"
    assert edited["action"]["sessionId"] == "s-alpha"
    assert w.store.get(s["id"])["name"] == "renamed"


def test_an_edit_to_a_session_that_can_never_take_a_prompt_is_refused(w):
    _beta(w)
    w.hage.sessions.live["s-old"] = {
        "id": "s-old",
        "name": "old",
        "line": "old",
        "live": False,
        "resumable": False,
        "notResumableReason": "has nothing to resume: claude saved no conversation",
    }
    s = w.verbs.add(None, prompt_spec())
    with pytest.raises(Refused, match="cannot take a prompt") as got:
        w.verbs.edit(None, "nightly", {"session": "old"})
    assert "nothing to resume" in got.value.text
    assert w.store.get(s["id"])["action"]["sessionId"] == "s-alpha"


def test_an_edit_to_a_session_that_is_not_there_is_refused(w):
    s = w.verbs.add(None, prompt_spec())
    with pytest.raises(Refused, match="no session"):
        w.verbs.edit(None, "nightly", {"session": "nobody"})
    assert w.store.get(s["id"])["action"]["sessionId"] == "s-alpha"


def test_an_agent_without_drive_cannot_retarget_a_prompt(tmp_path):
    world = build_world(tmp_path, delivery="held", access={"drive": False})
    try:
        _beta(world)
        world.verbs.add(None, prompt_spec())
        with pytest.raises(Refused, match="Drive is off"):
            world.verbs.edit("s-agent", "nightly", {"session": "beta"})
    finally:
        world.close()


def test_an_agent_cannot_retarget_a_prompt_to_its_own_session(w):
    s = w.verbs.add(None, prompt_spec())
    with pytest.raises(Refused, match="own session"):
        w.verbs.edit("s-agent", "nightly", {"session": "me"})
    assert w.store.get(s["id"])["action"]["sessionId"] == "s-alpha"


def test_session_is_refused_for_a_spawn_or_a_command(w):
    w.verbs.add(None, command_spec())
    with pytest.raises(Refused, match="only a prompt or a message"):
        w.verbs.edit(None, "tidy", {"session": "alpha"})


def test_new_kept_forgets_the_started_kept_session_so_the_next_run_starts_a_new_one(w):
    made = w.verbs.add(None, spawn_spec(target="kept"))
    w.store.attach_session(made["id"], "s-kept1")
    changed = w.verbs.new_kept(None, "helper")
    assert (changed["action"]["sessionId"], changed["action"]["target"]) == (None, "kept")
    assert changed["updatedAt"] >= made["updatedAt"]


def test_new_kept_refuses_a_schedule_with_no_started_kept_session(w):
    w.verbs.add(None, spawn_spec())
    with pytest.raises(Refused, match="no started kept session"):
        w.verbs.new_kept(None, "helper")
