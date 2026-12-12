"""Cursor's hook (#788): tool events and the standing text, and never a decision.

Cursor waits for every hook and reads a permission hook's reply, so the entries hage writes
print nothing for a call. The file is `~/.cursor/hooks.json` (or `HAGE_CURSOR_HOOKS`): the
installer keeps every entry it did not write.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage import preflight
from hage.agent_api import OperationUnavailable, UnsupportedOperation
from hage.extensions.cursor import hook as cursor_hook
from hage.extensions.cursor.adapter import CursorAdapter
from hage.extensions.cursor.hook import CursorHook
from hage.paths import Paths

SOCKET = Path("/tmp/hage-test.sock")
EVENTS = ("preToolUse", "postToolUse", "postToolUseFailure", "stop")


@pytest.fixture
def hooks(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "cursor" / "hooks.json"
    monkeypatch.setenv(cursor_hook.HOOKS_ENV, str(path))
    return path


def payload(event: str, **extra) -> dict:
    return {
        "conversation_id": "conv-1",
        "session_id": "conv-1",
        "generation_id": "gen-1",
        "hook_event_name": event,
        "cursor_version": "2026.11.22-e9042b2",
        "workspace_roots": ["/tmp/project"],
        "transcript_path": None,
        **extra,
    }


def entries(hooks: Path) -> dict:
    return json.loads(hooks.read_text())["hooks"]


# -- what the hook part reads ------------------------------------------------


@pytest.mark.parametrize(
    "event",
    [
        "sessionStart",
        "sessionEnd",
        "beforeSubmitPrompt",
        "preToolUse",
        "postToolUse",
        "postToolUseFailure",
        "beforeShellExecution",
        "afterShellExecution",
        "beforeMCPExecution",
        "beforeReadFile",
        "stop",
    ],
)
def test_no_event_is_answered_or_asked(event) -> None:
    found = CursorHook().read(event, payload(event), 4321)
    assert found.action == "pass"
    assert found.options == []


def test_a_tool_event_names_its_session_and_folder() -> None:
    found = CursorHook().read("preToolUse", payload("preToolUse", tool_name="Shell"), None)
    assert (found.agent_session_id, found.cwd) == ("conv-1", "/tmp/project")


def test_only_stop_is_a_turn_end() -> None:
    assert CursorHook().read("stop", payload("stop", status="completed"), None).turn_end
    assert not CursorHook().read("postToolUse", payload("postToolUse"), None).turn_end


def test_the_standing_text_is_keyed_by_the_conversation_and_sent_in_cursors_form() -> None:
    part = CursorHook()
    assert part.standing_session(payload("sessionStart")) == "conv-1"
    assert part.standing_reply("TEXT") == {"additional_context": "TEXT"}


def test_nothing_decides() -> None:
    part = CursorHook()
    with pytest.raises(UnsupportedOperation):
        part.decision({"kind": "allow_once"}, part.read("preToolUse", payload("preToolUse"), None))


# -- installing --------------------------------------------------------------


def test_install_writes_the_standing_entry_and_the_tool_events(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    written = json.loads(hooks.read_text())
    assert written["version"] == 1
    [standing] = written["hooks"]["sessionStart"]
    assert standing["timeout"] == cursor_hook.STANDING_TIMEOUT
    assert standing["command"].endswith(
        f"--agent cursor --event sessionStart --standing --unless-env HAGE_STARTED"
        f" --socket {SOCKET}"
    )
    for event in EVENTS:
        [entry] = written["hooks"][event]
        assert "--standing" not in entry["command"]
        assert f"--event {event} --unless-env HAGE_STARTED" in entry["command"]
        assert entry["timeout"] == cursor_hook.OBSERVER_TIMEOUT


def test_each_entry_runs_the_shim_of_this_home(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    shim = cursor_hook.shim_path(tmp_path)
    assert shim.exists()
    for event in ("sessionStart", *EVENTS):
        [entry] = entries(hooks)[event]
        assert entry["command"].startswith(f"{shim} ")


def test_install_keeps_every_other_entry_and_key(hooks, tmp_path) -> None:
    other = {"command": "superset-hook.sh", "timeout": 5}
    hooks.parent.mkdir(parents=True)
    hooks.write_text(
        json.dumps(
            {
                "version": 1,
                "extra": "kept",
                "hooks": {"preToolUse": [other], "beforeShellExecution": [other]},
            }
        )
    )
    CursorHook().install(tmp_path, SOCKET)
    written = json.loads(hooks.read_text())
    assert written["extra"] == "kept"
    assert written["hooks"]["beforeShellExecution"] == [other]
    assert written["hooks"]["preToolUse"][0] == other
    assert len(written["hooks"]["preToolUse"]) == 2


def test_install_twice_keeps_one_hage_entry_per_event(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    CursorHook().install(tmp_path, SOCKET)
    for event in ("sessionStart", *EVENTS):
        assert len(entries(hooks)[event]) == 1


def test_install_backs_up_an_existing_file(hooks, tmp_path) -> None:
    hooks.parent.mkdir(parents=True)
    hooks.write_text(json.dumps({"hooks": {}}))
    result = CursorHook().install(tmp_path, SOCKET)
    assert Path(result["backup"]).read_text() == json.dumps({"hooks": {}})


def test_install_refuses_a_file_that_does_not_parse(hooks, tmp_path) -> None:
    hooks.parent.mkdir(parents=True)
    hooks.write_text("{not json")
    with pytest.raises(OperationUnavailable):
        CursorHook().install(tmp_path, SOCKET)
    assert hooks.read_text() == "{not json"
    assert not cursor_hook.shim_path(tmp_path).exists()


# -- uninstalling, prune and the other homes ----------------------------------


def test_uninstall_removes_exactly_its_own_entries(hooks, tmp_path) -> None:
    other = {"command": "superset-hook.sh", "timeout": 5}
    hooks.parent.mkdir(parents=True)
    hooks.write_text(json.dumps({"version": 1, "hooks": {"preToolUse": [other]}}))
    CursorHook().install(tmp_path, SOCKET)
    result = CursorHook().uninstall(tmp_path)
    assert result["removed"] == 1 + len(EVENTS)
    assert not cursor_hook.shim_path(tmp_path).exists()
    assert json.loads(hooks.read_text())["hooks"] == {"preToolUse": [other]}


def test_another_home_keeps_its_own_entries(hooks, tmp_path) -> None:
    live, other = tmp_path / "live", tmp_path / "other"
    live.mkdir(), other.mkdir()
    CursorHook().install(live, SOCKET)
    CursorHook().install(other, SOCKET)
    CursorHook().uninstall(live)
    assert not CursorHook().state(live)["installed"]
    assert CursorHook().state(other)["installed"]


def test_prune_removes_only_the_entries_of_a_home_whose_shim_is_gone(hooks, tmp_path) -> None:
    live, dead = tmp_path / "live", tmp_path / "dead"
    live.mkdir(), dead.mkdir()
    CursorHook().install(live, SOCKET)
    CursorHook().install(dead, SOCKET)
    cursor_hook.shim_path(dead).unlink()
    assert CursorHook().dead_homes() == [dead]
    result = CursorHook().prune()
    assert result["removed"] == 1 + len(EVENTS) and Path(result["backup"]).exists()
    assert CursorHook().state(live)["installed"]
    assert not CursorHook().state(dead)["installed"]


# -- state and refresh --------------------------------------------------------


def test_state_of_a_fresh_install_is_available_and_liveness_only(hooks, tmp_path) -> None:
    assert not CursorHook().state(tmp_path)["installed"]
    CursorHook().install(tmp_path, SOCKET)
    state = CursorHook().state(tmp_path)
    assert state["installed"] and state["standing"] and state["available"]
    assert state["shimCurrent"] and not state["stale"]
    assert state["reach"] == "events" and state["disabledBy"] is None


def test_an_install_without_the_standing_entry_is_stale_until_refreshed(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    written = json.loads(hooks.read_text())
    del written["hooks"]["sessionStart"]
    hooks.write_text(json.dumps(written))
    assert CursorHook().state(tmp_path)["stale"]
    CursorHook().refresh(tmp_path, SOCKET)
    assert CursorHook().state(tmp_path)["standing"]


def test_an_install_that_lost_an_observed_event_is_partial_and_not_ok(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    assert CursorHook().state(tmp_path)["partial"] is False
    written = json.loads(hooks.read_text())
    del written["hooks"]["preToolUse"]
    hooks.write_text(json.dumps(written))
    state = CursorHook().state(tmp_path)
    assert state["partial"] is True
    found = preflight._hook(state)
    assert found.state == "too old" and found.reason.startswith("PARTIAL")


def test_a_changed_shim_is_copied_again_at_refresh(hooks, tmp_path) -> None:
    CursorHook().install(tmp_path, SOCKET)
    cursor_hook.shim_path(tmp_path).write_text("# an older shim\n")
    assert CursorHook().state(tmp_path)["stale"]
    CursorHook().refresh(tmp_path, SOCKET)
    assert CursorHook().state(tmp_path)["shimCurrent"]


def test_the_adapter_carries_the_hook_and_its_doctor_checks() -> None:
    adapter = CursorAdapter()
    assert isinstance(adapter.hook, CursorHook)
    checks, features = adapter.checks()
    assert {"cursor-hook", "cursor-standing-route", "cursor-dead-hooks"} <= {c.id for c in checks}
    assert {"cursor-terminal-standing", "cursor-no-dead-hooks"} <= {f.id for f in features}


def test_the_adapter_states_no_ask_on_a_foreign_session() -> None:
    [surface] = [s for s in CursorAdapter.ask_surfaces if s.origin == "foreign"]
    assert surface.surface == "N"
    assert "#788" not in surface.when and "until" not in surface.when


# -- the daemon -----------------------------------------------------------------


async def test_the_daemon_passes_a_cursor_tool_event_and_answers_nothing(
    paths: Paths, tmp_path, hooks
) -> None:
    adapter = CursorAdapter(chats=str(tmp_path / "chats"), projects=str(tmp_path / "projects"))
    async with running_daemon(paths, None, adapters={"cursor": adapter}):
        reply = await call(
            paths,
            "hook.permission",
            {
                "agent": "cursor",
                "event": "preToolUse",
                "payload": payload("preToolUse", tool_name="Shell"),
                "parentPid": None,
            },
        )
    assert reply == {"stdout": None}


def test_the_hook_line_does_not_say_a_cursor_session_is_never_seen_live() -> None:
    from hage.cli import _hook_line

    missing = _hook_line("cursor", {"installed": False, "reach": "events"})
    assert "never seen live" not in missing and "only what its files hold" in missing
    partial = {"installed": True, "shimPresent": True, "partial": True, "reach": "events"}
    assert _hook_line("cursor", partial).startswith("PARTIAL")
    whole = {"installed": True, "shimPresent": True, "partial": False, "reach": "events"}
    assert _hook_line("cursor", whole) == "available — tool events and standing text reach this app"
