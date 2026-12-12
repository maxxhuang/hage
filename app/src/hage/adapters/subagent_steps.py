"""What every subagent reader shares: the one-line last step, record times, a file's tail."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

STEP_LENGTH = 120
# The tail of a subagent's own transcript that is read for its last step.
STEP_TAIL = 256 * 1024
# omp starts a file with a `title` record that has no time.
HEAD_LINES = 4


def one_line(text: str) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= STEP_LENGTH else flat[: STEP_LENGTH - 1] + "…"


def described(agent_id: str | None, agent_type: str | None, meta: dict[str, Any]) -> dict[str, Any]:
    """Which subagent an ask or a call comes from; `meta` has claude's `.meta.json` keys."""
    shape = meta.get("requestShape")
    return {
        "id": agent_id,
        "type": agent_type or meta.get("agentType"),
        "description": meta.get("description"),
        "background": shape == "background" if isinstance(shape, str) else None,
    }


def job_row(
    job: dict[str, Any],
    state: str,
    exit_code: int | None,
    ended_at: float | None,
    output: str | None,
    kind: str = "bash",
) -> dict[str, Any]:
    """A background job as `session.backgroundJobs` gives it. `job` has `id`, `toolUseId`,
    `label`, `command`, `how` and `startedAt`. `subagentId` and `subagentLabel` are None for
    the session's own job; `started_by` sets them."""
    return {
        "id": job["id"],
        "toolUseId": job["toolUseId"],
        "kind": kind,
        "label": job["label"],
        "command": job["command"],
        "how": job["how"],
        "state": state,
        "exitCode": exit_code,
        "output": output,
        "startedAt": job["startedAt"],
        "endedAt": ended_at,
        "subagentId": None,
        "subagentLabel": None,
    }


