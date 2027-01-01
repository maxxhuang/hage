"""`hage daemon install` and `hage daemon uninstall` (#764): the LaunchAgent that keeps the daemon
up. The plist folder and `launchctl` are fakes (conftest `fake_launch_agent`); no test loads a
job, signals a process that is not its own, or writes the real folder."""

from __future__ import annotations

import os
import plistlib
import sys

import pytest
from conftest import call, running_daemon

from hage import discovery, launch_agent
from hage.cli import _main
from hage.client import AUTOSTART_ENV, RemoteError, ping
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import default_home, is_default_home

LABEL = "com.hage.daemon"


@pytest.fixture
def stops(monkeypatch):
    """A daemon started by hand: the stop records its pid and reports it stopped."""
    recorded = []

    def stop(pid, kind):
        recorded.append((pid, kind))
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    return recorded


@pytest.fixture(autouse=True)
def no_agent_envs(monkeypatch):
    for name in launch_agent.AGENT_ENVS:
        monkeypatch.delenv(name, raising=False)


def running(paths, adapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()})


def read_plist(folder):
    return plistlib.loads((folder / f"{LABEL}.plist").read_bytes())


async def test_the_daemon_writes_a_plist_that_runs_it_at_login_and_keeps_it_up(
    paths, adapter, fake_launch_agent
):
    async with running(paths, adapter):
        result = await call(
            paths, "launchd.install", {"path": "/usr/bin:/opt/tools", "python": "/venv/bin/python"}
        )
    assert result["plist"] == str(fake_launch_agent.folder / f"{LABEL}.plist")
    assert read_plist(fake_launch_agent.folder) == {
        "Label": LABEL,
        "ProgramArguments": ["/venv/bin/python", "-m", "hage", "daemon"],
        "EnvironmentVariables": {"PATH": "/usr/bin:/opt/tools"},
        "KeepAlive": True,
        "RunAtLoad": True,
        "StandardOutPath": str(paths.daemon_stderr),
        "StandardErrorPath": str(paths.daemon_stderr),
    }


HAND_MADE = {
    "Label": LABEL,
    "ProgramArguments": [
        "/opt/homebrew/bin/uv",
        "run",
        "--directory",
        "/src/app",
        "hage",
        "daemon",
    ],
    "EnvironmentVariables": {"PATH": "/usr/bin:/bin", "HAGE_CODEX": "/opt/codex"},
    "KeepAlive": True,
    "RunAtLoad": True,
    "ThrottleInterval": 10,
    "WorkingDirectory": "/src/app",
}


def hand_made(folder):
    """A plist hage did not write: the same label, another body. Returns its bytes."""
    folder.mkdir(parents=True, exist_ok=True)
    data = plistlib.dumps(HAND_MADE)
    (folder / f"{LABEL}.plist").write_bytes(data)
    return data


async def test_the_install_carries_only_the_agent_binaries_the_caller_sent(
    paths, adapter, fake_launch_agent
):
    async with running(paths, adapter):
        await call(
            paths,
            "launchd.install",
            {
                "path": "/usr/bin",
                "python": "/venv/bin/python",
                "agentEnv": {"HAGE_OMP": "/opt/omp", "HAGE_CLAUDE_SETTINGS": "/tmp/settings.json"},
            },
        )
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": "/usr/bin",
        "HAGE_OMP": "/opt/omp",
    }


def test_the_install_carries_the_cursor_binary_path():
    """The daemon reads HAGE_CURSOR at start, and a launchd job does not inherit it."""
    assert launch_agent.agent_env({"HAGE_CURSOR": "/opt/cursor-agent"}) == {
        "HAGE_CURSOR": "/opt/cursor-agent"
    }


async def test_install_refuses_a_plist_with_another_body_and_changes_nothing(
    paths, adapter, fake_launch_agent
):
    before = hand_made(fake_launch_agent.folder)
    async with running(paths, adapter):
        with pytest.raises(RemoteError, match="--force") as refused:
            await call(paths, "launchd.install", {"path": "/usr/bin", "python": "/venv/bin/python"})
    assert "EnvironmentVariables.HAGE_CODEX" in str(refused.value)
    assert (fake_launch_agent.folder / f"{LABEL}.plist").read_bytes() == before
    assert not (fake_launch_agent.folder / f"{LABEL}.plist.bak").exists()
    assert fake_launch_agent.calls() == []


