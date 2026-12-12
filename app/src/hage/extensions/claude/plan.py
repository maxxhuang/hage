"""A claude session's plan (#573), read from its own transcript, not its subagents'.

`TodoWrite` sends the whole list each call (`todos[{content, status, activeForm}]`).
`TaskCreate` (`{subject, description}`) gets its id in the result (`toolUseResult.task.id`), and
`TaskUpdate` (`{taskId, status?, subject?}`) changes one task, so these are replayed. A failed
call changes nothing. The plan is the one of the tool used last. Measured on 2.1.311,
2026-11-15.
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import Folded, blocks, plan_progress, stamp

_TOOLS = ("TodoWrite", "TaskCreate", "TaskUpdate")


def plan(transcript: str) -> dict[str, Any] | None:
    found = _fold.read(transcript)
    items = found.todos if found.from_todos else found.tasks.values()
    return plan_progress(items, found.at)


class _Found:
    def __init__(self) -> None:
        self.calls: dict[str, tuple[str, dict[str, Any]]] = {}
        self.todos: list[tuple[Any, Any]] = []
        self.tasks: dict[str, list[Any]] = {}
        self.from_todos = True
        self.at: float | None = None


def _take(record: dict[str, Any], found: _Found) -> None:
    if record.get("isSidechain"):
        return
    content = (record.get("message") or {}).get("content")
    for block in blocks(content):
        if block.get("type") == "tool_use" and block.get("name") in _TOOLS:
            args = block.get("input")
            found.calls[block.get("id")] = (block["name"], args if isinstance(args, dict) else {})
        elif block.get("type") == "tool_result":
            call = found.calls.pop(block.get("tool_use_id"), None)
            if call and not block.get("is_error"):
                _apply(*call, record.get("toolUseResult"), found)
                found.at = stamp(record.get("timestamp")) or found.at


def _apply(name: str, args: dict[str, Any], output: Any, found: _Found) -> None:
    if name == "TodoWrite":
        todos = args.get("todos")
        found.todos = [
            (t.get("content"), t.get("status"))
            for t in (todos if isinstance(todos, list) else [])
            if isinstance(t, dict)
        ]
        found.from_todos = True
        return
    found.from_todos = False
    if name == "TaskCreate":
        task = (output or {}).get("task") if isinstance(output, dict) else None
        if isinstance(task, dict) and task.get("id") is not None:
            subject = task.get("subject") or args.get("subject")
            found.tasks[str(task["id"])] = [subject, "pending"]
        return
    task = found.tasks.get(str(args.get("taskId")))
    if task is None:
        return
    if isinstance(args.get("subject"), str):
        task[0] = args["subject"]
    if isinstance(args.get("status"), str):
        task[1] = args["status"]


_fold = Folded(
    _Found, _take, lambda line: '"tool_result"' in line or any(f'"{t}"' in line for t in _TOOLS)
)
