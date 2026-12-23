"""The identity of a process and how to end one: PID and start time, never a name.

An agent that starts child processes records them while its own process lives and ends what is
left after it exits (concern 43). A PID alone can be reused, so every process is known by its PID
and the start time `ps` gives it, and it is signalled only while both, and its command, still
match.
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


class Key(NamedTuple):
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
    def key(self) -> Key:
        return Key(self.pid, self.started)


def table() -> list[Proc]:
    """The live processes. An empty list means `ps` failed, not that nothing runs. A zombie
    has ended, and nothing can end it again."""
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
        return []
    if ps.returncode != 0:
        return []
    procs = []
    for line in ps.stdout.splitlines():
        words = line.split()
        if len(words) >= 9 and not words[2].startswith("Z"):
            procs.append(Proc(int(words[0]), int(words[1]), " ".join(words[3:8]), tuple(words[8:])))
    return procs


def descendants(procs: Iterable[Proc], root: int) -> list[Proc]:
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


def alive(procs: Sequence[Proc], table_now: Sequence[Proc]) -> list[Proc]:
    """The `procs` that `table_now` still holds under the same PID, start time and command."""
    now = {proc.key: proc for proc in table_now}
    return [
        proc for proc in procs if (seen := now.get(proc.key)) is not None and seen.argv == proc.argv
    ]


async def end(
    procs: Sequence[Proc], why: str, still_free: Callable[[], Awaitable[bool]] | None = None
) -> None:
    """SIGTERM, then SIGKILL after `GRACE`, each process still under its PID and start time.
    `procs` lists parents before children; children are signalled first. `still_free` is asked
    before each signal: when it says no, nothing more is signalled."""
    targets = list(reversed(procs))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        living = alive(targets, await asyncio.to_thread(table))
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
            if not alive(living, await asyncio.to_thread(table)):
                return


def read_record(path: Path) -> dict[str, object]:
    """A process record, or `{}` when the file is missing or not a JSON object."""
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
