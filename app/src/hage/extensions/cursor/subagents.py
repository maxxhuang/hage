"""cursor-agent's subagents, read from the parent chat's store (#791).

The parent's `Task` call (typed call 19) names its child in its result: the child's chat id.
The child has its own store (`chats/<md5>/<child>/store.db`, no `meta.json`) that names its parent
and its type in `subagentInfo`. Cursor writes a call only when it ends, so a subagent that still
runs has no call yet; the parent's root `16 subagent_states` names the children it has. Measured on
cursor-agent 2026.11.22-e9042b2 (`docs/research/cursor-column.md` §9).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hage.agent_api import one_line, titled

from .store import (
    ROOT_SUBAGENTS,
    TOOL_DONE,
    TOOL_ID,
    TOOL_STARTED,
    TOOL_TASK,
    Store,
    StoreFormatError,
    calls_of,
    chat_updates,
    ms_to_s,
    turns,
)

Row = dict[str, Any]


def subagent_rows(store: Store, path_of: Callable[[str], str | None]) -> list[Row]:
    """The subagents a chat started, with each child's last step and times, oldest first."""
    root = store.root()
    rows: dict[str, Row] = {}
    for agent in turns(store, root):
        for call in calls_of(store, agent):
            task = call.message(TOOL_TASK)
            result = task.message(2) if task else None
            success = result.message(1) if result else None
            child = success.text(2) if success else None
            if task is None or not child:
                continue
            args = task.message(1)
            rows[child] = _row(
                child,
                call.text(TOOL_ID),
                args.text(1) if args else None,
                ms_to_s(call.varint(TOOL_STARTED)),
                ms_to_s(call.varint(TOOL_DONE)),
                done=True,
            )
    for entry in root.messages(ROOT_SUBAGENTS):
        child = entry.text(1)
        if child and child not in rows:
            state = entry.message(2)
            started = ms_to_s(state.varint(2)) if state else None
            rows[child] = _row(child, None, None, started, None, done=False)
    found = [_read(row, path_of) for row in rows.values()]
    return sorted(found, key=lambda row: row["startedAt"] or 0)


def _row(
    child: str,
    call_id: str | None,
    description: str | None,
    started: float | None,
    ended: float | None,
    *,
    done: bool,
) -> Row:
    """The row of one subagent. Cursor records no end but a finished call: an unfinished one is
    `ended`, as its agent does not record how it went."""
    return {
        "id": child,
        "toolUseId": call_id,
        "type": None,
        "description": description,
        "background": None,
        "state": "done" if done else "ended",
        "lastStep": None,
        "startedAt": started,
        "endedAt": ended,
        "lastAt": None,
    }


def _read(row: Row, path_of: Callable[[str], str | None]) -> Row:
    """The child's type, last step and last time, from its own store."""
    path = path_of(row["id"])
    if path is None:
        return row
    try:
        updates = chat_updates(path, row["id"])
        with Store(path) as store:
            info = store.meta().get("subagentInfo")
    except StoreFormatError:
        return row
    if isinstance(info, dict) and isinstance(info.get("typeName"), str):
        row["type"] = info["typeName"]
    steps = [u for u in updates if u["sessionUpdate"] in ("tool_call", "agent_message_chunk")]
    if steps:
        last = steps[-1]
        if last["sessionUpdate"] == "tool_call":
            row["lastStep"] = titled(last["title"], last.get("rawInput"))
        else:
            row["lastStep"] = one_line(last["content"]["text"])
    stamps = [(u.get("_meta") or {}).get("timestamp") for u in updates]
    stamps = [s for s in stamps if isinstance(s, int | float)]
    if stamps:
        row["lastAt"] = stamps[-1]
        if row["startedAt"] is None:
            row["startedAt"] = stamps[0]
    return row
