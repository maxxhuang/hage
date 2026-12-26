"""claude's transcript records as normalized updates."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from typing import Any

from hage.agent_api import (
    FETCH,
    NOT_SAID,
    READ,
    RUN,
    SEARCH,
    Effect,
    Entry,
    Item,
    ReportedModel,
    active_branch,
    assistant_items,
    blocks,
    compaction_update,
    effect_of,
    head_records,
    newest_records,
    part,
    raw_output_of,
    said_update,
    text_of,
    text_update,
    title_update,
    turn_end_update,
    whole,
)

# `CLAUDE_CODE_ENTRYPOINT` as OpenCode's `claude-agent` provider sets it. Claude Code writes it as
# `entrypoint` on each transcript record that has a `cwd` and in its heartbeat file (2.1.311).
OPENCODE_ENTRYPOINT = "opencode"


def driven_by_opencode(record: dict[str, Any]) -> bool:
    return record.get("entrypoint") == OPENCODE_ENTRYPOINT


def claude_identity(path: str) -> tuple[str | None, str | None]:
    """`sessionId` is in the first record; `cwd` is not, and the directory slug cannot
    be reversed — the encoding replaces `.` and `_` as well as `/`. So read on until a
    record carries a real one. A head written by OpenCode's provider names no session."""
    session_id = cwd = None
    for record in head_records(path, limit=24):
        if driven_by_opencode(record):
            return None, None
        session_id = session_id or record.get("sessionId") or record.get("session_id")
        cwd = cwd or record.get("cwd")
        if session_id and cwd:
            break
    return session_id, cwd


def claude_branch(path: str | None, agent_session_id: str | None = None) -> str | None:
    """claude writes `gitBranch` on each record, and it follows a checkout; a detached
    HEAD is `"HEAD"`, which is no branch."""
    if not path:
        return None
    try:
        for record in newest_records(path):
            branch = record.get("gitBranch")
            if isinstance(branch, str):
                return branch if branch not in ("", "HEAD") else None
    except OSError:
        return None
    return None


def claude_format_marker(path: str) -> tuple[str, str | None] | None:
    """The `version` (the Claude Code release that wrote it) and the `entrypoint` (the writer)
    of the newest record that has a version; None when no read finds one."""
    for record in itertools.chain(newest_records(path), head_records(path, limit=24)):
        version = record.get("version")
        if isinstance(version, str) and version:
            entrypoint = record.get("entrypoint")
            return version, entrypoint if isinstance(entrypoint, str) else None
    return None


_CLAUDE_ORIGINS = {
    "human": "human",
    "task-notification": "follow-up",
    "peer": "follow-up",
    "auto-continuation": "follow-up",
}
_CLAUDE_INTERRUPT = "[Request interrupted by user"
_CLAUDE_LOCAL_OUTPUT = (
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<local-command-caveat>",
    "<bash-stdout>",
    "<bash-stderr>",
)


def claude_updates(record: dict[str, Any]) -> list[dict[str, Any]]:
    kind = record.get("type")
    message = record.get("message") or {}
    content = message.get("content")
    out: list[dict[str, Any]] = []

    if kind == "ai-title":
        return title_update(record.get("aiTitle"))

    if kind == "attachment":
        return _claude_queued(record.get("attachment") or {})

    if kind == "system":
        return [compaction_update()] if record.get("subtype") == "compact_boundary" else out

    if kind == "user" and record.get("isCompactSummary"):
        if isinstance(content, list):
            content = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        return [compaction_update(content)]

    if kind == "user":
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        texts = "".join(b.get("text", "") for b in content or [] if b.get("type") == "text")
        source = _claude_source(record, texts)
        for block in content or []:
            if block.get("type") == "text":
                out.append(said_update(block.get("text", ""), source))
            elif block.get("type") == "tool_result":
                out.append(
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": block.get("tool_use_id"),
                        "status": "failed" if block.get("is_error") else "completed",
                        **raw_output_of(block.get("content")),
                    }
                )
        if record.get("interruptedMessageId") or texts.startswith(_CLAUDE_INTERRUPT):
            out.append(turn_end_update("interrupted"))
        return _record_id(record, _cwd(record, out))

    if kind == "assistant":
        for block in content or []:
            if block.get("type") == "text":
                out.append(text_update("agent_message_chunk", block.get("text", "")))
            elif block.get("type") == "thinking":
                out.append(text_update("agent_thought_chunk", block.get("thinking", "")))
            elif block.get("type") == "tool_use":
                out.append(
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": block.get("id"),
                        "title": block.get("name"),
                        "status": "pending",
                        "rawInput": block.get("input"),
                        **effect_of(_CLAUDE_EFFECTS, block.get("name"), block.get("input")),
                    }
                )
        if message.get("stop_reason") == "end_turn":
            out.append({**turn_end_update("completed", "end_turn"), "messageId": message.get("id")})
        return _cwd(record, out)

    return out


