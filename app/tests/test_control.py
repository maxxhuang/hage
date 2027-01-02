"""`hage daemon start|stop|restart|status` and `hage web start|stop|restart|status` (#909).

The LaunchAgents and `systemctl` are fakes (conftest `fake_launch_agent`, `fake_systemctl`); the
process table and the signal to a pid are fakes, so no test signals a process that is not its own."""

from __future__ import annotations

import asyncio
import json
import os
import plistlib
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import call, running_daemon
from waits import until

from hage import cli, discovery, jsonrpc, launch_agent, uninstall, update, version_check, web_agent
from hage import control as control_module
from hage import web as web_module
from hage.cli import _main
from hage.client import DaemonUnreachable, ping
from hage.paths import Paths, is_default_home

REAL_SERVES = launch_agent.serves
CALLER_CHECK_ANSWERS = {"daemon.ping": {"pid": 4242}, "agent.sessionEnv": {"names": []}}


async def never_answers_the_caller_check(paths, answers: dict) -> asyncio.Server:
    """A daemon that answers each method but `control.daemon`, so the caller check times out."""

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if message["method"] != "control.daemon":
                writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
                await writer.drain()

    return await asyncio.start_unix_server(daemon, path=str(paths.socket))


async def silent_daemon(reader, writer) -> None:
    """A daemon that takes every connection and never answers."""
    while await jsonrpc.read_message(reader) is not None:
        pass


async def serve_silent_daemon(paths) -> asyncio.Server:
    return await asyncio.start_unix_server(silent_daemon, path=str(paths.socket))


async def serve_answers(paths, answers: dict) -> asyncio.Server:
    """A daemon that answers each method from `answers`."""

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
            await writer.drain()

    return await asyncio.start_unix_server(daemon, path=str(paths.socket))


def write_web_info(paths, info: dict, port: int = 8765) -> None:
    uninstall.web_info_path(paths.home, port).write_text(json.dumps(info))


def sigterm_daemon(monkeypatch, d) -> list[tuple[int, str]]:
    """`stop_process` sends SIGTERM to the in-process daemon: its own handler ends `serve`."""
    loop = asyncio.get_running_loop()
    sent: list[tuple[int, str]] = []

    def stop(pid: int, kind: str) -> bool:
        sent.append((pid, kind))
        loop.call_soon_threadsafe(lambda: d._stop_future.done() or d._stop_future.set_result(None))
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    return sent


async def test_daemon_stop_ends_the_daemon_and_leaves_it_stopped_on_purpose(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    async with running_daemon(paths, adapter) as d:
        sent = sigterm_daemon(monkeypatch, d)
        code = await _main(["--home", str(paths.home), "daemon", "stop"])
        assert await ping(paths) is None
    assert code == 0
    assert sent == [(os.getpid(), "daemon")]
    assert paths.stopped_marker.exists()
    assert fake_launch_agent.calls() == []
    assert "hage daemon stop" in capsys.readouterr().out


async def test_daemon_stop_with_no_daemon_still_leaves_the_mark(paths, monkeypatch, capsys):
    code = await _main(["--home", str(paths.home), "daemon", "stop"])
    assert code == 0
    assert paths.stopped_marker.exists()
    assert "was not running" in capsys.readouterr().out


async def test_daemon_stop_before_the_home_exists_still_leaves_the_mark(paths, capsys):
    home = Paths.resolve(paths.home / "new", ledger=paths.ledger)
    code = await _main(["--home", str(home.home), "daemon", "stop"])
    assert code == 0, capsys.readouterr().err
    assert home.stopped_marker.exists()


async def test_daemon_status_names_the_pid_and_the_code_the_daemon_runs(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "status"])
    out = capsys.readouterr().out
    assert code == 0
    assert "daemon: running" in out
    assert f"pid         {os.getpid()}" in out
    assert "installed   matches the installed hage" in out


async def test_daemon_status_flags_a_daemon_that_runs_other_code(
    paths, adapter, monkeypatch, capsys
):
    real_ping = control_module.ping

    async def ping_from_elsewhere(paths):
        answer = await real_ping(paths)
        return answer and {**answer, "codePath": "/elsewhere/hage"}

    monkeypatch.setattr(control_module, "ping", ping_from_elsewhere)
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "status"])
        out = capsys.readouterr().out
        assert code == 0
        assert "NOT the installed hage" in out
        assert "/elsewhere/hage" in out
        assert "hage daemon restart" in out
        assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["notInstalledReason"] == version_check.CODE_PATH


async def test_daemon_status_json_gives_the_same_facts(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["running"] is True
    assert facts["pid"] == os.getpid()
    assert facts["matchesInstalled"] is True
    assert facts["notInstalledReason"] is None
    assert facts["stoppedOnPurpose"] is False


async def test_daemon_status_says_not_installed_when_the_installed_version_differs(
    paths, adapter, monkeypatch, capsys
):
    monkeypatch.setattr(version_check, "installed", lambda: "9.9.9")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "status"])
        out = capsys.readouterr().out
        assert code == 0
        assert "matches the installed hage" not in out
        assert "NOT the installed hage (installed is 9.9.9)" in out
        assert "hage daemon restart" in out
        assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["matchesInstalled"] is False
    assert facts["notInstalledReason"] == "installed is 9.9.9"


async def test_daemon_status_says_not_installed_when_the_code_changed_after_it_loaded(
    paths, adapter, monkeypatch, capsys
):
    monkeypatch.setattr(version_check, "code_changed_at", lambda: version_check.LOADED_AT + 60)
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "status"])
        out = capsys.readouterr().out
        assert code == 0
        assert "NOT the installed hage (but its code changed on disk since it started)" in out
        assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["notInstalledReason"] == "but its code changed on disk since it started"


