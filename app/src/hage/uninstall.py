"""`hage uninstall` (#679): stop hage and its web page, remove what hage wrote into each agent,
then remove the tool. A home other than the default keeps the tool and the agents' files it
does not own; `--purge` also removes the home."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from . import launch_agent
from .discovery import argv_of, command_is_hage, stop_process
from .install import install_channel
from .paths import Paths, is_default_home


def owns_tool(home: Path) -> bool:
    """Only the default home removes the tool: it is the one install of hage on the machine."""
    return is_default_home(home)


def web_pid_path(home: Path, port: int) -> Path:
    """The pid file of the `hage web` on `port`: a plain integer, the pid."""
    return home / f"web-{port}.pid"


def web_info_path(home: Path, port: int) -> Path:
    """What the `hage web` on `port` says of itself: its start, its version, its code
    folder and when it loaded that code (JSON)."""
    return home / f"web-{port}.json"


def port_of(pid_file: Path) -> int:
    return int(pid_file.name.removeprefix("web-").removesuffix(".pid"))


def web_pid_files(home: Path) -> list[Path]:
    return sorted(home.glob("web-*.pid"))


def web_pid_names(home: Path, port: int, pid: int) -> bool:
    """The pid file of the `hage web` on `port` names `pid`."""
    try:
        return int(web_pid_path(home, port).read_text()) == pid
    except OSError, ValueError:
        return False


def web_info(home: Path, port: int) -> dict | None:
    try:
        return json.loads(web_info_path(home, port).read_text())
    except OSError, ValueError:
        return None


def web_processes(home: Path) -> list[tuple[Path, int]]:
    """The `hage web` processes that this home's pid files name, and are still running."""
    found = []
    for file in web_pid_files(home):
        try:
            pid = int(file.read_text())
        except OSError, ValueError:
            continue
        argv = argv_of(pid)
        if argv and command_is_hage(" ".join(argv), "web"):
            found.append((file, pid))
    return found


def stop_web_processes(home: Path, *, port: int | None = None) -> list[int]:
    """Stop the `hage web` processes that the pid files name (only the one on `port`, when given),
    and remove their pid and info files. Returns the pids that did not stop."""
    failed = []
    for file, pid in web_processes(home):
        if port is not None and port_of(file) != port:
            continue
        if not stop_process(pid, "web"):
            failed.append(pid)
            continue
        remove_web_files(home, port_of(file))
    return failed


def remove_web_files(home: Path, port: int) -> None:
    web_pid_path(home, port).unlink(missing_ok=True)
    web_info_path(home, port).unlink(missing_ok=True)


def uv_path() -> str | None:
    return shutil.which("uv")


def run_uv(args: list[str]) -> int:
    return subprocess.run(["uv", *args], check=False).returncode


def _tool_line(channel: str, owned: bool) -> str:
    if not owned:
        return "kept    the hage tool: only the default home (~/.hage) removes it"
    if channel == "unmanaged":
        return "cannot  remove the hage tool: it was not installed by uv"
    checkout = " (your checkout stays)" if channel == "source" else ""
    return f"tool    uv tool uninstall hage ({channel}){checkout}"


def confirmed(
    paths: Paths,
    *,
    dry_run: bool,
    purge: bool,
    yes: bool,
    ask: Callable[[str], bool] | None = None,
) -> bool:
    """Whether the uninstall may go on; each refusal prints its line. It needs no daemon, so the
    CLI asks before it starts one (#1281)."""
    if dry_run:
        return True
    channel = install_channel().channel
    if channel == "unmanaged":
        print(
            "hage uninstall: this hage was not installed by uv, so hage cannot remove it."
            " Remove it with the tool that installed it.",
            file=sys.stderr,
        )
        return False
    if owns_tool(paths.home) and uv_path() is None:
        print("hage uninstall: uv is not on PATH, so the tool cannot be removed.", file=sys.stderr)
        return False
    if yes:
        return True
    if ask is None:
        print("hage uninstall: add --yes to run it, or --dry-run to see the plan.", file=sys.stderr)
        return False
    question = "Uninstall hage now" + (f" and remove {paths.home}" if purge else "") + "? [y/N] "
    if not ask(question):
        print("hage uninstall: nothing changed.", file=sys.stderr)
        return False
    return True


