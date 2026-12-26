"""The ask-lifecycle harness: real agents on every surface they can ask on.

The scenarios and what each one expects are in `docs/testing/ask-lifecycle-scenarios.md`;
how to run them is in `tests/REAL_AGENTS.md`. This module holds what the tests share: a
test daemon in its own short `HAGE_HOME`, a tmux driver for an agent's own terminal, the
record each test fills for the results file, and `DRIVERS`, the surfaces this suite can
drive per agent.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest import mock

import ask_lifecycle_home as lifecycle_home
import pytest
from conftest import call

from hage.daemon import Daemon
from hage.paths import Paths, default_home
from hage.store import Store

# The detection bound of the scenarios file: hage follows the agent's own record within T.
T = 5.0
ASK_LIMIT = 120.0
SCREEN_LIMIT = 90.0
SHUTDOWN_LIMIT = 10.0
# A model that refuses to run is not a hage result: the test is NOT RUN, naming the line.
QUOTA = re.compile(
    r"^.*(usage limit|rate limit|quota|credit balance).*$", re.IGNORECASE | re.MULTILINE
)
# An agent whose sign-in is absent or expired: the test is NOT RUN, naming the line and the fix.
SIGN_IN_REFUSED = re.compile(
    r"^.*(Please run /login|Invalid API key|Not logged in|authentication_error"
    r"|Failed to authenticate|OAuth token has expired).*$",
    re.IGNORECASE | re.MULTILINE,
)
SIGN_IN_HINT = "Run `just ask-lifecycle-home` for the sign-in steps."


def sign_in_refused(screen: str) -> str | None:
    found = SIGN_IN_REFUSED.search(screen)
    return found.group(0).strip() if found else None


def skip_on_refusal(reply: str) -> None:
    found = QUOTA.search(reply)
    if found:
        pytest.skip(f"the agent's model refused: {found.group(0).strip()}")
    refused = sign_in_refused(reply)
    if refused:
        pytest.skip(f"the agent's sign-in is absent or expired: {refused}. {SIGN_IN_HINT}")


# (agent, surface) → the driver that runs it. An adapter that declares a surface with no
# entry here fails `test_ask_surfaces.py` in the default run.
DRIVERS: dict[tuple[str, str], str] = {
    ("claude", "H"): "claude TUI in tmux, hook entries in a --settings file",
    ("claude", "A"): "claude-agent-acp through the test daemon",
    ("omp", "A"): "omp acp through the test daemon",
    ("omp", "O"): "omp TUI in tmux, --no-extensions -e <this home's extension>",
    ("omp", "N"): "omp TUI in tmux, --approval-mode yolo",
    ("pi", "A"): "pi-acp through the test daemon, hage's gate extension",
    ("pi", "N"): "pi TUI in tmux",
    ("agy", "P"): "agy -p, this home's group in agy's hooks.json",
    ("agy", "O"): "agy TUI in tmux under a gating policy (its dialog); ask_question is manual",
    ("agy", "N"): "agy -p, the tool not on hage's agy list",
    (
        "cursor",
        "A",
    ): "cursor-agent acp through the test home (gate: allow once), in test_real_agents.py",
    (
        "cursor",
        "N",
    ): "cursor-agent TUI in tmux, hage's cursor hook (never asks, #788); no automated row yet",
    ("codex", "P"): "codex --no-daemon in tmux, scratch CODEX_HOME with this home's tables in its"
    " config.toml; no automated row yet (manual walk, REAL_AGENTS.md)",
    ("codex", "N"): "codex --no-daemon in tmux, no hage hook or approvals_reviewer auto_review;"
    " no automated row yet",
    ("codex", "G"): "codex app-server through the test daemon, mode default; rows S36, S37, S39"
    " are in test_codex_session.py (fake) and test_real_agents.py (real)",
    (
        "opencode",
        "A",
    ): "opencode acp through the test home (gate: allow once), in test_real_agents.py",
    ("opencode", "H"): "opencode acp through the test daemon with hage's plugin in a scratch"
    " config folder; the row is the done check opencode_plugin.sh, no automated row",
    ("opencode", "N"): "opencode TUI in tmux, no hage plugin; no automated row",
}


# -- processes ------------------------------------------------------------------


def process_table() -> dict[int, tuple[int, str]]:
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    table = {}
    for line in out.splitlines():
        pid, ppid, command = (line.split(None, 2) + [""])[:3]
        table[int(pid)] = (int(ppid), command)
    return table


def descendants(root: int, table: dict[int, tuple[int, str]] | None = None) -> dict[int, str]:
    table = table if table is not None else process_table()
    found: dict[int, str] = {}
    frontier = [root]
    while frontier:
        parent = frontier.pop()
        for pid, (ppid, command) in table.items():
            if ppid == parent and pid not in found:
                found[pid] = command
                frontier.append(pid)
    return found


def processes_running(needle: str) -> list[int]:
    """Exact pids whose command line names `needle` (a path unique to this test home)."""
    return [pid for pid, (_, command) in process_table().items() if needle in command]


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def kill_exact(pids: dict[int, str], sig: int = signal.SIGKILL) -> None:
    """Only a pid whose command line is still the one recorded: a reused pid is not ours."""
    table = process_table()
    for pid, command in pids.items():
        if pid in table and table[pid][1] == command:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sig)


# -- tmux -------------------------------------------------------------------------


class Tmux:
    """One private tmux server per test, so `kill-server` can only stop this test's panes.

    Attach to watch a run: `tmux -L <socket> attach`.
    """

    def __init__(self, name: str) -> None:
        self.socket = f"hgat-{name}-{os.getpid()}"
        self.server_pid: int | None = None
        self.tree: dict[int, str] = {}

    def _tmux(self, *args: str, check: bool = True) -> str:
        return subprocess.run(
            ["tmux", "-L", self.socket, *args], capture_output=True, text=True, check=check
        ).stdout

    def start(self, cwd: Path, argv: list[str], env: dict[str, str] | None = None) -> None:
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in (env or {}).items())
        command = f"cd {shlex.quote(str(cwd))} && exec env {exports} {shlex.join(argv)}"
        self._tmux("new-session", "-d", "-s", "main", "-x", "200", "-y", "50", "zsh", "-c", command)
        self.server_pid = int(self._tmux("display", "-p", "#{pid}").strip())
        self.track()

    def track(self) -> None:
        """Record the server's tree now, so a killed agent's children are still known."""
        if self.server_pid is None:
            return
        table = process_table()
        if self.server_pid in table:
            self.tree[self.server_pid] = table[self.server_pid][1]
        self.tree.update(descendants(self.server_pid, table))

    @property
    def pane_pid(self) -> int:
        return int(self._tmux("display", "-p", "-t", "main", "#{pane_pid}").strip())

    def keys(self, *keys: str) -> None:
        self._tmux("send-keys", "-t", "main", *keys)

    def type(self, text: str) -> None:
        self._tmux("send-keys", "-t", "main", "-l", text)

    def screen(self) -> str:
        return self._tmux("capture-pane", "-p", "-t", "main", check=False)

    async def wait_for(
        self, pattern: str, limit: float = SCREEN_LIMIT, what: str = ""
    ) -> re.Match[str]:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            found = re.search(pattern, self.screen(), re.MULTILINE)
            if found:
                return found
            await asyncio.sleep(0.2)
        skip_on_refusal(self.screen())
        pytest.fail(
            f"{what or pattern!r} not on screen within {limit:g} s:\n{self.screen()}", pytrace=False
        )

    async def reply(self) -> str:
        """The pane's text, for `Rig.the_ask`."""
        return self.screen()

    def stop(self) -> None:
        self.track()
        self._tmux("kill-server", check=False)
        kill_exact(self.tree)