async def test_daemon_status_says_a_stopped_daemon_is_stopped_on_purpose(paths, capsys):
    control_module.mark_stopped(paths, None)
    code = await _main(["--home", str(paths.home), "daemon", "status"])
    out = capsys.readouterr().out
    assert code == 0
    assert "daemon: not running" in out
    assert "stopped on purpose" in out


async def test_daemon_status_says_a_daemon_that_does_not_answer_and_exits_1(
    paths, monkeypatch, capsys
):
    monkeypatch.setattr(control_module, "CHECK_WAIT", 0.3)
    server = await serve_silent_daemon(paths)
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "status"])
    finally:
        server.close()
    err = capsys.readouterr().err
    assert code == 1
    assert "takes connections but does not answer them" in err
    assert f"lsof -t {paths.lock}" in err


async def test_daemon_status_json_of_a_daemon_that_does_not_answer_has_null_facts(
    paths, monkeypatch, capsys
):
    monkeypatch.setattr(control_module, "CHECK_WAIT", 0.3)
    server = await serve_silent_daemon(paths)
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "status", "--json"])
    finally:
        server.close()
    facts = json.loads(capsys.readouterr().out)
    assert code == 1
    assert set(facts) == {
        "running",
        "answers",
        "stoppedOnPurpose",
        "pid",
        "version",
        "startedAt",
        "codePath",
        "installedCodePath",
        "matchesInstalled",
        "notInstalledReason",
        "owner",
    }
    assert facts["running"] is True
    assert facts["answers"] is False
    assert facts["matchesInstalled"] is None
    assert facts["notInstalledReason"] is None
    assert facts["owner"] is None
    assert facts["pid"] is None
    assert facts["installedCodePath"] == version_check.CODE_PATH


async def test_daemon_status_says_the_owner_is_unknown_when_only_the_job_check_is_silent(
    paths, monkeypatch, capsys
):
    monkeypatch.setattr(control_module, "CHECK_WAIT", 0.3)
    answers = {
        "daemon.ping": {
            "pid": 4242,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
            "codePath": version_check.CODE_PATH,
        },
        "agent.sessionEnv": {"names": []},
    }

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if message["method"] != "update.status":
                writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
                await writer.drain()

    server = await asyncio.start_unix_server(daemon, path=str(paths.socket))
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "status"])
    finally:
        server.close()
    out = capsys.readouterr().out
    assert code == 0
    assert "pid         4242" in out
    assert "owner       unknown: the job check got no answer" in out
    assert "none:" not in out


async def test_daemon_start_waits_the_caller_limit_not_the_status_limit(paths, monkeypatch, capsys):
    """No status limit lets a ping answer, so start must wait on its own limit."""
    monkeypatch.setattr(control_module, "CHECK_WAIT", 0.0)
    monkeypatch.setattr(control_module, "CALLER_WAIT", 5.0)
    server = await serve_answers(
        paths,
        {
            "daemon.ping": {
                "pid": 4242,
                "version": version_check.RUNNING,
                "codeLoadedAt": version_check.LOADED_AT,
                "codePath": version_check.CODE_PATH,
            },
            "agent.sessionEnv": {"names": []},
        },
    )
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "start"])
    finally:
        server.close()
    out = capsys.readouterr().out
    assert code == 0
    assert "daemon: running" in out


async def test_daemon_start_names_itself_and_the_caller_limit_when_the_daemon_goes_silent(
    paths, monkeypatch, capsys
):
    """The caller check passes on the first ping; the daemon then stops answering the ping
    that `start` makes for its own facts."""
    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    control_module.mark_stopped(paths, None)
    pings = []

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if message["method"] == "daemon.ping":
                pings.append(message)
                if len(pings) > 1:
                    continue
            answer = CALLER_CHECK_ANSWERS.get(message["method"], {})
            writer.write(jsonrpc.result(message["id"], answer))
            await writer.drain()

    server = await asyncio.start_unix_server(daemon, path=str(paths.socket))
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "start"])
    finally:
        server.close()
    err = capsys.readouterr().err
    assert code == 1
    assert (
        "hage daemon start: the daemon takes connections but does not answer them within 0.5 s."
        in err
    )
    assert control_module.stopped_mark(paths) is not None


@pytest.mark.parametrize("reply", ["closes", "errors"])
async def test_daemon_status_keeps_its_facts_when_the_job_check_gets_no_answer(
    paths, monkeypatch, capsys, reply
):
    answers = {
        "daemon.ping": {
            "pid": 4242,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
            "codePath": version_check.CODE_PATH,
        },
        "agent.sessionEnv": {"names": []},
    }

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if message["method"] == "update.status" and reply == "closes":
                writer.close()
                return
            if message["method"] == "update.status":
                writer.write(jsonrpc.error(message["id"], -32000, "no job"))
            else:
                writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
            await writer.drain()

    server = await asyncio.start_unix_server(daemon, path=str(paths.socket))
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "status", "--json"])
    finally:
        server.close()
    facts = json.loads(capsys.readouterr().out)
    assert code == 0
    assert facts["answers"] is True
    assert facts["pid"] == 4242
    assert facts["owner"] is None


async def test_daemon_status_json_says_the_daemon_answers_or_runs_none(paths, adapter, capsys):
    assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"] is None
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "daemon", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"] is True


