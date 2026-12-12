"""Send a prepared reply: the human's own turn, by session state.

One core call covers each state: a driven idle session gets a direct prompt; a live session hage
does not drive gets it through its agent's channel when one reads as the human (else
`no-channel`, and the page copies the reply and focuses the pane); an exited one is resumed
first (`wake`). The prompt runs on a thread, as a channel or a resume can take a while; the
answer goes on the item (`sent` or `refused`). The item leaves when the turn starts.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from hage.extension_api import ORIGIN_ACTING_RULE, ORIGIN_PREPARED_REPLY, Origin


class Reply(BaseModel):
    id: str
    text: str


class Sending(BaseModel):
    sending: bool


class Nothing(BaseModel):
    pass


class Items(BaseModel):
    items: list[dict[str, Any]]


# The sent replies the page lists to make a rule from.
SENT_LIMIT = 20


class Sender:
    def __init__(self, hage: Any, queue: Any, tell: Callable[[list[dict[str, Any]]], Any]) -> None:
        self.hage = hage
        self.queue = queue
        self.tell = tell
        self.lock = threading.Lock()
        self.busy: set[str] = set()

    def send(self, p: Reply, call: Any) -> dict[str, Any]:
        """The human's Send in hage web; the answer comes later on the item."""
        if call.via != "web":
            raise PermissionError("send is the human's act: press it in hage web")
        text = p.text.strip()
        if not text:
            raise ValueError("an empty reply is not sent")
        item = self.queue.get(p.id)
        if item is None or item["left"] is not None:
            raise LookupError(f"no queue item {p.id!r} waits")
        if item["askId"] is not None:
            raise ValueError("an ask is answered in the session's panel")
        with self.lock:
            if p.id in self.busy:
                raise ValueError("this reply is being sent")
            self.busy.add(p.id)
        threading.Thread(
            target=self._run, args=(item, text), name="assistant-send", daemon=True
        ).start()
        return {"sending": True}

    def sent_replies(self, p: Nothing, call: Any) -> dict[str, Any]:
        return {"items": self.queue.sent_replies(SENT_LIMIT)}

    def _run(self, item: dict[str, Any], text: str) -> None:
        try:
            self.tell(self.queue.replied(item["id"], text, self.prompt(item, text)))
        finally:
            with self.lock:
                self.busy.discard(item["id"])

    def prompt(
        self,
        item: dict[str, Any],
        text: str,
        *,
        origin: Origin = ORIGIN_PREPARED_REPLY,
        rule: str | None = None,
    ) -> dict[str, Any]:
        """The human's reply, or an acting rule's answer (`rule`), which never wakes."""
        acting = origin == ORIGIN_ACTING_RULE
        try:
            return self.hage.sessions.prompt(
                item["sessionId"],
                text,
                sender=None,
                hop=1 if acting else 0,
                ifIdle=True,
                wake=not acting,
                wakeNote="woken to take your prepared reply from the Assistant",
                origin=origin,
                rule=rule,
            )
        except Exception as e:  # noqa: BLE001 - the human sees why, on the item
            self.hage.log.exception("the Assistant's send")
            return {"sent": None, "refused": "error", "reason": str(e)}


def register_send(hage: Any, queue: Any, tell: Callable[[list[dict[str, Any]]], Any]) -> Sender:
    s = Sender(hage, queue, tell)
    hage.rpc("send", s.send, params=Reply, result=Sending, web=True)
    hage.rpc("sentReplies", s.sent_replies, params=Nothing, result=Items, web=True)
    return s
