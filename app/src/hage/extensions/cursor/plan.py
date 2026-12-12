"""cursor-agent's plan, the chat's todo list in the store's root (#791).

Root field 3 repeats one `TodoItem` per todo (id, content, status, created, updated); the status
is 1 pending, 2 in progress, 3 done. Measured on cursor-agent 2026.11.22-e9042b2
(`docs/research/cursor-column.md` §9).
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import plan_progress

from .store import ROOT_TODOS, Store, ms_to_s

TODO_CONTENT, TODO_STATUS, TODO_UPDATED = 2, 3, 5
STATUS = {1: "pending", 2: "in_progress", 3: "completed"}


def plan(store: Store) -> dict[str, Any] | None:
    items = []
    at = None
    for ref in store.root().refs(ROOT_TODOS):
        item = store.message(ref)
        items.append(
            (item.text(TODO_CONTENT) or "", STATUS.get(item.varint(TODO_STATUS) or 1, "pending"))
        )
        updated = ms_to_s(item.varint(TODO_UPDATED))
        at = max(at or 0, updated) if updated else at
    return plan_progress(items, at)
