"""omp's format checks for `hage doctor` (`omp-format`). They read the newest file only; a miss
warns and the readers read on.

Measured 2026-12-19 on omp 18.22.2 (docs/research/agent-format-markers.md).
"""

from __future__ import annotations

import glob
import json
import os

from hage.agent_api import Found, format_marker, head_records

# CURRENT_SESSION_VERSION of the `type: session` header.
SESSION_VERSION = "3"
DAEMON_STATES = ("starting", "running", "ready", "restarting", "stopping", "exited", "failed")
# omp's commit journal in a subagent folder: no session header.
JOURNAL = "changes.jsonl"


def session_version(root: str) -> Found:
    """The header `version` of the newest session file, or of a subagent file below it."""
    looked_for = "version of the newest session file"
    try:
        newest = max(
            (
                p
                for p in glob.iglob(
                    os.path.join(glob.escape(root), "**", "*.jsonl"), recursive=True
                )
                if os.path.basename(p) != JOURNAL
            ),
            key=os.path.getmtime,
            default=None,
        )
        if newest is None:
            return Found("ok", looked_for, "no file yet")
        version = next(
            (
                _text(r.get("version"))
                for r in head_records(newest, limit=8)
                if r.get("type") == "session"
            ),
            None,
        )
    except OSError as exc:
        return Found("unknown", looked_for, "unreadable", reason=str(exc))
    return format_marker(looked_for, version, SESSION_VERSION, version == SESSION_VERSION)


def daemon_state(root: str) -> Found:
    """`daemon.state` of the newest daemon record. A state outside omp's seven is still a job row."""
    looked_for = "daemon.state of the newest daemon record"
    escaped = glob.escape(root)
    metas = [
        *glob.iglob(os.path.join(escaped, "*", "daemons", "*", "meta.json")),
        *glob.iglob(os.path.join(escaped, "global", "*", "daemons", "*", "meta.json")),
    ]
    try:
        newest = max(metas, key=os.path.getmtime, default=None)
        if newest is None:
            return Found("ok", looked_for, "no file yet")
        with open(newest, encoding="utf-8") as fh:
            state = (json.load(fh).get("daemon") or {}).get("state")
    except (OSError, ValueError, AttributeError) as exc:
        return Found("unknown", looked_for, "unreadable", reason=str(exc))
    shown = "no state" if state is None else str(state)
    return format_marker(looked_for, shown, ", ".join(DAEMON_STATES), state in DAEMON_STATES)


def _text(value: object) -> str | None:
    return None if value is None else str(value)
