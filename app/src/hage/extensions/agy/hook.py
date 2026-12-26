"""The `agy` side of the hook approval path: installing the shim into `hooks.json`.

agy's hook is a hook that decides first: `PreToolUse` runs before agy's own permission
check and blocks the agent while it waits (`docs/research/agy-approvals.md`). The facts
here are agy's: where hooks live, the named-group layout, the events, and the replies.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import replace
from pathlib import Path
from typing import Any

from hage.agent_api import (
    AgentSkill,
    HookCall,
    HookFileKind,
    HookPart,
    ReportedModel,
    backup,
    copy_shim,
    default_home,
    is_default_home,
    read_json,
    shim_current,
    write_json,
)

from . import dialog as agy_dialog
from . import policy as agy_policy
from .policy import Policy

HOOKS = "~/.gemini/config/hooks.json"
HOOKS_ENV = "HAGE_AGY_HOOKS"
SHIM_NAME = "agy-hook.py"
# agy loads skills at process start.
SKILL = AgentSkill("agy", "~/.gemini/config/skills", "HAGE_AGY_SKILLS")
# agy keys every hook group by a name (Herdr's is "herdr"); this one is ours. A home
# other than the default gets its own, so a test daemon never replaces the live one's.
GROUP = "hage"

# A backstop past the longest Deadline: agy SIGKILLs a hook at its timeout and denies the
# call (measured, #128). The other events never wait.
ASK_TIMEOUT = 3600
QUICK_TIMEOUT = 10
# The standing text for a session hage did not start (#531). agy runs it once, at the first
# prompt, and not on `--conversation` resume (measured 1.4.11, #403).
STANDING_EVENT = "SessionStart"


def shim_path(home: Path) -> Path:
    return home / SHIM_NAME


def group_name(home: Path) -> str:
    return GROUP if is_default_home(home) else f"{GROUP} {home}"


def hooks_path() -> Path:
    return Path(os.environ.get(HOOKS_ENV) or os.path.expanduser(HOOKS))


def install(home: Path, socket_path: Path) -> dict[str, Any]:
    target = shim_path(home)
    copy_shim(target)

    def handler(event: str, timeout: int, *extra: str) -> dict[str, Any]:
        command = shlex.join(
            [str(target), "--agent", "agy", "--event", event, *extra, "--socket", str(socket_path)]
        )
        return {"type": "command", "command": command, "timeout": timeout}

    path = hooks_path()
    hooks = read_json(path)
    saved = backup(path)
    hooks[group_name(home)] = {
        "PreToolUse": [{"matcher": "*", "hooks": [handler("PreToolUse", ASK_TIMEOUT)]}],
        "PostToolUse": [{"matcher": "*", "hooks": [handler("PostToolUse", QUICK_TIMEOUT)]}],
        "PreInvocation": [handler("PreInvocation", QUICK_TIMEOUT)],
        "PostInvocation": [handler("PostInvocation", QUICK_TIMEOUT)],
        "Stop": [handler("Stop", QUICK_TIMEOUT)],
        # No `--unless-env`: an agy that hage starts has no other route, so it gets it too.
        STANDING_EVENT: [handler(STANDING_EVENT, QUICK_TIMEOUT, "--standing")],
    }
    write_json(path, hooks)
    return {"installed": True, "shim": str(target), "settings": str(path), "backup": saved}


def uninstall(home: Path) -> dict[str, Any]:
    path = hooks_path()
    hooks = read_json(path)
    group = group_name(home)
    removed = 1 if group in hooks else 0
    saved = backup(path) if removed else None
    if removed:
        del hooks[group]
        write_json(path, hooks)
    target = shim_path(home)
    existed = target.exists()
    if existed:
        target.unlink()
    return {
        "removed": removed,
        "shim": str(target) if existed else None,
        "settings": str(path),
        "backup": saved,
    }


def _dead(hooks: dict[str, Any]) -> dict[str, Path]:
    """Each hage group whose home's shim is gone, by group name."""
    homes = {
        name: default_home() if name == GROUP else Path(name.removeprefix(f"{GROUP} "))
        for name in hooks
        if name == GROUP or name.startswith(f"{GROUP} ")
    }
    return {name: home for name, home in homes.items() if not shim_path(home).exists()}


def dead_homes() -> list[Path]:
    return sorted(_dead(read_json(hooks_path())).values())


def prune() -> dict[str, Any]:
    """Removes the groups whose shim is gone, and no other."""
    path = hooks_path()
    hooks = read_json(path)
    dead = _dead(hooks)
    saved = backup(path) if dead else None
    if dead:
        write_json(path, {k: v for k, v in hooks.items() if k not in dead})
    return {
        "removed": len(dead),
        "homes": [str(h) for h in sorted(dead.values())],
        "settings": str(path),
        "backup": saved,
    }


