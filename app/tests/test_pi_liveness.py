"""Liveness on surfaces N and O (#69): pi is seen live, and an exit is seen within seconds.

pi never holds its session file open, so the sweep cannot link its process to a session.
hage's extension holds one connection per session and names the pid; the drop is the exit.
Agents with no extension are seen to exit by the exit watch on their pid, not by the sweep.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage.adapters.base import ProcessHandle
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi import hook as pi_hook
from hage.extensions.pi.adapter import PiAdapter

SESSION = "01JPI0000000000000000000AA"


def payload(**more) -> dict:
    return {
        "sessionId": SESSION,
        "sessionFile": f"/tmp/pi/{SESSION}.jsonl",
        "cwd": "/tmp/pi-ws",
        "pid": os.getpid(),
        **more,
    }


async def held(paths, agent: str = "pi", **more) -> asyncio.StreamWriter:
    _, writer = await asyncio.open_unix_connection(str(paths.socket))
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "hook.permission",
        "params": {"agent": agent, "event": "session_start", "payload": payload(**more)},
    }
    writer.write((json.dumps(request) + "\n").encode())
    await writer.drain()
    return writer


async def ours(paths) -> dict | None:
    return next(
        (
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["agentSessionId"] == SESSION
        ),
        None,
    )


async def until(check, limit: float = 2.0) -> None:
    for _ in range(int(limit / 0.01)):
        if await check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never became true")


async def live(paths) -> bool:
    found = await ours(paths)
    return bool(found and found["live"])


async def not_live(paths) -> bool:
    found = await ours(paths)
    return bool(found and not found["live"])


def dead_pid() -> int:
    done = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        text=True,
        check=True,
    )
    return int(done.stdout)


# -- the extension file ------------------------------------------------------


def test_pi_gets_the_same_extension_naming_pi(tmp_path) -> None:
    target = Path(pi_hook.HOOK.install(tmp_path, tmp_path / "d.sock")["shim"])
    assert target == pi_hook.HOOK.path(tmp_path)
    text = target.read_text()
    assert 'const AGENT = "pi";' in text and "__HAGE_" not in text
    assert 'const AGENT = "omp";' in omp_hook.render(tmp_path / "d.sock")
    state = pi_hook.HOOK.state(tmp_path)
    assert state["installed"] and not state["stale"] and state["reach"] == "liveness"


def test_pi_holds_on_session_start_and_reports_nothing_else() -> None:
    hold = pi_hook.read("session_start", payload())
    assert hold.action == "hold" and hold.agent_session_id == SESSION
    assert hold.payload["pid"] == os.getpid()
    assert pi_hook.read("tool_execution_start", payload(toolName="bash")).action == "pass"


# -- the daemon --------------------------------------------------------------


async def test_a_foreign_pi_is_live_while_its_extension_holds(paths, adapter) -> None:
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        writer = await held(paths)
        await until(lambda: live(paths))
        found = await ours(paths)
        assert (found["agent"], found["pid"], found["liveness"]) == ("pi", os.getpid(), "alive")

        writer.close()
        await until(lambda: not_live(paths))
        assert (await ours(paths))["pid"] is None


async def test_the_drop_ends_liveness_the_sweep_found(paths, adapter) -> None:
    async with running_daemon(paths, adapter, adapters={"omp": OmpAdapter()}) as d:
        writer = await held(paths, agent="omp")
        await until(lambda: live(paths))
        d.held_pids.clear()
        d.live_pids[(await ours(paths))["sessionId"]] = os.getpid()
        writer.close()
        await until(lambda: not_live(paths))


async def test_an_exited_pid_stops_being_live_without_a_sweep(paths, adapter) -> None:
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        writer = await held(paths)
        await until(lambda: live(paths))
        session_id = (await ours(paths))["sessionId"]
        writer.close()
        await until(lambda: not_live(paths))
        d._live(session_id, dead_pid())
        await until(lambda: not_live(paths))


async def test_a_watched_pid_stops_being_live_at_its_exit(paths, adapter) -> None:
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        writer = await held(paths)
        await until(lambda: live(paths))
        session_id = (await ours(paths))["sessionId"]
        writer.close()
        await until(lambda: not_live(paths))
        sleeper = await asyncio.create_subprocess_exec("sleep", "30")
        d._live(session_id, sleeper.pid)
        assert await live(paths)
        sleeper.kill()
        await until(lambda: not_live(paths), limit=0.5)
        assert session_id not in d.live_pids
        await sleeper.wait()


async def test_a_held_pi_is_not_counted_as_unmatched(paths, adapter) -> None:
    """pi holds no file, so the sweep sees its process and cannot name the session."""
    process = ProcessHandle(pid=os.getpid(), argv=("node", "/opt/homebrew/bin/pi"))
    async with running_daemon(
        paths, adapter, scan=lambda: [process], adapters={"pi": PiAdapter()}
    ) as d:
        assert (await d.sweep())["unattributed"] == {"pi": 1}
        writer = await held(paths)
        await until(lambda: live(paths))
        assert (await d.sweep())["unattributed"] == {}
        writer.close()


# -- the real extension, under bun --------------------------------------------

HOST = Path(__file__).with_name("fake_omp_host.ts")


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_makes_pi_live_until_it_is_killed(paths, adapter, tmp_path) -> None:
    extension = tmp_path / "hage.ts"
    extension.write_text(pi_hook.HOOK.render(paths.socket))
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            SESSION,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )

        async def emit(name: str, **data) -> None:
            host.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
            await host.stdin.drain()

        try:
            await emit("session_start", reason="startup")
            await until(lambda: live(paths), 5)
            assert (await ours(paths))["pid"] == host.pid

            # pi's `/new`: a shutdown, then a start. The extension must hold again.
            await emit("session_shutdown", reason="new")
            await until(lambda: not_live(paths), 5)
            await emit("session_start", reason="new")
            await until(lambda: live(paths), 5)

            host.kill()
            await until(lambda: not_live(paths), 5)
        finally:
            if host.returncode is None:
                host.kill()
            await host.wait()
