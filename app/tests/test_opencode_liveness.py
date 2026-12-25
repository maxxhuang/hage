from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import threading
import time

import pytest
from conftest import call, running_daemon
from opencode_wire import (
    REQUEST,
    Plugin,
    intercepted_signals,
    none_pending,
    one_pending,
    pending,
)
from test_opencode_adapter import T0, Db
from test_opencode_subagents import SH_P, P, family

from hage.adapters.base import ProcessHandle
from hage.cli import RemoteError, _main
from hage.extensions.opencode.adapter import OpencodeAdapter

REAL_KILL = os.kill
SESSION = "ses_busy"
LIMIT = 10.0
FIRST = "first-turn"
NEXT = "next-turn"
SECOND_REQUEST = "per_2a3c26914002SecondSecondSecond"
REFUSAL = "not in hage's OpenCode store, so hage cannot resume it"


@pytest.fixture
def store(tmp_path):
    db = Db(tmp_path / "opencode.db")
    db.session(SESSION, title="Writing", busy=T0 + 20, idle=T0 + 10)
    yield db
    db.close()


class Processes:
    def __init__(self) -> None:
        self.handles: list[ProcessHandle] = []

    def __call__(self) -> list[ProcessHandle]:
        return list(self.handles)


async def row_when(paths, condition, sid: str = SESSION) -> dict:
    async with asyncio.timeout(LIMIT):
        while True:
            await call(paths, "session.discover")
            rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
            row = next((r for r in rows if r["agentSessionId"] == sid), {})
            if row and condition(row):
                return row
            await asyncio.sleep(0.05)


def _alive(pid: int) -> bool:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(out.stdout.strip()) and not out.stdout.strip().startswith("Z")


def server(pid: int, store: Db) -> ProcessHandle:
    return ProcessHandle(pid=pid, argv=("opencode", "serve", "--service"), open_files=(store.path,))


