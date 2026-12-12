"""agy's own confirmation dialog, read from agy's debug log (#161, #175).

No hook, transcript record or title marks the dialog's open (`docs/research/agy-approvals.md`
§8.6). agy's debug log does: the process holds `log/cli-<start>.log` on fd 1 and 2, and
writes one line when the dialog opens and one when it ends. The log has no contract, so every
line is matched exactly: a line that does not match is not read, and nothing is guessed.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_LOG_NAME = re.compile(r"cli-\d{8}_\d{6}\.log")
_OPEN = re.compile(
    r'\] Surfacing tool confirmation: "(?P<tool>[A-Za-z0-9_]+)" at step (?P<step>\d+)\s*$'
)
_ANSWER = re.compile(
    r"\] Responding to tool confirmation: convID=(?P<conv>[0-9a-f-]+),"
    r" stepIdx=(?P<step>\d+), approved=(?P<ok>true|false),"
)
_ESC = re.compile(r'\] Interrupt cleared pending tool confirmation: "(?P<tool>[A-Za-z0-9_]+)"')
_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


@dataclass(frozen=True)
class DialogEvent:
    kind: Literal["open", "answer", "esc"]
    # agy's display name (`WriteToFile`) as the hook's tool name (`write_to_file`).
    tool: str | None = None
    step: str | None = None
    conversation_id: str | None = None
    approved: bool | None = None
    source: Literal["log", "transcript"] = "log"


def parse(line: str) -> DialogEvent | None:
    if m := _OPEN.search(line):
        return DialogEvent("open", tool=tool_name(m["tool"]), step=m["step"])
    if m := _ANSWER.search(line):
        return DialogEvent(
            "answer", step=m["step"], conversation_id=m["conv"], approved=m["ok"] == "true"
        )
    if m := _ESC.search(line):
        return DialogEvent("esc", tool=tool_name(m["tool"]))
    return None


def tool_name(display: str) -> str:
    return _CAMEL.sub("_", display).lower()


def log_of(pid: int) -> str | None:
    """agy's log file, open on the process's fd 1. None for a `-p` run (fd 1 is the
    stream-json pipe) or when the file does not look like agy's log."""
    path = _fd1(pid)
    if not path or not _LOG_NAME.fullmatch(os.path.basename(path)):
        return None
    if os.path.basename(os.path.dirname(path)) != "log":
        return None
    return path


def _fd1(pid: int) -> str | None:
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/{pid}/fd/1")
        except OSError:
            return None
    try:
        out = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "1", "-Fn"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return None
    return next((line[1:] for line in out.splitlines() if line.startswith("n")), None)


class Tail:
    """New whole lines of a file, from where it ended when the tail began."""

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            self._offset = os.path.getsize(path)
        except OSError:
            self._offset = 0
        self._rest = b""

    def lines(self) -> list[str]:
        try:
            with open(self.path, "rb") as f:
                if os.fstat(f.fileno()).st_size < self._offset:
                    self._offset, self._rest = 0, b""
                f.seek(self._offset)
                data = f.read()
        except OSError:
            return []
        self._offset += len(data)
        *whole, self._rest = (self._rest + data).split(b"\n")
        return [line.decode("utf-8", "replace") for line in whole]


class DialogLog:
    """The dialog events of one agy process. A No also shows in the transcript (the step's
    `ERROR` record), so each open dialog's transcript is read too."""

    def __init__(self, path: str) -> None:
        self._tail = Tail(path)
        self._open: dict[str, Tail | None] = {}

    @property
    def path(self) -> str:
        return self._tail.path

    def follow(self, step: str, transcript_path: str) -> None:
        self._open[step] = transcript_tail(transcript_path)

    def poll(self) -> list[DialogEvent]:
        events = [e for e in map(parse, self._tail.lines()) if e is not None]
        for event in events:
            if event.kind == "answer":
                self._open.pop(event.step or "", None)
            elif event.kind == "esc":
                self._open.clear()
        for step, tail in list(self._open.items()):
            if tail is not None and denied_in(tail, step):
                del self._open[step]
                events.append(DialogEvent("answer", step=step, approved=False, source="transcript"))
        return events


def watch(pid: int) -> DialogLog | None:
    path = log_of(pid)
    return DialogLog(path) if path else None


def denied_in(tail: Tail, step: str) -> bool:
    for line in tail.lines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(record, dict)
            and str(record.get("step_index")) == step
            and record.get("status") == "ERROR"
            and "user denied permission" in str(record.get("error") or "")
        ):
            return True
    return False


def transcript_tail(path: str) -> Tail | None:
    return Tail(path) if path and Path(path).is_file() else None
