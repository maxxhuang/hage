"""The processes an `opencode acp` started, ended after it has gone.

Each acp has its own `opencode serve` and `opencode-pty daemon` (measured: no two acp processes
share one). Measured on 2.6.6 (docs/research/opencode-acp.md §5): after stdin EOF they were all gone
within 2 s, and after a `SIGKILL` of the acp the server, `claude` and the command were gone within
3 s. Not measured: the pty daemon after a `SIGKILL`, a background shell or subagent that outlives a
cancelled turn, and any other way the acp can die. hage records the acp's descendants while it
lives and ends what is left, by PID and start time: at its stop, by the sweep, or by the next
daemon.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from hage.agent_api import (
    Proc,
    ProcessKey,
    descendants_of,
    end_processes,
    process_table,
    read_process_record,
    write_process_record,
)

log = logging.getLogger(__name__)


def _stored(proc: Proc) -> dict[str, Any]:
    return {"pid": proc.pid, "ppid": proc.ppid, "started": proc.started, "argv": list(proc.argv)}


def _loaded(item: Any) -> Proc | None:
    try:
        return Proc(
            int(item["pid"]), int(item["ppid"]), str(item["started"]), tuple(map(str, item["argv"]))
        )
    except KeyError, TypeError, ValueError:
        return None


class Records:
    def __init__(self, path: Callable[[], Path]) -> None:
        self._path = path
        self._sweeping = asyncio.Lock()
        self._file_lock = asyncio.Lock()
        self._trees: dict[ProcessKey, list[Proc]] | None = None
        self._live: set[Tree] = set()

    def adopt(self, tree: Tree) -> None:
        self._live.add(tree)

    def release(self, tree: Tree) -> None:
        self._live.discard(tree)

    async def sweep(self) -> None:
        async with self._sweeping:
            adopted_before_read = list(self._live)
            procs = await asyncio.to_thread(process_table)
            if not procs:
                return
            for tree in adopted_before_read:
                await tree.record(procs)
            running = {proc.key for proc in procs}
            for root, owned in list((await self._recorded()).items()):
                if root not in running:
                    await self._end_left(root, owned, "its opencode acp is gone")

    async def end_after_exit(self, root: ProcessKey, owned: Sequence[Proc]) -> None:
        async with self._sweeping:
            await self._end_left(root, list(owned), "its opencode acp closed")

    async def keep(self, root: ProcessKey, owned: Sequence[Proc]) -> None:
        trees = await self._recorded()
        if trees.get(root) != list(owned):
            trees[root] = list(owned)
            await self._save()

    async def _end_left(self, root: ProcessKey, owned: list[Proc], why: str) -> None:
        procs = await asyncio.to_thread(process_table)
        if not procs:
            log.warning("ps gave no process table: the processes of %s are left", root)
            return
        if root in {proc.key for proc in procs}:  # a sweep can read its table before an acp starts
            return
        await end_processes(owned, why)
        after = {proc.key for proc in await asyncio.to_thread(process_table) or ()}
        if after and not any(proc.key in after for proc in owned):
            trees = await self._recorded()
            if trees.pop(root, None) is not None:
                await self._save()

    async def _recorded(self) -> dict[ProcessKey, list[Proc]]:
        async with self._file_lock:
            if self._trees is None:
                stored = await asyncio.to_thread(read_process_record, self._path())
                trees: dict[ProcessKey, list[Proc]] = {}
                for item in stored.get("trees") or []:
                    try:
                        root = ProcessKey(int(item["pid"]), str(item["started"]))
                    except KeyError, TypeError, ValueError:
                        continue
                    procs = (_loaded(p) for p in item.get("procs") or [])
                    trees[root] = [p for p in procs if p is not None]
                self._trees = trees
        return self._trees

    async def _save(self) -> None:
        data = {
            "trees": [
                {"pid": root.pid, "started": root.started, "procs": [_stored(p) for p in procs]}
                for root, procs in (self._trees or {}).items()
            ]
        }
        async with self._file_lock:
            try:
                await asyncio.to_thread(write_process_record, self._path(), data)
            except OSError as exc:
                log.warning("opencode process record %s not written: %s", self._path(), exc)


class Tree:
    """Records the acp's descendants before it closes: once it has gone, they are reparented
    and the tree can no longer be walked."""

    def __init__(self, records: Records, stack: AsyncExitStack) -> None:
        self._records = records
        self._stack = stack
        self._acp: asyncio.subprocess.Process | None = None
        self._root: Proc | None = None
        self._owned: dict[ProcessKey, Proc] = {}
        stack.push_async_callback(self._end_after_exit)

    async def spawned(self, acp: asyncio.subprocess.Process) -> None:
        self._acp = acp
        await self.record()
        self._records.adopt(self)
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
        running = {proc.key for proc in procs}
        self._owned = {key: proc for key, proc in self._owned.items() if key in running}
        for proc in descendants_of(procs, self._root.pid):
            self._owned.setdefault(proc.key, proc)
        await self._records.keep(self._root.key, list(self._owned.values()))

    async def _end_after_exit(self) -> None:
        self._records.release(self)
        if self._root is not None:
            await self._records.end_after_exit(self._root.key, list(self._owned.values()))