def started_by(sub: dict[str, Any], jobs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """A job that a subagent starts is its session's job, named by that subagent (#410).
    `sub` is a subagent as `subagents()` gives it."""
    label = one_line(sub.get("description") or sub.get("type") or sub["id"])
    return [{**job, "subagentId": sub["id"], "subagentLabel": label} for job in jobs or []]


def titled(name: str, raw: Any) -> str:
    raw = raw if isinstance(raw, dict) else {}
    for key in ("command", "file_path", "path", "pattern", "url", "description", "query"):
        if raw.get(key):
            return f"{name}({str(raw[key]).splitlines()[0]})"
    return name


def record(line: bytes | str) -> dict[str, Any]:
    try:
        found = json.loads(line)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def call_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    """A codex `function_call`'s arguments, a JSON object in a string."""
    return record(payload.get("arguments") or "{}")


def stamp(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def head_and_tail(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """The first records and the records in the last `STEP_TAIL` bytes; None: no file."""
    try:
        with path.open("rb") as f:
            head = [record(f.readline()) for _ in range(HEAD_LINES)]
            size = f.seek(0, 2)
            f.seek(max(0, size - STEP_TAIL))
            return head, [record(line) for line in f.read().splitlines()]
    except OSError:
        return None


def first_time(records: list[dict[str, Any]], key: str = "timestamp") -> float | None:
    return next((at for at in (stamp(r.get(key)) for r in records) if at is not None), None)


# A subagent's subagents go this deep, at most: a loop in the agent's files must end.
MAX_DEPTH = 8


Level = Callable[[Any], list[dict[str, Any]]]
KeyOf = Callable[[dict[str, Any], Any], Any]


def levels(read: Level, start: Any, key_of: KeyOf) -> Iterator[tuple[dict[str, Any], Any]]:
    """For an agent that keeps each level apart (#253): `read(key)` gives one level, and
    `key_of(sub, key)` the key of `sub`'s own file, which also reads its subagents. Each
    subagent, with `parentId` and `depth`, and its key; its own subagents follow it."""

    def walk(key: Any, parent: str | None, depth: int) -> Iterator[tuple[dict[str, Any], Any]]:
        for sub in read(key):
            sub_key = key_of(sub, key) if sub.get("id") else None
            yield {**sub, "parentId": parent, "depth": depth}, sub_key
            if depth < MAX_DEPTH and sub_key is not None:
                yield from walk(sub_key, sub["id"], depth + 1)

    return walk(start, None, 1)


def every_level(read: Level, start: Any, key_of: KeyOf) -> list[dict[str, Any]]:
    return [sub for sub, _ in levels(read, start, key_of)]


def subagent_jobs(
    subagents: Iterable[tuple[dict[str, Any], Any]],
    jobs: Callable[[dict[str, Any], Any], list[dict[str, Any]] | None],
) -> list[dict[str, Any]]:
    """The jobs that the subagents started (#410): `jobs(sub, key)` reads one subagent's own
    file; each row is named by its subagent."""
    return [
        row for sub, key in subagents if key is not None for row in started_by(sub, jobs(sub, key))
    ]


# What a fold keeps to see that the bytes before its offset are still the ones it read.
EDGE = 256


class Folded:
    """A main transcript folded into one value, read again only from where the last read
    stopped (#218): unchanged size and mtime read nothing; a file that shrank, was replaced,
    or changed before the offset is read again from the start. In memory only, so a daemon
    start reads each file in full once. `wanted` skips a line before it is parsed."""

    def __init__(
        self,
        start: Callable[[], Any],
        take: Callable[[dict[str, Any], Any], None],
        wanted: Callable[[str], bool] = lambda line: True,
    ) -> None:
        self.start, self.take, self.wanted = start, take, wanted
        self._at: dict[str, _Fold] = {}
        # The list and the panel read in threads of their own; a fold is taken once for each
        # path, and a read of one path never waits for a read of another (#682).
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def read(self, path: str | Path) -> Any:
        key = str(path)
        with self._locks_guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            return self._read(key)

    def _read(self, key: str) -> Any:
        try:
            st = os.stat(key)
        except OSError:
            self._at.pop(key, None)
            return self.start()
        fold = self._at.get(key)
        if (
            fold
            and (fold.size, fold.mtime) == (st.st_size, st.st_mtime_ns)
            and fold.inode == st.st_ino
        ):
            return fold.value
        try:
            with open(key, "rb") as f:
                if not (fold and fold.inode == st.st_ino and _same_edge(f, fold, st.st_size)):
                    fold = _Fold(st.st_ino, self.start())
                f.seek(fold.offset)
                chunk = f.read()
        except OSError:
            return fold.value if fold else self.start()
        whole = chunk[: chunk.rfind(b"\n") + 1]
        for line in whole.decode("utf-8", errors="replace").splitlines():
            if self.wanted(line):
                found = record(line)
                if found:
                    self.take(found, fold.value)
        fold.offset += len(whole)
        fold.edge = (fold.edge + whole)[-EDGE:]
        fold.size, fold.mtime = st.st_size, st.st_mtime_ns
        self._at[key] = fold
        return fold.value


class _Fold:
    def __init__(self, inode: int, value: Any) -> None:
        self.inode, self.value = inode, value
        self.offset, self.edge, self.size, self.mtime = 0, b"", -1, -1


def _same_edge(f: Any, fold: _Fold, size: int) -> bool:
    if size < fold.offset:
        return False
    f.seek(fold.offset - len(fold.edge))
    return f.read(len(fold.edge)) == fold.edge


# The most paths a `by_stat` cache holds; past it the oldest entry goes, and its file is read again.
STAT_CACHE_LIMIT = 2048


def by_stat(read: Callable[[Path], Any]) -> Callable[[Path], Any]:
    """`read(path)` again only when the file's size or mtime changed."""
    seen: dict[str, tuple[tuple[int, int, int] | None, Any]] = {}

    def cached(path: Path) -> Any:
        try:
            st = os.stat(path)
            key: tuple[int, int, int] | None = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            key = None
        hit = seen.get(str(path))
        if hit and hit[0] == key and key is not None:
            return hit[1]
        value = read(path)
        seen.pop(str(path), None)
        seen[str(path)] = (key, value)
        while len(seen) > STAT_CACHE_LIMIT:
            del seen[next(iter(seen))]
        return value

    return cached
