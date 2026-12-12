"""A claude session's own schedules (#716): its session crons and wakeups, read from its transcript,
and its durable crons, read from the folder's `scheduled_tasks.json`.

A session cron is a `CronCreate` call; its result's `toolUseResult` gives the task id, the next
fire (epoch ms, 2.1.311 on) and `durable`. `CronDelete` ends it. A `ScheduleWakeup` result gives
`scheduledFor` (epoch ms): a later wakeup ends the last one, and `{stop: true}` cancels it. A fire
is a user record with `turnOrigin: "scheduled"` and `scheduledTaskId` (the CLI). claude under
claude-agent-acp (sdk-ts, 2.1.293) names no task, so its fire is the open schedule with that
prompt, when only one has it. A durable task is fired by the session that holds the folder's
`scheduled_tasks.lock`; with no lock, by the one that made it (`createdBySessionId`). The file is
read at most every `DURABLE_EVERY` seconds. A fire's `turnId` is the record's `uuid`, the turn's
first record. Measured on claude 2.1.311, 2026-11-20; over claude-agent-acp (2.1.293, `entrypoint`
sdk-ts), 2026-11-29: the same records, but a fire names no task (see `_fire_by_prompt`).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, blocks, stamp

DURABLE_EVERY = 30.0
FIRES_KEPT = 50
_CALLS = ("CronCreate", "CronDelete", "ScheduleWakeup")
_WANTED = (
    '"tool_result"',
    "CronCreate",
    "CronDelete",
    "ScheduleWakeup",
    '"scheduled"',
)

# A test replaces this clock to step over the durable file's interval.
_clock = time.monotonic
_durable_cache: dict[str, tuple[float, str | None, list[dict[str, Any]]]] = {}
_durable_guard = threading.Lock()


def schedules(
    transcript: str | None, agent_session_id: str | None, cwd: str | None
) -> list[dict[str, Any]] | None:
    if not transcript:
        return None
    found = _fold.read(transcript)
    rows = [_copy(item) for item in found.items.values()]
    if cwd and agent_session_id:
        holder, tasks = _durable(cwd)
        rows += [t for t in tasks if (holder or t["createdBySessionId"]) == agent_session_id]
    return rows


def _copy(item: dict[str, Any]) -> dict[str, Any]:
    return {**item, "fires": list(item["fires"][-FIRES_KEPT:])}


class _Found:
    def __init__(self) -> None:
        self.calls: dict[str, tuple[str, dict[str, Any], float | None]] = {}
        self.items: dict[str, dict[str, Any]] = {}
        self.fired: dict[str, set[str]] = {}


def _take(record: dict[str, Any], found: _Found) -> None:
    at = stamp(record.get("timestamp"))
    if record.get("type") == "assistant":
        for block in blocks((record.get("message") or {}).get("content")):
            if block.get("type") == "tool_use" and block.get("name") in _CALLS:
                found.calls[block["id"]] = (block["name"], block.get("input") or {}, at)
    elif record.get("type") == "user":
        _take_results(record, at, found)
    if record.get("turnOrigin") == "scheduled":
        task = record.get("scheduledTaskId")
        if isinstance(task, str):
            _fire(found, task, at, record.get("scheduledFireId") or str(at), record.get("uuid"))
        else:
            _fire_by_prompt(found, _prompt_of(record), at, record.get("uuid"))


def _take_results(record: dict[str, Any], at: float | None, found: _Found) -> None:
    for block in blocks((record.get("message") or {}).get("content")):
        if block.get("type") != "tool_result":
            continue
        call = found.calls.pop(block.get("tool_use_id"), None)
        result = record.get("toolUseResult")
        if call is None or block.get("is_error") or not isinstance(result, dict):
            continue
        name, args, called_at = call
        if name == "CronCreate":
            _cron_created(found, args, result, called_at)
        elif name == "CronDelete":
            _ended(found, str(result.get("id") or args.get("id")), at, "cancelled")
        elif name == "ScheduleWakeup":
            _wakeup(found, block["tool_use_id"], args, result, called_at, at)


def _cron_created(
    found: _Found, args: dict[str, Any], result: dict[str, Any], at: float | None
) -> None:
    if "id" not in result or args.get("durable") or result.get("durable"):
        return
    cid = str(result["id"])
    found.items[cid] = {
        "id": cid,
        "source": "session-cron",
        "cron": args.get("cron"),
        "prompt": args.get("prompt"),
        "recurring": bool(result.get("recurring", args.get("recurring"))),
        "createdAt": at,
        "nextFireAt": _seconds(result.get("nextFireAt")),
        "endState": None,
        "endedAt": None,
        "fires": [],
        "createdBySessionId": None,
    }


def _wakeup(
    found: _Found,
    call: str,
    args: dict[str, Any],
    result: dict[str, Any],
    called_at: float | None,
    at: float | None,
) -> None:
    if result.get("stopped"):
        for item in _open(found, "wakeup"):
            _ended(found, item["id"], at, "cancelled")
        return
    if "scheduledFor" not in result:
        return
    for item in _open(found, "wakeup"):
        _ended(found, item["id"], at, "done")
    found.items[call] = {
        "id": call,
        "source": "wakeup",
        "cron": None,
        "prompt": args.get("prompt"),
        "recurring": False,
        "createdAt": called_at,
        "nextFireAt": _seconds(result.get("scheduledFor")),
        "endState": None,
        "endedAt": None,
        "fires": [],
        "createdBySessionId": None,
    }


def _open(found: _Found, source: str) -> list[dict[str, Any]]:
    return [i for i in found.items.values() if i["source"] == source and i["endState"] is None]


def _ended(found: _Found, sid: str, at: float | None, state: str) -> None:
    item = found.items.get(sid)
    if item is not None and item["endState"] is None:
        item.update(endState=state, endedAt=at)


def _fire(found: _Found, task: str, at: float | None, fire_id: str, turn: str | None) -> None:
    item = found.items.get(task)
    seen = found.fired.setdefault(task, set())
    if item is None or fire_id in seen:
        return
    seen.add(fire_id)
    item["fires"].append({"at": at, "turnId": turn})
    if not item["recurring"]:
        _ended(found, task, at, "done")


def _fire_by_prompt(found: _Found, prompt: str | None, at: float | None, turn: str | None) -> None:
    """A fire that names no task (claude under claude-agent-acp, 2.1.293, `entrypoint` sdk-ts):
    the open schedule with that prompt, when exactly one has it. Two with the same prompt: none."""
    open_ = [
        i["id"] for i in found.items.values() if i["endState"] is None and i["prompt"] == prompt
    ]
    if prompt is not None and len(open_) == 1:
        _fire(found, open_[0], at, str(at), turn)


def _prompt_of(record: dict[str, Any]) -> str | None:
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    texts = [b.get("text") for b in blocks(content) if b.get("type") == "text"]
    return "".join(t for t in texts if isinstance(t, str)) or None


def _seconds(epoch_ms: Any) -> float | None:
    return epoch_ms / 1000 if isinstance(epoch_ms, int | float) else None


def _durable(cwd: str) -> tuple[str | None, list[dict[str, Any]]]:
    """The folder's lock holder and its durable tasks, read at most every `DURABLE_EVERY`."""
    folder = Path(cwd) / ".claude"
    key = str(folder)
    with _durable_guard:
        now = _clock()
        seen = _durable_cache.get(key)
        if seen is None or now - seen[0] >= DURABLE_EVERY:
            seen = (now, _lock_holder(folder), _read_durable(folder / "scheduled_tasks.json"))
            _durable_cache[key] = seen
        return seen[1], seen[2]