_CLAUDE_EFFECTS: dict[str, Effect] = {
    "Write": whole("file_path"),
    "Edit": part("file_path"),
    "MultiEdit": part("file_path"),
    "NotebookEdit": part("notebook_path"),
    "Read": READ,
    "Grep": READ,
    "Glob": READ,
    "LS": READ,
    "Bash": RUN,
    "BashOutput": RUN,
    "KillShell": RUN,
    "WebFetch": FETCH,
    "WebSearch": SEARCH,
}


def _record_id(record: dict[str, Any], updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A user message carries its record's uuid: a scheduled fire's turn links to it (#736)."""
    uuid = record.get("uuid")
    if not isinstance(uuid, str) or not uuid:
        return updates
    return [
        {**u, "_meta": {**(u.get("_meta") or {}), "recordId": uuid}}
        if u["sessionUpdate"] == "user_message_chunk"
        else u
        for u in updates
    ]


def _cwd(record: dict[str, Any], updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """claude writes the cwd on each record, and it follows `cd`."""
    cwd = record.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        return updates
    return [{**u, "_meta": {**(u.get("_meta") or {}), "cwd": cwd}} for u in updates]


def claude_scheduled_prompt(record: dict[str, Any]) -> str | None:
    """The text of a scheduled prompt's user record, else None."""
    if record.get("type") != "user":
        return None
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    text = "".join(b.get("text", "") for b in content or [] if b.get("type") == "text")
    return text if _claude_source(record, text) == "scheduled" else None


def _claude_source(record: dict[str, Any], text: str) -> str:
    """Measured over 114.5K records (#90, #94). A `/loop` wakeup before 2.1.285 is told
    from a typed command only by `queuePriority`; its `scheduled_task_fire` record comes
    first, and a normalizer sees one record at a time."""
    origin = (record.get("origin") or {}).get("kind")
    if record.get("isSidechain"):
        return "subagent"
    if record.get("turnOrigin") == "scheduled":
        return "scheduled"
    # `/context` is sent by `ClaudeSession.start_stream` (#547) and produces local output only.
    if (
        text.startswith(("<command-message>", "<command-name>"))
        and "<command-name>/context</command-name>" in text
    ):
        return "injected"
    if origin:
        return _CLAUDE_ORIGINS.get(origin, "injected")
    if record.get("interruptedMessageId") or text.startswith(_CLAUDE_INTERRUPT):
        return "injected"
    if record.get("isMeta"):
        return "injected"
    if text.startswith(("<command-message>", "<command-name>")):
        return "scheduled" if record.get("queuePriority") == "later" else "skill"
    if record.get("promptSource") == "sdk" or record.get("turnOrigin") == "human":
        return "human"
    if text.startswith("Another Claude session sent a message:"):
        return "follow-up"
    if text.startswith("<teammate-message"):
        return "subagent"
    if text.startswith(_CLAUDE_LOCAL_OUTPUT):
        return "injected"
    return "unknown"


def _claude_queued(attachment: dict[str, Any]) -> list[dict[str, Any]]:
    """A message sent during a turn: its full text is only in this attachment."""
    if attachment.get("type") != "queued_command":
        return []
    prompt = attachment.get("prompt")
    if isinstance(prompt, list):
        prompt = "".join(b.get("text", "") for b in prompt if b.get("type") == "text")
    if not isinstance(prompt, str) or not prompt:
        return []
    origin = (attachment.get("origin") or {}).get("kind") or "human"
    if attachment.get("commandMode") == "task-notification":
        origin = "task-notification"
    source = "steering" if origin == "human" else _CLAUDE_ORIGINS.get(origin, "injected")
    return [said_update(prompt, source)]


def claude_records(entries: list[Entry]) -> Iterator[Item]:
    """The handoff reader: the active branch, from the latest compaction summary."""
    for r, said_by in active_branch(entries, "uuid", "parentUuid"):
        message = r.get("message") or {}
        content = message.get("content")
        if r.get("type") == "user" and r.get("isCompactSummary"):
            yield "summary", text_of(content)
        elif r.get("type") == "user":
            said = "".join(b.get("text") or "" for b in blocks(content) if b.get("type") == "text")
            if said and said_by not in NOT_SAID:
                yield "user", said
            for block in blocks(content):
                if block.get("type") == "tool_result":
                    yield "result", text_of(block.get("content"))
        elif r.get("type") == "assistant":
            yield from assistant_items(content, "tool_use", "input")


def claude_reported_model(record: dict[str, Any]) -> ReportedModel | None:
    """The model of one of the session's own replies, and the effort that reply ran at.
    Skipped as claude-agent-acp skips them on a resume: a subagent's reply, and a record the
    CLI made (`<synthetic>`)."""
    if record.get("type") != "assistant" or record.get("isSidechain"):
        return None
    if record.get("parent_tool_use_id") or record.get("parent_agent_id"):
        return None
    model = (record.get("message") or {}).get("model")
    if not isinstance(model, str) or not model or model.startswith("<"):
        return None
    effort = record.get("effort")
    return ReportedModel(model, effort if isinstance(effort, str) and effort else None)
