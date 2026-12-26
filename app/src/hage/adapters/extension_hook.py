"""An extension hage writes into an agent's own extension folder (omp, pi, OpenCode).

It holds a connection that tells the daemon the agent's process is alive; its drop tells the
daemon at once that it is not, also on SIGKILL. omp also reports its own dialog through it
(`omp_hook`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..paths import is_default_home
from .base import HookCall, HookPart
from .hook_files import STARTED_ENV, HookFileKind, InstallWrite

TEMPLATE = Path(__file__).with_name("hage_extension.ts")
FILE_NAME = "hage.ts"
_SOCKET_SLOT = '"__HAGE_SOCKET__"'
_AGENT_SLOT = '"__HAGE_AGENT__"'
_SOCKET_LINE = re.compile(r'^const SOCKET = (".*");$', re.MULTILINE)


@dataclass(frozen=True)
class ExtensionHook:
    agent: str
    folder: str | Callable[[], str]
    folder_env: str
    # What the agent loses without it: "asks" (omp's dialog) or "liveness" (pi).
    reach: str = "asks"
    # The agent's name for the file: "extension" (omp, pi) or "plugin" (OpenCode).
    kind: HookFileKind = HookFileKind.EXTENSION
    template: Path = TEMPLATE

    def path(self, home: Path) -> Path:
        """The agent loads every file in the folder, so a home other than the default gets
        its own file and never replaces the live one's (#70)."""
        name = FILE_NAME
        if not is_default_home(home):
            digest = hashlib.sha256(str(home.expanduser().resolve()).encode()).hexdigest()[:8]
            name = f"hage-{digest}.ts"
        folder = self.folder() if callable(self.folder) else self.folder
        return Path(os.environ.get(self.folder_env) or os.path.expanduser(folder)) / name

    def render(self, socket_path: Path | str) -> str:
        return (
            self.template.read_text()
            .replace(_SOCKET_SLOT, json.dumps(str(socket_path)), 1)
            .replace(_AGENT_SLOT, json.dumps(self.agent))
        )

    def install(self, home: Path, socket_path: Path) -> dict[str, Any]:
        target = self.path(home)
        text = self.render(socket_path)
        if not target.exists():
            written = InstallWrite.CREATED
        elif target.read_text() == text:
            written = InstallWrite.CURRENT
        else:
            written = InstallWrite.REWRITTEN
        if written is not InstallWrite.CURRENT:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return {
            "installed": True,
            "shim": str(target),
            "settings": str(target),
            "written": written,
            "backup": None,
        }

    def uninstall(self, home: Path) -> dict[str, Any]:
        target = self.path(home)
        existed = target.exists()
        if existed:
            target.unlink()
        return {
            "removed": 1 if existed else 0,
            "shim": str(target) if existed else None,
            "settings": str(target),
            "backup": None,
        }

    def refresh(self, home: Path, socket_path: Path) -> None:
        """A stale extension keeps the socket it was installed with."""
        target = self.path(home)
        target.write_text(self.render(installed_socket(target) or socket_path))

    def state(self, home: Path) -> dict[str, Any]:
        target = self.path(home)
        present = target.exists()
        socket = installed_socket(target) if present else None
        return {
            "installed": present,
            "shim": str(target),
            "kind": self.kind,
            "shimPresent": present,
            "stale": present and (socket is None or target.read_text() != self.render(socket)),
            # `--no-extensions` skips it, per process; nothing turns it off for all.
            "disabledBy": None,
            "available": present,
            "settings": str(target),
            "socket": socket,
            "reach": self.reach,
            # A file from before #531 gives no standing text to a terminal session.
            "standing": present and STANDING_METHOD in target.read_text(),
        }


STANDING_ENV = "HAGE_STANDING"
STANDING_METHOD = "hook.standing"
# hage's question tool for a created omp or pi session (#425): `hage.ts` registers it when
# the agent's process has this variable, and opens a Question ask through its connection.
QUESTION_TOOL = "ask_user"
QUESTION_ENV = "HAGE_QUESTION_TOOL"


def standing_env(standing: str | None) -> dict[str, str] | None:
    """The agent process's environment for the standing text: the extension appends it to
    the system prompt at each `before_agent_start` (#349)."""
    return {STANDING_ENV: standing} if standing else None


