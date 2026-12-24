"""An OpenCode session's own automations (#1089), read from its rows in the store.

Measured on v2.6.6, 2026-12-25 (`docs/research/opencode-column.md` section 9). The model creates
one through Code Mode (`tools.automation.create`); its `automation` row keeps the creating
`session_id`, the `trigger` (`at`, `cron` or `every`) and the `action` (`prompt` or `shell`) as
JSON text, and a `status` of `active`, `paused` (kept row, `next_due_at` kept; #1111) or `done`. A prompt fire is a `synthetic` message
`msg_<automation id>_<run>` in the target session whose `metadata.source` is `automation`; a shell
fire writes no message, only `last_run_at`. A prompt fire is a hage turn (`transcripts.message_updates`). `tools.automation.delete` removes the row, and no
tombstone stays. Any opencode that uses the store fires it, not only the creator's process.
"""

from __future__ import annotations

import re
from typing import Any

from .store import AutomationFire, AutomationRow, Store

SOURCE = "opencode-automation"
_ENDED = {"done": "done"}
_UNIT_SECONDS = {
    "nano": 1e-9,
    "micro": 1e-6,
    "milli": 1e-3,
    "second": 1.0,
    "minute": 60.0,
    "hour": 3600.0,
    "day": 86400.0,
    "week": 604800.0,
}
_DURATION = re.compile(r"(\d+(?:\.\d+)?) (nano|micro|milli|second|minute|hour|day|week)s?")


def schedules(store: Store, session_id: str) -> list[dict[str, Any]]:
    return fold(store.automations(session_id), store.automation_fires(session_id))


def fold(rows: list[AutomationRow], fires: list[AutomationFire]) -> list[dict[str, Any]]:
    return [_row(row, [f for f in fires if f.automation_id == row.id]) for row in rows]


def _row(row: AutomationRow, fires: list[AutomationFire]) -> dict[str, Any]:
    ended = _ENDED.get(row.status)
    kind = row.trigger.get("type")
    action = row.action.get("type")
    every = _text(row.trigger.get("every")) if kind == "every" else None
    return {
        "id": row.id,
        "source": SOURCE,
        "name": row.name,
        "action": action,
        "cron": row.trigger.get("cron") if kind == "cron" else None,
        "prompt": row.action.get("prompt") if action == "prompt" else None,
        "every": every,
        "at": _text(row.trigger.get("at")) if kind == "at" else None,
        "tz": _text(row.trigger.get("tz")) or row.tz,
        "periodSeconds": _period(every),
        "command": _text(row.action.get("command")) if action == "shell" else None,
        "paused": row.status == "paused",
        "recurring": kind != "at",
        "createdAt": row.created_ms / 1000,
        "nextFireAt": _seconds(row.next_due_ms),
        "expiresAt": _seconds(row.expires_ms),
        "endState": ended,
        "endedAt": row.updated_ms / 1000 if ended else None,
        "fires": _fires(row, fires),
        "createdBySessionId": row.session_id,
    }


def _fires(row: AutomationRow, fires: list[AutomationFire]) -> list[dict[str, Any]]:
    if fires:
        return [{"at": f.created_ms / 1000, "turnId": f.message_id} for f in fires]
    if row.last_run_ms is not None:
        return [{"at": row.last_run_ms / 1000, "turnId": None}]
    return []


def _seconds(ms: int | None) -> float | None:
    return None if ms is None else ms / 1000


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _period(every: str | None) -> float | None:
    """Effect's `DurationFromString` text: "<n> <unit>", the unit singular or plural."""
    found = _DURATION.fullmatch(every or "")
    return float(found[1]) * _UNIT_SECONDS[found[2]] if found else None