async def test_daemon_start_clears_the_mark_and_bootstraps_the_job(
    paths, fake_launch_agent, monkeypatch, capsys
):
    control_module.mark_stopped(paths, None)
    fake_launch_agent.folder.mkdir(parents=True)
    (fake_launch_agent.folder / "com.hage.daemon.plist").write_bytes(b"plist")

    async def ping_once_bootstrapped(paths):
        if not fake_launch_agent.calls():
            return None
        return {"pid": 4321, "version": "0.1.0", "codeLoadedAt": 0, "codePath": "/x"}

    monkeypatch.setattr(control_module, "ping", ping_once_bootstrapped)
    code = await _main(["--home", str(paths.home), "daemon", "start"])
    assert code == 0
    assert not paths.stopped_marker.exists()
    assert fake_launch_agent.calls() == [
        f"enable gui/{os.getuid()}/com.hage.daemon",
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / 'com.hage.daemon.plist'}",
    ]
    assert "launchd runs the daemon now" in capsys.readouterr().out


async def test_daemon_start_when_one_runs_prints_its_status_and_starts_nothing(
    paths, adapter, fake_launch_agent, capsys
):
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "start"])
    assert code == 0
    assert fake_launch_agent.calls() == []
    assert "daemon: running" in capsys.readouterr().out


async def test_daemon_start_without_a_job_starts_the_daemon_the_lazy_way(
    paths, fake_launch_agent, monkeypatch
):
    control_module.mark_stopped(paths, None)
    started = []

    async def lazy(paths, *args, **kwargs):
        started.append(paths.stopped_marker.exists())
        return _Closed()

    monkeypatch.setattr(control_module, "connect_or_start", lazy)
    monkeypatch.setattr(control_module, "ping", _never_answers)
    code = await _main(["--home", str(paths.home), "daemon", "start"])
    assert code == 0
    assert started == [False]
    assert fake_launch_agent.calls() == []


class _Closed:
    async def close(self) -> None:
        return None


async def _never_answers(paths):
    return None


async def test_daemon_stop_under_launchd_unloads_the_job_and_stops_the_daemon(
    paths, adapter, fake_launch_agent, monkeypatch
):
    job_plist(fake_launch_agent)
    async with running_daemon(paths, adapter) as d:
        sigterm_daemon(monkeypatch, d)
        code = await _main(["--home", str(paths.home), "daemon", "stop"])
        assert await ping(paths) is None
    assert code == 0
    assert fake_launch_agent.calls() == [
        f"disable gui/{os.getuid()}/com.hage.daemon",
        f"bootout gui/{os.getuid()}/com.hage.daemon",
        f"print gui/{os.getuid()}/com.hage.daemon",
    ]
    assert control_module.stopped_mark(paths) == {
        "supervisor": {"kind": "launchd", "label": "com.hage.daemon"}
    }


async def test_daemon_stop_under_launchd_returns_only_after_launchd_no_longer_lists_the_job(
    paths, adapter, fake_launch_agent, monkeypatch
):
    job_plist(fake_launch_agent)
    fake_launch_agent.linger(2)
    async with running_daemon(paths, adapter) as d:
        sigterm_daemon(monkeypatch, d)
        assert await _main(["--home", str(paths.home), "daemon", "stop"]) == 0
    assert fake_launch_agent.calls() == [
        f"disable gui/{os.getuid()}/com.hage.daemon",
        f"bootout gui/{os.getuid()}/com.hage.daemon",
        f"print gui/{os.getuid()}/com.hage.daemon",
        f"print gui/{os.getuid()}/com.hage.daemon",
        f"print gui/{os.getuid()}/com.hage.daemon",
    ]


async def test_daemon_stop_that_times_out_still_leaves_the_job_disabled(
    paths, adapter, fake_launch_agent, monkeypatch
):
    job_plist(fake_launch_agent)
    fake_launch_agent.linger(1000)
    monkeypatch.setattr(launch_agent, "UNLOAD_WAIT", 0.0)
    async with running_daemon(paths, adapter) as d:
        sigterm_daemon(monkeypatch, d)
        assert await _main(["--home", str(paths.home), "daemon", "stop"]) == 1
    assert fake_launch_agent.calls()[0] == f"disable gui/{os.getuid()}/com.hage.daemon"


async def test_daemon_stop_with_no_daemon_still_unloads_the_job(paths, fake_launch_agent, capsys):
    job_plist(fake_launch_agent)
    code = await _main(["--home", str(paths.home), "daemon", "stop"])
    assert code == 0
    assert fake_launch_agent.calls() == [
        f"disable gui/{os.getuid()}/com.hage.daemon",
        f"bootout gui/{os.getuid()}/com.hage.daemon",
        f"print gui/{os.getuid()}/com.hage.daemon",
    ]
    assert "was not running" in capsys.readouterr().out


async def test_a_failed_unload_keeps_the_daemon_running_and_clears_the_mark(
    paths, adapter, fake_launch_agent, monkeypatch, capsys
):
    job_plist(fake_launch_agent)
    fake_launch_agent.exit(5)
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "stop"])
        assert await ping(paths) is not None
    assert code == 1
    assert not paths.stopped_marker.exists()
    assert "launchctl did not unload" in capsys.readouterr().err


def job_plist(fake_launch_agent) -> None:
    fake_launch_agent.folder.mkdir(parents=True, exist_ok=True)
    (fake_launch_agent.folder / "com.hage.daemon.plist").write_bytes(b"plist")


async def test_daemon_stop_under_systemd_stops_the_unit_and_says_so(
    paths, adapter, fake_systemctl, monkeypatch
):
    monkeypatch.setattr(
        update, "supervisor", lambda *a, **k: update.Supervisor("systemd", "hage.service")
    )
    async with running_daemon(paths, adapter) as d:
        sigterm_daemon(monkeypatch, d)
        code = await _main(["--home", str(paths.home), "daemon", "stop"])
        assert await ping(paths) is None
    assert code == 0
    assert fake_systemctl.calls() == ["--user stop hage.service"]
    assert control_module.stopped_mark(paths) == {
        "supervisor": {"kind": "systemd", "unit": "hage.service"}
    }


