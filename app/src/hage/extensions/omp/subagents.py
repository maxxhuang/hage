"""An omp session's subagents, read from disk (#220, #223).

Measured on omp 17.4.0. Each `task` call starts subagents, each with its own file
`<transcript stem>/<id>.jsonl`. A background call's result comes at once (`details.progress`);
an inline call's only after its last subagent (`details.results`), so until then the names come
from the call's `arguments.tasks`. A repeated name gets a suffix on disk (`Dup-2`) that only
the result has. A subagent ends with a `yield` result in its own file (`aborted` is its own
failure), else an `async-result` message in the main transcript. Its `session_exit` comes when
the parent exits: `kind: signal` is a stop, else an end with no outcome.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from hage.agent_api import (
    Folded,
    by_stat,
    first_time,
    head_and_tail,
    one_line,
    stamp,
    titled,
)

# omp's words as the glossary's subagent states.
_STATES = {
    "pending": "running",
    "running": "running",
    "completed": "done",
    "failed": "failed",
    "aborted": "stopped",
    "cancelled": "stopped",
}
_YIELDS = {"success": "done", "aborted": "failed"}
_TASK_RESULT = re.compile(r'<task-result id="([^"]+)"[^>]*? status="([^"]+)"')
# The call that hands a subagent's result back: its end, not a step.
_NOT_STEPS = {"yield"}


def subagents(transcript: str | None) -> list[dict[str, Any]]:
    if not transcript:
        return []
    calls, notified = _main.read(transcript)
    children = Path(transcript).with_suffix("")
    found: list[dict[str, Any]] = []
    taken: set[str] = set()
    for call_id, call in calls.items():
        for item in _items(call, taken):
            found.append(_subagent(call_id, call, item, notified, children))
    return found


def transcripts(transcript: str) -> list[str]:
    """A subagent's own subagents are one folder further down: `<stem>/A/A.B.jsonl`."""
    return [str(path) for path in Path(transcript).with_suffix("").rglob("*.jsonl")]


def _take(
    record: dict[str, Any],
    into: tuple[dict[str, dict[str, Any]], dict[str, tuple[str, float | None]]],
) -> None:
    calls, notified = into
    at = stamp(record.get("timestamp"))
    message = record.get("message") or {}
    if record.get("type") == "message" and message.get("role") == "assistant":
        for block in message.get("content") or []:
            if (
                isinstance(block, dict)
                and block.get("type") == "toolCall"
                and block.get("name") == "task"
            ):
                tasks = (block.get("arguments") or {}).get("tasks")
                calls.setdefault(block.get("id"), {})["asked"] = (
                    [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []
                )
    elif (
        record.get("type") == "message"
        and message.get("role") == "toolResult"
        and message.get("toolName") == "task"
    ):
        details = message.get("details") or {}
        calls.setdefault(message.get("toolCallId"), {}).update(
            items=details.get("progress") or details.get("results") or [],
            background="async" in details,
            at=at,
        )
    elif (
        record.get("type") == "custom_message"
        and record.get("customType") == "async-result"
        and isinstance(record.get("content"), str)
    ):
        for agent_id, status in _TASK_RESULT.findall(record["content"]):
            notified[agent_id] = (_STATES.get(status, "ended"), at)


_main = Folded(
    lambda: ({}, {}),
    _take,
    lambda line: '"name":"task"' in line or '"toolName":"task"' in line or '"async-result"' in line,
)


def _items(call: dict[str, Any], taken: set[str]) -> list[dict[str, Any]]:
    """The result's entries, else the asked names, given omp's suffix for a name in use."""
    if "items" in call:
        items = [i for i in call["items"] if isinstance(i, dict)]
        taken.update(str(i.get("id")) for i in items)
        return items
    items = []
    for asked in call.get("asked", []):
        name = str(asked.get("name"))
        agent_id, n = name, 2
        while agent_id in taken:
            agent_id, n = f"{name}-{n}", n + 1
        taken.add(agent_id)
        items.append({"id": agent_id, "agent": asked.get("agent"), "status": "running"})
    return items


def _subagent(
    call_id: str,
    call: dict[str, Any],
    item: dict[str, Any],
    notified: dict[str, tuple[str, float | None]],
    children: Path,
) -> dict[str, Any]:
    agent_id = item.get("id")
    own = _own(children / f"{agent_id}.jsonl")
    state, ended_at = _state(item), None
    if state != "running":
        ended_at = call.get("at")
    if own["end"]:
        state, ended_at = own["end"]
    elif agent_id in notified:
        state, ended_at = notified[agent_id]
    return {
        "id": agent_id,
        "toolUseId": call_id,
        "type": item.get("agent"),
        "description": item.get("description") or agent_id,
        "background": call.get("background", False),
        "state": state,
        "lastStep": own["step"],
        "startedAt": own["startedAt"],
        "endedAt": ended_at,
        "lastAt": own["lastAt"],
    }


def _state(item: dict[str, Any]) -> str:
    """A progress entry has a status; an inline result has an exit code."""
    if "status" in item:
        return _STATES.get(item["status"], "ended")
    if item.get("aborted"):
        return "stopped"
    return "done" if item.get("exitCode") in (0, None) else "failed"


@by_stat
def _own(path: Path) -> dict[str, Any]:
    """What the subagent's own file says: times, last step, and its end if it wrote one."""
    found = head_and_tail(path)
    if found is None:
        return {"startedAt": None, "lastAt": None, "step": None, "end": None}
    head, tail = found
    steps = [r for r in tail if r.get("customType") != "session_exit"]
    return {
        "startedAt": first_time(head),
        "lastAt": first_time(steps[::-1]),
        "step": _step(steps),
        "end": _end(tail),
    }


def _end(tail: list[dict[str, Any]]) -> tuple[str, float | None] | None:
    exited = None
    for record in reversed(tail):
        message = record.get("message") or {}
        if message.get("role") == "toolResult" and message.get("toolName") == "yield":
            status = (message.get("details") or {}).get("status")
            return _YIELDS.get(status, "failed"), stamp(record.get("timestamp"))
        if record.get("customType") == "session_exit" and exited is None:
            data = record.get("data") or {}
            exited = (
                "stopped" if data.get("kind") == "signal" else "ended",
                stamp(data.get("recordedAt") or record.get("timestamp")),
            )
    return exited


def _step(records: list[dict[str, Any]]) -> str | None:
    """The newest tool call, by omp's `intent` for it, else the newest text."""
    text = None
    for record in reversed(records):
        data = record.get("data") or {}
        if (
            record.get("customType") == "tool_execution_start"
            and data.get("toolName") not in _NOT_STEPS
        ):
            return one_line(
                data.get("intent") or titled(data.get("toolName") or "?", data.get("args"))
            )
        message = record.get("message") or {}
        if text is None and message.get("role") == "assistant":
            for block in reversed(message.get("content") or []):
                if (
                    isinstance(block, dict)
                    and block.get("type") == "text"
                    and str(block.get("text")).strip()
                ):
                    text = one_line(block["text"])
                    break
    return text