def ask_timeout(home: Path) -> float:
    try:
        return float(
            read_json(hooks_path())[group_name(home)]["PreToolUse"][0]["hooks"][0]["timeout"]
        )
    except KeyError, IndexError, TypeError, ValueError:
        return ASK_TIMEOUT


def gone(home: Path, age: float, agent_alive: bool | None) -> tuple[str, str]:
    """The result and note of a hook ask whose shim ended with no hage answer. agy blocks
    the call on every such end: Esc, its own exit, and its hook timeout (measured, #121)."""
    timeout = ask_timeout(home)
    if agent_alive is False:
        return "not-run", "agy exited"
    # The ask is made a moment after agy starts the hook, so it is a little younger.
    if age >= timeout - 1:
        return "not-run", f"agy's hook timeout ({timeout:g} s) blocked the call"
    if agent_alive:
        return "not-run", "the turn was interrupted (Esc)"
    return "not-run", "the turn was interrupted (Esc) or agy exited"


def state(home: Path) -> dict[str, Any]:
    group = read_json(hooks_path()).get(group_name(home))
    installed = group is not None
    standing = isinstance(group, dict) and STANDING_EVENT in group
    target = shim_path(home)
    return {
        "installed": installed,
        "shim": str(target),
        "kind": HookFileKind.SHIM,
        "shimPresent": target.exists(),
        "standing": standing,
        "stale": target.exists() and (not shim_current(target) or not standing),
        # agy has no switch that turns every hook off (none found in 1.3.1).
        "disabledBy": None,
        "available": installed and target.exists(),
        "settings": str(hooks_path()),
    }


# -- reading an event, and the reply ----------------------------------------

WRITE_TOOLS = (
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "sed_file",
    "notebook_edit",
)
# File writes are opt-in (#128). URL reads are what agy's request-review asks in accept-edits,
# which hage's flag turns off on an agy it starts (#174).
ASK_TOOLS: tuple[str, ...] = ("run_command", "send_command_input", "read_url_content")
# Seconds hage holds an ask on a foreign agy before it replies "no decision" and agy's policy
# decides.
ASK_DEADLINE = 60
# The model's question to the human. agy shows it in its own terminal, and no hook
# reply can answer it, so hage only shows that agy waits.
QUESTION_TOOL = "ask_question"

_KINDS = {
    "run_command": "execute",
    "send_command_input": "execute",
    "view_file": "read",
    "list_dir": "read",
    "grep_search": "search",
    "find_by_name": "search",
    "read_url_content": "fetch",
    "search_web": "fetch",
}
_KINDS.update({name: "edit" for name in WRITE_TOOLS})

DENY = {"optionId": "reject_once", "name": "Deny", "kind": "reject_once"}
OPTIONS = [{"optionId": "allow_once", "name": "Allow", "kind": "allow_once"}, DENY]


# agy's `--effort` values: a model id ends with its effort (`gemini-4-argon-high`).
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def reported_model(name: Any) -> ReportedModel | None:
    """`modelName`, on every hook payload: the base id and the effort of its suffix."""
    if not isinstance(name, str) or not name:
        return None
    base, _, suffix = name.rpartition("-")
    return ReportedModel(base, suffix) if base and suffix in EFFORTS else ReportedModel(name)


def read(event: str | None, payload: dict[str, Any]) -> HookCall:
    workspaces = payload.get("workspacePaths") or []
    common = {
        "agent_session_id": payload.get("conversationId"),
        "cwd": workspaces[0] if workspaces else "",
        "transcript_path": payload.get("transcriptPath") or "",
        "payload": payload,
        "model": reported_model(payload.get("modelName")),
    }
    step = payload.get("stepIdx")
    key = str(step) if step is not None else None
    tool = payload.get("toolCall") or {}
    name = tool.get("name")
    if event == "PreToolUse" and name == QUESTION_TOOL:
        return HookCall(
            action="observe", tool_name=name, call_key=key, tool_call=_question(tool), **common
        )
    if event == "PreToolUse" and name:
        return HookCall(
            action="ask",
            tool_name=name,
            call_key=key,
            tool_call=_tool_call(tool),
            options=OPTIONS,
            **common,
        )
    if event == "PostToolUse":
        return HookCall(action="end", tool_name=name, call_key=key, **common)
    if event == "Stop":
        return HookCall(action="end", turn_end=True, **common)
    if event == "PostInvocation":
        return HookCall(action="end", **common)
    if event == "PreInvocation":
        # No model call runs while agy waits at a question, so a question still open here
        # was left: Esc, then a new prompt.
        return HookCall(
            action="end",
            end_result="not-run",
            end_note="agy called its model again; the question got no answer",
            **common,
        )
    return HookCall(action="pass", **common)


