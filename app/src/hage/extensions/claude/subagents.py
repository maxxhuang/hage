"""A claude session's subagents, read from disk (#217, #222).

Each subagent has `<transcript>/subagents/agent-<id>.meta.json` (the `Agent` call's
`toolUseId`, its type, description and `requestShape`) and its own records in
`agent-<id>.jsonl`. A background subagent ends with a `<task-notification>` in the main
transcript; a foreground one with its `Agent` call's `tool_result` (measured, 2.1.293).
A `SendMessage` to an ended subagent resumes it (`toolUseResult.resumedAgentId`); its next
notification names the `SendMessage` call, so a resumed subagent's end is found by
`<task-id>`, its own id (2.1.293). Claude can write a conversation's records again, with their
old timestamps and without the queue operations: a resume older than the end it follows is one.
A new claude process notifies, by `<task-id>` alone, the background subagents of the one that
exited. A subagent's own subagents died with it too but are not named; one that wrote nothing
since is stopped.
A subagent's own subagent is in the same folder, with `parentAgentId` and `spawnDepth`; a
foreground one's `tool_result` is only in its parent's `agent-<parent>.jsonl` (2.1.285, #253).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from hage.agent_api import (
    Folded,
    by_stat,
    described,
    first_time,
    head_and_tail,
    one_line,
    read_json,
    stamp,
    titled,
)

_NOTIFICATION = re.compile(r"<task-notification>(.*?)(?=<task-notification>|$)", re.S)
_TASK = re.compile(r"<task-id>([^<]+)</task-id>")
_TOOL_USE = re.compile(r"<tool-use-id>([^<]+)</tool-use-id>")
_STATUS = re.compile(r"<status>([^<]+)</status>")
_RESTARTED = "before the previous session ended"
STATES = {
    "completed": "done",
    "failed": "failed",
    "killed": "stopped",
    "stopped": "stopped",
    "running": "running",
}
_INTERRUPTED = "[Request interrupted by user"
# The call that hands a background subagent's report to its caller: its end, not a step.
_NOT_STEPS = {"SubagentHandback"}


def subagents(transcript: str | None) -> list[dict[str, Any]]:
    if not transcript:
        return []
    main = Path(transcript)
    folder = main.with_suffix("") / "subagents"
    metas = sorted(folder.glob("agent-*.meta.json"))
    if not metas:
        return []
    ends = _main.read(main)
    return [_subagent(path, _meta(path), ends) for path in metas]


# A meta file is written once, when the subagent starts: read it again only when it changed.
_stored_meta = by_stat(read_json)


def _meta(path: Path) -> dict[str, Any]:
    return copy.deepcopy(_stored_meta(path))


def transcripts(transcript: str) -> list[str]:
    return [
        str(path) for path in (Path(transcript).with_suffix("") / "subagents").glob("agent-*.jsonl")
    ]


def _ends_for(path: Path, meta: dict[str, Any], main: _Ends) -> _Ends:
    parent = meta.get("parentAgentId")
    if not isinstance(parent, str):
        return main
    own = _main.read(path.with_name(f"agent-{parent}.jsonl"))
    both = _Ends()
    for ends in (own, main):
        both.notified.update(ends.notified)
        both.results.update(ends.results)
        both.launched |= ends.launched
        both.latest.update(ends.latest)
        both.resumed.update(ends.resumed)
        if ends.restarted is not None and not _before(ends.restarted, both.restarted):
            both.restarted = ends.restarted
    return both


def _subagent(path: Path, meta: dict[str, Any], main: _Ends) -> dict[str, Any]:
    agent_id = path.name.removeprefix("agent-").removesuffix(".meta.json")
    ends = _ends_for(path, meta, main)
    parent = meta.get("parentAgentId") if isinstance(meta.get("parentAgentId"), str) else None
    depth = meta.get("spawnDepth")
    found = described(agent_id, None, meta)
    tool_use = meta.get("toolUseId")
    if found["background"] is None:
        found["background"] = tool_use in ends.launched
    if found["background"]:
        state, ended_at = ends.notified.get(tool_use, ("running", None))
    else:
        state, ended_at = ends.results.get(tool_use, ("running", None))
    state, ended_at = ends.latest.get(agent_id, (state, ended_at))
    started_at, last_at, step = _steps(path.with_name(f"agent-{agent_id}.jsonl"))
    seen = max((t for t in (last_at, ends.resumed.get(agent_id)) if t is not None), default=None)
    if state == "running" and _before(seen, ends.restarted):
        state, ended_at = "stopped", ends.restarted
    return {
        "id": agent_id,
        "toolUseId": tool_use,
        "type": found["type"],
        "description": found["description"],
        "background": found["background"],
        "state": state,
        "lastStep": step,
        "startedAt": started_at,
        "endedAt": ended_at,
        "lastAt": last_at,
        "parentId": parent,
        "depth": depth if isinstance(depth, int) else 2 if parent else 1,
    }


class _Ends:
    def __init__(self) -> None:
        self.notified: dict[str, tuple[str, float | None]] = {}
        self.results: dict[str, tuple[str, float | None]] = {}
        self.launched: set[str] = set()
        # By agent id, the newest notification or resume.
        self.latest: dict[str, tuple[str, float | None]] = {}
        self.resumed: dict[str, float | None] = {}
        self.restarted: float | None = None


def _take(record: dict[str, Any], ends: _Ends) -> None:
    at = _at(record)
    content = record.get("content")
    if (
        record.get("type") == "queue-operation"
        and record.get("operation") == "enqueue"
        and isinstance(content, str)
    ):
        for notice in _NOTIFICATION.findall(content):
            _take_notice(notice, at, ends)
    if record.get("type") == "user":
        _take_results(record, at, ends)


def _take_notice(notice: str, at: float | None, ends: _Ends) -> None:
    status = _STATUS.search(notice)
    if status is None:
        return
    end = (STATES.get(status.group(1), "ended"), at)
    tool_use = _TOOL_USE.search(notice)
    if tool_use:
        ends.notified[tool_use.group(1)] = end
    for task in _TASK.findall(notice):
        ends.latest[task] = end
    if _RESTARTED in notice and at is not None:
        ends.restarted = at


def _before(earlier: float | None, later: float | None) -> bool:
    return earlier is not None and later is not None and earlier < later


_main = Folded(_Ends, _take, lambda line: "<task-notification>" in line or '"tool_result"' in line)


def _take_results(record: dict[str, Any], at: float | None, ends: _Ends) -> None:
    blocks = (record.get("message") or {}).get("content")
    outcome = record.get("toolUseResult")
    for block in blocks if isinstance(blocks, list) else []:
        if not (isinstance(block, dict) and block.get("type") == "tool_result"):
            continue
        tool_use = block.get("tool_use_id")
        if isinstance(outcome, dict) and isinstance(outcome.get("resumedAgentId"), str):
            agent_id = outcome["resumedAgentId"]
            if not _before(at, ends.latest.get(agent_id, ("running", None))[1]):
                ends.latest[agent_id] = ("running", None)
                ends.resumed[agent_id] = at
        elif isinstance(outcome, dict) and outcome.get("isAsync"):
            ends.launched.add(tool_use)
        elif block.get("is_error"):
            cut = _INTERRUPTED in json.dumps(block.get("content"))
            ends.results[tool_use] = ("stopped" if cut else "failed", at)
        else:
            ends.results[tool_use] = ("done", at)


@by_stat
def _steps(own: Path) -> tuple[float | None, float | None, str | None]:
    """When the subagent started and last wrote, and its newest tool call, else its newest
    text."""
    found = head_and_tail(own)
    if found is None:
        return None, None, None
    head, tail = found
    started_at = first_time(head)
    last_at = first_time(tail[::-1])
    text = None
    for record in reversed(tail):
        if record.get("type") != "assistant":
            continue
        blocks = (record.get("message") or {}).get("content")
        for block in reversed(blocks if isinstance(blocks, list) else []):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") not in _NOT_STEPS:
                return (
                    started_at,
                    last_at,
                    one_line(titled(block.get("name") or "?", block.get("input"))),
                )
            if text is None and block.get("type") == "text" and str(block.get("text")).strip():
                text = one_line(block["text"])
    return started_at, last_at, text


def _at(record: dict[str, Any]) -> float | None:
    return stamp(record.get("timestamp"))