async def test_a_busy_session_is_live_with_no_terminal_while_a_server_holds_the_store(
    paths, live_pid, store, capsys
):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles.append(server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        assert (row["pid"], row["noTerminal"], row["sharedWriter"], row["terminalPid"]) == (
            live_pid,
            True,
            True,
            None,
        )
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        listed = [line for line in capsys.readouterr().out.splitlines() if SESSION in line]
        assert len(listed) == 1 and "live, no terminal" in listed[0]


async def test_a_client_that_names_the_session_is_its_terminal(paths, live_pid, store):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        tui = await asyncio.create_subprocess_exec("sleep", "60")
        try:
            table.handles += [
                server(live_pid, store),
                ProcessHandle(pid=tui.pid, argv=("opencode", "-s", SESSION)),
            ]
            row = await row_when(paths, lambda r: r["live"] and r["terminalPid"] is not None)
            assert (row["pid"], row["terminalPid"], row["noTerminal"]) == (live_pid, tui.pid, False)
        finally:
            tui.kill()
            await tui.wait()


async def test_a_busy_row_whose_writer_is_gone_is_not_live(paths, live_pid, store):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles.append(server(live_pid, store))
        await row_when(paths, lambda r: r["live"])
        table.handles.clear()
        row = await row_when(paths, lambda r: not r["live"])
        assert row["pid"] is None


async def test_a_session_whose_turn_ended_is_not_live_while_the_server_runs(paths, live_pid, store):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles.append(server(live_pid, store))
        await row_when(paths, lambda r: r["live"])
        store.settle(SESSION, T0 + 30)
        await row_when(paths, lambda r: not r["live"])


async def test_a_session_whose_own_turn_ended_is_live_and_its_working_subagent_runs(
    paths, live_pid, tmp_path
):
    db = Db(tmp_path / "opencode.db")
    family(db, child_busy=True, grandchild=False)
    db.job(SH_P, P, "shell", title="sleep 12; echo parent-bg")
    table = Processes()
    try:
        async with running_daemon(
            paths, None, scan=table, adapters={"opencode": OpencodeAdapter(db.path)}
        ):
            table.handles.append(server(live_pid, db))
            row = await row_when(paths, lambda r: r["live"], P)
            subs = (await call(paths, "session.subagents", {"sessionId": row["sessionId"]}))[
                "subagents"
            ]
            assert {s["id"]: s["state"] for s in subs}["ses_child"] == "running"
            jobs = (await call(paths, "session.backgroundJobs", {"sessionId": row["sessionId"]}))[
                "backgroundJobs"
            ]
            assert {j["id"]: j["state"] for j in jobs}[SH_P] == "running"
            db.settle("ses_child", T0 + 9000)
            row = await row_when(paths, lambda r: not r["live"], P)
            subs = (await call(paths, "session.subagents", {"sessionId": row["sessionId"]}))[
                "subagents"
            ]
            assert "running" not in {s["state"] for s in subs}
    finally:
        db.close()


async def test_a_session_whose_subagent_goes_idle_and_works_again_reads_live_again(
    paths, live_pid, tmp_path
):
    db = Db(tmp_path / "opencode.db")
    family(db, child_busy=True, grandchild=False)
    table = Processes()
    try:
        async with running_daemon(
            paths, None, scan=table, adapters={"opencode": OpencodeAdapter(db.path)}
        ):
            table.handles.append(server(live_pid, db))
            await row_when(paths, lambda r: r["live"], P)
            db.settle("ses_child", T0 + 9000)
            await row_when(paths, lambda r: not r["live"], P)
            db.busy("ses_child", T0 + 9500)
            row = await row_when(paths, lambda r: r["live"], P)
            subs = (await call(paths, "session.subagents", {"sessionId": row["sessionId"]}))[
                "subagents"
            ]
            assert {s["id"]: s["state"] for s in subs}["ses_child"] == "running"
    finally:
        db.close()


async def test_a_service_session_has_no_take_over_and_the_service_keeps_running(
    paths, live_pid, store, monkeypatch
):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles.append(server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        with intercepted_signals(monkeypatch, live_pid) as signals:
            for params in ({}, {"force": True}):
                with pytest.raises(RemoteError, match=REFUSAL):
                    await call(paths, "session.takeOver", {"sessionId": row["sessionId"], **params})
        assert signals == []
        assert _alive(live_pid)
        assert (await row_when(paths, lambda r: r["live"]))["pid"] == live_pid


async def test_a_busy_row_is_not_live_once_the_writer_its_plugin_named_is_gone(
    paths, live_pid, store
):
    table = Processes()
    private = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(
                paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
            ),
            Plugin(paths, private.pid, store.path) as plugin,
        ):
            table.handles += [server(live_pid, store), server(private.pid, store)]
            turn = await plugin.start_turn(SESSION)
            row = await row_when(paths, lambda r: r["live"] and r["pid"] == private.pid)
            private.kill()
            await private.wait()
            table.handles.remove(server(private.pid, store))
            await turn.close()
            row = await row_when(paths, lambda r: not r["live"])
            assert row["pid"] is None
            assert _alive(live_pid)
    finally:
        with contextlib.suppress(ProcessLookupError):
            private.kill()
        await private.wait()


async def test_a_busy_row_stays_live_by_the_server_its_plugin_named_after_the_connection_drops(
    paths, live_pid, store
):
    table = Processes()
    async with (
        running_daemon(paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}),
        Plugin(paths, live_pid, store.path) as plugin,
    ):
        table.handles.append(server(live_pid, store))
        turn = await plugin.start_turn(SESSION)
        await row_when(paths, lambda r: r["live"])
        await turn.close()
        await asyncio.sleep(0.2)
        row = await row_when(paths, lambda r: True)
        assert (row["live"], row["pid"], row["noTerminal"]) == (True, live_pid, True)


