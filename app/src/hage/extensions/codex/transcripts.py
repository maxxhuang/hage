"""codex's rollout records as normalized updates."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from hage.agent_api import (
    NOT_SAID,
    READ,
    RUN,
    SEARCH,
    Effect,
    Entry,
    Item,
    ReportedModel,
    call_text,
    compaction_update,
    effect_of,
    head_records,
    lines_backwards,
    raw_output_of,
    said_update,
    text_of,
    text_update,
    turn_end_update,
)

# Start tags of text codex adds as a user message. A rollout from before codex wrote
# `provenance` marks nothing else (measured on 129 rollouts, 0.124.0 to 0.165.0).
_CODEX_FOLLOW_UP = ("<subagent_notification>", "<task-notification>")
_CODEX_INJECTED = (
    "# AGENTS.md instructions",
    "<environment_context>",
    "<recommended_plugins>",
    "<turn_aborted>",
    "<user_shell_command>",
    "<command-message>",
)
_CODEX_PATCH_FILE = re.compile(r"\*\*\* (Add|Update|Delete) File: ([^\n\\]+)")
_CODEX_SCRIPT_KEY = r"tools\.exec_command\(\{{[^}}]*?\b{key}:\s*\"((?:[^\"\\]|\\.)*)\""
_CODEX_EFFECTS: dict[str, Effect] = {
    "exec_command": RUN,
    "write_stdin": RUN,
    "shell": RUN,
    "exec": RUN,
    "view_image": READ,
    "web_search_call": SEARCH,
    "tool_search_call": SEARCH,
}


def codex_head(path: str) -> dict[str, Any]:
    """The `session_meta` payload, the first record, also in a fork (measured, 129 rollouts)."""
    for record in head_records(path, limit=1):
        if record.get("type") == "session_meta" and isinstance(record.get("payload"), dict):
            return record["payload"]
    return {}


def codex_branch(path: str | None, agent_session_id: str | None = None) -> str | None:
    """`session_meta.git.branch`: the branch when the session started; codex does not
    write it again."""
    if not path:
        return None
    try:
        branch = (codex_head(path).get("git") or {}).get("branch")
    except OSError:
        return None
    return branch if isinstance(branch, str) and branch else None


def codex_identity(path: str) -> tuple[str | None, str | None]:
    head = codex_head(path)
    return head.get("id"), head.get("cwd")


def codex_updates(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Messages and calls come from `response_item`s, turn ends from `event_msg`s. The
    `item_completed` turn items repeat them (`UserMessage`, `AgentMessage`) or carry what
    no call names (`CommandExecution`, `FileChange`), so none is read."""
    kind = record.get("type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return []
    if kind == "compacted":
        # The summary is encrypted; `message` was empty in 7 of 7 measured.
        return [compaction_update(payload.get("message") or None)]
    if kind == "event_msg":
        if payload.get("type") == "task_complete":
            return [
                turn_end_update("error" if payload.get("error") else "completed", "task_complete")
            ]
        if payload.get("type") == "turn_aborted":
            return [turn_end_update("interrupted", "turn_aborted")]
        return []
    if kind == "response_item":
        return _codex_item(payload, record.get("ordinal"))
    return []


def _codex_item(payload: dict[str, Any], ordinal: Any) -> list[dict[str, Any]]:
    item = payload.get("type")
    if item == "message":
        return _codex_message(payload)
    if item == "reasoning":
        text = "\n\n".join(
            s["text"]
            for s in payload.get("summary") or []
            if isinstance(s, dict) and isinstance(s.get("text"), str)
        )
        return [text_update("agent_thought_chunk", text)] if text else []
    if item in ("function_call", "custom_tool_call"):
        return [_codex_call(payload)]
    if item in ("function_call_output", "custom_tool_call_output"):
        return [_codex_end(payload.get("call_id"), _codex_output(payload.get("output")))]
    if item == "tool_search_call":
        return [_codex_started(payload.get("call_id"), item, payload.get("arguments"))]
    if item == "tool_search_output":
        names = [t.get("name") or "" for t in payload.get("tools") or [] if isinstance(t, dict)]
        return [_codex_end(payload.get("call_id"), ", ".join(names))]
    if item in ("web_search_call", "image_generation_call"):
        # One record each, no output record and (in older rollouts) no id.
        call_id = payload.get("id") or f"{item}-{ordinal}"
        given = (
            payload.get("action")
            if item == "web_search_call"
            else {"prompt": payload.get("revised_prompt")}
        )
        return [
            _codex_started(call_id, item, given),
            _codex_end(call_id, "", failed=payload.get("status") == "failed"),
        ]
    return []


def codex_live_updates(method: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """An app-server notification as the same updates as the rollout's (`codex_updates`).
    Messages come as deltas, so their items are not read."""
    delta = params.get("delta")
    if method == "item/agentMessage/delta" and delta:
        return [text_update("agent_message_chunk", delta)]
    if method == "item/reasoning/summaryTextDelta" and delta:
        return [text_update("agent_thought_chunk", delta)]
    if method in ("item/started", "item/completed"):
        return _codex_live_item(params.get("item") or {}, method == "item/started")
    return []


def _codex_live_item(item: dict[str, Any], started: bool) -> list[dict[str, Any]]:
    """Keyed by the item id, which an approval request names."""
    kind, item_id = item.get("type"), item.get("id")
    if not item_id:
        return []
    failed = item.get("status") not in ("completed", None)
    if kind == "commandExecution":
        if started:
            return [
                _codex_started(
                    item_id,
                    "exec_command",
                    {"cmd": item.get("command"), "workdir": item.get("cwd")},
                )
            ]
        return [_codex_end(item_id, item.get("aggregatedOutput") or "", failed=failed)]
    if kind == "fileChange":
        if started:
            return [_codex_file_change(item)]
        return [_codex_end(item_id, "", failed=failed)]
    if kind in ("mcpToolCall", "dynamicToolCall"):
        if started:
            name = ".".join(
                filter(None, [item.get("server") or item.get("namespace"), item.get("tool")])
            )
            return [_codex_started(item_id, name, item.get("arguments"))]
        output = item.get("result") or item.get("contentItems") or item.get("error") or ""
        return [
            _codex_end(
                item_id, output if isinstance(output, str) else json.dumps(output), failed=failed
            )
        ]
    if kind == "webSearch":
        if started:
            return [_codex_started(item_id, "web_search_call", {"query": item.get("query")})]
        return [_codex_end(item_id, "")]
    return []


def _codex_file_change(item: dict[str, Any]) -> dict[str, Any]:
    changes = [c for c in item.get("changes") or [] if isinstance(c, dict)]
    kinds = [
        ((c.get("kind") or {}).get("type") if isinstance(c.get("kind"), dict) else c.get("kind"))
        for c in changes
    ]
    return {
        "sessionUpdate": "tool_call",
        "toolCallId": item.get("id"),
        "title": "apply_patch",
        "status": "pending",
        "rawInput": {"changes": changes},
        **_codex_write(
            [k == "add" for k in kinds], [str(c.get("path")) for c in changes if c.get("path")]
        ),
    }


def _codex_write(added: list[bool], paths: list[str]) -> dict[str, Any]:
    """A patch writes a whole file only when it adds every file it names."""
    return {"effect": "write", "write": "whole" if added and all(added) else "part", "paths": paths}


def _codex_end(call_id: Any, output: str, failed: bool = False) -> dict[str, Any]:
    return {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": "failed" if failed else "completed",
        **raw_output_of(output),
    }


def _codex_message(payload: dict[str, Any]) -> list[dict[str, Any]]:
    role = payload.get("role")
    content = [c for c in payload.get("content") or [] if isinstance(c, dict)]
    if role == "assistant":
        return [
            text_update("agent_message_chunk", c["text"])
            for c in content
            if c.get("type") == "output_text" and c.get("text")
        ]
    metadata = (payload.get("internal_chat_message_metadata_passthrough") or {}).get(
        "content_item_metadata"
    )
    marks = [((m or {}).get("provenance") or {}) for m in metadata or []]
    out = []
    for i, block in enumerate(content):
        text = block.get("text")
        if not isinstance(text, str) or not text:
            continue
        mark = marks[i] if i < len(marks) else {}
        if role == "developer":
            # The harness's own instructions are left out; a hook's added text is shown.
            if mark.get("type") == "harness" and mark.get("hook"):
                out.append(said_update(text, "injected"))
        elif role == "user":
            out.append(said_update(text, _codex_source(text, mark, metadata is not None)))
    return out


def _codex_source(text: str, mark: dict[str, Any], marked: bool) -> str:
    if text.startswith(_CODEX_FOLLOW_UP):
        return "follow-up"
    if marked:
        return "human" if mark.get("type") == "user" else "injected"
    return "injected" if text.startswith(_CODEX_INJECTED) else "human"


def _codex_call(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("type") == "function_call":
        try:
            given = json.loads(payload.get("arguments") or "{}")
        except TypeError, ValueError:
            given = {"arguments": payload.get("arguments")}
    else:
        given = {"input": payload.get("input")}
    return _codex_started(payload.get("call_id"), payload.get("name"), given)


def _codex_started(call_id: Any, name: Any, given: Any) -> dict[str, Any]:
    given = given if isinstance(given, dict) else {"input": given}
    effect = effect_of(_CODEX_EFFECTS, name, given)
    code = given.get("input") if name in ("exec", "apply_patch") else None
    if isinstance(code, str):
        written = _CODEX_PATCH_FILE.findall(code)
        if written:
            effect = _codex_write([k == "Add" for k, _ in written], [p.strip() for _, p in written])
        elif name == "exec":
            # Code mode: the shell command is a string in the model's script.
            given = {**given, **_codex_script_command(code)}
    update = {
        "sessionUpdate": "tool_call",
        "toolCallId": call_id,
        "title": name,
        "status": "pending",
        "rawInput": given,
        **effect,
    }
    if isinstance(given.get("workdir"), str) and given["workdir"]:
        update["_meta"] = {"cwd": given["workdir"]}
    return update


def _codex_script_command(code: str) -> dict[str, str]:
    found = {}
    for key in ("cmd", "workdir"):
        match = re.search(_CODEX_SCRIPT_KEY.format(key=key), code)
        if match:
            try:
                found[key] = json.loads(f'"{match.group(1)}"')
            except ValueError:
                continue
    return found


def _codex_output(output: Any) -> str:
    """A string, or a list of `input_text` blocks (measured)."""
    if isinstance(output, list):
        output = "".join(
            b.get("text", "")
            for b in output
            if isinstance(b, dict) and b.get("type") == "input_text"
        )
    return output if isinstance(output, str) else ""


def codex_records(entries: list[Entry]) -> Iterator[Item]:
    """The handoff reader. codex's compaction summary is encrypted, so there is none to start
    from. A fork's entries start with its parent's (the adapter's `read_records`)."""
    calls: list[str] = []
    for r, said_by in entries:
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if r.get("type") != "response_item":
            continue
        kind = p.get("type")
        if kind in ("function_call", "custom_tool_call"):
            calls.append(call_text(p.get("name"), p.get("arguments") or p.get("input")))
            continue
        if calls:
            yield "calls", "; ".join(calls)
            calls = []
        texts = [b.get("text") or "" for b in p.get("content") or [] if isinstance(b, dict)]
        if kind == "message" and p.get("role") == "assistant":
            yield "assistant", "\n".join(t for t in texts if t)
        elif kind == "message" and p.get("role") == "user" and said_by not in NOT_SAID:
            yield "user", "\n".join(t for t in texts if t)
        elif kind in ("function_call_output", "custom_tool_call_output"):
            output = p.get("output")
            yield (
                "result",
                output
                if isinstance(output, str)
                else text_of(
                    [
                        {"type": "text", "text": b.get("text")}
                        for b in output or []
                        if isinstance(b, dict)
                    ]
                ),
            )
    if calls:
        yield "calls", "; ".join(calls)


def turn_model(record: dict[str, Any]) -> ReportedModel | None:
    """The model and effort of a `turn_context` record: one per user turn, at its start."""
    if record.get("type") != "turn_context":
        return None
    context = record.get("payload") or {}
    model, effort = context.get("model"), context.get("effort")
    if not isinstance(model, str) or not model:
        return None
    return ReportedModel(model, effort if isinstance(effort, str) and effort else None)


def settings_model(params: dict[str, Any]) -> ReportedModel | None:
    """The model and effort codex applied to a thread: a clamped effort is the one it runs."""
    settings = params.get("threadSettings")
    if not isinstance(settings, dict):
        return None
    model = settings.get("model")
    if not isinstance(model, str) or not model:
        return None
    effort = settings.get("reasoningEffort")
    return ReportedModel(model, effort if isinstance(effort, str) and effort else None)


def newest_turn_model(path: str) -> ReportedModel | None:
    """The model the session last ran: its newest `turn_context`."""
    for line in lines_backwards(path):
        if b'"turn_context"' not in line:
            continue
        try:
            found = turn_model(json.loads(line))
        except ValueError:
            continue
        if found is not None:
            return found
    return None
