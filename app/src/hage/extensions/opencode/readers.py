"""OpenCode's plan, skill uses and reported model, read from a session's rows in the store (#1087).

Measured on v2.6.6 (`docs/research/opencode-column.md` sections 8 and 9): a `todowrite` tool
part sends the whole list in `state.input.todos`; a `skill` tool part has `state.input.id`; each
`assistant` message and `session_v2.model` name `{id, providerID, variant}`.
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import ReportedModel, Uses, in_time_order, plan_progress

from .store import Store


def plan(store: Store, session_id: str) -> dict[str, Any] | None:
    found = store.newest_todos(session_id)
    if found is None:
        return None
    items, updated_ms = found
    return plan_progress(items, updated_ms / 1000)


def skill_uses(store: Store, session_id: str) -> list[dict[str, Any]]:
    """A use is per turn: a turn starts at a typed prompt, and a prompt that names the skill
    (`/name`) makes the use the person's."""
    events: list[tuple[int, str | tuple[str, int]]] = [
        (seq, text) for seq, text in store.prompts(session_id)
    ] + [(seq, (skill, created)) for seq, skill, created in store.skill_calls(session_id)]
    uses = Uses()
    turn = 0
    for _, event in sorted(events, key=lambda e: e[0]):
        if isinstance(event, str):
            uses.turn(turn, event)
            turn += 1
        else:
            uses.loaded(event[0], None, event[1] / 1000)
    return in_time_order(uses.rows)


def reported_model(record: dict[str, Any]) -> ReportedModel | None:
    model = record.get("model")
    if not isinstance(model, dict) or not isinstance(model.get("id"), str):
        return None
    provider = model.get("providerID")
    variant = model.get("variant")
    return ReportedModel(
        f"{provider}/{model['id']}" if provider else model["id"],
        variant if isinstance(variant, str) and variant not in ("", "default") else None,
    )