async def test_a_later_busy_turn_that_no_plugin_names_is_live_by_the_server_again(
    paths, live_pid, store
):
    table = Processes()
    gone = await asyncio.create_subprocess_exec("sleep", "60")
    async with (
        running_daemon(paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}),
        Plugin(paths, gone.pid, store.path) as plugin,
    ):
        table.handles.append(server(live_pid, store))
        turn = await plugin.start_turn(SESSION)
        await row_when(paths, lambda r: r["live"] and r["pid"] == gone.pid)
        gone.kill()
        await gone.wait()
        await turn.close()
        await row_when(paths, lambda r: not r["live"])
        store.settle(SESSION, T0 + 30)
        await call(paths, "session.discover")
        store.db.execute("update session_v2 set time_busy = ? where id = ?", (T0 + 40, SESSION))
        row = await row_when(paths, lambda r: r["live"])
        assert row["pid"] == live_pid


async def test_a_client_that_names_no_session_is_no_live_agent_hage_cannot_match(
    paths, live_pid, store
):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles += [
            server(live_pid, store),
            ProcessHandle(pid=4101, argv=("opencode", "run", "hello")),
            ProcessHandle(pid=4102, argv=("opencode", "run", "--standalone", "hello")),
            ProcessHandle(pid=4103, argv=("opencode",)),
            ProcessHandle(pid=4104, argv=("opencode", "-s", "ses_not_in_the_store")),
        ]
        swept = await call(paths, "session.discover")
        assert swept["unattributed"] == {"opencode": 1}


async def test_a_turn_that_ended_cleanly_leaves_no_writer_name_for_the_next_turn(
    paths, live_pid, store
):
    table = Processes()
    ended = await asyncio.create_subprocess_exec("sleep", "60")
    async with (
        running_daemon(paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}),
        Plugin(paths, ended.pid, store.path) as plugin,
    ):
        table.handles.append(server(live_pid, store))
        turn = await plugin.start_turn(SESSION)
        await row_when(paths, lambda r: r["live"] and r["pid"] == ended.pid)
        await plugin.say("session.execution.succeeded", SESSION)
        await turn.close()
        ended.kill()
        await ended.wait()
        store.settle(SESSION, T0 + 30)
        store.db.execute("update session_v2 set time_busy = ? where id = ?", (T0 + 40, SESSION))
        row = await row_when(paths, lambda r: r["live"])
        assert row["pid"] == live_pid


async def test_a_turn_end_that_names_no_pid_is_answered_when_no_writer_was_named(paths, store):
    async with (
        running_daemon(paths, None, adapters={"opencode": OpencodeAdapter(store.path)}),
        Plugin(paths, 0, store.path) as plugin,
    ):
        turn = await plugin.start_turn(SESSION)
        await row_when(paths, lambda r: True)
        unnamed = {k: v for k, v in plugin.who(SESSION).items() if k != "pid"}
        reply = await turn.send("session.execution.succeeded", unnamed)
        assert "error" not in reply


async def until_pending(paths, count: int) -> None:
    async with asyncio.timeout(LIMIT):
        while len(await pending(paths)) != count:
            await asyncio.sleep(0.01)


def private_server(pid: int, store: Db, ppid: int | None = None) -> ProcessHandle:
    argv = ("opencode", "serve", "--stdio", "--port", "0")
    return ProcessHandle(pid=pid, argv=argv, open_files=(store.path,), ppid=ppid)


class Alive:
    """The process table of the processes that still run."""

    def __init__(self) -> None:
        self.handles: list[ProcessHandle] = []

    def __call__(self) -> list[ProcessHandle]:
        return [h for h in self.handles if _alive(h.pid)]


async def reap(tui, child, follows) -> None:
    for process in (tui, child):
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
    follows.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await follows


def not_gated(daemon, monkeypatch) -> None:
    monkeypatch.setattr(daemon, "is_directory", lambda path: True)
    monkeypatch.setattr(daemon, "_probe_failure", lambda agent_type, adapter: None)


