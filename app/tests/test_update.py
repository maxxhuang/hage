"""`hage update`: the drain that holds new prompts, the restart, and what the restart resumes (#687)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeAdapter, call, gated, running_daemon

from hage import cli, dependencies, launch_agent, update, update_check, upgrade, version_check
from hage.cli import _main
from hage.install import InstallChannel
from hage.paths import Paths, default_home, is_default_home
from hage.upgrade import Installed


async def _new(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]


async def _held_turn(paths: Paths, adapter: FakeAdapter, sid: str) -> None:
    adapter.created[-1].hold_turn()
    await call(paths, "session.prompt", {"sessionId": sid, "text": "long", "wait": False})
    for _ in range(100):
        if adapter.created[-1].prompts:
            return
        await asyncio.sleep(0.01)


async def _row(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def _until(predicate, limit: float = 3.0) -> None:
    for _ in range(int(limit / 0.01)):
        if await predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def _sent(adapter: FakeAdapter, text: str) -> bool:
    return any(text in s.prompts for s in [*adapter.created, *adapter.resumed])


async def test_every_command_says_hage_is_updating_while_the_drain_runs(
    paths: Paths, adapter, capsys
):
    async with running_daemon(paths, adapter):
        await call(paths, "update.begin", {})
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        assert cli.UPDATING_LINE in capsys.readouterr().err
        await call(paths, "update.end", {})
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        assert cli.UPDATING_LINE not in capsys.readouterr().err


async def test_a_prompt_during_the_drain_is_held_and_sent_after_it_ends(paths: Paths, adapter):
    async with running_daemon(paths, adapter):
        sid = await _new(paths)
        await call(paths, "update.begin", {})
        reply = await call(
            paths, "session.prompt", {"sessionId": sid, "text": "hello", "wait": False}
        )
        assert reply["sent"] == "held"
        assert adapter.created[-1].prompts == []

        await call(paths, "update.end", {})

        await _until(lambda: _sent(adapter, "hello"))


def test_cut_counts_only_the_sessions_with_a_running_turn():
    busy = [
        {"name": "a", "reasons": ["turn running", "ask open"]},
        {"name": "b", "reasons": ["ask open"]},
    ]
    assert update._turns({"busy": busy}) == "1 turn"
    assert update._turns({"busy": busy[1:]}) == "0 turns"


async def test_the_busy_list_names_turns_and_asks_but_never_the_caller(paths: Paths, adapter):
    async with running_daemon(paths, adapter) as d:
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        asking, _ = await gated(paths, adapter, d)
        caller = asking["sessionId"]

        status = await call(paths, "update.status", {})
        reasons = {b["sessionId"]: b["reasons"] for b in status["busy"]}
        assert reasons[busy] == ["turn running"]
        assert reasons[caller] == ["ask open"]

        excluded = await call(paths, "update.status", {"caller": caller})
        assert [b["sessionId"] for b in excluded["busy"]] == [busy]
        await call(paths, "update.end", {})


async def test_a_drain_that_no_update_polls_ends_and_sends_its_held_prompts(
    paths: Paths, adapter, monkeypatch
):
    monkeypatch.setattr(update, "DRAIN_LEASE", 0.1)
    async with running_daemon(paths, adapter):
        sid = await _new(paths)
        await call(paths, "update.begin", {})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "left", "wait": False})

        await _until(lambda: _sent(adapter, "left"))
        assert (await call(paths, "update.status", {}))["draining"] is False


async def test_a_restart_with_the_marker_resumes_every_session_and_sends_the_held_prompts(
    paths: Paths, adapter
):
    async with running_daemon(paths, adapter):
        idle = await _new(paths)
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        await call(paths, "update.begin", {})
        await call(paths, "session.prompt", {"sessionId": idle, "text": "after", "wait": False})
    update.write_marker(paths, resume=True)

    async with running_daemon(paths, adapter):
        await _until(lambda: _sent(adapter, "after"))
        assert (await _row(paths, idle))["interrupted"] is None
        assert (await _row(paths, busy))["interrupted"] is None, (
            "a cut turn resumes after an update"
        )
        assert not paths.update_marker.exists()


async def test_no_resume_leaves_the_sessions_interrupted_and_still_sends_the_held_prompts(
    paths: Paths, adapter
):
    async with running_daemon(paths, adapter):
        idle = await _new(paths)
        prompted = await _new(paths)
        await call(paths, "update.begin", {})
        await call(paths, "session.prompt", {"sessionId": prompted, "text": "still", "wait": False})
    update.write_marker(paths, resume=False)

    async with running_daemon(paths, adapter):
        await _until(lambda: _sent(adapter, "still"))
        assert (await _row(paths, idle))["interrupted"] is not None


def test_the_supervisor_comes_from_launchd_or_systemd_only(tmp_path):
    cgroup = tmp_path / "cgroup"
    cgroup.write_text("0::/user.slice/user@1000.service/app.slice/hage.service\n")

    assert update.supervisor({"XPC_SERVICE_NAME": "0"}, cgroup) is None
    assert update.supervisor({"XPC_SERVICE_NAME": "com.hage.daemon"}, cgroup) == update.Supervisor(
        "launchd", "com.hage.daemon"
    )
    assert update.supervisor({"INVOCATION_ID": "abc"}, cgroup) == update.Supervisor(
        "systemd", "hage.service"
    )
    assert update.supervisor({"INVOCATION_ID": "abc"}, tmp_path / "missing") is None


def test_the_restart_command_follows_the_supervisor():
    assert update.restart_command(update.Supervisor("launchd", "com.hage.daemon"), 501) == [
        "launchctl",
        "kickstart",
        "-k",
        "gui/501/com.hage.daemon",
    ]
    assert update.restart_command(update.Supervisor("systemd", "hage.service"), 1000) == [
        "systemctl",
        "--user",
        "restart",
        "hage.service",
    ]


def test_a_supervisor_round_trips_through_its_wire_dict():
    launchd = update.Supervisor("launchd", "x")
    systemd = update.Supervisor("systemd", "y")

    assert launchd.to_json() == {"kind": "launchd", "label": "x"}
    assert systemd.to_json() == {"kind": "systemd", "unit": "y"}
    assert update.Supervisor.from_json(launchd.to_json()) == launchd
    assert update.Supervisor.from_json(systemd.to_json()) == systemd
    assert update.Supervisor.from_json(None) is None


async def test_the_update_status_carries_the_supervisor_as_its_wire_dict(
    paths: Paths, adapter, monkeypatch
):
    async with running_daemon(paths, adapter):
        monkeypatch.setattr(
            update, "supervisor", lambda: update.Supervisor("systemd", "hage.service")
        )
        assert (await call(paths, "update.status", {}))["supervisor"] == {
            "kind": "systemd",
            "unit": "hage.service",
        }
        monkeypatch.setattr(update, "supervisor", lambda: None)
        assert (await call(paths, "update.status", {}))["supervisor"] is None


def test_a_daemon_the_cli_starts_inherits_no_supervisor_identity():
    from hage.client import daemon_environment

    env = daemon_environment(
        {"XPC_SERVICE_NAME": "com.hage.web", "INVOCATION_ID": "x", "PATH": "/bin"}
    )
    assert env == {"PATH": "/bin"}


def test_the_web_follows_only_a_daemon_that_an_update_started():
    assert update.restarted_since("old", {"instance": "new", "restartedByUpdate": True})
    assert not update.restarted_since("old", {"instance": "new", "restartedByUpdate": False})
    assert not update.restarted_since("old", {"instance": "old", "restartedByUpdate": True})


FAKE_INSTALLED = Installed(InstallChannel("release", "0.1.0"), note="upgraded hage")


@pytest.fixture(autouse=True)
def installs(monkeypatch):
    """No test installs anything: the install step is a release that goes to 0.1.1."""
    calls: list[Installed] = []

    def fake_install(paths):
        calls.append(FAKE_INSTALLED)
        return FAKE_INSTALLED

    async def no_doctor(paths, problems=False):
        return 0

    monkeypatch.setattr(update, "install_new_code", fake_install)
    monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("release", "0.1.0"))
    monkeypatch.setattr(upgrade, "check_uv", lambda: None)
    monkeypatch.setattr(version_check, "installed", lambda: "0.1.1")
    monkeypatch.setattr(version_check, "RUNNING", "0.1.1")
    monkeypatch.setattr(cli, "doctor", no_doctor)
    return calls


@pytest.fixture
def restarts(monkeypatch):
    calls: list[dict] = []

    async def fake_restart(paths, *, pid, supervisor, expected):
        calls.append(
            {
                "pid": pid,
                "supervisor": supervisor,
                "marker": paths.update_marker.exists(),
                "expected": expected,
            }
        )

    monkeypatch.setattr(update, "restart_daemon", fake_restart)
    monkeypatch.setattr(update, "DRAIN_POLL", 0.01)
    monkeypatch.setattr(update, "DRAIN_LIMIT", 0.3)
    return calls


async def test_an_update_with_idle_sessions_restarts_at_once(paths: Paths, adapter, restarts):
    async with running_daemon(paths, adapter):
        await _new(paths)
        code = await _main(["--home", str(paths.home), "update"])
    assert code == 0
    assert len(restarts) == 1
    assert restarts[0]["supervisor"] is None
    assert restarts[0]["marker"] is True
    assert json.loads(paths.update_marker.read_text()) == {"resume": True}


async def test_a_successful_update_drops_the_notice_the_old_daemon_gave(
    paths: Paths, adapter, restarts, monkeypatch
):
    monkeypatch.setattr(cli, "_UPDATE_NOTICE", [(paths, {"text": "hage 0.1.1 is available"})])
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert cli._UPDATE_NOTICE == []


async def test_a_busy_session_with_no_terminal_times_out_and_changes_nothing(
    paths: Paths, adapter, restarts, capsys
):
    async with running_daemon(paths, adapter):
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        code = await _main(["--home", str(paths.home), "update"])
        assert (await call(paths, "update.status", {}))["draining"] is False

    assert code == 1
    assert restarts == []
    assert not paths.update_marker.exists()
    assert "--now" in capsys.readouterr().err


async def test_now_with_busy_sessions_and_no_terminal_needs_yes(paths: Paths, adapter, restarts):
    async with running_daemon(paths, adapter):
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        refused = await _main(["--home", str(paths.home), "update", "--now"])
        assert refused == 1
        assert restarts == []

        done = await _main(["--home", str(paths.home), "update", "--now", "--yes"])
    assert done == 0
    assert len(restarts) == 1


def _async_value(value):
    async def get(_client):
        return value

    return get


def _fake_update_spawn(monkeypatch, record):
    real = update.subprocess.Popen

    def popen(cmd, **kw):
        if "--detached" not in cmd:
            return real(cmd, **kw)
        record(cmd, kw)

    monkeypatch.setattr(update.subprocess, "Popen", popen)


async def test_a_driven_session_detaches_and_runs_the_update_in_a_new_process(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    spawned: list[dict] = []
    _fake_update_spawn(monkeypatch, lambda cmd, kw: spawned.append({"cmd": cmd, **kw}))
    monkeypatch.setattr(update, "_caller_session", _async_value("sess-caller"))
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update"])

    assert code == 0
    assert restarts == []
    assert spawned[0]["start_new_session"] is True
    assert spawned[0]["cmd"][-2:] == ["--caller", "sess-caller"]
    assert "stops and resumes after the update" in capsys.readouterr().out


async def test_now_from_a_driven_session_is_refused_and_changes_nothing(
    paths: Paths, adapter, restarts, installs, monkeypatch, capsys
):
    spawned: list[list[str]] = []
    _fake_update_spawn(monkeypatch, lambda cmd, kw: spawned.append(cmd))
    monkeypatch.setattr(update, "_caller_session", _async_value("sess-caller"))
    async with running_daemon(paths, adapter) as d:
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        code = await _main(["--home", str(paths.home), "update", "--now"])
        assert not d.drain.active
    assert code == 1
    assert spawned == [] and restarts == [] and installs == []
    assert not paths.update_marker.exists()
    assert "driven session" in capsys.readouterr().err


async def test_a_detached_now_is_refused_too(paths: Paths, adapter, restarts, installs):
    async with running_daemon(paths, adapter) as d:
        code = await _main(
            ["--home", str(paths.home), "update", "--now", "--detached", "--caller", "x"]
        )
        assert not d.drain.active
    assert code == 1
    assert restarts == [] and installs == []


async def test_the_cli_says_a_held_prompt_waits_for_the_update(paths: Paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        sid = await _new(paths)
        await call(paths, "update.begin", {})
        assert await _main(["--home", str(paths.home), "prompt", sid, "hi"]) == 0
        await call(paths, "update.end", {})
    assert "hage is updating" in capsys.readouterr().err


async def test_ctrl_c_ends_the_wait_and_sends_the_held_prompts_at_once(
    paths: Paths, adapter, monkeypatch
):
    monkeypatch.setattr(update, "DRAIN_POLL", 0.01)
    monkeypatch.setattr(update, "DRAIN_LIMIT", 30.0)
    async with running_daemon(paths, adapter) as d:
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        idle = await _new(paths)
        run = asyncio.create_task(_main(["--home", str(paths.home), "update"]))
        await _until(lambda: _drain_on(d))
        await call(paths, "session.prompt", {"sessionId": idle, "text": "later", "wait": False})

        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

        assert not d.drain.active
        await _until(lambda: _sent(adapter, "later"))
    assert not paths.update_marker.exists()


async def _drain_on(d) -> bool:
    return d.drain.active


async def test_the_restart_waits_for_the_version_that_the_install_put_on_disk(
    paths: Paths, adapter, restarts
):
    async with running_daemon(paths, adapter):
        await _new(paths)
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert restarts[0]["expected"] == "0.1.1"


async def test_no_restart_installs_and_leaves_the_daemon_running(
    paths: Paths, adapter, restarts, installs
):
    async with running_daemon(paths, adapter) as d:
        code = await _main(["--home", str(paths.home), "update", "--no-restart"])
        assert not d.drain.active
    assert code == 0
    assert installs == [FAKE_INSTALLED]
    assert restarts == []
    assert not paths.update_marker.exists()


async def test_an_unmanaged_hage_is_refused_before_the_drain(
    paths: Paths, adapter, restarts, installs, monkeypatch, capsys
):
    monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("unmanaged", "0.1.0"))
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update"])
        assert (await call(paths, "update.status", {}))["draining"] is False
    assert code == 1
    assert installs == [] and restarts == []
    assert "uv tool install hage" in capsys.readouterr().err


async def test_the_update_ends_with_doctor_problems(paths: Paths, adapter, restarts, monkeypatch):
    seen: list[bool] = []

    async def doctor(paths, problems=False):
        seen.append(problems)
        return 0

    monkeypatch.setattr(cli, "doctor", doctor)
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert seen == [True]


def _stop_recorder(monkeypatch) -> list[int | None]:
    stopped: list[int | None] = []

    async def stop(pid):
        stopped.append(pid)

    async def no_ping(paths):
        return None

    monkeypatch.setattr(update, "_stop", stop)
    monkeypatch.setattr(update, "ping", no_ping)
    return stopped


async def test_a_release_that_does_not_start_rolls_back_to_the_old_version(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    backup = paths.home / "backups" / "hage.db.v3.x"
    reinstalled: list[str] = []
    restored: list[Path] = []
    attempts: list[str] = []
    _stop_recorder(monkeypatch)

    async def restart(paths, *, pid, supervisor, expected):
        attempts.append(expected)
        if expected == "0.1.1":
            raise RuntimeError("hage did not start with version 0.1.1 in 30 s")

    monkeypatch.setattr(update, "restart_daemon", restart)
    monkeypatch.setattr(upgrade, "reinstall_release", reinstalled.append)
    monkeypatch.setattr(upgrade, "migrated_backup", lambda paths, before, ping: backup)
    monkeypatch.setattr(upgrade, "restore_backup", lambda paths, path: restored.append(path))
    async with running_daemon(paths, adapter):
        await _new(paths)
        code = await _main(["--home", str(paths.home), "update"])

    assert code == 1
    assert attempts == ["0.1.1", "0.1.0"]
    assert reinstalled == ["0.1.0"]
    assert restored == [backup]
    assert json.loads(paths.update_marker.read_text()) == {"resume": True}
    assert "back on 0.1.0" in capsys.readouterr().err


async def test_a_rollback_that_did_not_migrate_restores_no_backup(
    paths: Paths, adapter, restarts, monkeypatch
):
    restored: list[Path] = []
    _stop_recorder(monkeypatch)

    async def restart(paths, *, pid, supervisor, expected):
        if expected == "0.1.1":
            raise RuntimeError("did not start")

    monkeypatch.setattr(update, "restart_daemon", restart)
    monkeypatch.setattr(upgrade, "reinstall_release", lambda version: None)
    monkeypatch.setattr(upgrade, "migrated_backup", lambda paths, before, ping: None)
    monkeypatch.setattr(upgrade, "restore_backup", lambda paths, path: restored.append(path))
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 1
    assert restored == []


async def test_a_source_whose_new_code_does_not_start_stays_stopped(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    checkout = Path("/w/app")
    source = Installed(
        InstallChannel("source", "0.1.0", checkout=checkout, branch="main", commit="abc1234"),
        before_sha="a" * 40,
        root=Path("/w"),
        pulled=True,
        reinstalled=True,
    )
    attempts: list[str] = []
    monkeypatch.setattr(update, "install_new_code", lambda paths: source)

    async def restart(paths, *, pid, supervisor, expected):
        attempts.append(expected)
        raise RuntimeError("did not start")

    monkeypatch.setattr(update, "restart_daemon", restart)
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update"])

    err = capsys.readouterr().err
    assert code == 1
    assert attempts == ["0.1.1"]
    assert "hage stays stopped" in err
    assert f"git -C /w reset --hard {'a' * 40}" in err
    assert f"uv tool install --reinstall --editable {checkout}" in err


@pytest.fixture(autouse=True)
def check(monkeypatch) -> dict[str, Any]:
    """The fresh check and the companion pins, which a test changes. By default a newer
    release is out and nothing else is off, so `hage update` goes on as it did before #707."""
    state: dict[str, Any] = {
        "record": {"channel": "release", "installed": "0.1.1", "latest": "0.1.2"},
        "companions": [],
        "deps": [],
    }

    async def run_check(paths):
        return state["record"]

    async def companions(paths):
        return list(state["companions"])

    monkeypatch.setattr(update_check, "run_check", run_check)
    monkeypatch.setattr(update, "_companions", companions)
    monkeypatch.setattr(dependencies, "source_problems", lambda channel: list(state["deps"]))
    return state


