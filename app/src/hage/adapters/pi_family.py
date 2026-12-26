"""The transcript format of pi and omp (a fork of pi): records as normalized updates.

Shared: the pi and omp adapter extensions both read it through `hage.agent_api`."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from .models import ReportedModel
from .records import NOT_SAID, Entry, Item, active_branch, assistant_items, text_of
from .transcripts import (
    FETCH,
    READ,
    RUN,
    SEARCH,
    Effect,
    compaction_update,
    effect_of,
    head_records,
    part,
    raw_output_of,
    said_update,
    text_update,
    title_update,
    turn_end_update,
    whole,
)


def session_header_version(path: str) -> str | None:
    """The `version` of the `type: session` header, among the first records of a session file."""
    header = next((r for r in head_records(path) if r.get("type") == "session"), None)
    version = header.get("version") if header else None
    return None if version is None else str(version)


def omp_identity(path: str) -> tuple[str | None, str | None]:
    """`omp` writes its real `cwd` in the head, which is the only reliable source: the
    slug is scope-relative and lossy."""
    for record in head_records(path, limit=8):
        if record.get("type") == "session":
            return record.get("id"), record.get("cwd")
    return None, None


# `custom_message` types that are not injected text (#90 §omp 4).
_OMP_CUSTOM = {
    "skill-prompt": "skill",
    "async-result": "follow-up",
    "goal-continuation": "follow-up",
}
_OMP_STOPS = {"stop": "completed", "aborted": "interrupted", "error": "error"}
_OMP_TODO_CONTINUE = re.compile(r"You stopped with \d+ incomplete todo")
_OMP_PATCH_FILE = re.compile(r"^\[(.+)#[0-9A-Fa-f]+\]$", re.MULTILINE)


def _omp_patch_paths(args: dict[str, Any]) -> list[str]:
    """omp 17's `edit` takes one patch `input`; each file starts with a `[path#hash]` line
    (measured 2026-10-25, omp 17.4.0). pi's `edit` names its file in `path`."""
    patch = args.get("input")
    return _OMP_PATCH_FILE.findall(patch) if isinstance(patch, str) else []


_OMP_EFFECTS: dict[str, Effect] = {
    "write": whole("path"),
    "edit": part("path", _omp_patch_paths),
    "read": READ,
    "grep": READ,
    "find": READ,
    "ls": READ,
    "glob": READ,
    "bash": RUN,
    "fetch": FETCH,
    "web_fetch": FETCH,
    "web_search": SEARCH,
}


