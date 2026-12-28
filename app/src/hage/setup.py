"""`hage setup` (#672): set hage up for the coding agents this machine has.

It reads the diagnosis of `hage doctor`, runs the automatic fix (`Fix.auto`) of each unmet check
once, and prints what is left for the person. A fix inside hage's own folders runs after one
question at the start. A fix that changes the system outside them (npm, Homebrew, the macOS tools)
asks first, on the terminal: stdin is not it, because the installer runs as `curl | sh`.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TextIO

from . import autofix, preflight
from .adapters.base import SESSION_ID_ENV
from .autofix import AutoFix, FixFailed
from .client import Client, DaemonUnreachable, RemoteError, ping
from .jsonrpc import METHOD_NOT_FOUND
from .paths import Paths

TTY_ENV = "HAGE_TTY"
TTY = "/dev/tty"
# Left for the person even though no fix of it exists: hage cannot use the agent without it.
REMINDERS = ("python3",)
AGENT_REFUSAL = "setup is never allowed for agent sessions; only the human runs it"
NO_DAEMON_REFUSAL = "start the daemon so that it can check who runs this (hage daemon start)"


def open_tty() -> tuple[TextIO, TextIO]:
    """The terminal (HAGE_TTY names another path), read and write; raises OSError when the
    process has none."""
    path = os.environ.get(TTY_ENV) or TTY
    reader = open(path)
    try:
        return reader, open(path, "a")
    except OSError:
        reader.close()
        raise


class Asker:
    """Yes or no on the terminal. An empty answer is yes."""

    def __init__(self, yes: bool) -> None:
        self.yes = yes
        self._tty: tuple[TextIO, TextIO] | None = None
        self._tried = False

    @property
    def tty(self) -> tuple[TextIO, TextIO] | None:
        if not self._tried:
            self._tried = True
            try:
                self._tty = open_tty()
            except OSError:
                self._tty = None
        return self._tty

    def close(self) -> None:
        if self._tty is not None:
            for stream in self._tty:
                stream.close()
            self._tty = None

    def confirm(self, question: str) -> bool | None:
        """True or False, or None when there is no terminal to ask on."""
        if self.yes:
            return True
        if self.tty is None:
            return None
        reader, writer = self.tty
        writer.write(f"{question} [Y/n] ")
        writer.flush()
        answer = reader.readline()
        if not answer:
            return None
        return answer.strip().lower() in ("", "y", "yes")


@dataclass
class Entry:
    """One fix to run: the `auto` of a check, and the fix that holds it (for the manual
    commands of the reminder)."""

    auto: AutoFix
    fix: preflight.Fix | None


@dataclass
class Outcome:
    status: str  # done, failed, declined, skipped
    text: str = ""
    command: str = ""


@dataclass
class Result:
    outcomes: dict[str, Outcome] = field(default_factory=dict)
    entries: dict[str, Entry] = field(default_factory=dict)
    blocked: dict[str, str] = field(default_factory=dict)


def plan(diagnosis: preflight.Diagnosis, paths: Paths, service: bool) -> list[Entry]:
    """The automatic fix of each unmet check of a feature that is not available, in feature
    order, one for each key."""
    entries: dict[str, Entry] = {}
    for d in diagnosis.features:
        if d.state not in ("unavailable", "unknown", "not applicable"):
            continue
        for u in d.unmet:
            auto = u.fix.auto
            offered = u.state in preflight.FAILED or (
                u.state in ("unknown", "not applicable") and u.found.fix is not None
            )
            if auto is None or not offered or auto.key in entries:
                continue
            if auto.service and not service:
                continue
            entries[auto.key] = Entry(auto, u.fix)
    return list(entries.values())


def _command(entry: Entry) -> str:
    if entry.auto.command:
        return entry.auto.command
    commands = entry.fix.commands if entry.fix else ()
    return " && ".join(commands) or "hage setup"


async def run(
    paths: Paths,
    caller_facts: Callable[[Client], Any],
    *,
    service: bool = True,
    yes: bool = False,
    out: TextIO | None = None,
) -> int:
    from . import cli

    yes = yes or os.environ.get("HAGE_YES") == "1"
    out = out or sys.stdout
    if refused := await _refused(paths, caller_facts):
        print(f"hage setup: {refused}", file=sys.stderr)
        return 1

    def say(line: str = "") -> None:
        print(line, file=out)
        out.flush()

    _, runs_agents = await cli._running_daemon(paths)
    sessions_run = await _sessions_run(paths)
    before = await asyncio.to_thread(preflight.diagnose, paths, None, runs_agents)
    result = Result()
    asker = Asker(yes)
    autofix.new_run(yes)
    entries = plan(before, paths, service)
    for entry in entries:
        result.entries[entry.auto.key] = entry
        if (why := entry.auto.blocked(paths)) is not None:
            result.blocked[entry.auto.key] = why
        elif entry.auto.restarts_daemon and sessions_run:
            result.blocked[entry.auto.key] = (
                f"{_command(entry)}, when no session runs: it stops the daemon,"
                " which ends every session hage drives"
            )
    # A service job takes PATH when it is written, so it runs after every fix that adds to PATH.
    runnable = sorted(
        (e for e in entries if e.auto.key not in result.blocked), key=lambda e: e.auto.service
    )

    try:
        inside = [e for e in runnable if not e.auto.outside]
        go_on = True
        if inside:
            listed = ", ".join(e.auto.name for e in inside)
            answer = asker.confirm(f"hage will set up: {listed}. Go on?")
            if answer is None:
                say(f"hage will set up: {listed}.")
            go_on = answer is not False
        for entry in runnable:
            if entry.auto.outside:
                await _run_outside(entry, paths, asker, result, say)
            elif go_on:
                await _run(entry.auto, paths, result, say)
            else:
                result.outcomes[entry.auto.key] = Outcome("declined")
    finally:
        asker.close()

    after = await asyncio.to_thread(preflight.diagnose, paths, None, runs_agents)
    if not result.outcomes:
        say("nothing to set up")
    if done := [o.text for o in result.outcomes.values() if o.status == "done"]:
        say("Set up:")
        for text in done:
            say(f"  - {text}")
    if after.absent:
        say(f"not installed: {', '.join(after.absent)}; install one you want, then run: hage setup")
    left = _left(after, paths, result)
    if left:
        say("Left for you:")
        for line in left:
            say(line)
    say("To check everything, run: hage doctor")
    return 1 if any(o.status == "failed" for o in result.outcomes.values()) else 0


async def _run(auto: AutoFix, paths: Paths, result: Result, say: Callable[[str], None]) -> bool:
    say(f"  ... {auto.words}")
    try:
        report = await asyncio.to_thread(auto.run, paths)
    except FixFailed as exc:
        result.outcomes[auto.key] = Outcome("failed", str(exc), exc.command)
        return False
    except Exception as exc:  # noqa: BLE001 - one failed fix never stops the others
        result.outcomes[auto.key] = Outcome("failed", f"{type(exc).__name__}: {exc}")
        return False
    result.outcomes[auto.key] = Outcome("done", report)
    return True


async def _run_outside(
    entry: Entry, paths: Paths, asker: Asker, result: Result, say: Callable[[str], None]
) -> None:
    """The steps it needs, each asked for and run, then the fix itself."""
    for step in _steps(entry.auto, paths):
        known = result.outcomes.get(step.key)
        if known is not None:
            if known.status != "done":
                result.outcomes[entry.auto.key] = Outcome(
                    "skipped", f"needs {step.label or step.words} first"
                )
                result.entries.setdefault(step.key, Entry(step, None))
                return
            continue
        result.entries.setdefault(step.key, Entry(step, None))
        if not await _ask_and_run(step, paths, asker, result, say):
            result.outcomes[entry.auto.key] = Outcome(
                "skipped", f"needs {step.label or step.words} first"
            )
            return
    await _ask_and_run(entry.auto, paths, asker, result, say)


def _steps(auto: AutoFix, paths: Paths) -> list[AutoFix]:
    """What must be done before `auto`, deepest first, left out when it is done already."""
    steps: list[AutoFix] = []
    for step in auto.before(paths):
        steps += _steps(step, paths)
        steps.append(step)
    return steps


async def _ask_and_run(
    auto: AutoFix, paths: Paths, asker: Asker, result: Result, say: Callable[[str], None]
) -> bool:
    answer = asker.confirm(auto.question or f"Install {auto.name} now with: {auto.command}?")
    if answer is None:
        result.outcomes[auto.key] = Outcome("skipped", "no terminal to ask on")
        return False
    if not answer:
        result.outcomes[auto.key] = Outcome("declined")
        return False
    autofix.SESSION.tty = None if asker.yes else asker.tty
    return await _run(auto, paths, result, say)


def _left(after: preflight.Diagnosis, paths: Paths, result: Result) -> list[str]:
    """What only the person can do now: a fix that was blocked, declined, skipped or failed, then
    each required feature of a present agent that is still not available, then reminders."""
    lines: list[str] = []
    seen: set[str] = set()
    for key, outcome in result.outcomes.items():
        if outcome.status == "done":
            continue
        entry = result.entries[key]
        seen.add(key)
        if outcome.status == "skipped" and outcome.text.startswith("needs"):
            lines.append(
                f"  - {entry.auto.words}: {_command(entry)} ({outcome.text}; then run: hage setup)"
            )
        elif outcome.status == "failed":
            lines.append(
                f"  - {entry.auto.words} failed ({outcome.text});"
                f" run: {outcome.command or _command(entry)}"
            )
        else:
            lines.append(f"  - {entry.auto.words}: {_command(entry)}{_why(outcome)}")
    for key, why in result.blocked.items():
        seen.add(key)
        lines.append(f"  - {result.entries[key].auto.words}: {why}")
    reported = set(result.outcomes) | set(result.blocked)
    for d in after.features:
        if d.state not in ("unavailable", "unknown"):
            continue
        for u in d.unmet:
            reminder = u.check.id in REMINDERS and u.state in preflight.FAILED
            required = d.feature.level == "required" and (
                u.state in preflight.FAILED or u.state == "unknown"
            )
            if not (required or reminder) or (u.fix.auto and u.fix.auto.key in reported):
                continue
            fix = preflight.shown_fix(u.fix, paths)
            lines.append(f"  - {d.feature.words}: {fix.text}")
            lines += [f"      {command}" for command in fix.commands]
    return list(dict.fromkeys(lines))


async def _sessions_run(paths: Paths) -> bool:
    """Whether a running daemon has a live session. A daemon that cannot say is taken to have
    one: no fix stops it then."""
    try:
        client = await Client.connect(paths)
    except OSError, DaemonUnreachable:
        return False
    try:
        listed = await client.call("session.list", {"tempCwd": "show"})
    except RemoteError, DaemonUnreachable, OSError:
        return True
    finally:
        await client.close()
    return any(row["live"] for row in listed["sessions"])


def _why(outcome: Outcome) -> str:
    return f" ({outcome.text})" if outcome.status == "skipped" else ""


async def _refused(paths: Paths, caller_facts: Callable[[Client], Any]) -> str | None:
    """Why the caller may not run setup: an agent session never may."""
    if await ping(paths) is None:
        return _no_daemon()
    try:
        client = await Client.connect(paths)
    except OSError, DaemonUnreachable:
        return _no_daemon()
    try:
        client.facts = await caller_facts(client)
        try:
            await client.call("setup.check")
        except RemoteError as exc:
            if exc.code != METHOD_NOT_FOUND:
                return str(exc)
            # A daemon that predates `setup.check`: `session.caller` names an agent session.
            if (await client.call("session.caller", client.facts))["sessionId"]:
                return AGENT_REFUSAL
    except RemoteError as exc:
        return str(exc)
    finally:
        await client.close()
    return None


def _no_daemon() -> str | None:
    """With no daemon, only the session variable of hage itself can tell an agent session; no
    daemon is there to find the caller by its process."""
    return NO_DAEMON_REFUSAL if os.environ.get(SESSION_ID_ENV) else None
