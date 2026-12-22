"""Row prose: the verbatim words on a fleet row, what the agent and the human said, never inferred.

- **title**: the agent's own name for its work, the latest it gave.
- **firstMessage**: what the human typed first, minus harness text.
- **quote** and **quoteAt**: the agent's last words, with the time it said them.

Pushed to the row as `ext.prose.*`. The cache lives in `hage.state` under the session id,
valid while the transcript's inode, size and mtime hold, so only a changed transcript is read
again. Core events for a session hage does not drive come only at the 60 s sweep, and the
page's halo needs `quoteAt` within a poll: hence the 2 s timer, which only stats the sessions
that can be writing: live, starting a turn, or changed within `WATCH`. Every 1,500 stats cost
up to 7.5 s under a busy GIL, so the sweep only lists the sessions, and the next ticks stat them
all, `SLICE` seconds of work each.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from typing import Any, NamedTuple

from pydantic import RootModel

from hage.extension_api import Hage, change_key

TICK = 2.0
WATCH = 120.0
SLICE = 0.5
# Measured: 256 KB finds a quote for 158 of 473 transcripts, a full 1 MB only 162.
TAIL_BUDGET = 256 * 1024
# The first user message sits within the first 54 records in the whole fleet.
HEAD_BUDGET = 64 * 1024
CLIP = 1000
FIELDS = ("title", "firstMessage", "quote", "quoteAt")

_HARNESS = re.compile(r"<(system-reminder|local-command-caveat)>.*?</\1>", re.DOTALL)
_COMMAND = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)


class Text(RootModel[str]):
    pass


class At(RootModel[float]):
    pass


def prose_of(head: list[dict[str, Any]], tail: list[dict[str, Any]]) -> dict[str, Any]:
    quote = quote_at = None
    for update in reversed(tail):
        if update.get("sessionUpdate") == "agent_message_chunk":
            text = _text(update).strip()
            if text:
                quote = _clip(text)
                quote_at = (update.get("_meta") or {}).get("timestamp")
                break
    return {
        "title": _last_title(tail) or _last_title(head),
        "firstMessage": _clip(_first_user_message(head)),
        "quote": quote,
        "quoteAt": quote_at,
    }


def _last_title(updates: list[dict[str, Any]]) -> str | None:
    for update in reversed(updates):
        if update.get("sessionUpdate") == "session_info_update" and update.get("title"):
            return update["title"]
    return None


def _first_user_message(updates: list[dict[str, Any]]) -> str | None:
    for update in updates:
        if update.get("sessionUpdate") != "user_message_chunk":
            continue
        if update.get("provenance") in ("injected", "follow-up"):
            continue
        text = _text(update)
        command = _COMMAND.search(text)
        if command:
            args = _ARGS.search(text)
            return " ".join(
                part for part in (command.group(1).strip(), args and args.group(1).strip()) if part
            )
        text = _HARNESS.sub("", text).strip()
        if text:
            return text
    return None


def _clip(text: str | None) -> str | None:
    return text if text is None or len(text) <= CLIP else text[:CLIP] + "…"


def _text(update: dict[str, Any]) -> str:
    content = update.get("content") or {}
    return content.get("text") or "" if isinstance(content, dict) else ""


def _plain(st: os.stat_result, wal: os.stat_result | None) -> list[float]:
    key = [st.st_ino, st.st_size, st.st_mtime_ns]
    return key if wal is None else [*key, wal.st_size, wal.st_mtime_ns]


def _seen(path: str | None, activity_at: float | None) -> list[float] | None:
    return change_key(path, activity_at, _plain) if path else None


class _Held(NamedTuple):
    transcript: str | None
    agent_title: str | None
    activity_at: float | None


def _held(form: dict[str, Any]) -> _Held:
    return _Held(form["transcript"], form.get("agentTitle"), form.get("lastActivityAt"))


class Prose:
    """The lock guards the dicts only; reads run outside it, so a long first pass does not
    hold up the other handlers. Two passes may read one transcript; a stale result is read
    again at the next tick, since its `seen` no longer matches. `_pass` lets one tick at a time
    work the sweep's backlog."""

    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self._lock = threading.Lock()
        self._sessions: dict[str, _Held] | None = None
        self._cache: dict[str, dict[str, Any]] | None = None
        self._failed: dict[str, list[float]] = {}
        self._pushed: dict[str, dict[str, Any]] = {}
        # id → monotonic time until which the timer stats it.
        self._watch: dict[str, float] = {}
        # ids the sweep listed and no tick has checked since.
        self._due: deque[str] = deque()
        self._pass = threading.Lock()

    # -- the triggers ------------------------------------------------------------

    def swept(self, event: Any = None) -> None:
        sessions = self.hage.sessions.list()
        listed = {s["id"] for s in sessions}
        with self._lock:
            self._sessions = {s["id"]: _held(s) for s in sessions}
            self._watch = {sid: t for sid, t in self._watch.items() if sid in listed}
            gone = [sid for sid in self._loaded() if sid not in listed]
            for sid in gone:
                self._drop(sid)
            self._due = deque(self._sessions)

    def found(self, event: Any) -> None:
        if self._sessions is None:
            self.swept()
            return
        s = self.hage.sessions.get(event.sessionId)
        if s:
            with self._lock:
                self._sessions[s["id"]] = _held(s)
                self._watched(s["id"])
            self._refresh([s["id"]])

    def turn_started(self, event: Any) -> None:
        with self._lock:
            if self._sessions is not None and event.sessionId in self._sessions:
                self._watched(event.sessionId)

    def turn_ended(self, event: Any) -> None:
        if self._sessions is not None and event.sessionId in self._sessions:
            self._refresh([event.sessionId])

    def forgotten(self, event: Any) -> None:
        with self._lock:
            if self._sessions is not None:
                self._sessions.pop(event.sessionId, None)
            self._drop(event.sessionId)

    def tick(self) -> None:
        if self._sessions is None:
            self.swept()
        live = [b["id"] for b in self.hage.sessions.brief(time.time()) if b["live"]]
        now = time.monotonic()
        with self._lock:
            for sid in live:
                if sid in self._sessions:
                    self._watched(sid)
            ids = [
                sid
                for sid, held in self._sessions.items()
                if held.transcript is None or self._watch.get(sid, 0.0) > now
            ]
        self._refresh(ids)
        self._work_due()

    # -- the work ------------------------------------------------------------------

    def _loaded(self) -> dict[str, dict[str, Any]]:
        if self._cache is None:
            self._cache = dict(self.hage.state.items())
        return self._cache

    def _work_due(self) -> None:
        with self._pass:
            end = time.monotonic() + SLICE
            while time.monotonic() < end:
                with self._lock:
                    if not self._due:
                        return
                    sid = self._due.popleft()
                self._refresh([sid])

    def _watched(self, sid: str) -> None:
        """Under the lock."""
        self._watch[sid] = time.monotonic() + WATCH

    def _drop(self, sid: str) -> None:
        """Under the lock."""
        self._watch.pop(sid, None)
        self._loaded().pop(sid, None)
        self._failed.pop(sid, None)
        self._pushed.pop(sid, None)
        self.hage.state.delete(sid)

    def _refresh(self, ids: list[str]) -> None:
        for sid in ids:
            try:
                self._refresh_one(sid)
            except Exception as exc:  # noqa: BLE001
                # One bad transcript must not take the fleet view down.
                self.hage.log.warning("prose for %s: %s: %s", sid, type(exc).__name__, exc)

    def _refresh_one(self, sid: str) -> None:
        with self._lock:
            if self._sessions is None or sid not in self._sessions:
                return
            path, agent_title, activity_at = self._sessions[sid]
        if path is None:
            # A pane session learns its transcript at the first prompt, with no event.
            form = self.hage.sessions.get(sid)
            if form is None:
                return
            path, agent_title, activity_at = _held(form)
        seen = _seen(path, activity_at)
        with self._lock:
            cached = self._loaded().get(sid)
            failed = self._failed.get(sid) == seen
        if seen is None or failed:
            prose: dict[str, Any] = {}
        elif cached and cached.get("seen") == seen:
            prose = cached
        else:
            form = self.hage.sessions.get(sid)
            if form is None:
                return
            path, agent_title, _ = _held(form)
            try:
                prose = {"seen": seen, **self._read(sid)}
            except Exception:
                with self._lock:
                    self._failed[sid] = seen
                raise
        with self._lock:
            if self._sessions is None or sid not in self._sessions:
                return
            self._sessions[sid] = _Held(path, agent_title, activity_at)
            if prose and prose is not cached:
                self._watched(sid)
                self._failed.pop(sid, None)
                self._loaded()[sid] = prose
                self.hage.state.put(sid, prose)
            self._push(
                sid,
                {**{k: prose.get(k) for k in FIELDS}, "title": prose.get("title") or agent_title},
            )

    def _read(self, sid: str) -> dict[str, Any]:
        """Two peeks, neither of which moves the shared cursor."""
        head = self.hage.transcripts.read(sid, None, HEAD_BUDGET)["updates"]
        tail = self.hage.transcripts.tail(sid, TAIL_BUDGET)["updates"]
        return prose_of(head, tail)

    def _push(self, sid: str, row: dict[str, Any]) -> None:
        """Under the lock, so that two passes cannot push an older value last."""
        if self._pushed.get(sid) == row:
            return
        self._pushed[sid] = row
        for key in FIELDS:
            self.hage.session.set(sid, key, row[key])


def register(hage: Hage) -> None:
    prose = Prose(hage)
    for key, model in (("title", Text), ("firstMessage", Text), ("quote", Text), ("quoteAt", At)):
        hage.session.field(key, model)
    hage.on("session.found", prose.found)
    hage.on("turn.started", prose.turn_started)
    hage.on("turn.ended", prose.turn_ended)
    hage.on("sweep.done", prose.swept)
    hage.on("session.forgotten", prose.forgotten)
    hage.every(TICK, prose.tick)
