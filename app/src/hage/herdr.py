"""Herdr's CLI, shared: the bridge drives panes with it, the daemon reads its agent list.

hage names every agent it starts in a pane (`agent_name`), so the agent list says which
pane runs which session, and when its agent is gone.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

TIMEOUT = 3.0
# `agent start` blocks until the agent is ready: 3 to 6 s measured (#185), longer after a turn.
START_WAIT = 30.0
# How long a dialog in a new pane may wait for the human before its first prompt is dropped.
READY_WAIT = 600.0

Run = Callable[[list[str]], Awaitable[Any]]

# Herdr gives these to every process in a pane. A process hage starts that keeps them can
# claim that pane in Herdr, as an agent's own session-start hook can (#203). The socket variables stay.
PANE_IDENTITY = ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID")


class HerdrError(Exception):
    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PaneAgent:
    pane_id: str
    # The agent's session as Herdr reports it; None until the agent names one.
    session: str | None
    # "id", or "path" (an agent that names its transcript).
    kind: str | None = None


def drop_pane_identity(env: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k not in PANE_IDENTITY}


def agent_name(session_id: str) -> str:
    return f"hage-{session_id[2:10]}"


async def pane_agents(run: Run | None = None) -> dict[str, PaneAgent] | None:
    """The agents Herdr runs, by name. None: no Herdr to ask, which is not "no agents"."""
    try:
        agents = (await (run or run_herdr)(["agent", "list"])).get("agents", [])
    except HerdrError:
        return None
    return {
        a["name"]: PaneAgent(
            a.get("pane_id") or "",
            (a.get("agent_session") or {}).get("value"),
            (a.get("agent_session") or {}).get("kind"),
        )
        for a in agents
        if a.get("name")
    }


async def run_herdr(args: list[str]) -> Any:
    binary = shutil.which("herdr")
    if not binary:
        raise HerdrError("herdr is not installed")
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise HerdrError(str(exc)) from exc
    wait = {("agent", "start"): START_WAIT + 5, ("agent", "wait"): READY_WAIT + 5}.get(
        tuple(args[:2]), TIMEOUT
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), wait)
    except TimeoutError as exc:
        proc.kill()
        raise HerdrError("herdr did not answer") from exc
    # Some commands (pane run) answer success with no output at all.
    if not out.strip() and proc.returncode == 0:
        return {}
    try:
        # A refusal is written to stderr.
        reply = json.loads(out if out.strip() else err)
    except ValueError as exc:
        raise HerdrError("herdr is not running") from exc
    if "error" in reply:
        raise HerdrError(reply["error"].get("message", "herdr refused"), reply["error"].get("code"))
    if proc.returncode:
        raise HerdrError(f"herdr exited {proc.returncode}")
    return reply.get("result", reply)
