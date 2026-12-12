"""The Rail's Running tier: each driven session with a turn running now (#523).

`running` is told at each turn start and end. The turn can show in `sessions.turns` after its
event, so each second the set is read again, and a change is told.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from pydantic import BaseModel

TICK_SECONDS = 1.0


class Nothing(BaseModel):
    pass


class RunningRow(BaseModel):
    sessionId: str
    agent: str
    startedAt: float


class RunningRows(BaseModel):
    items: list[RunningRow]


class TurnTold(BaseModel):
    sessionId: str


class Running:
    def __init__(self, hage: Any) -> None:
        self.hage = hage
        # The first time a turn with no start time (one the agent started) was seen.
        self.seen: dict[str, float] = {}
        self.lock = threading.Lock()
        # The sessions in the list as it was last read.
        self.known: set[str] = set()

    def read(self) -> tuple[list[dict[str, Any]], set[str]]:
        """The rows, the longest-running first, and the sessions that came or left since the
        last read."""
        now = time.time()
        out = []
        for found in self.hage.sessions.turns():
            at = found["turn"].get("startedAt")
            if at is None:
                with self.lock:
                    at = self.seen.setdefault(found["id"], now)
            out.append({"sessionId": found["id"], "agent": found["agent"], "startedAt": at})
        ids = {r["sessionId"] for r in out}
        with self.lock:
            self.seen = {k: v for k, v in self.seen.items() if k in ids}
            changed = ids ^ self.known
            self.known = ids
        return sorted(out, key=lambda r: r["startedAt"]), changed

    def list(self, p: Any, call: Any) -> dict[str, Any]:
        return {"items": self.read()[0]}

    def told(self, p: Any) -> None:
        self.read()
        self.hage.emit("running", {"sessionId": p.sessionId})

    def tick(self) -> None:
        for sid in sorted(self.read()[1]):
            self.hage.emit("running", {"sessionId": sid})


def register_running(hage: Any) -> Running:
    r = Running(hage)
    hage.event("running", TurnTold)
    hage.on("turn.started", r.told)
    hage.on("turn.ended", r.told)
    hage.every(TICK_SECONDS, r.tick)
    hage.rpc("running", r.list, params=Nothing, result=RunningRows, web=True)
    return r
