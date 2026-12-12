"""Schedules, their runs and the Schedules switch, as rows in `hage.state`.

Keys: `s/<schedule id>` a schedule, `r/<schedule id>/<seq>` a run (in order), `n/<schedule id>`
the last run seq, `switch` the global Schedules on/off, `p/<session id>` a schedule session whose
end is still to apply (the run that started it may still be open).
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Collection
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from hage.agent_api import span

from .model import ENDED, MERGED, Run, Schedule, as_prompt, target_of

KEEP_RUNS = 200
# A schedule session hage cannot end is tried again after a wait that doubles, up to the maximum.
SETTLE_FIRST_WAIT = 5.0
SETTLE_MAX_WAIT = 300.0
EDITABLE = frozenset({"name", "when", "action", "owner", "missed", "timeout"})
# The timer's own fields: it writes them as it fires.
BOOKKEEPING = frozenset({"lastFireTime", "runCount", "failedInRow", "sessionRuns"})


class State(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...
    def put(self, key: str, value: Any) -> None: ...
    def delete(self, key: str) -> None: ...
    def items(self, prefix: str = "") -> list[tuple[str, Any]]: ...


class NotFound(KeyError):
    pass


class NameTaken(ValueError):
    pass


def _run_key(schedule_id: str, seq: int) -> str:
    return f"r/{schedule_id}/{seq:08d}"


def _remove(path: str) -> None:
    Path(path).unlink(missing_ok=True)


def default_name(fields: dict[str, Any], label: str | None = None) -> str:
    """A name made from the action and when: "prompt ‹session› every 1h"."""
    a, w = fields["action"], fields["when"]
    what = {
        "prompt": lambda: _prompt_name(a, label),
        "message": lambda: f"message {label or a['to']}",
        "command": lambda: f"command {a['command'].split()[0]}",
    }[a["kind"]]()
    if w["kind"] == "once":
        at = datetime.fromtimestamp(w["at"], ZoneInfo(w["zone"]))
        return f"{what} at {at:%Y-%m-%d %H:%M}"
    if w["kind"] == "interval":
        return f"{what} every {span(w['every'])}"
    return f"{what} cron {' '.join(w['cron'].split())}"


def _prompt_name(a: dict[str, Any], label: str | None) -> str:
    if target_of(a) == "existing":
        return f"prompt {label or a['sessionId'][:8]}"
    return f"{'kept' if a['target'] == 'kept' else 'spawn'} {a['agent']}"


class Store:
    def __init__(
        self,
        state: State,
        clock: Callable[[], float] = time.time,
        remove_output: Callable[[str], None] = _remove,
    ) -> None:
        self._state = state
        self._clock = clock
        self._remove_output = remove_output
        self._lock = threading.RLock()

    # -- schedules -----------------------------------------------------------------

    def get(self, schedule_id: str) -> dict[str, Any] | None:
        return self._state.get(f"s/{schedule_id}")

    def _must(self, schedule_id: str) -> dict[str, Any]:
        s = self.get(schedule_id)
        if s is None:
            raise NotFound(schedule_id)
        return s

    def list(self, done: bool | None = None) -> list[dict[str, Any]]:
        """All schedules, oldest first; `done` True or False keeps only those."""
        out = [v for _, v in self._state.items("s/")]
        if done is not None:
            out = [s for s in out if (s["done"] is not None) == done]
        return sorted(out, key=lambda s: (s["createdAt"], s["id"]))

    def find(self, name: str) -> dict[str, Any] | None:
        key = " ".join(name.split()).casefold()
        return next((s for s in self.list() if s["name"].casefold() == key), None)

    def migrate(self) -> int:
        """Stored spawns become prompts to a new session for each run (ADR 0015), and a schedule
        without a session count starts it from its run count. Returns how many schedules changed;
        a second call changes none."""
        changed = 0
        with self._lock:
            for _, s in self._state.items("s/"):
                spawn = s["action"]["kind"] == "spawn"
                if not spawn and "sessionRuns" in s:
                    continue
                if spawn:
                    s = {**s, "action": as_prompt(s["action"])}
                runs = self._state.get(f"n/{s['id']}", 0)
                self._save({**s, "sessionRuns": s.get("sessionRuns", runs)})
                changed += 1
        return changed

    # -- the ends of schedule sessions ----------------------------------------------

    def queue_settle(
        self,
        session_id: str,
        end: str,
        run_id: str | None = None,
        schedule_id: str | None = None,
    ) -> None:
        """A schedule session to stop and end (`end`) once `run_id` has ended, if one is given."""
        with self._lock:
            self._state.put(
                f"p/{session_id}",
                {
                    "sessionId": session_id,
                    "end": end,
                    "runId": run_id,
                    "scheduleId": schedule_id,
                    "tries": 0,
                    "why": None,
                    "retryAt": None,
                    "wait": SETTLE_FIRST_WAIT,
                },
            )

    def settle_refused(self, session_id: str, why: str) -> None:
        """One more try to end a schedule session failed, for `why`: the next try waits."""
        with self._lock:
            row = self._state.get(f"p/{session_id}")
            if row is not None:
                self._state.put(
                    f"p/{session_id}",
                    {
                        **row,
                        "tries": row["tries"] + 1,
                        "why": why,
                        "retryAt": self._clock() + row["wait"],
                        "wait": min(row["wait"] * 2, SETTLE_MAX_WAIT),
                    },
                )

    def settle_of(self, session_id: str) -> dict[str, Any] | None:
        return self._state.get(f"p/{session_id}")

    def settles(self) -> list[dict[str, Any]]:
        return [v for _, v in self._state.items("p/")]

    def settled(self, session_id: str) -> None:
        self._state.delete(f"p/{session_id}")

    def attach_session(self, schedule_id: str, session_id: str) -> dict[str, Any]:
        """A kept session's id, once its first run has started it."""
        with self._lock:
            s = self._must(schedule_id)
            return self._save({**s, "action": {**s["action"], "sessionId": session_id}})

    def _unique(self, name: str, own: str | None) -> None:
        other = self.find(name)
        if other is not None and other["id"] != own:
            raise NameTaken(f"a schedule is named {other['name']!r} already")

    def _save(self, fields: dict[str, Any]) -> dict[str, Any]:
        s = Schedule.model_validate(fields).model_dump(mode="json")
        self._state.put(f"s/{s['id']}", s)
        return s

    def add(
        self,
        fields: dict[str, Any],
        made_by: dict[str, Any] | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        """A new schedule. With no name it gets one from the action, made unique; a name
        given is refused when another schedule has it. `label` names the target in it."""
        with self._lock:
            now = self._clock()
            sid = self._new_id()
            given = fields.get("name")
            base = {k: v for k, v in fields.items() if k in EDITABLE}
            row = {
                **base,
                "id": sid,
                "name": given or "unnamed",
                "createdAt": now,
                "updatedAt": now,
                "anchor": now,
                **({"madeBy": made_by} if made_by else {}),
            }
            # The model checks the fields before a name is made from them.
            Schedule.model_validate(row)
            if given:
                self._unique(given, None)
            else:
                row["name"] = self._free(default_name(row, label))
            return self._save(row)

    def _new_id(self) -> str:
        while True:
            sid = f"s-{secrets.token_hex(3)}"
            if self.get(sid) is None:
                return sid

    def _free(self, name: str) -> str:
        n, out = 1, name
        while self.find(out) is not None:
            n += 1
            out = f"{name} {n}"
        return out

    def update(self, schedule_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Change what the schedule does or when; it applies from the next fire time."""
        bad = sorted(set(changes) - EDITABLE)
        if bad:
            raise ValueError(f"not editable: {', '.join(bad)}")
        with self._lock:
            s = self._must(schedule_id)
            if "name" in changes:
                self._unique(changes["name"], schedule_id)
            return self._save({**s, **changes, "updatedAt": self._clock()})

    def rename(self, schedule_id: str, name: str) -> dict[str, Any]:
        return self.update(schedule_id, {"name": name})

    def bookkeep(self, schedule_id: str, **fields: Any) -> dict[str, Any]:
        """The timer's fields: last fire time, runs toward max runs, failed runs in a row."""
        bad = sorted(set(fields) - BOOKKEEPING)
        if bad:
            raise ValueError(f"not bookkeeping: {', '.join(bad)}")
        with self._lock:
            return self._save({**self._must(schedule_id), **fields})

    def pause(
        self, schedule_id: str, reason: str, by: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`by` is `{kind, id}`: a human (the default), hage, or an agent session and its id."""
        with self._lock:
            s = self._must(schedule_id)
            pause = {"by": by or {"kind": "human"}, "reason": reason, "at": self._clock()}
            return self._save({**s, "paused": pause})

    def resume(self, schedule_id: str) -> dict[str, Any]:
        """Fire times count again from now: the interval grid restarts, and the fire times
        missed in the pause stay skipped."""
        with self._lock:
            s = self._must(schedule_id)
            if s["done"] is not None:
                raise ValueError(f"schedule {s['name']!r} is done")
            now = self._clock()
            return self._save({**s, "paused": None, "anchor": now, "failedInRow": 0})

    def finish(self, schedule_id: str, reason: str) -> dict[str, Any]:
        """Done: a once schedule fired or was missed, a recurring one reached its end."""
        with self._lock:
            s = self._must(schedule_id)
            return self._save({**s, "done": {"at": self._clock(), "reason": reason}})

    def delete(self, schedule_id: str) -> None:
        """The schedule, its runs and their output files."""
        with self._lock:
            self._must(schedule_id)
            for key, run in self._state.items(f"r/{schedule_id}/"):
                self._drop(key, run)
            self._state.delete(f"n/{schedule_id}")
            self._state.delete(f"s/{schedule_id}")

    # -- the Schedules switch --------------------------------------------------------

    def schedules_on(self) -> bool:
        return self._state.get("switch", {"on": True})["on"]

    def switch(self, on: bool) -> dict[str, Any]:
        value = {"on": bool(on), "at": self._clock()}
        self._state.put("switch", value)
        return value

    # -- runs ------------------------------------------------------------------------

    def record(self, schedule_id: str, trigger: str, state: str, **fields: Any) -> dict[str, Any]:
        """A new run, with the schedule's name and a snapshot of its action now. A skipped
        or missed run that follows one with the same state and reason merges into it."""
        with self._lock:
            s = self._must(schedule_id)
            last = self._last(schedule_id)
            if state in MERGED and last is not None:
                key, prev = last
                if (prev["state"], prev["reason"]) == (state, fields.get("reason")):
                    fire = fields.get("fireTime")
                    merged = {
                        **prev,
                        "count": prev["count"] + fields.get("count", 1),
                        "lastFireTime": fields.get("lastFireTime") or fire or prev["lastFireTime"],
                        "endedAt": fields.get("endedAt", self._clock()),
                    }
                    run = Run.model_validate(merged).model_dump(mode="json")
                    self._state.put(key, run)
                    return run
            seq = self._state.get(f"n/{schedule_id}", 0) + 1
            self._state.put(f"n/{schedule_id}", seq)
            row = {
                "id": f"r-{schedule_id.removeprefix('s-')}-{seq}",
                "scheduleId": schedule_id,
                "name": s["name"],
                "action": s["action"],
                "trigger": trigger,
                "state": state,
                **fields,
            }
            if state in MERGED:
                row.setdefault("firstFireTime", row.get("fireTime"))
                row.setdefault("lastFireTime", row.get("fireTime"))
            if state in ENDED:
                row.setdefault("endedAt", self._clock())
            run = Run.model_validate(row).model_dump(mode="json")
            self._state.put(_run_key(schedule_id, seq), run)
            self._prune(schedule_id)
            return run

    def update_run(self, run_id: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            key = self._key_of(run_id)
            run = self._state.get(key)
            if run is None:
                raise NotFound(run_id)
            if fields.get("state") in ENDED and run["endedAt"] is None:
                fields.setdefault("endedAt", self._clock())
            out = Run.model_validate({**run, **fields}).model_dump(mode="json")
            self._state.put(key, out)
            return out

    def run(self, run_id: str) -> dict[str, Any] | None:
        try:
            return self._state.get(self._key_of(run_id))
        except ValueError:
            return None

    def runs(self, schedule_id: str) -> list[dict[str, Any]]:
        """The schedule's runs, oldest first."""
        return [v for _, v in self._state.items(f"r/{schedule_id}/")]

    def recent(self, schedule_id: str, count: int) -> list[dict[str, Any]]:
        """The schedule's last `count` runs, oldest first, read by sequence: no other run is read."""
        last = self._state.get(f"n/{schedule_id}", 0)
        runs = [
            self._state.get(_run_key(schedule_id, seq))
            for seq in range(max(1, last - count + 1), last + 1)
        ]
        return [run for run in runs if run is not None]

    def running(self) -> list[dict[str, Any]]:
        """The runs in progress, of every schedule: they count toward the run cap."""
        return [v for _, v in self._state.items("r/") if v["state"] == "running"]

    def interrupt_running(self, keep: Collection[str] = ()) -> list[dict[str, Any]]:
        """At daemon start: each run still running or waiting ended when hage stopped, but not
        the `keep` ones. None runs again."""
        with self._lock:
            out = []
            for key, run in self._state.items("r/"):
                if run["state"] in ("running", "waiting") and run["id"] not in keep:
                    done = {**run, "state": "interrupted", "waitingOnYou": False}
                    done["endedAt"] = done["endedAt"] or self._clock()
                    self._state.put(key, done)
                    out.append(done)
            return out

    def _key_of(self, run_id: str) -> str:
        short, _, seq = run_id.removeprefix("r-").rpartition("-")
        if not (short and seq.isdigit()):
            raise ValueError(f"not a run id: {run_id!r}")
        return _run_key(f"s-{short}", int(seq))

    def _last(self, schedule_id: str) -> tuple[str, dict[str, Any]] | None:
        seq = self._state.get(f"n/{schedule_id}", 0)
        if not seq:
            return None
        key = _run_key(schedule_id, seq)
        run = self._state.get(key)
        return (key, run) if run is not None else None

    def _prune(self, schedule_id: str) -> None:
        rows = self._state.items(f"r/{schedule_id}/")
        for key, run in rows[: max(0, len(rows) - KEEP_RUNS)]:
            self._drop(key, run)

    def _drop(self, key: str, run: dict[str, Any]) -> None:
        if run.get("outputPath"):
            self._remove_output(run["outputPath"])
        self._state.delete(key)