def _plan(**fields) -> update.Plan:
    base = {"channel": InstallChannel("release", "0.1.1"), "installed": "0.1.1"}
    return update.Plan(**{**base, **fields})


def test_a_newer_release_is_something_to_do():
    assert _plan(target="0.1.2").has_work


def test_the_newest_release_with_its_companions_at_pin_is_nothing_to_do():
    assert not _plan().has_work


def test_a_checkout_behind_that_can_pull_is_something_to_do():
    source = InstallChannel("source", "0.1.1", branch="main", commit="abc1234")
    assert _plan(channel=source, behind=2).has_work


def test_a_checkout_whose_pull_is_skipped_has_nothing_to_pull():
    source = InstallChannel("source", "0.1.1", branch="main", commit="abc1234", dirty=True)
    assert not _plan(channel=source, behind=2).has_work


def test_a_companion_off_its_pin_is_something_to_do():
    assert _plan(companions=("pi-acp 0.0.33 -> 0.0.34",)).has_work


def test_a_dependency_out_of_date_is_something_to_do():
    assert _plan(dependencies=("websockets missing",)).has_work


def test_a_daemon_on_another_version_is_something_to_do_even_with_nothing_new():
    assert _plan(daemon=update.Daemon("0.1.0", [], None)).has_work
    assert not _plan(daemon=update.Daemon("0.1.1", [], None)).has_work
    assert not _plan(daemon=None).has_work


