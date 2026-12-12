"""The record of the Toad servers `hage web` started, and the end of those no view owns.

A server is recorded with its pid, its start time and the pid of the `hage web` that started it,
and dropped when it ends. A server is signalled only while its pid and start time still match the
record: a pid can be reused. The record is under this home, so a `hage web` never reads or ends
another home's servers; a server whose `hage web` still runs is left to it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from ..jsonfile import read_object, write_atomic

log = logging.getLogger(__name__)

# How long a server has to stop after its SIGTERM before it gets a SIGKILL.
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


async def started_at(pids: Iterable[int]) -> dict[int, str]:
    """The start time of each of `pids` that runs (a zombie does not). Read with LC_ALL=C, so the
    text is the same at every read."""
    wanted = sorted(set(pids))
    if not wanted:
        return {}
    try:
        ps = await asyncio.create_subprocess_exec(
            "ps",
            "-o",
            "pid=,stat=,lstart=",
            "-p",
            ",".join(map(str, wanted)),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
        out, _ = await asyncio.wait_for(ps.communicate(), 10)
    except OSError, TimeoutError:
        return {}
    found: dict[int, str] = {}
    for line in out.decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and not parts[1].startswith("Z"):
            found[int(parts[0])] = " ".join(parts[2:])
    return found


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


async def still(entry: Entry) -> bool:
    """Whether the pid runs with the start time the record holds."""
    if entry.pid <= 1 or entry.started is None:
        return False
    return (await started_at([entry.pid])).get(entry.pid) == entry.started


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


def _signal_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


async def end(entry: Entry, reason: str) -> bool:
    """Ends the server `entry` names: TERM to its group, then KILL after STOP_WAIT. The identity is
    checked before each signal. Returns False only when the server still runs after the KILL."""
    if not await still(entry):
        return True
    log.info(
        "ending a Toad server: pid %d, session %s, reason %s, command %s",
        entry.pid,
        entry.session or "none",
        reason,
        entry.command,
    )
    _signal_group(entry.pid, signal.SIGTERM)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STOP_WAIT
    while loop.time() < deadline:
        await asyncio.sleep(POLL)
        if not await still(entry):
            return True
    if not await still(entry):
        return True
    log.info("a Toad server ignored its TERM, KILL: pid %d", entry.pid)
    _signal_group(entry.pid, signal.SIGKILL)
    await asyncio.sleep(POLL)
    return not await still(entry)
