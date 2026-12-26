"""agy's transcript records as normalized updates."""

from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from hage.agent_api import (
    FETCH,
    READ,
    RUN,
    SEARCH,
    Effect,
    Entry,
    Found,
    Item,
    call_text,
    compaction_update,
    effect_of,
    format_marker,
    part,
    raw_output_of,
    said_update,
    text_update,
    turn_end_update,
    whole,
)

from . import summaries as agy_summaries

AGY_LAYOUT = ("brain", "*", ".system_generated", "logs", "transcript.jsonl")
# agy 1.6.0 and 1.6.1 (measured 2026-12-19): the first record of a transcript.
TRANSCRIPT_KEYS = ("step_index", "type", "source", "status", "created_at")
_AGY_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
# The text of a cron schedule's last message (its maximum reached), not a fire.
SCHEDULE_END = "completed after reaching its maximum"
# A message from `system`: a resumed process stopped the earlier one's tasks and schedules.
RESTART_NOTICE = (
    "[Notice] All your subagents and background tasks have been stopped due to server restart"
)
_SYSTEM_SENDER = re.compile(r"\bsender=(\S+)")
_agy_workspaces: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}
_AGY_EFFECTS: dict[str, Effect] = {
    "write_to_file": whole("TargetFile"),
    "replace_file_content": part("TargetFile"),
    "multi_replace_file_content": part("TargetFile"),
    "write_file": whole("Path"),
    "edit_file": part("Path"),
    "read_file": READ,
    "view_file": READ,
    "view_file_outline": READ,
    "view_code_item": READ,
    "list_dir": READ,
    "grep_search": READ,
    "find_by_name": READ,
    "codebase_search": READ,
    "run_command": RUN,
    "command_status": RUN,
    "send_command_input": RUN,
    "read_url_content": FETCH,
    "view_content_chunk": FETCH,
    "search_web": SEARCH,
}


def agy_identity(path: str) -> tuple[str | None, str | None]:
    """No record names the conversation or its cwd. The id is the `brain/<id>` directory,
    which agy itself names; the cwd is the `workspace` that `history.jsonl` logs with it,
    else the first workspace agy's own summary lists (a `-p` run writes no history)."""
    parts = Path(path).parts
    if len(parts) < len(AGY_LAYOUT) + 1 or not all(
        fnmatch.fnmatch(p, want)
        for p, want in zip(parts[-len(AGY_LAYOUT) :], AGY_LAYOUT, strict=True)
    ):
        return None, None
    conversation_id = parts[-4]
    home = Path(*parts[: -len(AGY_LAYOUT)])
    return conversation_id, agy_cwd(str(home), conversation_id)


def agy_cwd(home: str, conversation_id: str) -> str | None:
    logged = agy_workspaces(os.path.join(home, "history.jsonl")).get(conversation_id)
    if logged:
        return logged
    summary = agy_summaries.read(home).get(conversation_id)
    return summary.cwd or None if summary else None


def agy_workspaces(history: str) -> dict[str, str]:
    """conversationId to workspace, newest entry winning. Cached on the file's stat."""
    try:
        st = os.stat(history)
    except OSError:
        return {}
    key = (st.st_ino, st.st_size)
    cached = _agy_workspaces.get(history)
    if cached and cached[0] == key:
        return cached[1]
    found: dict[str, str] = {}
    with open(history, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("conversationId") and entry.get("workspace"):
                found[entry["conversationId"]] = entry["workspace"]
    _agy_workspaces[history] = (key, found)
    return found


def agy_updates(
    record: dict[str, Any], scheduled: frozenset[str] = frozenset()
) -> list[dict[str, Any]]:
    """Tool calls carry no id. Measured on 10,195 calls: call `i` of the planner step `s`
    gets its result at step `s + 1 + i`, so the result's step index is the call's id.

    `scheduled`: the task ids of the transcript's `schedule` calls. A message from one of
    them is a fire, and starts a scheduled turn that names its step (`recordId`)."""
    kind = record.get("type")
    step = record.get("step_index")
    out: list[dict[str, Any]] = []

    if kind == "USER_INPUT":
        content = record.get("content") or ""
        request = _AGY_REQUEST.search(content)
        source = "human" if record.get("source") == "USER_EXPLICIT" else "unknown"
        out.append(said_update(request.group(1) if request else content, source))

    elif kind == "SYSTEM_MESSAGE" and record.get("content") and _is_fire(record, scheduled):
        fire = said_update(record["content"], "scheduled")
        if isinstance(step, int):
            fire["_meta"] = {"recordId": str(step)}
        out.append(fire)

    elif kind in ("SYSTEM_MESSAGE", "EPHEMERAL_MESSAGE") and record.get("content"):
        # SYSTEM_MESSAGE: a background task is done. EPHEMERAL_MESSAGE: plugin and hook text.
        source = "follow-up" if kind == "SYSTEM_MESSAGE" else "injected"
        out.append(said_update(record["content"], source))

    elif kind == "CHECKPOINT":
        out.append(compaction_update(record.get("content")))

    elif kind == "PLANNER_RESPONSE":
        if record.get("thinking"):
            out.append(text_update("agent_thought_chunk", record["thinking"]))
        if record.get("content"):
            out.append(text_update("agent_message_chunk", record["content"]))
        for i, call in enumerate(record.get("tool_calls") or []):
            args = {k: agy_arg(v) for k, v in (call.get("args") or {}).items()}
            out.append(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": f"{step + 1 + i}" if isinstance(step, int) else None,
                    "title": call.get("name"),
                    "status": "pending",
                    "rawInput": args,
                    **effect_of(_AGY_EFFECTS, call.get("name"), args),
                }
            )
        if not record.get("tool_calls"):
            # agy writes no turn end; this is the nearest record (#90 §agy 2).
            out.append(turn_end_update("inferred"))

    elif kind == "GENERIC" and isinstance(step, int):
        # RUNNING is a tool agy moved to the background: the turn goes on without it.
        out.append(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": f"{step}",
                "status": "failed" if record.get("status") in ("ERROR", "INVALID") else "completed",
                **raw_output_of(record.get("content")),
            }
        )

    return _created_at(record, out)


