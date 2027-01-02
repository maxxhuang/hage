"""`hage uninstall` (#679): it removes what hage wrote into each agent, stops hage, and removes
the tool its install channel needs. A dry run changes nothing. Tests never signal a process or
run uv: the stop and the uv steps are stubbed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage import discovery, launch_agent, uninstall
from hage.cli import _main
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.claude.hook import settings_path, shim_path
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.install import InstallChannel, install_channel
from hage.paths import is_default_home

AGENTS = ("claude", "omp", "pi", "agy")
REAL_OWNS_TOOL = uninstall.owns_tool
REAL_STOP = uninstall.stop_process


@pytest.fixture(autouse=True)
def stubbed(monkeypatch):
    calls: dict[str, list] = {"stop": [], "uv": []}

    def stop(pid, kind):
        calls["stop"].append((pid, kind))
        return True

    def uv(args):
        calls["uv"].append(args)
        return 0

    monkeypatch.setattr(uninstall, "stop_process", stop)
    monkeypatch.setattr(uninstall, "run_uv", uv)
    monkeypatch.setattr(uninstall, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(uninstall, "install_channel", lambda: InstallChannel("release", "0.0.0"))
    monkeypatch.setattr(uninstall, "owns_tool", lambda home: True)
    return calls


def running(paths, adapter):
    return running_daemon(
        paths,
        adapter,
        adapters={
            "fake": adapter,
            "claude": ClaudeAdapter(),
            "omp": OmpAdapter(),
            "pi": PiAdapter(),
            "agy": AgyAdapter(),
        },
    )


def test_a_prefix_without_a_uv_receipt_is_unmanaged(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(uninstall.sys, "prefix", str(tmp_path))
    assert install_channel().channel == "unmanaged"


@pytest.mark.parametrize(
    ("command", "kind", "matches"),
    [
        ("/x/.venv/bin/python -m hage daemon", "daemon", True),
        ("/x/bin/hage daemon", "daemon", True),
        ("/x/bin/hage --home /h web --port 8765", "web", True),
        ("/x/bin/hage web", "daemon", False),
        ("vim hage.py", "daemon", False),
        ("/x/bin/hage ls --name daemon", "daemon", False),
    ],
)
def test_a_process_is_hages_only_when_its_command_names_the_subcommand(
    command, kind, matches
) -> None:
    assert uninstall.command_is_hage(command, kind) is matches


async def test_the_daemon_ping_names_its_pid(paths, adapter) -> None:
    async with running(paths, adapter):
        assert (await call(paths, "daemon.ping"))["pid"] == os.getpid()


@pytest.mark.parametrize("agent", AGENTS)
async def test_a_dry_run_lists_each_agents_entry_shim_and_skill_and_removes_nothing(
    paths, adapter, agent
):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": agent})
        before = (await call(paths, "hook.status"))["hooks"][agent]
        plan = await call(paths, "uninstall.agents", {"dryRun": True})
        after = (await call(paths, "hook.status"))["hooks"][agent]
    listed = [i["path"] for a in plan["agents"] if a["agent"] == agent for i in a["paths"]]
    assert before["installed"] is True
    assert after["installed"] is True
    assert before["shim"] in listed
    assert before["skill"]["path"] in listed
    assert all(Path(p).exists() for p in listed)


@pytest.mark.parametrize("agent", AGENTS)
async def test_the_uninstall_agents_call_removes_each_agents_hook_shim_and_skill(
    paths, adapter, agent
):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": agent})
        await call(paths, "uninstall.agents", {"dryRun": False})
        state = (await call(paths, "hook.status"))["hooks"][agent]
    assert state["installed"] is False
    assert state["shimPresent"] is False
    assert state["skill"]["present"] is False


async def test_the_claude_entry_leaves_the_users_own_settings(paths, adapter):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        mine = settings_path().parent / "mine.txt"
        mine.write_text("mine")
        await call(paths, "uninstall.agents", {"dryRun": False})
    assert mine.read_text() == "mine"
    assert not shim_path(paths.home).exists()


async def test_a_dry_run_command_prints_the_plan_and_changes_nothing(
    paths, adapter, capsys, stubbed
):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        code = await _main(["--home", str(paths.home), "uninstall", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert f"remove   {shim_path(paths.home)}" in out
    assert f"entry    {settings_path()}" in out
    assert "uv tool uninstall hage" in out
    assert shim_path(paths.home).exists()
    assert stubbed == {"stop": [], "uv": []}


async def test_a_run_stops_the_daemon_removes_the_agents_then_the_tool(
    paths, adapter, capsys, stubbed
):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0
    assert not shim_path(paths.home).exists()
    assert stubbed["stop"] == [(os.getpid(), "daemon")]
    assert stubbed["uv"] == [["tool", "uninstall", "hage"]]


async def test_a_run_clears_the_stopped_on_purpose_mark_even_without_purge(
    paths, adapter, capsys, stubbed
):
    paths.stopped_marker.write_text("{}")
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0
    assert not paths.stopped_marker.exists()
    assert paths.home.exists()


async def test_an_unmanaged_install_is_refused_before_anything_changes(
    paths, adapter, capsys, stubbed, monkeypatch
):
    monkeypatch.setattr(uninstall, "install_channel", lambda: InstallChannel("unmanaged", "0.0.0"))
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 1
    assert shim_path(paths.home).exists()
    assert stubbed == {"stop": [], "uv": []}


async def test_a_real_run_without_a_terminal_needs_yes(paths, adapter, capsys, stubbed):
    async with running(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        code = await _main(["--home", str(paths.home), "uninstall"])
    assert code == 1
    assert shim_path(paths.home).exists()
    assert stubbed == {"stop": [], "uv": []}


async def test_a_home_other_than_the_default_keeps_the_tool(
    paths, adapter, capsys, stubbed, monkeypatch
):
    monkeypatch.setattr(uninstall, "owns_tool", REAL_OWNS_TOOL)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    out = capsys.readouterr().out
    assert code == 0
    assert stubbed["uv"] == []
    assert "kept    the hage tool" in out


def test_only_the_default_home_owns_the_tool(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert REAL_OWNS_TOOL(tmp_path / ".hage") is True
    assert REAL_OWNS_TOOL(tmp_path / "other") is False


async def test_purge_without_yes_refuses_and_keeps_the_home(paths, adapter, capsys, stubbed):
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--purge"])
    assert code == 1
    assert paths.home.exists()
    assert stubbed == {"stop": [], "uv": []}


def test_a_pid_that_is_not_hage_is_never_signalled(monkeypatch) -> None:
    killed: list[tuple[int, int]] = []
    vim = [discovery.Process(4242, 1, 0, ("/usr/bin/vim", "notes.md"))]
    monkeypatch.setattr(discovery, "table", lambda: vim)
    monkeypatch.setattr(discovery.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    assert REAL_STOP(4242, "daemon") is False
    assert killed == []


async def test_a_run_stops_the_hage_web_named_by_its_pid_file_first(
    paths, adapter, capsys, stubbed, monkeypatch
):
    (paths.home / "web-8765.pid").write_text("777")
    web = [discovery.Process(777, 1, 0, ("/x/bin/hage", "web", "--port", "8765"))]
    monkeypatch.setattr(discovery, "table", lambda: web)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0
    assert stubbed["stop"] == [(777, "web"), (os.getpid(), "daemon")]
    assert not (paths.home / "web-8765.pid").exists()


async def test_purge_removes_the_home_and_keeps_nothing_of_it(paths, adapter, capsys, stubbed):
    async with running(paths, adapter):
        assert await _main(["--home", str(paths.home), "uninstall", "--yes", "--purge"]) == 0
    assert not paths.home.exists()


async def test_a_dry_run_lists_the_launch_agent_it_would_unload_and_remove(
    paths, adapter, capsys, fake_launch_agent
):
    async with running(paths, adapter):
        await call(paths, "launchd.install", {"path": "/usr/bin", "python": "/venv/bin/python"})
        code = await _main(["--home", str(paths.home), "uninstall", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert f"remove  {fake_launch_agent.folder / 'com.hage.daemon.plist'}" in out
    assert "unload  launchd job com.hage.daemon" in out
    assert (fake_launch_agent.folder / "com.hage.daemon.plist").exists()
    assert fake_launch_agent.calls() == []


async def test_a_run_unloads_the_launch_agent_before_the_daemon_stops(
    paths, adapter, monkeypatch, fake_launch_agent
):
    seen_at_stop = []

    def stop(pid, kind):
        seen_at_stop.append(fake_launch_agent.calls())
        return True

    monkeypatch.setattr(uninstall, "stop_process", stop)
    async with running(paths, adapter):
        await call(paths, "launchd.install", {"path": "/usr/bin", "python": "/venv/bin/python"})
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0
    assert not (fake_launch_agent.folder / "com.hage.daemon.plist").exists()
    assert seen_at_stop == [
        [f"bootout gui/{os.getuid()}/com.hage.daemon", f"print gui/{os.getuid()}/com.hage.daemon"]
    ]


async def test_a_failed_unload_keeps_the_launch_agent_plist_and_the_daemon(
    paths, adapter, monkeypatch, fake_launch_agent, capsys
):
    stopped = []
    monkeypatch.setattr(uninstall, "stop_process", lambda pid, kind: stopped.append(pid) or True)
    async with running(paths, adapter):
        await call(paths, "launchd.install", {"path": "/usr/bin", "python": "/venv/bin/python"})
        fake_launch_agent.exit(5)
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 1
    assert "launchctl did not unload" in capsys.readouterr().err
    assert (fake_launch_agent.folder / "com.hage.daemon.plist").exists()
    assert stopped == []


async def test_a_run_removes_a_launch_agent_that_launchd_no_longer_has(
    paths, adapter, fake_launch_agent, capsys
):
    async with running(paths, adapter):
        await call(paths, "launchd.install", {"path": "/usr/bin", "python": "/venv/bin/python"})
        fake_launch_agent.gone()
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0, capsys.readouterr().err
    assert not (fake_launch_agent.folder / "com.hage.daemon.plist").exists()


async def test_a_run_unloads_the_web_launch_agent_before_hage_web_stops(
    paths, adapter, monkeypatch, fake_launch_agent
):
    (paths.home / "web-8765.pid").write_text("777")
    web = [discovery.Process(777, 1, 0, ("/x/bin/hage", "web", "--port", "8765"))]
    monkeypatch.setattr(discovery, "table", lambda: web)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    seen_at_stop = []

    def stop(pid, kind):
        seen_at_stop.append((pid, kind, fake_launch_agent.calls()))
        return True

    monkeypatch.setattr(uninstall, "stop_process", stop)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 0
    assert seen_at_stop[0] == (
        777,
        "web",
        [f"bootout gui/{os.getuid()}/com.hage.web", f"print gui/{os.getuid()}/com.hage.web"],
    )
    assert not (fake_launch_agent.folder / "com.hage.web.plist").exists()


async def test_a_dry_run_lists_the_web_launch_agent_it_would_unload_and_remove(
    paths, adapter, fake_launch_agent, capsys
):
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert f"remove  {fake_launch_agent.folder / 'com.hage.web.plist'}" in out
    assert "unload  launchd job com.hage.web" in out
    assert (fake_launch_agent.folder / "com.hage.web.plist").exists()
    assert fake_launch_agent.calls() == []


async def test_a_failed_web_unload_keeps_the_web_plist_and_the_daemon(
    paths, adapter, monkeypatch, fake_launch_agent, capsys
):
    stopped = []
    monkeypatch.setattr(uninstall, "stop_process", lambda pid, kind: stopped.append(pid) or True)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    fake_launch_agent.exit(5)
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    assert code == 1
    assert "launchctl did not unload com.hage.web" in capsys.readouterr().err
    assert (fake_launch_agent.folder / "com.hage.web.plist").exists()
    assert stopped == []


async def test_a_run_for_another_home_leaves_the_launch_agents_of_the_default_home(
    paths, adapter, monkeypatch, fake_launch_agent, capsys
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=paths.web_stderr
        )
    )
    launch_agent.write(
        launch_agent.daemon_job(
            python="/venv/bin/python", path_env="/usr/bin", stderr=paths.daemon_stderr
        )
    )
    async with running(paths, adapter):
        code = await _main(["--home", str(paths.home), "uninstall", "--yes"])
    out = capsys.readouterr().out
    assert code == 0
    assert "com.hage.web" not in out
    assert "com.hage.daemon" not in out
    assert fake_launch_agent.calls() == []
    assert (fake_launch_agent.folder / "com.hage.web.plist").exists()
    assert (fake_launch_agent.folder / "com.hage.daemon.plist").exists()


@pytest.mark.parametrize("refusal", ["no --yes and no terminal", "not installed by uv", "no uv"])
async def test_a_refused_uninstall_starts_no_daemon_and_keeps_the_stop_mark(
    paths, capsys, stubbed, monkeypatch, refusal
):
    from hage import control
    from hage.client import AUTOSTART_ENV, ping

    monkeypatch.setenv(AUTOSTART_ENV, "1")
    argv = ["--home", str(paths.home), "uninstall", "--yes"]
    if refusal == "no --yes and no terminal":
        argv.remove("--yes")
    elif refusal == "not installed by uv":
        monkeypatch.setattr(uninstall, "install_channel", lambda: InstallChannel("unmanaged", "0"))
    else:
        monkeypatch.setattr(uninstall, "uv_path", lambda: None)
    control.mark_stopped(paths, None)
    assert await _main(argv) == 1
    assert capsys.readouterr().err.startswith("hage uninstall: ")
    assert await ping(paths) is None
    assert paths.stopped_marker.exists()
    assert stubbed == {"stop": [], "uv": []}
