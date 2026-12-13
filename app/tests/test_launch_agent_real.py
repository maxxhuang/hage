"""The LaunchAgent against the real launchd (#764, #908, #909). Opt-in: `HAGE_REAL_LAUNCHD=1` or `-m real_launchd`.

The job has a test label, a plist in a temp folder and a temp home, with a temp HOME, so it never
touches `com.hage.daemon`, `com.hage.web`, ~/Library/LaunchAgents, the live ~/.hage daemon or the
shared ledger. `launchctl` is called by its absolute path: the suite's `fake_launch_agent` puts a fake on PATH.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import plistlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from hage import control, launch_agent, uninstall, web_agent
from hage.client import ping
from hage.paths import Paths

LAUNCHCTL = "/bin/launchctl"
DAEMON_LABEL = "com.hage.daemon"
DAEMON_PREFIX = "com.hage.daemon.test-"
WEB_PREFIX = "com.hage.web.test-"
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


def disabled(label: str) -> bool:
    done = launchctl("print-disabled", f"gui/{os.getuid()}")
    return f'"{label}" => disabled' in done.stdout


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def gone(pid: int) -> bool:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        await asyncio.sleep(0.2)
    return False


async def not_loaded(target: str) -> bool:
    """launchd drops a job when its process has exited, which can be after `bootout` returns."""
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if launchctl("print", target).returncode == launch_agent.NOT_LOADED:
            return True
        await asyncio.sleep(0.2)
    return False


async def answering(paths: Paths, not_pid: int | None = None) -> dict:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        answer = await ping(paths)
        if answer is not None and answer["pid"] != not_pid:
            return answer
        await asyncio.sleep(0.2)
    pytest.fail(f"no daemon answered on {paths.socket} within {WAIT:.0f} s")


def page_status(url: str) -> int | None:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status
    except OSError:
        return None


async def web_answering(port: int) -> None:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if await asyncio.to_thread(page_status, f"http://127.0.0.1:{port}/") == 200:
            return
        await asyncio.sleep(0.2)
    pytest.fail(f"no hage web answered on port {port} within {WAIT:.0f} s")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def no_caller(client: Any) -> dict[str, Any]:
    return {"pid": os.getpid(), "env": {}}


def job_env(job: LaunchJob) -> dict[str, str]:
    return {"HAGE_HOME": str(job.home), "HOME": str(job.user), "HAGE_NO_UPDATE_CHECK": "1"}


def stop_pid(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not alive(pid):
            return
        time.sleep(0.1)
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


@dataclass
class LaunchJob:
    label: str
    root: Path
    folder: Path
    user: Path
    home: Path
    pids: list[int] = field(default_factory=list)

    @property
    def target(self) -> str:
        return f"gui/{os.getuid()}/{self.label}"

    @property
    def plist(self) -> Path:
        return self.folder / f"{self.label}.plist"

    @property
    def paths(self) -> Paths:
        return Paths(home=self.home, ledger=self.root / "ledger").ensure()

    def tear_down(self) -> None:
        pid = job_pid(self.target)
        if pid is not None:
            self.pids.append(pid)
        launchctl("bootout", self.target)
        launchctl("enable", self.target)
        self.plist.unlink(missing_ok=True)
        for pid in self.pids:
            stop_pid(pid)


@pytest.fixture
def launch_job(monkeypatch):
    """A factory of test jobs. Each one is booted out, enabled, unplisted and stopped at teardown,
    even when the test fails."""
    root = Path(tempfile.mkdtemp(prefix="hrl-", dir="/tmp"))
    folder, user = root / "LaunchAgents", root / "user"
    folder.mkdir()
    user.mkdir()
    monkeypatch.setenv(launch_agent.AGENTS_DIR_ENV, str(folder))
    # The autouse fake_launch_agent puts its launchctl first on PATH; /bin first runs the real one.
    monkeypatch.setenv("PATH", f"/bin{os.pathsep}{os.environ['PATH']}")
    made: list[LaunchJob] = []

    def make(prefix: str) -> LaunchJob:
        job = LaunchJob(
            label=f"{prefix}{uuid.uuid4().hex[:8]}",
            root=root,
            folder=folder,
            user=user,
            home=root / "home",
        )
        made.append(job)
        return job

    try:
        yield make
    finally:
        for job in made:
            job.tear_down()
        shutil.rmtree(root, ignore_errors=True)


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


async def test_web_job_serves_and_uninstall_removes_it(launch_job, monkeypatch):
    job = launch_job(WEB_PREFIX)
    monkeypatch.setattr(launch_agent, "WEB_LABEL", job.label)
    port = free_port()
    written = launch_agent.write_web_plist(
        python=sys.executable,
        path_env=os.environ["PATH"],
        port=port,
        log=job.paths.web_stderr,
        # The web job starts no daemon, so it leaves no process behind but its own.
        env={**job_env(job), "HAGE_AUTOSTART": "0"},
    )
    assert written["plist"] == job.plist
    loaded, text = launch_agent.load(job.label)
    assert loaded, text
    await web_answering(port)
    web_pid = int(uninstall.web_pid_path(job.home, port).read_text())
    job.pids.append(web_pid)
    assert job_pid(job.target) == web_pid

    assert (
        await web_agent.run(job.paths, "uninstall", port=port, force=False, caller_facts=no_caller)
        == 0
    )

    assert not job.plist.exists()
    assert await not_loaded(job.target), launchctl("print", job.target).stdout
    assert await gone(web_pid)


async def test_stop_then_start_moves_the_daemon_job_through_disabled(launch_job, monkeypatch):
    job = launch_job(DAEMON_PREFIX)
    monkeypatch.setattr(launch_agent, "LABEL", job.label)
    # `serves` allows only the default home, for the one label per machine. The test label is ours.
    monkeypatch.setattr(launch_agent, "serves", lambda home: True)
    paths = job.paths
    body = launch_agent.plist_body(
        python=sys.executable,
        path_env=os.environ["PATH"],
        stderr=paths.daemon_stderr,
        env=job_env(job),
    )
    launch_agent.write_body(body, label=job.label)
    loaded, text = launch_agent.load(job.label)
    assert loaded, text
    first = await answering(paths)
    job.pids.append(first["pid"])
    assert job_pid(job.target) == first["pid"]

    assert await control.daemon(paths, "stop", caller_facts=no_caller) == 0

    assert control.stopped_mark(paths)["supervisor"] == {"kind": "launchd", "label": job.label}
    assert disabled(job.label)
    assert job_pid(job.target) is None
    assert await gone(first["pid"])
    assert await ping(paths) is None

    assert await control.daemon(paths, "start", caller_facts=no_caller) == 0

    second = await answering(paths, not_pid=first["pid"])
    job.pids.append(second["pid"])
    assert not disabled(job.label)
    assert job_pid(job.target) == second["pid"]
    assert control.stopped_mark(paths) is None
