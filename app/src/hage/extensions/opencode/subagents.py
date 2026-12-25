"""OpenCode's subagents and background jobs, read from a session's rows in the store (#1088).

Measured on v2.6.6 (`docs/research/opencode-column.md` section 9). A subagent is a `session_v2`
row with a `parent_id`. Its `job` row stands while its work runs; each time it goes idle the
parent gets a `synthetic` `<background-result kind="subagent">` whose `state` attribute is
`running` while the child still has work, then `completed`, `error` or `cancelled` at the last one.
A background shell has a `job` row while it runs; its result, with `state` `completed`,
`cancelled` or `error`, goes to the session that ran it. `_SUBAGENT_STATES` and `_SHELL_STATES`
map those values to hage's states; a value not measured is `ended`.
"""

from __future__ import annotations

import re
from typing import Any

from hage.agent_api import job_row, levels, one_line, subagent_jobs, titled, with_subagents

from . import readers
from .store import ChildRow, Store, StoreFormatError, SyntheticMessage

OUTPUT_LIMIT = 16 * 1024
_OPEN = re.compile(r'\A<background-result kind="(\w+)" (?:sessionID|id)="([^"]*)" state="([^"]*)"')
_HEAD = re.compile(r"\A<background-result\b.*?>", re.DOTALL)
_CLOSE = "</background-result>"
_SUBAGENT_STATES = {"completed": "done", "error": "failed", "cancelled": "stopped"}
# A shell `error` was measured only from `DELETE /api/shell/{id}`: a removal.
_SHELL_STATES = {"cancelled": "stopped", "error": "stopped"}


def subagents(store: Store, session_id: str) -> list[dict[str, Any]]:
    return [sub for sub, _ in _levels(store, session_id)]


def background_jobs(store: Store, session_id: str) -> list[dict[str, Any]]:
    return _shell_jobs(store, session_id) + subagent_jobs(
        _levels(store, session_id), lambda _, child: _shell_jobs(store, child)
    )


def skills_with_subagents(store: Store, session_id: str) -> list[dict[str, Any]]:
    own = readers.skill_uses(store, session_id)
    try:
        return with_subagents(
            own, _levels(store, session_id), lambda _, child: readers.skill_uses(store, child)
        )
    except StoreFormatError:
        return own


def _levels(store: Store, session_id: str) -> Any:
    return levels(
        read=lambda sid: _one_level(store, sid), start=session_id, key_of=lambda sub, _: sub["id"]
    )


def _one_level(store: Store, session_id: str) -> list[dict[str, Any]]:
    calls: dict[str, Any] = {}
    for call in store.subagent_calls(session_id):
        calls.setdefault(call.child, call)
    results = _results(store.synthetic_messages(session_id))
    return [
        _subagent(store, child, calls.get(child.id), results)
        for child in store.children(session_id)
    ]


def _subagent(
    store: Store, child: ChildRow, call: Any, results: dict[str, tuple[str, int]]
) -> dict[str, Any]:
    state, ended = _state(store, child, results.get(child.id))
    step = store.last_step(child.id)
    return {
        "id": child.id,
        "toolUseId": call.call_id if call else None,
        "type": child.agent,
        "description": (call.description if call else None) or child.title,
        "background": True,
        "state": state,
        "lastStep": _step_text(step),
        "startedAt": child.created_ms / 1000,
        "endedAt": ended,
        "lastAt": child.activity_ms / 1000,
    }


def _state(
    store: Store, child: ChildRow, result: tuple[str, int] | None
) -> tuple[str, float | None]:
    """Only the last result's `state` attribute is read. A busy child or a standing job row reads
    `running` first; a `running` result with a standing job row is `running`. Else `_SUBAGENT_STATES`
    maps it, and a value not in it is `ended`."""
    standing = store.job_rows(child.id)
    if child.busy or any(named == child.id for _, named in standing):
        return "running", None
    if result is None:
        return "ended", None
    state, at = result
    if state == "running":
        return ("running", None) if standing else ("ended", None)
    mapped = _SUBAGENT_STATES.get(state)
    return (mapped, at / 1000) if mapped else ("ended", None)


def _step_text(step: tuple[str, Any] | None) -> str | None:
    if step is None:
        return None
    name, raw = step
    if name:
        return titled(name, raw)
    return one_line(raw) if isinstance(raw, str) and raw.strip() else None


def _results(messages: list[SyntheticMessage]) -> dict[str, tuple[str, int]]:
    """The newest subagent result of each child: `(state, time)`."""
    found: dict[str, tuple[str, int]] = {}
    for message in messages:
        opened = _OPEN.match(str(message.data.get("text") or ""))
        if opened and opened[1] == "subagent":
            found[opened[2]] = (opened[3], message.created_ms)
    return found


def _shell_jobs(store: Store, session_id: str) -> list[dict[str, Any]]:
    running = {job_id for job_id, _ in store.job_rows(session_id)}
    finished = _shell_results(store.synthetic_messages(session_id))
    jobs = []
    for call in store.shell_calls(session_id):
        job = {
            "id": call.shell_id,
            "toolUseId": call.call_id,
            "label": one_line(call.description or call.command),
            "command": call.command,
            "how": "asked",
            "startedAt": call.created_ms / 1000,
        }
        if call.shell_id in running:
            jobs.append(job_row(job, "running", None, None, None))
            continue
        result = finished.get(call.shell_id)
        if result is None:
            jobs.append(job_row(job, "ended", None, None, None))
            continue
        state, code, at, output = result
        jobs.append(job_row(job, state, code, at, output))
    return jobs


def _shell_results(
    messages: list[SyntheticMessage],
) -> dict[str, tuple[str, int | None, float, str]]:
    found = {}
    for message in messages:
        text = str(message.data.get("text") or "")
        meta = message.data.get("metadata") or {}
        opened = _OPEN.match(text)
        job_id = meta.get("jobID") or meta.get("shellID")
        if not opened or opened[1] != "shell" or meta.get("source") != "shell" or not job_id:
            continue
        exit_code = meta.get("exit")
        code = exit_code if isinstance(exit_code, int) and not meta.get("signal") else None
        if opened[3] == "completed":
            state = "stopped" if meta.get("signal") else "failed" if code else "done"
        else:
            state = _SHELL_STATES.get(opened[3], "ended")
        output = _body(text, message.data.get("description"))
        found[job_id] = (state, code, message.created_ms / 1000, output[-OUTPUT_LIMIT:])
    return found


def _body(text: str, command: Any) -> str:
    """OpenCode does not escape the `command` attribute: the tag ends after the command, which the
    message's `description` holds."""
    marker = f' command="{command}">' if isinstance(command, str) else None
    if marker and (at := text.find(marker)) >= 0:
        rest = text[at + len(marker) :]
    elif head := _HEAD.match(text):
        rest = text[head.end() :]
    else:
        return ""
    rest = rest.rstrip()
    return (rest[: -len(_CLOSE)] if rest.endswith(_CLOSE) else rest).strip()
