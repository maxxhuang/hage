"""The recent text a Conversation tab shows while its Toad view loads (#562).

Policy: the last run of assistant text in the session's latest updates (the text after its
last tool call), with the prompt that came before it. It can be a reply still in progress,
and it is never the whole conversation.
"""

from __future__ import annotations

from typing import Any

MAX_TEXT = 4000  # characters of the assistant text, its end
MAX_PROMPT = 400  # characters of the prompt, its start

# Updates that end a run of assistant text: the next text is a new run.
_BREAKS = frozenset(
    {"turn_started", "turn_ended", "user_message_chunk", "tool_call", "tool_call_update"}
)


def _text(update: dict[str, Any]) -> str:
    content = update.get("content")
    if isinstance(content, dict) and content.get("type") == "text":
        return str(content.get("text") or "")
    return ""


def recent(entries: list[Any]) -> dict[str, Any] | None:
    """`{text, cut, prompt, working}` from watch entries, or None with no assistant text.
    `cut`: the start of the text is not shown. `working`: a turn started after the last end."""
    run: list[str] = []
    in_run = False
    prompt: str | None = None
    run_prompt: str | None = None
    working = False
    for entry in entries:
        update = entry.get("update") if isinstance(entry, dict) else None
        if not isinstance(update, dict):
            continue
        kind = update.get("sessionUpdate")
        if entry.get("omitted"):
            in_run = False
            continue
        if kind == "agent_message_chunk":
            text = _text(update)
            if not text:
                continue
            if not in_run:
                run, run_prompt, in_run = [], prompt, True
            run.append(text)
            continue
        if kind in _BREAKS:
            in_run = False
        if kind == "turn_started":
            prompt, working = (update.get("prompt") or None), True
        elif kind == "user_message_chunk":
            prompt = _text(update) or prompt
        elif kind == "turn_ended":
            working = False
    text = "".join(run)
    if not text.strip():
        return None
    if run_prompt and len(run_prompt) > MAX_PROMPT:
        run_prompt = run_prompt[:MAX_PROMPT] + "…"
    return {
        "text": text[-MAX_TEXT:],
        "cut": len(text) > MAX_TEXT,
        "prompt": run_prompt,
        "working": working,
    }
