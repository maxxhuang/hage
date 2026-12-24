from __future__ import annotations

import asyncio
import contextlib
import subprocess

import pytest
from conftest import call, running_daemon
from opencode_wire import Plugin
from test_opencode_adapter import T0, Db

from hage.adapters.base import ProcessHandle
from hage.cli import RemoteError, _main
from hage.extensions.opencode.adapter import OpencodeAdapter

SESSION = "ses_busy"
LIMIT = 10.0
REFUSALS = {
    "session.takeOver": "not in hage's OpenCode store, so hage cannot resume it",
    "session.moveToHerdr": "not in hage's OpenCode store, so hage cannot resume it",
}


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


async def row_when(paths, condition) -> dict:
    async with asyncio.timeout(LIMIT):
        while True:
            await call(paths, "session.discover")
            rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
            row = next((r for r in rows if r["agentSessionId"] == SESSION), {})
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


async def test_taking_over_or_moving_a_live_opencode_session_is_refused_and_the_service_keeps_running(
    paths, live_pid, store
):
    table = Processes()
    async with running_daemon(
        paths, None, scan=table, adapters={"opencode": OpencodeAdapter(store.path)}
    ):
        table.handles.append(server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        for method, refusal in REFUSALS.items():
            with pytest.raises(RemoteError, match=refusal):
                await call(paths, method, {"sessionId": row["sessionId"]})
        assert _alive(live_pid)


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