async def test_hage_update_with_nothing_to_do_says_so_and_changes_nothing(
    paths: Paths, adapter, restarts, installs, check, capsys
):
    check["record"]["latest"] = "0.1.1"
    async with running_daemon(paths, adapter) as d:
        code = await _main(["--home", str(paths.home), "update"])
        assert not d.drain.active
    assert code == 0
    assert restarts == [] and installs == []
    assert not paths.update_marker.exists()
    assert "hage is up to date: 0.1.1 (release)" in capsys.readouterr().err


async def test_a_checkout_whose_pull_is_skipped_is_up_to_date_and_says_why(
    paths: Paths, adapter, restarts, installs, check, monkeypatch, capsys
):
    source = InstallChannel("source", "0.1.1", branch="main", commit="abc1234", dirty=True)
    monkeypatch.setattr(update, "install_channel", lambda: source)
    check["record"] = {"channel": "source", "installed": "0.1.1", "behind": 2, "branch": "main"}
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update"])
    err = capsys.readouterr().err
    assert code == 0
    assert restarts == [] and installs == []
    assert "pull is skipped: the checkout has tracked changes" in err


async def test_a_companion_off_its_pin_is_still_installed_and_restarted(
    paths: Paths, adapter, restarts, check
):
    check["record"]["latest"] = "0.1.1"
    check["companions"].append("pi-acp 0.0.33 -> 0.0.34")
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert len(restarts) == 1


