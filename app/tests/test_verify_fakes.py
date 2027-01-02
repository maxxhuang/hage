"""The verify skill's shared fake `launchctl` keeps launchd's job state for the recipes that run it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from hage import client, launch_agent

FAKE = Path(__file__).resolve().parents[2] / ".agents" / "skills" / "verify" / "fakes" / "launchctl"


def _kickstart(label: str, *, replace: bool = True) -> int:
    command = client.launchctl_kickstart(label, os.getuid(), replace=replace)
    return subprocess.run(command, check=False).returncode


def test_fake_launchctl_loads_and_unloads_a_job_for_launch_agent(tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "fake"
    bin_dir.mkdir()
    (bin_dir / "launchctl").symlink_to(FAKE)
    path = f"{bin_dir}:/bin"
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv(launch_agent.AGENTS_DIR_ENV, str(tmp_path / "LaunchAgents"))
    assert shutil.which("launchctl", path=path) == str(bin_dir / "launchctl")
    label, gui = launch_agent.WEB_LABEL, f"gui/{os.getuid()}"

    assert launch_agent.print_job(label)[0] == launch_agent.NOT_LOADED
    assert launch_agent.load(label) == (True, "")
    assert launch_agent.print_job(label)[0] == 0
    assert _kickstart(label) == 0
    assert launch_agent.print_job(launch_agent.LABEL)[0] == launch_agent.NOT_LOADED
    assert launch_agent.unload(label) == (True, "")
    assert launch_agent.print_job(label)[0] == launch_agent.NOT_LOADED
    assert _kickstart(label) == 1
    assert _kickstart(label, replace=False) == launch_agent.NOT_LOADED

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
        f"kickstart {gui}/{label}",
    ]