async def run(
    paths: Paths, call: Callable[..., Awaitable[Any]], *, dry_run: bool, purge: bool
) -> int:
    """The uninstall, after `confirmed`."""
    channel = install_channel().channel
    owned = owns_tool(paths.home)
    needs_tool = owned and channel != "unmanaged"
    ping = await call("daemon.ping", {})
    plan = await call("uninstall.agents", {"dryRun": True})
    webs = web_processes(paths.home)
    lines = [f"stop    hage web (pid {pid})" for _, pid in webs]
    lines.append(f"stop    the daemon (pid {ping['pid']})")
    for agent in plan["agents"]:
        lines.append(f"agent   {agent['agent']}")
        for item in agent["paths"]:
            verb = "entry   " if item["entry"] else "remove  "
            lines.append(f"  {verb} {item['path']}")
    web_plist = launch_agent.plist_path(launch_agent.WEB_LABEL)
    web_installed = launch_agent.web_job_installed(paths.home)
    if web_installed:
        lines.append(f"unload  launchd job {launch_agent.WEB_LABEL} (the web LaunchAgent)")
        lines.append(f"remove  {web_plist}")
    agent_plist = launch_agent.plist_path()
    daemon_installed = launch_agent.serves(paths.home) and agent_plist.exists()
    if daemon_installed:
        lines.append(f"unload  launchd job {launch_agent.LABEL} (the LaunchAgent)")
        lines.append(f"remove  {agent_plist}")
    lines.append(_tool_line(channel, owned))
    if purge:
        lines.append(f"remove  {paths.home} (--purge)")
    else:
        lines.append(f"kept    {paths.home} (sessions and the store; --purge removes it)")
    lines.append(f"kept    {paths.ledger} (the cost ledger, shared by every home)")
    print("\n".join(lines))
    if dry_run:
        print("dry run: nothing changed")
        return 0

    # The web job goes before its process stops: a KeepAlive job would start hage web again.
    if web_installed:
        unloaded, text = await asyncio.to_thread(launch_agent.unload, launch_agent.WEB_LABEL)
        if not unloaded:
            print(
                f"hage uninstall: launchctl did not unload {launch_agent.WEB_LABEL} ({text});"
                " nothing else changed.",
                file=sys.stderr,
            )
            return 1
        launch_agent.remove_plist(launch_agent.WEB_LABEL)
    failed = await asyncio.to_thread(stop_web_processes, paths.home)
    if failed:
        print(
            f"hage uninstall: hage web (pid {failed[0]}) did not stop; nothing else changed.",
            file=sys.stderr,
        )
        return 1
    for file in web_pid_files(paths.home):
        remove_web_files(paths.home, port_of(file))
    await call("uninstall.agents", {"dryRun": False})
    if daemon_installed:
        unloaded, text = await asyncio.to_thread(launch_agent.unload)
        if not unloaded:
            print(
                f"hage uninstall: launchctl did not unload {launch_agent.LABEL} ({text}); the"
                " daemon and the tool are kept.",
                file=sys.stderr,
            )
            return 1
        launch_agent.remove_plist()
    if not await asyncio.to_thread(stop_process, ping["pid"], "daemon"):
        print(
            f"hage uninstall: the daemon (pid {ping['pid']}) did not stop; the tool is kept.",
            file=sys.stderr,
        )
        return 1
    paths.stopped_marker.unlink(missing_ok=True)
    paths.web_stopped_marker.unlink(missing_ok=True)
    if purge:
        shutil.rmtree(paths.home, ignore_errors=True)
    if needs_tool:
        code = run_uv(["tool", "uninstall", "hage"])
        if code:
            return code
    print("hage is removed.")
    return 0
