"""The LaunchAgent against the real launchd (#764). Opt-in: `HAGE_REAL_LAUNCHD=1` or `-m real_launchd`.

The job has a test label, a plist in a temp folder and a temp home, with a temp HOME, so it never
touches `com.hage.daemon`, ~/Library/LaunchAgents, the live ~/.hage daemon or the shared ledger.
`launchctl` is called by its absolute path: the suite's `fake_launch_agent` puts a fake on PATH.
"""

from __future__ import annotations

import asyncio
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from hage import launch_agent
from hage.client import ping
from hage.paths import Paths

LAUNCHCTL = "/bin/launchctl"
DAEMON_LABEL = "com.hage.daemon"
WAIT = 30.0

pytestmark = [
    pytest.mark.real_launchd,
    pytest.mark.skipif(sys.platform != "darwin", reason="launchd is macOS only"),
]


def launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [LAUNCHCTL, *args], capture_output=True, text=True, timeout=30, check=False
    )


def job_pid(target: str) -> int | None:
    done = launchctl("print", target)
    match = re.search(r"^\s*pid = (\d+)$", done.stdout, re.MULTILINE)
    return int(match.group(1)) if done.returncode == 0 and match else None


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def answering(paths: Paths, not_pid: int | None = None) -> dict:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        answer = await ping(paths)
        if answer is not None and answer["pid"] != not_pid:
            return answer
        await asyncio.sleep(0.2)
    pytest.fail(f"no daemon answered on {paths.socket} within {WAIT:.0f} s")


async def test_launchd_runs_the_daemon_and_brings_it_back_after_a_kill(monkeypatch):
    label = f"com.hage.daemon.test-{uuid.uuid4().hex[:8]}"
    assert label != DAEMON_LABEL
    monkeypatch.setattr(launch_agent, "LABEL", label)
    root = Path(tempfile.mkdtemp(prefix="hrl-", dir="/tmp"))
    home, user, folder = root / "home", root / "user", root / "LaunchAgents"
    user.mkdir()
    folder.mkdir()
    paths = Paths(home=home, ledger=root / "ledger").ensure()
    plist = folder / f"{label}.plist"
    body = launch_agent.plist_body(
        python=sys.executable,
        path_env=os.environ["PATH"],
        stderr=paths.daemon_stderr,
        env={"HAGE_HOME": str(home), "HOME": str(user), "HAGE_NO_UPDATE_CHECK": "1"},
    )
    target = f"gui/{os.getuid()}/{label}"
    pids: list[int] = []
    try:
        plist.write_bytes(plistlib.dumps(body))
        done = launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
        assert done.returncode == 0, done.stderr
        first = await answering(paths)
        pids.append(first["pid"])
        assert job_pid(target) == first["pid"]
        os.kill(first["pid"], signal.SIGKILL)
        second = await answering(paths, not_pid=first["pid"])
        pids.append(second["pid"])
        assert job_pid(target) == second["pid"]
        assert not alive(first["pid"])
    finally:
        launchctl("bootout", target)
        for pid in pids:
            for _ in range(100):
                if not alive(pid):
                    break
                await asyncio.sleep(0.1)
            else:
                os.kill(pid, signal.SIGKILL)
        plist.unlink(missing_ok=True)
        shutil.rmtree(root, ignore_errors=True)
