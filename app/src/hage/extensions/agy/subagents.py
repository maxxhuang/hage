"""An agy conversation's subagents, read from disk (#223).

Measured on agy 1.4.0. `invoke_subagent` starts each subagent as a child conversation in the
same process and returns at once. The parent's `.system_generated/subagents/<child>.json` names
it (`subagentDescriptor.role`) and says `SUBAGENT_STATE_KILLED` when the parent killed it.
The end: the child's `conversation_summaries.db` row turns `IDLE` with `not_fully_idle` 0,
and the parent gets the child's report (`[Message] … sender=<child>`) or "Subagent <child> has
gone idle". An ended process marks nothing, and the next agy start clears `not_fully_idle`:
with no report near the child's last step, it did not finish. A background command's step
stays `RUNNING` even after a finish, so the child's own steps cannot tell. Older agy has no
`subagents/` folder: the db row alone.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, by_stat, first_time, head_and_tail, one_line, stamp, titled

from . import summaries as agy_summaries
from .transcripts import agy_arg

_IDLE = re.compile(r"Subagent ([0-9a-f-]{36}) has gone idle")
_SENDER = re.compile(r"\[Message\] timestamp=\S+ sender=([0-9a-f-]{36})")
# A child sends its report, then writes its last answer: seconds apart (measured).
REPORT_SLACK = 60.0
# The call that hands a subagent's report to its parent: its end, not a step.
_NOT_STEPS = {"send_message"}


def subagents(home: str, conversation_id: str) -> list[dict[str, Any]]:
    own = Path(home) / "brain" / conversation_id / ".system_generated"
    described = _described(own / "subagents")
    rows = agy_summaries.children(home, conversation_id)
    if not (described or rows):
        return []
    idle, reported = _heard.read(own / "logs" / "transcript.jsonl")
    found = [
        _subagent(
            home, cid, described.get(cid, {}), rows.get(cid), idle.get(cid), reported.get(cid)
        )
        for cid in {**described, **rows}
    ]
    return sorted(found, key=lambda s: s["startedAt"] or 0)


def is_child(home: str, transcript: str) -> bool:
    """A subagent's own conversation, which is no session (#232). Its db row can come ~12 s
    late; on agy 1.4.0 its step 0 is the parent's message, from the first write."""
    if Path(transcript).parents[2].name in agy_summaries.parents(home):
        return True
    try:
        with open(transcript, encoding="utf-8", errors="replace") as fh:
            first = json.loads(fh.readline() or "{}")
    except OSError, ValueError:
        return False
    return (
        isinstance(first, dict)
        and first.get("type") == "SYSTEM_MESSAGE"
        and bool(_SENDER.search(str(first.get("content"))))
    )


def _described(folder: Path) -> dict[str, dict[str, Any]]:
    found = {}
    for path in folder.glob("*.json"):
        try:
            meta = json.loads(path.read_text())
        except OSError, ValueError:
            continue
        if isinstance(meta, dict):
            found[meta.get("conversationId") or path.stem] = meta
    return found


def _take_heard(
    step: dict[str, Any], into: tuple[dict[str, float | None], dict[str, float | None]]
) -> None:
    idle, reported = into
    content, at = str(step.get("content")), stamp(step.get("created_at"))
    for child in _IDLE.findall(content):
        idle[child] = at
    for child in _SENDER.findall(content):
        reported[child] = at


# When the parent was told each child went idle, and got each child's latest message.
_heard = Folded(
    lambda: ({}, {}), _take_heard, lambda line: "has gone idle" in line or "[Message]" in line
)


def _subagent(
    home: str,
    cid: str,
    meta: dict[str, Any],
    row: agy_summaries.Child | None,
    idle_at: float | None,
    reported_at: float | None,
) -> dict[str, Any]:
    descriptor = meta.get("subagentDescriptor") or {}
    own = _own(Path(home) / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl")
    state, ended_at = "running", None
    if meta.get("state") == "SUBAGENT_STATE_KILLED" or (row and row.killed):
        state = "stopped"
        ended_at = (stamp(row.modified_at) if row else None) or own["lastAt"]
    elif not (row and row.status.endswith("_RUNNING")) and (
        idle_at is not None or (row and row.status.endswith("_IDLE") and not row.not_fully_idle)
    ):
        finished = idle_at is not None or (
            reported_at is not None
            and own["lastAt"] is not None
            and reported_at >= own["lastAt"] - REPORT_SLACK
        )
        state = "failed" if own["lastType"] == "ERROR_MESSAGE" else "done" if finished else "ended"
        ended_at = idle_at or own["lastAt"]
    preview = (row.preview if row else "").strip().splitlines()
    return {
        "id": cid,
        "toolUseId": None,
        "type": descriptor.get("typeName") or (row.agent_name if row else None) or None,
        "description": descriptor.get("role") or (preview[0] if preview else None),
        "background": True,
        "state": state,
        "lastStep": own["step"],
        "startedAt": own["startedAt"],
        "endedAt": ended_at,
        "lastAt": own["lastAt"],
    }


@by_stat
def _own(path: Path) -> dict[str, Any]:
    found = head_and_tail(path)
    if found is None:
        return {"startedAt": None, "lastAt": None, "step": None, "lastType": None}
    head, tail = found
    steps = [s for s in tail if s]
    last = steps[-1] if steps else {}
    return {
        "startedAt": first_time(head, "created_at"),
        "lastAt": first_time(steps[::-1], "created_at"),
        "step": _step(steps),
        "lastType": last.get("type"),
    }


def _step(steps: list[dict[str, Any]]) -> str | None:
    """The newest tool call, by agy's `toolSummary` for it, else the newest text."""
    text = None
    for step in reversed(steps):
        if step.get("type") != "PLANNER_RESPONSE":
            continue
        calls = [
            c
            for c in step.get("tool_calls") or []
            if isinstance(c, dict) and c.get("name") not in _NOT_STEPS
        ]
        if calls:
            args = {k: agy_arg(v) for k, v in (calls[-1].get("args") or {}).items()}
            return one_line(args.get("toolSummary") or titled(calls[-1].get("name") or "?", args))
        if text is None and str(step.get("content") or "").strip():
            text = one_line(step["content"])
    return text
