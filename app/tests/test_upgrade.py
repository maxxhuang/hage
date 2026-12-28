"""The install step of `hage update` (#688): the install per channel, the companions, the store
backup that a rollback restores, and the uv gate."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from hage import dependencies, toad, update, upgrade
from hage.install import InstallChannel
from hage.paths import Paths

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-C",
            str(cwd),
            "-c",
            "commit.gpgsign=false",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def uv_calls(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(upgrade, "_uv", lambda args: calls.append(args))
    return calls


@pytest.fixture
def receipt(monkeypatch):
    tool: dict = {"python": "3.14", "requirements": [{"name": "hage"}]}
    monkeypatch.setattr(upgrade, "_tool", lambda: tool)
    return tool


@pytest.fixture(autouse=True)
def dependencies_in_place(monkeypatch):
    monkeypatch.setattr(dependencies, "source_problems", lambda channel: [])


def test_a_release_is_upgraded_in_place(uv_calls, receipt):
    assert upgrade.install_release() == "upgraded hage"
    assert uv_calls == [["tool", "upgrade", "hage"]]


def test_a_pinned_release_from_a_rollback_is_installed_without_the_pin(uv_calls, receipt):
    receipt["requirements"] = [{"name": "hage", "specifier": "==0.1.0"}]
    upgrade.install_release()
    assert uv_calls == [["tool", "install", "--python", "3.14", "hage@latest"]]


def test_the_rollback_pins_the_old_version(uv_calls, receipt):
    upgrade.reinstall_release("0.1.0")
    assert uv_calls == [["tool", "install", "--python", "3.14", "hage==0.1.0"]]


def test_uv_older_than_0_9_13_or_missing_refuses(monkeypatch):
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(upgrade, "_uv_version", lambda: (0, 9, 12))
    with pytest.raises(upgrade.InstallError, match="0.9.13"):
        upgrade.check_uv()

    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)
    with pytest.raises(upgrade.InstallError, match="not on PATH"):
        upgrade.check_uv()

    monkeypatch.setattr(upgrade.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(upgrade, "_uv_version", lambda: (0, 9, 13))
    upgrade.check_uv()


def test_an_unmanaged_hage_has_no_install_step(monkeypatch, paths: Paths):
    monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("unmanaged", "0.1.0"))
    with pytest.raises(upgrade.InstallError, match="not installed by uv"):
        update.install_new_code(paths)


def _toad_listing(monkeypatch, listing: str | None) -> None:
    monkeypatch.setattr(upgrade, "_capture", lambda command: listing if "list" in command else "")


def test_toad_is_upgraded_only_when_uv_installed_it_at_another_version(monkeypatch, uv_calls):
    _toad_listing(monkeypatch, "batrachian-toad v0.6.19\n- toad\nit2 v0.2.3\n- it2\n")
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)
    assert upgrade.install_companions({}) == ["upgraded Toad 0.6.19 -> 0.6.20"]
    assert uv_calls == [["tool", "install", "--python", toad.PYTHON, "batrachian-toad==0.6.20"]]


def test_toad_at_the_pin_or_not_installed_by_uv_is_left_alone(monkeypatch, uv_calls):
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)
    _toad_listing(monkeypatch, "batrachian-toad v0.6.20\n- toad\n")
    assert upgrade.install_companions({}) == []
    _toad_listing(monkeypatch, "it2 v0.2.3\n- it2\n")
    assert upgrade.install_companions({}) == []
    assert uv_calls == []


def test_a_failed_companion_upgrade_is_a_warning(monkeypatch):
    _toad_listing(monkeypatch, "batrachian-toad v0.6.19\n- toad\n")
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)

    def fail(args):
        raise upgrade.InstallError("network down")

    monkeypatch.setattr(upgrade, "_uv", fail)
    assert upgrade.install_companions({}) == ["warning: could not upgrade Toad: network down"]


def test_an_agents_companion_runs_beside_toad_and_a_failure_is_a_warning(monkeypatch):
    _toad_listing(monkeypatch, "it2 v0.2.3\n- it2\n")

    def fail() -> str | None:
        raise upgrade.InstallError("npm is busy")

    agents = {
        "pi": SimpleNamespace(upgrade_companion=lambda: "upgraded pi-acp 0.0.33 -> 0.0.34"),
        "omp": SimpleNamespace(upgrade_companion=fail),
        "claude": SimpleNamespace(upgrade_companion=None),
    }
    assert upgrade.install_companions(agents) == [
        "upgraded pi-acp 0.0.33 -> 0.0.34",
        "warning: could not upgrade the omp companion: npm is busy",
    ]


def _fake_command(folder: Path, name: str, log: Path, body: str = "") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    command = folder / name
    command.write_text(f"#!/bin/sh\necho \"$@\" >> '{log}'\n{body}")
    command.chmod(0o755)


def test_the_companions_are_pinned_by_the_installed_hage_not_the_running_one(
    monkeypatch, tmp_path: Path, paths: Paths
):
    from hage import toad
    from hage.extensions.pi import adapter as pi_adapter

    toad_pin, pi_pin = toad.VERSION, pi_adapter.PI_ACP_VERSION
    monkeypatch.setattr(toad, "VERSION", "0.0.1")
    monkeypatch.setattr(pi_adapter, "PI_ACP_VERSION", "0.0.1")

    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _fake_command(
        bin_dir,
        "uv",
        log,
        "if [ \"$2\" = list ]; then printf 'batrachian-toad v0.6.19\\n- toad\\n'; fi\n",
    )
    _fake_command(bin_dir, "npm", log)
    pi_folder = tmp_path / "lib" / "node_modules" / "pi-acp"
    pi_folder.mkdir(parents=True)
    (pi_folder / "package.json").write_text('{"name": "pi-acp", "version": "0.0.33"}')
    (pi_folder / "index.js").write_text("")
    (pi_folder / "index.js").chmod(0o755)
    (bin_dir / "pi-acp").symlink_to(pi_folder / "index.js")
    monkeypatch.setenv("PATH", str(bin_dir))

    lines = update._companions_in_new_hage(paths)

    assert lines == [
        f"upgraded Toad 0.6.19 -> {toad_pin}",
        f"upgraded pi-acp 0.0.33 -> {pi_pin}",
    ]
    assert log.read_text().splitlines() == [
        "tool list",
        f"tool install --python {toad.PYTHON} batrachian-toad=={toad_pin}",
        f"install -g pi-acp@{pi_pin}",
    ]


def test_the_backup_of_a_start_that_answered_is_its_ping_migration(paths: Paths):
    backup = paths.home / "backups" / "hage.db.v3.1"
    ping = {"migration": {"from": 3, "to": 4, "backup": str(backup)}}
    assert upgrade.migrated_backup(paths, set(), ping) == backup
    assert upgrade.migrated_backup(paths, set(), {"migration": None}) is None


def test_a_start_that_did_not_answer_left_its_backup_in_the_folder(paths: Paths):
    folder = paths.home / "backups"
    folder.mkdir(parents=True)
    old = folder / "hage.db.v2.20261101-000000-000000"
    made = folder / "hage.db.v3.20261122-101010-000000"
    old.write_text("old")
    made.write_text("made")
    before = {"hage.db.v2.20261101-000000-000000"}
    assert upgrade.migrated_backup(paths, before, None) == made
    assert upgrade.migrated_backup(paths, {old.name, made.name}, None) is None


def test_restoring_a_backup_drops_the_write_ahead_log(paths: Paths):
    paths.home.mkdir(parents=True, exist_ok=True)
    backup = paths.home / "backups" / "hage.db.v2.x"
    backup.parent.mkdir()
    backup.write_text("the old store")
    paths.db.write_text("the new store")
    (paths.db.parent / f"{paths.db.name}-wal").write_text("new writes")
    (paths.db.parent / f"{paths.db.name}-shm").write_text("index")

    upgrade.restore_backup(paths, backup)

    assert paths.db.read_text() == "the old store"
    assert not (paths.db.parent / f"{paths.db.name}-wal").exists()
    assert not (paths.db.parent / f"{paths.db.name}-shm").exists()


@requires_git
def test_a_checkout_on_main_that_can_fast_forward_is_pulled(tmp_path):
    work, peer = _repo(tmp_path)
    _push_from_peer(peer, "app/pyproject.toml", "version = 2\n")
    before = _git(work, "rev-parse", "HEAD")

    assert upgrade._pull(work, _source(work, branch="main")) is None
    after = _git(work, "rev-parse", "HEAD")
    assert after != before
    assert upgrade._changed(work, work / "app", before, after)


@requires_git
def test_a_pull_is_skipped_for_a_dirty_checkout_another_branch_or_a_divergence(tmp_path):
    work, peer = _repo(tmp_path)
    _push_from_peer(peer, "app/pyproject.toml", "version = 2\n")

    assert (
        upgrade._pull(work, _source(work, branch="main", dirty=True))
        == "pull skipped: the checkout has tracked changes"
    )
    assert (
        upgrade._pull(work, _source(work, branch="feature"))
        == "pull skipped: the checkout is on feature, not main"
    )
    _commit(work, "app/local.txt", "local\n")
    assert (
        upgrade._pull(work, _source(work, branch="main"))
        == "pull skipped: main cannot fast-forward"
    )


@requires_git
def test_a_changed_pyproject_reinstalls_the_checkout(tmp_path, uv_calls, receipt):
    work, peer = _repo(tmp_path)
    _push_from_peer(peer, "app/pyproject.toml", "version = 2\n")

    installed = upgrade.install_source(_source(work, branch="main"))

    assert installed.pulled and installed.reinstalled
    assert uv_calls == [
        ["tool", "install", "--python", "3.14", "--reinstall", "--editable", str(work / "app")]
    ]


@requires_git
def test_stale_dependencies_reinstall_the_checkout_with_nothing_to_pull(
    tmp_path, uv_calls, receipt, monkeypatch
):
    work, _ = _repo(tmp_path)
    monkeypatch.setattr(dependencies, "source_problems", lambda channel: ["websockets missing"])

    installed = upgrade.install_source(_source(work, branch="main"))

    assert installed.reinstalled
    assert not installed.pulled
    assert installed.note == "main is up to date; reinstalled for dependencies out of date"
    assert uv_calls == [
        ["tool", "install", "--python", "3.14", "--reinstall", "--editable", str(work / "app")]
    ]


@requires_git
def test_the_reinstall_keeps_the_extras_the_install_was_made_with(
    tmp_path, uv_calls, receipt, monkeypatch
):
    work, peer = _repo(tmp_path)
    _push_from_peer(peer, "app/pyproject.toml", "version = 2\n")
    monkeypatch.setattr(dependencies, "receipt_extras", lambda: ("search",))

    upgrade.install_source(_source(work, branch="main"))

    assert uv_calls == [
        [
            "tool",
            "install",
            "--python",
            "3.14",
            "--reinstall",
            "--editable",
            f"{work / 'app'}[search]",
        ]
    ]


@requires_git
def test_an_unchanged_pyproject_does_not_reinstall(tmp_path, uv_calls, receipt):
    work, peer = _repo(tmp_path)
    _push_from_peer(peer, "app/module.py", "x = 1\n")

    installed = upgrade.install_source(_source(work, branch="main"))

    assert installed.pulled and not installed.reinstalled
    assert installed.note == "pulled main"
    assert uv_calls == []


def _source(work: Path, *, branch: str, dirty: bool = False) -> InstallChannel:
    return InstallChannel(
        "source",
        "0.1.0",
        checkout=work / "app",
        branch=branch,
        commit=_git(work, "rev-parse", "--short", "HEAD"),
        dirty=dirty,
    )


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    """A bare origin, a checkout of main that is one commit behind it, and a peer that pushes."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    peer = tmp_path / "peer"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "remote", "add", "origin", str(origin))
    _commit(work, "app/pyproject.toml", "version = 1\n")
    _git(work, "push", "-q", "-u", "origin", "main")
    subprocess.run(["git", "clone", "-q", str(origin), str(peer)], check=True)
    return work, peer