async def standalone_tui(paths, store, table):
    """A `--standalone` TUI of the session with its private server, which exits a moment after
    it (measured 0.07 to 0.17 s)."""
    tui = await asyncio.create_subprocess_exec("sleep", "60")
    child = await asyncio.create_subprocess_exec("sleep", "60")

    async def child_follows() -> None:
        await tui.wait()
        await asyncio.sleep(0.15)
        REAL_KILL(child.pid, signal.SIGKILL)

    table.handles += [
        ProcessHandle(pid=tui.pid, argv=("opencode", "--standalone", "-s", SESSION)),
        private_server(child.pid, store, ppid=tui.pid),
    ]
    return tui, child, asyncio.create_task(child_follows())


async def test_a_standalone_tui_that_names_the_session_is_its_own_terminal_whatever_the_order(
    paths, store
):
    for tui_first in (True, False):
        table = Alive()
        async with running_daemon(
            paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
        ):
            tui, child, follows = await standalone_tui(paths, store, table)
            if not tui_first:
                table.handles.reverse()
            try:
                row = await row_when(paths, lambda r: r["live"])
                assert (row["pid"], row["noTerminal"], row["sharedWriter"]) == (
                    tui.pid,
                    False,
                    False,
                )
            finally:
                await reap(tui, child, follows)


async def test_a_standalone_tui_of_the_users_store_offers_no_take_over(paths, store, monkeypatch):
    table = Alive()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        try:
            row = await row_when(paths, lambda r: r["live"])
            assert (row["pid"], row["takeOver"]) == (tui.pid, False)
            with pytest.raises(RemoteError, match=REFUSAL):
                await call(paths, "session.takeOver", {"sessionId": row["sessionId"]})
        finally:
            await reap(tui, child, follows)


async def test_moving_a_standalone_tui_ends_exactly_its_pid_and_waits_out_its_child(
    paths, store, monkeypatch
):
    table = Alive()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        table.handles.reverse()  # its server first: the TUI is still the process to end
        signals = []
        monkeypatch.setattr(
            "hage.daemon.os.kill",
            lambda pid, sig: (signals.append((pid, sig)), REAL_KILL(pid, sig)),
        )
        try:
            row = await row_when(paths, lambda r: r["live"])

            moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

            assert signals == [(tui.pid, signal.SIGTERM)]
            assert not _alive(tui.pid) and not _alive(child.pid)
            assert moved["pane"]["argv"] == ["opencode", "-s", SESSION]
            assert (moved["mode"], moved["runsIn"], "env" in moved["pane"]) == (
                "default",
                "pane",
                False,
            )
        finally:
            await reap(tui, child, follows)


async def test_a_standalone_tui_in_auto_keeps_auto_in_its_pane(paths, store, monkeypatch):
    table = Alive()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        table.handles[0] = ProcessHandle(
            pid=tui.pid, argv=("opencode", "--standalone", "--auto", "-s", SESSION)
        )
        try:
            row = await row_when(paths, lambda r: r["live"])
            moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
            assert moved["pane"]["argv"] == ["opencode", "--auto", "-s", SESSION]
        finally:
            await reap(tui, child, follows)


async def test_a_pane_row_keeps_its_mode_when_the_pane_is_default(
    paths, live_pid, store, monkeypatch
):
    """No flag on the writer's argv is default; the adapter default `auto` must not come back."""
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        made = await call(
            paths, "session.new", {"agent": "opencode", "cwd": "/w", "runsIn": "pane"}
        )
        pane_id = made["agentSessionId"]
        store.session(pane_id, title="In a pane", busy=T0 + 20, idle=T0 + 10)
        table.handles.append(server(live_pid, store))
        plan = await call(paths, "session.handOverPlan", {"sessionId": made["sessionId"]})
    assert (plan["mode"], plan["modeFrom"]) == ("default", "terminal")


