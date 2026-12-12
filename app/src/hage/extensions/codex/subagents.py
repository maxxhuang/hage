"""A codex thread's subagents, read from disk (#394).

Measured on codex 0.164.0 (`collaboration` tools, multi-agent v2). `spawn_agent` starts each
child as a thread with a rollout of its own, and returns at once: the parent waits with
`wait_agent`, or not. The parent writes an `item_completed` `SubAgentActivity` (`kind:
started`, `id` = the spawn call, `agent_thread_id`), then `interrupted` or `completed`. The
child's head names it (`source.subagent.thread_spawn`: `agent_path`, `agent_nickname`,
`agent_role`); its rollout starts with a copy of the parent's history, up to
`subagent_history_start_ordinal` (0.164.0; older codex writes there the file's full length).
A child can take more turns (`send_message`, `followup_task`): its state is that of its last
turn: `task_complete` is done (with `error`: failed), `turn_aborted` is stopped.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, by_stat, call_arguments, head_and_tail, one_line, stamp, titled

from .transcripts import codex_head, codex_updates

Find = Callable[[str, str], str | None]


def subagents(transcript: str | None, find: Find) -> list[dict[str, Any]]:
    """`find(thread_id, near)` gives a thread's rollout, `near` the parent's."""
    if not transcript:
        return []
    fold = _main.read(transcript)
    found = []
    for thread_id, at_start in fold["started"].items():
        path = find(thread_id, transcript)
        own = _own(Path(path)) if path else _NO_FILE
        call = fold["asked"].get(at_start["call"], {})
        found.append(_subagent(thread_id, at_start, call, fold["heard"].get(thread_id), own))
    return found


def transcripts(transcript: str, find: Find) -> list[str]:
    """Every level's child rollouts: a parent in `wait_agent` writes nothing while they work."""
    found: list[str] = []
    todo = [transcript]
    while todo:
        near = todo.pop()
        for thread_id in _main.read(near)["started"]:
            path = find(thread_id, near)
            if path and path != transcript and path not in found:
                found.append(path)
                todo.append(path)
    return found


def inventory_companions(root: str) -> Callable[[str], Iterable[str]]:
    """Index child relationships from rollout headers once, without folding conversations.

    Inventory needs only paths for companion stats. A fork is not a child, even when
    `parent_thread_id` is present; only a `source.subagent` relationship qualifies.
    """
    ids: dict[str, str] = {}
    children: dict[str, list[str]] = {}
    for path in Path(root).expanduser().glob("*/*/*/rollout-*.jsonl"):
        try:
            head = codex_head(str(path))
        except OSError:
            continue
        session_id = head.get("id")
        if not isinstance(session_id, str) or not session_id:
            continue
        ids[str(path)] = session_id
        source = head.get("source")
        if not isinstance(source, dict) or "subagent" not in source:
            continue
        subagent = source["subagent"]
        spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
        parent = head.get("parent_thread_id") or (
            spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
        )
        if isinstance(parent, str) and parent:
            children.setdefault(parent, []).append(str(path))

    def companions(path: str) -> Iterable[str]:
        todo = list(children.get(ids.get(path, ""), ()))
        seen = {path}
        while todo:
            child = todo.pop()
            if child in seen:
                continue
            seen.add(child)
            yield child
            todo.extend(children.get(ids.get(child, ""), ()))

    return companions


def _take(record: dict[str, Any], fold: dict[str, Any]) -> None:
    started, asked, heard = fold["started"], fold["asked"], fold["heard"]
    payload = record.get("payload") or {}
    if record.get("type") == "session_meta":
        fold["self"] = fold["self"] or payload.get("id")
        return
    if payload.get("type") == "function_call" and payload.get("name") == "spawn_agent":
        asked[payload.get("call_id")] = call_arguments(payload)
        return
    item = payload.get("item") or {}
    # A child's rollout starts with its parent's history: only this thread's own items count.
    if (
        item.get("type") != "SubAgentActivity"
        or not item.get("agent_thread_id")
        or payload.get("thread_id") != fold["self"]
    ):
        return
    at = stamp(record.get("timestamp"))
    thread_id = item["agent_thread_id"]
    if item.get("kind") == "started":
        started.setdefault(
            thread_id, {"call": item.get("id"), "path": item.get("agent_path"), "at": at}
        )
    elif item.get("kind") in ("completed", "interrupted"):
        heard[thread_id] = ("done" if item["kind"] == "completed" else "stopped", at)


