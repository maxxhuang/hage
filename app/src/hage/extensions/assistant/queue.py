"""The Assistant's queue: one ranked list of what sessions wait on the human for.

An item is a loose end or a Result to review (one turn, keyed by its `turnId`) or an open ask
(`ask/<askId>`). Each item is one `hage.state` key, `q/<id>`. An item that left keeps its key,
with `left`, so a turn fed again does not come back; it goes with the record after the record
days. The record is `rec/<time>/<n><random>`, one key for each event. `s/<sessionId>` is the
latest turn start of each session: a loose end that ended before it is stale when it arrives.
`stopped/<sessionId>` is the latest `session.stop` of it: until a turn starts after it, a loose end
that arrives is gone, as it is the turn the stop cut, told late. `closed/<sessionId>` is the same
for a session closed in its own terminal.
"""

from __future__ import annotations

import itertools
import pickle
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ITEM = "q/"
RECORD = "rec/"
STARTED = "s/"
READ_RESULT = "read-result/"
ASK = "ask/"
STOPPED = "stopped/"
CLOSED = "closed/"

Kind = Literal["ask", "decision", "approval", "error", "interrupted", "action", "offer", "result"]
TIERS: dict[str, int] = {
    "ask": 1,
    "decision": 2,
    "approval": 2,
    "error": 3,
    "interrupted": 3,
    "action": 4,
    "offer": 5,
    "result": 6,
}
# An item up to this tier is red: its session is in the Needs you lane. Offers and results are not.
RED_TIER = 4
Why = Literal["superseded", "dismissed", "gone", "closed", "read"]
GoneHow = Literal["forgotten", "archived", "stopped", "terminal-closed"]


class Part(BaseModel):
    """One typed thing a turn left the human, with the agent's words as a quote."""

    model_config = ConfigDict(extra="allow")

    kind: Literal["decision", "approval", "error", "interrupted", "action", "offer", "result"]
    quote: str = ""


class LooseEnd(BaseModel):
    """What detection feeds for one turn."""

    sessionId: str
    turnId: str
    # The turn's end time; a late turn's real one.
    at: float
    late: bool = False
    items: list[Part] = Field(min_length=1)
    reason: str = ""
    # The checks that said yes, joined by `+` (`regex+model`).
    found: str | None = None
    # The promotion rule that made an offer an approval.
    rule: str | None = None
    draft: str | None = None
    # The end of the turn's final text: the page marks each part's quote in it.
    tail: str = ""
    # The acting rules' match (`acting.py`), else None.
    acting: dict[str, Any] | None = None


Change = dict[str, Any]


