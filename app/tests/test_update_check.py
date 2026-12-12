"""The update notice: the daemon's check, what the CLI, hage web and hage doctor say of it (#692)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import call

from hage import cli, install, preflight, update_check, version_check
from hage.daemon import Daemon
from hage.install import InstallChannel
from hage.paths import Paths

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
PYPI = {
    "releases": {
        "0.1.0": [{"yanked": False}],
        "0.2.1": [{"yanked": False}],
        "0.3.0rc1": [{"yanked": False}],
        "0.4.0": [{"yanked": True}],
        "0.2.9": [{"yanked": False}, {"yanked": True}],
    }
}


@pytest.fixture
def installed(monkeypatch) -> str:
    monkeypatch.setattr(version_check, "installed", lambda: "0.2.1")
    monkeypatch.setattr(version_check, "RUNNING", "0.2.1")
    monkeypatch.delenv(update_check.ENV, raising=False)
    return "0.2.1"


def _release(paths: Paths, **fields) -> dict:
    record = {"checkedAt": time.time(), "channel": "release", "installed": "0.2.1", **fields}
    paths.update_check.write_text(json.dumps(record))
    return record


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", name)


@pytest.fixture
def source(tmp_path: Path, monkeypatch) -> Path:
    """A checkout on main, with an origin one commit ahead of it."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(origin), str(seed))
    _git(seed, "checkout", "-q", "-b", "main")
    _commit(seed, "one.txt")
    _git(seed, "push", "-q", "origin", "main")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", "-q", str(origin), str(checkout))
    _commit(seed, "two.txt")
    _git(seed, "push", "-q", "origin", "main")
    monkeypatch.setattr(install, "install_channel", lambda: _channel(checkout))
    return checkout


def _channel(checkout: Path) -> InstallChannel:
    """The checkout as it is now, as install_channel() reads it."""
    return InstallChannel(
        "source",
        "0.2.1",
        checkout,
        _git(checkout, "rev-parse", "--abbrev-ref", "HEAD"),
        _git(checkout, "rev-parse", "--short", "HEAD"),
        bool(_git(checkout, "status", "--porcelain", "--untracked-files=no")),
    )


# -- the release channel -------------------------------------------------------------


def test_the_newest_release_skips_pre_releases_and_yanked_versions():
    assert update_check.latest_release(lambda url: json.dumps(PYPI).encode()) == "0.2.9"


def test_a_newer_release_is_the_notice_with_its_release_notes(installed):
    found = update_check.what_is_new({"channel": "release", "latest": "0.3.0"}, installed)
    assert found == {
        "text": "hage 0.3.0 is available (installed 0.2.1). Run: hage update",
        "fingerprint": "0.3.0",
        "url": "https://github.com/maxxhuang/hage/releases/tag/v0.3.0",
    }


@pytest.mark.parametrize("latest", ["0.2.1", "0.1.0", None, "0.3.0rc1"])
def test_no_notice_unless_the_release_is_newer(installed, latest):
    assert update_check.what_is_new({"channel": "release", "latest": latest}, installed) is None


def test_a_failed_check_shows_no_notice(installed):
    assert update_check.what_is_new({"channel": "release", "error": "offline"}, installed) is None