async def test_a_version_mismatch_is_still_restarted_with_nothing_new(
    paths: Paths, adapter, restarts, check, monkeypatch
):
    check["record"]["latest"] = "0.1.1"
    monkeypatch.setattr(version_check, "RUNNING", "0.1.0")
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert len(restarts) == 1


async def test_a_check_that_cannot_run_does_not_stop_the_update(
    paths: Paths, adapter, restarts, check
):
    check["record"] = {"channel": "release", "error": "pypi.org is unreachable"}
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert len(restarts) == 1


async def test_check_names_the_target_and_changes_nothing(
    paths: Paths, adapter, restarts, installs, capsys
):
    async with running_daemon(paths, adapter) as d:
        code = await _main(["--home", str(paths.home), "update", "--check"])
        assert not d.drain.active
    out = capsys.readouterr().out
    assert code == 1
    assert "target: 0.1.1 -> 0.1.2 (release)" in out
    assert "something to do: run `hage update`" in out
    assert restarts == [] and installs == []
    assert not paths.update_marker.exists()


async def test_check_names_stale_dependencies_and_changes_nothing(
    paths: Paths, adapter, check, restarts, installs, capsys
):
    check["record"]["latest"] = "0.1.1"
    check["deps"].append("websockets missing")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "dependencies out of date: websockets missing" in out
    assert "something to do: run `hage update`" in out
    assert restarts == [] and installs == []


