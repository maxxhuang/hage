"""A CLI call starts no second daemon when a loaded launchd job runs the default home's daemon (#690)."""

from __future__ import annotations

import asyncio
import os
import plistlib
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import short_root

from hage import client as client_module
from hage import launch_agent
from hage.client import DaemonUnreachable, connect_or_start
from hage.paths import Paths

LABEL = "com.hage.daemon"


@pytest.fixture
def root(monkeypatch):
    root = short_root()
    (root / "home").mkdir()
    monkeypatch.setenv("HOME", str(root / "home"))
    monkeypatch.setenv(launch_agent.AGENTS_DIR_ENV, str(root / "home" / "Library" / "LaunchAgents"))
    monkeypatch.delenv("HAGE_HOME", raising=False)
    monkeypatch.setenv("HAGE_AUTOSTART", "1")
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def launchctl(root, monkeypatch):
    """A fake `launchctl` first on PATH: it records each call and exits with the code in `exit`."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    calls = root / "launchctl.calls"
    exit_code = root / "launchctl.exit"
    exit_code.write_text("0")
    script = bin_dir / "launchctl"
    script.write_text(
        f'#!/bin/sh\necho "$@" >> "{calls}"\n'
        f'[ -f "{root}/launchctl.$1.exit" ] && exit "$(cat "{root}/launchctl.$1.exit")"\n'
        f'exit "$(cat "{exit_code}")"\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return SimpleNamespace(
        calls=calls,
        lines=lambda: calls.read_text().splitlines() if calls.exists() else [],
        exit=lambda code: exit_code.write_text(str(code)),
        exit_for=lambda verb, code: (root / f"launchctl.{verb}.exit").write_text(str(code)),
    )


@pytest.fixture
def spawned(monkeypatch):
    """The argv of every process the client starts. A daemon is never the real interpreter."""
    started = []
    spawn = asyncio.create_subprocess_exec

    async def record(*args, **kwargs):
        started.append(args[0])
        return await spawn(*args, **kwargs)

    monkeypatch.setattr(client_module.asyncio, "create_subprocess_exec", record)
    monkeypatch.setattr(client_module.sys, "executable", "/usr/bin/false")
    return started


def default_paths(root: Path) -> Paths:
    return Paths.resolve(ledger=root / "ledger").ensure()


def loaded_plist(home: Path, env: dict[str, str] | None = None) -> None:
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    body: dict = {"Label": LABEL, "KeepAlive": True, "RunAtLoad": True}
    if env is not None:
        body["EnvironmentVariables"] = env
    (agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(body))


async def test_the_autostart_switch_off_leaves_a_loaded_job_alone(
    root, launchctl, spawned, monkeypatch
):
    loaded_plist(root / "home")
    monkeypatch.setenv(client_module.AUTOSTART_ENV, "0")

    with pytest.raises(client_module.DaemonUnreachable, match="not running"):
        await connect_or_start(default_paths(root))

    assert launchctl.lines() == []
    assert spawned == []


async def test_a_loaded_job_is_kickstarted_and_the_cli_starts_no_daemon(
    root, launchctl, spawned, monkeypatch
):
    loaded_plist(root / "home")

    async def connect(paths):
        # launchd binds the socket once it is kicked.
        if not launchctl.lines():
            raise FileNotFoundError(paths.socket)
        return client_module.Client(asyncio.StreamReader(), SimpleNamespace(close=lambda: None))

    monkeypatch.setattr(client_module.Client, "connect", staticmethod(connect))

    await (await connect_or_start(default_paths(root))).close()

    assert launchctl.lines() == [f"kickstart gui/{os.getuid()}/{LABEL}"]
    assert spawned == ["launchctl"]


async def test_a_loaded_job_that_never_binds_the_socket_is_not_replaced(
    root, launchctl, spawned, monkeypatch
):
    loaded_plist(root / "home")
    monkeypatch.setattr(client_module, "START_TIMEOUT", 0.3)
    paths = default_paths(root)

    with pytest.raises(DaemonUnreachable) as exc:
        await connect_or_start(paths)

    assert "launchd" in str(exc.value)
    assert str(paths.log) in str(exc.value)
    assert spawned == ["launchctl"]


@pytest.mark.parametrize("kick", [1, launch_agent.NOT_LOADED])
async def test_a_job_that_is_not_loaded_leaves_the_start_to_the_cli(root, launchctl, spawned, kick):
    loaded_plist(root / "home")
    launchctl.exit_for("kickstart", kick)
    launchctl.exit_for("print", launch_agent.NOT_LOADED)

    with pytest.raises(DaemonUnreachable):
        await connect_or_start(default_paths(root))

    assert spawned[0] == "launchctl"
    assert "/usr/bin/false" in spawned


@pytest.mark.parametrize("case", ["another_home", "plist_for_another_home", "no_plist"])
async def test_the_job_is_kicked_only_for_the_default_home_it_runs(root, launchctl, spawned, case):
    other = root / "other"
    if case != "no_plist":
        env = {"HAGE_HOME": str(other)} if case == "plist_for_another_home" else None
        loaded_plist(root / "home", env=env)
    paths = Paths.resolve(other if case == "another_home" else None, ledger=root / "ledger")
    paths.ensure()

    with pytest.raises(DaemonUnreachable):
        await connect_or_start(paths)

    assert launchctl.lines() == []
    assert spawned == ["/usr/bin/false"]


async def test_no_launchctl_binary_falls_back_to_the_cli_start(root, spawned, monkeypatch):
    loaded_plist(root / "home")
    empty = root / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    with pytest.raises(DaemonUnreachable):
        await connect_or_start(default_paths(root))

    assert spawned == ["launchctl", "/usr/bin/false"]


@pytest.mark.parametrize("body", [["not", "a", "dict"], {"EnvironmentVariables": ["x"]}])
async def test_a_plist_of_the_wrong_shape_falls_back_to_the_cli_start(
    root, launchctl, spawned, body
):
    agents = root / "home" / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(body))

    with pytest.raises(DaemonUnreachable):
        await connect_or_start(default_paths(root))

    assert launchctl.lines() == []
    assert spawned == ["/usr/bin/false"]


async def test_a_failed_kick_of_a_loaded_job_starts_no_daemon(root, launchctl, spawned):
    loaded_plist(root / "home")
    launchctl.exit_for("kickstart", 1)

    with pytest.raises(DaemonUnreachable, match="exited 1"):
        await connect_or_start(default_paths(root))

    assert "/usr/bin/false" not in spawned


async def test_a_launchctl_that_hangs_is_killed_and_reaped(root, monkeypatch):
    loaded_plist(root / "home")
    bin_dir = root / "hang-bin"
    bin_dir.mkdir()
    script = bin_dir / "launchctl"
    script.write_text("#!/bin/sh\nexec sleep 30\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(client_module, "LAUNCHCTL_LIMIT", 0.2)
    processes = []
    spawn = asyncio.create_subprocess_exec

    async def record(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(client_module.asyncio, "create_subprocess_exec", record)

    with pytest.raises(DaemonUnreachable, match="did not return"):
        await connect_or_start(default_paths(root))

    assert processes[0].returncode is not None


async def test_a_daemon_stopped_on_purpose_is_not_started_by_a_command(
    root, launchctl, spawned, monkeypatch
):
    loaded_plist(root / "home")
    paths = default_paths(root)
    paths.stopped_marker.write_text("{}")

    with pytest.raises(DaemonUnreachable, match="hage daemon start"):
        await connect_or_start(paths)

    assert launchctl.lines() == []
    assert spawned == []


async def test_uninstall_may_reach_a_daemon_that_was_stopped_on_purpose(root, spawned, monkeypatch):
    monkeypatch.setattr(client_module, "START_TIMEOUT", 0.3)
    paths = default_paths(root)
    paths.stopped_marker.write_text("{}")

    with pytest.raises(DaemonUnreachable) as exc:
        await connect_or_start(paths, ignore_stop=True)

    assert "stopped with" not in str(exc.value)
    assert spawned == ["/usr/bin/false"]
