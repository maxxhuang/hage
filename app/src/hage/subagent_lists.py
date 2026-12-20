"""Each session's subagents for `session.list`, when a view asks for them (#218, #225).

A live session is read on every list: a parent transcript can stop while its subagents
work, so its own size says nothing. Any other session keeps its last result until its
transcript's size or mtime changes. The readers fold the main transcript from where they
stopped. All of it is in memory: after a daemon start, the first list reads each file once.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Asked:
    session_id: str
    read: Callable[[str | None, str | None], list[dict[str, Any]] | None]
    transcript_path: str | None
    agent_session_id: str | None
    alive: bool


def ended_if_running(item: dict[str, Any]) -> dict[str, Any]:
    """A subagent or job left running in a session that is not alive: nothing records how it
    went."""
    if item.get("state") != "running":
        return item
    return {**item, "state": "ended", "endedAt": item.get("endedAt") or item.get("lastAt")}


def ended(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [ended_if_running(s) for s in found]


def running_background(found: list[dict[str, Any]]) -> frozenset[str]:
    return frozenset(
        s.get("id") for s in found if s.get("background") and s.get("state") == "running"
    )


def _stamp(path: str | None) -> tuple[int, int, int] | None:
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


class SubagentLists:
    def __init__(self) -> None:
        self._kept: dict[str, tuple[tuple[Any, ...], list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def read(self, asked: Iterable[Asked]) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return self._read(asked)

    def _read(self, asked: Iterable[Asked]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for a in asked:
            key = (a.transcript_path, _stamp(a.transcript_path), a.alive)
            kept = self._kept.get(a.session_id)
            if not a.alive and kept and kept[0] == key:
                out[a.session_id] = kept[1]
                continue
            try:
                found = a.read(a.transcript_path, a.agent_session_id) or []
            except Exception:
                # One unreadable session must not take the whole fleet view down.
                log.exception("subagents of %s", a.session_id)
                found = kept[1] if kept else []
            found = found if a.alive else ended(found)
            self._kept[a.session_id] = (key, found)
            out[a.session_id] = found
        return out

    def last(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            kept = self._kept.get(session_id)
        return kept[1] if kept else []

    def forget(self, keep: set[str]) -> None:
        with self._lock:
            for sid in [s for s in self._kept if s not in keep]:
                del self._kept[sid]
