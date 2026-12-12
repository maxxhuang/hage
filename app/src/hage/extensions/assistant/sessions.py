"""Assistant sessions: the Assistant's voice.

One for each Task and one global (`hage-assistant`), created with `hage.session.create` at
first use, stopped when idle. The mark is this list, `as/<scope>` in `hage.state` (scope: a
task id, or `-` for the global one), never a core field or a name. This module also routes
the address `assistant`, runs `hage assistant queue|record`, and gives the standing text.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, get_args

from pydantic import BaseModel

from hage.extension_api import CommandCall, CommandResult, Hage, StandingFor, StandingText

from .queue import Why

KEY = "as/"
GLOBAL = "-"
GLOBAL_NAME = "hage-assistant"
IDLE_TICK_SECONDS = 30.0
DEFAULT_MODEL = "default"
# The record events of an item that left.
LEFT = frozenset(get_args(Why))

USAGE = """usage: hage assistant queue [--json]
       hage assistant record [--since <time>] [--json]
       hage assistant draft <item> <text>
       hage assistant rules [list|add|on|off] (hage assistant rules help)
       hage assistant acts [--json] | acts stop <item> (hage assistant acts help)

Only an Assistant session runs queue and record; each sees its own scope (the global one sees
all). Only the human adds an acting rule or turns one on or off, and only the human stops an
act.
<time> is seconds since the epoch, an ISO time, or an age such as 30m, 2h or 1d."""
NOT_ASSISTANT = (
    "only an Assistant session runs hage assistant {verb}: the Assistant's queue is for its"
    " voice; the human has it in hage web"
)

# Role and scope only: the identity line and the usual commands are the core text's (#582).
STANDING = (
    "You are an Assistant session: the voice of hage's Assistant, which keeps one"
    " ranked queue of what the user's coding-agent sessions wait on the user for (open asks"
    " and loose ends such as offers, decisions and errors at a turn's end). Your scope is"
    " {scope}. Only you can run `hage assistant queue` (the queue now, ranked; add --json)"
    " and `hage assistant record --since <time>` (what came and left and why; <time> as 30m,"
    " 2h, 1d or an ISO time). When the user asks for a better reply to an item, write it with"
    ' `hage assistant draft <item> "<text>"`: it goes into the reply box, unless the user has'
    " already edited that box; the user sends it. A message that a session in your scope"
    " sends to `assistant` comes to you. Only the user answers an ask."
)
SCOPE_TASK = 'the task "{key}" and its sessions'
SCOPE_GLOBAL = "every task, and the sessions with no task"
QUESTION = (
    "When you need a decision or an approval from the user (which option to pick, whether to"
    " commit, push, merge, delete, or go on), do not ask it in prose at the end of your reply."
    " Call `{tool}` with clear options instead. Only use prose for plain information."
)

FLAGS = {"queue": {"--json"}, "record": {"--json", "--since"}}
AGE = re.compile(r"^(\d+(?:\.\d+)?)([smhd])$")
UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class Usage(Exception):
    pass


class Address(BaseModel):
    """Who sent to `assistant`: the session id, or None for the human's shell."""

    sessionId: str | None = None


class Addressed(BaseModel):
    sessionId: str
    name: str | None = None


