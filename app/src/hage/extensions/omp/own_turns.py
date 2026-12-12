"""The turns omp starts by itself (#231), read from its transcript: ACP shows nothing of them.

omp 17.4.0 (measured 2026-10-17): when a background subagent ends while omp is idle, omp writes
an `async-result` custom message and runs a turn; the turn ends at an assistant `stopReason`.
A result that arrives during that turn joins it, and one that arrives during a prompt's turn
joins the prompt's turn. Each record reaches the file within 0.05 s, a message only when it ends.
"""

from __future__ import annotations

import re
from typing import Any

from hage.agent_api import new_request_id, omp_updates

ACP_STOPS = {"stop": "end_turn", "aborted": "cancelled", "error": "error"}
SHOWN = ("agent_message_chunk", "agent_thought_chunk", "tool_call", "tool_call_update")
_NOTICE = re.compile(r"Background job .+? has \w+\.")


class OwnTurns:
    def __init__(self) -> None:
        # The reader starts when hage holds the agent, which is idle then.
        self.idle = True
        self.request_id: str | None = None

    def feed(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        """The updates to publish for one transcript record."""
        kind = record.get("type")
        if kind == "custom_message" and record.get("customType") == "async-result":
            if not self.idle or self.request_id is not None:
                return []
            self.idle = False
            self.request_id = new_request_id()
            return [
                {
                    "sessionUpdate": "turn_started",
                    "requestId": self.request_id,
                    "from": "agent",
                    "prompt": _prompt(record.get("content")),
                }
            ]
        if kind != "message":
            return []
        message = record.get("message") or {}
        stop = message.get("stopReason")
        recovered = (message.get("retryRecovery") or {}).get("status") == "recovered"
        ended = (
            message.get("role") == "assistant"
            and stop in ACP_STOPS
            and not (stop == "error" and recovered)
        )
        self.idle = ended
        if self.request_id is None:
            return []
        updates = [u for u in omp_updates(record) if u["sessionUpdate"] in SHOWN]
        if ended:
            updates.append(
                {
                    "sessionUpdate": "turn_ended",
                    "requestId": self.request_id,
                    "stopReason": ACP_STOPS[stop],
                }
            )
            self.request_id = None
        return updates


def _prompt(content: Any) -> str:
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    text = content if isinstance(content, str) else ""
    found = _NOTICE.search(text)
    return found.group(0) if found else "A background job ended."
