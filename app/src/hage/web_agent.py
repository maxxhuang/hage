"""`hage web install` and `hage web uninstall` (#908): the LaunchAgent that keeps `hage web` up.

They follow `hage daemon install` (#764): macOS only, the default home only, no agent session, and
the plist rules of `launch_agent`. The CLI passes its caller check; the daemon checks the caller."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from . import discovery, launch_agent, uninstall, update
from .client import Client, connect_or_start, ping
from .paths import Paths

START_WAIT = launch_agent.START_WAIT

CallerFacts = Callable[[Client], Awaitable[dict[str, Any]]]


def supervised_by_web_job(env: dict[str, str] | None = None) -> bool:
    """True when the web LaunchAgent runs this process. Its job restarts `hage web` on update."""
    return update.supervisor(env) == {"kind": "launchd", "label": launch_agent.WEB_LABEL}


def serving(paths: Paths, port: int) -> bool:
    """A `hage web` answers on the port: its pid file names a running hage web."""
    try:
        pid = int(uninstall.web_pid_path(paths.home, port).read_text())
    except OSError, ValueError:
        return False
    argv = discovery.argv_of(pid)
    return bool(argv) and discovery.command_is_hage(" ".join(argv), "web")


async def run(
    paths: Paths, action: str, *, port: int, force: bool, caller_facts: CallerFacts
) -> int:
    if not launch_agent.supported():
        print(
            f"hage web {action}: a LaunchAgent is macOS only. On Linux, keep `hage web` up with a"
            " systemd user unit.",
            file=sys.stderr,
        )
        return 1
    if action == "uninstall":
        return await _uninstall(paths, caller_facts)
    client = await connect_or_start(paths)
    client.facts = await caller_facts(client)
    try:
        return await _install(paths, client, port=port, force=force)
    finally:
        await client.close()


async def _install(paths: Paths, client: Client, *, port: int, force: bool) -> int:
    written = await client.call(
        "launchd.webInstall",
        {
            "path": os.environ.get("PATH", ""),
            "python": sys.executable,
            "port": port,
            "agentEnv": launch_agent.agent_env(os.environ),
            "force": force,
        },
    )
    await client.close()
    if written["backup"]:
        print(
            f"hage web install: replaced {written['plist']} (it differed in"
            f" {', '.join(written['changed'])}); the old file is at {written['backup']}."
        )
    # The job goes first: a KeepAlive job starts `hage web` again as soon as a stop ends it.
    unloaded, text = await asyncio.to_thread(launch_agent.unload, launch_agent.WEB_LABEL)
    if not unloaded:
        print(f"hage web install: launchctl did not unload the job ({text})", file=sys.stderr)
        return 1
    if not await asyncio.to_thread(_stop_foreground_web, paths, port):
        print(
            f"hage web install: hage web on port {port} did not stop; the plist is at"
            f" {written['plist']}, not loaded",
            file=sys.stderr,
        )
        return 1
    loaded, text = await asyncio.to_thread(launch_agent.load, launch_agent.WEB_LABEL)
    if not loaded:
        print(
            f"hage web install: launchctl did not load {written['plist']} ({text})",
            file=sys.stderr,
        )
        return 1
    deadline = asyncio.get_running_loop().time() + START_WAIT
    while not await asyncio.to_thread(serving, paths, port):
        if asyncio.get_running_loop().time() > deadline:
            print(
                f"hage web install: launchd did not bring hage web up on port {port}; see"
                f" {paths.web_stderr}",
                file=sys.stderr,
            )
            return 1
        await asyncio.sleep(0.2)
    print(f"hage web install: launchd runs hage web now on port {port} ({written['plist']}).")
    return 0


def _stop_foreground_web(paths: Paths, port: int) -> bool:
    """Stop the hage web that a person started by hand on this port. False if it did not stop."""
    for file, pid in uninstall.web_processes(paths.home):
        if file.name != f"web-{port}.pid":
            continue
        if not discovery.stop_process(pid, "web"):
            return False
        file.unlink(missing_ok=True)
    return True


async def _uninstall(paths: Paths, caller_facts: CallerFacts) -> int:
    """Unload the job, then remove its plist. A daemon that is up first checks the caller (an
    agent may not uninstall). None is started: with no daemon, no agent session can run this."""
    if await ping(paths) is not None:
        client = await connect_or_start(paths)
        client.facts = await caller_facts(client)
        try:
            await client.call("launchd.webUninstall")
        finally:
            await client.close()
    path = launch_agent.plist_path(launch_agent.WEB_LABEL)
    unloaded, text = await asyncio.to_thread(launch_agent.unload, launch_agent.WEB_LABEL)
    if not unloaded:
        print(f"hage web uninstall: launchctl did not unload the job ({text})", file=sys.stderr)
        return 1
    if await asyncio.to_thread(launch_agent.remove_plist, launch_agent.WEB_LABEL):
        print(f"removed {path}")
    else:
        print("no web LaunchAgent was installed")
    print("launchd no longer starts or keeps up hage web.")
    return 0
