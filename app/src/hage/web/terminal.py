"""The terminal a human can be sent to for a session, computed per request from Herdr and ps.

The bridge opens and drives panes; the daemon only reads Herdr's agent list (`hage.herdr`).
A missing Herdr only takes Focus and Open away.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import cache
from typing import Any, Protocol

from ..adapters.base import AgentAdapter
from ..herdr import READY_WAIT, START_WAIT, TIMEOUT, HerdrError, Run, run_herdr
from ..paths import Paths
from ..preflight import FOCUS_MOVES_VIEW

log = logging.getLogger(__name__)

# A new pane's shell needs time to reach its prompt; `agent start` refuses until then (#195).
SHELL_WAIT = 10.0
SHELL_POLL = 0.25
# A first prompt waits this long for its pane's chat name (a trust dialog may hold it).
NAME_WAIT = 60.0
NAME_POLL = 0.5


@dataclass(frozen=True)
class Pane:
    pane_id: str
    workspace_id: str
    cwd: str | None


class Panes(dict):
    """Panes by their agent's session value. `seen` has every agent pane by pane id with
    its status, also one whose agent names no session yet, as in a trust dialog. `unbound`
    has each of those by pane id with its agent kind."""

    def __init__(
        self,
        by_session: dict[str, Pane],
        seen: dict[str, str],
        unbound: dict[str, tuple[str, Pane]] | None = None,
    ) -> None:
        super().__init__(by_session)
        self.seen = seen
        self.unbound = unbound or {}


class Herdr(Protocol):
    async def panes(self) -> dict[str, Pane] | None: ...
    async def focus(self, pane_id: str) -> dict[str, Any]: ...
    async def open(
        self, cwd: str, command: str, label: str, env: dict[str, str] | None = None
    ) -> dict[str, Any]: ...
    async def new_pane(
        self, cwd: str, label: str, workspace_label: str, env: dict[str, str] | None = None
    ) -> str: ...
    async def start_agent(
        self, pane_id: str, name: str, kind: str, argv: list[str]
    ) -> dict[str, Any]: ...
    async def prompt(self, pane_id: str, text: str) -> None: ...
    async def wait_ready(self, pane_id: str) -> None: ...
    async def wait_for_session(self, pane_id: str) -> None: ...
    async def close_pane(self, pane_id: str) -> None: ...


_home: list[Paths] = []


def use_home(paths: Paths) -> None:
    """The home whose agents (its extensions that are on) this bridge reads."""
    _home[:] = [paths]
    _adapters.cache_clear()


def _paths() -> Paths:
    return _home[0] if _home else Paths.resolve()


@cache
def _adapters() -> dict[str, AgentAdapter]:
    from ..agents import registry

    return registry(_paths())[0]


def pane_for(row: dict[str, Any], panes: dict[str, Pane] | None) -> Pane | None:
    adapter = _adapters().get(row["agent"])
    key = adapter.herdr_join_field if adapter else None
    return (panes or {}).get(row.get(key) or "") if key else None


def tty_pid(row: dict[str, Any]) -> int | None:
    """The process whose tty is the session's terminal: the one that shows it, else its
    writer, unless the writer has no terminal of its own (a shared daemon)."""
    return row.get("terminalPid") or (None if row.get("noTerminal") else row.get("pid"))


def inferred_panes(rows: list[dict[str, Any]], panes: Panes | None) -> dict[str, str]:
    """A pane for a session live with no known terminal, inferred (#385): the one pane of its
    agent that names no session, in the folder where it is the one such session."""
    unbound = panes.unbound if panes is not None else {}
    by_place: dict[tuple[str, str], list[str]] = {}
    for pane_id, (kind, pane) in unbound.items():
        if pane.cwd:
            by_place.setdefault((kind, os.path.realpath(pane.cwd)), []).append(pane_id)
    threads: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        if r.get("noTerminal") and r.get("cwd"):
            threads.setdefault((r["agent"], os.path.realpath(r["cwd"])), []).append(r["sessionId"])
    return {
        ids[0]: by_place[place][0]
        for place, ids in threads.items()
        if len(ids) == 1 and len(by_place.get(place, ())) == 1
    }


def terminal_for(
    row: dict[str, Any],
    panes: Panes | None,
    ttys: dict[int, str],
    spawned: dict[str, str] | None = None,
    inferred: dict[str, str] | None = None,
) -> dict[str, Any]:
    pane = pane_for(row, panes)
    pane_id = pane.pane_id if pane else None
    waiting = guessed = False
    if pane_id is None and row.get("runsIn") == "pane":
        # Before its agent names a session, a pane hage opened is found by its own id.
        mine, seen = (spawned or {}).get(row["sessionId"]), panes.seen if panes is not None else {}
        if mine in seen:
            pane_id, waiting = mine, seen[mine] == "blocked"
    tty = None if pane_id else ttys.get(tty_pid(row) or 0)
    if pane_id is None and tty is None and row["sessionId"] in (inferred or {}):
        pane_id, guessed = inferred[row["sessionId"]], True
    return {
        "pane": pane_id,
        "tty": tty,
        "waiting": waiting,
        "inferred": guessed,
        "resume": resume_for(row, in_pane=pane_id is not None),
    }


def resume_for(row: dict[str, Any], *, in_pane: bool = False) -> dict[str, Any] | None:
    adapter = _adapters().get(row["agent"])
    if not (adapter and row.get("agentSessionId") and row.get("cwd")):
        return None
    argv = adapter.resume_argv(row)
    if not argv:
        return None
    command = f"cd {shlex.quote(row['cwd'])} && {shlex.join(argv)}"
    warning = None
    # A pane is a running agent even before the next sweep sees its process.
    alive = row.get("liveness") == "alive"
    driven = bool(row.get("drives"))
    if alive or in_pane:
        warning = (
            "hage drives this session: the new process would be a second writer "
            "on one conversation, unguarded"
            if alive and driven
            else "a process is live on this conversation: the new one would be a "
            "second writer, unguarded"
        )
    env = adapter.terminal_env(row["sessionId"], _paths().home)
    return {"command": command, "warning": warning, "live": alive or in_pane, "env": env}


class HerdrCli:
    def __init__(
        self,
        run: Run = run_herdr,
        raise_window: Callable[[], Awaitable[bool]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.run = run
        self.raise_window = raise_window or raise_herdr_window
        self.sleep = sleep
        self.clock = clock

    async def _call(self, *args: str) -> Any:
        return await self.run(list(args))

    async def panes(self) -> dict[str, Pane] | None:
        """None means no Herdr to talk to, which is not the same as no panes."""
        try:
            agents = (await self._call("agent", "list")).get("agents", [])
        except HerdrError:
            return None
        bound: dict[str, Pane] = {}
        unbound: dict[str, tuple[str, Pane]] = {}
        for a in agents:
            if not (a.get("pane_id") and a.get("workspace_id")):
                continue
            pane = Pane(a["pane_id"], a["workspace_id"], a.get("cwd"))
            if session := (a.get("agent_session") or {}).get("value"):
                bound[session] = pane
            elif a.get("agent"):
                unbound[a["pane_id"]] = (a["agent"], pane)
        statuses = {a["pane_id"]: a.get("agent_status") or "" for a in agents if a.get("pane_id")}
        return Panes(bound, statuses, unbound)

    async def focus(self, pane_id: str) -> dict[str, Any]:
        await self._call("agent", "focus", pane_id)
        version = await self.server_version()
        return {
            "raised": await self.raise_window(),
            "viewMoves": _release(version) >= FOCUS_MOVES_VIEW,
            "herdrVersion": version,
        }

    async def server_version(self) -> str | None:
        try:
            return (await self._call("status", "--json")).get("server", {}).get("version")
        except HerdrError:
            return None

    async def open(
        self, cwd: str, command: str, label: str, env: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """A new tab that runs `command`, in front: else it opens behind the browser."""
        pane = await self._place(cwd, label, label, focus=True, env=env)
        await self._call("pane", "run", pane, command)
        return {"pane": pane, "raised": await self.raise_window()}

    async def new_pane(
        self, cwd: str, label: str, workspace_label: str, env: dict[str, str] | None = None
    ) -> str:
        """An empty pane for an agent that hage starts; your view stays where it is."""
        return await self._place(cwd, label, workspace_label, focus=False, env=env)

    async def start_agent(
        self, pane_id: str, name: str, kind: str, argv: list[str]
    ) -> dict[str, Any]:
        # Herdr runs the kind's own executable and passes only the arguments after `--`.
        args = (
            "agent",
            "start",
            name,
            "--kind",
            kind,
            "--pane",
            pane_id,
            "--timeout",
            str(int(START_WAIT * 1000)),
            "--",
            *argv[1:],
        )
        for _ in range(int(SHELL_WAIT / SHELL_POLL)):
            try:
                return await self._call(*args)
            except HerdrError as exc:
                if exc.code != "agent_pane_busy":
                    raise
            await self.sleep(SHELL_POLL)
        return await self._call(*args)

    async def prompt(self, pane_id: str, text: str) -> None:
        """Text `agent start` refuses on argv, such as a line break, is typed in here."""
        await self._call("agent", "prompt", pane_id, text)

    async def wait_ready(self, pane_id: str) -> None:
        # A turn that ended while nobody looked at the pane is `done`, never `idle`.
        await self._call(
            "agent",
            "wait",
            pane_id,
            "--until",
            "idle",
            "--until",
            "done",
            "--timeout",
            str(int(READY_WAIT * 1000)),
        )

    async def wait_for_session(self, pane_id: str) -> None:
        """Returns once the pane's agent names its session. Until then a dialog may hold it."""
        deadline = self.clock() + NAME_WAIT
        while True:
            panes = await self.panes()
            if panes is None:
                raise HerdrError("herdr is not running")
            if pane_id in panes.seen and pane_id not in panes.unbound:
                return
            if self.clock() >= deadline:
                raise HerdrError("its agent named no session in its pane")
            await self.sleep(NAME_POLL)

    async def close_pane(self, pane_id: str) -> None:
        await self._call("pane", "close", pane_id)

    async def _place(
        self,
        cwd: str,
        label: str,
        workspace_label: str,
        *,
        focus: bool,
        env: dict[str, str] | None = None,
    ) -> str:
        """A new tab beside the agents already working in `cwd`, else a new workspace. `env`
        is for the pane's shell; a Herdr that has no `--env` opens the pane without it."""
        extra = [arg for k, v in (env or {}).items() for arg in ("--env", f"{k}={v}")]
        if extra:
            try:
                return await self._place_with(cwd, label, workspace_label, focus, extra)
            except HerdrError as exc:
                if "--env" not in str(exc):
                    raise
                log.warning("this Herdr sets no pane environment: %s", exc)
        return await self._place_with(cwd, label, workspace_label, focus, [])

    async def _place_with(
        self, cwd: str, label: str, workspace_label: str, focus: bool, extra: list[str]
    ) -> str:
        near = next(
            (
                p.workspace_id
                for p in (await self.panes() or {}).values()
                if p.cwd and _same_dir(p.cwd, cwd)
            ),
            None,
        )
        focusing = "--focus" if focus else "--no-focus"
        if near:
            made = await self._call(
                "tab",
                "create",
                "--workspace",
                near,
                "--cwd",
                cwd,
                "--label",
                label,
                focusing,
                *extra,
            )
        else:
            made = await self._call(
                "workspace", "create", "--cwd", cwd, "--label", workspace_label, focusing, *extra
            )
        return made["root_pane"]["pane_id"]


def _release(version: str | None) -> tuple[int, ...]:
    """An unreadable version is taken as new: the check only exists to name old ones."""
    try:
        return tuple(int(part) for part in (version or "").split("-")[0].split("."))
    except ValueError:
        return (999,)


def _same_dir(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


async def _output(*argv: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except OSError, TimeoutError:
        return ""
    return out.decode()


# Guarded by `is running`: a bare `tell application` would launch iTerm.
RAISE_ITERM = """
on run argv
  if application "iTerm2" is not running then return "absent"
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if tty of s is (item 1 of argv) then
            select w
            select t
            select s
            activate
            return "raised"
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "absent"
end run
"""


async def raise_herdr_window() -> bool:
    """Bring forward the iTerm window a Herdr client runs in; other terminals are not reachable."""
    for line in (await _output("ps", "-ww", "-axo", "tty=,args=")).splitlines():
        tty, _, args = line.strip().partition(" ")
        words = args.split()
        if tty == "??" or not _is_herdr_client(words):
            continue
        if (await _output("osascript", "-e", RAISE_ITERM, f"/dev/{tty}")).strip() == "raised":
            return True
    return False


def _is_herdr_client(words: list[str]) -> bool:
    if not words or os.path.basename(words[0]) != "herdr":
        return False
    rest = words[1:]
    return not rest or rest[0] in ("--session", "--remote") or rest[:2] == ["session", "attach"]


async def ttys(pids: list[int]) -> dict[int, str]:
    if not pids:
        return {}
    out = await _output("ps", "-o", "pid=,tty=", "-p", ",".join(map(str, pids)))
    found = {}
    for line in out.splitlines():
        pid, _, tty = line.strip().partition(" ")
        if tty.strip() not in ("", "??"):
            found[int(pid)] = tty.strip()
    return found