# -- the test daemon --------------------------------------------------------------


@dataclass
class Rig:
    """One test's daemon home, work folder and processes."""

    paths: Paths
    workdir: Path
    tmux: list[Tmux] = field(default_factory=list)
    daemon: Daemon | None = None
    # Added to agy's argv by `AgyRun`.
    agy_flags: list[str] = field(default_factory=list)

    def tmux_for(self, name: str) -> Tmux:
        t = Tmux(name)
        self.tmux.append(t)
        return t

    async def rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        return await call(self.paths, method, params)

    async def pending(self) -> list[dict[str, Any]]:
        return (await self.rpc("ask.pending"))["asks"]

    async def the_ask(
        self,
        limit: float | None = None,
        after: set[str] = frozenset(),
        reply: Callable[[], Awaitable[str]] | None = None,
        turn: asyncio.Task | None = None,
        ended: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """The first ask not in `after`. The wait also ends when `turn` is done or `ended()` is
        true, and the reply then decides the skip or the failure."""
        limit = ASK_LIMIT if limit is None else limit
        deadline = time.monotonic() + limit
        while True:
            # Read the end first: an ask that lands before the end is in the pending query after it.
            over = (turn is not None and turn.done()) or (ended is not None and ended())
            fresh = [a for a in await self.pending() if a["askId"] not in after]
            if fresh:
                return await self.rpc("ask.show", {"askId": fresh[0]["askId"]})
            if over or time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.2)
        failed_turn = turn is not None and turn.done() and not turn.cancelled() and turn.exception()
        shown = ""
        if reply:
            text = await reply()
            skip_on_refusal(text)
            shown = f"\nreply:\n{text}"
        if failed_turn:
            when = "its turn ended with an error"
        elif over:
            when = "the turn or run ended with no ask"
        else:
            when = f"within {limit:g} s"
        pytest.fail(f"no ask reached the test daemon: {when}{shown}", pytrace=False)

    async def show(self, ask_id: str) -> dict[str, Any]:
        return await self.rpc("ask.show", {"askId": ask_id})

    async def until_closed(self, ask_id: str, limit: float = T) -> tuple[dict[str, Any], float]:
        """The ask once it leaves `pending`, and how long that took from now."""
        start = time.monotonic()
        while time.monotonic() - start < limit:
            ask = await self.show(ask_id)
            if ask["state"] != "pending":
                return ask, time.monotonic() - start
            await asyncio.sleep(0.05)
        return await self.show(ask_id), float("inf")

    async def attention(self, session_id: str) -> str:
        rows = (await self.rpc("session.list", {"tempCwd": "show"}))["sessions"]
        return next((r["attention"] for r in rows if r["sessionId"] == session_id), "absent")

    async def row(self, session_id: str) -> dict[str, Any] | None:
        rows = (await self.rpc("session.list", {"tempCwd": "show"}))["sessions"]
        return next((r for r in rows if r["sessionId"] == session_id), None)


