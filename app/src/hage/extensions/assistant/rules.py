"""Acting rules in the store: only the human writes them, from hage web or the CLI.

One `hage.state` key, `acting`, holds the list in order. A web write checks `call.via == "web"`
(a web method is also reachable from the CLI); `hage assistant rules add|on|off` refuses a
caller that is an agent session. Matching is in `acting.py` and detection.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from pydantic import BaseModel, ValidationError

from hage.extension_api import CommandCall, CommandResult, Hage

from .acting import ALL, ActingRule, Scope, checked, in_scope

KEY = "acting"
USAGE = """usage: hage assistant rules [list] [--json]
       hage assistant rules add --kind approval|decision|offer --condition <words>
                                --answer <text> [--scope all|task:<task>|session:<session>]
                                [--never] [--off]
       hage assistant rules on|off <rule id>

Only the human adds an acting rule or turns one on or off: an agent session is refused.
A rule acts only while acting for you (assistantActing) is on."""
AGENT_REFUSED = (
    "only the human writes or turns on an acting rule; this runs in agent session {sid}, so"
    " hage refuses it. Propose the rule to the human; they add it in hage web or their shell"
)
ADD_FLAGS = {"--kind", "--condition", "--answer", "--scope"}
ADD_SWITCHES = {"--never", "--off"}


class ActingRules(BaseModel):
    rules: list[ActingRule]


class NoParams(BaseModel):
    pass


class Usage(Exception):
    pass


class Rules:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self.lock = threading.Lock()

    def all(self) -> list[dict[str, Any]]:
        return list(self.hage.state.get(KEY) or [])

    def for_session(self, session_id: str) -> list[dict[str, Any]]:
        """The rules that are on and cover the session, in order."""
        row = self.hage.sessions.get(session_id) or {}
        task = row.get("taskId")
        return [r for r in self.all() if r.get("on") and in_scope(r, session_id, task)]

    def _put(self, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ids = [r["id"] for r in rules]
        if len(set(ids)) != len(ids):
            raise ValueError("two acting rules have the same id")
        self.hage.state.put(KEY, rules)
        return rules

    def get(self, p: NoParams, call: Any) -> dict[str, Any]:
        return {"rules": self.all()}

    def set(self, p: ActingRules, call: Any) -> dict[str, Any]:
        _web(call)
        with self.lock:
            return {"rules": self._put([checked(r) for r in p.rules])}

    def add(self, p: ActingRule, call: Any) -> dict[str, Any]:
        _web(call)
        return {"rules": self._add(p)}

    def _add(self, rule: ActingRule) -> list[dict[str, Any]]:
        with self.lock:
            return self._put([*self.all(), checked(rule.model_copy(update={"id": ""}))])

    def _turn(self, rule_id: str, on: bool) -> dict[str, Any]:
        with self.lock:
            rules = self.all()
            rule = next((r for r in rules if r["id"] == rule_id), None)
            if rule is None:
                raise LookupError(f"no acting rule {rule_id!r}")
            rule["on"] = on
            self._put(rules)
            return rule

    def web_off(self, p: Any, call: Any) -> dict[str, Any]:
        """ "Turn this rule off" on an act of Done as you."""
        _web(call)
        self._turn(p.id, False)
        return {"changed": 1}

    def cli(self, argv: list[str], p: CommandCall) -> CommandResult:
        verb = argv[0] if argv else "list"
        rest = argv[1:]
        if verb in ("help", "-h", "--help"):
            return CommandResult(text=USAGE)
        if verb == "list":
            if any(a != "--json" for a in rest):
                return CommandResult(text=f"unknown argument\n{USAGE}", exit=2)
            return CommandResult(text=self._listed("--json" in rest))
        if verb not in ("add", "on", "off"):
            return CommandResult(text=f"no rules command {verb!r}\n{USAGE}", exit=2)
        if p.caller is not None:
            return CommandResult(text=AGENT_REFUSED.format(sid=p.caller.sessionId), exit=1)
        try:
            if verb == "add":
                rules = self._add(self._parsed(rest))
                return CommandResult(text=f"added {_line(rules[-1])}")
            if len(rest) != 1:
                raise Usage(f"rules {verb} takes one rule id")
            return CommandResult(text=f"{verb}: {_line(self._turn(rest[0], verb == 'on'))}")
        except Usage as no:
            return CommandResult(text=f"{no}\n{USAGE}", exit=2)
        except (LookupError, ValueError) as no:
            return CommandResult(text=str(no), exit=1)

    def _listed(self, as_json: bool) -> str:
        rules = self.all()
        if as_json:
            return json.dumps(rules, indent=2)
        return "\n".join(_line(r) for r in rules) or "(no acting rules)"

    def _parsed(self, argv: list[str]) -> ActingRule:
        flags: dict[str, Any] = {}
        words = iter(argv)
        for word in words:
            if word in ADD_SWITCHES:
                flags[word] = True
            elif word in ADD_FLAGS:
                value = next(words, None)
                if value is None:
                    raise Usage(f"{word} needs a value")
                flags[word] = value
            else:
                raise Usage(f"unknown argument {word!r}")
        missing = [f for f in ("--kind", "--condition", "--answer") if f not in flags]
        if missing:
            raise Usage(f"rules add needs {', '.join(missing)}")
        try:
            return ActingRule(
                kind=flags["--kind"],
                condition=flags["--condition"],
                answer=flags["--answer"],
                scope=self._scope(flags.get("--scope", ALL)),
                act="never" if flags.get("--never") else "act",
                on=not flags.get("--off"),
            )
        except ValidationError as no:
            raise Usage(f"--kind is approval, decision or offer: {no.errors()[0]['msg']}") from None

    def _scope(self, text: str) -> str:
        """A task by key or id, a session by name or id, to their ids."""
        scope = Scope.parse(text)
        if scope.kind == "task":
            task = self.hage.tasks.get(scope.id)
            if task is None:
                raise LookupError(f"no task {scope.id!r}")
            return str(Scope("task", task["taskId"]))
        if scope.kind == "session":
            return str(Scope("session", self.hage.sessions.resolve(scope.id)["id"]))
        return str(scope)


def _web(call: Any) -> None:
    if call.via != "web":
        raise PermissionError("acting rules are the human's: change them in hage web")


def _line(rule: dict[str, Any]) -> str:
    state = "on" if rule["on"] else "off"
    return (
        f"{rule['id']}  {state}  {rule['act']}  {rule['kind']}  {rule['scope']}"
        f"  when: {rule['condition']}  answer: {rule['answer']}"
    )


def register_rules(hage: Hage) -> Rules:
    r = Rules(hage)
    hage.rpc("actingRules", r.get, params=NoParams, result=ActingRules, web=True, public=True)
    hage.rpc("setActingRules", r.set, params=ActingRules, result=ActingRules, web=True)
    hage.rpc("addActingRule", r.add, params=ActingRule, result=ActingRules, web=True)
    return r