async def test_install_over_a_hand_made_plist_names_the_fix_and_stops_no_daemon(
    paths, adapter, fake_launch_agent, stops, capsys
):
    hand_made(fake_launch_agent.folder)
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 1
    err = capsys.readouterr().err
    assert "daemon install --force" in err
    assert "daemon uninstall" in err
    assert stops == []
    assert fake_launch_agent.calls() == []


async def test_install_force_replaces_the_plist_and_keeps_the_old_one_as_a_backup(
    paths, adapter, fake_launch_agent, stops, capsys
):
    before = hand_made(fake_launch_agent.folder)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install", "--force"])
    out = capsys.readouterr().out
    assert code == 0
    assert (fake_launch_agent.folder / f"{LABEL}.plist.bak").read_bytes() == before
    assert read_plist(fake_launch_agent.folder)["ProgramArguments"] == [
        sys.executable,
        "-m",
        "hage",
        "daemon",
    ]
    assert f"{LABEL}.plist.bak" in out
    assert "ProgramArguments" in out


async def test_install_over_the_same_plist_writes_it_again_with_no_backup(
    paths, adapter, fake_launch_agent, stops, capsys
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
    assert not (fake_launch_agent.folder / f"{LABEL}.plist.bak").exists()


async def test_the_cli_install_carries_the_callers_agent_binaries(
    paths, adapter, fake_launch_agent, stops, monkeypatch, capsys
):
    monkeypatch.setenv("HAGE_CODEX", "/opt/codex/bin/codex")
    monkeypatch.setenv("HAGE_CLAUDE_SETTINGS", "/tmp/settings.json")
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": os.environ["PATH"],
        "HAGE_CODEX": "/opt/codex/bin/codex",
    }


async def test_the_cli_install_carries_the_agent_home_folders_of_the_shell_and_nothing_else(
    paths, adapter, fake_launch_agent, stops, shell_agent_homes, capsys
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": os.environ["PATH"],
        **shell_agent_homes,
    }


async def test_the_cli_install_leaves_out_a_home_folder_inside_the_hage_home(
    paths, adapter, fake_launch_agent, stops, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("XDG_DATA_HOME", str(default_home() / "sessions" / "x"))
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": os.environ["PATH"],
        "CODEX_HOME": str(tmp_path / "codex"),
    }


async def test_a_plist_without_the_shell_home_folders_is_replaced_only_with_force(
    paths, adapter, fake_launch_agent, stops, monkeypatch, capsys
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
        monkeypatch.setenv("CODEX_HOME", "/opt/codex-home")
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 1
        err = capsys.readouterr().err
        assert "daemon install --force" in err
        assert "EnvironmentVariables.CODEX_HOME" in err
        assert await _main(["--home", str(paths.home), "daemon", "install", "--force"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"]["CODEX_HOME"] == (
        "/opt/codex-home"
    )


async def test_install_stops_the_hand_started_daemon_then_loads_the_plist(
    paths, adapter, fake_launch_agent, stops, capsys
):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install"])
    out = capsys.readouterr().out
    assert code == 0
    assert stops == [(os.getpid(), "daemon")]
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
        f"enable gui/{os.getuid()}/{LABEL}",
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / f'{LABEL}.plist'}",
    ]
    assert "launchd runs the daemon" in out


async def test_install_loads_the_plist_when_launchd_has_no_job_to_boot_out(
    paths, adapter, fake_launch_agent, stops, capsys
):
    fake_launch_agent.gone()
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install"])
    assert code == 0, capsys.readouterr().err
    assert fake_launch_agent.calls()[-1] == (
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / f'{LABEL}.plist'}"
    )


async def test_install_loads_the_plist_when_bootout_fails_with_any_code_but_launchd_has_no_job(
    paths, adapter, fake_launch_agent, stops, capsys
):
    fake_launch_agent.gone(5)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install"])
    assert code == 0, capsys.readouterr().err
    assert fake_launch_agent.calls()[-1] == (
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / f'{LABEL}.plist'}"
    )


async def test_install_refused_off_macos_writes_nothing(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "supported", lambda: False)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install"])
    assert code == 1
    assert "macOS only" in capsys.readouterr().err
    assert not (fake_launch_agent.folder / f"{LABEL}.plist").exists()
    assert fake_launch_agent.calls() == []


async def test_install_refused_for_a_home_that_is_not_the_default_writes_nothing(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "serves", lambda home: False)
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 1
    assert capsys.readouterr().err.strip() == (
        "hage daemon install: a LaunchAgent serves the default home (~/.hage) only"
    )
    assert not (fake_launch_agent.folder / f"{LABEL}.plist").exists()


