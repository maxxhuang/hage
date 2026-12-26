"""The `cursor` side of the hook: tool events and the standing text, never a decision (#788).

Cursor waits for every hook and reads a permission hook's reply. hage's entries print nothing
for a call, so a Cursor call always runs under Cursor's own dialog, and the terminal answers
it. The file is `~/.cursor/hooks.json`; the installer keeps every entry it did not write.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Any

from hage.agent_api import (
    STARTED_ENV,
    AgentSkill,
    HookCall,
    HookFileKind,
    HookPart,
    OperationUnavailable,
    UnsupportedOperation,
    backup,
    copy_shim,
    read_json,
    shim_current,
    write_json,
)

HOOKS = "~/.cursor/hooks.json"
HOOKS_ENV = "HAGE_CURSOR_HOOKS"
SHIM_NAME = "cursor-hook.py"
STANDING_EVENT = "sessionStart"
STOP_EVENT = "stop"
OBSERVED_EVENTS = ("preToolUse", "postToolUse", "postToolUseFailure", STOP_EVENT)
ENTRY_EVENTS = (STANDING_EVENT, *OBSERVED_EVENTS)
STANDING_TIMEOUT = 10
OBSERVER_TIMEOUT = 10
VERSION = 1
# cursor-agent reads ~/.claude/skills too, but lists one skill per name; this file wins (2026.11.30).
SKILL = AgentSkill("cursor", "~/.cursor/skills", "HAGE_CURSOR_SKILLS")


def shim_path(home: Path) -> Path:
    return home / SHIM_NAME


def hooks_path() -> Path:
    return Path(os.environ.get(HOOKS_ENV) or os.path.expanduser(HOOKS))


def _entries(target: Path, socket_path: Path) -> list[tuple[str, str, int]]:
    """Each event hage writes, its command and its timeout. A step-aside on `STARTED_ENV`
    covers the sessions hage drives, whose tool events its gate already reports."""

    def command(event: str, *extra: str) -> str:
        return shlex.join(
            [
                str(target),
                "--agent",
                "cursor",
                "--event",
                event,
                *extra,
                "--unless-env",
                STARTED_ENV,
                "--socket",
                str(socket_path),
            ]
        )

    return [
        (STANDING_EVENT, command(STANDING_EVENT, "--standing"), STANDING_TIMEOUT),
        *((event, command(event), OBSERVER_TIMEOUT) for event in OBSERVED_EVENTS),
    ]


def _ours(entry: Any, target: Path) -> bool:
    command = entry.get("command") if isinstance(entry, dict) else None
    return isinstance(command, str) and command.startswith(f"{shlex.quote(str(target))} ")


def _list(hooks: dict[str, Any], event: str) -> list[Any]:
    value = hooks.get(event)
    return list(value) if isinstance(value, list) else []


def _has(hooks: dict[str, Any], event: str, target: Path) -> bool:
    return any(_ours(entry, target) for entry in _list(hooks, event))


def _strict(path: Path) -> dict[str, Any]:
    """The file as it is, for a write. A file that does not parse is refused, not replaced."""
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text())
    except OSError, ValueError:
        loaded = None
    if not isinstance(loaded, dict) or not isinstance(loaded.get("hooks", {}), dict):
        raise OperationUnavailable(
            f"{path} is not a Cursor hooks file (a JSON object with a hooks object); fix it or"
            " move it aside, then install again"
        )
    return loaded


def install(home: Path, socket_path: Path) -> dict[str, Any]:
    target = shim_path(home)
    path = hooks_path()
    data = _strict(path)
    saved = backup(path)
    copy_shim(target)
    hooks = dict(data.get("hooks") or {})
    for event, command, timeout in _entries(target, socket_path):
        kept = [entry for entry in _list(hooks, event) if not _ours(entry, target)]
        hooks[event] = [*kept, {"command": command, "timeout": timeout}]
    write_json(path, {"version": VERSION, **data, "hooks": hooks})
    return {"installed": True, "shim": str(target), "settings": str(path), "backup": saved}


def uninstall(home: Path) -> dict[str, Any]:
    """Removes exactly this home's entries; the file's other entries and keys stay."""
    target = shim_path(home)
    path = hooks_path()
    data = _strict(path)
    removed, hooks = _without(data.get("hooks") or {}, lambda entry: _ours(entry, target))
    saved = backup(path) if removed else None
    if removed:
        write_json(path, {**data, "hooks": hooks})
    existed = target.exists()
    if existed:
        target.unlink()
    return {
        "removed": removed,
        "shim": str(target) if existed else None,
        "settings": str(path),
        "backup": saved,
    }


def _without(hooks: dict[str, Any], drop: Any) -> tuple[int, dict[str, Any]]:
    removed = 0
    kept_hooks: dict[str, Any] = {}
    for event, value in hooks.items():
        if not isinstance(value, list):
            kept_hooks[event] = value
            continue
        kept = [entry for entry in value if not drop(entry)]
        removed += len(value) - len(kept)
        if kept:
            kept_hooks[event] = kept
    return removed, kept_hooks


def homes(hooks: dict[str, Any]) -> set[Path]:
    """The home of every hage entry: the folder of the shim its command runs."""
    homes: set[Path] = set()
    for value in hooks.values():
        for entry in value if isinstance(value, list) else []:
            command = entry.get("command") if isinstance(entry, dict) else None
            if not isinstance(command, str):
                continue
            try:
                first = Path(shlex.split(command)[0])
            except ValueError, IndexError:
                continue
            if first.name == SHIM_NAME:
                homes.add(first.parent)
    return homes


def dead_homes() -> list[Path]:
    hooks = read_json(hooks_path()).get("hooks") or {}
    return sorted(h for h in homes(hooks) if not shim_path(h).exists())


def prune() -> dict[str, Any]:
    """Removes the entries whose shim is gone, and no other."""
    path = hooks_path()
    data = _strict(path)
    dead = [shim_path(h) for h in homes(data.get("hooks") or {}) if not shim_path(h).exists()]
    removed, hooks = _without(
        data.get("hooks") or {}, lambda entry: any(_ours(entry, shim) for shim in dead)
    )
    saved = backup(path) if removed else None
    if removed:
        write_json(path, {**data, "hooks": hooks})
    return {
        "removed": removed,
        "homes": [str(shim.parent) for shim in sorted(dead)],
        "settings": str(path),
        "backup": saved,
    }


def state(home: Path) -> dict[str, Any]:
    target = shim_path(home)
    hooks = read_json(hooks_path()).get("hooks") or {}
    installed = any(_has(hooks, event, target) for event in ENTRY_EVENTS)
    standing = _has(hooks, STANDING_EVENT, target)
    observing = all(_has(hooks, event, target) for event in OBSERVED_EVENTS)
    return {
        "installed": installed,
        "shim": str(target),
        "kind": HookFileKind.SHIM,
        "shimPresent": target.exists(),
        "shimCurrent": target.exists() and shim_current(target),
        "standing": standing,
        "observing": observing,
        # Some of the events hage observes are not installed: a session shows only partly.
        "partial": installed and not observing,
        "stale": installed
        and target.exists()
        and (not shim_current(target) or not standing or not observing),
        # Cursor's hook never asks and liveness comes from the held store, so the hook adds
        # only tool events and standing text.
        "reach": "events",
        "disabledBy": None,
        "available": installed and target.exists(),
        "settings": str(hooks_path()),
    }


def refresh(home: Path, socket_path: Path) -> None:
    state_of = state(home)
    if state_of["standing"] and state_of["observing"]:
        copy_shim(shim_path(home))
    else:
        install(home, socket_path)


def read(event: str | None, payload: dict[str, Any]) -> HookCall:
    roots = payload.get("workspace_roots")
    folder = roots[0] if isinstance(roots, list) and roots and isinstance(roots[0], str) else ""
    return HookCall(
        action="pass",
        agent_session_id=payload.get("conversation_id"),
        cwd=folder,
        transcript_path=payload.get("transcript_path") or "",
        turn_end=event == STOP_EVENT,
        payload=payload,
    )


class CursorHook(HookPart):
    """A hook that reports and carries the standing text. It never decides."""

    skill = SKILL
    standing_session_key = "conversation_id"
    # A session hage drives is gated on its ACP channel, so its hook asks are declined there.
    gated_in_band = True

    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        return read(event, payload)

    def install(self, home: Path, socket_path: Path) -> dict[str, Any]:
        return install(home, socket_path)

    def uninstall(self, home: Path) -> dict[str, Any]:
        return uninstall(home)

    def state(self, home: Path) -> dict[str, Any]:
        return state(home)

    def refresh(self, home: Path, socket_path: Path) -> None:
        refresh(home, socket_path)

    def dead_homes(self) -> list[Path]:
        return dead_homes()

    def prune(self) -> dict[str, Any]:
        return prune()

    def standing_reply(self, text: str) -> dict[str, Any] | None:
        return {"additional_context": text}

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        raise UnsupportedOperation("cursor's hook never decides; its own dialog answers the call")
