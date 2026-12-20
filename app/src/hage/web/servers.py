"""The record of the Toad servers `hage web` started, and the end of those no view owns.

A server is recorded with its pid, its start time and the pid of the `hage web` that started it,
and dropped when its process group has ended. The group is signalled only while its leader is the
process this `hage web` started, or its pid and start time still match the record: a pid can be
reused. Once the leader is gone, each Toad process left in its group is signalled by its own pid.
The record is under this home, so a `hage web` never reads or ends another home's servers; a
server whose `hage web` still runs is left to it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from ..jsonfile import read_object, write_atomic

if TYPE_CHECKING:
    from .views import ToadServer

log = logging.getLogger(__name__)

# How long a server's group has to end after its SIGTERM, and again after its SIGKILL.
STOP_WAIT = 3.0
POLL = 0.2


@dataclass(frozen=True)
class Entry:
    pid: int
    # `ps -o lstart=` of the pid, read with LC_ALL=C; None when it could not be read.
    started: str | None
    session: str
    command: str
    # The pid of the `hage web` that started the server.
    web: int


def read_records(path: Path) -> dict[int, Entry]:
    out: dict[int, Entry] = {}
    for item in read_object(path).get("servers", []):
        if not isinstance(item, dict):
            continue
        pid, started, web = item.get("pid"), item.get("started"), item.get("web")
        session, command = item.get("session"), item.get("command")
        if (
            isinstance(pid, int)
            and isinstance(web, int)
            and isinstance(session, str)
            and isinstance(command, str)
            and (started is None or isinstance(started, str))
        ):
            out[pid] = Entry(pid, started, session, command, web)
    return out


def write_records(path: Path, entries: Iterable[Entry]) -> None:
    write_atomic(path, {"servers": [asdict(e) for e in entries]})


class Process(NamedTuple):
    pgid: int
    # `ps -o lstart=`, read with LC_ALL=C, so the text is the same at every read.
    started: str
    command: str


async def started_at(pids: Iterable[int]) -> dict[int, str]:
    """The start time of each of `pids` that runs (a zombie does not)."""
    wanted = sorted(set(pids))
    if not wanted:
        return {}
    found = await _processes("-p", ",".join(map(str, wanted)))
    return {pid: process.started for pid, process in (found or {}).items()}


async def _processes(*select: str) -> dict[int, Process] | None:
    """Each process `select` names that runs (a zombie does not); None when `ps` could not run in
    time."""
    try:
        ps = await asyncio.create_subprocess_exec(
            "ps",
            "-ww",
            *select,
            "-o",
            "pid=,pgid=,stat=,lstart=,command=",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
        out, _ = await asyncio.wait_for(ps.communicate(), 10)
    except OSError, TimeoutError:
        return None
    found: dict[int, Process] = {}
    for line in out.decode(errors="replace").splitlines():
        # lstart is five words: `Sun Dec 20 18:35:01 2026`.
        parts = line.split(None, 8)
        if (
            len(parts) >= 8
            and parts[0].isdigit()
            and parts[1].isdigit()
            and not parts[2].startswith("Z")
        ):
            command = parts[8] if len(parts) > 8 else ""
            found[int(parts[0])] = Process(int(parts[1]), " ".join(parts[3:8]), command)
    return found


def _toad(command: str) -> bool:
    """A Toad server, its app before and after it renames itself `toad`, the shell textual-serve
    starts the app with, or hage's acp-proxy."""
    return any(os.path.basename(word) == "toad" or word == "acp-proxy" for word in command.split())


def toad_children(table: str, parent: int) -> dict[int, str]:
    """The Toad servers `parent` started: a session leader of `parent` whose command is
    `toad acp ... --serve`. `table` is `ps -A -o pid=,ppid=,pgid=,rss=,command=`."""
    out: dict[int, str] = {}
    for line in table.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(p.isdigit() for p in parts[:3]):
            pid, ppid, pgid = map(int, parts[:3])
            command = parts[4]
            if (
                ppid == parent
                and pid == pgid
                and command.startswith("toad acp")
                and "--serve" in command
            ):
                out[pid] = command
    return out


def web_alive(pid: int) -> bool:
    """Whether a `hage web` pid runs. A reused pid reads as alive, which keeps its servers."""
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Left(Enum):
    # The leader runs: its whole group is signalled.
    LEADER = auto()
    # Nothing of the group runs, or the pid was reused.
    ENDED = auto()
    # The process read failed or was cut.
    UNKNOWN = auto()


@dataclass(frozen=True)
class Members:
    """The Toad processes left in the group of a leader that is gone, each signalled by pid."""

    pids: tuple[int, ...]


async def _left(entry: Entry, server: ToadServer | None) -> Left | Members:
    if entry.pid <= 1:
        return Left.ENDED
    if server is not None and server.returncode is None:
        return Left.LEADER
    table = await _processes("-A")
    if table is None or os.getpid() not in table:
        return Left.UNKNOWN
    if (leader := table.get(entry.pid)) is not None:
        runs = server is None and entry.started is not None and leader.started == entry.started
        return Left.LEADER if runs else Left.ENDED
    pids = tuple(p for p, row in table.items() if row.pgid == entry.pid and _toad(row.command))
    return Members(pids) if pids else Left.ENDED


def _send(entry: Entry, left: Left | Members, sig: int, server: ToadServer | None) -> None:
    if isinstance(left, Members):
        for pid in left.pids:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, sig)
    elif server is not None:
        server.signal(sig)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(entry.pid, sig)


async def _wait(entry: Entry, server: ToadServer | None) -> Left | Members:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STOP_WAIT
    while True:
        left = await _left(entry, server)
        if left is Left.ENDED or loop.time() >= deadline:
            return left
        await asyncio.sleep(POLL)


async def end(entry: Entry, reason: str, server: ToadServer | None = None) -> bool:
    """Ends the process group of the server `entry` names: TERM, up to STOP_WAIT for the group to
    end, KILL to what is left, and up to STOP_WAIT again. `server`, the process of a server this
    `hage web` started, tells whether the leader runs; else the pid and start time of the record
    must match. Returns whether the group has ended; a failed process read is not an end."""
    left = await _left(entry, server)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if left is Left.ENDED or left is Left.UNKNOWN:
            break
        log.info(
            "%s to a Toad server: pid %d, session %s, reason %s, %s, command %s",
            sig.name,
            entry.pid,
            entry.session or "none",
            reason,
            left,
            entry.command,
        )
        _send(entry, left, sig, server)
        left = await _wait(entry, server)
    return left is Left.ENDED
