"""`hage doctor` for the scheduler (#715): a daemon that nothing keeps up, and a fire time that
has passed while the daemon runs. Both read the schedules in `hage.state` and the running daemon's
status (`hage.daemon_status`). Neither writes."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from hage.extension_api import Found, Hage

from .store import Store
from .timer import ON_TIME, counted_from, fire_times

NO_ACTIVE = "no schedule is active"
NOT_RUNNING = "the daemon is not running, so nothing fires"


def _active(hage: Hage) -> list[dict[str, Any]]:
    store = Store(hage.state.peek())
    if not store.schedules_on():
        return []
    return [s for s in store.list(done=False) if s["paused"] is None]


def _kept_up(hage: Hage) -> Found:
    looked_for = "the daemon, and the LaunchAgent or systemd unit that keeps it up"
    if not _active(hage):
        return Found("not applicable", looked_for, reason=NO_ACTIVE)
    status = hage.daemon_status()
    if status is None:
        return Found("missing", looked_for, "not running", reason=NOT_RUNNING)
    supervisor = status.get("supervisor")
    if supervisor is None:
        return Found(
            "missing",
            looked_for,
            "started by hand",
            reason="no LaunchAgent or systemd unit keeps the daemon up, so nothing fires while it is down",
        )
    return Found(
        "ok",
        looked_for,
        f"{supervisor['kind']} {supervisor.get('label') or supervisor.get('unit')}",
    )


def kept_up_status(hage: Hage) -> dict[str, Any]:
    """The daemon-kept-up rule for the schedules page: `ok`, and the words of the check."""
    f = _kept_up(hage)
    if f.state == "not applicable":
        return {"ok": True, "text": f.reason}
    if f.state == "missing":
        return {"ok": False, "text": f"{f.found}\n{f.reason}"}
    return {"ok": True, "text": f.found}


def _on_time(hage: Hage) -> Found:
    looked_for = "the next fire time of each active schedule"
    active = _active(hage)
    if not active:
        return Found("not applicable", looked_for, reason=NO_ACTIVE)
    if hage.daemon_status() is None:
        return Found(
            "not applicable", looked_for, reason="the daemon is not running; see daemon-kept-up"
        )
    now = time.time()
    due = [(s, at) for s in active if (at := _next(s)) is not None and now - at > ON_TIME]
    if not due:
        return Found("ok", looked_for, f"{len(active)} active")
    s, at = min(due, key=lambda pair: pair[1])
    when = datetime.fromtimestamp(at, ZoneInfo(s["when"]["zone"]))
    return Found(
        "broken",
        looked_for,
        f"{len(due)} late",
        reason=f"{s['name']} was due at {when:%Y-%m-%d %H:%M} and has not run",
    )


def _next(schedule: dict[str, Any]) -> float | None:
    return next(fire_times(schedule, counted_from(schedule)), None)


def declare(hage: Hage) -> None:
    hage.doctor.check(
        "daemon-kept-up",
        lambda: _kept_up(hage),
        kind="server",
        fix="on macOS, `hage daemon install` writes a LaunchAgent that keeps the daemon up; on"
        " Linux, a systemd user unit that runs `hage daemon`",
        commands=("hage daemon install",),
        feature=hage.doctor.Feature(
            "Schedules fire while no hage command runs",
            "nothing fires while the daemon is down: a fire time that passes is missed, and only a"
            " catch-up run inside its grace window runs once the daemon starts",
        ),
    )
    hage.doctor.check(
        "fire-times",
        lambda: _on_time(hage),
        fix="restart the daemon: stop it and run `hage daemon`, or restart its LaunchAgent",
        feature=hage.doctor.Feature(
            "Schedules fire on time",
            "a fire time more than a minute old has not run, so its schedule runs late or is missed",
        ),
    )
