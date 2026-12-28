"""An agent hage finds no trace of is "not installed": `hage doctor` says so in one line, no
FAIL row, and the exit code ignores it (#672). A fake binary on a temp PATH, or a data folder in
a temp HOME, is what makes an agent present."""

from __future__ import annotations

import shutil
import stat
import tempfile
from pathlib import Path

import pytest
from conftest import every_adapter

from hage import preflight
from hage.adapters.base import AgentAdapter
from hage.cli import _main
from hage.paths import Paths

AGENTS = ("claude", "omp", "pi", "agy", "codex", "cursor", "opencode")


def script(folder: Path, name: str, body: str = 'echo "fake 1.2.3"') -> Path:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def bin_dir(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    for name in (
        "HAGE_CLAUDE_ACP",
        "HAGE_OMP",
        "HAGE_AGY",
        "HAGE_PI_ACP",
        "HAGE_PI",
        "HAGE_CODEX",
        "HAGE_CURSOR",
        "HAGE_OPENCODE",
        "CODEX_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    for name in ("ps", "lsof"):
        script(folder, name)
    return folder


@pytest.fixture
def home():
    root = tempfile.mkdtemp(prefix="hage-n", dir="/tmp")
    yield Path(root)
    shutil.rmtree(root, ignore_errors=True)


async def doctor(home: Path, capsys, *args: str) -> tuple[int, str]:
    code = await _main(["--home", str(home), "doctor", *args])
    return code, capsys.readouterr().out


def test_an_adapter_with_no_presence_is_always_present():
    assert AgentAdapter().presence is None


def test_no_binary_and_no_data_makes_every_agent_not_installed(bin_dir, home):
    diagnosis = preflight.diagnose(Paths(home))
    assert tuple(diagnosis.absent) == AGENTS
    assert "no agy on PATH" in diagnosis.absent["agy"]
    assert "antigravity-cli" in diagnosis.absent["agy"]
    for agent in AGENTS:
        states = {d.state for d in diagnosis.features if d.feature.group == agent}
        assert states == {"not installed"}
    assert preflight.failed(diagnosis) == []


def test_a_binary_on_path_makes_an_agent_present(bin_dir, home):
    script(bin_dir, "agy")
    diagnosis = preflight.diagnose(Paths(home))
    assert "agy" not in diagnosis.absent
    create = next(d for d in diagnosis.features if d.feature.id == "agy-create")
    assert create.state == "available"


def test_a_data_folder_alone_makes_an_agent_present(bin_dir, home, tmp_path):
    (tmp_path / "user" / ".claude" / "projects").mkdir(parents=True)
    diagnosis = preflight.diagnose(Paths(home))
    assert "claude" not in diagnosis.absent
    assert [d.state for d in diagnosis.features if d.feature.id == "claude-create"] == [
        "unavailable"
    ]


def test_the_data_folder_follows_the_agents_own_override(bin_dir, home, tmp_path, monkeypatch):
    codex = tmp_path / "elsewhere"
    (codex / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(codex))
    assert "codex" not in preflight.diagnose(Paths(home)).absent


@pytest.mark.parametrize("agent", AGENTS)
def test_every_built_in_agent_sets_presence(agent):
    presence = every_adapter()[agent].presence
    assert presence is not None and presence.checks
    assert list(presence.data())


async def test_doctor_prints_a_not_installed_agent_as_one_line(bin_dir, home, capsys):
    code, out = await doctor(home, capsys)
    assert code == 0
    assert "FAIL" not in out
    assert "  --    not installed (no agy on PATH, no " in out
    assert "nothing to do if you do not use agy" in out
    block = out.split("\nagy\n")[1].split("\n")[0]
    assert block.startswith("  --    not installed")
    assert "agy-create" not in out and "Create, resume and reopen agy sessions" not in out


async def test_doctor_problems_hides_a_not_installed_agent(bin_dir, home, capsys):
    code, out = await doctor(home, capsys, "--problems")
    assert code == 0
    assert "  --    not installed (" not in out and "\nagy\n" not in f"\n{out}"


async def test_the_models_group_skips_a_not_installed_agent(bin_dir, home, capsys):
    script(bin_dir, "codex")
    _, out = await doctor(home, capsys)
    models = out.split("\nmodels\n")[1].split("\n\n")[0]
    assert "models known for codex" in models and "models known for agy" not in models


async def test_a_present_agent_missing_its_adapter_fails_and_says_to_run_setup(
    bin_dir, home, capsys
):
    script(bin_dir, "claude")
    code, out = await doctor(home, capsys)
    assert code == 1
    assert "FAIL  Create and resume claude sessions" in out
    assert "claude-agent-acp: missing" in out


async def test_the_footer_no_longer_says_hage_installs_nothing(bin_dir, home, capsys):
    script(bin_dir, "claude")
    _, out = await doctor(home, capsys)
    assert "hage installs nothing" not in out
    assert (
        "1 required feature(s) unavailable; run the fixes above, then run hage doctor again." in out
    )