async def test_check_json_names_stale_dependencies(paths: Paths, adapter, check, capsys):
    check["record"]["latest"] = "0.1.1"
    check["deps"].append("websockets missing")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check", "--json"])
    plan = json.loads(capsys.readouterr().out)
    assert code == 1
    assert plan["dependencies"] == ["websockets missing"]
    assert plan["result"] == "something to do"


async def test_update_installs_stale_dependencies_with_nothing_to_pull(
    paths: Paths, adapter, check, restarts, installs
):
    check["record"]["latest"] = "0.1.1"
    check["deps"].append("websockets missing")
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert len(installs) == 1
    assert len(restarts) == 1


async def test_check_exits_zero_when_nothing_is_to_do(paths: Paths, adapter, check, capsys):
    check["record"]["latest"] = "0.1.1"
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "target: up to date, 0.1.1 (release)" in out
    assert "nothing to do" in out


async def test_check_starts_no_daemon(paths: Paths, monkeypatch, capsys):
    def no_daemon(*args, **kwargs):
        raise AssertionError("hage update --check must not start the daemon")

    monkeypatch.setattr(cli, "connect_or_start", no_daemon)
    code = await _main(["--home", str(paths.home), "update", "--check"])
    assert code == 1
    assert "daemon: not running" in capsys.readouterr().out


