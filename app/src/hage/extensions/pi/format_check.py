"""pi's format check for `hage doctor` (`pi-format`). It reads the newest session file only; a
miss warns and the reader reads on.

Measured 2026-12-19 on pi 1.1.0 (docs/research/agent-format-markers.md).
"""

from __future__ import annotations

import glob
import os

from hage.agent_api import Found, format_marker, head_records

# CURRENT_SESSION_VERSION of the `type: session` header.
SESSION_VERSION = "3"


def session_version(root: str) -> Found:
    """The header `version` of the newest session file, one folder below the root."""
    looked_for = "version of the newest session file"
    try:
        newest = max(
            glob.iglob(os.path.join(glob.escape(root), "*", "*.jsonl")),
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


def _text(value: object) -> str | None:
    return None if value is None else str(value)
