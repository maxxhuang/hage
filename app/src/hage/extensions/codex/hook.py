"""The `codex` side of the hook approval path (#378): its events, its replies, its install.

codex's `PermissionRequest` hook decides first: codex shows no dialog while the hook runs,
and silence, a failure or a timeout open codex's own dialog or its auto-review
(`docs/research/codex-permission-hook.md`, measured on 0.164.0). It fires only for a call
that needs approval. Its payload has no call id; the `PreToolUse` just before it has one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from hage.agent_api import (
    Ending,
    HookCall,
    HookFileKind,
    HookPart,
    OperationUnavailable,
    backup,
    copy_shim,
    described,
    is_default_home,
    lines_backwards,
    shim_current,
)

# Overridable so a test writes a config.toml of its own, never the user's.
CONFIG_ENV = "HAGE_CODEX_CONFIG"
SHIM_NAME = "codex-hook.py"
# Each entry's timeout is part of its trust hash. The ask's is above the largest Deadline:
# at it codex kills the shim and opens its dialog. codex clamps `Interrupt` to 3 s.
EVENTS = {"PermissionRequest": 3600, "PreToolUse": 10, "PostToolUse": 10, "Interrupt": 3}
DEFAULT_TIMEOUT = 600
ASK_DEADLINE = 60

PERMISSION = "PermissionRequest"
DENIED = "The user denied this tool call in hage."
ALLOW = {"optionId": "allow_once", "name": "Allow", "kind": "allow_once"}
DENY = {"optionId": "reject_once", "name": "Deny", "kind": "reject_once", "takesFeedback": True}

_KINDS = {"Bash": "execute", "apply_patch": "edit"}


def read(payload: dict[str, Any]) -> HookCall:
    event = payload.get("hook_event_name")
    common = {
        "agent_session_id": payload.get("session_id"),
        "cwd": payload.get("cwd") or "",
        "transcript_path": payload.get("transcript_path") or "",
        "tool_name": payload.get("tool_name"),
        "payload": payload,
    }
    call_id = payload.get("tool_use_id")
    if event == PERMISSION:
        return HookCall(
            action="ask",
            tool_call=_tool_call(payload),
            options=[ALLOW, DENY],
            match_key=_match_key(payload),
            **common,
        )
    if event == "PreToolUse" and call_id:
        return HookCall(action="bind", call_key=call_id, match_key=_match_key(payload), **common)
    if event == "PostToolUse" and call_id:
        # Also for a command that exits non-zero; never for a denied or aborted call.
        return HookCall(
            action="end",
            endings=(Ending(call_id, "ran", "dialog", "codex's PostToolUse: the call ran"),),
            **common,
        )
    if event == "Interrupt":
        return HookCall(
            action="end",
            end_result="not-run",
            end_note="codex's Interrupt: the turn was aborted (Esc or Ctrl-C)",
            **common,
        )
    return HookCall(action="pass", **common)


def decision(option: dict[str, Any], feedback: str | None = None) -> dict[str, Any]:
    """codex rejects a reply with any field it does not know, also `updatedInput`."""
    if option.get("kind") == "allow_once":
        chosen: dict[str, Any] = {"behavior": "allow"}
    else:
        message = DENIED + (f" The user said: {feedback}" if feedback else "")
        chosen = {"behavior": "deny", "message": message}
    return {"hookSpecificOutput": {"hookEventName": PERMISSION, "decision": chosen}}


def _match_key(payload: dict[str, Any]) -> str:
    """codex's `PreToolUse` input lacks the `description` its `PermissionRequest` adds."""
    command = (payload.get("tool_input") or {}).get("command")
    return json.dumps([payload.get("turn_id"), payload.get("tool_name"), command])


def _tool_call(payload: dict[str, Any]) -> dict[str, Any]:
    name = payload.get("tool_name") or "?"
    raw = payload.get("tool_input") or {}
    command = raw.get("command")
    if name == "apply_patch" and isinstance(command, str):
        subject = next(
            (
                line
                for line in command.splitlines()
                if line.startswith("*** ") and "Patch" not in line
            ),
            "",
        )
    else:
        subject = command or ""
    first = str(subject).splitlines()[0][:120] if subject else ""
    call: dict[str, Any] = {
        "kind": _KINDS.get(name, "other"),
        "name": name,
        "title": f"{name}({first})" if first else name,
        "rawInput": raw,
        "status": "pending",
    }
    agent_id = payload.get("agent_id")
    if isinstance(agent_id, str) and agent_id:
        call["subagent"] = described(agent_id, payload.get("agent_type"), {})
    if raw.get("description"):
        # The model's reason; an allow runs the call outside codex's sandbox.
        call["description"] = raw["description"]
    return call