class Sessions:
    def __init__(
        self,
        hage: Hage,
        queue: Any,
        tell: Callable[[list[dict[str, Any]]], Any] = lambda changes: changes,
        rules: Any = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.hage = hage
        self.queue = queue
        self.tell = tell
        self.rules = rules
        self.acts: Any = None
        self.now = now
        self.lock = threading.Lock()

    def ids(self) -> set[str]:
        """The Assistant sessions' ids: detection skips their turns."""
        return {v["sessionId"] for _, v in self.hage.state.items(KEY)}

    def mark(self, session_id: str) -> dict[str, Any] | None:
        return next(
            (v for _, v in self.hage.state.items(KEY) if v["sessionId"] == session_id), None
        )

    def scope_of(self, session_id: str) -> str:
        """The scope a session's `assistant` reaches: its task, else the global one."""
        own = self.mark(session_id)
        if own is not None:
            return own["scope"]
        s = self.hage.sessions.get(session_id)
        return (s or {}).get("taskId") or GLOBAL

    def ensure(self, scope: str) -> dict[str, Any]:
        """The Assistant session of `scope`, created at its first use."""
        with self.lock:
            known = self.hage.state.get(KEY + scope)
            if known is not None:
                s = self.hage.sessions.get(known["sessionId"])
                if s is not None and not s.get("archived"):
                    return known
                self.hage.state.delete(KEY + scope)
            return self._create(scope)

    def _create(self, scope: str) -> dict[str, Any]:
        task = self.hage.tasks.get(scope) if scope != GLOBAL else None
        if scope != GLOBAL and task is None:
            raise ValueError(f"no task {scope!r}")
        name = f"{task['name']}-assistant" if task else GLOBAL_NAME
        cwd = (task or {}).get("launchCwd") or os.path.join(self.hage.home, "assistant")
        os.makedirs(cwd, exist_ok=True)
        model = self.hage.settings.get("model")
        made = self.hage.session.create(
            self.hage.settings.get("agent"),
            cwd=cwd,
            name=name,
            model=None if model == DEFAULT_MODEL else model,
            standing=self._scope_text(task),
            task=task["taskId"] if task else None,
            fixedName=True,
        )
        mark = {
            "sessionId": made["sessionId"],
            "scope": scope,
            "name": made.get("name") or name,
            "createdAt": self.now(),
            "ranAt": self.now(),
        }
        self.hage.state.put(KEY + scope, mark)
        self.badge(mark)
        self.hage.log.info("%s: the Assistant session of %s", mark["sessionId"], scope)
        return mark

    def badge(self, mark: dict[str, Any]) -> None:
        self.hage.session.badge(
            mark["sessionId"], "assistant", "Assistant", title="An Assistant session"
        )

    def badges(self) -> None:
        for _, mark in self.hage.state.items(KEY):
            self.badge(mark)

    def forgotten(self, session_id: str) -> None:
        mark = self.mark(session_id)
        if mark is not None:
            self.hage.state.delete(KEY + mark["scope"])

    def task_archived(self, p: Any) -> None:
        """The Task's Assistant session is stopped and archived with it, and returns with it."""
        mark = self.hage.state.get(KEY + p.taskId)
        if mark is None:
            return
        if p.archived:
            self._retire(mark)
        else:
            self.hage.sessions.archive(mark["sessionId"], False)

    def task_removed(self, p: Any) -> None:
        mark = self.hage.state.get(KEY + p.taskId)
        if mark is not None:
            self._retire(mark)
            self.hage.state.delete(KEY + p.taskId)

    def _retire(self, mark: dict[str, Any]) -> None:
        try:
            self.hage.sessions.stop(mark["sessionId"])
        except Exception:  # noqa: BLE001 - an exited session is archived all the same
            self.hage.log.exception("stop of %s", mark["sessionId"])
        self.hage.sessions.archive(mark["sessionId"])

    def address(self, p: Address, call: Any) -> dict[str, Any]:
        """For agent-messages: the Assistant session a message from `sessionId` to
        `assistant` goes to, created if there is none."""
        if call.via != "daemon":
            raise PermissionError("address is for agent-messages: send to assistant")
        mark = self.ensure(self.scope_of(p.sessionId) if p.sessionId else GLOBAL)
        return {"sessionId": mark["sessionId"], "name": mark["name"]}

    def stop_idle(self) -> None:
        """Stop each Assistant session idle for `idleMinutes`; the next use starts it."""
        idle = self.hage.settings.get("idleMinutes") * 60
        for _, mark in self.hage.state.items(KEY):
            s = self.hage.sessions.get(mark["sessionId"])
            if s is None or not s.get("live"):
                continue
            last = max(s.get("lastActivityAt") or 0, mark.get("ranAt") or 0)
            if self.now() - last < idle:
                continue
            try:
                self.hage.sessions.stop(mark["sessionId"], ifIdle=True)
            except Exception:  # noqa: BLE001 - one session must not stop the others
                self.hage.log.exception("idle stop of %s", mark["sessionId"])

    def standing(self, p: Any, call: Any) -> dict[str, Any]:
        session = p.session
        texts = []
        mark = self.mark(session["id"])
        if mark is not None:
            texts.append(self._counts(mark))
        if tool := session.get("questionTool"):
            texts.append(QUESTION.format(tool=tool))
        return {"text": "\n\n".join(texts) or None}

    def _scope_text(self, task: dict[str, Any] | None) -> str:
        scope = SCOPE_TASK.format(key=task["name"]) if task else SCOPE_GLOBAL
        return STANDING.format(scope=scope)

    def _counts(self, mark: dict[str, Any]) -> str:
        """One line of counts since it last ran (no content); it runs from now."""
        since = mark.get("ranAt") or mark["createdAt"]
        rows = self._scoped(self.queue.record(since), mark["scope"])
        came = sum(1 for r in rows if r["event"] in ("came", "late"))
        left = sum(1 for r in rows if r["event"] in LEFT)
        waiting = len(self._scoped(self.queue.ranked(), mark["scope"]))
        with self.lock:
            now = self.hage.state.get(KEY + mark["scope"])
            if now is not None and now["sessionId"] == mark["sessionId"]:
                self.hage.state.put(KEY + mark["scope"], {**now, "ranAt": self.now()})
        return (
            f"Since you last ran: {came} items came, {left} left; {waiting} are in your"
            " queue now (`hage assistant queue`)."
        )

    def _scoped(self, rows: list[dict[str, Any]], scope: str) -> list[dict[str, Any]]:
        if scope == GLOBAL:
            return rows
        tasks = {s["id"]: s.get("taskId") for s in self.hage.sessions.list()}
        return [r for r in rows if r.get("sessionId") and tasks.get(r["sessionId"]) == scope]

    def cli(self, p: CommandCall, call: Any) -> CommandResult:
        verb = p.argv[0] if p.argv else "help"
        if verb in ("help", "-h", "--help"):
            return CommandResult(text=USAGE)
        if verb == "draft":
            return self._draft(p)
        if verb == "rules" and self.rules is not None:
            return self.rules.cli(p.argv[1:], p)
        if verb == "acts" and self.acts is not None:
            return self.acts.cli(p.argv[1:], p)
        if verb not in FLAGS:
            return CommandResult(text=f"no command {verb!r}\n{USAGE}", exit=2)
        try:
            flags = _flags(p.argv[1:], FLAGS[verb])
        except Usage as no:
            return CommandResult(text=f"{no}\n{USAGE}", exit=2)
        mark = self.mark(p.caller.sessionId) if p.caller else None
        if mark is None:
            return CommandResult(text=NOT_ASSISTANT.format(verb=verb), exit=1)
        if verb == "queue":
            rows = self._scoped(self.queue.ranked(), mark["scope"])
            show = self._queue_line
        else:
            try:
                since = _since(flags.get("--since"), self.now())
            except Usage as no:
                return CommandResult(text=f"{no}\n{USAGE}", exit=2)
            rows = self._scoped(self.queue.record(since), mark["scope"])
            rows.sort(key=lambda r: r["at"])
            show = self._record_line
        if "--json" in flags:
            return CommandResult(text=json.dumps(rows, indent=2))
        names = {s["id"]: s.get("name") or s["id"] for s in self.hage.sessions.list()}
        return CommandResult(text="\n".join(show(r, names) for r in rows) or "(nothing)")

    def _draft(self, p: CommandCall) -> CommandResult:
        if len(p.argv) < 3 or not " ".join(p.argv[2:]).strip():
            return CommandResult(text=f"draft needs an item and a text\n{USAGE}", exit=2)
        mark = self.mark(p.caller.sessionId) if p.caller else None
        if mark is None:
            return CommandResult(text=NOT_ASSISTANT.format(verb="draft"), exit=1)
        item_id, text = p.argv[1], " ".join(p.argv[2:]).strip()
        item = self.queue.get(item_id)
        if item is None or not self._scoped([item], mark["scope"]):
            return CommandResult(text=f"no queue item {item_id!r} in your scope", exit=1)
        try:
            self.tell(self.queue.redraft(item_id, text))
        except (LookupError, ValueError) as no:
            return CommandResult(text=str(no), exit=1)
        return CommandResult(text=f"the reply box of {item_id} has your draft")

    def _queue_line(self, item: dict[str, Any], names: dict[str, str]) -> str:
        quote = next((part["quote"] for part in item["items"] if part.get("quote")), "")
        title = ((item.get("ask") or {}).get("toolCall") or {}).get("title") or ""
        said = item["reason"] or quote or title
        age = _age(self.now() - item["at"])
        seen = " seen" if item.get("seenAt") else ""
        return (
            f"{item['id']}  {item['kind']}  {names.get(item['sessionId'], item['sessionId'])}"
            f"  {age} ago{seen}  {said}".rstrip()
        )

    def _record_line(self, row: dict[str, Any], names: dict[str, str]) -> str:
        at = datetime.fromtimestamp(row["at"]).isoformat(timespec="seconds")
        who = names.get(row["sessionId"], row["sessionId"]) if row.get("sessionId") else "-"
        how = f" ({row['how']})" if row.get("how") else ""
        return f"{at}  {row['event']}{how}  {row.get('kind') or '-'}  {who}  {row['itemId'] or ''}"


def _flags(argv: list[str], allowed: set[str]) -> dict[str, str | bool]:
    flags: dict[str, str | bool] = {}
    words = iter(argv)
    for word in words:
        if word not in allowed:
            raise Usage(f"unknown argument {word!r}")
        if word == "--since":
            value = next(words, None)
            if value is None:
                raise Usage("--since needs a time")
            flags[word] = value
        else:
            flags[word] = True
    return flags


def _since(value: Any, now: float) -> float | None:
    if value is None:
        return None
    if m := AGE.match(value):
        return now - float(m[1]) * UNIT[m[2]]
    try:
        return float(value)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        raise Usage(
            f"--since {value!r}: give an age (30m, 2h, 1d), an ISO time or epoch seconds"
        ) from None


def _age(seconds: float) -> str:
    seconds = max(0, seconds)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return f"{int(seconds)}s"


def register_sessions(
    hage: Hage, queue: Any, tell: Callable[[list[dict[str, Any]]], Any], rules: Any = None
) -> Sessions:
    s = Sessions(hage, queue, tell, rules)
    hage.rpc("address", s.address, params=Address, result=Addressed, public=True)
    hage.rpc("standing", s.standing, params=StandingFor, result=StandingText, public=True)
    hage.rpc("cli", s.cli, params=CommandCall, result=CommandResult)
    hage.every(IDLE_TICK_SECONDS, s.stop_idle)
    hage.on("session.forgotten", lambda e: s.forgotten(e.sessionId))
    hage.on("task.archived", s.task_archived)
    hage.on("task.removed", s.task_removed)
    hage.on("sweep.done", lambda e: s.badges())
    return s
