"""The skill uses of a pi or omp session file (#446).

The person's slash skill is an omp `custom_message` (`customType:"skill-prompt"`, `details.name`
and `details.path`), or a pi user message that starts `<skill name="x" location="…">`. The model's
use is a `read` of `skill://<name>` (omp) or of a `SKILL.md`. A turn starts at a user message or
a skill prompt. omp writes no plugin prefix: the path of a skill prompt, kept for the file, gives
it to a later `skill://` read. Measured on omp 17.4.0 and pi 1.1.0, 2026-11-05.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .records import text_of
from .skill_uses import Uses, is_skill_file
from .subagent_steps import Folded, stamp

_PI_SKILL = re.compile(r'<skill name="([^"]+)" location="([^"]+)">')
_URI = "skill://"


def skill_uses(path: str | Path | None) -> list[dict[str, Any]]:
    """The file's own uses; the adapter adds its subagents'."""
    return _fold.read(path).uses.rows if path else []


class _Found:
    def __init__(self) -> None:
        self.uses = Uses()
        self.paths: dict[str, str] = {}


def _take(record: dict[str, Any], found: _Found) -> None:
    at = stamp(record.get("timestamp"))
    turn = record.get("id")
    if record.get("type") == "custom_message" and record.get("customType") == "skill-prompt":
        details = record.get("details") or {}
        name, path = details.get("name"), details.get("path")
        found.uses.turn(turn)
        if isinstance(name, str):
            if isinstance(path, str):
                found.paths[name] = path
            found.uses.used("human", name, path if isinstance(path, str) else None, at)
        return
    message = record.get("message")
    if record.get("type") != "message" or not isinstance(message, dict):
        return
    if message.get("role") == "user":
        text = text_of(message.get("content"))
        skill = _PI_SKILL.match(text)
        found.uses.turn(turn, None if skill else text)
        if skill:
            found.uses.used("human", skill.group(1), skill.group(2), at)
    elif message.get("role") == "assistant":
        for block in message.get("content") or []:
            if (
                isinstance(block, dict)
                and block.get("type") == "toolCall"
                and block.get("name") == "read"
            ):
                _read((block.get("arguments") or {}).get("path"), at, found)


def _read(target: Any, at: float | None, found: _Found) -> None:
    if not isinstance(target, str):
        return
    if target.startswith(_URI):
        name = target[len(_URI) :]
        if name and "/" not in name:
            found.uses.loaded(name, found.paths.get(name), at)
    elif is_skill_file(target):
        found.uses.loaded(None, target, at)


_fold = Folded(
    _Found, _take, lambda line: '"user"' in line or '"read"' in line or "skill-prompt" in line
)
