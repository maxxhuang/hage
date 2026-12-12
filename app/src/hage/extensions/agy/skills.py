"""An agy conversation's skill uses, read from its transcript (#446).

The person's slash skill is a `USER_INPUT` step whose text has `/x is a [Slash Command]:` and
`<SKILL>The user has explicitly invoked the (x) skill`; a `[Slash Command]` for `<PLAN>`, `/goal`
and the like has no `<SKILL>`. There is no skill tool: a `PLANNER_RESPONSE` calls `view_file`
(`AbsolutePath`) or `read_file` (`Path`) on a `SKILL.md`. A turn starts at a `USER_INPUT` step.
Measured on 1.4.12, 2026-11-05.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, Uses, is_skill_file, stamp

from .transcripts import agy_arg

_REQUEST = re.compile(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", re.S)
_SKILL = re.compile(
    r"^/\S+ is a \[Slash Command\]:\n<SKILL>The user has explicitly invoked "
    r"the \(([^)]+)\) skill",
    re.M,
)
_READS = {"view_file": "AbsolutePath", "read_file": "Path"}


def skill_uses(home: str, conversation_id: str) -> list[dict[str, Any]] | None:
    """None: no transcript yet."""
    path = (
        Path(home) / "brain" / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    )
    return _fold.read(path).rows if path.exists() else None


def _take(step: dict[str, Any], uses: Uses) -> None:
    at = stamp(step.get("created_at"))
    if step.get("type") == "USER_INPUT":
        content = str(step.get("content") or "")
        request = _REQUEST.search(content)
        uses.turn(step.get("step_index"), request.group(1) if request else None)
        for name in _SKILL.findall(content):
            uses.used("human", name.strip(), None, at)
    elif step.get("type") == "PLANNER_RESPONSE":
        for call in step.get("tool_calls") or []:
            key = _READS.get(call.get("name")) if isinstance(call, dict) else None
            path = agy_arg((call.get("args") or {}).get(key)) if key else None
            if is_skill_file(path):
                uses.loaded(None, path.removeprefix("file://"), at)


_fold = Folded(Uses, _take, lambda line: "USER_INPUT" in line or "SKILL.md" in line)