async def test_a_service_session_moves_to_herdr_with_nothing_ended_and_its_service_live(
    paths, live_pid, store, monkeypatch
):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        table.handles.append(server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["endsNothing"], plan["pid"], plan["mode"]) == (True, None, "default")

        with intercepted_signals(monkeypatch, live_pid) as signals:
            moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

        assert signals == []
        assert moved["pane"]["argv"] == ["opencode", "-s", SESSION]
        assert (moved["mode"], moved["runsIn"], "env" in moved["pane"]) == (
            "default",
            "pane",
            False,
        )
        assert _alive(live_pid)
        assert (await row_when(paths, lambda r: r["runsIn"] == "pane"))["pid"] == live_pid


async def test_a_private_server_with_no_tui_client_is_never_a_second_view(
    paths, live_pid, store, monkeypatch
):
    """A `--standalone` TUI with no `-s` runs the session in a private server: a default pane
    would join the service and write the same conversation beside it."""
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        table.handles.append(private_server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
        assert (plan["pid"], plan["endsNothing"]) == (None, False)
        assert f"process {live_pid} is a server that a Herdr pane cannot view" in plan["refused"]
        assert "many sessions" not in plan["refused"]
        with intercepted_signals(monkeypatch, live_pid) as signals:
            with pytest.raises(RemoteError, match="no known terminal"):
                await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
        assert signals == [] and _alive(live_pid)


async def test_a_private_server_beside_the_service_still_refuses_the_move(
    paths, live_pid, store, monkeypatch
):
    """The service claims every busy session too: the pane would view the service while the
    private server goes on writing the same conversation."""
    table = Processes()
    private = await asyncio.create_subprocess_exec("sleep", "60")
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        table.handles += [server(live_pid, store), private_server(private.pid, store)]
        try:
            row = await row_when(paths, lambda r: r["live"])
            plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
            assert (plan["pid"], plan["endsNothing"]) == (None, False)
            assert (
                f"process {private.pid} is a server that a Herdr pane cannot view (it holds the session's store)"
                in plan["refused"]
            )
            with (
                intercepted_signals(monkeypatch, live_pid) as to_service,
                intercepted_signals(monkeypatch, private.pid) as to_private,
            ):
                with pytest.raises(RemoteError, match="no known terminal"):
                    await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
            assert to_service == [] and to_private == []
            assert _alive(live_pid) and _alive(private.pid)
        finally:
            private.kill()
            await private.wait()


async def test_moving_a_standalone_tui_beside_another_standalone_tui_ends_nothing(
    paths, store, monkeypatch
):
    """Another standalone TUI's private server claims every busy session of the store: ending
    this TUI mid-turn would leave the session to it, and the move refused after the end."""
    table = Alive()
    other = await asyncio.create_subprocess_exec("sleep", "60")
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        table.handles.append(private_server(other.pid, store))
        try:
            row = await row_when(paths, lambda r: r["live"])
            plan = await call(paths, "session.handOverPlan", {"sessionId": row["sessionId"]})
            assert plan["pid"] is None and f"process {other.pid}" in plan["refused"]
            with intercepted_signals(monkeypatch, tui.pid) as signals:
                with pytest.raises(RemoteError, match=f"also written by process {other.pid}"):
                    await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
            assert signals == [] and _alive(tui.pid)
        finally:
            other.kill()
            await other.wait()
            await reap(tui, child, follows)


async def test_moving_a_standalone_tui_mid_turn_beside_the_service_opens_the_pane_on_the_service(
    paths, store, live_pid, monkeypatch
):
    """SIGTERM mid-turn leaves the row busy, so the service then claims the session. The pane
    joins that service as a view: the move must not be refused after the TUI is gone."""
    table = Alive()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        table.handles.append(server(live_pid, store))
        try:
            row = await row_when(paths, lambda r: r["live"])
            assert row["pid"] == tui.pid

            with intercepted_signals(monkeypatch, live_pid) as signals:
                moved = await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})

            assert signals == []
            assert _alive(live_pid) and not _alive(tui.pid)
            assert moved["pane"]["argv"] == ["opencode", "-s", SESSION]
            assert (moved["ended"], moved["runsIn"]) == (True, "pane")
        finally:
            await reap(tui, child, follows)


