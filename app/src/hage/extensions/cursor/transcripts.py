"""cursor-agent's JSONL transcript, the fallback read of a chat (#787).

`projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl` is a lossy view: user and
assistant text and `tool_use` blocks only. It has no tool results, no call ids and no record
times, so the reader synthesizes each call's end (a call is on disk only after it ended,
`docs/research/cursor-column.md` fact 3) with an empty result. The store (`store.py`) is the
full chat and is read first.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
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
    blocks,
    call_text,
    effect_of,
    part,
    raw_output_of,
    said_update,
    text_update,
    turn_end_update,
    whole,
)

# The tool names of the model, as the transcript writes them (and the store's names).
EFFECTS_BY_TOOL: dict[str, Effect] = {
    "Shell": RUN,
    "AwaitShell": RUN,
    "WriteShellStdin": RUN,
    "Read": READ,
    "Grep": READ,
    "Glob": READ,
    "Ls": READ,
    "ReadLints": READ,
    "SemSearch": READ,
    "ReadTodos": READ,
    "Write": whole("path"),
    "Edit": part("path"),
    "Delete": whole("path"),
    "WebFetch": FETCH,
    "Fetch": FETCH,
    "WebSearch": SEARCH,
}
TURN_END = {"success": "completed", "error": "error", "aborted": "interrupted"}
QUERY = re.compile(r"<user_query>\n?(.*?)\n?</user_query>", re.DOTALL)
TIMESTAMP = re.compile(
    r"<timestamp>\s*\w+, (\w{3}) (\d{1,2}), (\d{4}), (\d{1,2}):(\d{2}) (AM|PM) \(UTC([+-]\d{1,2})\)\s*</timestamp>"
)


def user_query(text: str) -> str:
    """The words the human typed: what `<user_query>` wraps, else the text itself."""
    match = QUERY.search(text)
    return (match.group(1) if match else TIMESTAMP.sub("", text)).strip()


def user_stamp(text: str) -> float | None:
    """The minute the transcript gives a user message, as epoch seconds."""
    match = TIMESTAMP.search(text)
    if not match:
        return None
    mon, day, year, hour, minute, ampm, offset = match.groups()
    when = datetime.strptime(f"{mon} {day} {year} {hour}:{minute} {ampm}", "%b %d %Y %I:%M %p")
    return when.replace(tzinfo=timezone(timedelta(hours=int(offset)))).timestamp()


def cursor_updates(record: dict[str, Any]) -> list[dict[str, Any]]:
    if record.get("type") == "turn_ended":
        status = record.get("status")
        return [turn_end_update(TURN_END.get(status, "inferred"), status)]
    out: list[dict[str, Any]] = []
    role = record.get("role")
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    for index, block in enumerate(blocks(content)):
        if block.get("type") == "text":
            out += _text(role, block.get("text") or "")
        elif block.get("type") == "tool_use":
            out += _tool(record, index, block)
    return out


# The first record's keys on cursor-agent 2026.12.04 and 2026.12.15 (2026-12-19).
TESTED_SHAPE = "message, role"


def first_shape(record: dict[str, Any]) -> tuple[bool, str]:
    """Whether a transcript's first record has a shape hage reads, and its keys for the doctor."""
    keys = ", ".join(sorted(record))
    if record.get("type") == "turn_ended":
        return "status" in record, keys
    return {"message", "role"} <= set(record), keys


# The store updates that read as transcript records, for the handoff reader.
RECORD_UPDATES = ("user_message_chunk", "agent_message_chunk", "tool_call", "turn_end")


def store_record(update: dict[str, Any]) -> dict[str, Any]:
    """The transcript record a store update reads as: `{record, said}`, the shape `read_records`
    gives. The inverse of `cursor_updates` for the kinds in `RECORD_UPDATES`."""
    kind = update.get("sessionUpdate")
    text = (update.get("content") or {}).get("text") or ""
    if kind == "user_message_chunk":
        content = [{"type": "text", "text": f"<user_query>\n{text}\n</user_query>"}]
        record = {"role": "user", "message": {"content": content}}
        return {"record": record, "said": update.get("provenance")}
    if kind == "agent_message_chunk":
        content = [{"type": "text", "text": text}]
        return {"record": {"role": "assistant", "message": {"content": content}}, "said": None}
    if kind == "tool_call":
        block = {"type": "tool_use", "name": update.get("title"), "input": update.get("rawInput")}
        record = {"role": "assistant", "message": {"content": [block]}}
        return {"record": record, "said": None}
    return {"record": {"type": "turn_ended"}, "said": None}


def _text(role: Any, text: str) -> list[dict[str, Any]]:
    if role == "user":
        body = user_query(text)
        if not body:
            return []
        stamp = user_stamp(text)
        update = said_update(body, "unknown")
        return [{**update, "_meta": {"timestamp": stamp}}] if stamp else [update]
    if role == "assistant" and text:
        return [text_update("agent_message_chunk", text)]
    return []


def _tool(record: dict[str, Any], index: int, block: dict[str, Any]) -> list[dict[str, Any]]:
    name, args = block.get("name") or "", block.get("input") or {}
    if name == "CallDynamicTool" and isinstance(args, dict):
        name, args = args.get("toolName") or name, args.get("arguments") or {}
    if not isinstance(args, dict):
        args = {}
    digest = hashlib.sha256(f"{json.dumps(record, sort_keys=True)}#{index}".encode())
    call_id = f"transcript-{digest.hexdigest()[:16]}"
    return [
        {
            "sessionUpdate": "tool_call",
            "toolCallId": call_id,
            "title": name,
            "status": "in_progress",
            "rawInput": args,
            **effect_of(EFFECTS_BY_TOOL, name, args),
        },
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "status": "completed",
            **raw_output_of(""),
        },
    ]


def cursor_records(entries: list[Entry]) -> Iterator[Item]:
    """The handoff reader: the transcript's user and assistant text and its calls."""
    for record, said_by in entries:
        if record.get("type") == "turn_ended":
            continue
        role = record.get("role")
        for block in blocks((record.get("message") or {}).get("content")):
            kind = block.get("type")
            if kind == "text" and role == "user" and said_by not in NOT_SAID:
                body = user_query(block.get("text") or "")
                if body:
                    yield "user", body
            elif kind == "text" and role == "assistant":
                yield "assistant", block.get("text") or ""
            elif kind == "tool_use":
                yield "calls", call_text(block.get("name"), block.get("input"))
