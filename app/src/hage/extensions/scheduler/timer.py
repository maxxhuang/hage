"""The schedule timer (#712): when each schedule fires, and what becomes of each fire time.

A fire time at most a minute late is on time. Older ones are missed: all are recorded, and the
newest gets one catch-up run inside the grace window. A firing that a cap or a busy target
holds waits in its grace window, in fire-time order. The runner (#713) does the action and
reports its end with `Timer.ended`.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Iterator
from itertools import count, takewhile
from typing import Any, Protocol

from pydantic import TypeAdapter

from hage.agent_api import cron_fire_times, parse_cron

from .model import RunFailure, When, default_grace
from .store import Store

TICK = 1.0
# The most the timer sleeps between two looks at all schedules (#649).
RESCAN = 30.0
ON_TIME = 60.0
AUTO_PAUSE_AFTER = 5

_when = TypeAdapter(When)


class RunRefused(Exception):
    """A run now that the rules do not allow; the text says why."""


log = logging.getLogger("hage.ext.scheduler")


class Runner(Protocol):
    def gone(self, schedule: dict[str, Any]) -> str | None:
        """Why the schedule's owner or target is gone, else None."""
        ...

    def held(self, schedule: dict[str, Any]) -> str | None:
        """ "cap" or "target busy" while a firing must wait, else None."""
        ...

    def start(self, schedule: dict[str, Any], run: dict[str, Any]) -> None:
        """Start the run. Its end comes back through `Timer.ended`; a raise fails it."""
        ...

    def retired(self, schedule: dict[str, Any]) -> None:
        """The schedule is done or deleted: its kept session is retired after its run."""
        ...

    def settle(self) -> None:
        """Apply the ends of the schedule sessions still queued (ADR 0015)."""
        ...


def fire_times(schedule: dict[str, Any], after: float) -> Iterator[float]:
    """The schedule's fire times after `after`, in order, up to its end date."""
    w = schedule["when"]
    if w["kind"] == "once":
        times: Iterator[float] = iter([w["at"]] if w["at"] > after else [])
    elif w["kind"] == "interval":
        anchor, every = schedule["anchor"], w["every"]
        first = max(1, math.floor((after - anchor) / every) + 1)
        times = (t for t in (anchor + n * every for n in count(first)) if t > after)
    else:
        times = cron_fire_times(parse_cron(w["cron"]), w["zone"], after)
    ends = w.get("ends")
    return times if ends is None else takewhile(lambda t: t <= ends, times)


def counted_from(schedule: dict[str, Any]) -> float:
    """Fire times count after this: the last one fired or recorded, and the last resume."""
    last = schedule["lastFireTime"]
    if schedule["when"]["kind"] == "once":
        return -math.inf if last is None else last
    return schedule["anchor"] if last is None else max(last, schedule["anchor"])


def grace(schedule: dict[str, Any], fire_time: float) -> float | None:
    """How late the fire time may still run; None is no limit. A cron's period is the time
    to its next fire time."""
    w, g = schedule["when"], schedule["missed"]["grace"]
    period = None
    if w["kind"] == "cron":
        after = next(cron_fire_times(parse_cron(w["cron"]), w["zone"], fire_time), None)
        period = None if after is None else after - fire_time
    if g is None:
        return default_grace(_when.validate_python(w), period)
    return g if period is None else min(g, period)


