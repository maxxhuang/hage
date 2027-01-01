"""The `hage schedule` command (#714): its words, its output and its declared access levels, at
the `run_command` seam over the verbs."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from scheduler_fakes import THREAD_ERRORS_FAIL, build_world
from tested_with import every_adapter

from hage.extension_api import CommandResult
from hage.extension_host import command_access, read_manifest
from hage.extensions.scheduler.cli import duration, run_command
from hage.extensions.scheduler.verbs import METHODS

pytestmark = THREAD_ERRORS_FAIL

BUILTIN = Path(__file__).resolve().parents[1] / "src" / "hage" / "extensions" / "scheduler"


@pytest.fixture
def w(tmp_path):
    world = build_world(tmp_path, delivery="held")
    yield world
    world.close()


def go(w, *argv: str, caller: str | None = None) -> CommandResult:
    return run_command(w.verbs, list(argv), caller)


def follow(w, *argv: str) -> CommandResult:
    """The loop `hage` runs for a streaming command: call again with each cursor, until none."""
    result = go(w, *argv)
    text = result.text
    while result.cursor is not None:
        time.sleep(0.01)
        result = run_command(w.verbs, list(argv), None, result.cursor)
        text += result.text
    return CommandResult(text=text, exit=result.exit)


def test_the_only_verb_entry_is_help():
    manifest = read_manifest(BUILTIN, "built-in")
    assert manifest.access_commands == {"schedule": {"help": "read"}}
    assert manifest.commands["schedule"] == "cli"


@pytest.mark.parametrize(
    ("argv", "level"),
    [
        (["ls"], "read"),
        (["show", "s"], "read"),
        (["runs", "s"], "read"),
        (["run", "r-1"], "read"),
        (["run", "r-1", "--follow"], "read"),
        (["run", "now", "s"], "drive"),
        (["add", "--every", "1h"], "talk"),
        (["edit", "s"], "drive"),
        (["rename", "s", "n"], "drive"),
        (["delete", "s"], "drive"),
        (["pause", "s"], "drive"),
        (["resume", "s"], "drive"),
        (["cancel", "r-1"], "drive"),
        (["ask-cancel", "s", "c"], "drive"),
        (["new-kept", "s"], "drive"),
        (["on"], "never"),
        (["off"], "never"),
        ([], "read"),
    ],
)
def test_each_verb_takes_the_level_of_its_method(argv, level):
    manifest = read_manifest(BUILTIN, "built-in")
    assert command_access(manifest, "schedule", argv)[0] == level


WORDS = {
    "add": "add",
    "ls": "ls",
    "show": "show",
    "edit": "edit",
    "rename": "rename",
    "delete": "delete",
    "pause": "pause",
    "resume": "resume",
    "run-now": "run now",
    "runs": "runs",
    "run": "run",
    "cancel": "cancel",
    "ask-cancel": "ask-cancel",
    "new-kept": "new-kept",
    "on": "on",
    "off": "off",
    "overview": "overview",
    "preview": "preview",
}


def test_each_verb_is_one_method_declared_at_its_level():
    manifest = read_manifest(BUILTIN, "built-in")
    assert set(METHODS) == set(WORDS) | {"follow"}
    assert set(manifest.access_methods) == set(METHODS)
    for method, words in WORDS.items():
        assert words.replace(" ", "-") == method


def test_the_follow_step_of_run_is_read_as_run_is():
    manifest = read_manifest(BUILTIN, "built-in")
    assert manifest.access_methods["follow"] == manifest.access_methods["run"] == "read"


@pytest.mark.parametrize(
    "seconds, text", [("1h", 3600), ("90s", 90), ("2d", 172800), ("30m", 1800)]
)
def test_a_duration_reads_its_unit(seconds, text):
    assert duration(seconds) == text


@pytest.mark.parametrize("bad", ["1x", "h", "", "1.5h"])
def test_a_duration_without_a_unit_is_a_usage_error(bad):
    with pytest.raises(ValueError):
        duration(bad)


def test_add_model_to_a_prompt_to_an_existing_session_is_exit_one(w):
    result = go(w, "add", "--every", "1h", "--prompt", "alpha", "--text", "go", "--model", "m")
    assert result.exit == 1
    assert result.text.startswith("only a prompt to a schedule session has --agent")
    assert w.store.list() == []


def test_add_a_prompt_every_hour_prints_the_new_schedule(w):
    result = go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    assert result.exit == 0
    assert "nightly" in result.text
    assert w.store.find("nightly")["action"]["sessionId"] == "s-alpha"


def test_add_at_a_wall_time_in_a_zone_stores_the_zone_and_the_instant(w):
    result = go(
        w,
        "add",
        "--name",
        "once",
        "--at",
        "2026-12-01 09:00",
        "--zone",
        "Europe/Berlin",
        "--message",
        "alpha",
        "--text",
        "hello",
    )
    assert result.exit == 0, result.text
    s = w.store.find("once")
    assert s["when"]["kind"] == "once" and s["when"]["zone"] == "Europe/Berlin"
    assert s["action"]["kind"] == "message"


def test_add_needs_exactly_one_action(w):
    result = go(w, "add", "--every", "1h", "--text", "go")
    assert result.exit == 2


def test_add_with_a_too_short_interval_says_the_minimum(w):
    result = go(w, "add", "--every", "30s", "--prompt", "alpha", "--text", "go")
    assert result.exit == 1
    assert "minute" in result.text


def test_add_a_command_needs_a_cwd_and_takes_env_pairs(w):
    result = go(
        w,
        "add",
        "--name",
        "tidy",
        "--every",
        "1h",
        "--command",
        "echo hi",
        "--cwd",
        "/tmp",
        "--env",
        "A=1",
    )
    assert result.exit == 0, result.text
    assert w.store.find("tidy")["action"]["env"] == {"A": "1"}


def test_ls_json_is_a_list_of_schedules(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    rows = json.loads(go(w, "ls", "--json").text)
    assert [r["name"] for r in rows] == ["nightly"]


def test_ls_without_schedules_says_so(w):
    assert "no schedules" in go(w, "ls").text


def test_show_json_has_the_schedule_and_its_state(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    shown = json.loads(go(w, "show", "nightly", "--json").text)
    assert shown["name"] == "nightly" and shown["state"] == "active"


def test_run_now_then_runs_then_run_with_follow(w):
    go(w, "add", "--name", "tidy", "--every", "1h", "--command", "echo hi", "--cwd", "/tmp")
    started = json.loads(go(w, "run", "now", "tidy", "--json").text)
    assert started["trigger"] == "runNow"
    listed = json.loads(go(w, "runs", "tidy", "--json").text)
    assert [r["id"] for r in listed] == [started["id"]]
    shown = follow(w, "run", started["id"], "--follow")
    assert shown.exit == 0
    assert shown.text.count("hi") == 1
    assert "schedule tidy" in shown.text and "[succeeded]" in shown.text


def test_run_follow_of_a_run_in_progress_streams_with_a_cursor(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    started = json.loads(go(w, "run", "now", "nightly", "--json").text)
    step = go(w, "run", started["id"], "--follow")
    assert step.text == "" and step.cursor == {"offset": 0, "over": False}


def test_run_follow_json_prints_the_run_with_its_output_once_it_ends(w):
    go(w, "add", "--name", "tidy", "--every", "1h", "--command", "echo hi", "--cwd", "/tmp")
    started = json.loads(go(w, "run", "now", "tidy", "--json").text)
    shown = json.loads(follow(w, "run", started["id"], "--follow", "--json").text)
    assert shown["state"] == "succeeded" and shown["output"] == "hi\n"


def test_run_now_refused_says_why_and_exits_1(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    go(w, "run", "now", "nightly")
    again = go(w, "run", "now", "nightly")
    assert again.exit == 1
    assert "in progress" in again.text


def test_cancel_prints_what_stays(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    started = json.loads(go(w, "run", "now", "nightly", "--json").text)
    result = go(w, "cancel", started["id"])
    assert result.exit == 0
    assert "stays" in result.text


def test_delete_prints_the_confirmation_with_what_stays(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    go(w, "run", "now", "nightly")
    result = go(w, "delete", "nightly")
    assert result.exit == 0
    assert "stays" in result.text
    assert w.store.find("nightly") is None


def test_pause_resume_rename_and_edit(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    assert go(w, "pause", "nightly", "--reason", "holiday").exit == 0
    assert w.store.find("nightly")["paused"]["reason"] == "holiday"
    assert go(w, "resume", "nightly").exit == 0
    assert go(w, "rename", "nightly", "morning").exit == 0
    assert go(w, "edit", "morning", "--text", "again", "--every", "2h").exit == 0
    s = w.store.find("morning")
    assert s["action"]["text"] == "again" and s["when"]["every"] == 7200


def test_on_and_off_are_the_humans(w):
    assert go(w, "off").exit == 0
    assert w.store.schedules_on() is False
    assert go(w, "on").exit == 0
    assert w.store.schedules_on() is True


def test_help_and_no_word_print_the_usage(w):
    assert "schedule" in go(w).text
    assert "run now" in go(w, "help").text


def _verb_entry(text: str, verb: str) -> str:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"  {verb} "))
    entry = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith(" " * 39):
            break
        entry.append(line)
    return " ".join(entry)


def test_ask_cancel_help_names_every_agent_that_has_a_cancel_prompt():
    entry = _verb_entry((BUILTIN / "help" / "schedule.txt").read_text(), "ask-cancel")
    cancellers = [
        key
        for key, adapter in every_adapter().items()
        if callable(getattr(adapter, "cancel_schedule_prompt", None))
    ]
    assert cancellers
    missing = [key for key in cancellers if not re.search(rf"\b{key}\b", entry, re.IGNORECASE)]
    assert missing == [], entry


def test_an_unknown_verb_is_a_usage_error(w):
    assert go(w, "explode").exit == 2


def test_ls_names_an_hourly_interval_in_hours(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    assert "every 1h" in go(w, "ls").text


def test_add_with_an_owner_names_the_task_or_the_session(w):
    result = go(
        w,
        "add",
        "--name",
        "owned",
        "--every",
        "1h",
        "--prompt",
        "alpha",
        "--text",
        "go",
        "--owner",
        "session:alpha",
    )
    assert result.exit == 0
    assert w.store.find("owned")["owner"] == {"kind": "session", "id": "s-alpha"}


def test_add_with_a_bad_owner_is_a_usage_error(w):
    result = go(w, "add", "--every", "1h", "--prompt", "alpha", "--text", "go", "--owner", "crew:x")
    assert result.exit == 2
    assert "owner" in result.text


def test_edit_moves_a_schedule_to_the_global_owner(w):
    go(
        w,
        "add",
        "--name",
        "moved",
        "--every",
        "1h",
        "--prompt",
        "alpha",
        "--text",
        "go",
        "--owner",
        "session:alpha",
    )
    result = go(w, "edit", "moved", "--owner", "global")
    assert result.exit == 0
    assert w.store.find("moved")["owner"]["kind"] == "global"


def test_edit_session_moves_a_prompt_to_another_session(w):
    w.hage.sessions.live["s-beta"] = {"id": "s-beta", "name": "beta", "line": "beta", "live": True}
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    result = go(w, "edit", "nightly", "--session", "beta")
    assert result.exit == 0
    assert w.store.find("nightly")["action"]["sessionId"] == "s-beta"


def test_edit_session_refused_for_a_spawn_is_exit_one(w):
    go(
        w,
        "add",
        "--name",
        "helper",
        "--every",
        "1h",
        "--spawn",
        "claude",
        "--cwd",
        "/tmp",
        "--text",
        "go",
    )
    result = go(w, "edit", "helper", "--session", "alpha")
    assert result.exit == 1
    assert "only a prompt or a message" in result.text


def test_show_prints_the_problem_with_its_code_and_text_and_json_has_both(w):
    go(w, "add", "--name", "nightly", "--every", "1h", "--prompt", "alpha", "--text", "go")
    sid = json.loads(go(w, "show", "nightly", "--json").text)["id"]
    assert json.loads(go(w, "show", "nightly", "--json").text)["problem"] is None
    w.clock.now += 10
    w.store.record(
        sid,
        "clock",
        "failed",
        error="the session did not take the prompt: not-driven: nothing to resume",
        problem="target-unpromptable",
    )
    text = "Schedule nightly did not run: the session did not take the prompt: not-driven: nothing to resume."
    assert f"  problem  target-unpromptable  {text}" in go(w, "show", "nightly").text
    problem = json.loads(go(w, "show", "nightly", "--json").text)["problem"]
    assert problem["code"] == "target-unpromptable" and problem["text"] == text


def test_show_and_the_run_name_the_command_env_values(w):
    go(
        w,
        "add",
        "--name",
        "tidy",
        "--every",
        "1h",
        "--command",
        "echo hi",
        "--cwd",
        "/tmp",
        "--env",
        "API_MODE=fast",
    )
    assert "env      API_MODE=fast" in go(w, "show", "tidy").text
    started = json.loads(go(w, "run", "now", "tidy", "--json").text)
    assert "env: API_MODE=fast" in go(w, "run", started["id"]).text


def test_ask_cancel_says_the_agent_was_asked(w) -> None:
    from test_scheduler_ask_cancel import FakeAgent, agent_session, cron

    w.hage.sessions.live["s-cron"] = agent_session("s-cron")
    agent = FakeAgent([cron("c1")])
    w.hage.agents = SimpleNamespace(get=lambda name: agent)
    result = go(w, "ask-cancel", "s-cron", "c1")
    assert result.exit == 0
    assert "c1" in result.text and "s-cron" in result.text
    assert [p["sessionId"] for p in w.hage.sessions.prompts] == ["s-cron"]


def test_ask_cancel_of_an_unknown_schedule_exits_1_and_lists_the_open_ones(w) -> None:
    from test_scheduler_ask_cancel import FakeAgent, agent_session, cron

    w.hage.sessions.live["s-cron"] = agent_session("s-cron")
    w.hage.agents = SimpleNamespace(get=lambda name: FakeAgent([cron("c1")]))
    result = go(w, "ask-cancel", "s-cron", "nope")
    assert result.exit == 1
    assert "open: c1" in result.text


def test_ask_cancel_needs_a_session_and_a_schedule(w) -> None:
    assert go(w, "ask-cancel", "s-cron").exit == 2


def test_the_run_card_names_the_turn_a_run_started(w):
    go(w, "add", "--name", "tidy", "--every", "1h", "--command", "true", "--cwd", "/tmp")
    rid = json.loads(go(w, "run", "now", "tidy", "--json").text)["id"]
    w.store.update_run(rid, turnId="s-alpha:64")
    assert "  turnId: s-alpha:64" in go(w, "run", rid).text


def test_add_a_new_session_for_each_run_keeps_its_agent_folder_and_end(w, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = go(
        w,
        "add", "--name", "nightly", "--every", "1h", "--new-session", "fake", "--cwd", str(work),
        "--text", "go", "--end", "archive",
    )  # fmt: skip
    assert result.exit == 0
    action = w.store.find("nightly")["action"]
    assert (action["kind"], action["target"], action["agent"], action["end"]) == (
        "prompt",
        "new",
        "fake",
        "archive",
    )


def test_add_spawn_is_the_alias_of_a_new_session(w, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = go(w, "add", "--name", "nightly", "--every", "1h", "--spawn", "fake",
                "--cwd", str(work), "--text", "go")  # fmt: skip
    assert result.exit == 0
    assert w.store.find("nightly")["action"]["target"] == "new"


def test_add_a_kept_session_names_its_agent_and_folder(w, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = go(w, "add", "--name", "nightly", "--every", "1h", "--kept-session", "fake",
                "--cwd", str(work), "--text", "go")  # fmt: skip
    assert result.exit == 0
    assert w.store.find("nightly")["action"]["target"] == "kept"


def test_end_is_only_for_a_schedule_session(w):
    result = go(w, "add", "--every", "1h", "--prompt", "alpha", "--text", "go", "--end", "leave")
    assert result.exit == 2


def test_a_new_session_needs_a_folder(w):
    result = go(w, "add", "--every", "1h", "--new-session", "fake", "--text", "go")
    assert result.exit == 2


def test_edit_changes_the_end_of_a_schedule_session(w, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    go(w, "add", "--name", "nightly", "--every", "1h", "--new-session", "fake",
       "--cwd", str(work), "--text", "go")  # fmt: skip
    result = go(w, "edit", "nightly", "--end", "leave")
    assert result.exit == 0
    assert w.store.find("nightly")["action"]["end"] == "leave"
