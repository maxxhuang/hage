"""The record of the Toad servers `hage web` started, and the end of those no view owns.

A server is recorded with its pid, its start time and the pid of the `hage web` that started it,
and dropped when its process group has ended. The group is signalled only while its leader is the
process this `hage web` started, or its pid and start time still match the record: a pid can be
reused. Once the leader is gone, each member of its group that started at or after it is signalled
by its own pid. The record is under this home, so a `hage web` never reads or ends another home's
servers; a server whose `hage web` still runs is left to it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..jsonfile import read_object, write_atomic

if TYPE_CHECKING:
    from .views import ToadServer

log = logging.getLogger(__name__)

# How long a server's group has to end after its SIGTERM, and again after its SIGKILL.
STOP_WAIT = 3.0
POLL = 0.2
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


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


async def started_at(pids: Iterable[int]) -> dict[int, str]:
    """The start time of each of `pids` that runs (a zombie does not). Read with LC_ALL=C, so the
    text is the same at every read."""
    wanted = sorted(set(pids))
    if not wanted:
        return {}
    out = await _ps("-o", "pid=,stat=,lstart=", "-p", ",".join(map(str, wanted)))
    found: dict[int, str] = {}
    for line in (out or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and not parts[1].startswith("Z"):
            found[int(parts[0])] = " ".join(parts[2:])
    return found


async def _ps(*args: str) -> str | None:
    """The output of `ps`, read with LC_ALL=C; None when it could not run in time."""
    try:
        ps = await asyncio.create_subprocess_exec(
            "ps",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
        out, _ = await asyncio.wait_for(ps.communicate(), 10)
    except OSError, TimeoutError:
        return None
    return out.decode(errors="replace")


async def _processes() -> dict[int, tuple[int, str]] | None:
    """The pgid and start time of each process that runs (a zombie does not); None when the read
    failed."""
    out = await _ps("-A", "-o", "pid=,pgid=,stat=,lstart=")
    if out is None:
        return None
    found: dict[int, tuple[int, str]] = {}
    for line in out.splitlines():
        parts = line.split()
        if (
            len(parts) >= 4
            and parts[0].isdigit()
            and parts[1].isdigit()
            and not parts[2].startswith("Z")
        ):
            found[int(parts[0])] = (int(parts[1]), " ".join(parts[3:]))
    # A cut or empty table would read as an ended group.
    return found if os.getpid() in found else None


def _when(started: str) -> tuple[int, int, int, str] | None:
    """`lstart` text such as `Sun Dec 20 18:35:01 2026` as a value that sorts by time."""
    parts = started.split()
    if len(parts) != 5 or parts[1] not in _MONTHS or not (parts[2] + parts[4]).isdigit():
        return None
    return int(parts[4]), _MONTHS.index(parts[1]), int(parts[2]), parts[3]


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


async def _left(entry: Entry, server: ToadServer | None) -> list[int] | None:
    """What of the server's group still runs: `[entry.pid]`, the whole group, while its leader
    runs; else each member that started at or after the leader. Empty when the group has ended or
    the pid was reused, and once the leader is gone when no start time is on record (no member can
    be told from a later group of the same id); None when the process read failed."""
    if entry.pid <= 1:
        return []
    if server is not None and server.returncode is None:
        return [entry.pid]
    since = _when(entry.started) if entry.started else None
    if since is None:
        return []
    table = await _processes()
    if table is None:
        return None
    if entry.pid in table:
        leader_runs = server is None and table[entry.pid][1] == entry.started
        return [entry.pid] if leader_runs else []
    return [
        pid
        for pid, (pgid, started) in table.items()
        if pgid == entry.pid and (start := _when(started)) is not None and start >= since
    ]


def _send(entry: Entry, left: list[int], sig: int, server: ToadServer | None) -> None:
    if left != [entry.pid]:
        for pid in left:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, sig)
    elif server is not None:
        server.signal(sig)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(entry.pid, sig)


async def _wait(entry: Entry, server: ToadServer | None) -> list[int] | None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STOP_WAIT
    while True:
        left = await _left(entry, server)
        if left == [] or loop.time() >= deadline:
            return left
        await asyncio.sleep(POLL)


async def end(entry: Entry, reason: str, server: ToadServer | None = None) -> bool:
    """Ends the process group of the server `entry` names: TERM, up to STOP_WAIT for the group to
    end, KILL to what is left, and up to STOP_WAIT again. `server`, the process of a server this
    `hage web` started, tells whether the leader runs; else the pid and start time of the record
    must match. Returns whether the group has ended; a failed process read is not an end. With no
    start time on record, only the leader can be ended."""
    left = await _left(entry, server)
    if not left:
        return left == []
    log.info(
        "ending a Toad server: pid %d, session %s, reason %s, command %s",
        entry.pid,
        entry.session or "none",
        reason,
        entry.command,
    )
    _send(entry, left, signal.SIGTERM, server)
    left = await _wait(entry, server)
    if not left:
        return left == []
    log.info("a Toad server's group ignored its TERM, KILL: pid %d, left %s", entry.pid, left)
    _send(entry, left, signal.SIGKILL, server)
    return await _wait(entry, server) == []