@contextlib.contextmanager
def daemon_log(paths: Paths) -> Iterator[None]:
    """The in-process test daemon writes its home's `daemon.log`, as `hage daemon` does."""
    handler = logging.FileHandler(paths.log)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger = logging.getLogger("hage")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        handler.close()


@contextlib.asynccontextmanager
async def daemon(rig: Rig, adapters: dict[str, Any], scan: Any = None) -> AsyncIterator[Daemon]:
    """One daemon lifetime over the rig's store; leaving the block stops it."""
    AGENTS_RUN.update(adapters)
    d = Daemon(rig.paths, Store.open(rig.paths.db), adapters, scan=scan)
    task = asyncio.create_task(d.serve())
    for _ in range(500):
        if rig.paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    rig.daemon = d
    try:
        yield d
    finally:
        rig.daemon = None
        try:
            async with asyncio.timeout(SHUTDOWN_LIMIT):
                await d.shutdown()
                d.store.close()
                task.cancel()
                await asyncio.wait({task})
        except TimeoutError:
            pytest.fail(f"the test daemon did not stop within {SHUTDOWN_LIMIT} s")


# -- the record ---------------------------------------------------------------------


# Filled by each test and written by `conftest.py` to the results file.
RESULTS: list[dict[str, Any]] = []


def ask_fields(ask: dict[str, Any]) -> dict[str, Any]:
    keep = ("state", "chosenKind", "answeredBy", "endedBy", "result", "note")
    return {k: ask.get(k) for k in keep}


def results_path() -> Path:
    chosen = os.environ.get("HAGE_ASK_RESULTS")
    if chosen:
        return Path(chosen)
    stamp = time.strftime("%Y-%m-%d-%H%M")
    return Path(__file__).resolve().parents[2] / "docs" / "testing" / "results" / f"run-{stamp}.md"


