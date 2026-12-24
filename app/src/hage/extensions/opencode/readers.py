"""OpenCode's plan, skill uses and reported model, read from a session's rows in the store (#1087).

Measured on v2.6.6 (`docs/research/opencode-column.md` sections 8 and 9): a `todowrite` tool
part sends the whole list in `state.input.todos`; a `skill` tool part has `state.input.id`; a
person's pick is `skills[].id` on a `user` message or `skill` on a `skill` message; each
`assistant` and `model-switched` message and `session_v2.model` name `{id, providerID, variant}`.
"""

from __future__ import annotations

from bisect import bisect_left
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
    """A use is per turn, and a turn ends at each `idle` message (an agent-woken turn has no
    `user` message). A person's pick and the model's `skill` tool call are read; a person's pick
    of a skill makes it a `human` use, even if the model also loads it in that turn."""
    ends = store.turn_ends(session_id)
    uses = Uses()
    people = [(seq, 0, skill, created) for seq, skill, created in store.person_skills(session_id)]
    models = [(seq, 1, skill, created) for seq, skill, created in store.skill_calls(session_id)]
    for seq, by_model, skill, created in sorted(people + models, key=lambda use: use[:2]):
        uses.turn(bisect_left(ends, seq))
        if by_model:
            uses.loaded(skill, None, created / 1000)
        else:
            uses.used("human", skill, None, created / 1000)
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
