"""The processes an `opencode acp` process started, ended by PID and start time (#1013, concern 43).

Each `opencode acp` has its own `opencode serve` and its own `opencode-pty daemon` under it
(measured: no two acp processes share one). They end with the acp when it leaves cleanly, but not
when it dies, so hage records the processes under each acp while it lives, in `processes.json`
under its OpenCode folder, and ends what is left after the acp is gone: at its stop, by the
daemon's sweep, or by the next daemon. A process is ended only under its own PID, start time and
command, never by name or process group, and a failed `ps` read ends nothing and drops no record.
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
    """The persisted record: each live or dead acp (its key) with the processes seen under it."""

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
        """Records what the live acps started, and ends what the dead ones left."""
        async with self._sweeping:
            procs = await asyncio.to_thread(process_table)
            if not procs:
                return
            for tree in list(self._live):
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
        await end_processes(owned, why)
        after = {proc.key for proc in await asyncio.to_thread(process_table)}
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
    """The processes one `opencode acp` started. The exit stack records them before the acp
    closes and ends what is left after it has gone: a child is reparented once its parent
    has gone, so the tree can no longer be walked then."""

    def __init__(self, records: Records, stack: AsyncExitStack) -> None:
        self._records = records
        self._stack = stack
        self._root: Proc | None = None
        self._owned: dict[ProcessKey, Proc] = {}
        stack.push_async_callback(self._end_after_exit)

    async def spawned(self, pid: int) -> None:
        procs = await asyncio.to_thread(process_table)
        self._root = next((proc for proc in procs if proc.pid == pid), None)
        self._records.adopt(self)
        self._stack.push_async_callback(self.record)
        await self.record(procs)

    async def record(self, procs: Sequence[Proc] | None = None) -> None:
        if self._root is None:
            return
        if procs is None:
            procs = await asyncio.to_thread(process_table)
        if self._root.key not in {proc.key for proc in procs}:
            return
        for proc in descendants_of(procs, self._root.pid):
            self._owned.setdefault(proc.key, proc)
        await self._records.keep(self._root.key, list(self._owned.values()))

    async def _end_after_exit(self) -> None:
        self._records.release(self)
        if self._root is not None:
            await self._records.end_after_exit(self._root.key, list(self._owned.values()))
