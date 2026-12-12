"""A codex thread's plan (#573), read from its own rollout: each `update_plan` call sends the
whole list (`{explanation?, plan: [{step, status}]}`). Measured on codex-cli 0.133.0."""

from __future__ import annotations

import json
from typing import Any

from hage.agent_api import Folded, plan_progress, stamp


def plan(rollout: str) -> dict[str, Any] | None:
    found = _fold.read(rollout)
    return plan_progress(found.items, found.at)


class _Found:
    def __init__(self) -> None:
        self.items: list[tuple[Any, Any]] = []
        self.at: float | None = None


def _take(record: dict[str, Any], found: _Found) -> None:
    payload = record.get("payload") or {}
    if record.get("type") != "response_item" or payload.get("type") != "function_call":
        return
    if payload.get("name") != "update_plan":
        return
    try:
        steps = json.loads(payload.get("arguments") or "{}").get("plan")
    except ValueError, AttributeError:
        return
    found.items = [(s.get("step"), s.get("status")) for s in steps or [] if isinstance(s, dict)]
    found.at = stamp(record.get("timestamp")) or found.at


_fold = Folded(_Found, _take, lambda line: '"update_plan"' in line)