async def test_daemon_start_after_a_systemd_stop_starts_the_recorded_unit(
    paths, fake_systemctl, monkeypatch, capsys
):
    control_module.mark_stopped(paths, update.Supervisor("systemd", "hage.service"))

    async def ping_once_started(paths):
        if not fake_systemctl.calls():
            return None
        return {"pid": 4321, "version": "0.1.0", "codeLoadedAt": 0, "codePath": "/x"}

    monkeypatch.setattr(control_module, "ping", ping_once_started)
    assert await _main(["--home", str(paths.home), "daemon", "start"]) == 0
    assert fake_systemctl.calls() == ["--user start hage.service"]
    assert not paths.stopped_marker.exists()


@pytest.fixture
def restarts(monkeypatch):
    """A daemon restart that records its arguments, and does not restart anything."""
    calls: list[dict] = []

    async def fake_restart(paths, *, pid, supervisor, expected):
        calls.append(
            {
                "pid": pid,
                "supervisor": supervisor,
                "expected": expected,
                "marker": paths.update_marker.exists(),
            }
        )

    monkeypatch.setattr(update, "restart_daemon", fake_restart)
    monkeypatch.setattr(update, "DRAIN_POLL", 0.01)
    monkeypatch.setattr(update, "DRAIN_LIMIT", 0.3)
    return calls


async def test_daemon_restart_drains_then_restarts_and_marks_a_resume(paths, adapter, restarts):
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "daemon", "restart"])
    assert code == 0
    assert len(restarts) == 1
    assert restarts[0]["expected"] == version_check.installed()
    assert restarts[0]["marker"] is True
    assert json.loads(paths.update_marker.read_text()) == {"resume": True}


async def test_daemon_restart_with_a_busy_session_and_no_terminal_changes_nothing(
    paths, adapter, restarts, capsys
):
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]
        adapter.created[-1].hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "long", "wait": False})
        await asyncio.sleep(0.05)
        code = await _main(["--home", str(paths.home), "daemon", "restart", "--now"])
    err = capsys.readouterr().err
    assert code == 1
    assert restarts == []
    assert not paths.update_marker.exists()
    assert "Nothing changed" in err
    assert "hage daemon restart: stopping now" in err
    assert "hage update" not in err


async def test_daemon_restart_with_no_daemon_starts_one_and_restarts_nothing(
    paths, restarts, monkeypatch, capsys
):
    started = []

    async def lazy(paths, *args, **kwargs):
        started.append(True)
        return _Closed()

    monkeypatch.setattr(control_module, "connect_or_start", lazy)
    monkeypatch.setattr(control_module, "ping", _never_answers)
    code = await _main(["--home", str(paths.home), "daemon", "restart"])
    assert code == 0
    assert started == [True]
    assert restarts == []


WEB_LABEL = "com.hage.web"


@pytest.fixture
def web_pids(monkeypatch):
    """The process table for `hage web`: pid 777 runs `hage web` on the port in its pid file."""
    running = {
        777: ("/venv/bin/python", "-m", "hage", "web", "--port", "8765"),
        888: ("/venv/bin/python", "-m", "hage", "web", "--port", "9002"),
    }
    monkeypatch.setattr(discovery, "argv_of", lambda pid: running.get(pid))
    monkeypatch.setattr(uninstall, "argv_of", lambda pid: running.get(pid))
    stopped: list[tuple[int, str]] = []

    def stop(pid, kind):
        stopped.append((pid, kind))
        running.pop(pid, None)
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    monkeypatch.setattr(uninstall, "stop_process", stop)
    return stopped


def web_pid_file(paths, port: int = 8765, pid: int = 777) -> None:
    (paths.home / f"web-{port}.pid").write_text(str(pid))


def web_job(fake_launch_agent) -> None:
    fake_launch_agent.folder.mkdir(parents=True, exist_ok=True)
    (fake_launch_agent.folder / f"{WEB_LABEL}.plist").write_bytes(b"plist")


async def test_web_status_names_the_port_and_the_pid_of_a_running_web(paths, web_pids, capsys):
    web_pid_file(paths)
    code = await _main(["--home", str(paths.home), "web", "status"])
    out = capsys.readouterr().out
    assert code == 0
    assert "web: running on port 8765 (pid 777)" in out


async def test_web_status_says_when_no_web_runs(paths, web_pids, capsys):
    code = await _main(["--home", str(paths.home), "web", "status"])
    assert code == 0
    assert "web: not running" in capsys.readouterr().out


async def test_web_stop_ends_a_foreground_web_and_removes_its_pid_file(paths, web_pids):
    web_pid_file(paths)
    code = await _main(["--home", str(paths.home), "web", "stop"])
    assert code == 0
    assert web_pids == [(777, "web")]
    assert not (paths.home / "web-8765.pid").exists()


async def test_web_stop_under_its_job_unloads_the_job_first(paths, web_pids, fake_launch_agent):
    web_job(fake_launch_agent)
    web_pid_file(paths)
    code = await _main(["--home", str(paths.home), "web", "stop"])
    assert code == 0
    assert fake_launch_agent.calls() == [
        f"disable gui/{os.getuid()}/{WEB_LABEL}",
        f"bootout gui/{os.getuid()}/{WEB_LABEL}",
        f"print gui/{os.getuid()}/{WEB_LABEL}",
    ]
    assert (fake_launch_agent.folder / f"{WEB_LABEL}.plist").exists()


async def test_web_stop_before_the_home_exists_says_hage_web_was_not_running(paths, capsys):
    home = paths.home / "new"
    code = await _main(["--home", str(home), "web", "stop"])
    assert code == 0, capsys.readouterr().err
    assert "hage web was not running" in capsys.readouterr().out


