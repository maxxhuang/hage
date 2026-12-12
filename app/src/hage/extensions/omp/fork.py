"""omp's fork: the parent a fork names, and a fork hage writes for a parent mid-turn."""

from __future__ import annotations

import json
import os
import shutil

from hage.agent_api import head_records

# omp's `stopReason`s that end a turn, as `omp_updates` reads them.
_STOPS = frozenset({"stop", "aborted", "error"})


def omp_parent(path: str) -> str | None:
    """The `parentSession` a fork's header names. omp can fork an empty session and report
    success; a header that does not name the parent is how that shows (#142)."""
    for record in head_records(path, limit=8):
        if record.get("type") == "session":
            return record.get("parentSession")
    return None


def omp_fork_copy(source: str, agent_session_id: str, timestamp: str) -> str:
    """A fork of an omp session, cut after its last complete turn, beside the source.

    For a parent that is mid-turn: omp's own fork has no fork point and would copy the open
    turn. This writes what `SessionManager.forkFrom` writes (a header naming the parent, the
    history, the artifacts folder); omp's loader does the rest when the copy is opened.
    """
    with open(source, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    header_at, cut = None, None
    for i, line in enumerate(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("type") == "session" and header_at is None:
            header_at = i
        message = record.get("message") or {}
        if (
            record.get("type") == "message"
            and message.get("role") == "assistant"
            and message.get("stopReason") in _STOPS
        ):
            cut = i
    if header_at is None or cut is None:
        raise ValueError(f"{source} has no complete turn to fork from")
    header = json.loads(lines[header_at])
    lines[header_at] = json.dumps(
        {
            **header,
            "id": agent_session_id,
            "timestamp": timestamp,
            "parentSession": header["id"],
            "providerPromptCacheKey": header.get("providerPromptCacheKey") or header["id"],
        },
        separators=(",", ":"),
    )
    safe = timestamp.replace(":", "-").replace(".", "-")
    target = os.path.join(os.path.dirname(source), f"{safe}_{agent_session_id}.jsonl")
    artifacts = os.path.splitext(source)[0]
    if os.path.isdir(artifacts):
        shutil.copytree(artifacts, os.path.splitext(target)[0])
    temp = target + ".tmp"
    with open(temp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines[: cut + 1]) + "\n")
    os.replace(temp, target)
    return target
