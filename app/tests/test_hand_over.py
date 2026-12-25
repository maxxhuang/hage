"""Hand over a live session (#156): end the terminal's process, see it exit, then resume the
conversation in hage or in a Herdr pane. One writer at every moment."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import re
import subprocess
import sys
import threading
import time

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.adapters.base import Capabilities, Discovered, ProcessHandle
from hage.agent_api import OperationUnavailable
from hage.cli import RemoteError, _main
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths


def _found(pid: int, session_id: str = "a-1", cwd: str = "/work") -> Discovered:
    return Discovered(
        agent_session_id=session_id,
        path="/t/a.jsonl",
        cwd=cwd,
        last_activity_at=time.time(),
        pid=pid,
    )


def _running(pid: int) -> bool:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(out.stdout.strip()) and not out.stdout.strip().startswith("Z")


class Table:
    """The process table: the handles whose process still runs."""

    def __init__(self) -> None:
        self.handles: list[ProcessHandle] = []

    def __call__(self) -> list[ProcessHandle]:
        return [h for h in self.handles if _running(h.pid)]


async def _row(paths: Paths, session_id: str | None = None) -> dict:
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return rows[0] if session_id is None else next(r for r in rows if r["sessionId"] == session_id)


async def _terminal(paths: Paths, adapter: FakeAdapter, table: Table, pid: int, *argv: str) -> dict:
    adapter.processes[pid] = _found(pid)
    table.handles.append(ProcessHandle(pid=pid, argv=("fake", *argv)))
    await call(paths, "session.discover")
    row = await _row(paths)
    assert row["resumable"] is False, "live in a terminal"
    return row


@pytest.fixture
async def stubborn_pid():
    """A process that ignores SIGTERM."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(1, flush=True); time.sleep(60)",
        stdout=asyncio.subprocess.PIPE,
    )
    await process.stdout.readline()
    yield process.pid
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()


async def test_take_over_ends_the_terminal_then_resumes_in_hage_with_its_mode(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid, "--mode", "plan")
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["pid"], plan["mode"], plan["modeFrom"]) == (live_pid, "plan", "terminal")
        assert plan["turnRunning"] is False

        took = await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})

        assert (took["ended"], took["pid"], took["mode"]) == (True, live_pid, "plan")
        assert not _running(live_pid)
        assert [s.agent_session_id for s in adapter.resumed] == ["a-1"]
        row = await _row(paths)
        assert (row["drives"], row["origin"], row["mode"]) == (True, "foreign", "plan")


async def test_with_no_mode_on_argv_the_new_place_takes_the_agents_default(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["mode"], plan["modeFrom"]) == ("bypassPermissions", "default")