def omp_updates(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Shared by pi, which writes the same records with fewer marks: no `attribution`,
    so its user messages are `unknown`."""
    kind = record.get("type")
    out: list[dict[str, Any]] = []

    if kind == "title":
        return title_update(record.get("title"))

    if kind == "compaction":
        return [compaction_update(record.get("summary"))]

    if kind == "custom":
        data = record.get("data") or {}
        if record.get("customType") == "tool_execution_start":
            # An explicit in-flight marker no other agent emits — and `intent` is a
            # model-authored phrase saying what the call is for.
            return [
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": data.get("toolCallId"),
                    "status": "in_progress",
                    "title": data.get("intent") or data.get("toolName"),
                }
            ]
        if record.get("customType") == "session_exit":
            # The one clean crash detector on disk: kind ∈ normal | fatal | signal.
            return [
                {
                    "sessionUpdate": "session_exit",
                    "kind": data.get("kind"),
                    "reason": data.get("reason"),
                }
            ]
        return out

    if kind == "custom_message":
        return _omp_custom_message(record)

    if kind != "message":
        return out

    message = record.get("message") or {}
    role = message.get("role")

    if role == "toolResult":
        # The completion is a *message role*, not a content block, and the id it closes
        # sits on the message. Reading it as a block leaves every call looking unfinished
        # — which is exactly the failure that once reported a finished session as
        # stalled for five hours.
        return [
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": message.get("toolCallId"),
                "title": message.get("toolName"),
                "status": "failed" if message.get("isError") else "completed",
                **raw_output_of(message.get("content")),
            }
        ]

    content = message.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    for block in content or []:
        block_type = block.get("type")
        if block_type == "text" and role == "assistant":
            out.append(text_update("agent_message_chunk", block.get("text", "")))
        elif block_type == "text":
            out.append(
                said_update(block.get("text", ""), _omp_source(message, block.get("text", "")))
            )
        elif block_type == "thinking":
            out.append(text_update("agent_thought_chunk", block.get("thinking", "")))
        elif block_type == "toolCall":
            out.append(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": block.get("id"),
                    "title": block.get("name"),
                    "status": "pending",
                    "rawInput": block.get("arguments"),
                    **effect_of(_OMP_EFFECTS, block.get("name"), block.get("arguments")),
                }
            )
    stop = message.get("stopReason")
    recovered = (message.get("retryRecovery") or {}).get("status") == "recovered"
    if role == "assistant" and stop in _OMP_STOPS and not (stop == "error" and recovered):
        out.append(turn_end_update(_OMP_STOPS[stop], stop))
    return out


def _omp_source(message: dict[str, Any], text: str) -> str:
    """The `developer` role is the harness speaking, never the agent (#93)."""
    if message.get("role") == "developer":
        return "follow-up" if _OMP_TODO_CONTINUE.search(text) else "injected"
    if message.get("role") != "user":
        return "injected"
    attribution = message.get("attribution")
    if attribution == "agent":
        return "subagent"
    if attribution == "user":
        return "steering" if message.get("steering") else "human"
    return "unknown"


def _omp_custom_message(record: dict[str, Any]) -> list[dict[str, Any]]:
    source = _OMP_CUSTOM.get(record.get("customType"), "injected")
    if source == "skill":
        # The Request reads the command as typed, never the expanded skill body.
        details = record.get("details") or {}
        text = " ".join(p for p in (f"/{details.get('name')}", details.get("args")) if p)
        return [said_update(text, source)]
    content = record.get("content")
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if b.get("type") == "text")
    return [said_update(content, source)] if isinstance(content, str) and content else []


def pi_family_records(entries: list[Entry]) -> Iterator[Item]:
    """The handoff reader of pi and omp: the active branch of the session tree."""
    for r, said_by in active_branch(entries, "id", "parentId"):
        if r.get("id"):
            yield "id", r["id"]
        kind = r.get("type")
        if kind == "compaction":
            yield "summary", r.get("summary") or ""
            yield "kept-from", r.get("firstKeptEntryId") or ""
        elif kind == "branch_summary":
            yield "summary", r.get("summary") or ""
        elif kind == "message":
            message = r.get("message") or {}
            role = message.get("role")
            if role == "toolResult":
                yield "result", text_of(message.get("content"))
            elif role == "assistant":
                yield from assistant_items(message.get("content"), "toolCall", "arguments")
            else:
                said = text_of(message.get("content"))
                if said and said_by not in NOT_SAID:
                    yield "user", said


def pi_family_reported_model(record: dict[str, Any]) -> ReportedModel | None:
    """The model of a `model_change` (omp: `model`; pi: `provider` and `modelId`) or an
    assistant message, and the effort of a `thinking_level_change` (omp's `configured`
    `auto` first) or of a pi assistant message, as `provider/id` like their ACP ids."""
    kind = record.get("type")
    if kind == "model_change":
        model = record.get("model") or _provider_id(record.get("provider"), record.get("modelId"))
        return ReportedModel(model) if isinstance(model, str) and model else None
    if kind == "thinking_level_change":
        level = record.get("configured") or record.get("thinkingLevel")
        return ReportedModel(None, level) if isinstance(level, str) and level else None
    message = record.get("message") if kind == "message" else None
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return None
    model = _provider_id(message.get("provider"), message.get("model"))
    level = message.get("thinkingLevel")
    if model is None:
        return None
    return ReportedModel(model, level if isinstance(level, str) and level else None)


def _provider_id(provider: Any, model: Any) -> str | None:
    if not isinstance(model, str) or not model:
        return None
    return f"{provider}/{model}" if isinstance(provider, str) and provider else model