async def test_a_private_server_that_outlives_its_tui_still_refuses_the_move_beside_the_service(
    paths, store, live_pid, monkeypatch
):
    table = Alive()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ) as daemon:
        not_gated(daemon, monkeypatch)
        tui, child, follows = await standalone_tui(paths, store, table)
        follows.cancel()
        table.handles.append(server(live_pid, store))
        try:
            row = await row_when(paths, lambda r: r["live"])
            with pytest.raises(RemoteError, match=f"process {child.pid}"):
                await call(paths, "session.moveToHerdr", {"sessionId": row["sessionId"]})
            assert _alive(live_pid) and _alive(child.pid)
        finally:
            await reap(tui, child, follows)


async def test_a_gone_writer_name_yields_once_the_store_shows_a_later_write(paths, live_pid, store):
    table = Processes()
    gone = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(
                paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
            ),
            Plugin(paths, gone.pid, store.path) as plugin,
        ):
            table.handles += [server(live_pid, store), server(gone.pid, store)]
            turn = await plugin.start_turn(SESSION)
            await row_when(paths, lambda r: r["live"] and r["pid"] == gone.pid)
            gone.kill()
            await gone.wait()
            table.handles.remove(server(gone.pid, store))
            await turn.close()
            await row_when(paths, lambda r: not r["live"])
            later = int(time.time() * 1000) + 1000
            store.message(SESSION, "msg_later", "user", {"text": "go on", "files": []}, later)
            row = await row_when(paths, lambda r: r["live"])
            assert row["pid"] == live_pid
    finally:
        with contextlib.suppress(ProcessLookupError):
            gone.kill()
        await gone.wait()


async def held_with(paths, frame: str) -> dict:
    """The hold of SESSION once the hello that names `frame` registered."""
    async with asyncio.timeout(LIMIT):
        while True:
            for held in (await call(paths, "hook.channels"))["sessions"]:
                if frame in held["frames"]:
                    return held
            await asyncio.sleep(0.01)


async def test_the_end_of_a_turn_keeps_the_name_the_next_turn_of_the_same_server_holds(
    paths, live_pid, store
):
    table = Processes()
    named = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(
                paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
            ),
            Plugin(paths, named.pid, store.path) as plugin,
        ):
            table.handles += [server(named.pid, store), server(live_pid, store)]
            first = await plugin.start_turn(SESSION, frames=[FIRST])
            await held_with(paths, FIRST)
            await row_when(paths, lambda r: r["live"] and r["pid"] == named.pid)
            second = await plugin.start_turn(SESSION, frames=[NEXT])
            await held_with(paths, NEXT)
            await first.send("session.execution.succeeded", plugin.who(SESSION))
            await first.half_close()
            row = await row_when(paths, lambda r: True)
            assert (row["live"], row["pid"]) == (True, named.pid)
            held = (await call(paths, "hook.channels"))["sessions"]
            assert [h["pid"] for h in held if h["sessionId"] == row["sessionId"]] == [named.pid]
            named.kill()
            await named.wait()
            table.handles.remove(server(named.pid, store))
            await second.close()
            row = await row_when(paths, lambda r: not r["live"])
            assert row["pid"] is None
    finally:
        with contextlib.suppress(ProcessLookupError):
            named.kill()
        await named.wait()


