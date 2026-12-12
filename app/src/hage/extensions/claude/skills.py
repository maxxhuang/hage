"""A claude session's skill uses, read from its transcript and its subagents' (#446).

A slash skill or plugin command is a user record whose text starts `<command-message>`: its
`origin.kind` is `human`, or it has none and `turnOrigin` is `scheduled` (a `/loop` fire). A
built-in (`/model`) starts `<command-name>` instead. The model's use is a `Skill` tool_use; a
refused one (`disable-model-invocation`) has an `is_error` result. An `isMeta` record with
`Base directory for this skill:` shows the skill's path. Not read: `attributionSkill`, which
labels a whole turn. Measured on 2.1.316, 2026-11-05.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, Uses, blocks, stamp, text_of, with_subagents

from . import subagents as claude_subagents

_COMMAND = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
_BASE = re.compile(r"Base directory for this skill: (.+)")


def skill_uses(transcript: str | None) -> list[dict[str, Any]]:
    """The session's own uses, then each subagent's; every level of subagent has its file in
    the same `subagents/` folder."""
    if not transcript:
        return []
    folder = Path(transcript).with_suffix("") / "subagents"
    subagents = [
        (sub, folder / f"agent-{sub['id']}.jsonl") for sub in claude_subagents.subagents(transcript)
    ]
    return with_subagents(
        _fold.read(transcript).uses.rows, subagents, lambda sub, path: _fold.read(path).uses.rows
    )


class _Found:
    def __init__(self) -> None:
        self.uses = Uses()
        self.by_call: dict[str, dict[str, Any]] = {}
        self.by_record: dict[str, dict[str, Any]] = {}


def _take(record: dict[str, Any], found: _Found) -> None:
    at = stamp(record.get("timestamp"))
    if record.get("type") == "assistant":
        for block in blocks((record.get("message") or {}).get("content")):
            skill = (
                (block.get("input") or {}).get("skill") if block.get("name") == "Skill" else None
            )
            if block.get("type") == "tool_use" and isinstance(skill, str):
                use = found.uses.loaded(skill, None, at)
                if use:
                    found.by_call[block["id"]] = use
    elif record.get("type") == "user":
        _take_user(record, at, found)


def _take_user(record: dict[str, Any], at: float | None, found: _Found) -> None:
    content = (record.get("message") or {}).get("content")
    if record.get("isMeta"):
        base = _BASE.search(text_of(content))
        use = found.by_call.get(record.get("sourceToolUseID")) or found.by_record.get(
            record.get("parentUuid")
        )
        if base and use:
            found.uses.renamed(use, None, base.group(1).strip())
        return
    for block in content if isinstance(content, list) else []:
        use = found.by_call.get(block.get("tool_use_id")) if isinstance(block, dict) else None
        if use and block.get("is_error"):
            found.uses.dropped(use)
        elif use and isinstance(record.get("toolUseResult"), dict):
            found.uses.renamed(use, record["toolUseResult"].get("commandName"), None)
    text = text_of(content)
    prompt = record.get("promptId")
    if not text or not prompt:
        return
    if text.startswith("<command-message>"):
        found.uses.turn(prompt)
        name = _COMMAND.search(text)
        origin = (
            "human"
            if (record.get("origin") or {}).get("kind") == "human"
            else "scheduled"
            if not record.get("origin") and record.get("turnOrigin") == "scheduled"
            else None
        )
        use = name and origin and found.uses.used(origin, name.group(1), None, at)
        if use:
            found.by_record[record.get("uuid")] = use
    elif text.startswith("<command-name>"):
        found.uses.turn(prompt)
    elif (record.get("origin") or {}).get("kind") == "human" or isinstance(content, list):
        found.uses.turn(prompt, text if isinstance(content, str) else None)


_fold = Folded(_Found, _take, lambda line: '"user"' in line or '"Skill"' in line)
