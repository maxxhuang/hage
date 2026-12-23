from __future__ import annotations

import asyncio
import subprocess

import pytest
from conftest import call, running_daemon
from test_opencode_adapter import T0, Db

from hage.adapters.base import OperationUnavailable, ProcessHandle
from hage.cli import RemoteError, _main
from hage.extensions.opencode.adapter import OpencodeAdapter

SESSION = "ses_busy"
LIMIT = 10.0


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


async def test_hage_never_ends_the_service_to_take_over_or_move_a_session_it_writes(
    paths, live_pid, store
):
    adapter, table = OpencodeAdapter(store.path), Processes()
    async with running_daemon(paths, None, scan=table, adapters={"opencode": adapter}) as daemon:
        table.handles.append(server(live_pid, store))
        row = await row_when(paths, lambda r: r["live"])
        for method in ("session.takeOver", "session.moveToHerdr"):
            with pytest.raises(RemoteError):
                await call(paths, method, {"sessionId": row["sessionId"]})
        stored = daemon.store.resolve(row["sessionId"])
        with pytest.raises(OperationUnavailable, match="hage never ends it"):
            await daemon._end_terminal(stored, adapter, False)
        assert _alive(live_pid)