@pytest.mark.parametrize("window", ["read", "session"])
async def test_a_turn_that_ends_before_the_next_turn_of_its_server_holds_keeps_the_open_ask(
    paths, live_pid, store, monkeypatch, window
):
    table = Processes()
    async with (
        running_daemon(
            paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
        ) as daemon,
        Plugin(paths, live_pid, store.path) as plugin,
    ):
        table.handles.append(server(live_pid, store))
        first = await plugin.start_turn(SESSION, frames=[FIRST])
        await held_with(paths, FIRST)
        await row_when(paths, lambda r: r["live"] and r["pid"] == live_pid)
        answer = await plugin.ask(session=SESSION)
        await one_pending(paths)
        part = daemon._adapter_for("opencode").hook
        read, loop = part.read, asyncio.get_running_loop()

        async def first_turn_ends() -> None:
            await first.send("session.execution.succeeded", plugin.who(SESSION))
            await first.half_close()

        def read_while_the_first_turn_ends(event, payload, parent):
            if payload.get("frames") == [NEXT]:
                asyncio.run_coroutine_threadsafe(first_turn_ends(), loop).result()
            return read(event, payload, parent)

        session_for_hook = daemon._session_for_hook

        async def session_while_the_first_turn_ends(agent_type, hook, pane):
            if hook.payload.get("frames") == [NEXT]:
                await first_turn_ends()
            return await session_for_hook(agent_type, hook, pane)

        if window == "read":
            monkeypatch.setattr(part, "read", read_while_the_first_turn_ends)
        else:
            monkeypatch.setattr(daemon, "_session_for_hook", session_while_the_first_turn_ends)
        await plugin.start_turn(SESSION, frames=[NEXT])
        held = await held_with(paths, NEXT)
        assert held["pid"] == live_pid
        assert [a["sessionId"] for a in await pending(paths)] == [held["sessionId"]]
        assert not answer.done()
        row = await row_when(paths, lambda r: True)
        assert (row["live"], row["pid"]) == (True, live_pid)


async def test_the_drop_of_a_pid_s_hold_ends_its_asks_after_a_hold_that_names_no_pid(
    paths, live_pid, store
):
    table = Processes()
    asker = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(
                paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
            ),
            Plugin(paths, asker.pid, store.path) as plugin,
            Plugin(paths, 0, store.path) as old_client,
        ):
            table.handles += [server(asker.pid, store), server(live_pid, store)]
            first = await plugin.start_turn(SESSION, frames=[FIRST])
            await held_with(paths, FIRST)
            await row_when(paths, lambda r: r["live"] and r["pid"] == asker.pid)
            answer = await plugin.ask(session=SESSION)
            await one_pending(paths)
            await old_client.start_turn(SESSION, frames=[NEXT])
            await held_with(paths, NEXT)
            await first.half_close()
            await none_pending(paths)
            assert answer.done()
    finally:
        with contextlib.suppress(ProcessLookupError):
            asker.kill()
        await asker.wait()


async def test_the_drop_of_one_of_two_processes_that_hold_a_session_ends_only_its_own_asks(
    paths, live_pid, store
):
    other = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(paths, None, adapters={"opencode": OpencodeAdapter(store.path)}),
            Plugin(paths, other.pid, store.path) as dropped,
            Plugin(paths, live_pid, store.path) as stays,
        ):
            gone_turn = await dropped.start_turn(SESSION, frames=[FIRST])
            await held_with(paths, FIRST)
            await stays.start_turn(SESSION, frames=[NEXT])
            await held_with(paths, NEXT)
            gone = await dropped.ask("echo gone", SESSION, REQUEST)
            kept = await stays.ask("echo kept", SESSION, SECOND_REQUEST)
            await until_pending(paths, 2)
            await gone_turn.half_close()
            await asyncio.wait_for(gone, LIMIT)
            assert [a["title"] for a in await pending(paths)] == ["shell(echo kept)"]
            assert not kept.done()
    finally:
        with contextlib.suppress(ProcessLookupError):
            other.kill()
        await other.wait()


