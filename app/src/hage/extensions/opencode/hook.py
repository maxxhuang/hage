"""The OpenCode side of the hook: hage's plugin (`hage_plugin.ts`) and the reader of its messages."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hage.agent_api import (
    Ending,
    ExtensionHook,
    ExtensionHookPart,
    HookCall,
    UnsupportedOperation,
)

PLUGINS_ENV = "HAGE_OPENCODE_PLUGINS"
TEMPLATE = Path(__file__).with_name("hage_plugin.ts")
QUESTION_TOOL = "question"

# OpenCode's "always" writes a rule for the whole project into the user's store (#992).
_ALLOW = {"optionId": "once", "name": "Yes", "kind": "allow_once"}
_REJECT = {"optionId": "reject", "name": "No", "kind": "reject_once"}
_DECISIONS = {"allow_once": "once", "reject_once": "reject"}
_REPLIES = {
    "once": ("ran", "allowed once"),
    "always": ("ran", "allowed always"),
    "reject": ("not-run", "rejected"),
}
_KINDS = {"shell": "execute", "edit": "edit", "read": "read", "webfetch": "fetch"}


def plugins_folder() -> str:
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or "~/.config", "opencode", "plugins")


HOOK = ExtensionHook("opencode", plugins_folder, PLUGINS_ENV, template=TEMPLATE)

Common = dict[str, Any]
Reader = Callable[[Common, dict[str, Any]], HookCall]


def _key(payload: dict[str, Any]) -> str | None:
    key = payload.get("callKey")
    return key if isinstance(key, str) and key else None


def _hold(common: Common, payload: dict[str, Any]) -> HookCall:
    return HookCall(action="hold", **common)


def _turn_end(common: Common, payload: dict[str, Any]) -> HookCall:
    return HookCall(action="pass", turn_end=True, **common)


def _subagent(payload: dict[str, Any]) -> dict[str, Any]:
    asked = payload.get("subagent")
    if not isinstance(asked, dict) or not asked.get("id"):
        return {}
    return {"subagent": {"id": str(asked["id"]), "type": str(asked.get("type") or "")}}


def _ask(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    action = str(payload.get("action") or "tool")
    resources = [str(r) for r in payload.get("resources") or []]
    subject = resources[0].splitlines()[0][:120] if resources else ""
    call = {
        "toolCallId": key,
        "kind": _KINDS.get(action, "other"),
        "name": action,
        "title": f"{action}({subject})" if subject else action,
        "rawInput": {"resources": resources},
        "status": "pending",
        **_subagent(payload),
    }
    return HookCall(
        action="ask",
        tool_name=action,
        call_key=key,
        tool_call=call,
        options=[dict(_ALLOW), dict(_REJECT)],
        **common,
    )


def _question(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    asked = [q for q in payload.get("questions") or [] if isinstance(q, dict) and q.get("question")]
    call = {
        "kind": "other",
        "name": QUESTION_TOOL,
        "title": "OpenCode waits for an answer at its own dialog",
        "rawInput": {"questions": asked},
        "status": "pending",
        "questions": [str(q["question"]) for q in asked],
        **_subagent(payload),
    }
    return HookCall(
        action="observe", tool_name=QUESTION_TOOL, call_key=key, tool_call=call, **common
    )


def _ended(common: Common, ending: Ending) -> HookCall:
    return HookCall(action="end", endings=(ending,), **common)


def _replied(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    result, said = _REPLIES.get(payload.get("reply"), ("unknown", "answered"))
    return _ended(common, Ending(key, result, "dialog", f"{said} at OpenCode's own dialog"))


def _cancelled(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    return _ended(common, Ending(key, "not-run", "dialog", "cancelled at OpenCode's own dialog"))


def _finished(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    return _ended(common, Ending(key, "ran", "dialog", "OpenCode's tool call finished"))


def _failed(common: Common, payload: dict[str, Any]) -> HookCall:
    key = _key(payload)
    if key is None:
        return HookCall(action="pass", **common)
    said = " ".join(str(payload.get("error") or "").split())[:200]
    note = f"OpenCode's tool call failed: {said}" if said else "OpenCode's tool call failed"
    return _ended(common, Ending(key, "unknown", "nobody", note))


READERS: dict[str, Reader] = {
    "session.execution.started": _hold,
    "session.execution.succeeded": _turn_end,
    "session.execution.failed": _turn_end,
    "session.execution.interrupted": _turn_end,
    "permission.asked": _ask,
    "permission.replied": _replied,
    "form.created": _question,
    "form.cancelled": _cancelled,
    "session.tool.success": _finished,
    "session.tool.failed": _failed,
}


def read(event: str | None, payload: dict[str, Any]) -> HookCall:
    common = {
        "agent_session_id": payload.get("sessionId"),
        "cwd": payload.get("cwd") or "",
        "transcript_path": payload.get("sessionFile") or "",
        "payload": payload,
    }
    reader = READERS.get(event or "")
    return reader(common, payload) if reader else HookCall(action="pass", **common)


class OpencodeHook(ExtensionHookPart):
    """OpenCode's dialog stays open beside hage's ask, and whichever answers first decides."""

    extension = HOOK
    hands_back_to_dialog = True
    end_may_precede_ask = True
    held_process_writes_many = True

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        return read(event, payload)

    def state(self, home: Path) -> dict[str, Any]:
        state = super().state(home)
        return {**state, "shimCurrent": not state["stale"]}

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        decided = _DECISIONS.get(option.get("kind"))
        if decided is None:
            raise UnsupportedOperation(f"OpenCode takes no answer of kind {option.get('kind')!r}")
        return {"decision": decided}
