"""An agy conversation's plan (#573): in planning mode agy writes `brain/<id>/task.md`, a
Markdown checklist (`[ ]`, `[/]` in progress, `[x]` done), and rewrites it as it works. From
agy's prompt template: no run here used planning mode (2026-11-15)."""

from __future__ import annotations

import os
from typing import Any

from hage.agent_api import checklist, plan_progress


def plan(home: str, conversation_id: str) -> dict[str, Any] | None:
    path = os.path.join(home, "brain", conversation_id, "task.md")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        at = os.stat(path).st_mtime
    except OSError:
        return None
    return plan_progress(checklist(text), at)
