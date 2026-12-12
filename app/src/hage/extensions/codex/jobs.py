"""A codex thread's background jobs ("background terminals"), read from its rollout (#395).

An `exec_command` past its `yield_time_ms` returns while the command runs on, with a
`session_id` that `write_stdin` polls: always moved, by codex's wait limit. In code mode (0.164.0)
the model's `exec` script calls `tools.exec_command`, and each result is a JSON chunk with
`session_id` (running) or `exit_code`; older rollouts have a `function_call` whose text result
has the header line "Process running with session ID N". The end is an `item_completed`
`CommandExecution` with that `process_id` (exit code -1: codex killed it, as at the end of
`codex exec`). A thread with `history_mode: legacy` gets no `CommandExecution`, and neither does
an older rollout. In both, the end is the `write_stdin` result with the exit code (a chunk, or
the header line "Process exited with code N"). An end after a `write_stdin` that sent Ctrl-C to
the job is stopped. Measured on 0.164.0, 2026-10-31.

A script that starts commands in parallel returns when the last of them yields, so a job that
ends before that has its `CommandExecution` before the result that starts it (2026-11-12). Such
an end is kept, and ends the job when it starts, if the command started after the script call.

A subagent's rollout starts with a copy of its parent's history (#410): a job that starts
before the child's own records is the parent's, and is not read again here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, NamedTuple

from hage.agent_api import Folded, call_arguments, job_row, one_line, stamp

from .subagents import own_records_from

_RUNNING = re.compile(r"^Process running with session ID (\d+)$", re.M)
_EXITED = re.compile(r"^Process exited with code (-?\d+)$", re.M)
_SCRIPT_CALL = re.compile(r"tools\.(exec_command|write_stdin)\(")
_SCRIPT_SESSION = re.compile(r"""["']?\bsession_id["']?\s*:\s*(\d+)""")
_CTRL_C = "\x03"
_KILLED = -1


class _Call(NamedTuple):
    tool: str | None = None
    command: str | None = None
    session: str | None = None
    chars: str | None = None


class _Jobs:
    def __init__(self) -> None:
        self.calls: dict[Any, tuple[list[_Call], float | None]] = {}
        self.jobs: list[dict[str, Any]] = []
        self.open: dict[str, dict[str, Any]] = {}
        self.early: dict[str, tuple[dict[str, Any], dict[str, Any], float | None]] = {}


def background_jobs(transcript: str | None) -> list[dict[str, Any]]:
    if not transcript:
        return []
    found: _Jobs = _main.read(transcript)
    first = own_records_from(Path(transcript))
    return [
        _row(job)
        for job in found.jobs
        if not isinstance(job["ordinal"], int) or job["ordinal"] >= first
    ]


def _take(record: dict[str, Any], found: _Jobs) -> None:
    payload = record.get("payload") or {}
    kind = payload.get("type")
    at = stamp(record.get("timestamp"))
    ordinal = record.get("ordinal") if isinstance(record.get("ordinal"), int) else None
    if kind == "function_call":
        args = call_arguments(payload)
        session = args.get("session_id")
        _take_calls(
            payload.get("call_id"),
            [
                _Call(
                    payload.get("name"),
                    args.get("cmd"),
                    None if session is None else str(session),
                    args.get("chars"),
                )
            ],
            at,
            found,
        )
    elif kind == "custom_tool_call" and payload.get("name") == "exec":
        _take_calls(payload.get("call_id"), _script(payload.get("input")), at, found)
    elif kind == "function_call_output":
        _take_text(payload, at, ordinal, found)
    elif kind == "custom_tool_call_output":
        _take_chunks(payload, at, ordinal, found)
    elif kind == "item_completed":
        item = payload.get("item") or {}
        if item.get("type") == "CommandExecution":
            _take_end(item, payload, at, found)


def _take_calls(call_id: Any, calls: list[_Call], at: float | None, found: _Jobs) -> None:
    found.calls[call_id] = (calls, at)
    for call in calls:
        job = found.open.get(call.session or "")
        if job and call.tool == "write_stdin" and _CTRL_C in (call.chars or ""):
            job["interrupted"] = True


def _take_text(
    payload: dict[str, Any], at: float | None, ordinal: int | None, found: _Jobs
) -> None:
    call_id = payload.get("call_id")
    calls, started_at = found.calls.get(call_id, ([], None))
    call = calls[0] if len(calls) == 1 else _Call()
    text = payload.get("output")
    header = text.split("\nOutput:", 1)[0] if isinstance(text, str) else ""
    running = _RUNNING.search(header)
    if running:
        command = call.command if call.tool == "exec_command" else None
        _start(found, running.group(1), call_id, command, started_at, ordinal)
        return
    exited = _EXITED.search(header)
    if exited and call.tool == "write_stdin" and call.session in found.open:
        _end(found.open.pop(call.session), int(exited.group(1)), at)


def _take_chunks(
    payload: dict[str, Any], at: float | None, ordinal: int | None, found: _Jobs
) -> None:
    """A chunk has no call id: it is paired with the script's calls in text order only when the
    counts match."""
    call_id = payload.get("call_id")
    if call_id not in found.calls:
        return
    calls, started_at = found.calls[call_id]
    chunks = _chunks(payload.get("output"))
    paired = len(chunks) == len(calls)
    for n, chunk in enumerate(chunks):
        call = calls[n] if paired else _Call()
        if isinstance(chunk.get("session_id"), int) and not isinstance(chunk["session_id"], bool):
            _start(
                found,
                str(chunk["session_id"]),
                call_id,
                call.command if call.tool == "exec_command" else None,
                started_at,
                ordinal,
            )
        elif call.tool == "write_stdin" and call.session in found.open:
            code = chunk.get("exit_code")
            _end(found.open.pop(call.session), code if isinstance(code, int) else None, at)


def _take_end(
    item: dict[str, Any], payload: dict[str, Any], at: float | None, found: _Jobs
) -> None:
    session = str(item.get("process_id"))
    job = found.open.pop(session, None)
    if job is None:
        found.early[session] = (item, payload, at)
        return
    _end_from(job, item, payload, at)


def _end_from(
    job: dict[str, Any], item: dict[str, Any], payload: dict[str, Any], at: float | None
) -> None:
    argv = item.get("command")
    if isinstance(argv, list) and argv:
        job["command"] = (
            str(argv[-1])
            if len(argv) == 3 and argv[1] in ("-lc", "-c")
            else " ".join(map(str, argv))
        )
    if isinstance(payload.get("started_at_ms"), (int, float)):
        job["startedAt"] = payload["started_at_ms"] / 1000
    ended = payload.get("completed_at_ms")
    code = item.get("exit_code")
    _end(
        job,
        code if isinstance(code, int) else None,
        ended / 1000 if isinstance(ended, (int, float)) else at,
    )


def _start(
    found: _Jobs,
    session: str,
    call_id: Any,
    command: str | None,
    at: float | None,
    ordinal: int | None,
) -> None:
    if session in found.open:
        return
    job = {
        "id": session,
        "toolUseId": call_id,
        "command": command,
        "how": "moved",
        "startedAt": at,
        "end": None,
        "interrupted": False,
        "ordinal": ordinal,
    }
    found.open[session] = job
    found.jobs.append(job)
    early = found.early.pop(session, None)
    if early and at is not None and (_started(*early[1:]) or 0) >= at:
        _end_from(found.open.pop(session), *early)


def _started(payload: dict[str, Any], at: float | None) -> float | None:
    started = payload.get("started_at_ms")
    return started / 1000 if isinstance(started, (int, float)) else at


def _end(job: dict[str, Any], code: int | None, at: float | None) -> None:
    if code == _KILLED or job["interrupted"]:
        job["end"] = ("stopped", None, at)
    else:
        job["end"] = ("done" if code == 0 else "failed", code, at)


def _row(job: dict[str, Any]) -> dict[str, Any]:
    state, code, ended_at = job["end"] or ("running", None, None)
    label = one_line(job["command"]) if job["command"] else f"background terminal {job['id']}"
    return job_row({**job, "label": label}, state, code, ended_at, None)


def _script(code: Any) -> list[_Call]:
    """The script's shell tool calls in text order, each with its `cmd` and `chars` when they
    are strings."""
    if not isinstance(code, str):
        return []
    calls = list(_SCRIPT_CALL.finditer(code))
    found = []
    for n, call in enumerate(calls):
        part = code[call.end() : calls[n + 1].start() if n + 1 < len(calls) else len(code)]
        session = _SCRIPT_SESSION.search(part)
        found.append(
            _Call(
                call.group(1),
                _string(part, "cmd"),
                session.group(1) if session else None,
                _string(part, "chars"),
            )
        )
    return found


def _string(part: str, key: str) -> str | None:
    found = re.search(rf"""["']?\b{key}["']?\s*:\s*"((?:[^"\\]|\\.)*)\"""", part)
    if not found:
        return None
    try:
        return json.loads(f'"{found.group(1)}"')
    except ValueError:
        return None


def _chunks(output: Any) -> list[dict[str, Any]]:
    """The script's results that come from a shell tool: each has `session_id` or `exit_code`."""
    found = []
    for block in output if isinstance(output, list) else []:
        try:
            chunk = json.loads(block.get("text", "")) if isinstance(block, dict) else None
        except ValueError:
            continue
        if isinstance(chunk, dict) and isinstance(chunk.get("value"), dict):
            chunk = chunk["value"]
        if isinstance(chunk, dict) and ("session_id" in chunk or "exit_code" in chunk):
            found.append(chunk)
    return found


_main = Folded(
    _Jobs,
    _take,
    lambda line: any(
        word in line for word in ("function_call", "custom_tool_call", "CommandExecution")
    ),
)
