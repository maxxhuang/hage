"""An agent's own schedules as a view shows them (#716).

A reader gives the facts of each schedule: its source, cron, the agent's next fire, its fires and
its end. The state and the next fire are computed here at each read, from the session's liveness
and the clock, so nothing is stored. A session cron and a durable cron come back on resume (or in
the next claude in the folder); a wakeup and an agy timer or cron do not, so one made before the
agent's current process started is ended. A recurring session cron expires after seven days; a
reader that knows its own expiry (an opencode automation) gives `expiresAt`, and it is used as is.
An opencode automation lives in the store, so it comes back like a durable cron.
"""

from __future__ import annotations

import math
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from hage.schedule_time import WEEK, cron_fire_times, local_zone, parse_cron

COMES_BACK = ("session-cron", "durable-cron", "opencode-automation")
RESUME_NOTE = {
    "session-cron": "Comes back when the session resumes.",
    "durable-cron": "Fires in the next claude that runs in its folder.",
    "opencode-automation": "Fires in any opencode that uses its store.",
}


def view(
    found: list[dict[str, Any]],
    alive: bool,
    now: float,
    turns: list[dict[str, Any]] | None = None,
    process_started: float | None = None,
) -> list[dict[str, Any]]:
    """`turns` are the session's stored turns (`public_turns`): each fire takes the turn whose
    record is its `turnId`, as `hageTurnId` and `turnState`, else both None. `process_started`:
    when the agent's current process started, if hage knows it (#798)."""
    by_record = {t["recordId"]: t for t in turns or [] if t.get("recordId")}
    return [_row(item, alive, now, by_record, process_started) for item in found]


def _row(
    item: dict[str, Any],
    alive: bool,
    now: float,
    by_record: dict[str, Any],
    process_started: float | None,
) -> dict[str, Any]:
    source = item.get("source")
    expires = _expires(item, source)
    if (
        item.get("endState")
        or (expires is not None and now >= expires)
        or _made_by_earlier_process(item, source, process_started)
    ):
        state = "ended"
    elif item.get("paused"):
        state = "paused"
    elif alive:
        state = "active"
    elif source in COMES_BACK:
        state = "asleep"
    else:
        state = "ended"
    next_at, approx = (None, False) if state in ("ended", "paused") else _next(item, now)
    return {
        **item,
        **_open_cancellable(item, state, alive),
        "state": state,
        "nextFireAt": next_at,
        "nextFireApprox": approx,
        "expiresAt": expires,
        "resumeNote": RESUME_NOTE.get(source) if state == "asleep" else None,
        "fires": [_linked(fire, by_record) for fire in item.get("fires") or []],
    }


def _open_cancellable(item: dict[str, Any], state: str, alive: bool) -> dict[str, Any]:
    """An asleep or ended schedule has nothing for its agent to cancel (#873); a paused one has
    only in a live session."""
    if "cancellable" not in item:
        return {}
    return {
        "cancellable": bool(item["cancellable"])
        and (state == "active" or (state == "paused" and alive))
    }


def _linked(fire: dict[str, Any], by_record: dict[str, Any]) -> dict[str, Any]:
    turn = by_record.get(fire.get("turnId"))
    return {
        **fire,
        "hageTurnId": turn["id"] if turn else None,
        "turnState": turn["state"] if turn else None,
    }


def _made_by_earlier_process(
    item: dict[str, Any], source: Any, process_started: float | None
) -> bool:
    created = item.get("createdAt")
    if source in COMES_BACK or process_started is None or created is None:
        return False
    # agy stamps whole seconds: a schedule made in the process's first second is not older.
    return created < int(process_started)


def _expires(item: dict[str, Any], source: Any) -> float | None:
    if "expiresAt" in item:
        return item["expiresAt"]
    if source not in COMES_BACK or not item.get("recurring") or item.get("createdAt") is None:
        return None
    return item["createdAt"] + WEEK


def _next(item: dict[str, Any], now: float) -> tuple[float | None, bool]:
    agent = item.get("nextFireAt")
    if agent is not None and agent > now:
        return agent, False
    if not item.get("cron"):
        return _after_period(agent, item.get("periodSeconds"), now)
    try:
        spec = parse_cron(item["cron"])
    except ValueError:
        return None, False
    after = next(cron_fire_times(spec, _zone(item.get("tz")), now), None)
    return after, after is not None


def _zone(name: Any) -> str:
    if isinstance(name, str) and name:
        try:
            ZoneInfo(name)
            return name
        except ZoneInfoNotFoundError, ValueError, OSError:
            pass
    return local_zone()


def _after_period(agent: Any, period: Any, now: float) -> tuple[float | None, bool]:
    """An `every` fires on from its last due time, one period at a time."""
    if agent is None or not isinstance(period, int | float) or period <= 0:
        return None, False
    return agent + math.floor((now - agent) / period + 1) * period, True
