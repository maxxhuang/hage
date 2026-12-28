"""The conftest guard `no_real_setup_tools` (#672): a test that would run a real npm, brew,
xcode-select or the Homebrew installer fails. Here a "real" one is a fake outside the folder that
the guard allows, and PATH holds no curl, so a broken guard runs no real installer."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from conftest import guard_installers
from test_not_installed import bin_dir, home, script  # noqa: F401
from test_setup import calls, fake_npm, logged, tools  # noqa: F401
from test_setup import setup as run_setup

from hage import autofix
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths

HOMEBREW_INSTALLER = '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'


@pytest.fixture
def host(tmp_path, monkeypatch) -> Path:
    """A folder outside the allowed one, where a "real" tool leaves `ran` behind."""
    folder = tmp_path / "host"
    folder.mkdir()
    monkeypatch.setenv("RAN", str(tmp_path / "ran"))
    for name in ("npm", "brew", "xcode-select"):
        script(folder, name, f'[ "$1" = "--version" ] && exit 0\necho "{name} $*" >> "$RAN"')
    return folder


def ran(tmp_path: Path) -> list[str]:
    return (tmp_path / "ran").read_text().splitlines() if (tmp_path / "ran").exists() else []


@pytest.mark.parametrize(
    "argv",
    [
        ["npm", "install", "-g", "@agentclientprotocol/claude-agent-acp"],
        ["brew", "install", "node"],
        ["xcode-select", "--install"],
        ["/bin/sh", "-c", HOMEBREW_INSTALLER],
        ["curl", "-fsSL", "https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"],
    ],
    ids=["npm", "brew", "xcode-select", "homebrew-installer", "curl-homebrew"],
)
def test_a_real_installer_fails_the_test(argv, host, tmp_path, monkeypatch):
    guard_installers(monkeypatch, tmp_path / "fakes")
    monkeypatch.setenv("PATH", str(host))
    with pytest.raises(pytest.fail.Exception, match="put a fake"):
        subprocess.run(argv, capture_output=True, check=False)
    assert ran(tmp_path) == []


@pytest.mark.parametrize(
    "argv", [["npm", "--version"], ["brew", "--version"], ["xcode-select", "-p"]]
)
def test_a_read_only_probe_of_a_real_tool_runs(argv, host, tmp_path, monkeypatch):
    guard_installers(monkeypatch, tmp_path / "fakes")
    monkeypatch.setenv("PATH", str(host))
    assert subprocess.run(argv, check=False).returncode == 0


def test_a_fake_in_the_allowed_folder_runs(host, tmp_path, monkeypatch):
    guard_installers(monkeypatch, host)
    monkeypatch.setenv("PATH", str(host))
    subprocess.run(["npm", "install", "-g", "x"], check=True)
    assert ran(tmp_path) == ["npm install -g x"]


async def test_hage_setup_with_a_real_npm_fails_the_test_and_not_only_the_fix(
    tools,
    host,
    home,
    capsys,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    guard_installers(monkeypatch, tools)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{host}")
    script(tools, "claude")
    with pytest.raises(pytest.fail.Exception, match="real (brew|npm)"):
        await run_setup(home, capsys, "--yes")
    assert ran(tmp_path) == []


async def test_a_brew_found_off_path_cannot_lead_hage_setup_to_its_npm(
    tools,
    host,
    home,
    capsys,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    """The 2026-12-28 run: `find_brew` found the real Homebrew and put its folder on PATH."""
    guard_installers(monkeypatch, tools)
    monkeypatch.setenv("HAGE_BREW_PATHS", str(host / "brew"))
    script(tools, "claude")
    with pytest.raises(pytest.fail.Exception, match="real (brew|npm)"):
        await run_setup(home, capsys, "--yes")
    assert ran(tmp_path) == []


async def test_hage_setup_with_a_fake_npm_installs_the_adapter(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    guard_installers(monkeypatch, tools)
    script(tools, "claude")
    fake_npm(tools)
    code, out = await run_setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == ["npm install -g @agentclientprotocol/claude-agent-acp"]


def test_the_real_homebrew_installer_command_fails_the_test(tmp_path, monkeypatch):
    guard_installers(monkeypatch, tmp_path / "fakes")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert "Homebrew/install" in autofix.HOMEBREW_COMMAND
    with pytest.raises(pytest.fail.Exception, match="Homebrew installer"):
        autofix._install_homebrew(Paths(tmp_path))


def test_hage_update_with_a_real_npm_fails_the_test(host, tmp_path, monkeypatch):
    package = tmp_path / "pi-acp"
    (package / "dist").mkdir(parents=True)
    (package / "package.json").write_text('{"name": "pi-acp", "version": "0.0.33"}')
    script(package / "dist", "index.js")
    (host / "pi-acp").symlink_to(package / "dist" / "index.js")
    guard_installers(monkeypatch, tmp_path / "fakes")
    monkeypatch.setenv("PATH", str(host))
    with pytest.raises(pytest.fail.Exception, match="real npm"):
        PiAdapter().upgrade_companion()
    assert ran(tmp_path) == []
