"""Acting as the human (ADR 0006): an acting rule's match becomes an act.

An item whose match (`item["acting"]`, from `acting.py`) says `act` waits the grace delay with
Stop, then the Assistant sends the rule's answer (`hage.sessions.prompt`, origin `acting rule`)
or answers the Question ask (`hage.asks.answer`). What became of it is `item["act"]`:

- `waiting` (`due`): "acting in N s", with Stop on the item and in a banner;
- `stopped`: the human pressed Stop; a normal item;
- `off`: `assistantActing` is off, "a rule would act"; nothing is sent;
- `capped` (`count`): `assistantActingMaxInRow` acts in a row in the session; the next turn is
  the human's;
- `never` (`why`): a built-in never (a slash command, a late item, a session that does not
  accept agent messages);
- `refused` (`why`, `reason`): core or the session refused it; shown, never tried again;
- `done`: sent or answered; the act is in "Done as you" (`did/` keys).

The count in a row is `row/<sessionId>`: an act adds one, a human turn sets it to 0. The
schedule is memory; after a restart a waiting act waits its delay again.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

from pydantic import BaseModel

from hage.extension_api import (
    ORIGIN_ACTING_RULE,
    ORIGIN_PREPARED_REPLY,
    REFUSED_BUSY,
    CommandCall,
    CommandResult,
)

from .notify import Banner
from .workers import Workers

DID = "did/"
ROW = "row/"
SWITCH = "assistantActing"
MAX_IN_ROW = "assistantActingMaxInRow"
DELAY = "assistantActingDelaySeconds"
# Turns that are the human's own: they set the count in a row to 0.
HUMAN_SOURCES = ("hage", "transcript")
QUIET = ("waiting", "capped", "done")

USAGE = """usage: hage assistant acts [--json]
       hage assistant acts stop <item>