def write_results(
    path: Path, rows: list[dict[str, Any]], versions: dict[str, str], isolation: str = ""
) -> None:
    lines = [
        "# Ask-lifecycle run",
        "",
        f"Date: {time.strftime('%Y-%m-%d %H:%M')}. Agents: "
        + ", ".join(f"{k} {v}" for k, v in sorted(versions.items()))
        + ".",
        "Written by `pytest -m ask_lifecycle` (`tests/ask_lifecycle.py`). T = 5 s.",
    ]
    if isolation:
        lines.append(isolation + ".")
    lines += [
        "",
        "| Test | Verdict | Delay | Ask | Notes |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        delay = r.get("delay")
        delay_text = (
            "" if delay is None else ("never" if delay == float("inf") else f"{delay:.2f} s")
        )
        ask = r.get("ask") or {}
        ask_text = " / ".join(
            str(ask.get(k))
            for k in ("state", "endedBy", "result", "chosenKind")
            if ask.get(k) is not None
        )
        notes = "; ".join(r.get("notes") or [])
        reason = r.get("reason") or ""
        if reason:
            notes = f"{notes}; {reason}" if notes else reason
        if r.get("kept"):
            notes = f"{notes}; kept: {r['kept']}" if notes else f"kept: {r['kept']}"
        lines.append(
            f"| `{r['id']}` | {r['verdict']} | {delay_text} | {ask_text} |"
            f" {notes.replace('|', '/')} |"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def agent_versions() -> dict[str, str]:
    found = {}
    for name, argv in {
        "claude": ["claude", "--version"],
        "omp": ["omp", "--version"],
        "pi": ["pi", "--version"],
        "agy": ["agy", "--version"],
    }.items():
        if shutil.which(argv[0]):
            with contextlib.suppress(Exception):
                out = subprocess.run(argv, capture_output=True, text=True, timeout=20)
                found[name] = (out.stdout or out.stderr).strip().splitlines()[0]
    return found


# -- the live daemon --------------------------------------------------------------


# The work folders this run made. The live daemon adopts the test sessions of the agents that are
# not isolated as foreign rows (they write to the real ~/.claude, ~/.omp, ~/.pi); those rows are
# forgotten.
WORKDIRS: list[Path] = []
# The agents this run started, from `daemon()`.
AGENTS_RUN: set[str] = set()
# The live daemon never adopts these agents' test sessions: their test homes are scratch folders.
ISOLATED_AGENTS = frozenset({"codex", "opencode"})
# The agents this run started under the ask-lifecycle home (`agent_home`).
ISOLATED_RUN: set[str] = set()
# Why an agent ran on the real home, for an agent that has no sign-in in the home.
NOT_ISOLATED: dict[str, str] = {}
AGENT_IN_NAME = re.compile(r"(?:^|_)(" + "|".join(lifecycle_home.AGENTS) + r")(?=_|$)")


def isolated_agents() -> frozenset[str]:
    return ISOLATED_AGENTS | frozenset(ISOLATED_RUN)


def agent_of(item: Any) -> str | None:
    """The agent a lifecycle test runs: its `name` parameter, else the agent named in its name."""
    params = getattr(getattr(item, "callspec", None), "params", {})
    if params.get("name") in lifecycle_home.AGENTS:
        return params["name"]
    found = AGENT_IN_NAME.search(item.name)
    return found.group(1) if found else None


@contextlib.contextmanager
def agent_home(agent: str | None) -> Iterator[bool]:
    """Run the block with `agent` under the ask-lifecycle home when its sign-in is marked there.
    Otherwise the block runs on the real home, and the reason is kept for the results file."""
    if agent not in lifecycle_home.AGENTS:
        yield False
        return
    home = lifecycle_home.home_root()
    if not lifecycle_home.signed_in(agent, home):
        NOT_ISOLATED[agent] = lifecycle_home.not_isolated_reason(agent, home)
        yield False
        return
    env, unset = lifecycle_home.agent_env(agent, home)
    with mock.patch.dict(os.environ):
        for name in unset:
            os.environ.pop(name, None)
        os.environ.update(env)
        ISOLATED_RUN.add(agent)
        yield True


def isolation_summary() -> str:
    """One line for the terminal and the results file: which agents ran isolated, which did not."""
    parts = []
    if ISOLATED_RUN:
        parts.append(f"isolated in {lifecycle_home.home_root()}: {', '.join(sorted(ISOLATED_RUN))}")
    for agent in sorted(NOT_ISOLATED):
        if agent not in ISOLATED_RUN:
            parts.append(
                f"not isolated: {agent} ({NOT_ISOLATED[agent]}; run just ask-lifecycle-home)"
            )
    return "ask-lifecycle home: " + "; ".join(parts) if parts else ""


async def forget_test_rows(client: Any, roots: list[Path]) -> list[str]:
    rows = (await client.call("session.list", {"tempCwd": "show"}))["sessions"]
    prefixes = [str(root) for root in roots]
    forgotten = []
    for r in rows:
        cwd = r.get("cwd") or ""
        if r.get("agent") not in isolated_agents() and any(cwd.startswith(p) for p in prefixes):
            await client.call("session.forget", {"sessionId": r["sessionId"]})
            forgotten.append(r["sessionId"])
    return forgotten


async def forget_in_live_daemon() -> list[str]:
    """`session.forget` is undone by `session.unforget`; nothing else is touched."""
    live = Paths(default_home())
    if not live.socket.exists() or not WORKDIRS or not AGENTS_RUN - isolated_agents():
        return []
    from hage.cli import Client

    try:
        client = await Client.connect(live)
    except OSError:
        return []
    try:
        return await forget_test_rows(client, WORKDIRS)
    finally:
        await client.close()


def new_workdir(name: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix=f"hgat-{name}-", dir="/tmp")).resolve()
    WORKDIRS.append(root)
    return root


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2))
