"""`hage uninstall` (#679): stop hage and its web page, remove what hage wrote into each agent,
then remove the tool. A home other than the default keeps the tool and the agents' files it
does not own; `--purge` also removes the home."""

from __future__ import annotations

import asyncio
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
    return home / f"web-{port}.pid"


def web_processes(home: Path) -> list[tuple[Path, int]]:
    """The `hage web` processes that this home's pid files name, and are still running."""
    found = []
    for file in sorted(home.glob("web-*.pid")):
        try:
            pid = int(file.read_text())
        except OSError, ValueError:
            continue
        argv = argv_of(pid)
        if argv and command_is_hage(" ".join(argv), "web"):
            found.append((file, pid))
    return found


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


async def run(
    paths: Paths,
    call: Callable[..., Awaitable[Any]],
    *,
    dry_run: bool,
    purge: bool,
    yes: bool,
    ask: Callable[[str], bool] | None = None,
) -> int:
    channel = install_channel().channel
    owned = owns_tool(paths.home)
    needs_tool = owned and channel != "unmanaged"
    ping = await call("daemon.ping", {})
    plan = await call("uninstall.agents", {"dryRun": True})
    if channel == "unmanaged" and not dry_run:
        print(
            "hage uninstall: this hage was not installed by uv, so hage cannot remove it."
            " Remove it with the tool that installed it.",
            file=sys.stderr,
        )
        return 1
    if needs_tool and not dry_run and uv_path() is None:
        print("hage uninstall: uv is not on PATH, so the tool cannot be removed.", file=sys.stderr)
        return 1
    if not dry_run and not yes:
        if ask is None:
            print(
                "hage uninstall: add --yes to run it, or --dry-run to see the plan.",
                file=sys.stderr,
            )
            return 1
        question = (
            "Uninstall hage now" + (f" and remove {paths.home}" if purge else "") + "? [y/N] "
        )
        if not ask(question):
            print("hage uninstall: nothing changed.", file=sys.stderr)
            return 1

    webs = web_processes(paths.home)
    lines = [f"stop    hage web (pid {pid})" for _, pid in webs]
    lines.append(f"stop    the daemon (pid {ping['pid']})")
    for agent in plan["agents"]:
        lines.append(f"agent   {agent['agent']}")
        for item in agent["paths"]:
            verb = "entry   " if item["entry"] else "remove  "
            lines.append(f"  {verb} {item['path']}")
    web_plist = launch_agent.plist_path(launch_agent.WEB_LABEL)
    if web_plist.exists():
        lines.append(f"unload  launchd job {launch_agent.WEB_LABEL} (the web LaunchAgent)")
        lines.append(f"remove  {web_plist}")
    agent_plist = launch_agent.plist_path()
    if agent_plist.exists():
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
    if web_plist.exists():
        unloaded, text = await asyncio.to_thread(launch_agent.unload, launch_agent.WEB_LABEL)
        if not unloaded:
            print(
                f"hage uninstall: launchctl did not unload {launch_agent.WEB_LABEL} ({text});"
                " nothing else changed.",
                file=sys.stderr,
            )
            return 1
        launch_agent.remove_plist(launch_agent.WEB_LABEL)
    for _file, pid in webs:
        if not await asyncio.to_thread(stop_process, pid, "web"):
            print(
                f"hage uninstall: hage web (pid {pid}) did not stop; nothing else changed.",
                file=sys.stderr,
            )
            return 1
    for file in paths.home.glob("web-*.pid"):
        file.unlink(missing_ok=True)
    await call("uninstall.agents", {"dryRun": False})
    if launch_agent.plist_path().exists():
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
    if purge:
        shutil.rmtree(paths.home, ignore_errors=True)
    if needs_tool:
        code = run_uv(["tool", "uninstall", "hage"])
        if code:
            return code
    print("hage is removed.")
    return 0