async def test_web_stop_under_a_job_that_launchd_no_longer_has_still_stops_hage_web(
    paths, web_pids, fake_launch_agent, capsys
):
    web_job(fake_launch_agent)
    web_pid_file(paths)
    fake_launch_agent.gone()
    code = await _main(["--home", str(paths.home), "web", "stop"])
    assert code == 0, capsys.readouterr().err
    assert web_pids == [(777, "web")]


async def test_web_start_runs_a_detached_web_on_the_port(paths, monkeypatch, capsys):
    spawned: list[list[str]] = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: bool(spawned))
    code = await _main(["--home", str(paths.home), "web", "start", "--port", "9001"])
    assert code == 0
    assert spawned == [
        [sys.executable, "-m", "hage", "--home", str(paths.home), "web", "--port", "9001"]
    ]
    assert "hage web start: running on port 9001" in capsys.readouterr().out


def test_a_detached_process_starts_in_a_new_session(tmp_path, monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(control_module.subprocess, "Popen", lambda cmd, **kw: seen.append(kw))
    control_module.spawn_detached(["hage", "web"], tmp_path / "web.stderr")
    assert seen[0]["start_new_session"] is True


async def test_web_start_under_its_job_bootstraps_the_job_and_starts_nothing_by_hand(
    paths, fake_launch_agent, monkeypatch
):
    web_job(fake_launch_agent)
    spawned: list = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: bool(fake_launch_agent.calls()))
    code = await _main(["--home", str(paths.home), "web", "start"])
    assert code == 0
    assert spawned == []
    assert fake_launch_agent.calls() == [
        f"enable gui/{os.getuid()}/{WEB_LABEL}",
        f"bootstrap gui/{os.getuid()} {fake_launch_agent.folder / f'{WEB_LABEL}.plist'}",
    ]


async def test_web_restart_under_its_job_kicks_the_job_from_a_detached_process(
    paths, fake_launch_agent, monkeypatch
):
    web_job(fake_launch_agent)
    monkeypatch.setenv("XPC_SERVICE_NAME", WEB_LABEL)
    spawned: list[list[str]] = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    code = await _main(["--home", str(paths.home), "web", "restart"])
    assert code == 0
    assert "--detached" in spawned[0]
    assert fake_launch_agent.calls() == []


async def test_web_restart_detached_kicks_the_web_job_and_waits_for_it(
    paths, fake_launch_agent, monkeypatch
):
    web_job(fake_launch_agent)
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: True)
    code = await _main(["--home", str(paths.home), "web", "restart", "--detached"])
    assert code == 0
    assert fake_launch_agent.calls() == [f"kickstart -k gui/{os.getuid()}/{WEB_LABEL}"]


@pytest.mark.parametrize("action", [["stop"], ["restart", "--detached"]])
async def test_web_commands_of_another_home_leave_the_web_job_of_the_default_home_alone(
    paths, fake_launch_agent, monkeypatch, action
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    web_job(fake_launch_agent)
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: True)
    code = await _main(["--home", str(paths.home), "web", *action])
    assert code == 0
    assert fake_launch_agent.calls() == []


async def test_hage_web_says_the_daemon_was_stopped_on_purpose(paths):
    from test_web import browser

    control_module.mark_stopped(paths, None)
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.list"},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 503
    assert reply.json()["error"] == "daemon-stopped"
    assert "hage daemon stop" in reply.json()["message"]


async def test_daemon_stop_says_how_many_driven_sessions_it_interrupted(
    paths, adapter, monkeypatch, capsys
):
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        sigterm_daemon(monkeypatch, d)
        code = await _main(["--home", str(paths.home), "daemon", "stop"])
    out = capsys.readouterr().out
    assert code == 0
    assert "interrupted 1 session" in out
    assert "`hage resume --interrupted` resumes it" in out


@pytest.mark.parametrize(
    ("answers_after_stop", "says"),
    [
        (False, "takes connections after its stop, but does not answer"),
        (True, "still answers after its stop"),
    ],
)
async def test_daemon_stop_ends_and_says_so_when_the_daemon_stays(
    paths, monkeypatch, capsys, answers_after_stop, says
):
    stopped = asyncio.Event()
    answers = {
        "daemon.ping": {"pid": 4242},
        "agent.sessionEnv": {"names": []},
        "update.status": {"supervisor": None},
    }

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if stopped.is_set() and not answers_after_stop:
                continue
            writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
            await writer.drain()

    def stop(pid: int, kind: str) -> bool:
        stopped.set()
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    monkeypatch.setattr(control_module, "STOP_WAIT", 0.5)
    server = await asyncio.start_unix_server(daemon, path=str(paths.socket))
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "stop"])
    finally:
        server.close()
    assert code == 1
    assert says in capsys.readouterr().err


async def test_daemon_stop_ends_and_sends_no_signal_when_the_daemon_never_answers(
    paths, monkeypatch, capsys
):
    signalled = []

    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: signalled.append(pid))
    server = await serve_silent_daemon(paths)
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "stop"])
    finally:
        server.close()
    assert code == 1
    assert "does not answer" in capsys.readouterr().err
    assert signalled == []
    assert not paths.stopped_marker.exists()


