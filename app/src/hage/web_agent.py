"""`hage web install` and `hage web uninstall` (#908): the LaunchAgent that keeps `hage web` up.

They follow `hage daemon install` (#764): macOS only, the default home only, no agent session, and
the plist rules of `launch_agent`. The CLI passes its caller check; the daemon checks the caller."""

from __future__ import annotations

import asyncio
import errno
import os
import socket
import sys

from . import discovery, launch_agent, uninstall
from .client import CallerFacts, Client, connect_or_start, ping, poll_until
from .paths import Paths

START_WAIT = launch_agent.START_WAIT
DEFAULT_PORT = 8765
HOST = "127.0.0.1"
BACKLOG = 2048


def port_refusal(port: int) -> str | None:
    return None if 0 < port < 65536 else "port is a number from 1 to 65535"


def listen(port: int) -> socket.socket:
    """The socket that `hage web` serves on. It is not inheritable, so an exec or a child process
    does not keep the port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        sock.listen(BACKLOG)
    except OSError:
        sock.close()
        raise
    return sock


def refusal_text(port: int, error: OSError) -> str:
    if error.errno == errno.EADDRINUSE:
        return f"port {port} is in use by another process"
    return f"cannot listen on port {port}: {error.strerror}"


def listen_refusal(port: int) -> str | None:
    """Why `hage web` cannot listen on the port, or None. It opens the socket and closes it."""
    try:
        listen(port).close()
    except OSError as error:
        return refusal_text(port, error)
    return None


def held_refusal(paths: Paths, port: int) -> str | None:
    """Why a start on the port is refused, or None. This home's own web may keep its port."""
    return None if serving(paths, port) else listen_refusal(port)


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
    job = launch_agent.install_job(paths, port)
    refused = (
        port_refusal(port)
        or launch_agent.install_refusal(paths, job, force=force)
        or held_refusal(paths, port)
    )
    if refused:
        print(f"hage web install: {refused}", file=sys.stderr)
        return 1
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
    if await asyncio.to_thread(uninstall.stop_web_processes, paths.home, port=port):
        print(
            f"hage web install: hage web on port {port} did not stop; the plist is at"
            f" {written['plist']}, not loaded",
            file=sys.stderr,
        )
        return 1
    paths.web_stopped_marker.unlink(missing_ok=True)
    loaded, text = await asyncio.to_thread(launch_agent.load, launch_agent.WEB_LABEL)
    if not loaded:
        print(
            f"hage web install: launchctl did not load {written['plist']} ({text})",
            file=sys.stderr,
        )
        return 1
    if not await poll_until(lambda: asyncio.to_thread(serving, paths, port), START_WAIT):
        print(
            f"hage web install: launchd did not bring hage web up on port {port}; see"
            f" {paths.web_stderr}",
            file=sys.stderr,
        )
        return 1
    print(f"hage web install: launchd runs hage web now on port {port} ({written['plist']}).")
    return 0


async def _uninstall(paths: Paths, caller_facts: CallerFacts) -> int:
    """Unload the job, then remove its plist. A daemon that is up first checks the caller (an
    agent may not uninstall). None is started: with no daemon, no agent session can run this."""
    if not launch_agent.serves(paths.home):
        print(f"hage web uninstall: {launch_agent.DEFAULT_HOME_ONLY}", file=sys.stderr)
        return 1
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
