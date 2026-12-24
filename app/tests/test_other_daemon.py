"""A session another hage daemon created is not foreign to this one (#130)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_hook_shim import payload, settings  # noqa: F401

from hage import ledger
from hage.adapters.base import Discovered, ProcessHandle
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths

OTHER_HOME = Path("/tmp/hage-other-home")


def _found(session_id="a-1", pid=None):
    return Discovered(
        agent_session_id=session_id,
        path="/t/a.jsonl",
        cwd="/work",
        last_activity_at=time.time(),
        pid=pid,
    )


async def test_a_created_session_is_claimed_for_this_home(paths: Paths):
    async with running_daemon(paths, FakeAdapter()):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        owner = ledger.owner(paths.ledger, "fake", created["agentSessionId"])
        assert owner == str(paths.home.resolve())


async def test_a_session_another_daemon_created_is_not_adopted(paths: Paths):
    adapter = FakeAdapter()
    adapter.processes[7] = _found(pid=7)
    adapter.on_disk = [_found(), _found("a-2")]
    ledger.claim(paths.ledger, "fake", "a-1", OTHER_HOME)
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        result = await call(paths, "session.discover")
        assert len(result["adopted"]) == 1, "only a-2, which nobody claimed"
        assert result["unattributed"] == {}
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert [r["agentSessionId"] for r in rows] == ["a-2"]


async def test_a_row_adopted_before_the_claim_is_removed_without_a_tombstone(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "session.discover")
        assert len((await call(paths, "session.list"))["sessions"]) == 1
        ledger.claim(paths.ledger, "fake", "a-1", OTHER_HOME)
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"] == []
        assert not daemon.store.is_entombed("fake", "a-1")


async def test_a_claim_of_this_home_changes_nothing(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    ledger.claim(paths.ledger, "fake", "a-1", paths.home)
    async with running_daemon(paths, adapter):
        result = await call(paths, "session.discover")
        assert len(result["adopted"]) == 1


async def test_a_hook_from_another_daemons_session_is_declined(paths: Paths, settings):  # noqa: F811
    ledger.claim(paths.ledger, "claude", "claude-abc", OTHER_HOME)
    adapter = FakeAdapter()
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()}
    ):
        result = await call(paths, "hook.permission", payload())
        assert result["stdout"] is None
        assert str(OTHER_HOME) in result["declined"]
        assert (await call(paths, "ask.pending"))["asks"] == []
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert all(r["agentSessionId"] != "claude-abc" for r in rows)


async def test_a_hook_from_an_agent_run_under_another_home_is_declined(  # noqa: F811
    paths: Paths, settings
):
    adapter = FakeAdapter()
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()}
    ):
        result = await call(paths, "hook.permission", {**payload(), "hageHome": str(OTHER_HOME)})
        assert result["stdout"] is None
        assert str(OTHER_HOME) in result["declined"]
        assert (await call(paths, "ask.pending"))["asks"] == []
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert all(r["agentSessionId"] != "claude-abc" for r in rows)


async def test_a_hook_from_an_agent_run_under_this_home_is_asked(  # noqa: F811
    paths: Paths, settings
):
    adapter = FakeAdapter()
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()}
    ):
        pending = asyncio.create_task(
            call(paths, "hook.permission", {**payload(), "hageHome": str(paths.home)})
        )
        for _ in range(100):
            asks = (await call(paths, "ask.pending"))["asks"]
            if asks:
                break
            await asyncio.sleep(0.05)
        assert len(asks) == 1
        pending.cancel()


def test_an_id_that_is_no_safe_file_name_is_never_claimed(tmp_path: Path):
    ledger.claim(tmp_path, "fake", "../escape", OTHER_HOME)
    assert list(tmp_path.rglob("*")) == []
    assert ledger.owner(tmp_path, "fake", "../escape") is None


@pytest.mark.parametrize(
    "broken",
    [(None, 0), ("8     1 00:05 bash\n", 1)],
    ids=["ps-does-not-run", "ps-cut-short"],
)
async def test_a_sweep_whose_ps_does_not_answer_ends_no_live_session(
    paths: Paths, ps_answer, live_pid, broken
):
    """A process missing from a failed `ps` is unknown, not gone (#1063)."""
    from hage import discovery

    adapter = FakeAdapter()
    adapter.processes[live_pid] = _found(pid=live_pid)
    ps_answer.set(f"{live_pid}     1 00:10 fake\n")
    scan = lambda: discovery.sweep([adapter.process_signature])  # noqa: E731
    async with running_daemon(paths, adapter, scan=scan) as daemon:
        await daemon.sweep()
        (session_id,) = daemon.live_pids
        assert daemon.live_pids == {session_id: live_pid}
        ps_answer.set(*broken)
        await daemon.sweep()
        assert daemon.live_pids == {session_id: live_pid}
        assert daemon.store.get(session_id).exited_at is None


def _counted_scan(adapter):
    from hage import discovery

    scans: list[None] = []

    def scan():
        scans.append(None)
        return discovery.sweep([adapter.process_signature])

    return scans, scan


async def test_a_sweep_whose_ps_does_not_answer_still_counts_as_the_sweep(paths: Paths, ps_answer):
    """`session.list` sweeps only until a sweep has run, so a failed `ps` must not sweep again (#1063)."""
    adapter = FakeAdapter()
    scans, scan = _counted_scan(adapter)
    ps_answer.set(None)
    async with running_daemon(paths, adapter, scan=scan):
        await call(paths, "session.discover")
        swept = len(scans)
        await call(paths, "session.list")
        await call(paths, "session.list")
        assert len(scans) == swept


async def test_a_sweep_whose_ps_does_not_answer_still_sends_sweep_done(
    paths: Paths, ps_answer, monkeypatch
):
    adapter = FakeAdapter()
    _, scan = _counted_scan(adapter)
    ps_answer.set(None)
    async with running_daemon(paths, adapter, scan=scan) as daemon:
        sent: list[str] = []
        monkeypatch.setattr(daemon.extensions, "notify", lambda method, params: sent.append(method))
        await daemon.sweep()
        assert "sweep.done" in sent