acts lists what the Assistant did as you (the last record days). stop stops an act that waits
its delay; only the human stops one."""


class ItemId(BaseModel):
    id: str


class FollowUp(BaseModel):
    id: str
    text: str


class Acts(BaseModel):
    acts: list[dict[str, Any]]


class Stopped(BaseModel):
    stopped: bool


class Count(BaseModel):
    changed: int


class Done(BaseModel):
    """`dismissed` or `replied` on an act of "Done as you"."""

    id: str
    change: str


class Actor:
    def __init__(
        self,
        hage: Any,
        queue: Any,
        tell: Callable[[list[dict[str, Any]]], Any],
        prompt: Callable[..., dict[str, Any]],
        show: Callable[[Banner], None],
        now: Callable[[], float] = time.time,
        run: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self.hage = hage
        self.queue = queue
        self.tell = tell
        self.prompt = prompt
        self.show = show
        self.now = now
        self.run = run or partial(Workers(hage, "assistant-act").put, "the Assistant's act")
        self.lock = threading.Lock()
        self.pending: dict[str, float] = {}

    def changes(self, changes: list[dict[str, Any]]) -> None:
        for c in changes:
            if c["change"] in ("came", "matched"):
                self.consider(c["itemId"])
            elif c["change"] == "left":
                with self.lock:
                    self.pending.pop(c["itemId"], None)

    def consider(self, item_id: str) -> None:
        item = self.queue.get(item_id)
        match = (item or {}).get("acting") or {}
        if (
            item is None
            or item["left"] is not None
            or item.get("act")
            or match.get("state") != "act"
        ):
            return
        rule = match["rule"]
        if (blocked := self._blocked(item, match)) is not None:
            self._set(item_id, blocked)
            if blocked["state"] == "capped":
                self.show(Banner("capped", (item_id,), item["sessionId"]))
            return
        delay = float(self.hage.settings.get(DELAY))
        due = self.now() + delay
        with self.lock:
            self.pending[item_id] = due
        self._set(item_id, {"state": "waiting", "rule": rule, "due": due})
        self.show(Banner("acting", (item_id,), item["sessionId"], actions=("stop",)))

    def _blocked(self, item: dict[str, Any], match: dict[str, Any]) -> dict[str, Any] | None:
        """Why the item may not be acted on now, as its act; None when it may."""
        rule = match["rule"]
        if item.get("late"):
            return {"state": "never", "why": "late", "rule": rule}
        if "answer" in match and match["answer"].lstrip().startswith("/"):
            return {"state": "never", "why": "slash", "rule": rule}
        if not self._accepts(item["sessionId"]):
            return {"state": "never", "why": "messages-off", "rule": rule}
        if not self.hage.settings.core(SWITCH):
            return {"state": "off", "rule": rule}
        count = self.in_row(item["sessionId"])
        if count >= int(self.hage.settings.get(MAX_IN_ROW)):
            return {"state": "capped", "rule": rule, "count": count}
        return None

    def _accepts(self, session_id: str) -> bool:
        """The session takes agent messages (agent-messages' switch); yes without that
        extension."""
        try:
            got = self.hage.ext("agent-messages").call("accepts", {"sessionId": session_id})
        except Exception:  # noqa: BLE001 - agent-messages is off or reloading
            return True
        return bool(got.get("accept", True))

    def tick(self) -> None:
        now = self.now()
        with self.lock:
            due = [i for i, at in self.pending.items() if at <= now]
            for item_id in due:
                del self.pending[item_id]
        for item_id in due:
            self.run(lambda i=item_id: self.fire(i))

    def resume(self) -> None:
        """After a start or a reload: a waiting act waits its delay again."""
        for item in self.queue.ranked():
            if (item.get("act") or {}).get("state") == "waiting":
                due = self.now() + float(self.hage.settings.get(DELAY))
                with self.lock:
                    self.pending[item["id"]] = due
                self._set(item["id"], {**item["act"], "due": due})

    def stop(self, item_id: str) -> bool:
        with self.lock:
            waited = self.pending.pop(item_id, None) is not None
        item = self.queue.get(item_id)
        if not waited or item is None or (item.get("act") or {}).get("state") != "waiting":
            return False
        self._set(item_id, {"state": "stopped", "rule": item["act"]["rule"], "at": self.now()})
        return True

    def fire(self, item_id: str) -> None:
        item = self.queue.get(item_id)
        if item is None or item["left"] is not None:
            return
        if (item.get("act") or {}).get("state") != "waiting":
            return
        match = item["acting"]
        rule = match["rule"]
        if (blocked := self._blocked(item, match)) is not None:
            self._set(item_id, blocked)
            self._notify(item)
            return
        if item["askId"] is None:
            if self.hage.sessions.turn(item["sessionId"]) is not None:
                self._refused(item, rule, REFUSED_BUSY, None)
                return
            text = match["answer"]
            result = self.prompt(item, text, origin=ORIGIN_ACTING_RULE, rule=rule)
            self.tell(self.queue.replied(item_id, text, result, rule=rule))
            if not result.get("sent"):
                self._refused(item, rule, result.get("refused") or "error", result.get("reason"))
                return
            self._done(item, rule, text=text, how=result["sent"])
            return
        try:
            result = self.hage.asks.answer(item["askId"], match["answers"], rule=rule)
        except Exception as e:  # noqa: BLE001 - the human sees why, on the item
            result = {"answered": False, "refused": "error", "reason": str(e)}
        if not result.get("answered"):
            self._refused(item, rule, result.get("refused") or "error", result.get("reason"))
            return
        self._done(item, rule, answers=match["answers"], how="answered")

    def _refused(self, item: dict[str, Any], rule: str, why: str, reason: str | None) -> None:
        self._set(item["id"], {"state": "refused", "rule": rule, "why": why, "reason": reason})
        self._notify(item)

    def _notify(self, item: dict[str, Any]) -> None:
        """The act did not happen: the item notifies as a normal one, at once."""
        self.show(Banner(item["kind"], (item["id"],), item["sessionId"]))

    def _done(self, item: dict[str, Any], rule_id: str, **what: Any) -> None:
        sid = item["sessionId"]
        with self.lock:
            self.hage.state.put(ROW + sid, self.in_row(sid) + 1)
        rule = next((r for r in self.hage.state.get("acting") or [] if r["id"] == rule_id), {})
        at = self.now()
        did = {
            "id": f"{at:017.6f}-{secrets.token_hex(3)}",
            "at": at,
            "itemId": item["id"],
            "sessionId": sid,
            "kind": item["kind"],
            "rule": rule_id,
            "condition": rule.get("condition"),
            "quote": _quote(item),
            "text": what.get("text"),
            "answers": what.get("answers"),
            "how": what["how"],
            "dismissed": False,
            "reply": None,
        }
        self.hage.state.put(DID + did["id"], did)
        self._set(item["id"], {"state": "done", "rule": rule_id, "at": at, "did": did["id"]})

    def _set(self, item_id: str, act: dict[str, Any]) -> None:
        self.tell(self.queue.act(item_id, act))

    def in_row(self, session_id: str) -> int:
        return int(self.hage.state.get(ROW + session_id) or 0)

    def turn_started(self, p: Any) -> None:
        human = p.source in HUMAN_SOURCES or p.origin == ORIGIN_PREPARED_REPLY
        if human and p.origin != ORIGIN_ACTING_RULE:
            self.hage.state.delete(ROW + p.sessionId)

    def forgotten(self, session_id: str) -> None:
        self.hage.state.delete(ROW + session_id)

    def acts(self) -> list[dict[str, Any]]:
        """The acts, newest first, dismissed ones too."""
        return sorted((v for _, v in self.hage.state.items(DID)), key=lambda d: -d["at"])

    def _did(self, did_id: str) -> dict[str, Any]:
        did = self.hage.state.get(DID + did_id)
        if did is None:
            raise LookupError(f"no act {did_id!r} in Done as you")
        return did

    def dismiss(self, did_id: str) -> None:
        did = self._did(did_id)
        did["dismissed"] = True
        self.hage.state.put(DID + did_id, did)
        self.hage.emit("done", {"id": did_id, "change": "dismissed"})

    def follow_up(self, did_id: str, text: str) -> None:
        """The human's own reply after an act, sent as a prepared reply is."""
        did = self._did(did_id)
        result = self.prompt({"sessionId": did["sessionId"]}, text)
        did["reply"] = {"text": text, "at": self.now(), **result}
        self.hage.state.put(DID + did_id, did)
        self.hage.emit("done", {"id": did_id, "change": "replied"})

    def prune(self, days: float) -> None:
        cutoff = self.now() - days * 86400
        for key, did in self.hage.state.items(DID):
            if did["at"] < cutoff:
                self.hage.state.delete(key)

    def web_acts(self, p: Any, call: Any) -> dict[str, Any]:
        return {"acts": self.acts()}

    def web_stop(self, p: ItemId, call: Any) -> dict[str, Any]:
        _human(call, "Stop")
        return {"stopped": self.stop(p.id)}

    def web_dismiss(self, p: ItemId, call: Any) -> dict[str, Any]:
        _human(call, "dismiss")
        self.dismiss(p.id)
        return {"changed": 1}

    def web_reply(self, p: FollowUp, call: Any) -> dict[str, Any]:
        _human(call, "send")
        text = p.text.strip()
        if not text:
            raise ValueError("an empty reply is not sent")
        self._did(p.id)
        self.run(lambda: self.follow_up(p.id, text))
        return {"changed": 1}

    def cli(self, argv: list[str], p: CommandCall) -> CommandResult:
        verb = argv[0] if argv else "list"
        if verb in ("help", "-h", "--help"):
            return CommandResult(text=USAGE)
        if verb in ("list", "--json"):
            as_json = "--json" in argv
            if any(a not in ("list", "--json") for a in argv):
                return CommandResult(text=f"unknown argument\n{USAGE}", exit=2)
            acts = self.acts()
            if as_json:
                return CommandResult(text=json.dumps(acts, indent=2))
            return CommandResult(text="\n".join(map(_line, acts)) or "(no acts)")
        if verb != "stop" or len(argv) != 2:
            return CommandResult(text=f"no acts command {' '.join(argv)!r}\n{USAGE}", exit=2)
        if p.caller is not None:
            return CommandResult(
                text=f"only the human stops an act; this runs in agent session"
                f" {p.caller.sessionId}",
                exit=1,
            )
        if not self.stop(argv[1]):
            return CommandResult(text=f"no act waits on {argv[1]!r}", exit=1)
        return CommandResult(text=f"stopped the act on {argv[1]}: it waits for you")


def _quote(item: dict[str, Any]) -> str:
    """The agent's words the act answered."""
    if item["askId"] is not None:
        questions = [
            q.get("question") or ""
            for o in (item.get("ask") or {}).get("options") or []
            for q in o.get("questions") or []
        ]
        title = ((item.get("ask") or {}).get("toolCall") or {}).get("title") or ""
        return " ".join(questions) or title
    return " ".join(
        p.get("quote") or "" for p in item["items"] if p.get("kind") in ("decision", "approval")
    ).strip()


def _line(did: dict[str, Any]) -> str:
    at = datetime.fromtimestamp(did["at"]).isoformat(timespec="seconds")
    sent = did["text"] if did["text"] is not None else json.dumps(did["answers"])
    return f"{at}  {did['sessionId']}  rule {did['rule']}  sent: {sent}  to: {did['quote']}"


def _human(call: Any, what: str) -> None:
    if call.via != "web":
        raise PermissionError(f"{what} is the human's act: press it in hage web")


def register_acts(hage: Any, queue: Any, tell: Any, prompt: Any, show: Any) -> Actor:
    a = Actor(hage, queue, tell, prompt, show)
    hage.event("done", Done)
    hage.rpc("acts", a.web_acts, params=_NoParams, result=Acts, web=True, public=True)
    hage.rpc("stopAct", a.web_stop, params=ItemId, result=Stopped, web=True)
    hage.rpc("dismissAct", a.web_dismiss, params=ItemId, result=Count, web=True)
    hage.rpc("replyAct", a.web_reply, params=FollowUp, result=Count, web=True)
    hage.on("turn.started", a.turn_started)
    hage.on("session.forgotten", lambda e: a.forgotten(e.sessionId))
    return a


class _NoParams(BaseModel):
    pass
