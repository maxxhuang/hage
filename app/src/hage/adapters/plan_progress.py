"""What every plan reader shares (#573): the progress of a plan, and agy's Markdown checklist."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# A task the agent gave up is not part of the plan any more.
_LEFT = {"abandoned", "deleted", "cancelled", "canceled"}
_STATUS = {"completed": "completed", "done": "completed", "in_progress": "in_progress"}
_BOX = re.compile(r"^\s*[-*+]\s+\[([ xX/])\]\s+(.+?)\s*$")
_MARK = {" ": "pending", "/": "in_progress", "x": "completed", "X": "completed"}


def plan_progress(items: Iterable[tuple[Any, Any]], at: float | None) -> dict[str, Any] | None:
    """`{done, total, current, items, at}` from `(text, status)` pairs. None when the plan has
    no item, so a view never shows "0/0". `current` is the item in progress, else the first
    not done, else None."""
    kept = [
        {"text": text.strip(), "status": _STATUS.get(status, status)}
        for text, status in items
        if isinstance(text, str) and text.strip() and status not in _LEFT
    ]
    for item in kept:
        if item["status"] not in ("completed", "in_progress", "blocked"):
            item["status"] = "pending"
    if not kept:
        return None
    current = next((i for i in kept if i["status"] == "in_progress"), None) or next(
        (i for i in kept if i["status"] != "completed"), None
    )
    return {
        "done": sum(i["status"] == "completed" for i in kept),
        "total": len(kept),
        "current": current and current["text"],
        "items": kept,
        "at": at,
    }


def checklist(text: str) -> list[tuple[str, str]]:
    """`- [ ]`, `- [/]` and `- [x]` lines, at any depth, as `(text, status)`."""
    return [
        (found.group(2), _MARK[found.group(1)])
        for found in map(_BOX.match, text.splitlines())
        if found
    ]