def agy_stream_updates(step: dict[str, Any], started: set[int]) -> list[dict[str, Any]]:
    """One live `-p` stream-json `step_update`. `started` holds the tool steps already
    announced, so a step's first event opens its call and its `DONE` closes it.

    User input is not echoed, as over ACP; it is in the transcript."""
    kind, index = step.get("step_type"), step.get("step_index")
    if kind == "agent_response" and step.get("text_delta"):
        return [text_update("agent_message_chunk", step["text_delta"])]
    if kind != "tool" or not isinstance(index, int):
        return []
    info = step.get("tool_info") or {}
    out: list[dict[str, Any]] = []
    if index not in started:
        started.add(index)
        params = info.get("parameters")
        out.append(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": f"{index}",
                "title": step.get("tool_name") or info.get("name"),
                "status": "in_progress",
                "rawInput": {k: agy_arg(v) for k, v in params.items()}
                if isinstance(params, dict)
                else params,
            }
        )
    if step.get("state") == "DONE":
        out.append(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": f"{index}",
                "status": "completed",
                "rawOutput": info.get("output"),
            }
        )
    return out


def agy_arg(value: Any) -> Any:
    """Each argument value is itself JSON text: `"CommandLine": "\\"pytest -q\\""`."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def system_sender(record: dict[str, Any]) -> str:
    """A SYSTEM_MESSAGE's sender task. agy 1.5.19 has no top-level key: it is in the content."""
    if record.get("sender"):
        return str(record["sender"])
    found = _SYSTEM_SENDER.search(str(record.get("content") or ""))
    return found.group(1) if found else ""


def _is_fire(record: dict[str, Any], scheduled: frozenset[str]) -> bool:
    """A schedule's fire, not its end: a cron that reached its maximum says so, and that
    notice is the last message from its task."""
    return system_sender(record) in scheduled and SCHEDULE_END not in str(record.get("content"))


def _created_at(record: dict[str, Any], updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """agy stamps `created_at`, not `timestamp`, so `_stamped` leaves it to the normalizer."""
    stamp = record.get("created_at")
    if not isinstance(stamp, str):
        return updates
    try:
        at = datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return updates
    return [{**u, "_meta": {**(u.get("_meta") or {}), "timestamp": at}} for u in updates]


def agy_records(entries: list[Entry]) -> Iterator[Item]:
    """The handoff reader: agy writes one flat list, with no branches to follow."""
    for r, _ in entries:
        kind = r.get("type")
        content = r.get("content") or ""
        if kind == "CHECKPOINT":
            yield "summary", content
        elif kind == "USER_INPUT":
            if "<USER_REQUEST>" in content:
                content = content.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0]
            yield "user", content.strip()
        elif kind == "PLANNER_RESPONSE":
            if content:
                yield "assistant", content
            calls = [call_text(c.get("name"), c.get("args")) for c in r.get("tool_calls") or []]
            if calls:
                yield "calls", "; ".join(calls)
        elif kind == "GENERIC" and content:
            yield "result", content


def first_record_format(home: str) -> Found:
    """The newest transcript's first record against TRANSCRIPT_KEYS. Doctor only: a miss
    warns and the reader reads on."""
    looked_for = "keys of the newest transcript's first record"
    pattern = os.path.join(glob.escape(os.path.expanduser(home)), *AGY_LAYOUT)
    try:
        newest = max(glob.iglob(pattern), key=os.path.getmtime, default=None)
        if newest is None:
            return Found("ok", looked_for, "no file yet")
        with open(newest, encoding="utf-8", errors="replace") as fh:
            first = json.loads(fh.readline() or "null")
    except (OSError, ValueError) as exc:
        return Found("unknown", looked_for, "unreadable", reason=str(exc))
    if not isinstance(first, dict):
        return format_marker(looked_for, None, ", ".join(TRANSCRIPT_KEYS), False)
    missing = [key for key in TRANSCRIPT_KEYS if key not in first]
    found = "no " + ", ".join(missing) if missing else ", ".join(TRANSCRIPT_KEYS)
    return format_marker(looked_for, found, ", ".join(TRANSCRIPT_KEYS), not missing)
