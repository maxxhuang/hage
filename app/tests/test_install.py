"""The install channel: how a running hage tells whether it is a release, a checkout or other."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from hage import cli, install
from hage.cli import _main
from hage.install import InstallChannel, classify

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

EDITABLE_DIRECT_URL = {"url": "file:///x/app", "dir_info": {"editable": True}}


def _receipt(prefix: Path, requirement: str) -> None:
    (prefix / "uv-receipt.toml").write_text(
        f'[tool]\nrequirements = [{{ name = "hage", {requirement} }}]\n'
        'entrypoints = [{ name = "hage", install-path = "/x/bin/hage", from = "hage" }]\n'
    )


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _checkout(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(
        path,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
    )
    (path / "tracked.txt").write_text("one\n")
    _git(path, "add", "tracked.txt")
    _git(
        path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "second"
    )
    return path


def test_no_receipt_is_unmanaged(tmp_path: Path):
    channel = classify(tmp_path, "0.1.0", None)
    assert channel == InstallChannel("unmanaged", "0.1.0")


def test_receipt_without_direct_url_is_release(tmp_path: Path):
    _receipt(tmp_path, 'specifier = "==0.1.0"')
    channel = classify(tmp_path, "0.1.0", None)
    assert channel == InstallChannel("release", "0.1.0")
    assert channel.label() == "release"


def test_receipt_with_a_non_editable_direct_url_is_unmanaged(tmp_path: Path):
    _receipt(tmp_path, 'specifier = "==0.1.0"')
    direct_url = {"url": "file:///x/hage-0.1.0.whl", "archive_info": {}}
    assert classify(tmp_path, "0.1.0", direct_url).channel == "unmanaged"


def test_receipt_without_an_editable_path_is_unmanaged(tmp_path: Path):
    _receipt(tmp_path, 'specifier = "==0.1.0"')
    assert classify(tmp_path, "0.1.0", EDITABLE_DIRECT_URL).channel == "unmanaged"


@requires_git
def test_editable_receipt_is_source_with_branch_commit_and_clean_tree(tmp_path: Path):
    repo = _checkout(tmp_path / "hage")
    _receipt(tmp_path, f'editable = "{repo / "app"}"')
    (repo / "app").mkdir()
    channel = classify(tmp_path, "0.1.0", EDITABLE_DIRECT_URL)
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert channel == InstallChannel(
        "source", "0.1.0", checkout=repo / "app", branch="main", commit=head, dirty=False
    )
    assert channel.label() == f"source, main@{head}"


@requires_git
def test_source_with_tracked_changes_is_dirty(tmp_path: Path):
    repo = _checkout(tmp_path / "hage")
    (repo / "app").mkdir()
    _receipt(tmp_path, f'editable = "{repo / "app"}"')
    (repo / "tracked.txt").write_text("changed\n")
    channel = classify(tmp_path, "0.1.0", EDITABLE_DIRECT_URL)
    assert channel.dirty is True
    assert channel.label().endswith(", dirty")


@requires_git
def test_source_on_a_detached_head_says_detached(tmp_path: Path):
    repo = _checkout(tmp_path / "hage")
    (repo / "app").mkdir()
    _git(repo, "checkout", "-q", "--detach")
    _receipt(tmp_path, f'editable = "{repo / "app"}"')
    channel = classify(tmp_path, "0.1.0", EDITABLE_DIRECT_URL)
    assert channel.branch is None
    assert channel.label().startswith("source, detached@")


def test_source_whose_checkout_is_gone_keeps_the_channel(tmp_path: Path):
    _receipt(tmp_path, f'editable = "{tmp_path / "missing"}"')
    channel = classify(tmp_path, "0.1.0", EDITABLE_DIRECT_URL)
    assert channel == InstallChannel(
        "source", "0.1.0", checkout=tmp_path / "missing", branch=None, commit=None, dirty=False
    )
    assert channel.label() == "source"


async def test_version_flag_prints_the_channel_and_exits(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(
        cli,
        "install_channel",
        lambda: InstallChannel("source", "0.1.0", branch="main", commit="abc1234"),
    )
    with pytest.raises(SystemExit) as stop:
        await _main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out == "hage 0.1.0 (source, main@abc1234)\n"


async def test_version_flag_reads_this_copy_without_a_daemon(capsys):
    with pytest.raises(SystemExit):
        await _main(["--version"])
    assert capsys.readouterr().out.startswith("hage ")


def test_a_release_or_a_clean_main_checkout_has_no_pull_skip():
    assert install.pull_skip(InstallChannel("release", "0.1.0")) is None
    clean = InstallChannel("source", "0.1.0", branch="main", commit="abc1234")
    assert install.pull_skip(clean) is None


def test_a_pull_is_skipped_on_another_branch_a_detached_head_or_tracked_changes():
    feature = InstallChannel("source", "0.1.0", branch="feature", commit="abc1234")
    assert install.pull_skip(feature) == "the checkout is on feature, not main"
    detached = InstallChannel("source", "0.1.0", branch=None, commit="abc1234")
    assert install.pull_skip(detached) == "the checkout is on no branch, not main"
    dirty = InstallChannel("source", "0.1.0", branch="main", commit="abc1234", dirty=True)
    assert install.pull_skip(dirty) == "the checkout has tracked changes"
