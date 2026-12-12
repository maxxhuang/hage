"""An agy conversation's own schedules (#716): the `schedule` tool's timers and crons, with their
fires.

The call is a planner tool call `schedule`; its result step is `RUNNING` and names the task
`<cid>/task-<step>`, as a `run_command` past its wait does (`extensions/agy/jobs.py`). A fire is a
`SYSTEM_MESSAGE` step from that sender; a cron that reached its maximum says "completed after
reaching its maximum". A timer ends at its fire. Measured on agy 1.5.13, 2026-11-20, and on 1.5.19
(2026-11-30), where the sender is in the content, not a key (`transcripts.system_sender`).

A `manage_task` kill of the task cancels it: the call's result step says `Task "<id>" cancelled.`,
and no message follows (agy 1.5.23, 2026-12-03, #768).

A schedule lives in agy's process. A resumed process writes, at its first prompt, a message from
`system` that its background tasks "have been stopped due to server restart": every schedule
made before it is `stopped` (agy 1.5.23, 2026-12-04, #798).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, stamp

from .transcripts import RESTART_NOTICE, SCHEDULE_END, agy_arg, system_sender

FIRES_KEPT = 50
_STARTED = re.compile(r"Tool is running as a background task with task id: (\S+?/task-(\d+))")
_PROMPT = re.compile(r"Prompt: (.*)$", re.M)
_CANCELLED = re.compile(r'^Task "(\S+?/task-\d+)" cancelled\.$', re.M)


def schedules(home: str, conversation_id: str) -> list[dict[str, Any]] | None:
    path = (
        Path(home) / "brain" / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    )
    if not path.exists():
        return None
    found = _fold.read(path)["items"]
    return [{**item, "fires": list(item["fires"][-FIRES_KEPT:])} for item in found.values()]


def task_ids(path: str) -> frozenset[str]:
    """The task ids of every schedule the transcript holds, ended or not: a message from one
    of them is a fire (`agy_updates`)."""
    return frozenset(_fold.read(Path(path))["items"])


def _take(step: dict[str, Any], found: dict[str, Any]) -> None:
    index = step.get("step_index")
    if step.get("type") == "PLANNER_RESPONSE":
        found["planner"] = (index, step.get("tool_calls") or [])
    elif step.get("type") == "SYSTEM_MESSAGE":
        _fire(step, found["items"])
    else:
        _started(step, index, found)
        _cancelled(step, index, found)


def _planner_call(index: Any, found: dict[str, Any]) -> dict[str, Any]:
    """The planner call whose result is step `index`: step `p + 1 + k` is call `k` of step `p`."""
    if not found["planner"] or not isinstance(index, int):
        return {}
    at, calls = found["planner"]
    nth = index - at - 1 if isinstance(at, int) else -1
    return calls[nth] if 0 <= nth < len(calls) and isinstance(calls[nth], dict) else {}


def _started(step: dict[str, Any], index: Any, found: dict[str, Any]) -> None:
    began = _STARTED.search(str(step.get("content") or ""))
    if not (began and str(index) == began.group(2)):
        return
    call = _planner_call(index, found)
    if call.get("name") != "schedule":
        return
    args = {k: agy_arg(v) for k, v in (call.get("args") or {}).items()}
    described = _PROMPT.search(str(step.get("content") or ""))
    created = stamp(step.get("created_at"))
    cron = args.get("CronExpression")
    found["items"][began.group(1)] = {
        "id": began.group(1),
        "source": "agy-cron" if cron else "agy-timer",
        "cron": cron if isinstance(cron, str) else None,
        "prompt": args.get("Prompt") or (described.group(1) if described else None),
        "recurring": bool(cron),
        # Without it a cron holds the turn that made it until its last run.
        "isDaemon": args.get("IsDaemon") in (True, "true"),
        "createdAt": created,
        "nextFireAt": None if cron else _after(created, args.get("DurationSeconds")),
        "endState": None,
        "endedAt": None,
        "fires": [],
        "createdBySessionId": None,
    }


def _cancelled(step: dict[str, Any], index: Any, found: dict[str, Any]) -> None:
    ended = _CANCELLED.search(str(step.get("content") or ""))
    item = found["items"].get(ended.group(1)) if ended else None
    if item is None or item["endState"] is not None:
        return
    if _planner_call(index, found).get("name") == "manage_task":
        item.update(endState="cancelled", endedAt=stamp(step.get("created_at")))


def _after(created: float | None, seconds: Any) -> float | None:
    try:
        return created + float(seconds) if created is not None else None
    except TypeError, ValueError:
        return None


def _fire(step: dict[str, Any], items: dict[str, dict[str, Any]]) -> None:
    index = step.get("step_index")
    sender = system_sender(step)
    if sender == "system" and RESTART_NOTICE in str(step.get("content") or ""):
        _stop_all(items, stamp(step.get("created_at")))
        return
    item = items.get(sender)
    if item is None or item["endState"] is not None:
        return
    at = stamp(step.get("created_at"))
    content = str(step.get("content") or "")
    if SCHEDULE_END in content:
        item.update(endState="done", endedAt=at)
        return
    item["fires"].append({"at": at, "turnId": None if index is None else str(index)})
    if not item["recurring"]:
        item.update(endState="done", endedAt=at)


def _stop_all(items: dict[str, dict[str, Any]], at: float | None) -> None:
    for item in items.values():
        if item["endState"] is None:
            item.update(endState="stopped", endedAt=at)


_fold = Folded(
    lambda: {"planner": None, "items": {}},
    _take,
    lambda line: (
        "PLANNER_RESPONSE" in line
        or "background task with task id" in line
        or "SYSTEM_MESSAGE" in line
        or '" cancelled.' in line
    ),
)
