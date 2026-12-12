"""The chat in hage web: the human talks to an Assistant session.

A line from an item or a session of a Task goes to that Task's Assistant session, any other
to the global one. A line the human sends is kept, then sent on a thread (the session may need
a start or a wake). Each turn end of an Assistant session is the Assistant's line, with its
scope and name. Lines are `chat/<time>/<n>` in `hage.state`; the newest `KEEP` stay.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from .sessions import GLOBAL

CHAT = "chat/"
KEEP = 200
SHOWN = 60


class ChatText(BaseModel):
    text: str
    # The session the chat was opened from: its Task's Assistant session answers.
    sessionId: str | None = None


class Said(BaseModel):
    """A new chat line: `id`, `from` (you, assistant or hage), `text`, `at`."""

    model_config = ConfigDict(extra="allow")

    id: str
    text: str


class ChatLine(BaseModel):
    line: dict[str, Any]


class Nothing(BaseModel):
    pass


class ChatLines(BaseModel):
    lines: list[dict[str, Any]]


class Chat:
    def __init__(self, hage: Any, sessions: Any, now: Callable[[], float] = time.time) -> None:
        self.hage = hage
        self.sessions = sessions
        self.now = now
        self.lock = threading.Lock()
        self._seq = itertools.count()

    def say(self, p: ChatText, call: Any) -> dict[str, Any]:
        if call.via != "web":
            raise PermissionError("the chat is the human's: write in hage web")
        text = p.text.strip()
        if not text:
            raise ValueError("an empty line is not sent")
        scope = self.sessions.scope_of(p.sessionId) if p.sessionId else GLOBAL
        line = self._put("you", text, scope)
        threading.Thread(
            target=self._send, args=(text, scope), name="assistant-chat", daemon=True
        ).start()
        return {"line": line}

    def _send(self, text: str, scope: str) -> None:
        try:
            mark = self.sessions.ensure(scope)
            res = self.hage.sessions.prompt(
                mark["sessionId"],
                text,
                sender=None,
                hop=0,
                ifIdle=False,
                wake=True,
                wakeNote="woken by your line in the Assistant chat",
            )
            if res.get("refused"):
                self._put("hage", f"Not sent: {res['refused']}", scope)
        except Exception as e:  # noqa: BLE001 - the human sees why, in the chat
            self.hage.log.exception("the Assistant chat")
            self._put("hage", f"Not sent: {e}", scope)

    def turn_ended(self, p: Any) -> None:
        mark = self.sessions.mark(p.sessionId)
        if mark is None or not (p.finalText or "").strip():
            return
        self._put("assistant", p.finalText.strip(), mark["scope"], mark["name"])

    def log(self, p: Nothing, call: Any) -> dict[str, Any]:
        return {"lines": [v for _, v in sorted(self.hage.state.items(CHAT))][-SHOWN:]}

    def _put(self, who: str, text: str, scope: str, name: str | None = None) -> dict[str, Any]:
        with self.lock:
            at = self.now()
            key = f"{CHAT}{at:017.6f}/{next(self._seq):08d}"
            line = {"id": key[len(CHAT) :], "from": who, "text": text, "at": at, "scope": scope}
            if name is not None:
                line["name"] = name
            self.hage.state.put(key, line)
            keys = sorted(k for k, _ in self.hage.state.items(CHAT))
            for old in keys[:-KEEP]:
                self.hage.state.delete(old)
        self.hage.emit("chat", line)
        return line


def register_chat(hage: Any, sessions: Any) -> Chat:
    c = Chat(hage, sessions)
    hage.event("chat", Said)
    hage.on("turn.ended", c.turn_ended)
    hage.rpc("chat", c.say, params=ChatText, result=ChatLine, web=True)
    hage.rpc("chatLog", c.log, params=Nothing, result=ChatLines, web=True)
    return c
