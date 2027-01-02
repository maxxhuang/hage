"""The verify skill's shared fake `launchctl` keeps launchd's job state for the recipes that run it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from hage import launch_agent

FAKE = Path(__file__).resolve().parents[2] / ".agents" / "skills" / "verify" / "fakes" / "launchctl"


def _kickstart(bin_dir: Path, target: str) -> int:
    return subprocess.run(
        [bin_dir / "launchctl", "kickstart", "-k", target], check=False
    ).returncode


def test_fake_launchctl_loads_and_unloads_a_job_for_launch_agent(tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "fake"
    bin_dir.mkdir()
    (bin_dir / "launchctl").symlink_to(FAKE)
    path = f"{bin_dir}:/usr/bin:/bin"
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv(launch_agent.AGENTS_DIR_ENV, str(tmp_path / "LaunchAgents"))
    assert shutil.which("launchctl", path=path) == str(bin_dir / "launchctl")
    label, gui = launch_agent.WEB_LABEL, f"gui/{os.getuid()}"

    assert launch_agent.print_job(label)[0] == launch_agent.NOT_LOADED
    assert launch_agent.load(label) == (True, "")
    assert launch_agent.print_job(label)[0] == 0
    assert _kickstart(bin_dir, f"{gui}/{label}") == 0
    assert launch_agent.print_job(launch_agent.LABEL)[0] == launch_agent.NOT_LOADED
    assert launch_agent.unload(label) == (True, "")
    assert launch_agent.print_job(label)[0] == launch_agent.NOT_LOADED
    assert _kickstart(bin_dir, f"{gui}/{label}") == launch_agent.NOT_LOADED

    assert (bin_dir / "launchctl.calls").read_text().splitlines() == [
        f"print {gui}/{label}",
        f"enable {gui}/{label}",
        f"bootstrap {gui} {launch_agent.plist_path(label)}",
        f"print {gui}/{label}",
        f"kickstart -k {gui}/{label}",
        f"print {gui}/{launch_agent.LABEL}",
        f"bootout {gui}/{label}",
        f"print {gui}/{label}",
        f"print {gui}/{label}",
        f"kickstart -k {gui}/{label}",
    ]
