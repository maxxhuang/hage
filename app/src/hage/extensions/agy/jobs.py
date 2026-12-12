"""An agy conversation's background jobs, read from disk (#372).

A `run_command` that outlives its `WaitMsBeforeAsync` becomes task `<cid>/task-<step>`: its
result step says "Tool is running as a background task with task id: …" and stays `RUNNING`
after the end. agy numbers a call's result steps after its planner step, so step `p + 1 + k` is
call `k`; a `schedule` timer gets the same kind of task and is not a job. The end is a file in
`messages/` from that sender: "finished with result" with "exited with code N", or "was
canceled" (a `manage_task` kill, or the person). Measured on agy 1.4.10, 2026-10-30.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_left
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, by_stat, job_row, one_line, stamp

from .transcripts import RESTART_NOTICE, agy_arg

_STARTED = re.compile(r"Tool is running as a background task with task id: (\S+?/task-(\d+))")
_DESCRIPTION = re.compile(r"^Task Description: (.*)$", re.M)
_FINISHED = re.compile(r'^Task id "[^"]+" finished with result:')
_CANCELED = re.compile(r'^Task id "[^"]+" was canceled')
_EXIT = re.compile(r"exited with code (-?\d+)")


def background_jobs(home: str, conversation_id: str) -> list[dict[str, Any]] | None:
    own = Path(home) / "brain" / conversation_id / ".system_generated"
    path = own / "logs" / "transcript.jsonl"
    if not path.exists():
        return None
    started = _started.read(path)["jobs"]
    ends, restarts = _ends(own / "messages", set(started))
    return [
        _row(job, own, _job_end(job, ends.get(task), restarts)) for task, job in started.items()
    ]


def _take(step: dict[str, Any], found: dict[str, Any]) -> None:
    index = step.get("step_index")
    if step.get("type") == "PLANNER_RESPONSE":
        found["planner"] = (index, step.get("tool_calls") or [])
        return
    began = _STARTED.search(str(step.get("content") or ""))
    if not (began and str(index) == began.group(2) and found["planner"]):
        return
    at, calls = found["planner"]
    nth = index - at - 1 if isinstance(at, int) else -1
    call = calls[nth] if 0 <= nth < len(calls) and isinstance(calls[nth], dict) else {}
    if call.get("name") != "run_command":
        return
    args = {k: agy_arg(v) for k, v in (call.get("args") or {}).items()}
    described = _DESCRIPTION.search(str(step.get("content")))
    description = described.group(1) if described else ""
    line = str(args.get("CommandLine") or description)
    found["jobs"][began.group(1)] = {
        "id": began.group(1),
        "toolUseId": None,
        "step": index,
        "command": line,
        "label": one_line(args.get("toolSummary") or description or line),
        "how": "moved",
        "startedAt": stamp(step.get("created_at")),
    }


_started = Folded(
    lambda: {"planner": None, "jobs": {}},
    _take,
    lambda line: "PLANNER_RESPONSE" in line or "background task with task id" in line,
)


def _ends(
    folder: Path, tasks: set[str]
) -> tuple[dict[str, tuple[float | None, str, int | None]], list[float]]:
    found: dict[str, tuple[float | None, str, int | None]] = {}
    restarts: list[float] = []
    if not tasks:
        return found, restarts
    for path in folder.glob("*.json"):
        end = _end(path)
        if end is None:
            continue
        sender, at, state, code = end
        if sender == "system":
            if at is not None:
                restarts.append(at)
            continue
        if sender not in tasks:
            continue
        if sender not in found or (at or 0) < (found[sender][0] or 0):
            found[sender] = (at, state, code)
    restarts.sort()
    return found, restarts


def _job_end(
    job: dict[str, Any],
    end: tuple[float | None, str, int | None] | None,
    restarts: list[float],
) -> tuple[float | None, str, int | None] | None:
    if end is not None or job["startedAt"] is None or not restarts:
        return end
    idx = bisect_left(restarts, job["startedAt"])
    if idx < len(restarts):
        return (restarts[idx], "stopped", None)
    return None


@by_stat
def _end(path: Path) -> tuple[str, float | None, str, int | None] | None:
    """A task's end; None: another sender, or a note that is not the end (output stable)."""
    try:
        sent = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    if not isinstance(sent, dict):
        return None
    sender = str(sent.get("sender") or "")
    content = str(sent.get("content") or "")
    if sender == "system" and content.startswith(RESTART_NOTICE):
        return "system", stamp(sent.get("timestamp")), "stopped", None
    if "/task-" not in sender:
        return None
    if _CANCELED.match(content):
        state, code = "stopped", None
    elif _FINISHED.match(content):
        exited = _EXIT.search(content)
        code = int(exited.group(1)) if exited else None
        state = "failed" if code else "done"
    else:
        return None
    return sender, stamp(sent.get("timestamp")), state, code


def _row(
    job: dict[str, Any], own: Path, end: tuple[float | None, str, int | None] | None
) -> dict[str, Any]:
    ended_at, state, code = end or (None, "running", None)
    return job_row(job, state, code, ended_at, str(own / "tasks" / f"task-{job['step']}.log"))