def created_env(standing: str | None) -> dict[str, str]:
    """The environment of an agent process hage starts: the standing text, the name of
    hage's question tool, which `hage.ts` registers only when it sees it (#425), and the
    marker that keeps `hage.ts` from asking the daemon for the text (#531)."""
    return {STARTED_ENV: "1", QUESTION_ENV: QUESTION_TOOL, **(standing_env(standing) or {})}


QUESTION_EVENT = "question"
# `hage.ts` sends it at the agent's `agent_end` in a terminal session: a turn ended.
TURN_END_EVENT = "agent_end"
DECLINE = "decline"


def _choices(options: Any) -> list[str]:
    """A string option, or the `label` of an object option, which omp's model sends (#433)."""
    texts = (o.get("label") if isinstance(o, dict) else o for o in options or [])
    return [str(t) for t in texts if t is not None]


def question_call(payload: dict[str, Any]) -> HookCall:
    """`hage.ts`'s question tool asks: a Question ask held open until a human answers it,
    with no Deadline. The agent waits on the tool's result, so the ask is `hook_only`."""
    common = {
        "agent_session_id": payload.get("sessionId"),
        "cwd": payload.get("cwd") or "",
        "transcript_path": payload.get("sessionFile") or "",
        "payload": payload,
    }
    asked = payload.get("questions") if isinstance(payload.get("questions"), list) else []
    questions = _distinct(
        [
            {
                "question": str(q.get("question")),
                "header": str(q.get("header") or ""),
                "choices": _choices(q.get("options")),
                "multiSelect": bool(q.get("multiSelect")),
            }
            for q in asked
            if isinstance(q, dict) and q.get("question")
        ]
    )
    key = payload.get("toolCallId")
    if not questions or not isinstance(key, str) or not key:
        return HookCall(action="pass", **common)
    title = questions[0]["question"] if len(questions) == 1 else f"{len(questions)} questions"
    tool_call = {
        "toolCallId": key,
        "kind": "other",
        "name": QUESTION_TOOL,
        "title": title,
        "rawInput": {"questions": asked},
        "status": "pending",
        "questions": [q["question"] for q in questions],
    }
    options = [
        {"optionId": "answer", "name": "Answer", "kind": "answer", "questions": questions},
        {
            "optionId": DECLINE,
            "name": "Decline to answer",
            "kind": "reject_once",
            "takesFeedback": True,
        },
    ]
    return HookCall(
        action="ask",
        tool_name=QUESTION_TOOL,
        call_key=key,
        tool_call=tool_call,
        options=options,
        hook_only=True,
        **common,
    )


def _distinct(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Answers are keyed by question text, so two questions never share one."""
    seen: dict[str, int] = {}
    for q in questions:
        seen[q["question"]] = seen.get(q["question"], 0) + 1
        if seen[q["question"]] > 1:
            q["question"] = f"{q['question']} ({seen[q['question']]})"
    return questions


def installed_socket(target: Path) -> str | None:
    try:
        found = _SOCKET_LINE.search(target.read_text())
    except OSError:
        return None
    return json.loads(found.group(1)) if found else None


class ExtensionHookPart(HookPart):
    """The hook part of an agent whose hook source is this extension."""

    extension: ExtensionHook
    standing_session_key = "sessionId"

    def install(self, home: Path, socket_path: Path) -> dict[str, Any]:
        return self.extension.install(home, socket_path)

    def uninstall(self, home: Path) -> dict[str, Any]:
        return self.extension.uninstall(home)

    def state(self, home: Path) -> dict[str, Any]:
        return self.extension.state(home)

    def refresh(self, home: Path, socket_path: Path) -> None:
        self.extension.refresh(home, socket_path)

    def standing_reply(self, text: str) -> dict[str, Any] | None:
        return {"text": text}

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        """Only the question tool's ask is answered through here: the agent's own dialog
        (omp's Approve/Deny) is observed and never answered by hage."""
        if call.tool_name != QUESTION_TOOL:
            return super().decision(option, call, answers, feedback)
        if option.get("kind") == "answer":
            return {"answers": answers or {}}
        return {"declined": True, **({"feedback": feedback} if feedback else {})}

    def closed(self, reason: str) -> dict[str, Any] | None:
        return {"cancelled": reason}
