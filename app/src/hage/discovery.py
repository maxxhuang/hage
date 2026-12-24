"""The process sweep: from the process table to handles the adapters can read.

Two syscall-heavy things happen here exactly once per sweep rather than once per
process — the process listing and the open-file table — because which of them an
adapter needs is a per-agent fact, and paying for it per agent would make a sweep
quadratic in the fleet.

Nothing here knows what an agent is. It builds handles; the adapters recognise them.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterable
from typing import NamedTuple

from .adapters.base import ProcessHandle, ProcessSignature

log = logging.getLogger(__name__)

PS_TIMEOUT = 10.0
LSOF_TIMEOUT = 20.0
STOP_WAIT = 15.0


def sweep(signatures: Iterable[ProcessSignature]) -> list[ProcessHandle] | None:
    """Every process, with the session files it holds open attached to it. None when `ps`
    did not answer: a process it left out may still run.

    Only processes whose agent declares `live_files` are asked about, and only files that
    match one are kept: `lsof` over everything is slow and most of it is shared libraries.
    """
    asked = [s for s in signatures if s.live_files]
    commands = sorted({c for s in asked for c in (*s.names, *s.interpreters)})
    listed = time.time()
    processes = table()
    if processes is None:
        return None
    open_files, cwds = _lsof(commands, lambda name: any(s.holds(name) for s in asked))
    return [
        ProcessHandle(
            pid=p.pid,
            argv=p.argv,
            open_files=tuple(open_files.get(p.pid, ())),
            cwd=cwds.get(p.pid),
            ppid=p.ppid,
            # `etime` drops the fraction, and `ps` runs after `listed`.
            started_at=listed - p.age - 1,
        )
        for p in processes
    ]


def parents() -> dict[int, int] | None:
    """Each process's parent pid, from one process listing. None when `ps` did not answer."""
    procs = _ps()
    return None if procs is None else {pid: ppid for pid, (ppid, _) in procs.items()}


def processes() -> dict[int, tuple[int, tuple[str, ...]]] | None:
    """Each process's parent pid and argv, from one process listing. None when `ps` did not
    answer."""
    return _ps()


class Process(NamedTuple):
    pid: int
    ppid: int
    # Seconds since the process started.
    age: float
    argv: tuple[str, ...]


def table() -> list[Process] | None:
    """Every process, from one `ps`. None when `ps` does not answer, or exits non-zero: a `ps`
    cut short prints some rows and then fails."""
    rows, code = _listing()
    if code != 0:
        if code is not None:
            log.warning("ps exited %s", code)
        return None
    return rows or None


def _listing() -> tuple[list[Process], int | None]:
    """The rows `ps` printed, and its exit code (None when it did not run). Callers that act
    on a process being absent use `table()`, which refuses a cut-short read (#1018)."""
    ps = _run(["ps", "-ww", "-eo", "pid=,ppid=,etime=,args="], PS_TIMEOUT)
    if ps is None:
        return [], None
    rows = []
    for line in ps.stdout.splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) < 4:
            continue
        try:
            rows.append(
                Process(
                    int(fields[0]), int(fields[1]), _elapsed(fields[2]), tuple(fields[3].split())
                )
            )
        except ValueError:
            continue
    return rows, ps.returncode


def _elapsed(text: str) -> float:
    """The `etime` of `ps` on macOS and Linux: [[dd-]hh:]mm:ss."""
    days, _, clock = text.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return int(days or 0) * 86400 + seconds


def _ps() -> dict[int, tuple[int, tuple[str, ...]]] | None:
    rows = table()
    return None if rows is None else {p.pid: (p.ppid, p.argv) for p in rows}


def command_is_hage(command: str, kind: str) -> bool:
    """Whether a command line is `hage <kind>`, or `python -m hage <kind>`."""
    words = command.split()
    for i, word in enumerate(words):
        if os.path.basename(word) != "hage":
            continue
        rest = words[i + 1 :]
        if rest[:1] == ["--home"]:
            rest = rest[2:]
        if rest[:1] == [kind]:
            return True
    return False


def argv_of(pid: int) -> tuple[str, ...] | None:
    """The argv of a running process; None when it has exited."""
    rows = table()
    if rows is None:
        raise OSError("ps did not answer")
    return next((p.argv for p in rows if p.pid == pid), None)


def stop_process(pid: int, kind: str) -> bool:
    """SIGTERM to exactly this pid, if its command is `hage <kind>`. True once it has exited."""
    argv = argv_of(pid)
    if argv is None:
        return True
    if not command_is_hage(" ".join(argv), kind):
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + STOP_WAIT
    while time.monotonic() < deadline:
        argv = argv_of(pid)
        if argv is None or not command_is_hage(" ".join(argv), kind):
            return True
        time.sleep(0.2)
    return False


def _lsof(
    commands: list[str], keep: Callable[[str], bool]
) -> tuple[dict[int, list[str]], dict[int, str]]:
    """Which process holds which session file, and each process's cwd.

    Measured: both live `omp` processes held their transcript open, which is the only
    route from an `omp` pid to its session when the process was not started with
    `--resume`. `claude` holds none and does not need this — it publishes a heartbeat
    file keyed by pid. No fd range: agy holds its lock at fds 316 to 339, and any range is
    a guess the next agent breaks.
    """
    if not commands:
        return {}, {}
    argv = ["lsof", "-Ffn"]
    for command in commands:
        argv += ["-c", command]
    # `lsof` exits 1 when one `-c` command has no process, so its exit is no failure.
    lsof = _run(argv, LSOF_TIMEOUT)
    out = lsof.stdout if lsof else ""
    held: dict[int, list[str]] = {}
    cwds: dict[int, str] = {}
    pid = fd = None
    for line in out.splitlines():
        if line.startswith("p"):
            try:
                pid = int(line[1:])
            except ValueError:
                pid = None
        elif line.startswith("f"):
            fd = line[1:]
        elif line.startswith("n") and pid is not None:
            name = line[1:]
            if fd == "cwd":
                cwds[pid] = name
            elif keep(name):
                held.setdefault(pid, []).append(name)
    return held, cwds


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str] | None:
    """A sweep that cannot see is a sweep that reports nothing, never one that claims
    the fleet is empty — so a failure here is logged and returns None."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("%s failed: %s", argv[0], exc)
        return None


def is_alive(pid: int) -> bool:
    """The only liveness test that is a fact. Every agent's self-reported status was
    measured wrong rather than merely stale."""
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
