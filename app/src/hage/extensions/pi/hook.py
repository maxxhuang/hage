"""The `pi` side of liveness: the extension omp uses, installed into pi's folder.

pi opens its session file only to append and closes it again, so `lsof` never links a
pi process to its session (measured, pi 0.80.3). The extension's held connection is the
link: it names the session and the pid, and its drop is the exit. pi has no gate, so
nothing else is reported, except hage's own question tool in a created session (#425).
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import (
    QUESTION_EVENT,
    TURN_END_EVENT,
    AgentSkill,
    ExtensionHook,
    ExtensionHookPart,
    HookCall,
    question_call,
)

EXTENSIONS = "~/.pi/agent/extensions"
EXTENSIONS_ENV = "HAGE_PI_EXTENSIONS"
HOOK = ExtensionHook("pi", EXTENSIONS, EXTENSIONS_ENV, reach="liveness")
# pi loads skills at process start.
SKILL = AgentSkill("pi", "~/.pi/agent/skills", "HAGE_PI_SKILLS")


def read(event: str | None, payload: dict[str, Any]) -> HookCall:
    if event == QUESTION_EVENT:
        return question_call(payload)
    return HookCall(
        action="hold" if event == "session_start" else "pass",
        turn_end=event == TURN_END_EVENT,
        agent_session_id=payload.get("sessionId"),
        cwd=payload.get("cwd") or "",
        transcript_path=payload.get("sessionFile") or "",
        payload=payload,
    )


class PiHook(ExtensionHookPart):
    extension = HOOK
    skill = SKILL

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        return read(event, payload)