async def test_no_exit_in_time_resumes_nothing_and_a_force_end_kills_it(paths, stubborn_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        daemon.end_wait = 0.5
        row = await _terminal(paths, adapter, table, stubborn_pid)

        took = await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        assert (took["ended"], took["pid"]) == (False, stubborn_pid)
        assert _running(stubborn_pid)
        assert adapter.resumed == []

        took = await call(paths, "session.takeOver", {"sessionId": row["sessionId"], "force": True})
        assert took["ended"] is True
        assert not _running(stubborn_pid)
        assert len(adapter.resumed) == 1


async def test_a_failed_resume_after_the_end_leaves_the_session_exited_with_why(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        adapter.unavailable = "the agent would not start"
        with pytest.raises(RemoteError, match="would not start"):
            await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        row = await _row(paths)
        assert row["resumable"] is True, "Resume and send stays"
        assert "the resume failed: the agent would not start" in row["livenessReason"]
        assert row["drives"] is False


async def test_a_hand_over_with_nothing_to_resume_refuses_before_it_ends_the_terminal(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    adapter.no_conversation.add("a-1")
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        for method in ("session.takeOver", "session.moveToHerdr"):
            with pytest.raises(RemoteError, match="has nothing to resume"):
                await call(paths, method, {"sessionId": row["sessionId"]})
        assert _running(live_pid)
        assert adapter.resumed == []


async def test_take_over_is_only_for_a_session_live_in_a_terminal(paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found(pid=None)]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = await _row(paths)
        with pytest.raises(RemoteError, match="not live in a terminal: Resume and send"):
            await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        with pytest.raises(RemoteError, match="drives session .* already"):
            await call(paths, "session.takeOver", {"sessionId": made["sessionId"]})


async def test_take_over_of_a_pane_session_makes_hage_its_place(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        adapter.processes[live_pid] = _found(live_pid, session_id="pane-1", cwd="/w")
        table.handles.append(ProcessHandle(pid=live_pid, argv=("fake",)))
        await call(paths, "session.discover")

        await call(paths, "session.takeOver", {"sessionId": made["sessionId"]})

        row = await _row(paths, made["sessionId"])
        assert (row["origin"], row["runsIn"], row["drives"]) == ("created", "hage", True)


async def test_move_to_herdr_ends_the_terminal_and_gives_the_pane_its_argv(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid, "--mode", "plan")

        moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

        assert not _running(live_pid)
        assert moved["runsIn"] == "pane"
        assert moved["pane"] == {
            "argv": ["fake", "--resume", "a-1", "--mode", "plan"],
            "kind": "fake",
            "cwd": "/work",
        }
        row = await _row(paths)
        assert (row["runsIn"], row["resumable"], row["drives"]) == ("pane", False, False)
        assert row["livenessReason"] == "moved to a Herdr pane"
        assert adapter.resumed == []


async def test_move_to_herdr_ends_hages_own_process_only_between_turns(paths):
    adapter = FakeAdapter()
    adapter.first_turn = adapter_turn = asyncio.get_running_loop().create_future()
    async with running_daemon(paths, adapter):
        made = await call(
            paths, "session.new", {"agent": "fake", "cwd": "/w", "mode": "plan", "prompt": "work"}
        )
        with pytest.raises(RemoteError, match="busy"):
            await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})
        adapter_turn.set_result("end_turn")
        await asyncio.sleep(0.05)

        moved = await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        assert adapter.created[0].stopped
        assert moved["pane"]["argv"] == ["fake", "--resume", "agent-1", "--mode", "plan"]
        row = await _row(paths)
        assert (row["runsIn"], row["drives"], row["resumable"]) == ("pane", False, False)


async def test_move_to_herdr_is_refused_before_anything_ends(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        adapter.pane = False
        with pytest.raises(RemoteError, match="cannot run in a Herdr pane"):
            await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert _running(live_pid)


async def test_a_moved_session_whose_pane_did_not_start_is_exited_with_why(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

        said = await call(
            paths,
            "session.paneStarted",
            {"sessionId": row["sessionId"], "error": "herdr is not running"},
        )

        assert said["removed"] is False
        row = await _row(paths)
        assert row["resumable"] is True
        assert row["livenessReason"] == "its pane did not start: herdr is not running"


def _daemon_thread(pid: int, session_id: str, cwd: str = "/work") -> Discovered:
    return Discovered(
        agent_session_id=session_id,
        path=f"/t/{session_id}.jsonl",
        cwd=cwd,
        last_activity_at=time.time(),
        pid=pid,
        terminal="none",
    )


async def test_a_shared_daemon_makes_each_of_its_threads_live_with_no_known_terminal(
    paths, live_pid, capsys
):
    """codex's daemon holds a lock per thread (#385)."""
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        adapter.held[live_pid] = [_daemon_thread(live_pid, "t-1"), _daemon_thread(live_pid, "t-2")]
        table.handles.append(ProcessHandle(pid=live_pid, argv=("fake", "app-server")))
        await call(paths, "session.discover")
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert sorted(
            (r["agentSessionId"], r["pid"], r["noTerminal"], r["terminalPid"]) for r in rows
        ) == [("t-1", live_pid, True, None), ("t-2", live_pid, True, None)]
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        listed = [line for line in capsys.readouterr().out.splitlines() if " t-" in line]
        assert len(listed) == 2 and all("live, no terminal" in line for line in listed)


async def test_a_terminal_that_shows_a_daemon_thread_is_its_terminal_not_its_writer(
    paths, live_pid
):
    """A `codex resume <id>` TUI on the daemon: exact link, but the daemon stays the writer."""
    adapter, table = FakeAdapter(), Table()
    viewer = 999_999
    tui = ProcessHandle(pid=viewer, argv=("fake", "resume", "t-1"))
    async with running_daemon(paths, adapter, scan=lambda: [*table(), tui]):
        adapter.held[live_pid] = [_daemon_thread(live_pid, "t-1")]
        adapter.held[viewer] = [
            Discovered(
                agent_session_id="t-1",
                path="/t/t-1.jsonl",
                cwd="/work",
                last_activity_at=time.time(),
                pid=viewer,
                terminal="view",
            )
        ]
        table.handles.append(ProcessHandle(pid=live_pid, argv=("fake", "app-server")))
        await call(paths, "session.discover")
        row = await _row(paths)
        assert (row["pid"], row["noTerminal"], row["terminalPid"], row["sharedWriter"]) == (
            live_pid,
            False,
            viewer,
            True,
        )


async def test_hage_never_ends_a_shared_daemon_to_take_over_or_move_a_thread(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        adapter.held[live_pid] = [_daemon_thread(live_pid, "t-1")]
        table.handles.append(ProcessHandle(pid=live_pid, argv=("fake", "app-server")))
        await call(paths, "session.discover")
        row = await _row(paths)
        for method in ("session.takeOver", "session.moveToHerdr"):
            with pytest.raises(RemoteError, match="no known terminal"):
                await call(paths, method, {"sessionId": row["sessionId"]})
        assert _running(live_pid)


def test_each_agent_reads_the_mode_its_terminal_states():
    claude = ClaudeAdapter()
    assert claude.terminal_mode(["claude", "--permission-mode", "plan"]) == "plan"
    assert claude.terminal_mode(["claude", "--permission-mode=acceptEdits"]) == "acceptEdits"
    assert claude.terminal_mode(["claude", "--dangerously-skip-permissions"]) == "auto"
    assert claude.terminal_mode(["claude", "--resume", "x"]) is None
    assert OmpAdapter().terminal_mode(["bun", "omp", "--approval-mode", "always-ask"]) == "default"
    assert OmpAdapter().terminal_mode(["bun", "omp", "--approval-mode", "yolo"]) == "auto"
    assert AgyAdapter().terminal_mode(["agy", "--mode", "plan"]) == "plan"
    assert AgyAdapter().terminal_mode(["agy", "--mode", "nope"]) is None
    assert PiAdapter().terminal_mode(["pi"]) is None
    assert CodexAdapter().terminal_mode(["codex", "-a", "never", "-s", "danger-full-access"]) == (
        "bypassPermissions"
    )


async def test_agent_list_says_which_hand_overs_each_agent_offers(paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        (fake,) = (await call(paths, "agent.list"))["agents"]
        assert (fake["takeOver"], fake["moveToHerdr"]) == (True, True)
        adapter.pane = False
        (fake,) = (await call(paths, "agent.list"))["agents"]
        assert fake["moveToHerdr"] is False


def test_pi_has_no_move_to_herdr_and_the_others_do():
    from conftest import every_adapter

    from hage.daemon import Daemon

    offers = {k: Daemon._move_offer(a) for k, a in every_adapter().items()}
    assert offers == {
        "claude": True,
        "omp": True,
        "agy": True,
        "pi": False,
        "codex": True,
        "cursor": True,
        "opencode": True,
    }


async def test_a_session_live_in_a_terminal_has_no_journal_to_watch(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        watch = {"sessionId": row["sessionId"], "follow": False}
        with pytest.raises(
            RemoteError,
            match="runs in a terminal hage does not drive: Take over$",
        ):
            await call(paths, "session.watch", watch)
        adapter.refuse_resume = lambda *_: "is not in hage's store"
        with pytest.raises(RemoteError) as refused:
            await call(paths, "session.watch", watch)
    said = str(refused.value)
    assert "Take over" not in said and "Fork" not in said
    assert said.endswith("hage does not drive: use its terminal")


async def test_move_to_herdr_restates_the_stored_config_on_the_panes_argv(paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(
            paths,
            "session.new",
            {"agent": "fake", "cwd": "/w", "mode": "plan", "config": {"model": "opus"}},
        )

        moved = await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        assert moved["pane"]["argv"] == [
            "fake",
            "--resume",
            "agent-1",
            "--mode",
            "plan",
            "--model",
            "opus",
        ]


async def test_take_over_of_a_pane_row_with_no_process_seen_refuses_and_ends_nothing(
    paths, monkeypatch
):
    adapter = FakeAdapter()
    signals = []
    monkeypatch.setattr("hage.daemon.os.kill", lambda *a: signals.append(a))
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        with pytest.raises(RemoteError, match="Herdr pane"):
            await call(paths, "session.takeOver", {"sessionId": made["sessionId"]})
        row = await _row(paths, made["sessionId"])
    assert signals == []
    assert row["liveness"] != "exited-clean" and row.get("exitedAt") is None
    assert adapter.resumed == []


async def test_move_to_herdr_passes_the_start_env_to_the_bridge(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_env = {"XDG_DATA_HOME": "/hage/data"}
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert moved["pane"]["env"] == {"XDG_DATA_HOME": "/hage/data"}


async def test_a_new_pane_passes_the_start_env_to_the_bridge(paths):
    adapter = FakeAdapter()
    adapter.pane_env = {"XDG_DATA_HOME": "/hage/data"}
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        assert made["pane"]["env"] == {"XDG_DATA_HOME": "/hage/data"}


async def test_a_pane_env_leaves_the_adapters_own_terminal_env_in_place(paths):
    adapter = FakeAdapter()
    adapter.terminal_session_env = True
    adapter.pane_env = {"XDG_DATA_HOME": "/hage/data"}
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        env = made["pane"]["env"]
        assert env["XDG_DATA_HOME"] == "/hage/data"
        assert any(k.startswith("HAGE_") for k in env)


@contextlib.contextmanager
def signals_noted(monkeypatch):
    """The signals the daemon sends, none delivered; undone before the fixtures end their pids."""
    with monkeypatch.context() as patched:
        seen: list = []
        patched.setattr("hage.daemon.os.kill", lambda *a: seen.append(a))
        yield seen


async def _shared(paths, adapter, table, pid):
    adapter.held[pid] = [_daemon_thread(pid, "t-1")]
    table.handles.append(ProcessHandle(pid=pid, argv=("fake", "serve")))
    await call(paths, "session.discover")
    return await _row(paths)


async def test_move_of_a_shared_writers_session_ends_nothing_when_a_pane_only_views_it(
    paths, live_pid, monkeypatch
):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_views_shared_writer = True
    async with running_daemon(paths, adapter, scan=table):
        row = await _shared(paths, adapter, table, live_pid)
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["endsNothing"], plan["pid"]) == (True, None)

        with signals_noted(monkeypatch) as signals:
            moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

        assert signals == []
        assert (moved["ended"], moved["runsIn"], moved["pane"]["argv"][:3]) == (
            True,
            "pane",
            ["fake", "--resume", "t-1"],
        )
        row = await _row(paths)
        assert (row["runsIn"], row["pid"]) == ("pane", live_pid)
    assert _running(live_pid)


async def test_a_hand_over_plan_that_ends_a_process_does_not_say_it_ends_nothing(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_views_shared_writer = True
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["endsNothing"], plan["pid"], plan["refused"]) == (False, live_pid, None)
        assert plan["paneRefused"] is None


async def test_a_hand_over_plan_for_a_shared_writer_the_pane_cannot_view_names_the_refusal(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_views_shared_writer = True
    adapter.pane_views_writer = lambda handle: False
    async with running_daemon(paths, adapter, scan=table):
        row = await _shared(paths, adapter, table, live_pid)
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["endsNothing"], plan["pid"]) == (False, None)
        assert f"process {live_pid} is a server that a Herdr pane cannot view" in plan["refused"]
        assert "many sessions" not in plan["refused"]
        with pytest.raises(RemoteError, match=re.escape(plan["refused"])):
            await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
    assert _running(live_pid)


async def test_a_move_beside_a_viewed_shared_writer_still_refuses_a_second_terminal(
    paths, live_pid, monkeypatch
):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_views_shared_writer = True
    other = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with running_daemon(paths, adapter, scan=table):
            row = await _terminal(paths, adapter, table, live_pid)
            adapter.processes[other.pid] = _found(other.pid)
            table.handles.append(ProcessHandle(pid=other.pid, argv=("fake",)))
            with pytest.raises(RemoteError, match=f"process {other.pid}"):
                await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
    finally:
        other.kill()
        await other.wait()


async def test_take_over_beside_a_second_terminal_refuses_with_no_signal(
    paths, live_pid, monkeypatch
):
    adapter, table = FakeAdapter(), Table()
    other = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with running_daemon(paths, adapter, scan=table):
            row = await _terminal(paths, adapter, table, live_pid)
            adapter.processes[other.pid] = _found(other.pid)
            table.handles.append(ProcessHandle(pid=other.pid, argv=("fake",)))
            with (
                signals_noted(monkeypatch) as signals,
                pytest.raises(RemoteError, match=f"also written by process {other.pid}"),
            ):
                await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
            assert signals == []
            assert adapter.resumed == []
            assert (await _row(paths, row["sessionId"]))["liveness"] != "exited-clean"
    finally:
        other.kill()
        await other.wait()
    assert _running(live_pid)


async def test_the_pane_start_of_a_hand_over_never_runs_on_the_daemon_loop(paths, live_pid):
    """opencode's `pane_start` may open hage's store to learn where a session lives."""
    adapter, table = FakeAdapter(), Table()
    threads: list[int] = []
    pane_start = adapter.pane_start

    def noted(**kwargs):
        threads.append(threading.get_ident())
        return pane_start(**kwargs)

    adapter.pane_start = noted
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
    assert len(threads) == 2 and threading.get_ident() not in threads


async def test_take_over_of_a_shared_writers_session_is_refused_with_no_signal(
    paths, live_pid, monkeypatch
):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_views_shared_writer = True
    async with running_daemon(paths, adapter, scan=table):
        row = await _shared(paths, adapter, table, live_pid)
        with signals_noted(monkeypatch) as signals, pytest.raises(RemoteError, match="no known"):
            await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        assert signals == []
        assert (await _row(paths))["pid"] == live_pid


async def test_a_row_offers_take_over_only_when_hage_could_resume_it_but_for_its_terminal(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        assert row["takeOver"] is True
        adapter.refuse_resume = lambda *_: "is not in hage's store"
        assert (await _row(paths))["takeOver"] is False


async def test_a_row_offers_fork_only_when_the_agent_forks_and_could_resume_it(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        assert row["fork"] is True
        adapter.can_fork = False
        assert (await _row(paths))["fork"] is False
        adapter.can_fork = True
        # OpenCode refuses a fork of a session outside hage's store, as it refuses a resume.
        adapter.refuse_resume = lambda *_: "is not in hage's store"
        assert (await _row(paths))["fork"] is False


async def test_a_row_says_why_hage_cannot_fork_it_when_it_is_resume_that_refuses(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        assert row["notForkableReason"] is None
        adapter.refuse_resume = lambda *_: "is not in hage's store"
        refused = await _row(paths)
        adapter.refuse_resume = lambda *_: None
        adapter.can_fork = False
        cannot = await _row(paths)
    assert (refused["fork"], refused["notForkableReason"]) == (False, "is not in hage's store")
    assert (cannot["fork"], cannot["notForkableReason"]) == (False, None)


class NoResume(FakeAdapter):
    @property
    def static_capabilities(self) -> Capabilities:
        return dataclasses.replace(super().static_capabilities, resume=False)


async def test_an_agent_hage_cannot_resume_offers_no_hand_over(paths, live_pid):
    adapter, table = NoResume(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        (fake,) = (await call(paths, "agent.list"))["agents"]
        with pytest.raises(RemoteError) as refused:
            await call(paths, "session.prompt", {"sessionId": row["sessionId"], "text": "hi"})
    assert fake["takeOver"] is False
    assert row["takeOver"] is False and row["fork"] is False
    assert str(refused.value).endswith("use its terminal")


@pytest.mark.parametrize("in_terminal", [True, False], ids=["terminal", "stopped"])
async def test_a_rows_resume_and_hand_over_facts_check_its_directory_once(
    paths, live_pid, in_terminal
):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        row = await _terminal(paths, adapter, table, live_pid)
        if not in_terminal:
            table.handles.clear()
            await call(paths, "session.discover")
        listed = await _row(paths, row["sessionId"])
        # Other readers of the row (an extension's session list) run on other threads.
        here, checked = threading.get_ident(), []
        daemon.is_directory = lambda path: threading.get_ident() != here or not checked.append(path)
        daemon._world_of([daemon.store.resolve(row["sessionId"])])
        daemon.is_directory = lambda _: True
    assert (listed["resumable"], listed["takeOver"], listed["fork"]) == (
        not in_terminal,
        in_terminal,
        True,
    )
    assert checked == ["/work"]


@pytest.mark.parametrize("in_terminal", [True, False], ids=["terminal", "stopped"])
async def test_session_list_makes_one_full_check_for_each_row(paths, live_pid, in_terminal):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        row = await _terminal(paths, adapter, table, live_pid)
        if not in_terminal:
            table.handles.clear()
            await call(paths, "session.discover")
        # Count only the checks `session.list` makes (on its own thread), not other readers'.
        checks, inside = [], threading.local()
        check, hand_overs = daemon._not_resumable, daemon._hand_overs

        def counted(r, *args, **kwargs):
            if getattr(inside, "on", False) and r.session_id == row["sessionId"]:
                checks.append(kwargs.get("terminal", True))
            return check(r, *args, **kwargs)

        def scoped(*args, **kwargs):
            inside.on = True
            try:
                return hand_overs(*args, **kwargs)
            finally:
                inside.on = False

        daemon._not_resumable, daemon._hand_overs = counted, scoped
        listed = await _row(paths, row["sessionId"])
        daemon._not_resumable, daemon._hand_overs = check, hand_overs
    assert listed["resumable"] is (not in_terminal)
    assert len(checks) == 1


async def test_an_unknown_agent_in_a_terminal_gives_its_own_reason_not_the_terminal(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        row = await _terminal(paths, adapter, table, live_pid)
        daemon.adapters.pop("fake")
        listed = await _row(paths, row["sessionId"])
    assert listed["resumable"] is False
    assert "no adapter here runs" in listed["notResumableReason"]


async def test_a_write_to_a_terminal_row_offers_only_the_hand_overs_that_pass(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        prompt = {"sessionId": row["sessionId"], "text": "hi"}
        with pytest.raises(RemoteError, match="terminal: Take over or Fork into hage"):
            await call(paths, "session.prompt", prompt)
        adapter.can_fork = False
        with pytest.raises(RemoteError, match="terminal: Take over$"):
            await call(paths, "session.prompt", prompt)
        adapter.can_fork = True
        adapter.refuse_resume = lambda *_: "is not in hage's store"
        with pytest.raises(RemoteError) as refused:
            await call(paths, "session.prompt", prompt)
        assert "Take over" not in str(refused.value) and "Fork" not in str(refused.value)
        assert "running in a terminal" in str(refused.value)


async def test_a_pane_row_offers_take_over_only_once_hage_sees_its_writer(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        assert (await _row(paths, made["sessionId"]))["takeOver"] is False
        adapter.processes[live_pid] = _found(live_pid, session_id="pane-1", cwd="/w")
        table.handles.append(ProcessHandle(pid=live_pid, argv=("fake",)))
        await call(paths, "session.discover")
        assert (await _row(paths, made["sessionId"]))["takeOver"] is True


async def test_a_rows_take_over_check_never_reads_the_disk_on_the_daemon_loop(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        row = await _terminal(paths, adapter, table, live_pid)
        threads: list[int] = []
        daemon.is_directory = lambda path: threads.append(threading.get_ident()) or True
        await call(paths, "session.list", {"tempCwd": "show", "ids": [row["sessionId"]]})
    assert threads and threading.get_ident() not in threads


@pytest.mark.parametrize(
    "method, params", [("session.prompt", {"text": "hi"}), ("session.watch", {"follow": False})]
)
async def test_a_refusal_of_a_terminal_row_never_reads_the_disk_on_the_daemon_loop(
    paths, live_pid, method, params
):
    adapter, table = FakeAdapter(), Table()
    async with running_daemon(paths, adapter, scan=table) as daemon:
        row = await _terminal(paths, adapter, table, live_pid)
        threads: list[int] = []
        daemon.is_directory = lambda path: threads.append(threading.get_ident()) or True
        with pytest.raises(RemoteError, match="terminal.*: Take over"):
            await call(paths, method, {"sessionId": row["sessionId"], **params})
    assert threads and threading.get_ident() not in threads


async def test_move_checks_skip_the_adapters_refusal_of_hages_own_resume(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    adapter.refuse_resume = lambda *_: "is not in hage's store"
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        with pytest.raises(RemoteError, match="not in hage's store"):
            await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        assert _running(live_pid)

        moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

        assert moved["runsIn"] == "pane"
        assert not _running(live_pid)


async def test_a_writer_found_again_at_a_move_is_refused_with_only_the_hand_overs_that_pass(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    adapter.refuse_resume = lambda *_: "is not in hage's store"
    later = await asyncio.create_subprocess_exec("sleep", "60")
    adapter.processes[later.pid] = _found(later.pid)

    def scan() -> list[ProcessHandle]:
        # A second terminal opens the session once the first one ends.
        if not _running(live_pid) and all(h.pid != later.pid for h in table.handles):
            table.handles.append(ProcessHandle(pid=later.pid, argv=("fake",)))
        return table()

    try:
        async with running_daemon(paths, adapter, scan=scan):
            row = await _terminal(paths, adapter, table, live_pid)
            with pytest.raises(RemoteError) as refused:
                await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
    finally:
        later.kill()
        await later.wait()
    said = str(refused.value)
    assert f"running in a terminal (process {later.pid})" in said
    assert "Take over" not in said and "Fork" not in said
    assert said.endswith("use its terminal")


async def test_a_move_whose_terminal_states_no_mode_lets_the_pane_apply_its_own_default(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_default = "plan"
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid)
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["mode"], plan["paneMode"], plan["modeFrom"]) == (
            "bypassPermissions",
            "plan",
            "default",
        )
        moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert moved["mode"] == "plan"
        assert adapter.pane_modes[-1] is None


async def test_a_hand_over_plan_names_a_pane_start_refusal_apart_from_a_refusal_of_both(
    paths, live_pid
):
    adapter, table = FakeAdapter(), Table()
    pane_start = adapter.pane_start

    def no_plan_pane(**kwargs):
        if kwargs["mode"] == "plan":
            raise OperationUnavailable("a fake pane has no plan mode")
        return pane_start(**kwargs)

    adapter.pane_start = no_plan_pane
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid, "--mode", "plan")
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["refused"], plan["paneRefused"]) == (None, "a fake pane has no plan mode")
        with pytest.raises(RemoteError, match="no plan mode"):
            await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert _running(live_pid)

        adapter.pane_start, adapter.pane = pane_start, False
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert plan["paneRefused"] == "fake cannot run in a Herdr pane"


async def test_a_move_keeps_a_mode_the_terminal_states(paths, live_pid):
    adapter, table = FakeAdapter(), Table()
    adapter.pane_default = "plan"
    async with running_daemon(paths, adapter, scan=table):
        row = await _terminal(paths, adapter, table, live_pid, "--mode", "default")
        moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert moved["mode"] == "default"


async def test_no_process_means_no_terminal_mode_is_read(paths):
    adapter = FakeAdapter()
    adapter.terminal_says = "plan"
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane"})
        plan = await call(paths, "session.handOverPlan", {"sessionId": made["sessionId"]})
        assert (plan["mode"], plan["modeFrom"]) == ("bypassPermissions", "default")


def test_every_adapters_pane_default_is_its_default_mode_but_opencodes():
    from conftest import every_adapter

    said = {}
    for agent, adapter in every_adapter().items():
        try:
            pane = adapter.pane_start(mode=None, prompt=None, resume="x")
        except Exception as exc:  # noqa: BLE001 - a refusal is its own answer
            said[agent] = type(exc).__name__
            continue
        said[agent] = pane.mode if pane else None
    for agent, adapter in every_adapter().items():
        if agent in ("opencode", "pi") or said[agent] is None:
            continue
        assert said[agent] == adapter.default_mode, agent
