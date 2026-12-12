"""The replay scan cache outlasts the kept views of a Conversation tab (#631)."""

from __future__ import annotations

from typing import Any

from hage import daemon as daemon_module
from hage.adapters.base import AgentAdapter, Cursor, ReadResult

SIZE = 1000
OPENED = 6


class Growing(AgentAdapter):
    agent_type = "tortoise"

    def __init__(self) -> None:
        self.end = SIZE
        self.reads: list[tuple[str, int]] = []

    def read_session(self, path: str, cursor: Cursor | None, budget: int | None = None):
        start = cursor.offset if cursor else 0
        self.reads.append((path, start))
        updates: list[dict[str, Any]] = [
            {"sessionUpdate": "agent_message_chunk", "_meta": {"offset": start}}
        ]
        return ReadResult(
            updates=updates,
            cursor=Cursor(offset=self.end, inode=1, size=self.end),
            read_at=0.0,
            activity_at=0.0,
        )


async def test_a_reopen_after_more_sessions_than_the_old_cache_reads_only_appended_bytes(daemon):
    adapter = Growing()
    paths = [f"/t/{n}.jsonl" for n in range(OPENED)]
    assert daemon_module.REPLAY_SCANS >= OPENED
    for path in paths:
        await daemon._replay_scan(adapter, (path, SIZE, False))
    adapter.reads.clear()
    adapter.end = SIZE + 50

    await daemon._replay_scan(adapter, (paths[0], SIZE, False))

    assert adapter.reads == [(paths[0], SIZE)]
