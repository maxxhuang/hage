"""The Conversation tab's views: one Toad app as a browser sees it, the `toad --serve` that runs
it, and the processes that start them. `conversation.py` runs them; `retention.py` and `spare.py`
decide which of them end."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..open_trace import OpenTrace
from ..paths import Paths
from ..toad import PATCH as TOAD_PATCH
from ..toad import xdg

# The last ratios of a hidden view's repaint probes: their median decides a latency recycle.
PROBE_WINDOW = 3


class NoToad(Exception):
    pass


def toad_env(paths: Paths, session_id: str, trace: OpenTrace | None = None) -> dict[str, str]:
    """A web view keeps the session's unsent prompt in a file (HAGE_TOAD_DRAFT), so it outlives
    an eviction; a terminal Toad keeps none. With the open trace on, its apps and proxies mark
    their steps."""
    python_path = os.pathsep.join(filter(None, [str(TOAD_PATCH), os.environ.get("PYTHONPATH")]))
    env = xdg(paths, session_id)
    draft = Path(env["XDG_DATA_HOME"]) / "hage-draft.txt"
    return {
        **os.environ,
        "PYTHONPATH": python_path,
        **env,
        "HAGE_TOAD_DRAFT": str(draft),
        "HAGE_TOAD_MARK_SETTINGS": str(paths.web_settings),
        **(trace.env(session_id) if trace else {}),
    }


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass(eq=False)
class Served:
    """One `toad --serve` for a session. Its views are the Toad apps it runs, one per view."""

    session_id: str
    port: int
    process: Any
    full_history: bool = False
    # Epoch seconds, for the open trace.
    spawned_at: float = 0.0
    listened_at: float = 0.0
    views: set[View] = field(default_factory=set)
    idle: asyncio.TimerHandle | None = None
    stopping: asyncio.Task[None] | None = field(default=None, repr=False)
    # The spare: where its session is written when a cold open binds it (#745).
    bind: Path | None = None
    from_spare: bool = False


@dataclass
class Probe:
    """A hidden view's repaint probes (#747, #779). `ratios` is latency over the others' median,
    per round. `latency` and `base` (ms) are from the last round that gave a ratio. `sent` is the
    probe's clock time, `sample` its latency (ms) in this round."""

    ratios: deque[float] = field(default_factory=lambda: deque(maxlen=PROBE_WINDOW))
    sent: float | None = None
    sample: float | None = None
    latency: float | None = None
    base: float | None = None

    def reset(self) -> None:
        self.ratios.clear()
        self.sent = None
        self.sample = None
        self.latency = None
        self.base = None


@dataclass
class Round:
    """A probe round: its views were probed at clock time `sent`."""

    sent: float
    views: list[View]


@dataclass(eq=False)
class View:
    """One Toad app as a browser sees it: attached to the browser's socket, or parked with no
    browser. `upstream` is hage web's socket to the app's textual-serve; it stays open while the
    view is parked, so the app keeps running."""

    key: str
    served: Served
    # Clock time of its creation, and of its last attach, detach or report on show.
    created: float = 0.0
    used: float = 0.0
    # A tab has reported it, or a socket has attached to it.
    seen: bool = False
    browser: Any = None
    upstream: Any = None
    pump: asyncio.Task[None] | None = field(default=None, repr=False)
    # The `open_url` that says Toad takes input, replayed to a browser that takes the view later.
    ready: str | None = None
    # An app started with the view: a later attach is a reattach.
    started: bool = False
    # The pid of the view's Toad app, as the patch says it at start (#747).
    app_pid: int | None = None
    # The app's memory in KiB at its first measure after its first paint.
    rss_base: int | None = None
    # The size the browser last gave the view, and the repaint probes of a hidden view (#747).
    size: tuple[int, int] = (80, 24)
    probe: Probe = field(default_factory=lambda: Probe())
    # Started by a refill, and no browser has taken it yet (#744).
    refilled: bool = False
    # The spare: no session yet, not counted toward the kept views (#745).
    spare: bool = False
    # Clock time its socket last detached: None while a socket is attached.
    detached: float | None = None

    def rank(self) -> tuple[int, float]:
        """Eviction order: the spare, then a refilled view nobody opened, then the views a person
        used."""
        if self.spare:
            return (-1, self.used)
        return (0 if self.refilled else 1, self.used)


Launch = Callable[[list[str], str, dict[str, str], Path], Awaitable[Any]]


class ToadServer:
    """The `toad --serve` process and its own process group: textual-serve's Toads and
    their proxies stop with it."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process

    @property
    def returncode(self) -> int | None:
        return self.process.returncode

    @property
    def pid(self) -> int:
        return self.process.pid

    async def wait(self) -> int:
        return await self.process.wait()

    def signal(self, sig: int) -> None:
        # The group `launch` made for this process, so its id is the process's own pid.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, sig)


async def launch(argv: list[str], cwd: str, env: dict[str, str], log_path: Path) -> ToadServer:
    with log_path.open("ab") as log_file:
        return ToadServer(
            await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                start_new_session=True,
            )
        )


@dataclass(frozen=True)
class Report:
    """What one browser tab said last: the view on show (a view key) and the views it keeps."""

    shown: str | None
    views: frozenset[str]
    at: float