def _lock_holder(folder: Path) -> str | None:
    """The session in the lock file, `{sessionId, pid, procStart, acquiredAt}`: the one claude
    that fires this folder's durable crons."""
    try:
        data = json.loads((folder / "scheduled_tasks.lock").read_text())
    except OSError, ValueError:
        return None
    holder = data.get("sessionId") if isinstance(data, dict) else None
    return holder if isinstance(holder, str) and holder else None


def _read_durable(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text())
    except OSError, ValueError:
        return []
    tasks = data.get("tasks") if isinstance(data, dict) else None
    return [_durable_row(t) for t in tasks or [] if isinstance(t, dict) and "id" in t]


def _durable_row(task: dict[str, Any]) -> dict[str, Any]:
    last = _seconds(task.get("lastFiredAt"))
    return {
        "id": str(task["id"]),
        "source": "durable-cron",
        "cron": task.get("cron"),
        "prompt": task.get("prompt"),
        "recurring": bool(task.get("recurring")),
        "createdAt": _seconds(task.get("createdAt")),
        "nextFireAt": None,
        "endState": None,
        "endedAt": None,
        "fires": [{"at": last, "turnId": None}] if last is not None else [],
        "createdBySessionId": task.get("createdBySessionId"),
    }


_fold = Folded(_Found, _take, lambda line: any(word in line for word in _WANTED))