async def test_daemon_stop_signals_the_pid_from_ping_when_update_status_never_answers(
    paths, monkeypatch, capsys
):
    signalled = []
    servers = []
    loop = asyncio.get_running_loop()
    answers = {"daemon.ping": {"pid": 4242}, "agent.sessionEnv": {"names": []}}

    async def daemon(reader, writer):
        while (message := await jsonrpc.read_message(reader)) is not None:
            if message["method"] != "update.status":
                writer.write(jsonrpc.result(message["id"], answers.get(message["method"], {})))
                await writer.drain()

    def stop(pid: int, kind: str) -> bool:
        signalled.append(pid)
        loop.call_soon_threadsafe(servers[0].close)
        return True

    monkeypatch.setattr(discovery, "stop_process", stop)
    monkeypatch.setattr(control_module, "STOP_WAIT", 0.5)
    servers.append(await asyncio.start_unix_server(daemon, path=str(paths.socket)))
    try:
        async with asyncio.timeout(10):
            code = await _main(["--home", str(paths.home), "daemon", "stop"])
    finally:
        servers[0].close()
    assert signalled == [4242]
    assert code == 0, capsys.readouterr().err


async def test_daemon_stop_is_refused_when_the_daemon_never_answers_the_caller_check(
    paths, monkeypatch, capsys
):
    signalled = []
    answers = {**CALLER_CHECK_ANSWERS, "update.status": {"supervisor": None}}

    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: signalled.append(pid))
    server = await never_answers_the_caller_check(paths, answers)
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "stop"])
    finally:
        server.close()
    assert code == 1
    assert "does not answer the caller check" in capsys.readouterr().err
    assert signalled == []
    assert not paths.stopped_marker.exists()


async def test_daemon_start_is_refused_when_the_daemon_never_answers_the_caller_check(
    paths, fake_launch_agent, monkeypatch, capsys
):
    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    server = await never_answers_the_caller_check(paths, CALLER_CHECK_ANSWERS)
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "start"])
    finally:
        server.close()
    assert code == 1
    assert "does not answer the caller check" in capsys.readouterr().err
    assert fake_launch_agent.calls() == []


async def test_the_caller_check_refusal_names_the_pid_to_stop(paths, monkeypatch, capsys):
    answers = {**CALLER_CHECK_ANSWERS, "update.status": {"supervisor": None}}

    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: True)
    server = await never_answers_the_caller_check(paths, answers)
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "stop"])
    finally:
        server.close()
    assert code == 1
    assert f"lsof -t {paths.lock}" in capsys.readouterr().err


async def test_the_caller_check_refusal_under_launchd_names_the_kickstart(
    paths, fake_launch_agent, monkeypatch, capsys
):
    job_plist(fake_launch_agent)
    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    server = await never_answers_the_caller_check(paths, CALLER_CHECK_ANSWERS)
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "start"])
    finally:
        server.close()
    assert code == 1
    assert f"launchctl kickstart -k gui/{os.getuid()}/com.hage.daemon" in capsys.readouterr().err


async def test_the_caller_check_refusal_of_another_home_names_no_launchd_kickstart(
    paths, fake_launch_agent, monkeypatch, capsys
):
    job_plist(fake_launch_agent)
    monkeypatch.setattr(launch_agent, "serves", REAL_SERVES)
    monkeypatch.setattr(control_module, "CALLER_WAIT", 0.5)
    assert not is_default_home(paths.home)
    server = await never_answers_the_caller_check(paths, CALLER_CHECK_ANSWERS)
    try:
        async with asyncio.timeout(5):
            code = await _main(["--home", str(paths.home), "daemon", "start"])
    finally:
        server.close()
    err = capsys.readouterr().err
    assert code == 1
    assert f"lsof -t {paths.lock}" in err
    assert "kickstart" not in err


async def test_daemon_status_json_names_the_start_and_the_code_path(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        await _main(["--home", str(paths.home), "daemon", "status", "--json"])
    facts = json.loads(capsys.readouterr().out)
    assert facts["startedAt"] is not None
    assert facts["codePath"] == version_check.CODE_PATH


async def test_web_status_names_when_it_started_and_the_code_it_runs(paths, web_pids, capsys):
    web_pid_file(paths)
    write_web_info(paths, {"startedAt": 1_000_000.0, "codePath": "/elsewhere/hage"})
    code = await _main(["--home", str(paths.home), "web", "status"])
    out = capsys.readouterr().out
    assert code == 0
    assert "web: running on port 8765 (pid 777)" in out
    assert "/elsewhere/hage" in out
    assert "NOT the installed hage" in out
    assert "started" in out


async def test_web_status_says_not_installed_when_its_version_differs(
    paths, web_pids, monkeypatch, capsys
):
    monkeypatch.setattr(version_check, "installed", lambda: "9.9.9")
    web_pid_file(paths)
    write_web_info(
        paths,
        {
            "startedAt": 1_000_000.0,
            "codePath": version_check.CODE_PATH,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
        },
    )
    assert await _main(["--home", str(paths.home), "web", "status"]) == 0
    out = capsys.readouterr().out
    assert "NOT the installed hage (installed is 9.9.9)" in out
    assert "matches the installed hage" not in out


async def test_a_running_web_writes_what_web_status_needs_to_see_it_is_installed(
    paths, monkeypatch, capsys
):
    async def no_daemon(paths):
        raise DaemonUnreachable("no daemon")

    async def serve(sockets=None):
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "web", "status", "--json"]) == 0

    monkeypatch.setattr(cli, "connect_or_start", no_daemon)
    monkeypatch.setattr(web_module, "setup_log", lambda: None)
    monkeypatch.setattr(
        web_module, "build_server", lambda paths, port: (SimpleNamespace(serve=serve), "url")
    )
    argv = ("/venv/bin/python", "-m", "hage", "web", "--port", "8765")
    monkeypatch.setattr(uninstall, "argv_of", lambda pid: argv)
    assert await cli._web(paths, 8765, open_browser=False) == 0
    row = json.loads(capsys.readouterr().out)["running"][0]
    assert row["matchesInstalled"] is True
    assert row["notInstalledReason"] is None