_main = Folded(
    lambda: {"self": None, "started": {}, "asked": {}, "heard": {}},
    _take,
    lambda line: (
        '"session_meta"' in line or '"SubAgentActivity"' in line or '"spawn_agent"' in line
    ),
)


def _subagent(
    thread_id: str,
    at_start: dict[str, Any],
    call: dict[str, Any],
    heard: tuple[str, float | None] | None,
    own: dict[str, Any],
) -> dict[str, Any]:
    # The child's own rollout wins: after the parent heard its end it can take another turn.
    state, ended_at = own["end"] or ("running", None)
    if own is _NO_FILE and heard:
        state, ended_at = heard
    path = own["path"] or at_start.get("path") or ""
    return {
        "id": thread_id,
        "toolUseId": at_start["call"],
        "type": call.get("agent_type") or own["role"],
        "description": call.get("task_name") or path.rsplit("/", 1)[-1] or thread_id,
        "background": True,
        "state": state,
        "lastStep": own["step"],
        "startedAt": own["startedAt"] or at_start["at"],
        "endedAt": ended_at,
        "lastAt": own["lastAt"],
    }


_NO_FILE: dict[str, Any] = {
    "startedAt": None,
    "lastAt": None,
    "step": None,
    "end": None,
    "role": None,
    "path": None,
    "ownFrom": 0,
}


@by_stat
def _own(path: Path) -> dict[str, Any]:
    found = head_and_tail(path)
    if found is None:
        return _NO_FILE
    head, tail = found
    meta = (head[0].get("payload") or {}) if head and head[0].get("type") == "session_meta" else {}
    source = meta.get("source") if isinstance(meta.get("source"), dict) else {}
    spawn = (source.get("subagent") or {}).get("thread_spawn") or {}
    records = [r for r in tail if r]
    cut = meta.get("subagent_history_start_ordinal") or 0
    if records and isinstance(records[-1].get("ordinal"), int) and records[-1]["ordinal"] < cut:
        cut = 0
    own = [r for r in records if not isinstance(r.get("ordinal"), int) or r["ordinal"] >= cut]
    return {
        "startedAt": stamp(meta.get("timestamp")),
        "lastAt": next(
            (
                stamp(r.get("timestamp"))
                for r in reversed(own)
                if stamp(r.get("timestamp")) is not None
            ),
            None,
        ),
        "step": _step(own),
        "end": _end(own),
        "role": spawn.get("agent_role") or meta.get("agent_role"),
        "path": spawn.get("agent_path") or meta.get("agent_path"),
        "ownFrom": cut,
    }


def own_records_from(path: Path) -> int:
    """The ordinal of a rollout's first own record: a child's rollout starts with a copy of its
    parent's history (0 for a rollout that is no child)."""
    return _own(path)["ownFrom"]


def _end(records: list[dict[str, Any]]) -> tuple[str, float | None] | None:
    """The last turn's end; None while it runs."""
    for record in reversed(records):
        payload = record.get("payload") or {}
        kind = payload.get("type") if record.get("type") == "event_msg" else None
        if kind == "task_started":
            return None
        if kind == "task_complete":
            return ("failed" if payload.get("error") else "done"), stamp(record.get("timestamp"))
        if kind == "turn_aborted":
            return "stopped", stamp(record.get("timestamp"))
    return None


def _step(records: list[dict[str, Any]]) -> str | None:
    """The newest call, else the newest text."""
    text = None
    for record in reversed(records):
        for update in reversed(codex_updates(record)):
            if update.get("sessionUpdate") == "tool_call":
                given = update.get("rawInput") or {}
                if given.get("cmd"):
                    given = {"command": given["cmd"]}
                return one_line(titled(str(update.get("title") or "?"), given))
            if text is None and update.get("sessionUpdate") == "agent_message_chunk":
                text = one_line((update.get("content") or {}).get("text") or "") or None
    return text
