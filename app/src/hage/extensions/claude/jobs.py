"""A claude session's background jobs, read from its main transcript (#371) and its subagents'
transcripts (#410).

A Bash call's `tool_result` record carries `toolUseResult.backgroundTaskId` when the command
runs on in the background: asked (`run_in_background`), or moved by claude (past its timeout:
`timedOutAfterMs`; or so that a message can reach the model: `backgroundedToDeliverMessage`).
That key decides; only a result with no `toolUseResult` (a subagent's, 2.1.293) is read from its
text, where claude's own notice comes last. The end is a `<task-notification>` with that task
id; a `TaskStop` on it gives only its own result. A background subagent's notification has an id
no Bash call gave, so it is not a job.
Measured on 2.1.285 and 2.1.293, 2026-10-30.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, blocks, job_row, one_line, stamp, subagent_jobs

from . import subagents as claude_subagents
from .subagents import STATES

_NOTE = re.compile(r"<task-notification>(.*?)</task-notification>", re.S)
_TAG = re.compile(r"<(task-id|status|summary)>(.*?)</\1>", re.S)
_EXIT = re.compile(r"exit code (-?\d+)")
_OUTPUT = re.compile(r"Output is being written to: (\S+?\.output)")
# claude writes its notice after any stdout so far, so it starts a line, not the text (#823).
_ID = re.compile(
    r"^Command (?:running in background with ID: (\w+)|.*?moved to the background \(ID: (\w+)\))",
    re.M,
)
_STOPS = {"TaskStop": "task_id", "KillShell": "shell_id"}
# A subagent's Bash result can have no `toolUseResult` (2.1.293): its text names the job.
_WANTED = (
    '"Bash"',
    "TaskStop",
    "KillShell",
    "backgroundTaskId",
    "<task-notification>",
    "stopped task",
    "in background with ID: ",
    "background (ID: ",
)
_STOPPED_WITH_SUBAGENT = "claude stops a subagent's job at the subagent's end"


def background_jobs(transcript: str | None) -> list[dict[str, Any]]:
    """The session's own jobs, then each subagent's (#410). Every level of subagent has its
    file in the same `subagents/` folder."""
    if not transcript:
        return []
    main: _Jobs = _fold.read(transcript)
    folder = Path(transcript).with_suffix("") / "subagents"
    subagents = [
        (sub, folder / f"agent-{sub['id']}.jsonl") for sub in claude_subagents.subagents(transcript)
    ]
    return [_row(job, main) for job in main.jobs.values()] + subagent_jobs(
        subagents, lambda sub, path: _subagent_rows(sub, path, main)
    )


def _subagent_rows(sub: dict[str, Any], path: Path, main: _Jobs) -> list[dict[str, Any]]:
    """claude writes a subagent's job end in the subagent's file and in the main transcript.
    At the subagent's final response claude ends its jobs and writes no end (2.1.293)."""
    own_file: _Jobs = _fold.read(path)
    rows = [_row(job, own_file, main) for job in own_file.jobs.values()]
    if sub["state"] == "running":
        return rows
    return [
        {**row, "state": "stopped", "endedAt": sub["endedAt"], "note": _STOPPED_WITH_SUBAGENT}
        if row["state"] == "running"
        else row
        for row in rows
    ]


class _Jobs:
    def __init__(self) -> None:
        self.calls: dict[str, tuple[dict[str, Any], float | None]] = {}
        self.stop_calls: dict[str, str] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.ends: dict[str, tuple[str, int | None, float | None]] = {}
        self.stopped: dict[str, float | None] = {}


def _blocks(record: dict[str, Any]) -> list[dict[str, Any]]:
    content = (record.get("message") or {}).get("content")
    return blocks(content) if isinstance(content, list) else []


def _take(record: dict[str, Any], found: _Jobs) -> None:
    at = stamp(record.get("timestamp"))
    kind = record.get("type")
    if kind == "assistant":
        for block in _blocks(record):
            if block.get("type") != "tool_use" or not isinstance(block.get("input"), dict):
                continue
            if block.get("name") == "Bash":
                found.calls[block.get("id")] = (block["input"], at)
            elif block.get("name") in _STOPS:
                task = block["input"].get(_STOPS[block["name"]])
                if isinstance(task, str):
                    found.stop_calls[block.get("id")] = task
    elif kind == "user":
        _take_results(record, at, found)
    for text in _texts(record):
        for body in _NOTE.findall(text):
            tags = dict(_TAG.findall(body))
            task = tags.get("task-id")
            if task and task not in found.ends:
                code = _EXIT.search(tags.get("summary", ""))
                found.ends[task] = (
                    STATES.get(tags.get("status", ""), "ended"),
                    int(code.group(1)) if code else None,
                    at,
                )


def _take_results(record: dict[str, Any], at: float | None, found: _Jobs) -> None:
    outcome = record.get("toolUseResult")
    for block in _blocks(record):
        if block.get("type") != "tool_result":
            continue
        call_id = block.get("tool_use_id")
        if call_id in found.stop_calls:
            if not block.get("is_error"):
                found.stopped.setdefault(found.stop_calls[call_id], at)
            continue
        if call_id not in found.calls:
            continue
        raw, started_at = found.calls[call_id]
        text = _text_of(block.get("content"))
        notice = 0
        if "toolUseResult" in record:
            task = outcome.get("backgroundTaskId") if isinstance(outcome, dict) else None
        else:
            named = list(_ID.finditer(text))
            task = named and (named[-1].group(1) or named[-1].group(2))
            notice = named[-1].start() if named else 0
        if not isinstance(task, str) or not task:
            continue
        command = str(raw.get("command") or "")
        output = (_OUTPUT.findall(text, notice) or [None])[-1]
        found.jobs[task] = {
            "id": task,
            "toolUseId": call_id,
            "label": one_line(raw.get("description") or command),
            "command": command,
            "how": "asked" if raw.get("run_in_background") else "moved",
            "output": output,
            "startedAt": started_at if started_at is not None else at,
        }


def _row(job: dict[str, Any], started_in: _Jobs, also_ends: _Jobs | None = None) -> dict[str, Any]:
    """The end is in the file the job started in, else in `also_ends` (the main transcript,
    for a subagent's job)."""
    task = job["id"]
    files = [started_in, also_ends] if also_ends else [started_in]
    end = next((f.ends[task] for f in files if task in f.ends), ("running", None, None))
    state, code, ended_at = end
    stop = next((f for f in files if task in f.stopped), None)
    if state == "running" and stop:
        state, ended_at = "stopped", stop.stopped[task]
    return job_row(job, state, code, ended_at, job["output"])


def _texts(record: dict[str, Any]) -> list[str]:
    """Where a notification is written: a queued operation, a user message, an attachment."""
    out = [record.get("content")]
    attachment = record.get("attachment")
    if isinstance(attachment, dict):
        out.append(attachment.get("prompt"))
    if record.get("type") == "user":
        content = (record.get("message") or {}).get("content")
        out.append(content)
        out.extend(b.get("text") for b in _blocks(record) if b.get("type") == "text")
    return [t for t in out if isinstance(t, str) and "<task-notification>" in t]


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


_fold = Folded(_Jobs, _take, lambda line: any(word in line for word in _WANTED))