def by_policy(hook: HookCall, policy: Policy) -> HookCall:
    """Offer only what means the same under agy's policy. A gating policy turns a hook
    allow into agy's dialog (#162), so hage offers no Allow there; on a foreign session agy's
    dialog asks at once. An unknown policy keeps Deny and lets agy decide (a hand-back)."""
    if policy.gate == "open":
        return hook
    tool_call = {**hook.tool_call, "agentPolicy": policy.to_json()}
    foreign_pass = None
    if policy.gate == "gating":
        foreign_pass = (
            f"agy's policy {policy.value} ({policy.source}) asks at agy's own"
            " dialog; a hage allow would only open it"
        )
    return replace(hook, tool_call=tool_call, options=[DENY], foreign_pass=foreign_pass)


def decision(option: dict[str, Any]) -> dict[str, Any]:
    if option.get("kind") == "allow_once":
        return {"decision": "allow", "reason": "The user allowed this tool call in hage."}
    return {"decision": "deny", "reason": "The user denied this tool call in hage."}


def closed(reason: str) -> dict[str, Any]:
    return {"decision": "deny", "reason": f"hage: {reason}"}


def _tool_call(tool: dict[str, Any]) -> dict[str, Any]:
    name = tool.get("name") or "?"
    args = tool.get("args") or {}
    subject = (
        args.get("CommandLine")
        or args.get("TargetFile")
        or args.get("AbsolutePath")
        or args.get("toolSummary")
        or ""
    )
    title = f"{name}({str(subject).splitlines()[0][:120]})" if subject else name
    call: dict[str, Any] = {
        "kind": _KINDS.get(name, "other"),
        "name": name,
        "title": title,
        "rawInput": args,
        "status": "pending",
    }
    if name == "write_to_file" and args.get("TargetFile"):
        call["content"] = [
            {
                "type": "diff",
                "path": args["TargetFile"],
                "oldText": _existing(args["TargetFile"]),
                "newText": args.get("CodeContent") or "",
            }
        ]
    return call


def _question(tool: dict[str, Any]) -> dict[str, Any]:
    args = tool.get("args") or {}
    asked = [q.get("question") for q in args.get("questions") or [] if isinstance(q, dict)]
    return {
        "kind": "other",
        "name": QUESTION_TOOL,
        "title": "agy waits for an answer in its terminal",
        "rawInput": args,
        "status": "pending",
        "questions": [q for q in asked if q],
    }


def _existing(path: str) -> str | None:
    try:
        return Path(path).read_text()
    except OSError, ValueError, UnicodeDecodeError:
        return None


class AgyHook(HookPart):
    """A hook that decides first."""

    skill = SKILL
    ask_tools = ASK_TOOLS
    standing_session_key = "conversationId"
    # On a foreign agy its hook decides first, so an ask nobody answers must end before agy's
    # hook timeout. An agy that hage starts has none: no decision would run the call (#174).
    ask_deadline = ASK_DEADLINE
    # Its app-created sessions have no ACP gate, so the hook asks for them too.
    gated_in_band = False

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        # agy starts its hook itself (measured, #121).
        hook = replace(read(event, payload), agent_pid=parent_pid)
        return by_policy(hook, agy_policy.read(parent_pid)) if hook.action == "ask" else hook

    def install(self, home: Path, socket_path: Path) -> dict[str, Any]:
        return install(home, socket_path)

    def uninstall(self, home: Path) -> dict[str, Any]:
        return uninstall(home)

    def state(self, home: Path) -> dict[str, Any]:
        return state(home)

    def dead_homes(self) -> list[Path]:
        return dead_homes()

    def prune(self) -> dict[str, Any]:
        return prune()

    def refresh(self, home: Path, socket_path: Path) -> None:
        """A current shim is enough, unless the standing handler is missing."""
        if state(home)["standing"]:
            copy_shim(shim_path(home))
        else:
            install(home, socket_path)

    def standing_reply(self, text: str) -> dict[str, Any] | None:
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        return decision(option)

    def closed(self, reason: str) -> dict[str, Any]:
        return closed(reason)

    def watch_dialog(self, agent_pid: int) -> agy_dialog.DialogLog | None:
        """agy's own dialog opens with no hook event; only its log shows it (#175)."""
        return agy_dialog.watch(agent_pid)

    def gone(self, home: Path, age: float, agent_alive: bool | None) -> tuple[str, str]:
        return gone(home, age, agent_alive)
