"""A resumed claude shows its own runs before any prompt (#547).

`fake_claude_acp.py` holds back what claude does until the first `session/prompt`, as
claude-agent-acp 0.89.1 to 0.106.0 do after `session/load` and `session/resume`."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

import pytest

from hage.extensions.claude.adapter import ClaudeAdapter

FAKE = Path(__file__).with_name("fake_claude_acp.py")


def _text(update: dict) -> str:
    content = update.get("content") or {}
    return content.get("text", "") if update.get("sessionUpdate") == "agent_message_chunk" else ""


async def _resume(updates: list[dict], replay: bool, *options: str, on_permission=None):
    adapter = ClaudeAdapter(command=sys.executable, args=(str(FAKE), *options))
    return await adapter.resume_session(
        agent_session_id="a1",
        cwd=str(FAKE.parent),
        mode="auto",
        config=None,
        on_update=lambda e: updates.append(e["update"]),
        replay=replay,
        on_permission=on_permission,
    )


async def _until_text(updates: list[dict], words: str) -> None:
    async with asyncio.timeout(5):
        while not any(_text(u) == words for u in updates):
            await asyncio.sleep(0.05)


async def _until_ping(updates: list[dict]) -> None:
    await _until_text(updates, "PING")


def _shown(updates: list[dict]) -> str:
    return "".join(_text(u) for u in updates)


@pytest.mark.parametrize("replay", [False, True])
async def test_a_loop_run_after_a_resume_shows_with_no_prompt(replay) -> None:
    updates: list[dict] = []
    session = await _resume(updates, replay)
    try:
        await _until_ping(updates)
    finally:
        await session.stop()


async def test_what_starts_the_stream_is_not_shown(tmp_path) -> None:
    log = tmp_path / "requests.ndjson"
    updates: list[dict] = []
    session = await _resume(updates, False, f"--log={log}")
    try:
        await _until_ping(updates)
        await asyncio.sleep(0.2)
    finally:
        await session.stop()
    prompts = [
        r["params"]["prompt"]
        for r in map(json.loads, log.read_text().splitlines())
        if r.get("method") == "session/prompt"
    ]
    assert prompts == [[{"type": "text", "text": "/context"}]]
    assert not any("Context Usage" in _text(u) for u in updates)
    costs = [u for u in updates if u.get("sessionUpdate") == "usage_update" and "cost" in u]
    assert costs == [
        {
            "sessionUpdate": "usage_update",
            "used": 100,
            "size": 1000,
            "cost": {"amount": 0.01, "currency": "USD"},
        }
    ]


@pytest.mark.parametrize("how", ["split", "late"])
async def test_no_part_of_what_starts_the_stream_is_shown(how) -> None:
    updates: list[dict] = []
    session = await _resume(updates, False, f"--context={how}")
    try:
        await _until_ping(updates)
        await asyncio.sleep(0.8)
    finally:
        await session.stop()
    assert "Context Usage" not in _shown(updates)
    assert "Tokens" not in _shown(updates)


@pytest.mark.parametrize("how", ["answer", "fail"])
async def test_a_context_the_user_sends_is_shown(how) -> None:
    updates: list[dict] = []
    session = await _resume(updates, False, f"--context={how}")
    try:
        await _until_ping(updates)
        assert await session.prompt("/context") == "end_turn"
    finally:
        await session.stop()
    assert "## Context Usage" in _shown(updates)


async def test_a_prompt_sent_while_the_stream_starts_is_answered_after_it() -> None:
    updates: list[dict] = []
    session = await _resume(updates, False)
    try:
        assert await session.prompt("hi") == "end_turn"
        await _until_ping(updates)
    finally:
        await session.stop()
    assert "echo hi" in _shown(updates)
    assert "Context Usage" not in _shown(updates)


async def test_a_stop_before_the_stream_starts_logs_no_warning(caplog) -> None:
    updates: list[dict] = []
    session = await _resume(updates, False, "--context=never")
    await asyncio.sleep(0.2)
    await session.stop()
    await asyncio.sleep(0.1)
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


async def test_after_an_ask_answered_between_prompts_the_next_output_shows_at_once() -> None:
    asked: list[dict] = []

    async def allow(tool_call: dict, options: list[dict]) -> str:
        asked.append(tool_call)
        return "allow"

    updates: list[dict] = []
    session = await _resume(updates, False, "--ask", on_permission=allow)
    try:
        await _until_text(updates, "AFTER ASK")
    finally:
        await session.stop()
    assert [a["title"] for a in asked] == ["Read a file"]
