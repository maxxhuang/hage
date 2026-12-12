"""An agent's own records as handoff items `(kind, text)`: the helpers each agent's
`records_reader` uses. Kinds: `id`, `summary`, `kept-from`, `user`, `assistant`, `calls`,
`result`. A reader leaves out thinking and the text the harness wrote.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

# A user message the agent's harness wrote, not a person.
NOT_SAID = {"injected", "skill", "subagent"}
ARG_CHARS = 200

Item = tuple[str, str]
# A record of the agent's own format, and who wrote the person's words in it.
Entry = tuple[dict[str, Any], str | None]


def active_branch(entries: list[Entry], key: str, parent: str) -> list[Entry]:
    """Walk the parent links back from the newest record, as pi's buildSessionPath does: an
    abandoned branch is left out. A claude compaction starts a new chain, so the walk
    stops at the latest one."""
    linked = [e for e in entries if e[0].get(key) and not e[0].get("isSidechain")]
    if not linked:
        return entries
    by_id = {e[0][key]: e for e in linked}
    path: list[Entry] = []
    seen: set[str] = set()
    node: Entry | None = linked[-1]
    while node is not None and node[0][key] not in seen:
        seen.add(node[0][key])
        path.append(node)
        node = by_id.get(node[0].get(parent))
    path.reverse()
    return path


def blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def text_of(content: Any) -> str:
    parts = []
    for block in blocks(content):
        if block.get("type") == "text":
            parts.append(block.get("text") or "")
        elif block.get("type") == "image":
            parts.append("[image]")
    return "\n".join(parts)


def call_text(name: Any, args: Any) -> str:
    if isinstance(args, dict):
        inner = ", ".join(f"{k}={json.dumps(v)[:ARG_CHARS]}" for k, v in args.items())
    else:
        inner = json.dumps(args)[:ARG_CHARS]
    return f"{name}({inner})"


def assistant_items(content: Any, call_type: str, args_key: str) -> Iterator[Item]:
    calls = []
    for block in blocks(content):
        if block.get("type") == "text" and (block.get("text") or "").strip():
            yield "assistant", block["text"]
        elif block.get("type") == call_type:
            calls.append(call_text(block.get("name"), block.get(args_key)))
    if calls:
        yield "calls", "; ".join(calls)
