"""`hage web install` and `hage web uninstall` (#908): the LaunchAgent that keeps `hage web` up.
The plist folder and `launchctl` are fakes (conftest `fake_launch_agent`); no test loads a job,
signals a process that is not its own, or writes the real folder."""

from __future__ import annotations

import os
import plistlib
import sys

import pytest
from conftest import call, running_daemon

from hage import discovery, launch_agent, uninstall, update, web_agent
from hage.cli import _main
from hage.client import AUTOSTART_ENV, RemoteError, ping
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import is_default_home

WEB = "com.hage.web"


@pytest.fixture
def stops(monkeypatch):
    """A process that hage stops: each stop records its pid and kind, and reports it stopped."""
    recorded = []

    def stop(pid, kind):
        recorded.append((pid, kind))
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    return recorded


@pytest.fixture
def served(monkeypatch):
    """`hage web install` waits until a hage web answers on its port; a test says it does."""
    state = {"up": True}
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: state["up"])
    return state


@pytest.fixture(autouse=True)
def no_agent_binaries(monkeypatch):
    for name in launch_agent.AGENT_ENVS:
        monkeypatch.delenv(name, raising=False)


def running(paths, adapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()})


def read_plist(folder):
    return plistlib.loads((folder / f"{WEB}.plist").read_bytes())


def hand_made(folder):
    """A web plist that hage did not write: the same label, another body. Returns its bytes."""
    folder.mkdir(parents=True, exist_ok=True)
    data = plistlib.dumps({"Label": WEB, "ProgramArguments": ["/opt/old/hage", "web"]})
    (folder / f"{WEB}.plist").write_bytes(data)
    return data


async def test_install_writes_a_plist_that_runs_hage_web_on_the_port_and_keeps_it_up(
    paths, adapter, fake_launch_agent, stops, served
):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install", "--port", "9001"])
    assert code == 0
    assert read_plist(fake_launch_agent.folder) == {
        "Label": WEB,
        "ProgramArguments": [sys.executable, "-m", "hage", "web", "--port", "9001"],
        "EnvironmentVariables": {"PATH": os.environ["PATH"]},
        "KeepAlive": True,
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "StandardOutPath": str(paths.web_stderr),
        "StandardErrorPath": str(paths.web_stderr),
    }


async def test_install_carries_the_agent_binaries_of_the_shell_that_ran_it(
    paths, adapter, fake_launch_agent, stops, served, monkeypatch
):
    monkeypatch.setenv("HAGE_CODEX", "/opt/codex/bin/codex")
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": os.environ["PATH"],
        "HAGE_CODEX": "/opt/codex/bin/codex",
    }


async def test_install_carries_the_agent_home_folders_of_the_shell_and_nothing_else(
    paths, adapter, fake_launch_agent, stops, served, shell_agent_homes
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
    assert read_plist(fake_launch_agent.folder)["EnvironmentVariables"] == {
        "PATH": os.environ["PATH"],
        **shell_agent_homes,
    }


async def test_install_loads_the_web_job_after_it_unloads_the_old_one(
    paths, adapter, fake_launch_agent, stops, served
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{WEB}",
        f"print gui/{os.getuid()}/{WEB}",
        f"enable gui/{os.getuid()}/{WEB}",
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / f'{WEB}.plist'}",
    ]


async def test_install_stops_a_foreground_web_on_its_port_after_the_job_is_unloaded(
    paths, adapter, fake_launch_agent, stops, served, monkeypatch
):
    (paths.home / "web-9001.pid").write_text("777")
    (paths.home / "web-8765.pid").write_text("888")
    processes = [
        discovery.Process(777, 1, 0, ("/x/bin/hage", "web", "--port", "9001")),
        discovery.Process(888, 1, 0, ("/x/bin/hage", "web", "--port", "8765")),
    ]
    monkeypatch.setattr(discovery, "table", lambda: processes)
    seen_at_stop = []

    def stop(pid, kind):
        seen_at_stop.append(fake_launch_agent.calls())
        stops.append((pid, kind))
        return True

    monkeypatch.setattr(uninstall, "stop_process", stop)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install", "--port", "9001"])
    assert code == 0
    assert stops == [(777, "web")]
    assert seen_at_stop == [[f"bootout gui/{os.getuid()}/{WEB}", f"print gui/{os.getuid()}/{WEB}"]]
    assert not (paths.home / "web-9001.pid").exists()
    assert (paths.home / "web-8765.pid").exists()