async def test_the_exit_of_one_of_two_asking_processes_ends_only_its_own_asks(
    paths, live_pid, store
):
    table = Alive()
    exited = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with (
            running_daemon(
                paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
            ),
            Plugin(paths, exited.pid, store.path) as first,
            Plugin(paths, live_pid, store.path) as second,
        ):
            table.handles.append(server(exited.pid, store))
            await row_when(paths, lambda r: r["live"] and r["pid"] == exited.pid)
            gone = await first.ask("echo gone", SESSION, REQUEST)
            kept = await second.ask("echo kept", SESSION, SECOND_REQUEST)
            await until_pending(paths, 2)
            exited.kill()
            await exited.wait()
            await asyncio.wait_for(gone, LIMIT)
            assert [a["title"] for a in await pending(paths)] == ["shell(echo kept)"]
            assert not kept.done()
    finally:
        with contextlib.suppress(ProcessLookupError):
            exited.kill()
        await exited.wait()


async def test_an_observed_ask_its_own_end_closes_leaves_no_asking_pid_behind(
    paths, live_pid, store
):
    async with (
        running_daemon(paths, None, adapters={"opencode": OpencodeAdapter(store.path)}) as daemon,
        Plugin(paths, live_pid, store.path) as plugin,
    ):
        await plugin.question(SESSION)
        await one_pending(paths)
        await plugin.cancel_question(SESSION)
        await none_pending(paths)
        assert daemon.asks._asker_pids == {}


async def until_unheld(paths, frame: str) -> None:
    async with asyncio.timeout(LIMIT):
        while any(frame in h["frames"] for h in (await call(paths, "hook.channels"))["sessions"]):
            await asyncio.sleep(0.01)


async def test_a_hold_drop_that_cannot_settle_keeps_a_live_askers_asks_until_it_exits(
    paths, store, monkeypatch
):
    asker = await asyncio.create_subprocess_exec("sleep", "60")
    reading, stuck, read_ended = threading.Event(), threading.Event(), threading.Event()
    try:
        async with (
            running_daemon(
                paths, None, adapters={"opencode": OpencodeAdapter(store.path)}
            ) as daemon,
            Plugin(paths, asker.pid, store.path) as plugin,
        ):
            turn = await plugin.start_turn(SESSION, frames=[FIRST])
            await held_with(paths, FIRST)
            answer = await plugin.ask(session=SESSION)
            await one_pending(paths)
            part = daemon._adapter_for("opencode").hook
            read = part.read

            def read_that_hangs(event, payload, parent):
                if payload.get("frames") == [NEXT]:
                    reading.set()
                    stuck.wait(LIMIT)
                    read_ended.set()
                return read(event, payload, parent)

            monkeypatch.setattr(part, "read", read_that_hangs)
            (await plugin.wire()).send("session.tool.success", {"frames": [NEXT]})
            assert await asyncio.to_thread(reading.wait, LIMIT)
            await turn.half_close()
            await until_unheld(paths, FIRST)
            await one_pending(paths)
            assert not answer.done()
            asker.kill()
            await asker.wait()
            await asyncio.wait_for(answer, LIMIT)
            await none_pending(paths)
            assert not read_ended.is_set()
    finally:
        stuck.set()
        with contextlib.suppress(ProcessLookupError):
            asker.kill()
        await asker.wait()


async def test_an_observed_ask_of_a_standalone_tui_ends_when_it_exits_with_no_hold(paths, store):
    table = Alive()
    async with (
        running_daemon(paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}),
    ):
        tui, child, follows = await standalone_tui(paths, store, table)
        try:
            await row_when(paths, lambda r: r["live"] and r["pid"] == tui.pid)
            async with Plugin(paths, child.pid, store.path) as plugin:
                await plugin.question(SESSION)
                await one_pending(paths)
                tui.kill()
                await tui.wait()
                await follows
                await none_pending(paths)
        finally:
            await reap(tui, child, follows)