async def test_check_says_what_waits_and_how_the_restart_goes(paths: Paths, adapter, check, capsys):
    async with running_daemon(paths, adapter):
        busy = await _new(paths)
        await _held_turn(paths, adapter, busy)
        await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert "turn running" in out
    assert "restart: hage stops the daemon and starts it again" in out


async def test_check_names_a_version_mismatch(paths: Paths, adapter, check, monkeypatch, capsys):
    check["record"]["latest"] = "0.1.1"
    monkeypatch.setattr(version_check, "RUNNING", "0.1.0")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "the daemon runs 0.1.0, installed is 0.1.1" in out
    assert "restarting to load the installed code" in out


async def test_check_says_the_automatic_check_is_off_and_checks_anyway(
    paths: Paths, adapter, check, monkeypatch, capsys
):
    monkeypatch.setenv(update_check.ENV, "1")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "auto check: off (HAGE_NO_UPDATE_CHECK=1 is set)" in out


async def test_check_exits_two_when_the_check_fails(paths: Paths, adapter, check, capsys):
    check["record"] = {"channel": "release", "error": "pypi.org is unreachable"}
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    assert code == 2
    assert "could not check: pypi.org is unreachable" in capsys.readouterr().err


async def test_check_exits_two_for_an_unmanaged_copy(
    paths: Paths, adapter, check, monkeypatch, capsys
):
    monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("unmanaged", "0.1.1"))
    code = await _main(["--home", str(paths.home), "update", "--check"])
    assert code == 2
    assert "uv tool install hage" in capsys.readouterr().err