async def test_a_check_writes_the_latest_release(installed, paths: Paths, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    monkeypatch.setattr(update_check, "latest_release", lambda: "0.3.0")
    record = await update_check.run_check(paths)
    assert (record["channel"], record["latest"], record["installed"]) == (
        "release",
        "0.3.0",
        "0.2.1",
    )
    assert json.loads(paths.update_check.read_text())["latest"] == "0.3.0"


async def test_a_failed_check_is_written_as_its_error(installed, paths: Paths, monkeypatch):
    def offline() -> str:
        raise OSError("pypi.org is unreachable")

    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    monkeypatch.setattr(update_check, "latest_release", offline)
    record = await update_check.run_check(paths)
    assert record["error"] == "pypi.org is unreachable"
    assert update_check.notice(paths) is None


async def test_a_check_keeps_when_the_cli_last_showed_the_notice(
    installed, paths: Paths, monkeypatch
):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    monkeypatch.setattr(update_check, "latest_release", lambda: "0.3.0")
    shown = time.time() - 3600
    _release(paths, latest="0.3.0", notifiedAt=shown)
    await update_check.run_check(paths)
    assert json.loads(paths.update_check.read_text())["notifiedAt"] == shown


# -- the source channel --------------------------------------------------------------


@requires_git
async def test_a_checkout_counts_the_commits_origin_main_is_ahead(installed, paths, source):
    record = await update_check.run_check(paths)
    assert (record["channel"], record["behind"], record["branch"]) == ("source", 1, "main")
    assert update_check.what_is_new(record, installed)["text"] == (
        f"origin/main is 1 commit ahead of your checkout (main@{record['commit']}). Run: hage update"
    )


@requires_git
async def test_a_dirty_checkout_says_why_update_will_not_pull(installed, paths, source):
    (source / "one.txt").write_text("changed")
    record = await update_check.run_check(paths)
    assert record["dirty"] is True
    assert update_check.what_is_new(record, installed)["text"].endswith(
        "hage update will not pull: the tree has tracked changes."
    )


@requires_git
async def test_a_branch_other_than_main_says_why_update_will_not_pull(installed, paths, source):
    _git(source, "checkout", "-q", "-b", "feature")
    record = await update_check.run_check(paths)
    assert "(feature@" in update_check.what_is_new(record, installed)["text"]
    assert update_check.what_is_new(record, installed)["text"].endswith(
        "hage update will not pull: the checkout is not on main."
    )


# -- the notice the page and the CLI get --------------------------------------------


def test_the_notice_is_off_with_the_env_var_or_the_setting(installed, paths, monkeypatch):
    _release(paths, latest="0.3.0")
    assert update_check.notice(paths) is not None
    monkeypatch.setenv(update_check.ENV, "1")
    assert update_check.notice(paths) is None
    monkeypatch.delenv(update_check.ENV)
    paths.settings.write_text(json.dumps({update_check.SETTING: False}))
    assert update_check.notice(paths) is None


def test_a_version_mismatch_replaces_the_update_notice(installed, paths, monkeypatch):
    _release(paths, latest="0.3.0")
    monkeypatch.setattr(version_check, "RUNNING", "0.2.0")
    assert update_check.notice(paths) is None


async def test_the_daemon_ping_carries_the_notice(daemon: Daemon, paths: Paths, installed):
    _release(paths, latest="0.3.0")
    await daemon._refresh_notices()
    reply = await call(paths, "daemon.ping")
    assert reply["updateNotice"]["fingerprint"] == "0.3.0"


async def test_the_setting_is_read_and_written_by_the_daemon(daemon: Daemon, paths: Paths):
    assert (await call(paths, "settings.get"))["updateCheck"] is True
    assert (await call(paths, "settings.set", {"updateCheck": False}))["updateCheck"] is False
    assert json.loads(paths.settings.read_text())["updateCheck"] is False


# -- the CLI line --------------------------------------------------------------------


def _line(paths: Paths, **flags) -> str | None:
    found = {"text": "hage 0.3.0 is available (installed 0.2.1). Run: hage update"}
    options = {"tty": True, "as_json": False, "in_session": False, **flags}
    return update_check.cli_line(paths, found, **options)


def test_the_cli_line_goes_to_a_terminal_only(paths: Paths):
    assert _line(paths) == "hage 0.3.0 is available (installed 0.2.1). Run: hage update"
    assert _line(paths, tty=False) is None
    assert _line(paths, as_json=True) is None
    assert _line(paths, in_session=True) is None


def test_the_cli_line_is_shown_once_in_a_day(paths: Paths):
    update_check.mark_cli_shown(paths)
    assert _line(paths) is None
    _release(paths, latest="0.3.0", notifiedAt=time.time() - update_check.DAY - 1)
    assert _line(paths) is not None


def test_main_prints_the_notice_after_the_output(paths: Paths, installed, monkeypatch, capsys):
    notice = {"text": "hage 0.3.0 is available (installed 0.2.1). Run: hage update"}

    async def command(argv: list[str]) -> int:
        cli._UPDATE_NOTICE[:] = [(paths, notice)]
        print("output")
        return 0

    monkeypatch.setattr(cli, "_UPDATE_NOTICE", [])
    monkeypatch.setattr(cli, "_main", command)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert cli.main(["--home", str(paths.home), "ls"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "output\n"
    assert captured.err == f"{notice['text']}\n"
    assert cli.main(["--home", str(paths.home), "ls"]) == 0
    assert capsys.readouterr().err == ""


# -- the schedule --------------------------------------------------------------------


async def test_the_check_runs_at_start_and_not_while_it_is_off(
    paths: Paths, installed, monkeypatch
):
    calls: list[Paths] = []

    async def record(p: Paths) -> dict:
        calls.append(p)
        return {}

    monkeypatch.setattr(update_check, "run_check", record)
    monkeypatch.setenv(update_check.ENV, "1")
    task = asyncio.create_task(update_check.watch(paths))
    await asyncio.sleep(0.01)
    task.cancel()
    assert calls == []

    monkeypatch.delenv(update_check.ENV)
    task = asyncio.create_task(update_check.watch(paths))
    await asyncio.sleep(0.01)
    task.cancel()
    assert calls == [paths]


def test_a_check_is_due_a_day_after_the_last_one(paths: Paths, installed):
    assert update_check._due(paths)
    _release(paths, latest="0.3.0", checkedAt=time.time() - update_check.DAY + 60)
    assert not update_check._due(paths)
    _release(paths, latest="0.3.0", checkedAt=time.time() - update_check.DAY - 1)
    assert update_check._due(paths)


# -- hage doctor ---------------------------------------------------------------------


def _probe(paths: Paths) -> preflight.Found:
    return preflight._update_check(paths)


def test_doctor_says_no_check_has_run_yet(paths: Paths, installed, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    assert _probe(paths).state == "unknown"


def test_doctor_says_when_a_newer_version_is_out(paths: Paths, installed, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    _release(paths, latest="0.3.0")
    found = _probe(paths)
    assert (found.state, found.reason) == (
        "too old",
        "hage 0.3.0 is available (installed 0.2.1). Run: hage update",
    )


def test_doctor_says_when_up_to_date(paths: Paths, installed, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    _release(paths, latest="0.2.1")
    assert _probe(paths).state == "ok"


def test_doctor_shows_the_last_check_error(paths: Paths, installed, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("release", "0.2.1"))
    _release(paths, error="pypi.org is unreachable")
    found = _probe(paths)
    assert (found.state, found.reason) == (
        "broken",
        "the last check failed: pypi.org is unreachable",
    )


def test_doctor_says_an_unmanaged_copy_cannot_be_checked(paths: Paths, installed, monkeypatch):
    monkeypatch.setattr(install, "install_channel", lambda: InstallChannel("unmanaged", "0.2.1"))
    assert _probe(paths).state == "not applicable"


def test_doctor_names_the_switch_that_turns_the_check_off(paths: Paths, installed, monkeypatch):
    check = next(c for c in preflight.CHECKS if c.id == "update-check")
    assert check.off(paths) is None
    monkeypatch.setenv(update_check.ENV, "1")
    assert check.off(paths) == "HAGE_NO_UPDATE_CHECK=1 is set"