class Queue:
    """Every write is a read-change-write under `lock`, and every read takes `lock`, so a reader
    sees each write whole. Each write returns its changes:
    `{itemId, sessionId, change: came|seen|left|matched|drafted|sent|refused|act, why}`."""

    def __init__(self, state: Any, now: Callable[[], float] = time.time) -> None:
        self.state = state
        self.now = now
        self.lock = threading.RLock()
        self._seq = itertools.count()
        self._late: list[str] = []
        self._late_at = 0.0
        self._marks: dict[str, dict[str, list[dict[str, str]]]] | None = None
        self._open_items: dict[str, dict[str, dict[str, Any]]] | None = None

    def add(self, end: LooseEnd) -> list[Change]:
        """A loose end enters once for its turn; [] when the turn is known already. A turn
        told again with a new final text replaces its item while it is open: unseen again,
        `replaced` in the record."""
        kind = min((p.kind for p in end.items), key=TIERS.__getitem__)
        item = {
            "id": end.turnId,
            "sessionId": end.sessionId,
            "turnId": end.turnId,
            "askId": None,
            "kind": kind,
            "tier": TIERS[kind],
            "at": end.at,
            "late": end.late,
            "items": [p.model_dump() for p in end.items],
            "reason": end.reason,
            "found": end.found,
            "rule": end.rule,
            "draft": end.draft,
            "tail": end.tail,
            "ask": None,
            "acting": end.acting,
        }
        with self.lock:
            known = self.state.get(ITEM + item["id"])
            if known is not None:
                if known["left"] is not None or known["tail"] == item["tail"]:
                    return []
                self._put({**item, "enteredAt": known["enteredAt"], "seenAt": None, "left": None})
                self._log("replaced", item)
                return [_change(item, "came")]
            started = self.state.get(STARTED + end.sessionId)
            for mark, how in ((STOPPED, "stopped"), (CLOSED, "terminal-closed")):
                ended = self.state.get(mark + end.sessionId)
                if ended is not None and (started is None or started < ended):
                    self._put({**item, **self._fresh(), "left": self._left("gone", how)})
                    self._log("gone", item, how)
                    return []
            if started is not None and end.at < started:
                self._put({**item, **self._fresh(), "left": self._left("superseded")})
                self._log("superseded", item)
                return []
            if end.late:
                self._late.append(item["id"])
                self._late_at = self.now()
            return [self._enter(item)]

    def add_ask(self, ask: dict[str, Any]) -> list[Change]:
        """An open ask, as `hage.asks.get` gives it."""
        item = {
            "id": ASK + ask["askId"],
            "sessionId": ask["sessionId"],
            "turnId": None,
            "askId": ask["askId"],
            "kind": "ask",
            "tier": TIERS["ask"],
            "at": ask.get("createdAt") or self.now(),
            "late": False,
            "items": [],
            "reason": "",
            "found": None,
            "rule": None,
            "draft": None,
            "tail": "",
            "ask": {"toolCall": ask.get("toolCall"), "options": ask.get("options")},
            "acting": None,
        }
        with self.lock:
            if self.state.get(ITEM + item["id"]) is not None:
                return []
            return [self._enter(item)]

    def _enter(self, item: dict[str, Any]) -> Change:
        self._put({**item, **self._fresh(), "left": None})
        self._log("came", item)
        return _change(item, "came")

    def _fresh(self) -> dict[str, Any]:
        return {"enteredAt": self.now(), "seenAt": None}

    def supersede(self, session_id: str, at: float | None) -> list[Change]:
        """A new turn started in the session: its loose ends are stale (asks stay)."""
        at = self.now() if at is None else at
        with self.lock:
            read = self.state.get(READ_RESULT + session_id)
            if read is not None and read["at"] <= at:
                self.state.delete(READ_RESULT + session_id)
            if at > self.state.get(STARTED + session_id, float("-inf")):
                self.state.put(STARTED + session_id, at)
            stale = [i for i in self._open(session_id) if i["askId"] is None and i["at"] <= at]
            return [self._leave(i, "superseded") for i in stale]

    def found_nothing(self, turn_id: str, tail: str) -> list[Change]:
        """The turn, told again with a new final text, leaves nothing: its open item from the
        first end leaves."""
        with self.lock:
            item = self.state.get(ITEM + turn_id)
            if item is None or item["left"] is not None or item["tail"] == tail:
                return []
            return [self._leave(item, "superseded", "retold")]

    def dismiss(self, item_id: str) -> list[Change]:
        with self.lock:
            item = self._must(item_id)
            if item["askId"] is not None:
                raise ValueError("an ask cannot be dismissed: answer it, or it closes itself")
            return [self._leave(item, "dismissed")] if item["left"] is None else []

    def dismiss_session(self, session_id: str) -> list[Change]:
        """Every open loose end of the session leaves; its asks stay."""
        with self.lock:
            return [
                self._leave(i, "dismissed") for i in self._open(session_id) if i["askId"] is None
            ]

    def close_ask(self, ask_id: str, how: str) -> list[Change]:
        with self.lock:
            item = self.state.get(ITEM + ASK + ask_id)
            if item is None or item["left"] is not None:
                return []
            return [self._leave(item, "closed", how)]

    def gone(self, session_id: str, how: GoneHow, at: float | None = None) -> list[Change]:
        """The session was forgotten, archived, stopped or closed in its terminal: every item
        of it leaves, asks too.
        The turn a stop cut may end after it, and a closed session's last turn may be told
        late: its loose end enters gone. `at` is when it ended, else now: a stop heard after
        the next turn started must not take that turn."""
        with self.lock:
            self.state.delete(READ_RESULT + session_id)
            changes = [self._leave(i, "gone", how) for i in self._open(session_id)]
            if how == "forgotten":
                self.state.delete(STARTED + session_id)
                self.state.delete(STOPPED + session_id)
                self.state.delete(CLOSED + session_id)
            elif how == "stopped":
                self.state.put(STOPPED + session_id, self.now() if at is None else at)
            elif how == "terminal-closed":
                self.state.put(CLOSED + session_id, self.now())
            return changes

    def _leave(self, item: dict[str, Any], why: Why, how: str | None = None) -> Change:
        item["left"] = self._left(why, how)
        self._put(item)
        self._log(why, item, how)
        return _change(item, "left", why)

    def _left(self, why: Why, how: str | None = None) -> dict[str, Any]:
        return {"why": why, "at": self.now(), "how": how}

    def matched(self, item_id: str, acting: dict[str, Any] | None) -> list[Change]:
        """An open ask's acting match, which comes after the ask entered."""
        with self.lock:
            item = self.state.get(ITEM + item_id)
            if item is None or item["left"] is not None or acting is None:
                return []
            item["acting"] = acting
            self._put(item)
            return [_change(item, "matched")]

    def act(self, item_id: str, act: dict[str, Any]) -> list[Change]:
        """What became of an acting rule's match (`acts.py`); also on an item that left,
        as an act's turn may start before the answer comes."""
        with self.lock:
            item = self._must(item_id)
            item["act"] = act
            self._put(item)
            self._log("act", item, act["state"], rule=act.get("rule"))
            return [_change(item, "act", act["state"])]

    def redraft(self, item_id: str, text: str) -> list[Change]:
        """A new prepared reply from an Assistant session. The page keeps a box the human
        edited: a new draft never writes over an edit."""
        with self.lock:
            item = self._must(item_id)
            if item["left"] is not None:
                raise LookupError(f"queue item {item_id!r} left the queue")
            if item["askId"] is not None:
                raise ValueError("an ask has no prepared reply: the user answers it")
            item["draft"] = text
            self._put(item)
            self._log("drafted", item)
            return [_change(item, "drafted")]

    def replied(
        self, item_id: str, text: str, result: dict[str, Any], rule: str | None = None
    ) -> list[Change]:
        """What `hage.sessions.prompt` did with the human's reply, or with an acting
        rule's answer (`rule`): `sent` keeps the text, the draft and whether the human
        edited it; `refused` keeps why. Also for an item that left, as its turn may start
        before the answer comes."""
        with self.lock:
            item = self._must(item_id)
            if result.get("sent"):
                draft = item["draft"]
                sent = {
                    "text": text,
                    "at": self.now(),
                    "draft": draft,
                    "edited": text.strip() != (draft or "").strip(),
                    "how": result["sent"],
                    "woke": bool(result.get("woke")),
                    "rule": rule,
                }
                item["sent"], item["refused"] = sent, None
                self._put(item)
                self._log(
                    "sent",
                    item,
                    sent["how"],
                    text=text,
                    draft=draft,
                    edited=sent["edited"],
                    rule=rule,
                )
                return [_change(item, "sent")]
            why = result.get("refused") or "error"
            item["refused"] = {
                "why": why,
                "at": self.now(),
                "text": text,
                "reason": result.get("reason"),
                "rule": rule,
            }
            self._put(item)
            self._log("refused", item, why, rule=rule)
            return [_change(item, "refused", why)]

    def seen(self, item_id: str | None = None, session_id: str | None = None) -> list[Change]:
        """The human opened the item in the queue, or the session's view (every item that
        ended before now). The session's view reads its Result to review: it leaves."""
        with self.lock:
            if item_id is not None:
                items = [self._must(item_id)]
            else:
                now = self.now()
                items = [i for i in self._open(session_id) if i["at"] <= now]
            changes = []
            read_results = []
            for item in items:
                if item["left"] is None and item["seenAt"] is None:
                    item["seenAt"] = self.now()
                    self._put(item)
                    self._log("seen", item)
                    changes.append(_change(item, "seen"))
                if session_id is not None and item["left"] is None and item["kind"] == "result":
                    read_results.append({"turnId": item["turnId"], "at": item["at"]})
                    changes.append(self._leave(item, "read"))
            if read_results:
                previous = self.state.get(READ_RESULT + session_id)
                if previous is not None:
                    read_results.append(previous)
                self.state.put(READ_RESULT + session_id, max(read_results, key=lambda i: i["at"]))
            return changes

    def _part_kinds(self, session_id: str, results: bool) -> Iterator[str]:
        for i in self._open(session_id):
            if i["askId"] is None and (results or i["kind"] != "result"):
                yield from (p["kind"] for p in i["items"])

    def loose_end_kind(self, session_id: str) -> str | None:
        """The kind of the session's most blocking open loose end."""
        return min(self._part_kinds(session_id, False), key=TIERS.__getitem__, default=None)

    def open_kinds(self, session_id: str) -> list[str]:
        """Each kind of the session's open loose ends and Results to review, once, by tier."""
        return sorted(set(self._part_kinds(session_id, True)), key=lambda k: (TIERS[k], k))

    def top_loose_end(self, session_id: str) -> dict[str, Any] | None:
        """The session's most blocking open loose end or Result to review, oldest first:
        `{kind, quote, red, tier}`; `red` puts it in the Needs you lane. Asks are not in it."""
        parts = [
            (TIERS[p["kind"]], i["at"], n, p)
            for n, i in enumerate(self.ranked(session_id))
            if i["askId"] is None
            for p in i["items"]
        ]
        if not parts:
            return None
        tier, _, _, part = min(parts, key=lambda t: t[:3])
        return {
            "kind": part["kind"],
            "quote": part.get("quote", ""),
            "red": tier <= RED_TIER,
            "tier": tier,
        }

    def unseen_sessions(self) -> set[str]:
        """Sessions with a loose end or a Result to review the human has not seen: attention
        `unseen-result`."""
        with self.lock:
            return {
                i["sessionId"]
                for i in self._open_view()
                if i["askId"] is None and i["seenAt"] is None
            }

    def ranked(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """The items in the queue, seen ones too: tier, then oldest first."""
        return sorted(self._open(session_id), key=lambda i: (i["tier"], i["at"], i["id"]))

    def marks(self, session_id: str) -> list[dict[str, Any]]:
        with self.lock:
            self._load_index()
            assert self._marks is not None
            marks = dict(self._marks.get(session_id, {}))
            read = self.state.get(READ_RESULT + session_id)
            item = self.state.get(ITEM + read["turnId"]) if read is not None else None
            if item is not None and (item.get("left") or {}).get("why") == "read":
                marks[read["turnId"]] = self._mark_parts(item)
            return [{"turnId": turn, "parts": parts} for turn, parts in marks.items()]

    @staticmethod
    def _mark_parts(item: dict[str, Any]) -> list[dict[str, str]]:
        return [{"kind": p["kind"], "quote": p.get("quote", "")} for p in item["items"]]

    def _index_mark(self, item: dict[str, Any]) -> None:
        assert self._marks is not None
        if item["askId"] is not None:
            return
        sid, turn = item["sessionId"], item["turnId"]
        if item["left"] is None:
            self._marks.setdefault(sid, {})[turn] = self._mark_parts(item)
        elif sid in self._marks:
            self._marks[sid].pop(turn, None)
            if not self._marks[sid]:
                del self._marks[sid]

    def _index_open(self, item: dict[str, Any]) -> None:
        assert self._open_items is not None
        sid = item["sessionId"]
        if item["left"] is None:
            self._open_items.setdefault(sid, {})[item["id"]] = _copy(item)
        elif sid in self._open_items:
            self._open_items[sid].pop(item["id"], None)
            if not self._open_items[sid]:
                del self._open_items[sid]

    def _load_index(self) -> None:
        if self._marks is None:
            self._marks, self._open_items = {}, {}
            for _, item in self.state.items(ITEM):
                self._index_mark(item)
                self._index_open(item)

    def get(self, item_id: str) -> dict[str, Any] | None:
        """The item, also one that left, until the record days pass."""
        with self.lock:
            return self.state.get(ITEM + item_id)

    def sent_replies(self, limit: int) -> list[dict[str, Any]]:
        """The items with a reply the human sent (not an act), also ones that left, newest
        sent first."""
        with self.lock:
            sent = [
                i
                for _, i in self.state.items(ITEM)
                if i.get("sent") and i["sent"].get("rule") is None and i["askId"] is None
            ]
        return sorted(sent, key=lambda i: i["sent"]["at"], reverse=True)[:limit]

    def open_asks(self) -> list[str]:
        with self.lock:
            return [i["askId"] for i in self._open_view() if i["askId"] is not None]

    def record(self, since: float | None = None) -> list[dict[str, Any]]:
        with self.lock:
            rows = [v for _, v in self.state.items(RECORD)]
        return [r for r in rows if since is None or r["at"] >= since]

    def prune(self, days: float) -> None:
        """Drop the record, the left items and the turn starts older than `days`."""
        cutoff = self.now() - days * 86400
        with self.lock:
            for key, row in self.state.items(RECORD):
                if row["at"] < cutoff:
                    self.state.delete(key)
            for key, item in self.state.items(ITEM):
                if item["left"] is not None and item["left"]["at"] < cutoff:
                    self.state.delete(key)
            for key, at in self.state.items(STARTED):
                if at < cutoff:
                    self.state.delete(key)

    def late_summary(self, quiet: float) -> dict[str, Any] | None:
        """The late items since the last summary, once none came for `quiet` seconds."""
        with self.lock:
            if not self._late or self.now() - self._late_at < quiet:
                return None
            items, self._late = self._late, []
            self._log("late", {"id": None, "sessionId": None, "kind": None}, f"{len(items)}")
            return {"count": len(items), "items": items}

    def _open(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return _copy(self._open_view(session_id))

    def _open_view(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """The index's own rows, not copies: read them only for derived values. The caller holds
        `self.lock`."""
        self._load_index()
        assert self._open_items is not None
        sessions = (
            self._open_items.values()
            if session_id is None
            else [self._open_items.get(session_id, {})]
        )
        return sorted((i for s in sessions for i in s.values()), key=lambda i: i["id"])

    def _must(self, item_id: str) -> dict[str, Any]:
        item = self.state.get(ITEM + item_id)
        if item is None:
            raise LookupError(f"no queue item {item_id!r}")
        return item

    def _put(self, item: dict[str, Any]) -> None:
        self._load_index()
        self.state.put(ITEM + item["id"], item)
        self._index_mark(item)
        self._index_open(item)

    def _log(self, event: str, item: dict[str, Any], how: str | None = None, **more: Any) -> None:
        at = self.now()
        self.state.put(
            f"{RECORD}{at:017.6f}/{next(self._seq):08d}{secrets.token_hex(3)}",
            {
                "at": at,
                "event": event,
                "itemId": item["id"],
                "sessionId": item["sessionId"],
                "kind": item["kind"],
                "how": how,
                **more,
            },
        )


def _copy(value: Any) -> Any:
    # Plain data: a pickle round trip copies it several times faster than copy.deepcopy.
    return pickle.loads(pickle.dumps(value, pickle.HIGHEST_PROTOCOL))


def _change(item: dict[str, Any], change: str, why: str | None = None) -> Change:
    return {"itemId": item["id"], "sessionId": item["sessionId"], "change": change, "why": why}
