"""A turn hage did not prompt, as claude-agent-acp streams it (#300).

A scheduled prompt (a `/loop` or cron wakeup) sends no prompt over ACP; claude writes its user
record, `turnOrigin: "scheduled"`, to the transcript about 2.5 s before the run's first update.
The run ends at the `usage_update` with a cost.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from conftest import FakeAdapter, LoopingAdapter, call, running_daemon
from test_extension_daemon import probe, seen
from test_journal_watch import chunk, kinds, usage, watched

from hage.paths import Paths


def cost(used: int) -> dict:
    return {**usage(used), "cost": {"amount": 0.01, "currency": "USD"}}


def scheduled(text: str) -> dict:
    return {
        "type": "user",
        "turnOrigin": "scheduled",
        "isMeta": True,
        "promptSource": "system",
        "message": {"role": "user", "content": text},
    }


def human(text: str) -> dict:
    return {
        "type": "user",
        "turnOrigin": "human",
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": text},
    }


def write(path: Path, *records: dict) -> int:
    """Where the first record starts."""
    at = path.stat().st_size if path.exists() else 0
    with path.open("a") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")
    return at


async def new_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


async def emit(adapter: FakeAdapter, *updates: dict) -> None:
    for update in updates:
        adapter.created[0].emit(update)
    await asyncio.sleep(0.05)


def starts(replay: list[dict]) -> list[dict]:
    return [u for u in replay if u["update"]["sessionUpdate"] == "turn_started"]


def ends(replay: list[dict]) -> list[dict]:
    return [u["update"] for u in replay if u["update"]["sessionUpdate"] == "turn_ended"]


async def row(paths: Paths, sid: str) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == sid)


async def test_a_scheduled_prompt_is_a_turn_that_reads_its_prompt_and_is_merged_at_its_end(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    write(transcript, human("make a cron"))
    adapter = LoopingAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        at = write(transcript, scheduled("Say PING."))
        await emit(adapter, usage(5), chunk("PI", "m1"), chunk("NG", "m1"), cost(9))
        replay = await watched(paths, sid)

    assert kinds(replay) == [
        "usage_update",
        "turn_started",
        "agent_message_chunk",
        "usage_update",
        "turn_ended",
    ]
    [start] = starts(replay)
    assert start["update"] | {"requestId": None} == {
        "sessionUpdate": "turn_started",
        "requestId": None,
        "from": "scheduled",
        "prompt": "Say PING.",
    }
    # Where the record is, not where the first output came: a cut there keeps the turn.
    assert start["transcriptSize"] == at
    assert replay[2]["update"]["content"]["text"] == "PING"
    assert ends(replay) == [
        {
            "sessionUpdate": "turn_ended",
            "requestId": start["update"]["requestId"],
            "stopReason": "end_turn",
        }
    ]


async def test_a_run_with_no_new_scheduled_prompt_is_a_turn_the_agent_started(
    paths: Paths, tmp_path: Path
) -> None:
    """A background follow-up after a turn ended: no scheduled record, so not scheduled."""
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PING", "m1"), cost(9))
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "run it in the background", "from": "cli"},
        )
        write(transcript, human("run it in the background"))
        await emit(adapter, chunk("The job ended.", "m2"), cost(12))
        replay = await watched(paths, sid)

    assert [(s["update"]["from"], s["update"].get("prompt")) for s in starts(replay)] == [
        ("scheduled", "Say PING."),
        ("cli", "run it in the background"),
        ("agent", None),
    ]
    assert len(ends(replay)) == 3


async def test_a_scheduled_prompts_turn_tells_the_extensions_it_is_scheduled(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript)
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PING", "m1"), cost(9))
        turns = [(n, p["source"]) for n, p in await seen(paths, daemon) if n.startswith("turn.")]
    assert turns == [("turn.started", "scheduled"), ("turn.ended", "scheduled")]


async def test_a_scheduled_prompts_turn_shows_the_session_running(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript, send_during_turn="interrupt")
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PI", "m1"))
        running = await row(paths, sid)
        await emit(adapter, cost(9))
        idle = await row(paths, sid)
    assert (running["turn"], running["duringTurn"], running["ownTurn"]) == (
        "running",
        "interrupt",
        False,
    )
    assert idle["turn"] == "idle"


async def test_a_send_during_a_scheduled_prompts_turn_interrupts_it_and_ends_it_cancelled(
    paths: Paths, tmp_path: Path
) -> None:
    """claude without `_session/steering`: a plain prompt could fold into the run."""
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript, send_during_turn="interrupt")
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PI", "m1"))
        sent = await call(
            paths, "session.prompt", {"sessionId": sid, "text": "stop that", "from": "cli"}
        )
        await emit(adapter, cost(9))
        replay = await watched(paths, sid)

    assert sent["sent"] == "interrupted"
    assert adapter.created[0].cancelled
    first, second = starts(replay)
    assert [(e["requestId"], e.get("stopReason")) for e in ends(replay)] == [
        (first["update"]["requestId"], "cancelled"),
        (second["update"]["requestId"], "end_turn"),
    ]
    assert kinds(replay).index("turn_ended") < kinds(replay).index("turn_started", 1)


async def test_a_cancel_ends_a_scheduled_prompts_turn_and_the_next_run_opens_a_new_one(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PI", "m1"))
        await call(paths, "session.cancel", {"sessionId": sid})
        cancelled = await row(paths, sid)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PING", "m2"), cost(9))
        replay = await watched(paths, sid)

    assert cancelled["turn"] == "idle"
    first, second = starts(replay)
    assert [(e["requestId"], e.get("stopReason")) for e in ends(replay)] == [
        (first["update"]["requestId"], "cancelled"),
        (second["update"]["requestId"], "end_turn"),
    ]


async def test_a_new_scheduled_prompt_ends_a_turn_that_never_got_its_end(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        write(transcript, scheduled("Say PING."))
        await emit(adapter, chunk("PI", "m1"))
        write(transcript, scheduled("Say PONG."))
        await emit(adapter, usage(5), chunk("PONG", "m2"), cost(9))
        replay = await watched(paths, sid)

    first, second = starts(replay)
    assert second["update"]["prompt"] == "Say PONG."
    assert [(e["requestId"], e.get("outcome"), e.get("stopReason")) for e in ends(replay)] == [
        (first["update"]["requestId"], "unknown", None),
        (second["update"]["requestId"], None, "end_turn"),
    ]
    assert kinds(replay)[kinds(replay).index("turn_started", 2) :] == [
        "turn_started",
        "usage_update",
        "agent_message_chunk",
        "usage_update",
        "turn_ended",
    ]


async def test_an_agent_with_no_rule_for_unprompted_turns_journals_no_turn_for_them(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await emit(adapter, chunk("by itself", "m1"))
        replay = await watched(paths, sid)

    assert kinds(replay) == ["agent_message_chunk"]