async def test_check_exits_two_when_uv_is_too_old(paths: Paths, monkeypatch, capsys):
    def too_old():
        raise upgrade.InstallError("hage update needs uv 0.9.13 or later")

    monkeypatch.setattr(upgrade, "check_uv", too_old)
    code = await _main(["--home", str(paths.home), "update", "--check"])
    assert code == 2
    assert "uv 0.9.13" in capsys.readouterr().err


async def test_check_json_gives_the_plan_as_fields(paths: Paths, adapter, check, capsys):
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check", "--json"])
    plan = json.loads(capsys.readouterr().out)
    assert code == 1
    assert plan["result"] == "something to do"
    assert (plan["installed"], plan["target"], plan["channel"]) == ("0.1.1", "0.1.2", "release")
    assert plan["daemon"]["restart"] == "hage"


async def test_json_without_check_is_refused_by_the_parser(paths: Paths, capsys):
    with pytest.raises(SystemExit) as refused:
        await _main(["--home", str(paths.home), "update", "--json"])
    assert refused.value.code == 2
    assert "--json needs --check" in capsys.readouterr().err


async def test_code_changed_on_disk_after_the_daemon_loaded_restarts_it(
    paths: Paths, adapter, restarts, check, monkeypatch
):
    check["record"]["latest"] = "0.1.1"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: version_check.LOADED_AT + 60)
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert len(restarts) == 1


async def test_check_names_code_changed_on_disk_as_a_reason_to_restart(
    paths: Paths, adapter, check, monkeypatch, capsys
):
    check["record"]["latest"] = "0.1.1"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: version_check.LOADED_AT + 60)
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 1
    assert (
        "version: the daemon runs 0.1.1, but its code changed on disk since it started: restarting"
        " to load the installed code"
    ) in out


