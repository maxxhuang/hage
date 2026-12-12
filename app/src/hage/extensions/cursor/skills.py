"""cursor-agent's skill uses, read from the chat's store (#791).

Cursor records no skill record: the model loads a skill with a `Read` call on its `SKILL.md`
(measured on cursor-agent 2026.11.22-e9042b2 with a probe skill, `docs/research/cursor-column.md`
§9). A query that names the skill is the person's own use.
"""

from __future__ import annotations

from typing import Any

from hage.agent_api import Uses, in_time_order, is_skill_file

from .store import TOOL_READ, TOOL_STARTED, Store, calls_of, ms_to_s, turns, user_text
from .transcripts import user_query


def skill_uses(store: Store) -> list[dict[str, Any]]:
    """The chat's own uses, in time order; a subagent's are read from its own store."""
    uses = Uses()
    for index, agent in enumerate(turns(store, store.root())):
        uses.turn(index, user_query(user_text(store, agent)))
        for call in calls_of(store, agent):
            read = call.message(TOOL_READ)
            args = read.message(1) if read else None
            path = args.text(1) if args else None
            if is_skill_file(path):
                uses.loaded(None, path, ms_to_s(call.varint(TOOL_STARTED)))
    return in_time_order(uses.rows)
