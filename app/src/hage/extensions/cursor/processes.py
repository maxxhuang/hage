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
import logging
import os
import subprocess
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from fnmatch import fnmatch
from pathlib import Path

from hage.agent_api import (
    PROCESS_LIST_TIMEOUT,
    Proc,
    ProcessKey,
    descendants_of,
    end_processes,
    process_table,
    read_process_record,
    write_process_record,
)

log = logging.getLogger(__name__)

VERSIONS_INDEX = "*/cursor-agent/versions/*/index.js"
WORKER = "worker-server"


def _runs_index(proc: Proc) -> bool:
    return any(fnmatch(word, VERSIONS_INDEX) for word in proc.argv[:6])


def is_agent(proc: Proc) -> bool:
    """A cursor-agent process that holds a chat: the TUI, a headless run, an `acp`."""
    return _runs_index(proc) and WORKER not in proc.argv


def is_worker(proc: Proc) -> bool:
    return _runs_index(proc) and WORKER in proc.argv


@dataclass(frozen=True)
class Worker:
    """A worker hage saw under an `acp` in `folder`, kept until no cursor-agent in it is left."""

    pid: int
    started: str
    folder: str

    @property
    def key(self) -> ProcessKey:
        return ProcessKey(self.pid, self.started)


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
            timeout=PROCESS_LIST_TIMEOUT,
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
            procs = process_table()
            if not procs or any(proc.key == client.key for proc in procs):
                return True
    return False


class Reaper:
    """Ends what the `acp` processes started, once no other cursor-agent in the folder uses it.
    The workers are kept in a file under `path`, so a sweep or a later daemon can end one whose
    acp is gone."""

    def __init__(self, path: Callable[[], Path]) -> None:
        self._path = path
        self._sweeping = asyncio.Lock()
        self._file_lock = asyncio.Lock()
        self._workers: dict[ProcessKey, Worker] | None = None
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
            procs = await asyncio.to_thread(process_table)
            if not procs:
                return
            for tree in adopted_before_read:
                await tree.record(procs)
            for folder in {worker.folder for worker in (await self._recorded()).values()}:
                await self._end_idle_workers(folder, set())

    async def end_after_exit(
        self, folder: str, owned: Sequence[Proc], own: set[ProcessKey]
    ) -> None:
        """Ends what a closing acp started. A worker another cursor-agent in the folder uses is
        kept, and is ended by the last of them to go."""
        async with self._sweeping:
            procs = await asyncio.to_thread(process_table)
            if not procs:
                log.warning("ps gave no process table: the processes of %s are left", folder)
                return
            if await self._used_by_others(folder, procs, own):
                keep: set[ProcessKey] = set()
                for worker in (proc for proc in owned if is_worker(proc)):
                    keep.add(worker.key)
                    keep.update(proc.key for proc in descendants_of(owned, worker.pid))
                await end_processes(
                    [proc for proc in owned if proc.key not in keep], "its acp closed"
                )
            else:
                await end_processes(
                    owned,
                    "its acp closed and no cursor-agent in its folder uses it",
                    still_free=lambda: self._free(folder, own),
                )
            await self._end_idle_workers(folder, own)

    async def _used_by_others(
        self, folder: str, procs: Sequence[Proc], own: set[ProcessKey]
    ) -> bool:
        clients = [proc for proc in procs if is_agent(proc) and proc.key not in own]
        return await asyncio.to_thread(_used_elsewhere, clients, folder)

    async def _free(self, folder: str, own: set[ProcessKey]) -> bool:
        procs = await asyncio.to_thread(process_table)
        return bool(procs) and not await self._used_by_others(folder, procs, own)

    async def _end_idle_workers(self, folder: str, own: set[ProcessKey]) -> None:
        """Ends the recorded workers of `folder` when no cursor-agent outside `own` is in it.
        A recorded worker that has ended is dropped from the file, and so is one that is no
        longer a worker."""
        workers = await self._recorded()
        procs = await asyncio.to_thread(process_table)
        if not procs:
            return
        live = {proc.key: proc for proc in procs}
        changed = False
        for key in [k for k, w in workers.items() if w.folder == folder and k not in live]:
            del workers[key]
            changed = True
        in_folder = [w for w in workers.values() if w.folder == folder]
        if in_folder and not await self._used_by_others(folder, procs, own):
            targets: list[Proc] = []
            ending: list[ProcessKey] = []
            for worker in in_folder:
                proc = live[worker.key]
                if is_worker(proc):
                    targets += [proc, *descendants_of(procs, proc.pid)]
                    ending.append(worker.key)
                else:
                    del workers[worker.key]
                    changed = True
            await end_processes(
                targets,
                "its acp is gone and no cursor-agent in its folder uses it",
                still_free=lambda: self._free(folder, own),
            )
            after = {proc.key for proc in await asyncio.to_thread(process_table) or ()}
            for key in ending:
                if after and key not in after:
                    del workers[key]
                    changed = True
        if changed:
            await self._save()

    async def _recorded(self) -> dict[ProcessKey, Worker]:
        async with self._file_lock:
            if self._workers is None:
                stored = await asyncio.to_thread(read_process_record, self._path())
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
                await asyncio.to_thread(write_process_record, self._path(), data)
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
        self._owned: dict[ProcessKey, Proc] = {}
        stack.push_async_callback(self._end_after_exit)

    async def spawned(self, acp: asyncio.subprocess.Process) -> None:
        self._acp = acp
        await self.record()
        self._reaper.adopt(self)
        self._stack.push_async_callback(self.record)

    async def record(self, procs: Sequence[Proc] | None = None) -> None:
        if procs is None:
            procs = await asyncio.to_thread(process_table)
            if procs is None:
                return
        if self._root is None and self._acp is not None and self._acp.returncode is None:
            self._root = next((proc for proc in procs if proc.pid == self._acp.pid), None)
        if self._root is None or self._root.key not in {proc.key for proc in procs}:
            return
        for proc in descendants_of(procs, self._root.pid):
            self._owned.setdefault(proc.key, proc)
            if is_worker(proc):
                await self._reaper.record_worker(proc, self._folder)

    async def _end_after_exit(self) -> None:
        self._reaper.release(self)
        owned = list(self._owned.values())
        own = {proc.key for proc in owned}
        if self._root is not None:
            own.add(self._root.key)
        await self._reaper.end_after_exit(self._folder, owned, own)
