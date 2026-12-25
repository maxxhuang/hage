"""The ask-lifecycle scratch home: where it is, what each agent gets in it, and the sign-in steps.

Unit checks only. No agent runs and no login file is read: a sign-in is marked by a file this
module writes, and the tests use fake login files.
"""

from __future__ import annotations

from pathlib import Path

import ask_lifecycle_home as home_mod
import pytest
from ask_lifecycle_home import HOME_ENV, SignInError


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "userhome"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv(HOME_ENV, raising=False)
    return home


def test_the_default_home_is_a_folder_under_the_user_share_dir(user_home: Path) -> None:
    assert home_mod.home_root() == user_home / ".local" / "share" / "hage-ask-lifecycle" / "home"


def test_the_env_names_another_home(user_home: Path, tmp_path: Path, monkeypatch) -> None:
    chosen = tmp_path / "elsewhere"
    monkeypatch.setenv(HOME_ENV, str(chosen))

    assert home_mod.home_root() == chosen


def test_claude_runs_with_its_home_and_no_config_dir_of_its_own(tmp_path: Path) -> None:
    env, unset = home_mod.agent_env("claude", tmp_path)

    assert env == {"HOME": str(tmp_path)}
    assert "CLAUDE_CONFIG_DIR" in unset


def test_every_agent_unsets_the_variables_that_move_its_state_out_of_the_home(
    tmp_path: Path,
) -> None:
    for agent in home_mod.AGENTS:
        _, unset = home_mod.agent_env(agent, tmp_path)
        assert set(unset) == {
            "CLAUDE_CONFIG_DIR",
            "PI_CODING_AGENT_DIR",
            "OMP_PROFILE",
            "PI_PROFILE",
        }


def test_agy_keeps_its_token_in_a_file_under_the_home(tmp_path: Path) -> None:
    env, _ = home_mod.agent_env("agy", tmp_path)

    assert env == {"HOME": str(tmp_path), "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}


def test_an_unknown_agent_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown agent 'cursor'"):
        home_mod.agent_env("cursor", tmp_path)


def test_prepare_makes_a_private_home_and_marks_no_agent(tmp_path: Path) -> None:
    home = tmp_path / "h"

    home_mod.prepare(home)

    assert home.is_dir()
    assert oct(home.stat().st_mode & 0o777) == "0o700"
    assert not any(home_mod.signed_in(agent, home) for agent in home_mod.AGENTS)


def test_a_missing_home_has_no_sign_in(tmp_path: Path) -> None:
    assert not home_mod.signed_in("claude", tmp_path / "absent")


def test_pi_is_marked_signed_in_only_when_its_auth_file_is_there(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    with pytest.raises(SignInError, match=r"\.pi/agent/auth\.json"):
        home_mod.mark_signed_in("pi", home)
    assert not home_mod.signed_in("pi", home)

    (home / ".pi" / "agent").mkdir(parents=True)
    (home / ".pi" / "agent" / "auth.json").write_text("{}")  # a fake login file
    home_mod.mark_signed_in("pi", home)

    assert home_mod.signed_in("pi", home)


def test_omp_is_marked_signed_in_only_when_its_agent_db_is_there(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    with pytest.raises(SignInError, match=r"\.omp/agent/agent\.db"):
        home_mod.mark_signed_in("omp", home)

    (home / ".omp" / "agent").mkdir(parents=True)
    (home / ".omp" / "agent" / "agent.db").write_text("")  # a fake login file
    home_mod.mark_signed_in("omp", home)

    assert home_mod.signed_in("omp", home)


def test_claude_and_agy_are_marked_without_a_file_check(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    home_mod.mark_signed_in("claude", home)
    home_mod.mark_signed_in("agy", home)

    assert home_mod.signed_in("claude", home) and home_mod.signed_in("agy", home)


def test_a_sign_in_is_not_marked_in_a_home_that_does_not_exist(tmp_path: Path) -> None:
    with pytest.raises(SignInError, match="does not exist"):
        home_mod.mark_signed_in("claude", tmp_path / "absent")


def test_signed_out_removes_the_mark(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)
    home_mod.mark_signed_in("claude", home)

    home_mod.mark_signed_out("claude", home)

    assert not home_mod.signed_in("claude", home)


def test_the_steps_give_each_agent_its_command_under_the_home(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    text = home_mod.sign_in_steps(home)

    assert f"HOME={home} claude" in text
    assert f"HOME={home} omp login" in text
    assert f"HOME={home} pi" in text
    assert f"HOME={home} AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 agy login" in text


def test_the_steps_name_claudes_first_run_screens(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    text = home_mod.sign_in_steps(home)

    assert 'At "Managed settings require approval", choose "Yes, I trust these settings".' in text
    assert "Type /login" in text


def test_the_steps_end_each_agent_with_its_mark_command(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)

    text = home_mod.sign_in_steps(home)

    for agent in home_mod.AGENTS:
        assert f"just ask-lifecycle-home signed-in {agent}" in text


def test_a_signed_in_agent_is_listed_as_signed_in_and_its_step_drops_out(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home_mod.prepare(home)
    (home / ".pi" / "agent").mkdir(parents=True)
    (home / ".pi" / "agent" / "auth.json").write_text("{}")
    home_mod.mark_signed_in("pi", home)

    text = home_mod.sign_in_steps(home)

    assert "pi       signed in" in text
    assert f"HOME={home} pi\n" not in text
    assert f"HOME={home} claude" in text


def test_a_missing_home_is_said_in_the_steps(tmp_path: Path) -> None:
    text = home_mod.sign_in_steps(tmp_path / "absent")

    assert "does not exist" in text
    assert "just ask-lifecycle-home" in text


def test_the_command_prepares_the_home_and_prints_the_steps(
    user_home: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    home = tmp_path / "h"
    monkeypatch.setenv(HOME_ENV, str(home))

    assert home_mod.main([]) == 0

    out = capsys.readouterr().out
    assert home.is_dir()
    assert "1. claude" in out
    assert "4. agy" in out


def test_the_mark_command_refuses_an_agent_whose_login_file_is_missing(
    user_home: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    home = tmp_path / "h"
    monkeypatch.setenv(HOME_ENV, str(home))
    home_mod.prepare(home)

    assert home_mod.main(["signed-in", "pi"]) == 1

    assert ".pi/agent/auth.json" in capsys.readouterr().err


def test_the_mark_command_refuses_an_unknown_agent(
    user_home: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv(HOME_ENV, str(tmp_path / "h"))

    assert home_mod.main(["signed-in", "cursor"]) == 2
    assert "usage" in capsys.readouterr().err
