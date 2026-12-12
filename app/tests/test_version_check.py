"""The running hage against the installed one: the CLI's line and hage web's Needs you (#686)."""

from __future__ import annotations

import threading

import pytest
from conftest import call, running_daemon

from hage import version_check
from hage.daemon import Daemon
from hage.paths import Paths


@pytest.fixture
def installed(monkeypatch) -> dict[str, str]:
    """The version on disk, moved by a test; the daemon in the test runs the RUNNING one."""
    state = {"version": "0.2.0"}
    monkeypatch.setattr(version_check, "installed", lambda: state["version"])
    monkeypatch.setattr(version_check, "RUNNING", "0.1.0")
    return state


def test_same_version_is_no_mismatch(installed):
    installed["version"] = "0.1.0"
    assert version_check.mismatch("0.1.0") is None


def test_another_running_version_names_both(installed):
    found = version_check.mismatch("0.1.0")
    assert found == {
        "running": "0.1.0",
        "installed": "0.2.0",
        "text": "hage is running 0.1.0, installed is 0.2.0. Run `hage update` to finish.",
        "why": "installed is 0.2.0",
    }


def test_a_daemon_too_old_to_name_its_version_is_an_older_one(installed):
    found = version_check.mismatch(None)
    assert found["running"] is None
    assert found["text"] == (
        "hage is running an older version, installed is 0.2.0. Run `hage update` to finish."
    )


async def test_ls_prints_one_stderr_line_when_the_daemon_runs_another_version(
    daemon: Daemon, paths: Paths, installed, capsys
):
    from hage.cli import _main

    assert await _main(["--home", str(paths.home), "ls"]) == 0
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        "hage is running 0.1.0, installed is 0.2.0. Run `hage update` to finish."
    ]
    assert "hage is running" not in captured.out


async def test_ls_is_quiet_when_the_versions_match(daemon: Daemon, paths: Paths, installed, capsys):
    from hage.cli import _main

    installed["version"] = "0.1.0"
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    assert "hage is running" not in capsys.readouterr().err


async def test_ls_names_an_old_daemon_that_does_not_report_a_version(
    daemon: Daemon, paths: Paths, installed, monkeypatch, capsys
):
    from hage.cli import _main

    monkeypatch.setattr(version_check, "RUNNING", None)
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    assert capsys.readouterr().err.splitlines() == [
        "hage is running an older version, installed is 0.2.0. Run `hage update` to finish."
    ]


async def test_session_list_names_the_mismatch_for_hage_web(
    daemon: Daemon, paths: Paths, installed
):
    await daemon._refresh_notices()
    listed = await call(paths, "session.list", {})
    assert listed["versionMismatch"]["running"] == "0.1.0"
    assert listed["versionMismatch"]["installed"] == "0.2.0"

    installed["version"] = "0.1.0"
    await daemon._refresh_notices()
    assert (await call(paths, "session.list", {}))["versionMismatch"] is None


def test_code_changed_after_the_daemon_loaded_is_a_mismatch_at_the_same_version(
    installed, monkeypatch
):
    installed["version"] = "0.1.0"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: 200.0)
    found = version_check.mismatch("0.1.0", loaded_at=100.0)
    assert found["text"] == (
        "hage is running 0.1.0, but its code changed on disk since it started."
        " Run `hage update` to finish."
    )


def test_code_older_than_the_daemon_is_no_mismatch(installed, monkeypatch):
    installed["version"] = "0.1.0"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: 50.0)
    assert version_check.mismatch("0.1.0", loaded_at=100.0) is None


def test_a_daemon_that_gives_no_load_time_is_compared_by_version_only(installed, monkeypatch):
    installed["version"] = "0.1.0"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: 200.0)
    assert version_check.mismatch("0.1.0") is None


async def test_ls_prints_the_line_when_the_code_changed_after_the_daemon_loaded(
    daemon: Daemon, paths: Paths, installed, monkeypatch, capsys
):
    from hage.cli import _main

    installed["version"] = "0.1.0"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: version_check.LOADED_AT + 60)
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    assert capsys.readouterr().err.splitlines() == [
        "hage is running 0.1.0, but its code changed on disk since it started."
        " Run `hage update` to finish."
    ]


async def test_session_list_names_changed_code_for_hage_web(
    daemon: Daemon, paths: Paths, installed, monkeypatch
):
    installed["version"] = "0.1.0"
    monkeypatch.setattr(version_check, "code_changed_at", lambda: version_check.LOADED_AT + 60)
    await daemon._refresh_notices()
    listed = await call(paths, "session.list", {})
    assert listed["versionMismatch"]["running"] == "0.1.0"


async def test_the_version_check_never_runs_on_the_daemon_loop(
    daemon: Daemon, paths: Paths, monkeypatch
):
    """Its stat walk stalls the loop while a replay holds the GIL (#730), so it runs off the loop."""
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    monkeypatch.setattr(
        version_check, "code_changed_at", lambda: ran_on.append(threading.get_ident())
    )
    await daemon._refresh_notices()
    for _ in range(5):
        await call(paths, "session.list", {})
    assert ran_on
    assert loop_thread not in ran_on


async def test_the_first_version_check_at_start_runs_off_the_loop_too(
    paths: Paths, adapter, monkeypatch
):
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    monkeypatch.setattr(
        version_check, "code_changed_at", lambda: ran_on.append(threading.get_ident())
    )
    async with running_daemon(paths, adapter):
        pass
    assert ran_on
    assert loop_thread not in ran_on