class Timer:
    def __init__(
        self,
        store: Store,
        runner: Runner,
        *,
        clock: Callable[[], float] = time.time,
        auto_pause_after: Callable[[], int] = lambda: AUTO_PAUSE_AFTER,
        changed: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._runner = runner
        self._clock = clock
        self._auto_pause_after = auto_pause_after
        # A hint to the page that a run ended or a schedule was paused.
        self._changed = changed
        # The runner calls `ended` from its own threads, maybe inside `start`.
        self._lock = threading.RLock()
        self._scanned = -math.inf
        self._wake = -math.inf
        # (fire time, run id) of the waiting runs.
        self._waiting: list[tuple[float, str]] = []
        # The runs this timer made: the first tick does not end them as interrupted.
        self._made: set[str] = set()
        self._started = False

    def _record(self, *args: Any, **fields: Any) -> dict[str, Any]:
        run = self._store.record(*args, **fields)
        self._made.add(run["id"])
        return run

    def poke(self) -> None:
        """A schedule changed: look at all of them at the next tick."""
        self._wake = -math.inf

    def tick(self) -> None:
        if not self._started:
            self._restarted()
        with self._lock:
            now = self._clock()
            self._serve_waiting(now)
            if self._scanned <= now < self._wake and now - self._scanned < RESCAN:
                return
            self._scanned = now
            nexts = [self._scan_safely(s, now) for s in self._store.list(done=False)]
            self._wake = min(nexts, default=math.inf)

    def _restarted(self) -> None:
        """The first tick since hage started: the runs still running or waiting ended when hage
        stopped, and the schedule sessions whose run had ended are settled now."""
        with self._lock:
            if self._started:
                return
            self._store.migrate()
            self._store.interrupt_running(keep=self._made)
            self._started = True
        self._runner.settle()

    def ended(self, run_id: str, state: str, **fields: Any) -> dict[str, Any]:
        """The runner's report. A success resets the failed count; failed runs in a row
        pause the schedule. A run now counts toward neither (#651)."""
        with self._lock:
            run = self._store.update_run(run_id, state=state, **fields)
            self._changed()
            s = self._store.get(run["scheduleId"])
            if s is None or state not in ("failed", "succeeded") or run["trigger"] == "runNow":
                return run
            n = s["failedInRow"] + 1 if state == "failed" else 0
            s = self._store.bookkeep(s["id"], failedInRow=n)
            if n >= self._auto_pause_after() and s["paused"] is None:
                self._store.pause(s["id"], f"failed {n} times", by={"kind": "hage"})
            return run

    def run_now(self, schedule_id: str) -> dict[str, Any]:
        """A run started by hand (#651). Refused while a run of it is in progress, with the
        switch off, or when its owner or target is gone or a cap holds it. A busy target holds
        it in the grace window, as a clock firing. Paused and done schedules may run."""
        with self._lock:
            s = self._store.get(schedule_id)
            if s is None:
                raise RunRefused("no such schedule")
            if not self._store.schedules_on():
                raise RunRefused("the Schedules switch is off")
            if any(r["state"] in ("running", "waiting") for r in self._store.runs(schedule_id)):
                raise RunRefused("a run of it is in progress")
            if why := self._runner.gone(s):
                raise RunRefused(why)
            held = self._runner.held(s)
            if held == "cap":
                raise RunRefused("the most scheduled runs are running")
            if held:
                run = self._record(schedule_id, "runNow", "waiting", reason=held)
                self._waiting.append((self._clock(), run["id"]))
                return run
            run = self._record(schedule_id, "runNow", "running", startedAt=self._clock())
            self._start(s, run)
            return self._store.run(run["id"])

    def _scan_safely(self, s: dict[str, Any], now: float) -> float:
        """One broken schedule never stops the others; it is tried again at the next scan."""
        try:
            return self._scan(s, now)
        except Exception:
            log.exception("schedule %s: the timer could not fire it", s["id"])
            return now + RESCAN

    def _scan(self, s: dict[str, Any], now: float) -> float:
        """Fire what is due; the schedule's next fire time."""
        if s["paused"] is None and (why := self._runner.gone(s)):
            if why == "target gone":
                self._record(
                    s["id"],
                    "clock",
                    "failed",
                    error="the target session is gone",
                    problem="target-gone",
                )
            s = self._store.pause(s["id"], why, by={"kind": "hage"})
            self._changed()
        due = list(takewhile(lambda t: t <= now, fire_times(s, counted_from(s))))
        if due:
            self._fire(s, due, now)
            s = self._store.get(s["id"])
        if s is None or s["done"] is not None:
            return math.inf
        nxt = next(fire_times(s, counted_from(s)), None)
        if nxt is None:
            self._done(s["id"], "ended")
            return math.inf
        return nxt

    def _fire(self, s: dict[str, Any], due: list[float], now: float) -> None:
        sid, newest = s["id"], due[-1]
        s = self._store.bookkeep(sid, lastFireTime=newest)
        off = self._off(s)
        if off:
            self._record(
                sid,
                "clock",
                "skipped",
                reason=off,
                fireTime=due[0],
                lastFireTime=newest,
                count=len(due),
            )
            return self._once_done(s, "skipped")
        late = now - newest > ON_TIME
        missed = due if late else due[:-1]
        if missed:
            self._record(
                sid,
                "clock",
                "missed",
                fireTime=missed[0],
                lastFireTime=missed[-1],
                count=len(missed),
            )
        if not late:
            return self._firing(s, newest, "clock")
        g = grace(s, newest)
        if s["missed"]["policy"] == "skip" or (g is not None and now - newest > g):
            return self._once_done(s, "missed")
        return self._firing(s, newest, "catchUp")

    def _firing(self, s: dict[str, Any], fire_time: float, trigger: str) -> None:
        sid = s["id"]
        if any(r["state"] in ("running", "waiting") for r in self._store.runs(sid)):
            self._record(sid, trigger, "skipped", reason="still running", fireTime=fire_time)
            return self._once_done(s, "skipped")
        held = self._runner.held(s)
        if held:
            run = self._record(sid, trigger, "waiting", reason=held, fireTime=fire_time)
            self._waiting.append((fire_time, run["id"]))
            return self._once_done(s, "fired")
        run = self._record(sid, trigger, "running", fireTime=fire_time, startedAt=self._clock())
        self._start(s, run)

    def _start(self, s: dict[str, Any], run: dict[str, Any]) -> None:
        s = self._store.bookkeep(s["id"], runCount=s["runCount"] + 1)
        try:
            self._runner.start(s, run)
        except Exception as e:  # noqa: BLE001 - the run fails, the timer goes on
            code = {"problem": e.problem} if isinstance(e, RunFailure) else {}
            self.ended(run["id"], "failed", error=str(e) or type(e).__name__, **code)
        most = s["when"].get("maxRuns")
        if most is not None and s["runCount"] >= most:
            self._done(s["id"], "max runs")
        self._once_done(s, "fired")

    def _serve_waiting(self, now: float) -> None:
        """Each waiting run in fire-time order: start it when nothing holds it, skip it when
        its grace window is over."""
        keep = []
        for fire_time, rid in sorted(self._waiting):
            run = self._store.run(rid)
            s = run and self._store.get(run["scheduleId"])
            if not s or run["state"] != "waiting":
                continue
            off = self._off(s)
            held = off or self._runner.held(s)
            if held is None:
                run = self._store.update_run(rid, state="running", reason=None, startedAt=now)
                self._start(s, run)
                continue
            g = grace(s, fire_time)
            if off or (g is not None and now - fire_time > g):
                self._store.update_run(rid, state="skipped", reason=held)
                continue
            if held != run["reason"]:
                self._store.update_run(rid, reason=held)
            keep.append((fire_time, rid))
        self._waiting = keep

    def _off(self, s: dict[str, Any]) -> str | None:
        if s["paused"] is not None:
            return "paused"
        return None if self._store.schedules_on() else "schedules off"

    def _once_done(self, s: dict[str, Any], reason: str) -> None:
        if s["when"]["kind"] == "once":
            self._done(s["id"], reason)

    def _done(self, schedule_id: str, reason: str) -> None:
        s = self._store.get(schedule_id)
        if s is not None and s["done"] is None:
            self._store.finish(schedule_id, reason)
            self._runner.retired(self._store.get(schedule_id))