async def test_check_prints_a_skipped_pull_when_the_checkout_is_not_behind(
    paths: Paths, adapter, check, monkeypatch, capsys
):
    source = InstallChannel("source", "0.1.1", branch="main", commit="abc1234", dirty=True)
    monkeypatch.setattr(update, "install_channel", lambda: source)
    check["record"] = {"channel": "source", "installed": "0.1.1", "behind": 0, "branch": "main"}
    code = await _main(["--home", str(paths.home), "update", "--check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "pull: skipped, the checkout has tracked changes" in out


async def test_check_json_names_a_skipped_pull_when_the_checkout_is_not_behind(
    paths: Paths, adapter, check, monkeypatch, capsys
):
    source = InstallChannel("source", "0.1.1", branch="feature", commit="abc1234")
    monkeypatch.setattr(update, "install_channel", lambda: source)
    check["record"] = {"channel": "source", "installed": "0.1.1", "behind": 0, "branch": "feature"}
    await _main(["--home", str(paths.home), "update", "--check", "--json"])
    plan = json.loads(capsys.readouterr().out)
    assert plan["pullSkipped"] == "the checkout is on feature, not main"
    assert plan["behind"] == 0


def test_restart_web_kicks_the_web_job_when_its_plist_is_installed(fake_launch_agent, tmp_path):
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=tmp_path / "web.stderr"
        )
    )
    assert update.restart_web(default_home()) is True
    assert fake_launch_agent.calls() == [f"kickstart -k gui/{os.getuid()}/com.hage.web"]


def test_restart_web_does_nothing_without_a_web_plist(fake_launch_agent):
    assert update.restart_web(default_home()) is False
    assert fake_launch_agent.calls() == []


@pytest.mark.parametrize("kick", [1, launch_agent.NOT_LOADED])
def test_restart_web_does_nothing_when_launchd_has_no_web_job_loaded(
    fake_launch_agent, tmp_path, kick
):
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=tmp_path / "web.stderr"
        )
    )
    fake_launch_agent.exit_for("kickstart", kick)
    fake_launch_agent.exit_for("print", launch_agent.NOT_LOADED)
    assert update.restart_web(default_home()) is False


def test_restart_web_raises_when_the_kick_of_a_loaded_web_job_fails(fake_launch_agent, tmp_path):
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=tmp_path / "web.stderr"
        )
    )
    fake_launch_agent.exit_for("kickstart", 1)
    with pytest.raises(RuntimeError, match="launchctl kickstart exited 1"):
        update.restart_web(default_home())


async def test_the_update_restarts_hage_web_once_after_the_daemon(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    web = []
    monkeypatch.setattr(update, "restart_web", lambda home: web.append(len(restarts)) or False)
    async with running_daemon(paths, adapter):
        await _new(paths)
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert web == [1]


async def test_an_update_of_another_home_leaves_the_web_job_of_the_default_home_alone(
    paths: Paths, adapter, restarts, fake_launch_agent, monkeypatch, tmp_path
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    launch_agent.write(
        launch_agent.web_job(
            python="/venv/bin/python", path_env="/usr/bin", port=8765, log=tmp_path / "web.stderr"
        )
    )
    async with running_daemon(paths, adapter):
        await _new(paths)
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert [c for c in fake_launch_agent.calls() if c.startswith("kickstart")] == []


async def test_a_web_that_does_not_restart_is_said_and_the_update_still_succeeds(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    def kick(home):
        raise RuntimeError("launchctl kickstart exited 5")

    monkeypatch.setattr(update, "restart_web", kick)
    async with running_daemon(paths, adapter):
        await _new(paths)
        assert await _main(["--home", str(paths.home), "update"]) == 0
    assert "hage web did not restart: launchctl kickstart exited 5" in capsys.readouterr().err


async def test_an_update_run_by_the_web_job_detaches_so_the_web_kick_cannot_stop_it(
    paths: Paths, adapter, restarts, monkeypatch, capsys
):
    monkeypatch.setenv("XPC_SERVICE_NAME", launch_agent.WEB_LABEL)
    spawned: list[dict] = []
    _fake_update_spawn(monkeypatch, lambda cmd, kw: spawned.append({"cmd": cmd, **kw}))
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "update", "--now", "--yes"])

    assert code == 0
    assert restarts == []
    assert spawned[0]["start_new_session"] is True
    assert "--caller" not in spawned[0]["cmd"]
    assert {"--now", "--yes"} <= set(spawned[0]["cmd"])
    assert "stops and resumes" not in capsys.readouterr().out
