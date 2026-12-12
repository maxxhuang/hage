"""An omp session's plan (#573), read from its own session file: each `todo` result keeps the
whole list in `details.phases[{name, tasks[{content, status}]}]`, whatever its `op`. Statuses:
`pending`, `in_progress`, `completed`, `blocked`, `abandoned`. Measured on omp 18.20.0."""

from __future__ import annotations

from typing import Any

from hage.agent_api import Folded, plan_progress, stamp


def plan(path: str) -> dict[str, Any] | None:
    found = _fold.read(path)
    return plan_progress(found.items, found.at)


class _Found:
    def __init__(self) -> None:
        self.items: list[tuple[Any, Any]] = []
        self.at: float | None = None


def _take(record: dict[str, Any], found: _Found) -> None:
    message = record.get("message") or {}
    if message.get("role") != "toolResult" or message.get("toolName") != "todo":
        return
    phases = (message.get("details") or {}).get("phases")
    if message.get("isError") or not isinstance(phases, list):
        return
    found.items = [
        (task.get("content"), task.get("status"))
        for phase in phases
        if isinstance(phase, dict)
        for task in phase.get("tasks") or []
        if isinstance(task, dict)
    ]
    found.at = stamp(record.get("timestamp")) or found.at


_fold = Folded(_Found, _take, lambda line: '"phases"' in line)
