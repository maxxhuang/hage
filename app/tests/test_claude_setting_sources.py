"""A claude adapter can start claude without some of claude's setting sources (#870).

The real-agent tests use it to run claude free of the owner's `~/.claude/settings.json`: its
permission rules, hooks and plugins. claude-agent-acp merges `_meta.claudeCode.options` over its
own options at each session start, `settingSources` included.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from hage.adapters.base import ForkSource
from hage.extensions.claude.adapter import ClaudeAdapter

FAKE = Path(__file__).with_name("fake_claude_acp.py")
# Every start asks for the SDK `result`: the end of a run that sends no cost update.
RESULTS = {"emitRawSDKMessages": [{"type": "result"}]}
STARTS = ("session/new", "session/resume", "session/load")


async def _every_start(adapter: ClaudeAdapter) -> None:
    cwd = str(FAKE.parent)

    def ignore(_event: dict) -> None:
        return None

    starts = [
        adapter.create_session(cwd=cwd, mode="auto", on_update=ignore),
        adapter.resume_session(
            agent_session_id="a1", cwd=cwd, mode="auto", config=None, on_update=ignore
        ),
        adapter.resume_session(
            agent_session_id="a1", cwd=cwd, mode="auto", config=None, on_update=ignore, replay=True
        ),
        adapter.fork_session(
            parent=ForkSource("a1", cwd, str(FAKE.parent / "a1.jsonl")),
            mode="auto",
            on_update=ignore,
        ),
    ]
    for start in starts:
        session = await start
        await session.stop()


def _options(log: Path) -> list[tuple[str, object]]:
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    return [
        (r["method"], ((r["params"].get("_meta") or {}).get("claudeCode")))
        for r in requests
        if r.get("method") in STARTS
    ]


async def test_a_claude_without_user_settings_says_so_at_every_session_start(tmp_path) -> None:
    log = tmp_path / "requests.ndjson"
    adapter = ClaudeAdapter(
        command=sys.executable,
        args=(str(FAKE), f"--log={log}"),
        setting_sources=("project", "local"),
    )
    await _every_start(adapter)
    sources = {**RESULTS, "options": {"settingSources": ["project", "local"]}}
    assert _options(log) == [
        ("session/new", sources),
        ("session/resume", sources),
        ("session/load", sources),
        ("session/resume", sources),
    ]


async def test_a_claude_adapter_leaves_the_setting_sources_to_claude_by_default(tmp_path) -> None:
    log = tmp_path / "requests.ndjson"
    adapter = ClaudeAdapter(command=sys.executable, args=(str(FAKE), f"--log={log}"))
    await _every_start(adapter)
    assert _options(log) == [
        ("session/new", RESULTS),
        ("session/resume", RESULTS),
        ("session/load", RESULTS),
        ("session/resume", RESULTS),
    ]
