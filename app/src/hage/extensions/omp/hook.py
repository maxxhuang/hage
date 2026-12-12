"""The `omp` side of surface O: an extension that reports omp's own dialog to hage.

omp gates in its own terminal and no extension can answer for it, so hage only observes
(`docs/research/observe-only-signal.md`). omp emits `tool_approval_requested` /
`tool_approval_resolved` around its Approve/Deny dialog, keyed by `toolCallId`, and runs
its `ask` tool as a question dialog in every mode. The extension sends these to the
daemon, and holds one connection open per session so that its drop ends every wait.
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import (  # noqa: F401
    QUESTION_EVENT,
    TURN_END_EVENT,
    AgentSkill,
    Ending,
    ExtensionHook,
    ExtensionHookPart,
    HookCall,
    installed_socket,
    question_call,
)

EXTENSIONS = "~/.omp/agent/extensions"
EXTENSIONS_ENV = "HAGE_OMP_EXTENSIONS"
HOOK = ExtensionHook("omp", EXTENSIONS, EXTENSIONS_ENV)
# omp loads skills at process start.
SKILL = AgentSkill("omp", "~/.omp/agent/skills", "HAGE_OMP_SKILLS")

QUESTION_TOOL = "ask"
DENIED_BY_USER = "denied by user"

_KINDS = {
    "bash": "execute",
    "delete": "delete",
    "move": "move",
    "edit": "edit",
    "write": "edit",
    "read": "read",
    "fetch": "fetch",
}

extension_path = HOOK.path
render = HOOK.render
install = HOOK.install
uninstall = HOOK.uninstall
refresh = HOOK.refresh
state = HOOK.state


# -- reading an event -------------------------------------------------------


def read(event: str | None, payload: dict[str, Any]) -> HookCall:
    common = {
        "agent_session_id": payload.get("sessionId"),
        "cwd": payload.get("cwd") or "",
        "transcript_path": payload.get("sessionFile") or "",
        "payload": payload,
    }
    tool = payload.get("toolName")
    key = payload.get("toolCallId")
    if event == "session_start":
        return HookCall(action="hold", **common)
    if event == TURN_END_EVENT:
        return HookCall(action="pass", turn_end=True, **common)
    if event == QUESTION_EVENT:
        return question_call(payload)
    if event == "tool_approval_requested" and key:
        return HookCall(
            action="observe", tool_name=tool, call_key=key, tool_call=_tool_call(payload), **common
        )
    if event == "tool_execution_start" and tool == QUESTION_TOOL and key:
        return HookCall(
            action="observe", tool_name=tool, call_key=key, tool_call=_question(payload), **common
        )
    if event == "tool_approval_resolved" and key:
        return HookCall(action="end", tool_name=tool, endings=(_resolved(key, payload),), **common)
    if event == "tool_execution_end" and tool == QUESTION_TOOL and key:
        return HookCall(action="end", tool_name=tool, endings=(_answered(key, payload),), **common)
    return HookCall(action="pass", **common)


def _resolved(key: str, payload: dict[str, Any]) -> Ending:
    reason = payload.get("reason")
    if payload.get("approved") is True:
        return Ending(key, "ran", "dialog", "approved at omp's own dialog")
    if reason == DENIED_BY_USER:
        # omp reads Esc and Ctrl-C at its dialog as Deny, with this same reason.
        return Ending(key, "not-run", "dialog", "denied at omp's own dialog")
    return Ending(key, "not-run", "policy", f"omp refused it: {reason or 'no reason given'}")


def _answered(key: str, payload: dict[str, Any]) -> Ending:
    said = " ".join(str(payload.get("result") or "").split())[:200]
    if payload.get("isError"):
        return Ending(key, "unknown", "nobody", f"omp's question ended with an error: {said}")
    return Ending(
        key,
        "ran",
        "dialog",
        f"answered in omp's terminal: {said}" if said else "answered in omp's terminal",
    )


def _tool_call(payload: dict[str, Any]) -> dict[str, Any]:
    name = payload.get("toolName") or "?"
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    subject = args.get("command") or args.get("path") or args.get("file_path") or ""
    title = f"{name}({str(subject).splitlines()[0][:120]})" if subject else name
    call: dict[str, Any] = {
        "kind": _KINDS.get(name, "other"),
        "name": name,
        "title": title,
        "rawInput": args,
        "status": "pending",
    }
    if payload.get("reason"):
        call["reason"] = payload["reason"]
    return call


def _question(payload: dict[str, Any]) -> dict[str, Any]:
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    asked = [q.get("question") for q in args.get("questions") or [] if isinstance(q, dict)]
    return {
        "kind": "other",
        "name": QUESTION_TOOL,
        "title": "omp waits for an answer in its terminal",
        "rawInput": args,
        "status": "pending",
        "questions": [q for q in asked if q],
    }


class OmpHook(ExtensionHookPart):
    """Observe-only: omp gates in its own terminal and no extension can answer for it."""

    extension = HOOK
    skill = SKILL

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        return read(event, payload)
