"""A session's running background jobs as the row field `ext.background-jobs.running` (#585),
apart from its turn: a job runs on after the turn that started it ended.

The jobs come from `hage.sessions.backgroundJobs`, the same reader as `session.backgroundJobs`,
read again each tick for a session that is alive, that had a running job, or whose last
activity moved (once after a start for a session active in the last day: row fields are memory
only, and an omp process can outlive its session).
"""

import time
from typing import Any

from pydantic import BaseModel

from hage.extension_api import Hage, SessionForgotten

TICK = 5.0
RECENT = 24 * 3600.0
FIELD = "running"


class Job(BaseModel):
    id: str
    label: str
    startedAt: float | None
    subagentLabel: str | None


class Running(BaseModel):
    """`jobs` newest first; `newest` is the label of the first."""

    count: int
    newest: str
    jobs: list[Job]


def running_of(jobs: list[dict[str, Any]]) -> dict[str, Any] | None:
    running = [j for j in jobs if j.get("state") == "running"]
    if not running:
        return None
    running.sort(key=lambda j: j.get("startedAt") or 0, reverse=True)
    shown = [
        Job(
            id=str(j["id"]),
            label=j.get("label") or str(j["id"]),
            startedAt=j.get("startedAt"),
            subagentLabel=j.get("subagentLabel"),
        )
        for j in running
    ]
    return Running(count=len(shown), newest=shown[0].label, jobs=shown).model_dump()


class RunningJobsField:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self._pushed: dict[str, dict[str, Any]] = {}
        self._activity: dict[str, float | None] = {}

    def tick(self) -> None:
        now = time.time()
        listed = self.hage.sessions.brief(now - RECENT, list(self._pushed))
        sessions = {f["id"]: f for f in listed if not f.get("archived")}
        for sid in [s for s in self._pushed if s not in sessions]:
            self._push(sid, None)
        for sid, f in sessions.items():
            if self._due(f, now):
                self._activity[sid] = f.get("lastActivityAt")
                found = self.hage.sessions.backgroundJobs(sid)
                self._push(sid, running_of(found["backgroundJobs"]))
        self._activity = {s: a for s, a in self._activity.items() if s in sessions}

    def _due(self, f: dict[str, Any], now: float) -> bool:
        if f.get("liveness") == "alive" or f["id"] in self._pushed:
            return True
        last = f.get("lastActivityAt")
        moved = f["id"] not in self._activity or self._activity[f["id"]] != last
        return moved and last is not None and now - last < RECENT

    def forgotten(self, event: SessionForgotten) -> None:
        self._pushed.pop(event.sessionId, None)
        self._activity.pop(event.sessionId, None)

    def _push(self, sid: str, running: dict[str, Any] | None) -> None:
        if self._pushed.get(sid) == running:
            return
        if running is None:
            self._pushed.pop(sid, None)
        else:
            self._pushed[sid] = running
        self.hage.session.set(sid, FIELD, running)


def register(hage: Hage) -> None:
    rows = RunningJobsField(hage)
    hage.session.field(FIELD, Running)
    hage.on("session.forgotten", rows.forgotten)
    hage.every(TICK, rows.tick)
