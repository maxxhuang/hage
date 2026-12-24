"""The processes a `cursor-agent acp` process started, ended by PID and start time (#878, #888).

cursor-agent starts one `worker-server` per folder. It outlives its `acp` process, another
cursor-agent in the same folder reuses it, and it starts a language server. hage records each
worker while its acp lives, in `processes.json`, so a worker whose acp died without a stop is
still ended: by the daemon's sweep, or by the next daemon. A worker that another cursor-agent in
its folder still uses is left running (concern 18). Nothing is matched by name: a process is
ended only under its own PID, with the start time it had when it was found.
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
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)

VERSIONS_INDEX = "*/cursor-agent/versions/*/index.js"
WORKER = "worker-server"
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

    def _runs_index(self) -> bool:
        return any(fnmatch(word, VERSIONS_INDEX) for word in self.argv[:6])

    @property
    def is_agent(self) -> bool:
        """A cursor-agent process that holds a chat: the TUI, a headless run, an `acp`."""
        return self._runs_index() and WORKER not in self.argv

    @property
    def is_worker(self) -> bool:
        return self._runs_index() and WORKER in self.argv


@dataclass(frozen=True)
class Worker:
    """A worker hage saw under an `acp` in `folder`, kept until no cursor-agent in it is left."""

    pid: int
    started: str
    folder: str

    @property
    def key(self) -> Key:
        return Key(self.pid, self.started)


def table() -> list[Proc] | None:
    """The live processes: the one full process table this extension reads. None when `ps`
    does not run, times out or exits non-zero, as a `ps` cut short does after some rows. A
    zombie has ended, and nothing can end it again."""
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
    return procs or None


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


def folder_of(pid: int) -> str | None:
    """The working folder of a process, or None when neither /proc nor `lsof` says."""
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        pass
    try:
        out = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            check=False,
        ).stdout
    except OSError, subprocess.TimeoutExpired:
        return None
    return next((line[1:] for line in out.splitlines() if line.startswith("n")), None)


def _used_elsewhere(clients: Sequence[Proc], folder: str) -> bool:
    """Another cursor-agent is in this folder, or one whose folder cannot be read may be. A
    client that has ended since the table was read is not one."""
    here = os.path.realpath(folder)
    for client in clients:
        where = folder_of(client.pid)
        if where is not None and os.path.realpath(where) == here:
            return True
        if where is None:
            procs = table()
            if procs is None or any(proc.key == client.key for proc in procs):
                return True
    return False


async def end(
    procs: Sequence[Proc], why: str, still_free: Callable[[], Awaitable[bool]] | None = None
) -> None:
    """SIGTERM, then SIGKILL after `GRACE`, each process still under its PID and start time.
    `procs` lists parents before children; children are signalled first. `still_free` is asked
    before each signal: when it says no, nothing more is signalled."""
    targets = list(reversed(procs))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        procs_now = await asyncio.to_thread(table)
        if procs_now is None:
            log.info("kept %d cursor process(es): ps did not answer", len(targets))
            return
        living = _alive(targets, procs_now)
        if not living:
            return
        if still_free is not None and not await still_free():
            log.info("kept %d cursor process(es): %s", len(living), why)
            return
        for proc in living:
            log.info("ending pid %d (%s): %s", proc.pid, " ".join(proc.argv), why)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(proc.pid, sig)
        for _ in range(round(GRACE / POLL)):
            await asyncio.sleep(POLL)
            procs_now = await asyncio.to_thread(table)
            if procs_now is not None and not _alive(living, procs_now):
                return


def _alive(procs: Sequence[Proc], table_now: Sequence[Proc]) -> list[Proc]:
    now = {proc.key: proc for proc in table_now}
    return [
        proc for proc in procs if (seen := now.get(proc.key)) is not None and seen.argv == proc.argv
    ]


def _read_record(path: Path) -> dict[str, object]:
    try:
        stored = json.loads(path.read_text())
    except OSError, ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def _write_record(path: Path, data: object) -> None:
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


class Reaper:
    """Ends what the `acp` processes started, once no other cursor-agent in the folder uses it.
    The workers are kept in a file under `path`, so a sweep or a later daemon can end one whose
    acp is gone."""

    def __init__(self, path: Callable[[], Path]) -> None:
        self._path = path
        self._sweeping = asyncio.Lock()
        self._file_lock = asyncio.Lock()
        self._workers: dict[Key, Worker] | None = None
        self._live_trees: set[Tree] = set()

    def adopt(self, tree: Tree) -> None:
        self._live_trees.add(tree)

    def release(self, tree: Tree) -> None:
        self._live_trees.discard(tree)

    async def record_worker(self, proc: Proc, folder: str) -> None:
        workers = await self._recorded()
        if proc.key not in workers:
            workers[proc.key] = Worker(proc.pid, proc.started, folder)
            await self._save()

    async def sweep(self) -> None:
        """Records the workers of the live acps, and ends each folder's workers that no
        cursor-agent uses."""
        async with self._sweeping:
            adopted_before_read = list(self._live_trees)
            procs = await asyncio.to_thread(table)
            if procs is None:
                return
            for tree in adopted_before_read:
                await tree.record(procs)
            for folder in {worker.folder for worker in (await self._recorded()).values()}:
                await self._end_idle_workers(folder, set())

    async def end_after_exit(self, folder: str, owned: Sequence[Proc], own: set[Key]) -> None:
        """Ends what a closing acp started. A worker another cursor-agent in the folder uses is
        kept, and is ended by the last of them to go."""
        async with self._sweeping:
            procs = await asyncio.to_thread(table)
            if procs is None:
                log.warning("ps gave no process table: the processes of %s are left", folder)
                return
            if await self._used_by_others(folder, procs, own):
                keep: set[Key] = set()
                for worker in (proc for proc in owned if proc.is_worker):
                    keep.add(worker.key)
                    keep.update(proc.key for proc in descendants(owned, worker.pid))
                await end([proc for proc in owned if proc.key not in keep], "its acp closed")
            else:
                await end(
                    owned,
                    "its acp closed and no cursor-agent in its folder uses it",
                    still_free=lambda: self._free(folder, own),
                )
            await self._end_idle_workers(folder, own)

    async def _used_by_others(self, folder: str, procs: Sequence[Proc], own: set[Key]) -> bool:
        clients = [proc for proc in procs if proc.is_agent and proc.key not in own]
        return await asyncio.to_thread(_used_elsewhere, clients, folder)

    async def _free(self, folder: str, own: set[Key]) -> bool:
        procs = await asyncio.to_thread(table)
        return procs is not None and not await self._used_by_others(folder, procs, own)

    async def _end_idle_workers(self, folder: str, own: set[Key]) -> None:
        """Ends the recorded workers of `folder` when no cursor-agent outside `own` is in it.
        A recorded worker that has ended is dropped from the file, and so is one that is no
        longer a worker."""
        workers = await self._recorded()
        procs = await asyncio.to_thread(table)
        if procs is None:
            return
        live = {proc.key: proc for proc in procs}
        changed = False
        for key in [k for k, w in workers.items() if w.folder == folder and k not in live]:
            del workers[key]
            changed = True
        in_folder = [w for w in workers.values() if w.folder == folder]
        if in_folder and not await self._used_by_others(folder, procs, own):
            targets: list[Proc] = []
            ending: list[Key] = []
            for worker in in_folder:
                proc = live[worker.key]
                if proc.is_worker:
                    targets += [proc, *descendants(procs, proc.pid)]
                    ending.append(worker.key)
                else:
                    del workers[worker.key]
                    changed = True
            await end(
                targets,
                "its acp is gone and no cursor-agent in its folder uses it",
                still_free=lambda: self._free(folder, own),
            )
            after = await asyncio.to_thread(table)
            if after is not None:
                still = {proc.key for proc in after}
                for key in ending:
                    if key not in still:
                        del workers[key]
                        changed = True
        if changed:
            await self._save()

    async def _recorded(self) -> dict[Key, Worker]:
        async with self._file_lock:
            if self._workers is None:
                stored = await asyncio.to_thread(_read_record, self._path())
                self._workers = {}
                for item in stored.get("workers") or []:
                    try:
                        worker = Worker(int(item["pid"]), str(item["started"]), str(item["folder"]))
                    except KeyError, TypeError, ValueError:
                        continue
                    self._workers[worker.key] = worker
        return self._workers

    async def _save(self) -> None:
        async with self._file_lock:
            data = {"workers": [asdict(worker) for worker in self._workers.values()]}
            try:
                await asyncio.to_thread(_write_record, self._path(), data)
            except OSError as exc:
                log.warning("cursor process record %s not written: %s", self._path(), exc)


class Tree:
    """The processes one `acp` process started. A record takes them while the acp lives, so a
    worker is known after its acp dies without a stop. The exit stack records before the acp
    exits and ends its tree after it: a child is reparented once it has gone."""

    def __init__(self, reaper: Reaper, stack: AsyncExitStack, folder: str) -> None:
        self._reaper = reaper
        self._stack = stack
        self._folder = os.path.realpath(folder)
        self._acp: asyncio.subprocess.Process | None = None
        self._root: Proc | None = None
        self._owned: dict[Key, Proc] = {}
        stack.push_async_callback(self._end_after_exit)

    async def spawned(self, acp: asyncio.subprocess.Process) -> None:
        self._acp = acp
        await self.record()
        self._reaper.adopt(self)
        self._stack.push_async_callback(self.record)

    async def record(self, procs: Sequence[Proc] | None = None) -> None:
        if procs is None:
            procs = await asyncio.to_thread(table)
        if procs is None:
            return
        if self._root is None and self._acp is not None and self._acp.returncode is None:
            self._root = next((proc for proc in procs if proc.pid == self._acp.pid), None)
        if self._root is None or self._root.key not in {proc.key for proc in procs}:
            return
        for proc in descendants(procs, self._root.pid):
            self._owned.setdefault(proc.key, proc)
            if proc.is_worker:
                await self._reaper.record_worker(proc, self._folder)

    async def _end_after_exit(self) -> None:
        self._reaper.release(self)
        owned = list(self._owned.values())
        own = {proc.key for proc in owned}
        if self._root is not None:
            own.add(self._root.key)
        await self._reaper.end_after_exit(self._folder, owned, own)
