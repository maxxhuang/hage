from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from hage.agent_api import (
    FETCH,
    NOT_SAID,
    READ,
    RUN,
    SEARCH,
    Effect,
    Entry,
    Item,
    call_text,
    compaction_update,
    effect_of,
    part,
    raw_output_of,
    said_update,
    text_update,
    turn_end_update,
    whole,
)

EFFECTS_BY_TOOL: dict[str, Effect] = {
    "shell": RUN,
    "read": READ,
    "glob": READ,
    "grep": READ,
    "write": whole("path"),
    "edit": part("path"),
    "patch": part("path"),
    "webfetch": FETCH,
    "websearch": SEARCH,
}
TURN_END = {"succeeded": "completed", "failed": "error"}
TOOL_PLACES = 2
LABEL_CHARS = 1000


@dataclass(frozen=True)
class Message:
    id: str
    type: str
    seq: int
    created_ms: int
    updated_ms: int
    data: dict[str, Any]


@dataclass(frozen=True)
class Part:
    ordinal: int
    type: str
    call_id: str | None
    created_ms: int
    updated_ms: int
    data: dict[str, Any]


def session_title(title: Any) -> str | None:
    return title.strip() if isinstance(title, str) and title.strip() else None


def message_updates(message: Message, parts: list[Part]) -> list[tuple[int, dict[str, Any]]]:
    data = message.data
    stamp = _seconds((data.get("time") or {}).get("created") or message.created_ms)
    text = data.get("text")
    if message.type == "user" and isinstance(text, str) and text.strip():
        return [(0, _stamped(said_update(text, "human"), stamp))]
    if message.type == "synthetic" and isinstance(text, str) and text.strip():
        source = (data.get("metadata") or {}).get("source")
        if source == "automation":
            return [(0, _record_stamped(said_update(text, "scheduled"), stamp, message.id))]
        provenance = "subagent" if source == "subagent" else "injected"
        return [(0, _stamped(said_update(text, provenance), stamp))]
    if message.type == "idle":
        outcome = data.get("outcome")
        reason = TURN_END.get(outcome, "inferred")
        return [(0, _stamped(turn_end_update(reason, outcome), stamp))]
    if message.type == "compaction" and data.get("status") == "completed":
        return [(0, _stamped(compaction_update(data.get("summary")), stamp))]
    if message.type == "assistant":
        return [u for p in parts for u in _part_updates(message, p)]
    return []


def _part_updates(message: Message, p: Part) -> list[tuple[int, dict[str, Any]]]:
    place = p.ordinal * TOOL_PLACES
    stamp = _seconds(p.created_ms)
    if p.type in ("text", "reasoning"):
        text = p.data.get("text")
        if not isinstance(text, str) or not text:
            return []
        kind = "agent_message_chunk" if p.type == "text" else "agent_thought_chunk"
        return [(place, _stamped(text_update(kind, text), stamp))]
    if p.type != "tool":
        return []
    state = p.data.get("state") if isinstance(p.data.get("state"), dict) else {}
    name = p.data.get("name") or ""
    args = state.get("input") if isinstance(state.get("input"), dict) else {}
    call_id = p.call_id or p.data.get("id") or f"{message.id}:{p.ordinal}"
    times = state.get("time") if isinstance(state.get("time"), dict) else {}
    start = {
        "sessionUpdate": "tool_call",
        "toolCallId": call_id,
        "title": name,
        "status": "in_progress",
        "rawInput": args,
        **effect_of(EFFECTS_BY_TOOL, name, args),
    }
    found = [(place, _stamped(start, _seconds(times.get("created") or p.created_ms)))]
    status = state.get("status")
    if status in ("completed", "error"):
        end = {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "status": "completed" if status == "completed" else "failed",
            **raw_output_of(_output(state)),
        }
        found.append((place + 1, _stamped(end, _seconds(times.get("completed") or p.updated_ms))))
    return found


def _output(state: dict[str, Any]) -> Any:
    content = state.get("content")
    if content:
        return content
    error = state.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    return message if isinstance(message, str) else ""


def _seconds(ms: Any) -> float | None:
    return ms / 1000 if isinstance(ms, int | float) and ms else None


def _stamped(update: dict[str, Any], stamp: float | None) -> dict[str, Any]:
    return update if stamp is None else {**update, "_meta": {"timestamp": stamp}}


def _record_stamped(update: dict[str, Any], stamp: float | None, record_id: str) -> dict[str, Any]:
    """An automation fire carries its message id: the fire's turn links to it (#1111)."""
    meta = {"recordId": record_id} if stamp is None else {"timestamp": stamp, "recordId": record_id}
    return {**update, "_meta": meta}


def opencode_records(entries: list[Entry]) -> Iterator[Item]:
    for update, said_by in entries:
        kind = update.get("sessionUpdate")
        text = (update.get("content") or {}).get("text") or ""
        if kind == "user_message_chunk" and said_by not in NOT_SAID and text.strip():
            yield "user", text
        elif kind == "agent_message_chunk" and text.strip():
            yield "assistant", text
        elif kind == "tool_call":
            yield "calls", call_text(update.get("title"), update.get("rawInput"))
        elif kind == "tool_call_update" and update.get("rawOutput"):
            yield "result", update["rawOutput"]
        elif kind == "compaction" and text.strip():
            yield "summary", text


RECORD_UPDATES = (
    "user_message_chunk",
    "agent_message_chunk",
    "tool_call",
    "tool_call_update",
    "compaction",
)


def store_record(update: dict[str, Any]) -> dict[str, Any]:
    return {"record": update, "said": update.get("provenance")}
