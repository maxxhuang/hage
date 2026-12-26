"""The `claude` side of the hook approval path: the contract, and installing the shim.

Kept beside the adapter rather than in the daemon because every fact in here is
claude's — the payload shape, the decision schema, where settings live, and which
settings switch the whole mechanism off. The daemon owns the ask's lifetime and
nothing about its format.

The ask this builds is deliberately the *same shape* as an ACP
`session/request_permission`, so downstream — the store, `hage pending`, `hage show`,
`hage allow|deny` — cannot tell the two paths apart and does not have to.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from hage.agent_api import (
    STARTED_ENV,
    AgentSkill,
    Ending,
    HookCall,
    HookFileKind,
    HookPart,
    backup,
    copy_shim,
    described,
    read_json,
    shim_current,
    write_json,
)

from . import rules as claude_rules

# A shell comment on the end of the installed command. `shell: true`, so it runs
# harmlessly. An entry is ours only if it also names this home's shim: settings.json is
# shared by every hage home, and a test daemon must never rewire the live one's (#70).
MARKER = "# hage-permission-request"
SHIM_NAME = "claude-permission-request.py"
# Cursor runs this file too (#783), with its own payload: the shim steps aside for it.
SKIP_CURSOR = "--skip-if-key cursor_version --skip-if-event-case lower"

USER_SETTINGS = "~/.claude/settings.json"
MANAGED_SETTINGS = (
    "/Library/Application Support/ClaudeCode/managed-settings.json",
    "/etc/claude-code/managed-settings.json",
)
# Overridable so a test can install into a settings file of its own. Installing a hook
# is a change to the user's real machine; a test that had to write `~/.claude` to
# prove uninstall is exact would be the wrong kind of test.
SETTINGS_ENV = "HAGE_CLAUDE_SETTINGS"
# claude reloads a changed skill in a live session.
SKILL = AgentSkill("claude", "~/.claude/skills", "HAGE_CLAUDE_SKILLS")
MANAGED_ENV = "HAGE_CLAUDE_MANAGED_SETTINGS"
HOOK_EVENT = "PermissionRequest"
# claude shows its own dialog beside the hook and does not stop the hook when the dialog
# wins, so only these say an ask ended there (#61). They watch; they never decide.
OBSERVED_EVENTS = (
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PostToolBatch",
    "PermissionDenied",
)
OBSERVER_TIMEOUT = 30
# claude's turn end: the daemon reads the transcript at once, not at the next sweep.
TURN_EVENTS = ("Stop",)
# The standing text for a session hage did not start (#531): at start, resume, `/clear` and
# compaction. The shim waits about 1 s for the daemon; the entry's timeout is a backstop.
STANDING_EVENT = "SessionStart"
STANDING_TIMEOUT = 10
# claude's `tool_result` text for a No at its dialog (measured, 2.1.285).
REJECTED = "The user doesn't want to proceed with this tool use"
# The same No at a subagent's dialog, read from the subagent's PostToolBatch (measured, 2.1.285).
SUBAGENT_REJECTED = "Permission for this tool use was denied."
QUESTION_TOOL = "AskUserQuestion"
DENIED = "The user denied this tool call in hage."
PLAN_TOOL = "ExitPlanMode"
# claude writes the rejection 0.02 s before it stops the hook (measured, 2.1.285); a slower
# write is waited for this long before the ask is only unreachable.
DROP_WAIT = 1.0
DROP_TAIL = 1 << 20
PLAN_KEPT = "The user chose to keep planning in hage."
DENY_ONLY = {
    "optionId": "reject_once",
    "name": "No, and stop this tool call",
    "kind": "reject_once",
    "takesFeedback": True,
}
# The session mode each of claude's own plan choices sets (its plan dialog, 2.1.285). A hook
# allow with no mode leaves the session in `default`, whatever mode plan mode was entered from.
_PLAN_MODES = {"allow_always": "acceptEdits", "allow_once": "default"}

# There is no wait. An ask lives exactly as long as the agent's hook holds the connection
# open, because that is the only thing about the agent this app can actually observe. A
# clock here would let the app report `expired` while the agent is still at its dialog,
# which is a claim about a managed agent that is not true.
#
# Claude still needs a number, and defaults to 60 s when the entry states nothing, so the
# entry states a day. It is a kill switch for a hook nobody will ever answer, not a
# deadline for a human. Node's timer overflows above 2^31-1 ms (~24.8 days) and would then
# fire immediately, so this must stay well under that.
ENTRY_TIMEOUT = 24 * 3600

_AGENT_ID = re.compile(r"[A-Za-z0-9_-]+")

_EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
_KINDS = {
    "Bash": "execute",
    "BashOutput": "execute",
    "KillShell": "execute",
    "Write": "edit",
    "Edit": "edit",
    "MultiEdit": "edit",
    "NotebookEdit": "edit",
    "Read": "read",
    "NotebookRead": "read",
    "Glob": "search",
    "Grep": "search",
    "WebFetch": "fetch",
    "WebSearch": "fetch",
}


def read(payload: dict[str, Any]) -> HookCall:
    """One hook event. `PermissionRequest` carries no `tool_use_id`; `PreToolUse`
    carries it ~40 ms before, with the same prompt, tool and input (measured), so the
    two meet on `match_key`. The order is not fixed: the observers are async."""
    event = payload.get("hook_event_name") or HOOK_EVENT
    common = {
        "agent_session_id": payload.get("session_id"),
        "cwd": payload.get("cwd") or "",
        "transcript_path": payload.get("transcript_path") or "",
        "tool_name": payload.get("tool_name"),
        "payload": payload,
    }
    call_id = payload.get("tool_use_id")
    if event == HOOK_EVENT:
        tool_call, options = render_ask(payload)
        # A subagent's dialog waits for this hook, and its ask rule makes hage's allow void.
        hand_back = "subagent" in tool_call and "askRule" in tool_call
        return HookCall(
            action="ask",
            tool_call=tool_call,
            options=options,
            match_key=_match_key(payload),
            hand_back=hand_back,
            **common,
        )
    if event in TURN_EVENTS:
        return HookCall(action="pass", turn_end=True, **common)
    if event == "PreToolUse" and call_id:
        return HookCall(action="bind", call_key=call_id, match_key=_match_key(payload), **common)
    if event == "PostToolBatch":
        endings = tuple(
            _batch_ending(c)
            for c in payload.get("tool_calls") or []
            if isinstance(c, dict) and c.get("tool_use_id")
        )
        # An empty batch says nothing about any call; it must not end a handed-back ask.
        return HookCall(action="end" if endings else "pass", endings=endings, **common)
    if call_id and event in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        return HookCall(action="end", endings=(_ending(event, call_id, payload),), **common)
    return HookCall(action="pass", **common)


def dialog_rejection(transcript_path: str, call_id: str | None) -> Ending | None:
    """No and Esc at claude's dialog stop the hook with no end event; only the transcript
    `tool_result` says the human rejected the call. A subagent's call is in its own file."""
    if not transcript_path or not call_id:
        return None
    main = Path(transcript_path)
    for path in (main, *sorted(main.with_suffix("").glob("subagents/*.jsonl"))):
        for line in _tail_lines(path, call_id):
            for block in _tool_results(line):
                if block.get("tool_use_id") == call_id and _text(block).startswith(REJECTED):
                    return Ending(
                        call_id,
                        "not-run",
                        "dialog",
                        "claude's transcript: rejected at its dialog (No or Esc)",
                    )
    return None