def _commit(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", f"change {rel}")


def _push_from_peer(peer: Path, rel: str, text: str) -> None:
    _commit(peer, rel, text)
    _git(peer, "push", "-q", "origin", "main")


def test_companion_plans_name_each_companion_off_its_pin_and_install_nothing(monkeypatch, uv_calls):
    _toad_listing(monkeypatch, "batrachian-toad v0.6.19\n- toad\n")
    upgraded: list[str] = []
    agents = {
        "pi": SimpleNamespace(
            companion_plan=lambda: "pi-acp 0.0.33 -> 0.0.34",
            upgrade_companion=lambda: upgraded.append("pi") or "upgraded",
        ),
        "claude": SimpleNamespace(companion_plan=None, upgrade_companion=None),
    }
    assert upgrade.companion_plans(agents) == [
        f"Toad 0.6.19 -> {toad.VERSION}",
        "pi-acp 0.0.33 -> 0.0.34",
    ]
    assert uv_calls == [] and upgraded == []


def test_companion_plans_are_empty_when_every_companion_is_at_its_pin(monkeypatch):
    _toad_listing(monkeypatch, f"batrachian-toad v{toad.VERSION}\n- toad\n")
    agents = {"pi": SimpleNamespace(companion_plan=lambda: None, upgrade_companion=None)}
    assert upgrade.companion_plans(agents) == []


def test_a_companion_that_cannot_be_read_counts_as_off_its_pin(monkeypatch):
    _toad_listing(monkeypatch, f"batrachian-toad v{toad.VERSION}\n- toad\n")

    def unreadable() -> str | None:
        raise upgrade.InstallError("npm is busy")

    agents = {"pi": SimpleNamespace(companion_plan=unreadable, upgrade_companion=None)}
    assert upgrade.companion_plans(agents) == [
        "warning: could not read the pi companion: npm is busy"
    ]