async def test_web_status_says_installed_when_version_and_code_match(paths, web_pids, capsys):
    web_pid_file(paths)
    write_web_info(
        paths,
        {
            "startedAt": 1_000_000.0,
            "codePath": version_check.CODE_PATH,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
        },
    )
    assert await _main(["--home", str(paths.home), "web", "status"]) == 0
    assert "matches the installed hage" in capsys.readouterr().out


async def test_web_status_json_gives_the_start_and_the_code_path(paths, web_pids, capsys):
    web_pid_file(paths)
    write_web_info(paths, {"startedAt": 1_000_000.0, "codePath": "/elsewhere/hage"})
    assert await _main(["--home", str(paths.home), "web", "status", "--json"]) == 0
    row = json.loads(capsys.readouterr().out)["running"][0]
    assert row["startedAt"] == 1_000_000.0
    assert row["codePath"] == "/elsewhere/hage"
    assert row["matchesInstalled"] is False
    assert row["notInstalledReason"] == version_check.CODE_PATH


async def test_web_status_json_gives_the_reason_a_web_is_not_installed(
    paths, web_pids, monkeypatch, capsys
):
    monkeypatch.setattr(version_check, "installed", lambda: "9.9.9")
    web_pid_file(paths)
    write_web_info(
        paths,
        {
            "startedAt": 1_000_000.0,
            "codePath": version_check.CODE_PATH,
            "version": version_check.RUNNING,
            "codeLoadedAt": version_check.LOADED_AT,
        },
    )
    assert await _main(["--home", str(paths.home), "web", "status", "--json"]) == 0
    row = json.loads(capsys.readouterr().out)["running"][0]
    assert row["matchesInstalled"] is False
    assert row["notInstalledReason"] == "installed is 9.9.9"


async def test_web_stop_under_its_job_disables_the_job_and_keeps_it_stopped(
    paths, web_pids, fake_launch_agent
):
    web_job(fake_launch_agent)
    web_pid_file(paths)
    assert await _main(["--home", str(paths.home), "web", "stop"]) == 0
    assert fake_launch_agent.calls() == [
        f"disable gui/{os.getuid()}/{WEB_LABEL}",
        f"bootout gui/{os.getuid()}/{WEB_LABEL}",
        f"print gui/{os.getuid()}/{WEB_LABEL}",
    ]
    assert (paths.home / "web.stopped").exists()


async def test_web_start_under_its_job_enables_the_job_before_bootstrap(
    paths, fake_launch_agent, monkeypatch
):
    web_job(fake_launch_agent)
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: bool(fake_launch_agent.calls()))
    assert await _main(["--home", str(paths.home), "web", "start"]) == 0
    assert fake_launch_agent.calls()[0] == f"enable gui/{os.getuid()}/{WEB_LABEL}"
    assert not (paths.home / "web.stopped").exists()


def web_job_on_port(fake_launch_agent, port: int) -> None:
    fake_launch_agent.folder.mkdir(parents=True, exist_ok=True)
    job = launch_agent.web_job(
        python=sys.executable, path_env="/usr/bin", port=port, log=Path("/tmp/web.log")
    )
    (fake_launch_agent.folder / f"{WEB_LABEL}.plist").write_bytes(plistlib.dumps(job.body))


async def test_web_start_waits_on_the_port_its_job_runs(paths, fake_launch_agent, monkeypatch):
    web_job_on_port(fake_launch_agent, 9001)
    seen: list[int] = []

    def serving(paths, port):
        seen.append(port)
        return len(seen) > 1

    monkeypatch.setattr(web_agent, "serving", serving)
    assert await _main(["--home", str(paths.home), "web", "start"]) == 0
    assert seen[-1] == 9001


async def test_web_start_with_another_port_than_its_job_refuses_and_starts_nothing(
    paths, fake_launch_agent, capsys
):
    web_job_on_port(fake_launch_agent, 9001)
    code = await _main(["--home", str(paths.home), "web", "start", "--port", "9002"])
    assert code == 1
    assert fake_launch_agent.calls() == []
    assert "runs on port 9001" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["start", "restart"])
@pytest.mark.parametrize("port", ["0", "-1", "70000"])
async def test_web_start_or_restart_refuses_a_port_out_of_range_and_starts_nothing(
    paths, monkeypatch, capsys, action, port
):
    spawned: list[list[str]] = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: pytest.fail("checked a port"))
    code = await _main(["--home", str(paths.home), "web", action, "--port", port])
    assert code == 1
    assert spawned == []
    assert capsys.readouterr().err == "hage web " + action + ": port is a number from 1 to 65535\n"


async def test_web_stop_does_not_read_its_port(paths, capsys):
    assert await _main(["--home", str(paths.home), "web", "stop", "--port", "0"]) == 0
    assert "hage web was not running" in capsys.readouterr().out


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def fail_if_a_daemon_starts(paths):
    pytest.fail("a daemon was started")


async def test_web_start_refuses_a_port_another_process_holds_and_starts_nothing(
    paths, taken_port, fake_launch_agent, monkeypatch, capsys
):
    spawned: list = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(control_module, "connect_or_start", fail_if_a_daemon_starts)
    paths.web_stopped_marker.write_text("{}")
    code = await _main(["--home", str(paths.home), "web", "start", "--port", str(taken_port)])
    assert code == 1
    assert capsys.readouterr().err == (
        f"hage web start: port {taken_port} is in use by another process\n"
    )
    assert spawned == []
    assert fake_launch_agent.calls() == []
    assert paths.web_stopped_marker.exists()


async def test_web_restart_refuses_a_port_another_process_holds_before_it_stops_anything(
    paths, taken_port, web_pids, monkeypatch, capsys
):
    web_pid_file(paths)
    spawned: list = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    code = await _main(["--home", str(paths.home), "web", "restart", "--port", str(taken_port)])
    assert code == 1
    assert "is in use by another process" in capsys.readouterr().err
    assert web_pids == []
    assert spawned == []
    assert (paths.home / "web-8765.pid").exists()


