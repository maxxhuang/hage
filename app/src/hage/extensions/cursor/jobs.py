"""cursor-agent's background shells, read from the chat's store and `terminals/<n>.txt` (#791).

A shell call that moves to the background has a result with the shell id (field 9) and its pid
(field 11). Its output goes to `projects/<slug>/terminals/<n>.txt`: a header between `---` lines,
the output, and a footer with `exit_code`, `elapsed_ms` and `ended_at` once it ends. Measured on
cursor-agent 2026.11.22-e9042b2 (`docs/research/cursor-column.md` §9). A killed job's footer has
`exit_code: unknown` (cursor-agent 2026.12.15, #1033).
"""

from __future__ import annotations

import glob
import os
import re
from typing import Any, BinaryIO

from hage.agent_api import is_alive, job_row, one_line, stamp

from .store import TOOL_ID, TOOL_SHELL, TOOL_STARTED, Store, calls_of, ms_to_s, turns

SHELL_ID, SHELL_PID = 9, 11
OUTPUT_LIMIT = 16 * 1024
_FOOTER = re.compile(
    r"---\nexit_code: (?P<code>-?\d+|unknown)\nelapsed_ms: \d+\nended_at: (?P<at>\S+)\n---\s*\Z"
)
# In bytes: up to 4 for each UTF-8 character, so OUTPUT_LIMIT characters and the footer fit.
_TAIL_BYTES = 4 * OUTPUT_LIMIT + 1024
_CHUNK = 64 * 1024
_HEADER_OPEN = b"---\n"
_HEADER_CLOSE = b"\n---\n"


def background_jobs(store: Store, projects: str) -> list[dict[str, Any]]:
    """The chat's own background shells, in start order."""
    jobs = []
    for agent in turns(store, store.root()):
        for call in calls_of(store, agent):
            shell = call.message(TOOL_SHELL)
            result = shell.message(2) if shell else None
            variant = result.message(1) if result else None
            if variant is None or variant.varint(SHELL_ID) is None:
                continue
            job_id = str(variant.varint(SHELL_ID))
            args = shell.message(1)
            command = (args.text(1) if args else None) or ""
            label = (args.text(15) if args else None) or command or f"background terminal {job_id}"
            job = {
                "id": job_id,
                "toolUseId": call.text(TOOL_ID),
                "label": one_line(label),
                "command": command,
                "how": "moved",
                "startedAt": ms_to_s(call.varint(TOOL_STARTED)),
            }
            state, code, ended_at, output = _terminal(projects, job_id, variant.varint(SHELL_PID))
            jobs.append(job_row(job, state, code, ended_at, output))
    return jobs


def _terminal(
    projects: str, job_id: str, pid: int | None
) -> tuple[str, int | None, float | None, str | None]:
    """No footer: `running` while the pid runs or is unknown, else `ended`. Footer: by exit code,
    `unknown` = `stopped`. No file: `ended`, as nothing records the job."""
    found = glob.glob(os.path.join(glob.escape(projects), "*", "terminals", f"{job_id}.txt"))
    if not found:
        return "ended", None, None, None
    try:
        with open(found[0], "rb") as fh:
            fh.seek(max(_past_header(fh), fh.seek(0, os.SEEK_END) - _TAIL_BYTES))
            body = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return "ended", None, None, None
    footer = _FOOTER.search(body)
    if footer is None:
        state = "ended" if pid is not None and not is_alive(pid) else "running"
        return state, None, None, _clip(body)
    output = _clip(body[: footer.start()])
    if footer["code"] == "unknown":
        return "stopped", None, stamp(footer["at"]), output
    code = int(footer["code"])
    state = "done" if code == 0 else "failed"
    return state, code, stamp(footer["at"]), output


def _past_header(fh: BinaryIO) -> int:
    fh.seek(0)
    if fh.read(len(_HEADER_OPEN)) != _HEADER_OPEN:
        return 0
    fh.seek(_HEADER_OPEN.index(b"\n"))
    carry = b""
    while chunk := fh.read(_CHUNK):
        window = carry + chunk
        at = window.find(_HEADER_CLOSE)
        if at >= 0:
            return fh.tell() - len(window) + at + len(_HEADER_CLOSE)
        carry = window[1 - len(_HEADER_CLOSE) :]
    return 0


def _clip(output: str) -> str:
    text = output.rstrip("\n")
    return text[-OUTPUT_LIMIT:]