def _tail_lines(path: Path, needle: str) -> list[str]:
    try:
        with path.open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - DROP_TAIL))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [line for line in data.splitlines() if needle in line]


def _tool_results(line: str) -> list[dict[str, Any]]:
    try:
        content = json.loads(line).get("message", {}).get("content")
    except json.JSONDecodeError, AttributeError:
        return []
    return (
        [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
        if isinstance(content, list)
        else []
    )


def _text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, list):
        content = next((c.get("text") for c in content if isinstance(c, dict)), "")
    return content if isinstance(content, str) else ""


def _match_key(payload: dict[str, Any]) -> str:
    return json.dumps(
        [payload.get("prompt_id"), payload.get("tool_name"), payload.get("tool_input")],
        sort_keys=True,
    )


def _ending(event: str, call_id: str, payload: dict[str, Any]) -> Ending:
    if event == "PermissionDenied":
        reason = payload.get("reason") or "no reason given"
        return Ending(
            call_id, "not-run", "policy", f"claude's PermissionDenied (auto mode): {reason}"
        )
    if event == "PostToolUseFailure":
        how = "was interrupted" if payload.get("is_interrupt") else "failed"
        error = str(payload.get("error") or "")[:300]
        return Ending(
            call_id,
            "ran",
            "dialog",
            f"claude's PostToolUseFailure: the tool ran and {how}: {error}",
        )
    return Ending(
        call_id, "ran", "dialog", "claude's PostToolUse: the tool ran", _used_answers(payload)
    )