# -- codex's reviewer: an Agent policy (#378) ----------------------------------
#
# Under `approvals_reviewer = "auto_review"` codex's own reviewer decides a call the hook
# leaves; hage makes no ask, as for claude's and pi's own `auto` mode. A value hage cannot
# read is an ask.

AUTO_REVIEW = "auto_review"


def by_reviewer(hook: HookCall, parent_pid: int | None) -> HookCall:
    turn = hook.payload.get("turn_id")
    reviewer, source = reviewer_of(parent_pid, hook.transcript_path, turn)
    if reviewer != AUTO_REVIEW:
        return hook
    return replace(
        hook,
        foreign_pass=(
            f"codex's approvals_reviewer is {AUTO_REVIEW} ({source}): its reviewer decides,"
            " not a person"
        ),
    )


def reviewer_of(
    parent_pid: int | None,
    transcript_path: str = "",
    turn_id: Any = None,
) -> tuple[str | None, str]:
    """The reviewer and where it came from: the turn's `turn_context` in the rollout, then
    the argv of the codex that runs the hook, then a `-p` profile file, then config.toml
    (with its legacy `[profiles.<name>]`).

    Only the rollout has a daemon-run turn's reviewer: the daemon's argv and config do not
    have what its client sent (`docs/research/codex-permission-hook.md` §9)."""
    if turn_id and (reviewer := _turn_reviewer(transcript_path, turn_id)) is not None:
        return reviewer, f"the turn's turn_context in {transcript_path}"
    argv = _argv(parent_pid) if parent_pid else []
    if "--approve-for-me" in argv:
        return AUTO_REVIEW, "codex's argv: --approve-for-me"
    for flag, value in zip(argv, argv[1:], strict=False):
        if flag in ("-c", "--config") and value.startswith("approvals_reviewer="):
            return value.split("=", 1)[1].strip("'\""), f"codex's argv: {flag} {value}"
    path = _config_for(transcript_path)
    profile = next(
        (v for f, v in zip(argv, argv[1:], strict=False) if f in ("-p", "--profile")), None
    )
    try:
        if profile:
            layered = path.parent / f"{profile}.config.toml"
            value = tomllib.loads(_read(layered)).get("approvals_reviewer")
            if value is not None:
                return value, str(layered)
        loaded = tomllib.loads(_read(path))
    except OSError, tomllib.TOMLDecodeError:
        return None, f"{path} could not be read"
    legacy = loaded.get("profile")
    if isinstance(legacy, str):
        value = ((loaded.get("profiles") or {}).get(legacy) or {}).get("approvals_reviewer")
        if value is not None:
            return value, f"{path} [profiles.{legacy}]"
    if "approvals_reviewer" in loaded:
        return loaded["approvals_reviewer"], str(path)
    return "user", f"codex's default: no approvals_reviewer in {path}"


def _turn_reviewer(transcript_path: str, turn_id: str) -> str | None:
    """codex writes a turn's `turn_context` at its start, so it is near the end."""
    for line in lines_backwards(transcript_path):
        if b'"turn_context"' not in line or turn_id.encode() not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        context = record.get("payload") or {}
        if record.get("type") == "turn_context" and context.get("turn_id") == turn_id:
            reviewer = context.get("approvals_reviewer")
            return reviewer if isinstance(reviewer, str) else None
    return None


def _config_for(transcript_path: str) -> Path:
    """The config of the codex home that wrote the rollout: `<home>/sessions/Y/M/D/…`."""
    if os.environ.get(CONFIG_ENV) or not transcript_path:
        return config_path()
    rollout = Path(transcript_path)
    if len(rollout.parents) > 4 and rollout.parents[3].name == "sessions":
        return rollout.parents[4] / "config.toml"
    return config_path()


def _argv(pid: int) -> list[str]:
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", "args=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return []
    return out.split()


# -- installing hage's tables into config.toml ----------------------------------
#
# codex keys each hook's trust by `<file>:<event>:<group>:<handler>`, so an entry appended to
# `hooks.json` loses its trust when another tool edits the groups before it. In
# `config.toml` the key is hage's own (#378). codex warns "prefer a single representation
# for this layer" when both files have hooks; that is the accepted cost.


def codex_home() -> str:
    return os.environ.get("CODEX_HOME") or "~/.codex"


