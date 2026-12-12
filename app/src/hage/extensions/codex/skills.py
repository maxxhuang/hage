"""A codex thread's skill uses, read from its rollout (#446).

The person's `$name` is a user message, then a user-role message that starts
`<skill><name>…</name><path>…</path>`. There is no skill tool: the model reads `SKILL.md`, which
shows as an `item_completed` `CommandExecution` whose `parsed_cmd` has a `read` of it. A `/name`
that hage sends is plain text, which codex does not expand (the model then reads the skill).
A turn is a `turn_id`. A subagent's rollout starts with a copy of its parent's history
(`subagent_history_start_ordinal`, #410), which is not read again. Measured on 0.166.0,
2026-11-05.
"""

from __future__ import annotations

import re
from typing import Any

from hage.agent_api import Folded, Uses, is_skill_file, stamp

_BLOCK = re.compile(r"<skill>\s*<name>([^<]+)</name>\s*<path>([^<]+)</path>")


def skill_uses(rollout: str | None) -> list[dict[str, Any]]:
    """The thread's own uses; the adapter adds its subagents'."""
    return _fold.read(rollout).uses.rows if rollout else []


class _Found:
    def __init__(self) -> None:
        self.uses = Uses()
        self.turn: Any = None
        self.cut: int | None = None


def _take(record: dict[str, Any], found: _Found) -> None:
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return
    if record.get("type") == "session_meta" and found.cut is None:
        cut = payload.get("subagent_history_start_ordinal")
        found.cut = cut if isinstance(cut, int) else 0
    ordinal = record.get("ordinal")
    if isinstance(ordinal, int) and ordinal < (found.cut or 0):
        return
    at = stamp(record.get("timestamp"))
    kind = payload.get("type")
    if (
        record.get("type") == "response_item"
        and kind == "message"
        and payload.get("role") == "user"
    ):
        text = "".join(
            c.get("text") or "" for c in payload.get("content") or [] if isinstance(c, dict)
        )
        _enter(found, _turn_of(payload))
        block = _BLOCK.match(text)
        if block:
            found.uses.used("human", block.group(1).strip(), block.group(2).strip(), at)
        elif text.lstrip()[:1] in ("/", "$"):
            found.uses.turn(found.turn, text)
    elif record.get("type") == "event_msg" and kind == "task_started":
        _enter(found, payload.get("turn_id"))
    elif record.get("type") == "event_msg" and kind == "item_completed":
        item = payload.get("item")
        if isinstance(item, dict) and item.get("type") == "CommandExecution":
            _enter(found, payload.get("turn_id"))
            for part in item.get("parsed_cmd") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "read"
                    and is_skill_file(part.get("path"))
                ):
                    found.uses.loaded(None, part["path"], at)


def _turn_of(payload: dict[str, Any]) -> Any:
    return (payload.get("internal_chat_message_metadata_passthrough") or {}).get("turn_id")


def _enter(found: _Found, turn: Any) -> None:
    if turn and turn != found.turn:
        found.turn = turn
        found.uses.turn(turn)


_fold = Folded(
    _Found,
    _take,
    lambda line: (
        "session_meta" in line
        or "<skill>" in line
        or "SKILL.md" in line
        or "task_started" in line
        or '"user"' in line
    ),
)