def _batch_ending(call: dict[str, Any]) -> Ending:
    response = call.get("tool_response")
    text = response if isinstance(response, str) else ""
    if text.startswith(REJECTED):
        return Ending(
            call["tool_use_id"],
            "not-run",
            "dialog",
            f"claude's PostToolBatch: rejected at the dialog: {text[:500]}",
        )
    if text.startswith(SUBAGENT_REJECTED):
        return Ending(
            call["tool_use_id"],
            "not-run",
            "dialog",
            f"claude's PostToolBatch: rejected at the dialog (subagent): {text[:500]}",
        )
    if text.startswith(DENIED):
        return Ending(
            call["tool_use_id"], "not-run", "hage", "claude's PostToolBatch: denied in hage"
        )
    return Ending(
        call["tool_use_id"],
        "ran",
        "dialog",
        "claude's PostToolBatch: the tool ran",
        _used_answers(call),
    )


def _used_answers(call: dict[str, Any]) -> dict[str, Any] | None:
    if call.get("tool_name") != QUESTION_TOOL:
        return None
    answers = (call.get("tool_input") or {}).get("answers")
    return answers if isinstance(answers, dict) else None


def render_ask(payload: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The hook payload as a `toolCall` plus the options a human may pick.

    `toolCallId` is absent: the `PermissionRequest` payload carries none (measured). The
    daemon learns it from claude's own `PreToolUse` for the same call; see `read`.
    """
    name = payload.get("tool_name") or "?"
    raw = payload.get("tool_input") or {}
    tool_call: dict[str, Any] = {
        "kind": _KINDS.get(name, "other"),
        "name": name,
        "title": _title(name, raw),
        "rawInput": raw,
        "status": "pending",
    }
    content = _diffs(name, raw)
    if content:
        tool_call["content"] = content
    subagent = _subagent(payload)
    if subagent:
        tool_call["subagent"] = subagent
    # claude decides an `ask`-rule call at its own dialog and ignores a hook's allow (#123).
    rule = claude_rules.ask_rule_for(payload)
    if rule:
        tool_call["askRule"] = {"rule": rule[0], "file": rule[1]}
        return tool_call, [DENY_ONLY]
    return tool_call, _options(payload)


def _subagent(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Only a subagent's ask carries `agent_id` / `agent_type` (measured, 2.1.285). Its
    description and whether it runs in the background are in its `meta.json`."""
    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
        return None
    meta: dict[str, Any] = {}
    transcript = payload.get("transcript_path")
    if transcript:
        meta = read_json(
            Path(transcript).with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"
        )
    return described(agent_id, payload.get("agent_type"), meta)


def acp_parent(tool_call: dict[str, Any]) -> str | None:
    """On ACP only a subagent's ask names the `Agent` call that started it (claude-agent-acp
    0.89.1, measured)."""
    parent = ((tool_call.get("_meta") or {}).get("claudeCode") or {}).get("parentToolUseId")
    return parent if isinstance(parent, str) and parent else None


def acp_subagent(transcript: str | None, parent: str) -> dict[str, Any]:
    """The subagent whose `meta.json` has `toolUseId` = `parent`."""
    if transcript:
        folder = Path(transcript).with_suffix("") / "subagents"
        for path in sorted(folder.glob("agent-*.meta.json")):
            meta = read_json(path)
            if meta.get("toolUseId") == parent:
                return described(
                    path.name.removeprefix("agent-").removesuffix(".meta.json"), None, meta
                )
    return described(None, None, {})


def decision_for(
    option: dict[str, Any],
    payload: dict[str, Any],
    answers: dict[str, str] | None = None,
    feedback: str | None = None,
) -> dict[str, Any]:
    """The chosen option as the decision claude reads back.

    `updatedInput` is echoed unchanged on every allow: the app never edits what it was
    asked about, and claude falls back to the original anyway, but saying so explicitly
    keeps the reply readable as a record. The one addition is a Question's answers,
    which claude reads from `answers`, keyed by question text (measured, 2.1.285).
    """
    raw = payload.get("tool_input") or {}
    kind = option.get("kind")
    plan = payload.get("tool_name") == PLAN_TOOL
    if plan and kind in _PLAN_MODES:
        return {
            "behavior": "allow",
            "updatedInput": raw,
            "updatedPermissions": [
                {"type": "setMode", "mode": _PLAN_MODES[kind], "destination": "session"}
            ],
        }
    if kind == "allow_once":
        return {"behavior": "allow", "updatedInput": raw}
    if kind == "answer":
        return {"behavior": "allow", "updatedInput": {**raw, "answers": answers or {}}}
    if kind == "allow_always":
        return {
            "behavior": "allow",
            "updatedInput": raw,
            "updatedPermissions": _rules(payload),
        }
    # Never `interrupt`: rejecting decides about this tool and the agent carries on,
    # which is what the human picked. Aborting the turn is a different answer.
    message = PLAN_KEPT if plan else DENIED
    if feedback:
        message += " The user said: " + feedback
    return {"behavior": "deny", "message": message, "interrupt": False}


def _title(name: str, raw: dict[str, Any]) -> str:
    for key in ("command", "file_path", "path", "pattern", "url", "notebook_path"):
        if raw.get(key):
            return f"{name}({str(raw[key]).splitlines()[0][:120]})"
    return name


def _diffs(name: str, raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Rendered here because the hook carries none — unlike `session/request_permission`,
    which embeds the whole diff the agent already rendered.

    What the human sees is what the agent asked for, never a simulation of it: an
    `Edit` shows the two strings it named, not this app's guess at the resulting file.
    Only `Write` reads from disk, because there the old side genuinely is the file.
    """
    if name not in _EDIT_TOOLS:
        return []
    path = raw.get("file_path") or raw.get("notebook_path") or ""
    if name == "Write":
        return [
            {
                "type": "diff",
                "path": path,
                "oldText": _existing(path),
                "newText": raw.get("content", ""),
            }
        ]
    edits = raw.get("edits") if name == "MultiEdit" else [raw]
    return [
        {
            "type": "diff",
            "path": path,
            "oldText": edit.get("old_string"),
            "newText": edit.get("new_string") or edit.get("new_source") or "",
        }
        for edit in (edits or [])
        if isinstance(edit, dict)
    ]


def _existing(path: str) -> str | None:
    try:
        return Path(path).read_text()
    except OSError, ValueError, UnicodeDecodeError:
        return None


def _options(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """`reject_always` is absent, matching what claude itself offers over ACP.

    `allow_always` appears only when claude supplied rules for this call, and carries
    them verbatim into the ask — so the standing grant the human answers is the one that
    gets written, not a description of it.
    """
    if payload.get("tool_name") == QUESTION_TOOL:
        return _question_options(payload.get("tool_input") or {})
    if payload.get("tool_name") == PLAN_TOOL:
        return _plan_options()
    options = [{"optionId": "allow_once", "name": "Yes", "kind": "allow_once"}]
    suggestions = _rules(payload)
    if suggestions:
        options.append(
            {
                "optionId": "allow_always",
                "name": "Yes, and remember: " + _describe(suggestions),
                "kind": "allow_always",
            }
        )
    options.append(DENY_ONLY)
    return options


def _plan_options() -> list[dict[str, Any]]:
    """claude's own plan choices, in its order. Its optional rows are left out: a hook
    cannot clear the context, and hage cannot see whether auto or bypass mode is
    available to this session."""
    return [
        {
            "optionId": "allow_always",
            "name": "Yes, auto-accept edits",
            "kind": "allow_always",
            "label": "Yes, auto-accept edits",
        },
        {
            "optionId": "allow_once",
            "name": "Yes, manually approve edits",
            "kind": "allow_once",
            "label": "Yes, manually approve edits",
        },
        {
            "optionId": "reject_once",
            "name": "No, keep planning",
            "kind": "reject_once",
            "label": "No, keep planning",
            "takesFeedback": True,
        },
    ]


def _rules(payload: dict[str, Any]) -> list[Any]:
    """Only `addRules`. claude also suggests `setMode acceptEdits` and `addDirectories`
    for the session, which its own dialog does not offer for the same call (measured)."""
    return [
        s
        for s in payload.get("permission_suggestions") or []
        if isinstance(s, dict) and s.get("type") == "addRules"
    ]


def _question_options(raw: dict[str, Any]) -> list[dict[str, Any]]:
    questions = [
        {
            "question": q.get("question") or "",
            "header": q.get("header") or "",
            "choices": [o.get("label") for o in q.get("options") or [] if isinstance(o, dict)],
            "multiSelect": bool(q.get("multiSelect")),
        }
        for q in raw.get("questions") or []
        if isinstance(q, dict)
    ]
    return [
        {
            "optionId": "answer",
            "name": "Answer the questions",
            "kind": "answer",
            "questions": questions,
        },
        {
            "optionId": "reject_once",
            "name": "No, decline to answer",
            "kind": "reject_once",
            "takesFeedback": True,
        },
    ]


def _describe(suggestions: list[Any]) -> str:
    parts = []
    for rule in suggestions:
        if isinstance(rule, dict):
            value = rule.get("rules") or rule.get("ruleValue") or rule
            parts.append(json.dumps(value, sort_keys=True))
        else:
            parts.append(str(rule))
    return "; ".join(parts)[:300]


# -- installing the shim ------------------------------------------------------


def shim_path(home: Path) -> Path:
    return home / SHIM_NAME


_EVENTS = (HOOK_EVENT, *OBSERVED_EVENTS, *TURN_EVENTS, STANDING_EVENT)


def settings_path() -> Path:
    return Path(os.environ.get(SETTINGS_ENV) or os.path.expanduser(USER_SETTINGS))


def managed_paths() -> tuple[str, ...]:
    override = os.environ.get(MANAGED_ENV)
    return (override,) if override else MANAGED_SETTINGS


def install(home: Path, socket_path: Path) -> dict[str, Any]:
    """Explicit and reversible. A timestamped copy of settings.json is taken before
    anything is written, and exactly one entry is added."""
    target = shim_path(home)
    copy_shim(target)

    path = settings_path()
    settings = read_json(path)
    saved = backup(path)
    command = f"{target} --agent claude {SKIP_CURSOR} --socket {socket_path} {MARKER}"
    entries = {HOOK_EVENT: {"type": "command", "command": command, "timeout": ENTRY_TIMEOUT}}
    for event in (*OBSERVED_EVENTS, *TURN_EVENTS):
        entries[event] = {
            "type": "command",
            "command": command,
            "async": True,
            "timeout": OBSERVER_TIMEOUT,
        }
    entries[STANDING_EVENT] = {
        "type": "command",
        "command": f"{target} --agent claude {SKIP_CURSOR} --event {STANDING_EVENT} --standing"
        f" --unless-env {STARTED_ENV} --socket {socket_path} {MARKER}",
        "timeout": STANDING_TIMEOUT,
    }
    for event, entry in entries.items():
        groups = [g for g in _groups(settings, event) if not _ours(g, home)]
        # No `matcher` key at all. Measured in claude's own matcher: an absent matcher
        # matches every tool, while `"*"` is compiled as a regex, fails to compile, and
        # matches *nothing* — a hook that silently never fires.
        groups.append({"hooks": [entry]})
        settings = _with(settings, event, groups)
    write_json(path, settings)
    return {"installed": True, "shim": str(target), "settings": str(path), "backup": saved}


def uninstall(home: Path) -> dict[str, Any]:
    """Removes exactly its own entry. Anything else in `PermissionRequest` is left
    alone — this app did not put it there."""
    path = settings_path()
    settings = read_json(path)
    removed = 0
    for event in _EVENTS:
        groups = _groups(settings, event)
        kept = [g for g in groups if not _ours(g, home)]
        removed += len(groups) - len(kept)
        settings = _with(settings, event, kept)
    saved = backup(path) if removed else None
    if removed:
        write_json(path, settings)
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


def _homes(settings: dict[str, Any]) -> set[Path]:
    """The home of every hage entry: the folder of the shim its command runs."""
    return {
        Path(shim).parent
        for groups in (settings.get("hooks") or {}).values()
        for g in groups
        for h in g.get("hooks") or []
        if MARKER in (c := h.get("command") or "")
        and (shim := c.split(" ", 1)[0]).endswith(f"/{SHIM_NAME}")
    }


def _dead(settings: dict[str, Any]) -> list[Path]:
    return sorted(h for h in _homes(settings) if not shim_path(h).exists())


def dead_homes() -> list[Path]:
    return _dead(read_json(settings_path()))


def prune() -> dict[str, Any]:
    """Removes the entries whose shim is gone, and no other."""
    path = settings_path()
    settings = read_json(path)
    dead = _dead(settings)
    removed = 0
    for event in list(settings.get("hooks") or {}):
        groups = _groups(settings, event)
        kept = [g for g in groups if not any(_ours(g, home) for home in dead)]
        removed += len(groups) - len(kept)
        settings = _with(settings, event, kept)
    saved = backup(path) if removed else None
    if removed:
        write_json(path, settings)
    return {
        "removed": removed,
        "homes": [str(h) for h in dead],
        "settings": str(path),
        "backup": saved,
    }


def state(home: Path) -> dict[str, Any]:
    """Whether a prompt in a foreign session would actually reach this app.

    `installed` is not the question a human is asking — a hook that is installed under
    `disableAllHooks` never runs, and the honest answer is that foreign approval is
    unavailable, not that it is configured.
    """
    settings = read_json(settings_path())
    installed = any(_ours(g, home) for g in _groups(settings, HOOK_EVENT))
    observing = all(
        any(_ours(g, home) for g in _groups(settings, event)) for event in OBSERVED_EVENTS
    )
    turn_ends = _turn_ends(settings, home)
    standing = _standing(settings, home)
    target = shim_path(home)
    disabled = _disabled(settings)
    return {
        "installed": installed,
        "observing": observing,
        # A foreign session's turn end reaches hage at once, not at the next sweep.
        "turnEnds": turn_ends,
        # A session hage did not start gets the standing text at its start (#531).
        "standing": standing,
        # Asks reach hage, but hage cannot see answers given at claude's own dialog.
        "partial": installed and not observing,
        "shim": str(target),
        "kind": HookFileKind.SHIM,
        "shimPresent": target.exists(),
        # An older shim keeps answering Cursor sessions, which claude's entries must leave alone (#792).
        "shimCurrent": target.exists() and shim_current(target),
        # An entry from before `--agent`, or before the Cursor skip, is stale too, and so is
        # an install from before the turn-end entries.
        "stale": target.exists()
        and (
            not shim_current(target) or _outdated(settings, home) or not turn_ends or not standing
        ),
        "disabledBy": disabled,
        "available": installed and target.exists() and disabled is None,
        "settings": str(settings_path()),
    }


def _disabled(user: dict[str, Any]) -> str | None:
    if user.get("disableAllHooks") is True:
        return f"disableAllHooks is set in {settings_path()}"
    for candidate in managed_paths():
        managed = read_json(Path(candidate))
        if managed.get("disableAllHooks") is True:
            return f"disableAllHooks is set in {candidate}"
        # Only counts where it is declared: the setting is documented as taking effect
        # when set in managed settings, and this app's hook is a user hook.
        if managed.get("allowManagedHooksOnly") is True:
            return f"allowManagedHooksOnly is set in {candidate}"
    return None


def _turn_ends(settings: dict[str, Any], home: Path) -> bool:
    return all(any(_ours(g, home) for g in _groups(settings, event)) for event in TURN_EVENTS)


def _standing(settings: dict[str, Any], home: Path) -> bool:
    return any(_ours(g, home) for g in _groups(settings, STANDING_EVENT))


def _outdated(settings: dict[str, Any], home: Path) -> bool:
    return any(
        " --agent " not in (c := h.get("command") or "") or SKIP_CURSOR not in c
        for event in _EVENTS
        for g in _groups(settings, event)
        if _ours(g, home)
        for h in g.get("hooks") or []
    )


def _ours(group: dict[str, Any], home: Path) -> bool:
    prefix = f"{shim_path(home)} "
    return any(
        MARKER in (c := h.get("command") or "") and c.startswith(prefix)
        for h in group.get("hooks") or []
    )


def _groups(settings: dict[str, Any], event: str) -> list[dict[str, Any]]:
    return list((settings.get("hooks") or {}).get(event) or [])


def _with(settings: dict[str, Any], event: str, groups: list[dict[str, Any]]) -> dict[str, Any]:
    hooks = dict(settings.get("hooks") or {})
    if groups:
        hooks[event] = groups
    else:
        hooks.pop(event, None)
    settings = {**settings, "hooks": hooks}
    if not hooks:
        settings.pop("hooks")
    return settings


class ClaudeHook(HookPart):
    """`claude` consults its `PermissionRequest` hook *before* its own dialog and falls
    through to the dialog when the hook returns no decision, so every failure lands back on
    the terminal rather than on `allow`."""

    drop_wait = DROP_WAIT
    skill = SKILL
    standing_session_key = "session_id"
    # A subagent's dialog shows only after the hook ends with no decision (measured, 2.1.285).
    hands_back_to_dialog = True

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        return read(payload)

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
        """A current shim is enough, unless an entry names no agent, lacks the Cursor skip, or the
        turn-end or standing entries are missing: then they are rewritten."""
        settings = read_json(settings_path())
        if (
            _outdated(settings, home)
            or not _turn_ends(settings, home)
            or not _standing(settings, home)
        ):
            install(home, socket_path)
        else:
            copy_shim(shim_path(home))

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        return {
            "hookSpecificOutput": {
                # Claude rejects the whole reply if this does not name the event it
                # asked about, so it is stated rather than echoed from the payload.
                "hookEventName": HOOK_EVENT,
                "decision": decision_for(option, call.payload, answers, feedback),
            }
        }

    def standing_reply(self, text: str) -> dict[str, Any] | None:
        return {"hookSpecificOutput": {"hookEventName": STANDING_EVENT, "additionalContext": text}}

    def dropped(self, transcript_path: str, call_id: str | None) -> Ending | None:
        return dialog_rejection(transcript_path, call_id)
