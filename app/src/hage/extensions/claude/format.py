"""claude's format check (#962): the `version` of the newest transcript record that has one,
against the range measured for the writer that the record's `entrypoint` names."""

from __future__ import annotations

import glob
import os

from hage.agent_api import FORMAT_FIX, Check, Found, Paths, format_marker, newest_file, version_in

from .transcripts import claude_format_marker

CHECK = "claude-format"
LOOKED_FOR = "the version of the newest claude transcript record"
# The lowest measured claude version in docs/research/agent-format-markers.md (the channel range).
FLOOR = "2.1.285"
# Measured 2026-12-19: the CLI (2.1.311) and claude-agent-acp 0.89.1 with its bundled Claude Code.
CLI = (FLOOR, "2.1.311")
SDK_TS = (FLOOR, "2.1.293")
RANGES = {"cli": CLI, "sdk-cli": CLI, "sdk-ts": SDK_TS}
TESTED = f"cli and sdk-cli {CLI[0]} to {CLI[1]}, sdk-ts {SDK_TS[0]} to {SDK_TS[1]}"


def doctor_check(root: str) -> Check:
    return Check(CHECK, "file", FORMAT_FIX, _probe(root))


def _probe(root: str):
    def probe(_: Paths) -> Found:
        newest = newest_file([os.path.join(glob.escape(os.path.expanduser(root)), "*", "*.jsonl")])
        if newest is None:
            return Found("ok", LOOKED_FOR, "no file yet")
        try:
            marker = claude_format_marker(newest)
        except OSError as exc:
            return Found("unknown", LOOKED_FOR, newest, reason=f"could not read it ({exc})")
        version, writer = marker if marker else (None, None)
        found = None if version is None else f"{version} ({writer or 'no entrypoint'})"
        matches = version is not None and writer in RANGES and version_in(version, *RANGES[writer])
        return format_marker(LOOKED_FOR, found, TESTED, matches)

    return probe