def config_path() -> Path:
    chosen = os.environ.get(CONFIG_ENV)
    if chosen:
        return Path(chosen)
    return Path(os.path.expanduser(codex_home())) / "config.toml"


def shim_path(home: Path) -> Path:
    return home / SHIM_NAME


def trust_hash(event: str, command: str, timeout: int) -> str:
    """codex's `hook_hash` (measured against `hooks/list` `currentHash`, #377 and #382)."""
    ident = {
        "event_name": _snake(event),
        "hooks": [{"type": "command", "command": command, "timeout": timeout, "async": False}],
    }
    text = json.dumps(ident, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def install(home: Path, socket_path: Path) -> dict[str, Any]:
    path = config_path()
    rest = _without_block(_read(path), home)
    loaded = _parse(rest, path)
    # One plain command: codex's shell execs it, so the shim's parent is codex (#377 §5).
    command = shlex.join([str(shim_path(home)), "--agent", "codex", "--socket", str(socket_path)])
    key_file = path.resolve()
    lines = [_begin(home)]
    trust = []
    for event, timeout in EVENTS.items():
        index = len(_groups(loaded, event))
        lines += [
            f"[[hooks.{event}]]",
            f"[[hooks.{event}.hooks]]",
            'type = "command"',
            f"command = {_toml_string(command)}",
            f"timeout = {timeout}",
            "",
        ]
        key = f"{key_file}:{_snake(event)}:{index}:0"
        trust += [
            f"[hooks.state.{_toml_string(key)}]",
            f"trusted_hash = {_toml_string(trust_hash(event, command, timeout))}",
            "",
        ]
    block = "\n".join(lines + trust).rstrip("\n") + "\n" + _end(home) + "\n"
    text = (rest.rstrip("\n") + "\n\n" if rest.strip() else "") + block
    _parse(text, path, f"hage's tables would make {path} not valid TOML")
    copy_shim(shim_path(home))
    saved = backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return {"installed": True, "shim": str(shim_path(home)), "settings": str(path), "backup": saved}


def uninstall(home: Path) -> dict[str, Any]:
    path = config_path()
    text = _read(path)
    rest = _without_block(text, home)
    removed = len(EVENTS) if rest != text else 0
    saved = backup(path) if removed else None
    if removed:
        path.write_text(rest)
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


def state(home: Path) -> dict[str, Any]:
    """Whether a codex approval would reach hage: installed, trusted by codex, hooks on."""
    path = config_path()
    text = _read(path)
    target = shim_path(home)
    installed = _begin(home) in text.splitlines()
    try:
        loaded = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        loaded, unreadable = {}, f"{path} is not valid TOML: {exc}"
    else:
        unreadable = None
    trust = _trust(loaded, path, target) if installed and not unreadable else {}
    untrusted = sorted(e for e, s in trust.items() if s != "trusted")
    problem = unreadable or (
        f"codex does not trust hage's {', '.join(untrusted)} entry"
        f" ({', '.join(trust[e] for e in untrusted)}); run `hage hook install --agent codex`"
        " again"
        if untrusted
        else None
    )
    disabled = _disabled(loaded, path)
    return {
        "installed": installed,
        "shim": str(target),
        "kind": HookFileKind.SHIM,
        "shimPresent": target.exists(),
        "stale": target.exists() and not shim_current(target),
        "trust": trust,
        "unreadable": unreadable,
        "problem": problem,
        "disabledBy": disabled,
        "available": installed and target.exists() and problem is None and disabled is None,
        "settings": str(path),
    }


def _entries(loaded: dict[str, Any], path: Path, shim: Path) -> dict[str, tuple[str, str, int]]:
    """Hage's entry of each event it sits in: codex's trust key, the command and the timeout."""
    prefix = shlex.quote(str(shim)) + " "
    found = {}
    for event in EVENTS:
        for index, group in enumerate(_groups(loaded, event)):
            handlers = group.get("hooks") or [] if isinstance(group, dict) else []
            handler = handlers[0] if handlers and isinstance(handlers[0], dict) else {}
            command = handler.get("command")
            if isinstance(command, str) and command.startswith(prefix):
                key = f"{path.resolve()}:{_snake(event)}:{index}:0"
                found[event] = (key, command, handler.get("timeout") or DEFAULT_TIMEOUT)
                break
    return found


def _trust(loaded: dict[str, Any], path: Path, shim: Path) -> dict[str, str]:
    """codex's `trustStatus` for each of hage's entries, from where each sits now (hage's hash)."""
    states = (loaded.get("hooks") or {}).get("state") or {}
    found = {}
    for event, (key, command, timeout) in _entries(loaded, path, shim).items():
        stored = (states.get(key) or {}).get("trusted_hash")
        current = trust_hash(event, command, timeout)
        found[event] = (
            "untrusted" if stored is None else "trusted" if stored == current else "modified"
        )
    return {event: found.get(event, "missing") for event in EVENTS}


def entry_keys(home: Path) -> dict[str, str]:
    """The trust key codex gives each of hage's entries, by event, from config.toml now."""
    path = config_path()
    try:
        loaded = tomllib.loads(_read(path))
    except tomllib.TOMLDecodeError:
        return {}
    return {event: key for event, (key, _, _) in _entries(loaded, path, shim_path(home)).items()}


def _disabled(loaded: dict[str, Any], path: Path) -> str | None:
    features = loaded.get("features") or {}
    for key in ("hooks", "codex_hooks"):
        if features.get(key) is False:
            return f"[features] {key} = false is set in {path}"
    return None


def _groups(loaded: dict[str, Any], event: str) -> list[Any]:
    groups = (loaded.get("hooks") or {}).get(event) or []
    return groups if isinstance(groups, list) else []


def _snake(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _label(home: Path) -> str:
    return "hage" if is_default_home(home) else f"hage {home}"


def _begin(home: Path) -> str:
    return f"# >>> {_label(home)}: `hage hook install --agent codex`; uninstall removes it"


def _end(home: Path) -> str:
    return f"# <<< {_label(home)}"


def _without_block(text: str, home: Path) -> str:
    lines = text.splitlines(keepends=True)
    begin, end = _begin(home), _end(home)
    starts = [i for i, line in enumerate(lines) if line.rstrip("\n") == begin]
    if not starts:
        return text
    start = starts[0]
    stop = next(
        (i for i in range(start, len(lines)) if lines[i].rstrip("\n") == end), len(lines) - 1
    )
    before, after = "".join(lines[:start]), "".join(lines[stop + 1 :])
    if not after.strip():
        return before.rstrip("\n") + "\n" if before.strip() else ""
    return before + after


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except FileNotFoundError:
        return ""


def _parse(text: str, path: Path, why: str | None = None) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise OperationUnavailable(
            f"{why or f'{path} is not valid TOML'} ({exc}); hage changed nothing"
        ) from exc


def gone(age: float, agent_alive: bool | None) -> tuple[str, str]:
    """The shim ended with no hage answer. codex kills it on Esc or Ctrl-C (the turn ends)
    and at the entry's timeout (its dialog or reviewer then decides); its parent's exit is
    the shared daemon's or a --no-daemon TUI's (#377, #385)."""
    timeout = EVENTS[PERMISSION]
    if agent_alive is False:
        return "not-run", "the codex process that ran the hook exited"
    if age >= timeout - 1:
        return "unknown", f"codex's hook timeout ({timeout} s): its dialog or reviewer decides"
    return "not-run", "the turn was interrupted (Esc or Ctrl-C)"


class CodexHook(HookPart):
    """A hook that decides first."""

    # Foreign codex shows no dialog while hage holds the call: past it, codex's decides.
    ask_deadline = ASK_DEADLINE
    # Silence opens codex's own dialog, so `hage handback` lets codex decide.
    hands_back_to_dialog = True
    # Esc SIGKILLs the shim and fires `Interrupt` within 0.1 s: wait for it (#377 §5).
    drop_wait = 1.0

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        # The parent is the codex that runs the hook: its shared daemon or a --no-daemon TUI.
        # It can hold many sessions, so it is not `agent_pid` (#385).
        hook = read(payload)
        return by_reviewer(hook, parent_pid) if hook.action == "ask" else hook

    def install(self, home: Path, socket_path: Path) -> dict[str, Any]:
        return install(home, socket_path)

    def uninstall(self, home: Path) -> dict[str, Any]:
        return uninstall(home)

    def state(self, home: Path) -> dict[str, Any]:
        return state(home)

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        return decision(option, feedback)

    def answered_result(self, option: dict[str, Any]) -> str | None:
        # Any hook deny wins in codex, and it fires no PostToolUse for the call (#377 §4).
        return "not-run" if option.get("kind") == "reject_once" else None

    def gone(self, home: Path, age: float, agent_alive: bool | None) -> tuple[str, str]:
        return gone(age, agent_alive)
