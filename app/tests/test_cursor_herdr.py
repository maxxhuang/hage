"""cursor-agent in a Herdr pane (#816): the pane's argv, the mode a terminal's argv states, the
Herdr join field and the doctor check for Herdr's cursor integration.

Measured on cursor-agent 2026.11.30-6facbbb (`docs/research/cursor-herdr.md`).
"""

from __future__ import annotations

import subprocess
import threading

import pytest
from conftest import call, running_daemon

from hage.adapters.base import OperationUnavailable
from hage.agent_api import needs
from hage.extensions.cursor import session as cursor_session
from hage.extensions.cursor.adapter import CursorAdapter

CHAT = "0c9d1f2e-3a4b-4c5d-8e6f-7a8b9c0d1e2f"


@pytest.fixture
def adapter(tmp_path) -> CursorAdapter:
    return CursorAdapter(chats=str(tmp_path / "chats"), projects=str(tmp_path / "projects"))


def test_every_hage_mode_has_a_pane_flag_set():
    assert set(cursor_session.MODES) == {"default", "plan", "auto", "bypassPermissions"}


def test_a_typed_first_prompt_waits_for_cursor_to_name_its_chat(adapter):
    assert adapter.pane_prompt_waits_for_session is True


@pytest.mark.parametrize(
    ("mode", "flags"),
    [
        ("default", []),
        ("plan", ["--plan"]),
        ("auto", ["--force"]),
        ("bypassPermissions", ["--force"]),
    ],
)
def test_a_new_chat_in_a_pane_takes_the_mode_flag_and_no_id(adapter, mode, flags):
    start = adapter.pane_start(mode=mode, prompt=None)
    assert start.argv == ["cursor-agent", *flags]
    assert start.agent_session_id is None
    assert start.mode == mode


def test_the_default_mode_is_the_permissive_one(adapter):
    assert adapter.pane_start(mode=None, prompt=None).argv == ["cursor-agent", "--force"]


def test_a_resumed_chat_in_a_pane_keeps_its_id_and_takes_the_mode_flag(adapter):
    start = adapter.pane_start(mode="plan", prompt=None, resume=CHAT)
    assert start.argv == ["cursor-agent", f"--resume={CHAT}", "--plan"]
    assert start.agent_session_id == CHAT


def test_the_first_prompt_is_the_last_word(adapter):
    assert adapter.pane_start(mode=None, prompt="hi there").argv[-1] == "hi there"


def test_read_dirs_are_not_passed_because_add_dir_changed_no_outcome(adapter):
    start = adapter.pane_start(mode=None, prompt="hi", read_dirs=["/a", "/b"])
    assert start.argv == ["cursor-agent", "--force", "hi"]


@pytest.mark.parametrize("config", [{"model": "composer-2.5"}, {"effort": "high"}])
def test_a_new_pane_refuses_a_model_or_effort_because_the_flag_sets_the_default(adapter, config):
    with pytest.raises(OperationUnavailable, match="default model"):
        adapter.pane_start(mode=None, prompt=None, config=config)


@pytest.mark.parametrize("config", [{"model": "composer-2.5"}, {"effort": "high"}])
def test_a_resumed_pane_takes_no_model_or_effort_because_the_chat_keeps_its_own(adapter, config):
    start = adapter.pane_start(mode="plan", prompt=None, resume=CHAT, config=config)
    assert start.argv == ["cursor-agent", f"--resume={CHAT}", "--plan"]


@pytest.mark.parametrize("resume", [None, CHAT])
def test_a_pane_with_no_config_states_none(adapter, resume):
    assert adapter.pane_start(mode=None, prompt=None, resume=resume, config={}) == (
        adapter.pane_start(mode=None, prompt=None, resume=resume)
    )


def test_a_pane_refuses_a_mode_it_has_no_flag_for(adapter):
    with pytest.raises(OperationUnavailable, match="ask"):
        adapter.pane_start(mode="ask", prompt=None)


@pytest.mark.parametrize(
    ("argv", "mode"),
    [
        (["cursor-agent", "--force"], "auto"),
        (["cursor-agent", "-f"], "auto"),
        (["cursor-agent", "--yolo"], "auto"),
        (["cursor-agent", "--plan"], "plan"),
        (["cursor-agent", "--mode", "plan"], "plan"),
        (["cursor-agent", "--mode=plan"], "plan"),
        (["cursor-agent"], "default"),
        (["cursor-agent", f"--resume={CHAT}"], "default"),
        (["cursor-agent", "--mode", "ask"], "default"),
    ],
)
def test_a_terminal_states_the_mode_its_argv_says(adapter, argv, mode):
    assert adapter.terminal_mode(argv) == mode


