from __future__ import annotations

import subprocess
import threading
import time

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import discovery
from hage.adapters.base import Discovered, ProcessHandle
from hage.cli import RemoteError

SESSION = "t-1"


class VanishingClaim(FakeAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.claims_left = 10**9
        self.read_on: set[int] = set()

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        self.read_on.add(threading.get_ident())
        if self.claims_left <= 0:
            return []
        self.claims_left -= 1
        return super().recognize_processes(handle)


def _running(pid: int) -> bool:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(out.stdout.strip()) and not out.stdout.strip().startswith("Z")


@pytest.mark.parametrize("method", ["session.takeOver", "session.moveToHerdr"])
async def test_a_writer_with_no_terminal_is_not_ended_when_its_claim_is_gone_at_the_second_read(
    paths, live_pid, method
):
    adapter = VanishingClaim()
    handles = [ProcessHandle(pid=live_pid, argv=("fake", "serve"))]
    async with running_daemon(paths, adapter, scan=lambda: list(handles)):
        adapter.held[live_pid] = [
            Discovered(SESSION, f"/t/{SESSION}.jsonl", "/work", time.time(), live_pid, "none")
        ]
        await call(paths, "session.discover")
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        assert row["noTerminal"] is True

        adapter.claims_left = 1
        with pytest.raises(RemoteError, match="no known terminal"):
            await call(paths, method, {"sessionId": row["sessionId"]})
        assert _running(live_pid)


async def test_a_resume_is_refused_while_ps_does_not_answer(paths, ps_answer):
    """No process table means no known writer, so the resume waits for a read (#1063)."""
    adapter = FakeAdapter()
    adapter.on_disk = [Discovered(SESSION, f"/t/{SESSION}.jsonl", "/work", time.time())]
    ps_answer.set(None)
    async with running_daemon(
        paths, adapter, scan=lambda: discovery.sweep([adapter.process_signature])
    ):
        await call(paths, "session.discover")
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        with pytest.raises(RemoteError, match="ps did not answer"):
            await call(paths, "session.resume", {"sessionId": row["sessionId"]})
        assert adapter.resumed == []


async def test_a_hand_over_plan_is_refused_while_ps_does_not_answer(paths, ps_answer):
    """No process table and no held pid: no writer is known, so the plan waits (#1063)."""
    adapter = FakeAdapter()
    adapter.on_disk = [Discovered(SESSION, f"/t/{SESSION}.jsonl", "/work", time.time())]
    ps_answer.set(None)
    async with running_daemon(
        paths, adapter, scan=lambda: discovery.sweep([adapter.process_signature])
    ):
        await call(paths, "session.discover")
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        with pytest.raises(RemoteError, match="ps did not answer") as refused:
            await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert "no process is known to write session" in str(refused.value)


async def test_the_writer_read_for_a_hand_over_never_runs_on_the_daemon_loop(paths, live_pid):
    adapter = VanishingClaim()
    handles = [ProcessHandle(pid=live_pid, argv=("fake", "serve"))]
    async with running_daemon(paths, adapter, scan=lambda: list(handles)):
        adapter.held[live_pid] = [
            Discovered(SESSION, f"/t/{SESSION}.jsonl", "/work", time.time(), live_pid, "none")
        ]
        await call(paths, "session.discover")
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        adapter.read_on.clear()

        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})

        assert f"process {live_pid} writes many sessions" in plan["refused"]
        assert adapter.read_on and threading.get_ident() not in adapter.read_on