@pytest.mark.parametrize("refusal", ["another home", "a hand-made plist"])
async def test_a_refused_install_keeps_the_stop_mark_and_starts_no_daemon(
    paths, fake_launch_agent, monkeypatch, capsys, refusal
):
    from hage import control

    monkeypatch.setenv(AUTOSTART_ENV, "1")
    if refusal == "another home":
        monkeypatch.setattr(launch_agent, "serves", lambda home: False)
    else:
        hand_made(fake_launch_agent.folder)
    control.mark_stopped(paths, None)
    assert await _main(["--home", str(paths.home), "daemon", "install"]) == 1
    assert capsys.readouterr().err.startswith("hage daemon install: ")
    assert paths.stopped_marker.exists()
    assert await ping(paths) is None
    assert fake_launch_agent.calls() == []


async def test_a_failed_load_fails_the_install_and_names_the_plist(
    paths, adapter, fake_launch_agent, stops, capsys
):
    fake_launch_agent.exit(5)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "install"])
    assert code == 1
    assert "launchctl" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{LABEL}.plist").exists()


async def test_uninstall_removes_the_plist_and_unloads_the_job(
    paths, adapter, fake_launch_agent, stops, capsys
):
    async with running(paths, adapter):
        await _main(["--home", str(paths.home), "daemon", "install"])
        fake_launch_agent.reset()
        code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 0
    assert not (fake_launch_agent.folder / f"{LABEL}.plist").exists()
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
    ]
    assert "removed" in capsys.readouterr().out


async def test_uninstall_returns_only_after_launchd_no_longer_lists_the_job(
    paths, adapter, fake_launch_agent, stops, capsys
):
    async with running(paths, adapter):
        await _main(["--home", str(paths.home), "daemon", "install"])
        fake_launch_agent.reset()
        fake_launch_agent.linger(2)
        code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 0
    assert not (fake_launch_agent.folder / f"{LABEL}.plist").exists()
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
    ]
    assert "removed" in capsys.readouterr().out


async def test_uninstall_keeps_the_plist_when_launchd_still_lists_the_job_after_the_wait(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "UNLOAD_WAIT", 0.0)
    launch_agent.write(
        launch_agent.daemon_job(
            python="/venv/bin/python", path_env="/usr/bin", stderr=paths.daemon_stderr
        )
    )
    fake_launch_agent.linger(10**6)
    code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 1
    assert "still lists" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{LABEL}.plist").exists()


async def test_a_plist_that_is_not_there_is_not_an_error_on_uninstall(
    paths, adapter, fake_launch_agent, capsys
):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 0
    assert "no LaunchAgent" in capsys.readouterr().out


async def test_daemon_uninstall_starts_no_daemon_when_none_is_up(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    launch_agent.write(
        launch_agent.daemon_job(
            python="/venv/bin/python", path_env="/usr/bin", stderr=paths.daemon_stderr
        )
    )
    code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 0
    assert await ping(paths) is None
    assert not (fake_launch_agent.folder / f"{LABEL}.plist").exists()
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{LABEL}",
        f"print gui/{os.getuid()}/{LABEL}",
    ]


async def test_daemon_uninstall_of_another_home_refuses_and_leaves_the_default_homes_job(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    launch_agent.write(
        launch_agent.daemon_job(
            python="/venv/bin/python", path_env="/usr/bin", stderr=paths.daemon_stderr
        )
    )
    code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 1
    assert capsys.readouterr().err.strip() == (
        "hage daemon uninstall: a LaunchAgent serves the default home (~/.hage) only"
    )
    assert fake_launch_agent.calls() == []
    assert (fake_launch_agent.folder / f"{LABEL}.plist").exists()


async def test_a_failed_unload_keeps_the_plist_so_the_next_uninstall_can_retry(
    paths, fake_launch_agent, capsys
):
    launch_agent.write(
        launch_agent.daemon_job(
            python="/venv/bin/python", path_env="/usr/bin", stderr=paths.daemon_stderr
        )
    )
    fake_launch_agent.exit(5)
    code = await _main(["--home", str(paths.home), "daemon", "uninstall"])
    assert code == 1
    assert "launchctl did not unload" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{LABEL}.plist").exists()


async def test_install_clears_a_daemon_stopped_on_purpose(paths, adapter, fake_launch_agent, stops):
    from hage import control

    control.mark_stopped(paths, None)
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "install"]) == 0
    assert not paths.stopped_marker.exists()


def test_the_install_carries_the_opencode_binary_path():
    assert launch_agent.agent_env({"HAGE_OPENCODE": "/opt/opencode"}) == {
        "HAGE_OPENCODE": "/opt/opencode"
    }