async def test_web_restart_on_another_port_moves_the_own_web(paths, web_pids, monkeypatch):
    web_pid_file(paths, port=9002, pid=888)
    up: set[int] = set()
    monkeypatch.setattr(web_agent, "serving", lambda paths, port: port in up)
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: up.add(9001))
    code = await _main(["--home", str(paths.home), "web", "restart", "--port", "9001"])
    assert code == 0
    assert web_pids == [(888, "web")]
    assert up == {9001}


async def test_web_restart_returns_the_failure_when_its_stop_fails(
    paths, web_pids, monkeypatch, capsys
):
    web_pid_file(paths)
    spawned: list = []
    monkeypatch.setattr(control_module, "spawn_detached", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(uninstall, "stop_process", lambda pid, kind: False)
    code = await _main(["--home", str(paths.home), "web", "restart"])
    captured = capsys.readouterr()
    assert code == 1
    assert "did not stop" in captured.err
    assert "already runs" not in captured.out
    assert spawned == []


def test_the_web_socket_is_not_inherited_by_a_child_process():
    sock = web_agent.listen(free_port())
    try:
        assert sock.get_inheritable() is False
    finally:
        sock.close()


def test_the_web_socket_names_a_port_another_process_holds(taken_port):
    assert web_agent.listen_refusal(taken_port) == (
        f"port {taken_port} is in use by another process"
    )


def test_the_web_socket_is_free_on_a_port_nobody_holds():
    assert web_agent.listen_refusal(free_port()) is None


async def start_web_in_process(paths, port, monkeypatch):
    """`hage web` on `port`, run in this process; returns its task and its uvicorn server."""
    servers: list = []
    build = web_module.build_server

    def keep(paths, *, port):
        server, url = build(paths, port=port)
        servers.append(server)
        return server, url

    async def no_daemon(paths):
        raise DaemonUnreachable("no daemon")

    monkeypatch.setattr(web_module, "build_server", keep)
    monkeypatch.setattr(web_module, "setup_log", lambda: None)
    monkeypatch.setattr(cli, "connect_or_start", no_daemon)
    run = asyncio.ensure_future(cli._web(paths, port, open_browser=False))
    pid_file = uninstall.web_pid_path(paths.home, port)

    def names_this_process() -> bool:
        return pid_file.exists() and pid_file.read_text() == str(os.getpid())

    await until(names_this_process, what="the pid file")
    return run, servers[0]


async def test_hage_web_accepts_connections_once_its_pid_file_names_it(paths, monkeypatch):
    port = free_port()
    run, server = await start_web_in_process(paths, port, monkeypatch)
    try:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.close()
    finally:
        server.should_exit = True
        assert await run == 0
    assert not uninstall.web_pid_path(paths.home, port).exists()


async def test_a_web_that_ends_leaves_the_pid_file_of_the_web_that_took_its_port(
    paths, monkeypatch
):
    port = free_port()
    run, server = await start_web_in_process(paths, port, monkeypatch)
    uninstall.web_pid_path(paths.home, port).write_text("4242")
    server.should_exit = True
    assert await run == 0
    assert uninstall.web_pid_path(paths.home, port).read_text() == "4242"


async def test_hage_web_on_a_held_port_refuses_and_leaves_the_files_of_another_web(
    paths, taken_port, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "connect_or_start", fail_if_a_daemon_starts)
    pid_file = uninstall.web_pid_path(paths.home, taken_port)
    info_file = uninstall.web_info_path(paths.home, taken_port)
    pid_file.write_text("4242")
    info_file.write_text('{"startedAt": 1.0}')
    code = await _main(["--home", str(paths.home), "web", "--port", str(taken_port)])
    assert code == 1
    assert capsys.readouterr().err == (
        f"hage web: port {taken_port} is in use by another process\n"
    )
    assert pid_file.read_text() == "4242"
    assert info_file.read_text() == '{"startedAt": 1.0}'


async def test_hage_web_on_the_port_of_the_own_web_says_it_already_runs(
    paths, taken_port, web_pids, capsys
):
    web_pid_file(paths, port=taken_port)
    code = await _main(["--home", str(paths.home), "web", "--port", str(taken_port)])
    assert code == 1
    assert capsys.readouterr().err == f"hage web: already runs on port {taken_port}\n"
    assert uninstall.web_pid_path(paths.home, taken_port).read_text() == "777"


async def test_a_web_that_still_waits_for_the_daemon_already_holds_its_port(paths, monkeypatch):
    port = free_port()
    seen: list[str] = []

    async def slow_daemon(paths):
        seen.append(uninstall.web_pid_path(paths.home, port).read_text())
        raise RuntimeError("stop here")

    monkeypatch.setattr(web_module, "setup_log", lambda: None)
    monkeypatch.setattr(cli, "connect_or_start", slow_daemon)
    with pytest.raises(RuntimeError, match="stop here"):
        await cli._web(paths, port, open_browser=False)
    assert seen == [str(os.getpid())]
    assert not uninstall.web_pid_path(paths.home, port).exists()


async def test_hage_web_on_a_held_port_removes_the_files_that_name_its_own_pid(
    paths, taken_port, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "connect_or_start", fail_if_a_daemon_starts)
    uninstall.web_pid_path(paths.home, taken_port).write_text(str(os.getpid()))
    uninstall.web_info_path(paths.home, taken_port).write_text("{}")
    code = await _main(["--home", str(paths.home), "web", "--port", str(taken_port)])
    assert code == 1
    assert not uninstall.web_pid_path(paths.home, taken_port).exists()
    assert not uninstall.web_info_path(paths.home, taken_port).exists()
