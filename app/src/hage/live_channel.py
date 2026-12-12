"""Live delivery (#360): prompts sent through the hage extension of a live session hage does
not drive, and the turns they start, by request id.

The agent's events (`channel_turn_start`, `channel_turn_end`, `channel_queue_drop`) can come
before the answer to the send; each is kept on the request and applied when the answer comes.
Only the connection that holds a session can change that session's requests."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import history
from .extension_api import (
    CHANNEL_QUEUED,
    CHANNEL_SENT,
    REFUSED_BUSY,
    REFUSED_NO_ANSWER,
    REFUSED_NO_CHANNEL,
    REFUSED_TYPING,
)
from .ids import new_request_id
from .turns import prompt_key

PROMPT_FRAME = "session.prompt"
TURN_START = "channel_turn_start"
TURN_END = "channel_turn_end"
QUEUE_DROP = "channel_queue_drop"
EVENTS = (TURN_START, TURN_END, QUEUE_DROP)

# asking: sent, no answer yet (or none in time). queued: in the agent's follow-up queue.
# open: its turn runs and has a turn record.
ASKING, QUEUED, OPEN = "asking", "queued", "open"
# Who started a turn an extension sent: the turn record's fields.
STARTER = ("extension", "sender", "hop", "origin", "rule")


@dataclass
class Request:
    session_id: str
    text: str
    # STARTER's fields
    starter: dict[str, Any]
    size: int | None
    at: float
    state: str = ASKING
    # The transcript's size and the time when the agent said the turn started or ended.
    started: tuple[int | None, float] | None = None
    # Where the turn started, once it is open: its end is read from it (`Channels.turn_end`).
    start: int | None = None
    ended: int | None = None
    end_seen: bool = False
    # Its turn starts and ends as the transcript shows (a queue-only channel says nothing).
    by_transcript: bool = False


@dataclass
class _Hold:
    agent_type: str
    send: Any
    frames: frozenset[str]


@dataclass
class Channels:
    store: Any
    transcript_size: Callable[[str], int | None]
    # `turn_end(session_id, start)`: where a turn that started at `start` ends. None: the size now.
    turn_end: Callable[[str, int | None], int | None] | None = None
    _holds: dict[str, _Hold] = field(default_factory=dict)
    _requests: dict[str, Request] = field(default_factory=dict)

    # -- the hold -----------------------------------------------------------------------

    def hold(
        self,
        session_id: str,
        agent_type: str,
        send: Any,
        frames: Any,
        channel_turn: Any,
        driven: bool,
    ) -> None:
        """A hello. After a daemon restart, the turn the extension says still runs gets its
        record back; any other open record of this session ended while hage was down."""
        self._holds[session_id] = _Hold(
            agent_type,
            send,
            frozenset(f for f in frames if isinstance(f, str))
            if isinstance(frames, list)
            else frozenset(),
        )
        if driven:
            return
        known = {r for r, q in self._requests.items() if q.session_id == session_id}
        for origin in self.store.turn_origins(session_id):
            request_id = origin["request_id"]
            if origin["end_offset"] is not None or not request_id or request_id in known:
                continue
            if request_id == channel_turn:
                self._requests[request_id] = Request(
                    session_id,
                    "",
                    {k: origin[k] for k in STARTER},
                    origin["transcript_offset"],
                    origin["at"],
                    state=OPEN,
                    start=origin["transcript_offset"],
                )
            else:
                self._end(request_id, session_id, origin["transcript_offset"])

    def drop(self, session_id: str, send: Any) -> bool:
        """The hold's connection dropped: its turns end and its queued prompts are gone."""
        if (hold := self._holds.get(session_id)) is None or hold.send is not send:
            return False
        del self._holds[session_id]
        for request_id, q in list(self._requests.items()):
            if q.session_id == session_id:
                del self._requests[request_id]
                if q.state == OPEN:
                    self._end(request_id, session_id, q.start)
        return True

    def frames(self) -> list[dict[str, Any]]:
        """Each held session and the frames its extension reads."""
        return [
            {"sessionId": s, "agent": h.agent_type, "frames": sorted(h.frames)}
            for s, h in self._holds.items()
        ]

    # -- a send -------------------------------------------------------------------------

    def send_of(self, session_id: str) -> Any:
        """The connection to send a live delivery down, or None: no channel."""
        hold = self._holds.get(session_id)
        return hold.send if hold and PROMPT_FRAME in hold.frames else None

    def request(
        self, session_id: str, text: str, starter: dict[str, Any], *, by_transcript: bool = False
    ) -> str:
        """The request id to send `text` under. A send the agent did not answer keeps its id,
        so the agent can tell a resend of the same text and answer it again, not send twice."""
        for request_id, q in self._requests.items():
            if q.session_id == session_id and q.state == ASKING and q.text == text:
                return request_id
        request_id = new_request_id()
        self._requests[request_id] = Request(
            session_id,
            text,
            starter,
            self.transcript_size(session_id),
            time.time(),
            by_transcript=by_transcript,
        )
        return request_id

    def answered(self, request_id: str, outcome: Any, queue: bool) -> dict[str, Any]:
        """`hage.sessions.prompt`'s result for the agent's answer (None: none in time)."""
        refused = {"sent": None, "woke": False, "requestId": None}
        q = self._requests.get(request_id)
        if outcome is None:
            return {**refused, "refused": REFUSED_NO_ANSWER}
        if q is None:
            return {**refused, "refused": REFUSED_NO_CHANNEL}
        if outcome == CHANNEL_SENT:
            self._open(request_id, q, q.size, q.at)
            sent = "started"
        elif outcome == CHANNEL_QUEUED and queue:
            q.state = QUEUED
            if q.started is not None:
                self._open(request_id, q, *q.started)
            sent = "queued"
        else:
            del self._requests[request_id]
            return {
                **refused,
                "refused": outcome
                if outcome in (REFUSED_BUSY, REFUSED_TYPING)
                else REFUSED_NO_CHANNEL,
            }
        return {"sent": sent, "refused": None, "woke": False, "requestId": request_id}

    # -- the agent's events -------------------------------------------------------------

    def event(self, event: str, payload: dict[str, Any], send: Any) -> None:
        ids = payload.get("requestIds") if event == QUEUE_DROP else [payload.get("requestId")]
        for request_id in ids if isinstance(ids, list) else ():
            q = self._requests.get(request_id) if isinstance(request_id, str) else None
            hold = self._holds.get(q.session_id) if q else None
            if q is None or hold is None or hold.send is not send:
                continue
            if event == TURN_START:
                self._started(request_id, q)
            elif event == TURN_END:
                self._ended(request_id, q)
            elif q.state != OPEN:
                del self._requests[request_id]

    def transcript_turn(
        self,
        session_id: str,
        event: str,
        has_record_since: Callable[[int | None], bool],
        *,
        turn: dict[str, Any] | None = None,
        match_prompt: bool = False,
    ) -> None:
        """A turn the transcript shows. It starts a queued request only when the transcript
        has the request's own record since the send, so a turn the human typed meanwhile is
        not taken for it. Queued messages that run together start together."""
        for request_id, q in list(self._requests.items()):
            if q.session_id != session_id or not q.by_transcript:
                continue
            if event == "turn.started" and (
                q.state == QUEUED or (match_prompt and q.state == ASKING)
            ):
                if match_prompt:
                    if turn is None or turn.get("start_offset", -1) < (q.size or 0):
                        continue
                    key = prompt_key(q.text.strip())
                    if turn.get("prompt_key") != key:
                        continue
                    start = (turn["start_offset"], turn.get("started_at") or time.time())
                    if q.state == ASKING:
                        q.started = start
                    else:
                        self._open(request_id, q, *start)
                    break
                if has_record_since(q.size):
                    self._started(request_id, q)
            elif event == "turn.ended" and match_prompt and q.state == ASKING and q.started:
                if turn is not None and turn.get("start_offset") == q.started[0]:
                    q.ended, q.end_seen = turn.get("end_offset"), True
            elif event == "turn.ended" and q.state == OPEN:
                if match_prompt and turn is not None:
                    del self._requests[request_id]
                    self.store.end_turn_origin(
                        session_id, request_id, turn.get("end_offset") or turn["start_offset"]
                    )
                else:
                    self._ended(request_id, q)

    def sessions(self) -> set[str]:
        """The sessions a request is open on."""
        return {q.session_id for q in self._requests.values()}

    def forget(self, request_id: str) -> None:
        """A queued prompt the agent let go before its turn."""
        q = self._requests.get(request_id)
        if q is not None and q.state != OPEN:
            del self._requests[request_id]

    def _started(self, request_id: str, q: Request) -> None:
        at = (self.transcript_size(q.session_id), time.time())
        if q.state == QUEUED:
            self._open(request_id, q, *at)
        elif q.state == ASKING:
            q.started = at

    def _ended(self, request_id: str, q: Request) -> None:
        if q.state == OPEN:
            del self._requests[request_id]
            self._end(request_id, q.session_id, q.start)
        else:
            q.ended, q.end_seen = self._end_of(q.session_id, None), True

    def _open(self, request_id: str, q: Request, size: int | None, at: float) -> None:
        q.state, q.at, q.start = OPEN, at, size
        if size is not None:
            self.store.add_turn_origin(q.session_id, size, at, request_id=request_id, **q.starter)
        if q.end_seen:
            del self._requests[request_id]
            ended = q.ended if q.ended is not None else self._end_of(q.session_id, size)
            if ended is not None:
                self.store.end_turn_origin(q.session_id, request_id, ended)

    def _end(self, request_id: str, session_id: str, start: int | None) -> None:
        end = self._end_of(session_id, start)
        if end is not None:
            self.store.end_turn_origin(session_id, request_id, end)

    def _end_of(self, session_id: str, start: int | None) -> int | None:
        if self.turn_end is None:
            return self.transcript_size(session_id)
        return self.turn_end(session_id, start)

    def with_turn(self) -> set[str]:
        """The sessions that have an open turn."""
        return {q.session_id for q in self._requests.values() if q.state == OPEN}

    def turn(self, session_id: str) -> dict[str, Any] | None:
        """The newest open turn: the end of the one before can come after the next starts."""
        found = max(
            (
                (q.at, request_id, q)
                for request_id, q in self._requests.items()
                if q.session_id == session_id and q.state == OPEN
            ),
            default=None,
        )
        if found is None:
            return None
        at, request_id, q = found
        source = history.source_of(q.starter["extension"])
        return {"source": source, **q.starter, "startedAt": at, "requestId": request_id}
