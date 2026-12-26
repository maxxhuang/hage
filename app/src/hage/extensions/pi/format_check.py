"""pi's format check for `hage doctor` (`pi-format`). It reads the newest session file only; a
miss warns and the reader reads on.

Measured 2026-12-19 on pi 1.1.0 (docs/research/agent-format-markers.md).
"""

from __future__ import annotations

import glob
import os

from hage.agent_api import Found, format_marker, newest_file, session_header_version

# CURRENT_SESSION_VERSION of the `type: session` header.
SESSION_VERSION = "3"


def session_version(root: str) -> Found:
    """The header `version` of the newest session file, one folder below the root."""
    looked_for = "version of the newest session file"
    newest = newest_file([os.path.join(glob.escape(root), "*", "*.jsonl")])
    if newest is None:
        return Found("ok", looked_for, "no file yet")
    try:
        version = session_header_version(newest)
    except OSError as exc:
        return Found("unknown", looked_for, "unreadable", reason=str(exc))
    return format_marker(looked_for, version, SESSION_VERSION, version == SESSION_VERSION)