@pytest.mark.parametrize("mode", ["default", "auto", "plan"])
def test_the_mode_a_pane_states_is_the_mode_a_terminal_keeps(adapter, mode):
    assert adapter.terminal_mode(adapter.pane_start(mode=mode, prompt=None).argv) == mode


def test_a_flag_less_terminal_chat_moves_into_a_gated_pane(adapter):
    mode = adapter.terminal_mode(["cursor-agent", f"--resume={CHAT}"])
    start = adapter.pane_start(mode=mode, prompt=None, resume=CHAT)
    assert start.mode == "default"
    assert "--force" not in start.argv


def test_a_terminal_whose_argv_is_unknown_moves_gated(adapter):
    assert adapter.terminal_mode([]) == "default"


def test_the_join_field_is_the_agent_session_id(adapter):
    assert adapter.herdr_join_field == "agentSessionId"


def test_a_pane_shell_names_its_hage_session_and_home(adapter, tmp_path):
    assert adapter.terminal_env("s_mine", tmp_path) == {
        "HAGE_SESSION_ID": "s_mine",
        "HAGE_HOME": str(tmp_path),
    }


def test_the_resume_command_takes_no_model_flag(adapter, tmp_path, monkeypatch):
    monkeypatch.setattr(CursorAdapter, "has_conversation", lambda *a: True)
    row = {"agentSessionId": CHAT, "config": {"model": "composer-2.5"}}
    assert adapter.resume_argv(row) == ["cursor-agent", f"--resume={CHAT}"]


def completed(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def herdr_check(adapter):
    checks, _ = adapter.checks()
    return next(c for c in checks if c.id == "herdr-cursor-integration")


def test_the_join_check_is_ok_when_herdr_lists_cursor_as_current(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: completed(
            "claude: current (v9) (/h/.claude/hooks/x.sh)\n"
            "cursor: current (v1) (/h/.cursor/herdr-agent-state.sh)\n"
        ),
    )
    found = herdr_check(adapter).probe(None)
    assert found.state == "ok"


def test_the_join_check_is_missing_when_the_integration_is_not_installed(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: completed("cursor: not installed (/h/.cursor/herdr-agent-state.sh)\n"),
    )
    found = herdr_check(adapter).probe(None)
    assert found.state == "missing"


def test_the_join_check_is_broken_for_an_integration_that_needs_an_update(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: completed("cursor: outdated (v1 < v2) (/h/.cursor/herdr-agent-state.sh)\n"),
    )
    found = herdr_check(adapter).probe(None)
    assert found.state == "broken"
    assert found.reason == "the installed hook is v1, this Herdr needs v2"


def test_a_name_is_expected_only_when_herdr_lists_cursor_as_current(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: completed("cursor: current (v1) (/h/.cursor/herdr-agent-state.sh)\n"),
    )
    assert adapter.herdr_names_sessions() is True


@pytest.mark.parametrize(
    "line", ["cursor: not installed (/h/.cursor/x.sh)", "cursor: outdated (v1 < v2) (/x)"]
)
def test_a_name_is_not_expected_without_a_current_integration(adapter, monkeypatch, line):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: completed(line + "\n"))
    assert adapter.herdr_names_sessions() is False


def test_the_join_check_is_missing_without_herdr(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert herdr_check(adapter).probe(None).state == "missing"


def test_the_join_check_is_unknown_when_herdr_does_not_list_cursor(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: completed("claude: current (v9)\n"))
    assert herdr_check(adapter).probe(None).state == "unknown"


def test_the_join_feature_needs_herdr_and_the_integration(adapter):
    _, features = adapter.checks()
    join = next(f for f in features if f.id == "cursor-herdr-join")
    assert join.requirements == (needs("herdr"), needs("herdr-cursor-integration"))
    assert join.level == "optional"
    assert join.group == "herdr"


@pytest.mark.parametrize("named", [False, True])
async def test_a_pane_start_with_no_prompt_says_when_herdr_will_not_name_its_chat(
    paths, adapter, monkeypatch, named
):
    asked: list[int] = []

    def names() -> bool:
        asked.append(threading.get_ident())
        return named

    monkeypatch.setattr(adapter, "herdr_names_sessions", names)
    async with running_daemon(paths, adapter, adapters={"cursor": adapter}):
        made = await call(paths, "session.new", {"agent": "cursor", "cwd": "/w", "runsIn": "pane"})
    assert ("hage doctor" in made.get("paneNote", "")) is not named
    # It runs `herdr integration status`: never on the daemon loop.
    assert len(asked) == 1 and threading.get_ident() not in asked