async def test_install_refuses_a_plist_with_another_body_and_changes_nothing(
    paths, adapter, fake_launch_agent, stops, served, capsys
):
    before = hand_made(fake_launch_agent.folder)
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 1
    err = capsys.readouterr().err
    assert "web install --force" in err
    assert "web uninstall" in err
    assert (fake_launch_agent.folder / f"{WEB}.plist").read_bytes() == before
    assert not (fake_launch_agent.folder / f"{WEB}.plist.bak").exists()
    assert fake_launch_agent.calls() == []
    assert stops == []


async def test_install_force_replaces_the_plist_and_keeps_the_old_one_as_a_backup(
    paths, adapter, fake_launch_agent, stops, served, capsys
):
    before = hand_made(fake_launch_agent.folder)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install", "--force"])
    out = capsys.readouterr().out
    assert code == 0
    assert (fake_launch_agent.folder / f"{WEB}.plist.bak").read_bytes() == before
    assert read_plist(fake_launch_agent.folder)["ProgramArguments"][1:3] == ["-m", "hage"]
    assert f"{WEB}.plist.bak" in out


async def test_install_over_the_same_plist_writes_it_again_with_no_backup(
    paths, adapter, fake_launch_agent, stops, served
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
    assert not (fake_launch_agent.folder / f"{WEB}.plist.bak").exists()


async def test_install_refused_off_macos_writes_nothing(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "supported", lambda: False)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install"])
    assert code == 1
    assert "macOS only" in capsys.readouterr().err
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()
    assert fake_launch_agent.calls() == []


async def test_install_refused_for_a_home_that_is_not_the_default_writes_nothing(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "serves", lambda home: False)
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 1
    assert capsys.readouterr().err.strip() == (
        "hage web install: a LaunchAgent serves the default home (~/.hage) only"
    )
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()


@pytest.mark.parametrize("refusal", ["another home", "a hand-made plist", "a port out of range"])
async def test_a_refused_web_install_starts_no_daemon(
    paths, fake_launch_agent, monkeypatch, capsys, refusal
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    port = "8765"
    if refusal == "another home":
        monkeypatch.setattr(launch_agent, "serves", lambda home: False)
    elif refusal == "a hand-made plist":
        hand_made(fake_launch_agent.folder)
    else:
        port = "70000"
    assert await _main(["--home", str(paths.home), "web", "install", "--port", port]) == 1
    assert capsys.readouterr().err.startswith("hage web install: ")
    assert await ping(paths) is None
    assert fake_launch_agent.calls() == []


async def test_install_refuses_a_port_another_process_holds_before_it_writes_or_starts(
    paths, fake_launch_agent, monkeypatch, capsys, taken_port
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    code = await _main(["--home", str(paths.home), "web", "install", "--port", str(taken_port)])
    assert code == 1
    assert capsys.readouterr().err == (
        f"hage web install: port {taken_port} is in use by another process\n"
    )
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()
    assert fake_launch_agent.calls() == []
    assert await ping(paths) is None


async def test_install_keeps_its_own_web_on_a_port_it_holds(
    paths, adapter, fake_launch_agent, served, taken_port
):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install", "--port", str(taken_port)])
    assert code == 0


async def test_a_failed_unload_fails_the_install_and_keeps_the_plist(
    paths, adapter, fake_launch_agent, stops, served, capsys
):
    fake_launch_agent.exit(5)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install"])
    assert code == 1
    assert "launchctl" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{WEB}.plist").exists()


async def test_install_names_the_log_when_launchd_does_not_bring_web_up(
    paths, adapter, fake_launch_agent, stops, served, monkeypatch, capsys
):
    served["up"] = False
    monkeypatch.setattr(web_agent, "START_WAIT", 0.3)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "install"])
    assert code == 1
    err = capsys.readouterr().err
    assert "launchd did not bring hage web up" in err
    assert str(paths.web_stderr) in err


async def test_install_says_launchd_runs_hage_web_once_it_serves(
    paths, adapter, fake_launch_agent, stops, served, capsys
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
    assert "launchd runs hage web now" in capsys.readouterr().out


async def test_install_and_uninstall_leave_no_plist_and_unload_the_job(
    paths, adapter, fake_launch_agent, stops, served
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
        fake_launch_agent.reset()
        assert await _main(["--home", str(paths.home), "web", "uninstall"]) == 0
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()
    assert fake_launch_agent.calls() == [
        f"bootout gui/{os.getuid()}/{WEB}",
        f"print gui/{os.getuid()}/{WEB}",
    ]


async def test_web_uninstall_returns_only_after_launchd_no_longer_lists_the_job(
    paths, adapter, fake_launch_agent, stops, served
):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "web", "install"]) == 0
        fake_launch_agent.linger(2)
        assert await _main(["--home", str(paths.home), "web", "uninstall"]) == 0
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()
    assert fake_launch_agent.calls()[-3:] == [f"print gui/{os.getuid()}/{WEB}"] * 3


async def test_a_web_job_still_listed_after_the_wait_keeps_the_web_plist(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "UNLOAD_WAIT", 0.0)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    fake_launch_agent.linger(10**6)
    code = await _main(["--home", str(paths.home), "web", "uninstall"])
    assert code == 1
    assert "still lists" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{WEB}.plist").exists()


async def test_uninstall_with_no_web_plist_is_not_an_error(
    paths, adapter, fake_launch_agent, capsys
):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "web", "uninstall"])
    assert code == 0
    assert "no web LaunchAgent was installed" in capsys.readouterr().out


