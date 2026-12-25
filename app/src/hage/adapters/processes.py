"""The identity of a process and how to end one: PID and start time, never a name.

A PID alone can be reused, so a process is signalled only while its PID, the start time `ps` gives
it and its command all still match.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import subprocess
import tempfile
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)

GRACE = 2.0
POLL = 0.1
PS_TIMEOUT = 20


class ProcessKey(NamedTuple):
    """A process's identity: its PID and the start time `ps` gives it (`LC_ALL=C`)."""

    pid: int
    started: str


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    started: str
    argv: tuple[str, ...]

    @property
    def key(self) -> ProcessKey:
        return ProcessKey(self.pid, self.started)


def process_table() -> list[Proc] | None:
    """The live processes. None when `ps` does not run, times out or exits non-zero: a `ps` cut
    short prints some rows and then fails (#1008). A zombie has ended, and nothing can end it
    again."""
    try:
        ps = subprocess.run(
            ["ps", "-ax", "-ww", "-o", "pid=,ppid=,stat=,lstart=,command="],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired, OSError:
        return None
    if ps.returncode != 0:
        return None
    procs = []
    for line in ps.stdout.splitlines():
        words = line.split()
        if len(words) >= 9 and not words[2].startswith("Z"):
            procs.append(Proc(int(words[0]), int(words[1]), " ".join(words[3:8]), tuple(words[8:])))
    return procs


def descendants_of(procs: Iterable[Proc], root: int) -> list[Proc]:
    """The processes under `root`, parents before children."""
    children: dict[int, list[Proc]] = {}
    for proc in procs:
        children.setdefault(proc.ppid, []).append(proc)
    found: list[Proc] = []
    queue = deque([root])
    while queue:
        for child in children.get(queue.popleft(), []):
            found.append(child)
            queue.append(child.pid)
    return found


def still_running(procs: Sequence[Proc], table_now: Sequence[Proc]) -> list[Proc]:
    now = {proc.key: proc for proc in table_now}
    return [
        proc for proc in procs if (seen := now.get(proc.key)) is not None and seen.argv == proc.argv
    ]


async def end_processes(
    procs: Sequence[Proc], why: str, still_free: Callable[[], Awaitable[bool]] | None = None
) -> None:
    """SIGTERM, then SIGKILL after `GRACE`, each process still under its PID and start time.
    `procs` lists parents before children; children are signalled first. `still_free` is asked
    before each signal: when it says no, nothing more is signalled. Nothing is signalled without a
    process table."""
    targets = list(reversed(procs))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        now = await asyncio.to_thread(process_table)
        if now is None:
            log.warning(
                "ps gave no process process_table: %d process(es) left: %s", len(targets), why
            )
            return
        living = still_running(targets, now)
        if not living:
            return
        if still_free is not None and not await still_free():
            log.info("kept %d process(es): %s", len(living), why)
            return
        for proc in living:
            log.info("ending pid %d (%s): %s", proc.pid, " ".join(proc.argv), why)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(proc.pid, sig)
        for _ in range(round(GRACE / POLL)):
            await asyncio.sleep(POLL)
            now = await asyncio.to_thread(process_table)
            if now is not None and not still_running(living, now):
                return


def read_record(path: Path) -> dict[str, object]:
    try:
        stored = json.loads(path.read_text())
    except OSError, ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def write_record(path: Path, data: object) -> None:
    """Replaces `path` in one step: a reader sees the old file or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
