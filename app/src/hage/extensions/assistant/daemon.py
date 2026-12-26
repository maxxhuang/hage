"""The Assistant: the code part. It keeps the queue (`queue.py`).

Open asks enter at `ask.opened` and leave at `ask.closed`. Loose ends are fed, one for each
turn, through `Assistant.add_loose_end` (detection in this folder) or the public `add` (another
extension). A loose end leaves when a new turn starts in its session, when the human dismisses
it, or when its session is forgotten, archived, stopped (`session.stop`) or closed in its own
terminal. While a session has a loose end the human has not seen, its attention is
`unseen-result`.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, RootModel

from hage.extension_api import Hage

from .acts import register_acts
from .chat import register_chat
from .looseends import register_detection
from .notify import Notes, declare
from .queue import GoneHow, LooseEnd, Queue
from .rules import register_rules
from .running import register_running
from .send import register_send
from .sessions import register_sessions

TICK_SECONDS = 1.0
# The late items of one restart make one summary once none came for this long.
LATE_QUIET_SECONDS = 2.0
PRUNE_SECONDS = 3600.0
# A session in its own terminal that the sweeps see stopped for this long was closed. A move to
# a Herdr pane, or a take-over, runs it again within one sweep.
CLOSED_SECONDS = 120.0
# A session the Assistant saw running in its own terminal: only such a session can close there.
# hage sees no process of some agents (cursor on Linux, pi without its extension).
TERMINAL = "terminal/"
LOOSE_END = "looseEnd"
TOP = "top"
LOOSE_ENDS = "looseEnds"


class QueueFor(BaseModel):
    sessionId: str | None = None


class Items(BaseModel):
    items: list[dict[str, Any]]


class Marks(BaseModel):
    marks: list[dict[str, Any]]


class MarksChanged(BaseModel):
    sessionId: str


class ItemId(BaseModel):
    id: str


class OneItem(BaseModel):
    item: dict[str, Any] | None


class SeenParams(BaseModel):
    id: str | None = None
    sessionId: str | None = None


class KindField(RootModel[str]):
    pass


class LooseEndsField(RootModel[list[str]]):
    pass


class TopField(BaseModel):
    kind: Literal["decision", "approval", "error", "interrupted", "action", "offer", "result"]
    quote: str
    red: bool
    tier: int


class Changed(BaseModel):
    """One change of the queue: `came`, `seen`, `left` (with `why`) or `matched` (an ask's
    acting match came)."""

    itemId: str
    sessionId: str
    change: str
    why: str | None = None


class Late(BaseModel):
    """The items of turns that ended while the daemon was down, once they stop coming."""

    count: int
    items: list[str]


class Count(BaseModel):
    changed: int


class Entered(BaseModel):
    entered: bool


class RecordSince(BaseModel):
    since: float | None = None


class Record(BaseModel):
    record: list[dict[str, Any]]


class Assistant:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self.queue = Queue(hage.state)
        self.notes = Notes(hage, self.queue)
        self.swept = False
        # When the sweeps first saw a terminal session with open items stopped.
        self.stopped_since: dict[str, float] = {}
        self.pruned = 0.0
        self.detection: Any = None
        self.actor: Any = None

    def add_loose_end(self, end: LooseEnd) -> bool:
        """Feed one turn's loose end; False when that turn is known already or stale."""
        return bool(self._tell(self.queue.add(end)))

    def found_nothing(self, turn_id: str, tail: str) -> None:
        self._tell(self.queue.found_nothing(turn_id, tail))

    def _tell(self, changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for change in changes:
            self.hage.emit("changed", change)
        self.notes.changes(changes)
        if self.actor is not None:
            self.actor.changes(changes)
        for sid in {c["sessionId"] for c in changes}:
            self._mark(sid)
            self.hage.emit("marksChanged", {"sessionId": sid})
        for sid in {c["sessionId"] for c in changes if c["change"] == "came"}:
            if (s := self.hage.sessions.get(sid)) is not None:
                self._note_terminal(s)
        return changes

    def _mark(self, session_id: str) -> None:
        unseen = session_id in self.queue.unseen_sessions()
        self.hage.session.attention(session_id, "unseen" if unseen else None)
        self.hage.session.set(session_id, LOOSE_END, self.queue.loose_end_kind(session_id))
        self.hage.session.set(session_id, TOP, self.queue.top_loose_end(session_id))
        self.hage.session.set(session_id, LOOSE_ENDS, self.queue.open_kinds(session_id) or None)

    def ask_opened(self, p: Any) -> None:
        ask = self.hage.asks.get(p.askId)
        if ask is not None and ask["state"] == "pending":
            self._add_ask(ask)

    def _add_ask(self, ask: dict[str, Any]) -> None:
        if self._tell(self.queue.add_ask(ask)) and self.detection is not None:
            self.detection.ask_came(ask)

    def matched(self, item_id: str, acting: dict[str, Any] | None) -> None:
        self._tell(self.queue.matched(item_id, acting))

    def ask_closed(self, p: Any) -> None:
        self._tell(self.queue.close_ask(p.askId, p.how))

    def turn_started(self, p: Any) -> None:
        self._tell(self.queue.supersede(p.sessionId, p.at))
        self.hage.emit("marksChanged", {"sessionId": p.sessionId})

    def _gone(self, session_id: str, how: GoneHow, at: float | None = None) -> None:
        self._tell(self.queue.gone(session_id, how, at))
        self.hage.emit("marksChanged", {"sessionId": session_id})

    def forgotten(self, p: Any) -> None:
        self.hage.state.delete(TERMINAL + p.sessionId)
        self._gone(p.sessionId, "forgotten")

    def ended(self, p: Any) -> None:
        if p.stopped:
            self._gone(p.sessionId, "stopped", p.exitedAt)

    def archived(self, p: Any) -> None:
        if p.archived:
            self._gone(p.sessionId, "archived")

    def sweep_done(self, p: Any) -> None:
        if not self.swept:
            self.swept = True
            self._first_sweep()
        self._closed_terminals(p.sweptAt)

    def _first_sweep(self) -> None:
        """After a start or a reload: asks that closed while no Assistant listened leave,
        open ones enter, and the unseen marks (memory only) are pushed again."""
        pending = {a["askId"]: a for a in self.hage.asks.pending()}
        for ask_id in self.queue.open_asks():
            if ask_id not in pending:
                self._tell(self.queue.close_ask(ask_id, "ended-elsewhere"))
        for ask in pending.values():
            self._add_ask(ask)
        for sid in {i["sessionId"] for i in self.queue.ranked()}:
            self._mark(sid)
        if self.actor is not None:
            self.actor.resume()

    def _note_terminal(self, s: dict[str, Any]) -> None:
        """Kept in the state, so a close while the daemon was down counts. A session hage
        drives now (also one it took over) loses the mark: hage watches its exit."""
        key = TERMINAL + s["id"]
        if s["live"] and s["ownTerminal"]:
            if self.hage.state.get(key) is None:
                self.hage.state.put(key, True)
        elif s["live"] and self.hage.state.get(key) is not None:
            self.hage.state.delete(key)

    def _closed_terminals(self, at: float) -> None:
        """Items of a session seen running in its own terminal leave once the sweeps see it
        stopped for `CLOSED_SECONDS`. Every live session is noted, as an agent with no
        turn-end hook (codex) tells its last turn only after its process ended."""
        sessions = {s["id"]: s for s in self.hage.sessions.list()}
        for s in sessions.values():
            self._note_terminal(s)
        open_sessions = {i["sessionId"] for i in self.queue.ranked()}
        for sid in list(self.stopped_since):
            if sid not in open_sessions:
                self.stopped_since.pop(sid, None)
        for sid in open_sessions:
            s = sessions.get(sid)
            closed = s is not None and s["ownTerminal"] and not s["live"]
            if not closed or self.hage.state.get(TERMINAL + sid) is None:
                self.stopped_since.pop(sid, None)
            elif at - self.stopped_since.setdefault(sid, at) >= CLOSED_SECONDS:
                self.stopped_since.pop(sid, None)
                self.hage.state.delete(TERMINAL + sid)
                self._gone(sid, "terminal-closed")

    def tick(self) -> None:
        if (late := self.queue.late_summary(LATE_QUIET_SECONDS)) is not None:
            self.hage.emit("late", late)
            self.notes.late(late)
        self.notes.tick()
        if self.actor is not None:
            self.actor.tick()
        if time.time() - self.pruned >= PRUNE_SECONDS:
            self.pruned = time.time()
            self.queue.prune(self.hage.settings.get("recordDays"))
            if self.actor is not None:
                self.actor.prune(self.hage.settings.get("recordDays"))

    def add(self, p: LooseEnd, call: Any) -> dict[str, Any]:
        if call.via != "daemon":
            raise PermissionError("add is for other extensions: detection feeds the queue")
        return {"entered": self.add_loose_end(p)}

    def list_queue(self, p: QueueFor, call: Any) -> dict[str, Any]:
        return {"items": self.queue.ranked(p.sessionId)}

    def marks(self, p: QueueFor, call: Any) -> dict[str, Any]:
        if p.sessionId is None:
            raise ValueError("marks takes a session id")
        return {"marks": self.queue.marks(p.sessionId)}

    def item(self, p: ItemId, call: Any) -> dict[str, Any]:
        return {"item": self.queue.get(p.id)}

    def seen(self, p: SeenParams, call: Any) -> dict[str, Any]:
        _human(call, "seen")
        if (p.id is None) == (p.sessionId is None):
            raise ValueError("seen takes an item id or a session id")
        return {"changed": len(self._tell(self.queue.seen(p.id, p.sessionId)))}

    def dismiss(self, p: ItemId, call: Any) -> dict[str, Any]:
        _human(call, "dismiss")
        return {"changed": len(self._tell(self.queue.dismiss(p.id)))}

    def dismiss_session(self, p: QueueFor, call: Any) -> dict[str, Any]:
        _human(call, "dismissSession")
        if p.sessionId is None:
            raise ValueError("dismissSession takes a session id")
        return {"changed": len(self._tell(self.queue.dismiss_session(p.sessionId)))}

    def record(self, p: RecordSince, call: Any) -> dict[str, Any]:
        return {"record": self.queue.record(p.since)}


def _human(call: Any, what: str) -> None:
    if call.via != "web":
        raise PermissionError(f"{what} is the human's act: press it in hage web")


def register(hage: Hage) -> None:
    a = Assistant(hage)
    hage.session.field(LOOSE_END, KindField)
    hage.session.field(TOP, TopField)
    hage.session.field(LOOSE_ENDS, LooseEndsField)
    hage.event("changed", Changed, public=True)
    hage.event("marksChanged", MarksChanged, public=True)
    hage.event("late", Late, public=True)
    hage.on("ask.opened", a.ask_opened)
    hage.on("ask.closed", a.ask_closed)
    hage.on("turn.started", a.turn_started)
    hage.on("session.forgotten", a.forgotten)
    hage.on("session.archived", a.archived)
    hage.on("session.ended", a.ended)
    hage.on("sweep.done", a.sweep_done)
    hage.every(TICK_SECONDS, a.tick)
    hage.rpc("add", a.add, params=LooseEnd, result=Entered, public=True)
    hage.rpc("queue", a.list_queue, params=QueueFor, result=Items, web=True, public=True)
    hage.rpc("marks", a.marks, params=QueueFor, result=Marks, public=True)
    hage.rpc("item", a.item, params=ItemId, result=OneItem, web=True, public=True)
    hage.rpc("record", a.record, params=RecordSince, result=Record, web=True, public=True)
    hage.rpc("seen", a.seen, params=SeenParams, result=Count, web=True)
    hage.rpc("dismiss", a.dismiss, params=ItemId, result=Count, web=True)
    hage.rpc(
        "dismissSession", a.dismiss_session, params=QueueFor, result=Count, web=True, public=True
    )
    declare(hage)
    rules = register_rules(hage)
    a.sessions = register_sessions(hage, a.queue, a._tell, rules)
    a.detection = register_detection(
        hage, a.add_loose_end, a.sessions.ids, rules.for_session, a.matched, a.found_nothing
    )
    register_chat(hage, a.sessions)
    register_running(hage)
    sender = register_send(hage, a.queue, a._tell)
    a.actor = register_acts(hage, a.queue, a._tell, sender.prompt, a.notes.show)
    a.sessions.acts = a.actor
    hage.rpc("ruleOff", rules.web_off, params=ItemId, result=Count, web=True)