async def test_a_failed_web_unload_keeps_the_web_plist(paths, adapter, fake_launch_agent, capsys):
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    fake_launch_agent.exit(5)
    code = await _main(["--home", str(paths.home), "web", "uninstall"])
    assert code == 1
    assert "launchctl did not unload" in capsys.readouterr().err
    assert (fake_launch_agent.folder / f"{WEB}.plist").exists()


async def test_web_uninstall_of_another_home_refuses_and_leaves_the_default_homes_job(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    code = await _main(["--home", str(paths.home), "web", "uninstall"])
    assert code == 1
    assert capsys.readouterr().err.strip() == (
        "hage web uninstall: a LaunchAgent serves the default home (~/.hage) only"
    )
    assert fake_launch_agent.calls() == []
    assert (fake_launch_agent.folder / f"{WEB}.plist").exists()


async def test_web_uninstall_starts_no_daemon_when_none_is_up(
    paths, fake_launch_agent, monkeypatch
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    code = await _main(["--home", str(paths.home), "web", "uninstall"])
    assert code == 0
    assert await ping(paths) is None
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()


def test_the_web_follows_updates_only_when_no_web_job_runs_it():
    assert update.supervised_by_web_job({"XPC_SERVICE_NAME": WEB})
    assert not update.supervised_by_web_job({"XPC_SERVICE_NAME": "com.hage.daemon"})
    assert not update.supervised_by_web_job({})


async def test_the_launchd_web_install_method_rejects_a_port_that_is_not_a_port(paths, adapter):
    async with running(paths, adapter):
        with pytest.raises(RemoteError, match="port"):
            await call(
                paths,
                "launchd.webInstall",
                {"path": "/usr/bin", "python": "/venv/bin/python", "port": "8765"},
            )


@pytest.mark.parametrize("port", ["0", "-1"])
async def test_web_install_refuses_a_port_zero_or_below_and_starts_nothing(
    paths, fake_launch_agent, monkeypatch, capsys, port
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    monkeypatch.setattr(
        web_agent, "connect_or_start", lambda paths: pytest.fail("started a daemon")
    )
    assert await _main(["--home", str(paths.home), "web", "install", "--port", port]) == 1
    assert capsys.readouterr().err == "hage web install: port is a number from 1 to 65535\n"
    assert await ping(paths) is None
    assert fake_launch_agent.calls() == []
    assert not (fake_launch_agent.folder / f"{WEB}.plist").exists()


async def test_bare_hage_web_refuses_port_zero_before_it_serves(paths, monkeypatch, capsys):
    from hage import cli

    served: list[int] = []

    async def web(paths, port, open_browser):
        served.append(port)
        return 0

    monkeypatch.setattr(cli, "_web", web)
    code = await _main(["--home", str(paths.home), "web", "--port", "0"])
    assert code == 1
    assert served == []
    assert capsys.readouterr().err == "hage web: port is a number from 1 to 65535\n"
