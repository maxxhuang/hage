"""The grant check for agent callers (#463): each operation an agent session can reach has one
access level, and a level that is off, or Never, refuses it. The human and hage web skip it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

READ, TALK, ORGANISE, DRIVE, NEVER = "read", "talk", "organise", "drive", "never"
LEVELS = (READ, TALK, ORGANISE, DRIVE, NEVER)
# The levels with a switch, and each one's default. Never has no switch.
SWITCHES = {READ: True, TALK: True, ORGANISE: True, DRIVE: False}
LABELS = {READ: "Read", TALK: "Talk", ORGANISE: "Organise", DRIVE: "Drive", NEVER: "Never"}

# Why an agent caller is refused (`reason` in the error's data).
OFF, NEVER_ALLOWED, UNDECLARED = "off", "never", "undeclared"
OWN_SESSION, NOT_OWN_SESSION, NOT_OWN_TASK = "own-session", "not-own-session", "not-own-task"

# How an agent caller learns which session it is: never checked, whatever levels are on.
ALWAYS = frozenset({"session.whoami", "session.caller", "agent.sessionEnv"})
# `hage update` from a driven session needs no level (#677): its drain and restart are not one
# session's to grant.
UNGATED = frozenset({"update.begin", "update.status", "update.end"})

# Core's socket methods: method → (level, the command a person types). A method not here is
# refused for an agent caller. `extensions.command` is checked per verb from extension.json.
CORE: dict[str, tuple[str, str]] = {
    "daemon.ping": (READ, "daemon ping"),
    "agent.list": (READ, "agent list"),
    "session.list": (READ, "ls"),
    "session.read": (READ, "read"),
    "ask.show": (READ, "show"),
    "session.activity": (READ, "activity"),
    "session.activity.read": (READ, "activity"),
    "session.activity.stop": (READ, "activity"),
    "session.range": (READ, "activity"),
    "session.subagents": (READ, "subagents"),
    "artifacts.list": (READ, "artifacts"),
    "artifacts.file": (READ, "artifacts"),
    "ask.pending": (READ, "pending"),
    "session.backgroundJobs": (READ, "jobs"),
    "session.skills": (READ, "skills"),
    "session.plan": (READ, "plan"),
    "session.forgotten": (READ, "forgotten"),
    "task.list": (READ, "task ls"),
    "task.show": (READ, "task show"),
    "session.watch": (READ, "watch"),
    "session.discover": (READ, "discover"),
    "session.inventory": (READ, "inventory"),
    "session.name": (ORGANISE, "name"),
    "session.describe": (ORGANISE, "describe"),
    "session.assign": (ORGANISE, "assign"),
    "task.new": (ORGANISE, "task new"),
    "task.rename": (ORGANISE, "task rename"),
    "task.set": (ORGANISE, "task set"),
    "artifacts.status": (ORGANISE, "artifacts keep"),
    "messages.lookBack": (ORGANISE, "artifacts --look-back"),
    "session.new": (DRIVE, "new"),
    "session.prompt": (DRIVE, "prompt"),
    "session.resume": (DRIVE, "resume"),
    "session.stop": (DRIVE, "stop"),
    "session.cancel": (DRIVE, "cancel"),
    "ask.answer": (NEVER, "allow, deny and answer"),
    "ask.handBack": (NEVER, "handback"),
    "session.forget": (NEVER, "forget"),
    "session.unforget": (NEVER, "unforget"),
    "session.archive": (NEVER, "archive"),
    "task.remove": (NEVER, "task rm"),
    "task.archive": (NEVER, "task archive"),
    "session.inventoryAdopt": (NEVER, "inventory adopt"),
    "artifacts.delete": (NEVER, "artifacts delete"),
    "hints.report": (NEVER, "web"),
    "hints.missed": (NEVER, "doctor"),
    "settings.get": (NEVER, "settings"),
    "settings.set": (NEVER, "settings"),
    "settings.acting": (NEVER, "settings"),
    "setup.check": (NEVER, "setup"),
    "hook.install": (NEVER, "hook install"),
    "hook.uninstall": (NEVER, "hook uninstall"),
    "hook.prune": (NEVER, "hook prune"),
    "hook.status": (NEVER, "hook status"),
    "uninstall.agents": (NEVER, "uninstall"),
    "launchd.install": (NEVER, "daemon install"),
    "launchd.uninstall": (NEVER, "daemon uninstall"),
    "launchd.webInstall": (NEVER, "web install"),
    "launchd.webUninstall": (NEVER, "web uninstall"),
    "control.daemon": (NEVER, "daemon start, stop or restart"),
    "control.web": (NEVER, "web start, stop or restart"),
    **{
        f"extensions.{m}": (NEVER, "extensions")
        for m in ("list", "ui", "reload", "setOn", "contract", "pageFailed", "fromWeb", "events")
    },
}


@dataclass
class NotGranted(Exception):
    """An agent caller may not run `operation`; the message states the fix."""

    operation: str
    level: str | None
    reason: str

    def __str__(self) -> str:
        what = f"hage {self.operation}"
        if self.reason == OFF:
            name = LABELS[self.level or ""]
            return (
                f"{what} is a {name} operation, and {name} is off for agent sessions:"
                f" the human can turn on {name} in hage web Settings → Agent access"
            )
        if self.reason == NEVER_ALLOWED:
            return f"{what} is never allowed for agent sessions; only the human runs it"
        if self.reason == UNDECLARED:
            return (
                f"{what} declares no access level, so it is never allowed for agent sessions;"
                " only the human runs it"
            )
        if self.reason == OWN_SESSION:
            return f"{what} is not allowed on your own session; it works on other sessions"
        if self.reason == NOT_OWN_SESSION:
            return f"{what} changes only your own session"
        return f"{what} changes only the task of your own session"

    def data(self) -> dict[str, Any]:
        return {"operation": self.operation, "level": self.level, "reason": self.reason}


def switches(stored: Any) -> dict[str, bool]:
    """The stored switches over their defaults; a wrong value keeps the default."""
    kept = stored if isinstance(stored, dict) else {}
    return {
        level: kept[level] if isinstance(kept.get(level), bool) else on
        for level, on in SWITCHES.items()
    }


def checked_switches(changes: Any) -> dict[str, bool]:
    if not isinstance(changes, dict) or not all(
        level in SWITCHES and isinstance(on, bool) for level, on in changes.items()
    ):
        raise ValueError(
            f"agentAccess maps a level ({', '.join(SWITCHES)}) to true or false;"
            " Never has no switch"
        )
    return dict(changes)


def check(operation: str, level: str | None, on: dict[str, bool]) -> None:
    """Raise `NotGranted` unless an agent caller may run an operation at `level`
    (None: it declares no level)."""
    if level is None:
        raise NotGranted(operation, None, UNDECLARED)
    if level == NEVER:
        raise NotGranted(operation, level, NEVER_ALLOWED)
    if not on.get(level, False):
        raise NotGranted(operation, level, OFF)


def is_hook_path(method: str) -> bool:
    """A method that an agent's hook or extension calls from inside its session (the hook
    path, such as `hook.permission`): not an agent's command, so no grant check."""
    return method.startswith("hook.") and method not in CORE


def core_level(method: str) -> tuple[str | None, str]:
    """A core method's level and the command a person types; (None, method) when undeclared."""
    return CORE.get(method, (None, method))
