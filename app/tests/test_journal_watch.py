"""`session.watch` over the session journal (#181, decided in #179 items 2–7).

A view holds its cursor; the daemon keeps what it saw of each session it drives, across its own
restart and the session's exit, with a marker at each turn's start and end.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import daemon
from hage.adapters.base import Discovered
from hage.daemon import _latest_updates, _within_bytes
from hage.journal import Journal, folded
from hage.paths import Paths


async def watched(paths: Paths, sid: str, **params) -> list[dict]:
    """What a view that does not follow gets: the replay alone."""
    got: list[dict] = []
    await call(
        paths,
        "session.watch",
        {"sessionId": sid, "follow": False, **params},
        on_notification=lambda m, p: got.append(p),
    )
    return got


def kinds(updates: list[dict]) -> list[str]:
    return [u["update"]["sessionUpdate"] for u in updates]


def marker(updates: list[dict], kind: str) -> dict:
    return next(u["update"] for u in updates if u["update"]["sessionUpdate"] == kind)


async def test_a_view_replays_from_its_cursor_after_the_daemon_restarts(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one", "from": "cli"})
        first = await watched(paths, sid)
        cursor = first[-1]["seq"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two", "from": "web"})

    assert kinds(first) == ["turn_started", "agent_message_chunk", "turn_ended"]
    assert marker(first, "turn_started") | {"requestId": None} == {
        "sessionUpdate": "turn_started",
        "requestId": None,
        "from": "cli",
        "prompt": "one",
    }
    assert marker(first, "turn_ended")["stopReason"] == "end_turn"
    assert marker(first, "turn_ended")["requestId"] == marker(first, "turn_started")["requestId"]

    async with running_daemon(paths, FakeAdapter()):
        later = await watched(paths, sid, since=cursor)
    assert [u["update"].get("prompt") for u in later if "prompt" in u["update"]] == ["two"]
    assert marker(later, "turn_started")["from"] == "web"
    assert all(u["seq"] > cursor for u in later)


async def test_a_turn_open_when_the_daemon_stops_ends_with_an_unknown_outcome(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        adapter.created[-1].hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "long", "wait": False})
        for _ in range(100):
            if adapter.created[-1].prompts:
                break
            await asyncio.sleep(0.01)

    async with running_daemon(paths, FakeAdapter()):
        replay = await watched(paths, sid)
    ended = [u["update"] for u in replay if u["update"]["sessionUpdate"] == "turn_ended"]
    assert len(ended) == 1 and ended[0]["outcome"] == "unknown"


async def test_a_live_view_gets_each_update_once_with_its_seq(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        got: list[dict] = []
        watch = asyncio.ensure_future(
            call(
                paths,
                "session.watch",
                {"sessionId": sid},
                on_notification=lambda m, p: got.append(p),
            )
        )
        for _ in range(100):
            if len(got) >= 3:
                break
            await asyncio.sleep(0.01)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        await call(paths, "session.stop", {"sessionId": sid})
        result = await asyncio.wait_for(watch, 2)

    assert result["ended"] is True
    seqs = [u["seq"] for u in got]
    assert seqs == sorted(set(seqs))
    assert kinds(got).count("turn_started") == 2


async def test_no_replay_follows_from_now(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        assert await watched(paths, sid, replay=False) == []


async def test_a_view_can_start_at_the_latest_turn(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        assert await watched(paths, sid, lastTurn=True) == []
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        got = await watched(paths, sid, lastTurn=True)

    assert kinds(got) == ["turn_started", "agent_message_chunk", "turn_ended"]
    assert marker(got, "turn_started")["prompt"] == "two"
    assert all("seq" in u for u in got)


async def test_a_session_from_before_its_journal_replays_the_transcript_first(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    said = {
        "sessionUpdate": "user_message_chunk",
        "content": {"type": "text", "text": "old"},
        "_meta": {"offset": 0},
    }
    adapter.records[str(transcript)] = [said]
    adapter.on_disk.append(
        Discovered(
            agent_session_id="old-1", path=str(transcript), cwd="/tmp", last_activity_at=time.time()
        )
    )
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        # Written after the journal began: the journal has it, the transcript replay must not.
        adapter.records[str(transcript)].append(
            {**said, "content": {"type": "text", "text": "new"}, "_meta": {"offset": 50}}
        )
        replay = await watched(paths, sid)

    assert [u["update"].get("content", {}).get("text") for u in replay][:1] == ["old"]
    assert "seq" not in replay[0]
    assert kinds(replay)[1:] == ["turn_started", "agent_message_chunk", "turn_ended"]


def said(text: str, offset: int) -> dict:
    return {
        "sessionUpdate": "user_message_chunk",
        "content": {"type": "text", "text": text},
        "_meta": {"offset": offset},
    }


def compaction(summary: str | None, offset: int) -> dict:
    update = {"sessionUpdate": "compaction", "_meta": {"offset": offset}}
    if summary is not None:
        update["content"] = {"type": "text", "text": summary}
    return update


async def adopted(paths: Paths, adapter: FakeAdapter, transcript: Path) -> str:
    adapter.on_disk.append(
        Discovered(
            agent_session_id="old-1", path=str(transcript), cwd="/tmp", last_activity_at=time.time()
        )
    )
    await call(paths, "session.discover")
    return (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]["sessionId"]


def text(update: dict) -> str | None:
    return update["update"].get("content", {}).get("text")


async def test_a_view_can_start_at_the_latest_compaction_before_the_journal(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = [
        said("oldest", 0),
        compaction(None, 10),
        compaction("first summary", 12),
        said("old", 20),
        compaction(None, 30),
        compaction("summary", 32),
        said("kept", 40),
    ]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        reply = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fromCompaction": True}
        )
        replay = await watched(paths, sid, fromCompaction=True)
        whole = await watched(paths, sid)

    assert reply["fromCompaction"] is True
    assert [text(u) for u in replay[:3]] == [None, "summary", "kept"]
    assert kinds(replay)[3:] == ["turn_started", "agent_message_chunk", "turn_ended"]
    assert text(whole[0]) == "oldest"


async def test_a_compaction_after_the_journal_began_drops_the_turns_before_it(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = [said("old", 0)]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        transcript.write_text("x" * 70)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        adapter.records[str(transcript)].append(compaction("summary", 75))
        transcript.write_text("x" * 90)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "three"})
        replay = await watched(paths, sid, fromCompaction=True)

    assert text(replay[0]) == "summary"
    assert "seq" not in replay[0]
    assert [
        u["update"]["prompt"] for u in replay if u["update"]["sessionUpdate"] == "turn_started"
    ] == ["two", "three"]


async def test_an_omp_remote_compaction_stub_is_no_place_to_start(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = [
        said("oldest", 0),
        compaction("summary", 10),
        said("old", 20),
        compaction("Remote compaction preserved provider-native history", 30),
        said("kept", 40),
    ]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:3]] == [
        "summary",
        "old",
        "Remote compaction preserved provider-native history",
    ]


async def test_with_no_compaction_the_view_gets_the_whole_history(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = [said("old", 0)]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        reply = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fromCompaction": True}
        )
        replay = await watched(paths, sid, fromCompaction=True)

    assert reply["fromCompaction"] is False
    assert text(replay[0]) == "old"
    assert kinds(replay)[1:] == ["turn_started", "agent_message_chunk", "turn_ended"]


class ReadCounting(FakeAdapter):
    """Keeps the cursor of each read with the replay's budget (the feed and the turn index read
    with their own). `step` caps a read at that many records, as a byte budget caps a real one;
    `pause` slows a read from the start, of `slow` only when it names a file."""

    def __init__(
        self, step: int | None = None, pause: float = 0.0, slow: str | None = None
    ) -> None:
        super().__init__()
        self.reads: list = []
        self.step, self.pause, self.slow = step, pause, slow

    def read_session(self, path: str, cursor, budget: int | None = None):
        if budget == daemon.TRANSCRIPT_REPLAY_BUDGET:
            self.reads.append(cursor)
            if cursor is None and self.slow in (None, path):
                time.sleep(self.pause)
        result = super().read_session(path, cursor, budget)
        if self.step is None or len(result.updates) <= self.step:
            return result
        end = len(self.records[path]) - len(result.updates) + self.step
        return replace(
            result,
            updates=result.updates[: self.step],
            cursor=replace(result.cursor, offset=end),
            truncated=True,
        )

    def whole_reads(self) -> int:
        return sum(cursor is None for cursor in self.reads)


def compacted_history() -> list[dict]:
    return [said("oldest", 0), compaction(None, 10), compaction("summary", 12), said("kept", 40)]


async def test_a_second_open_reads_only_what_the_transcript_gained(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting()
    adapter.records[str(transcript)] = compacted_history()
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        first = await watched(paths, sid, fromCompaction=True)
        whole = adapter.whole_reads()
        again = await watched(paths, sid, fromCompaction=True)

    assert again == first
    assert [text(u) for u in again[:3]] == [None, "summary", "kept"]
    assert adapter.whole_reads() == whole


async def test_a_compaction_written_after_an_open_is_found_on_the_next(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting()
    adapter.records[str(transcript)] = compacted_history()
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        await watched(paths, sid, fromCompaction=True)
        whole = adapter.whole_reads()
        transcript.write_text("x" * 70)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        # claude writes the boundary, then the summary: an open can come between them.
        adapter.records[str(transcript)].append(compaction(None, 72))
        await watched(paths, sid, fromCompaction=True)
        adapter.records[str(transcript)].append(compaction("later summary", 74))
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:2]] == [None, "later summary"]
    assert "seq" not in replay[1]
    assert [
        u["update"]["prompt"] for u in replay if u["update"]["sessionUpdate"] == "turn_started"
    ] == ["two"]
    assert adapter.whole_reads() == whole


async def test_a_rewritten_transcript_is_read_again_from_the_start(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting()
    adapter.records[str(transcript)] = compacted_history()
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        await watched(paths, sid, fromCompaction=True)
        adapter.head_hash = "h1"
        adapter.records[str(transcript)] = [
            said("rewritten", 0),
            compaction("new summary", 5),
            said("after", 8),
        ]
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:2]] == ["new summary", "after"]
    assert kinds(replay)[2:] == ["turn_started", "agent_message_chunk", "turn_ended"]


async def test_two_views_opening_at_once_read_the_transcript_once(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting(pause=0.2)
    adapter.records[str(transcript)] = compacted_history()
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        whole = adapter.whole_reads()
        one, two = await asyncio.gather(
            watched(paths, sid, fromCompaction=True), watched(paths, sid, fromCompaction=True)
        )

    assert one == two
    assert adapter.whole_reads() == whole + 1


async def test_a_slow_first_read_of_one_session_does_not_hold_up_another(
    paths: Paths, tmp_path: Path
) -> None:
    big, small = tmp_path / "big.jsonl", tmp_path / "small.jsonl"
    for transcript in (big, small):
        transcript.write_text("x" * 50)
    adapter = ReadCounting(pause=1.0, slow=str(big))
    for name, transcript in (("big-1", big), ("small-1", small)):
        adapter.records[str(transcript)] = compacted_history()
        adapter.on_disk.append(
            Discovered(
                agent_session_id=name,
                path=str(transcript),
                cwd="/tmp",
                last_activity_at=time.time(),
            )
        )
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        sid = {r["agentSessionId"]: r["sessionId"] for r in rows}
        for name in sid:
            await call(paths, "session.prompt", {"sessionId": sid[name], "text": "new"})
        slow = asyncio.ensure_future(watched(paths, sid["big-1"], fromCompaction=True))
        while not adapter.whole_reads():
            await asyncio.sleep(0.01)
        start = time.monotonic()
        await watched(paths, sid["small-1"], fromCompaction=True)
        took = time.monotonic() - start
        assert not slow.done()
        await slow

    assert took < 0.5


async def test_a_view_that_leaves_during_the_first_read_still_fills_the_cache(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting(pause=0.3)
    adapter.records[str(transcript)] = compacted_history()
    async with running_daemon(paths, adapter) as d:
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        whole = adapter.whole_reads()

        async def send(message: bytes) -> None:
            pass

        left = asyncio.ensure_future(
            d._rpc_session_watch({"sessionId": sid, "follow": False, "fromCompaction": True}, send)
        )
        while adapter.whole_reads() == whole:
            await asyncio.sleep(0.01)
        left.cancel()
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:3]] == [None, "summary", "kept"]
    assert adapter.whole_reads() == whole + 1


async def test_a_full_history_read_stops_at_the_budget(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hage.daemon.TRANSCRIPT_REPLAY_BUDGET", 3)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting(step=3)
    adapter.records[str(transcript)] = [said(f"old {i}", i) for i in range(12)]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        replay = await watched(paths, sid)

    assert [text(u) for u in replay[:3]] == ["old 0", "old 1", "old 2"]
    assert all(cursor is None or cursor.offset < 3 for cursor in adapter.reads)


async def test_a_compaction_past_the_replay_budget_is_found(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hage.daemon.TRANSCRIPT_REPLAY_BUDGET", 3)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting(step=3)
    adapter.records[str(transcript)] = [
        *(said(f"old {i}", i) for i in range(4)),
        compaction(None, 4),
        compaction("late summary", 5),
        said("kept", 6),
    ]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:3]] == [None, "late summary", "kept"]
    assert kinds(replay)[3:] == ["turn_started", "agent_message_chunk", "turn_ended"]


async def test_with_no_compaction_the_replay_stays_within_its_budget(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hage.daemon.TRANSCRIPT_REPLAY_BUDGET", 3)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = ReadCounting(step=3)
    adapter.records[str(transcript)] = [said(f"old {i}", i) for i in range(6)]
    async with running_daemon(paths, adapter):
        sid = await adopted(paths, adapter, transcript)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new"})
        replay = await watched(paths, sid, fromCompaction=True)

    assert [text(u) for u in replay[:3]] == ["old 0", "old 1", "old 2"]
    assert kinds(replay)[3:] == ["turn_started", "agent_message_chunk", "turn_ended"]


async def test_a_forgotten_session_loses_its_journal(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        await call(paths, "session.stop", {"sessionId": sid})
        assert Journal(paths.journals).exists(sid)
        await call(paths, "session.forget", {"sessionId": sid})
    assert not Journal(paths.journals).exists(sid)


async def test_a_pane_session_has_no_journal_to_watch(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = (
            await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "runsIn": "pane"})
        )["sessionId"]
        with pytest.raises(Exception, match="Herdr pane"):
            await watched(paths, sid)


async def test_the_journal_limit_is_a_daemon_setting_in_megabytes(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        assert (await call(paths, "settings.get"))["journalLimitMb"] == 20
        assert (await call(paths, "settings.set", {"journalLimitMb": 0}))["journalLimitMb"] == 0
        for bad in (-1, 1.5, "5", True):
            with pytest.raises(Exception, match="journalLimitMb"):
                await call(paths, "settings.set", {"journalLimitMb": bad})


COMMANDS = [{"name": "review", "description": "Review the branch"}]


def commands(updates: list[dict]) -> list[list[dict]]:
    return [
        u["update"]["availableCommands"]
        for u in updates
        if u["update"]["sessionUpdate"] == "available_commands_update"
    ]


async def test_a_view_gets_the_commands_the_agent_sent_at_its_start(paths: Paths) -> None:
    """claude-agent-acp sends them once, before hage keeps a journal (seen in Toad's `/` list)."""
    adapter = FakeAdapter()
    adapter.commands = COMMANDS
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        assert commands(await watched(paths, sid)) == [COMMANDS]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        assert commands(await watched(paths, sid)) == [COMMANDS]
        await call(paths, "session.stop", {"sessionId": sid})
        adapter.commands = COMMANDS * 2
        await call(paths, "session.resume", {"sessionId": sid})
        assert commands(await watched(paths, sid))[-1] == COMMANDS * 2


async def test_a_view_gets_the_latest_commands_once(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        adapter.created[-1].emit(
            {"sessionUpdate": "available_commands_update", "availableCommands": COMMANDS}
        )
        assert commands(await watched(paths, sid)) == [COMMANDS]


def chunk(text: str, message_id: str) -> dict:
    return {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": text},
        "messageId": message_id,
    }


def usage(used: int) -> dict:
    return {"sessionUpdate": "usage_update", "used": used, "size": 1000}


# As a claude loop run streams, with no turn: hage sent no prompt, so nothing merges it (#298).
LOOP_RUN = [
    chunk("Checking ", "m1"),
    usage(1),
    chunk("the DCs", "m1"),
    chunk(".", "m1"),
    {
        "sessionUpdate": "tool_call",
        "toolCallId": "t1",
        "title": "Terminal",
        "status": "pending",
        "_meta": {"claudeCode": {"toolName": "Bash"}},
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "t1",
        "title": "curl dc",
        "_meta": {"claudeCode": {"toolName": "Bash", "toolResponse": {"stdout": "ok"}}},
    },
    usage(2),
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "t1",
        "status": "completed",
        "_meta": {"claudeCode": {"toolName": "Bash"}},
    },
    chunk("All ", "m2"),
    chunk("fine.", "m2"),
    usage(3),
]


async def loop_runs(paths: Paths, adapter: FakeAdapter, runs: int) -> str:
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    for run in range(runs):
        for update in LOOP_RUN:
            if update.get("toolCallId"):
                update = {**update, "toolCallId": f"t{run}"}
            adapter.created[0].emit(update)
    await asyncio.sleep(0.05)
    return sid


async def test_a_folded_replay_shows_the_same_text_and_tool_states_in_fewer_updates(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await loop_runs(paths, adapter, 1)
        whole = await watched(paths, sid)
        reply = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fold": True}
        )
        replay = await watched(paths, sid, fold=True)

    assert reply["seq"] == whole[-1]["seq"]
    assert kinds(replay) == [
        "agent_message_chunk",
        "tool_call",
        "agent_message_chunk",
        "usage_update",
    ]
    assert [text(u) for u in replay if text(u)] == ["Checking the DCs.", "All fine."]
    tool = replay[1]["update"]
    assert (tool["title"], tool["status"]) == ("curl dc", "completed")
    assert tool["_meta"]["claudeCode"] == {"toolName": "Bash", "toolResponse": {"stdout": "ok"}}
    assert replay[-1]["update"]["used"] == 3
    assert replay[-1]["seq"] == whole[-1]["seq"]


def command_list(*names: str) -> dict:
    return {
        "sessionUpdate": "available_commands_update",
        "availableCommands": [{"name": n, "description": n} for n in names],
    }


async def test_a_folded_replay_sends_only_the_last_command_list(paths: Paths) -> None:
    """A client replaces its command list on each one, and agents send one as often as each
    turn: a replay of 250 updates was 246 lists of 96 KB (#875)."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        for update in (
            command_list("a"),
            chunk("one", "m1"),
            command_list("a", "b"),
            usage(1),
            chunk("two", "m2"),
            command_list("a", "b", "c"),
            chunk("three", "m3"),
        ):
            agent.emit(update)
        await asyncio.sleep(0.05)
        replay = await watched(paths, sid, fold=True)
        limited = await watched(paths, sid, fold=True, limit=3)

    assert kinds(replay) == [
        "agent_message_chunk",
        "usage_update",
        "agent_message_chunk",
        "available_commands_update",
        "agent_message_chunk",
    ]
    listed = marker(replay, "available_commands_update")["availableCommands"]
    assert [c["name"] for c in listed] == ["a", "b", "c"]
    assert [text(u) for u in replay if text(u)] == ["one", "two", "three"]
    assert [text(u) for u in limited if text(u)] == ["two", "three"]


async def test_a_replay_with_a_limit_keeps_the_latest_updates_from_a_place_a_view_can_start(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await loop_runs(paths, adapter, 20)
        reply = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fold": True, "limit": 10}
        )
        replay = await watched(paths, sid, fold=True, limit=10)
        whole = await watched(paths, sid, fold=True)
        small = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fold": True, "limit": 1000}
        )

    assert reply["trimmed"] is True and small["trimmed"] is False
    assert 10 <= len(replay) < len(whole)
    assert replay == whole[-len(replay) :]
    assert kinds(replay)[0] in ("agent_message_chunk", "tool_call")
    started = {
        u["update"]["toolCallId"] for u in replay if u["update"]["sessionUpdate"] == "tool_call"
    }
    assert all(
        u["update"]["toolCallId"] in started
        for u in replay
        if u["update"]["sessionUpdate"] == "tool_call_update"
    )


async def test_a_limit_never_cuts_a_tool_call_from_its_later_updates(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        updates = [
            chunk("before", "m0"),
            {"sessionUpdate": "tool_call", "toolCallId": "bg", "status": "in_progress"},
            *[chunk(f"while {i}", f"m{i + 1}") for i in range(10)],
            {"sessionUpdate": "tool_call_update", "toolCallId": "bg", "status": "completed"},
        ]
        for update in updates:
            adapter.created[0].emit(update)
        await asyncio.sleep(0.05)
        replay = await watched(paths, sid, fold=True, limit=3)

    assert kinds(replay)[0] == "tool_call"
    assert len(replay) == 12


async def test_a_replay_with_a_byte_bound_keeps_the_latest_text_and_stubs_what_does_not_fit(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    big = "x" * 2_000_000
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        for update in [
            chunk("Looking.", "m0"),
            {"sessionUpdate": "tool_call", "toolCallId": "big", "status": "in_progress"},
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "big",
                "status": "completed",
                "content": [{"type": "content", "content": {"type": "text", "text": big}}],
            },
            chunk("Done: all of it.", "m1"),
        ]:
            adapter.created[0].emit(update)
        await asyncio.sleep(0.05)
        reply = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "maxBytes": 65536}
        )
        replay = await watched(paths, sid, maxBytes=65536)

    assert reply["bytesCut"] is True
    assert sum(len(json.dumps(u)) for u in replay) <= 65536
    assert kinds(replay) == [
        "agent_message_chunk",
        "tool_call",
        "tool_call_update",
        "agent_message_chunk",
    ]
    stub = replay[2]
    assert stub["omitted"] is True and stub["update"]["toolCallId"] == "big"
    assert "content" not in stub["update"]
    assert text(replay[-1]) == "Done: all of it."


async def test_a_slow_journal_read_does_not_stall_the_daemon_loop(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        real_load = Journal._load

        def slow_load(self, session_id):
            time.sleep(0.4)
            return real_load(self, session_id)

        monkeypatch.setattr(Journal, "_load", slow_load)
        gaps: list[float] = []
        stop = False

        async def ticker() -> None:
            last = time.perf_counter()
            while not stop:
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        tick = asyncio.ensure_future(ticker())
        for lag in (lambda: watched(paths, sid), lambda: watched(paths, sid, lastTurn=True)):
            await lag()
        stop = True
        await tick

    assert max(gaps) < 0.2


async def test_an_append_during_the_journal_read_reaches_a_following_view_once(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        real_load = Journal._load

        def slow_load(self, session_id):
            found = real_load(self, session_id)
            time.sleep(0.4)
            return found

        monkeypatch.setattr(Journal, "_load", slow_load)
        got: list[dict] = []
        follower = asyncio.ensure_future(
            call(
                paths,
                "session.watch",
                {"sessionId": sid},
                on_notification=lambda m, p: got.append(p),
            )
        )
        await asyncio.sleep(0.15)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        await asyncio.sleep(0.5)
        follower.cancel()

    seqs = [u["seq"] for u in got if "seq" in u]
    assert seqs == list(range(1, len(seqs) + 1))
    assert kinds([u for u in got if "seq" in u]).count("turn_started") == 2


async def test_the_first_attach_after_a_restart_does_not_stall_the_daemon_loop(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running_daemon(paths, FakeAdapter()) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
        d.journal._open.clear()
        real_load = Journal._load

        def slow_load(self, session_id):
            time.sleep(0.4)
            return real_load(self, session_id)

        monkeypatch.setattr(Journal, "_load", slow_load)
        gaps: list[float] = []
        stop = False

        async def ticker() -> None:
            last = time.perf_counter()
            while not stop:
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        tick = asyncio.ensure_future(ticker())
        info = await call(paths, "session.attach", {"sessionId": sid})
        stop = True
        await tick

    assert info["openTurns"] == []
    assert max(gaps) < 0.2


async def test_a_replay_asked_for_timing_says_where_the_daemon_spent_its_time(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await loop_runs(paths, adapter, 3)
        before = time.time()
        plain = await call(
            paths, "session.watch", {"sessionId": sid, "follow": False, "fold": True}
        )
        timed = await call(
            paths,
            "session.watch",
            {"sessionId": sid, "follow": False, "fold": True, "timing": True},
        )

    assert "timing" not in plain
    timing = timed["timing"]
    assert timing["started"] >= before
    assert {"handler", "journal", "transcript", "fold", "encode", "send"} <= timing.keys()
    assert all(ms >= 0 for name, ms in timing.items() if name not in ("started", "bytes"))
    assert timing["encode"] > 0 and "send" in timing
    assert timing["bytes"] > 0


async def test_the_pure_replay_steps_run_off_the_loop(paths: Paths, monkeypatch) -> None:
    """The fold of a replay runs on the replay's own thread, not on the daemon loop (#810)."""
    adapter = FakeAdapter()
    ran_on: list[int] = []
    folding = daemon.folded

    def recording(entries):
        ran_on.append(threading.get_ident())
        return folding(entries)

    monkeypatch.setattr(daemon, "folded", recording)
    async with running_daemon(paths, adapter):
        sid = await loop_runs(paths, adapter, 2)
        loop = threading.get_ident()
        replay = await watched(paths, sid, fold=True)

    assert replay and ran_on
    assert loop not in ran_on


def _replay_before_the_steps_moved(
    session_id: str,
    prefix: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    commands: dict[str, Any] | None,
    *,
    fold: bool,
    limit: int,
    max_bytes: int,
    turn_identity: bool,
) -> tuple[list[dict[str, Any]], bool, bool]:
    """The replay's updates as `session.watch` built them at 32f79ba9, before the replay steps
    moved to `_replay_frames` (#810). The reference the new path must match."""
    updates = [daemon._without_seed(u) for u in prefix + (folded(entries) if fold else entries)]
    trimmed = bytes_cut = False
    if limit:
        kept = _latest_updates(updates, limit)
        if turn_identity and kept and len(kept) < len(updates):
            for index in range(len(updates) - len(kept) - 1, -1, -1):
                previous = updates[index]
                body = previous.get("update") or {}
                if body.get("sessionUpdate") == "turn_started":
                    start = previous.get("transcriptSize")
                    start = body.get("requestId") if start is None else start
                elif (
                    body.get("sessionUpdate") == "user_message_chunk"
                    and (body.get("provenance") or "human") in daemon.STARTS
                ):
                    start = (body.get("_meta") or {}).get("offset")
                else:
                    continue
                if start is None:
                    continue
                kept[0] = {**kept[0], "turnIdentity": daemon.turn_id(session_id, start)}
                break
        trimmed, updates = len(kept) < len(updates), kept
    if max_bytes:
        updates, bytes_cut = _within_bytes(updates, max_bytes)
    if commands is not None and not any(daemon._is_commands(e) for e in updates):
        updates = [*updates, commands]
    return updates, trimmed, bytes_cut


@pytest.mark.parametrize("source", ["journal", "adopted"])
async def test_the_replay_matches_the_one_before_the_steps_moved_off_the_loop(
    paths: Paths, tmp_path: Path, source: str
) -> None:
    """Every combination of the replay's options gives the frames, flags and turn identity of
    the replay before the steps moved off the loop (#810)."""
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = compacted_history()
    turn_identity_seen = False
    got: list[dict[str, Any]] = []
    async with running_daemon(paths, adapter) as d:
        if source == "adopted":
            sid = await adopted(paths, adapter, transcript)
        else:
            sid = await loop_runs(paths, adapter, 4)
        for text in ("first", "second"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text})
        row = d.store.resolve(sid)
        commands = d.live[sid].commands if sid in d.live else None
        for fold, limit, max_bytes, turn, compact in itertools.product(
            [False, True], [0, 5], [0, 700], [False, True], [False, True]
        ):
            replay = d.journal.replay(sid, 0, False)
            prefix, entries, _ = await d._transcript_before(
                row, replay.transcript_size, replay.entries, from_compaction=compact
            )
            expected, trimmed, bytes_cut = _replay_before_the_steps_moved(
                sid,
                prefix,
                entries,
                commands,
                fold=fold,
                limit=limit,
                max_bytes=max_bytes,
                turn_identity=turn,
            )
            got.clear()
            reply = await call(
                paths,
                "session.watch",
                {
                    "sessionId": sid,
                    "follow": False,
                    "fold": fold,
                    "limit": limit,
                    "maxBytes": max_bytes,
                    "turnIdentity": turn,
                    "fromCompaction": compact,
                },
                on_notification=lambda _m, p: got.append(p),
            )
            assert got == expected, (fold, limit, max_bytes, turn, compact)
            assert reply["trimmed"] is trimmed
            assert reply.get("bytesCut", False) is bytes_cut
            turn_identity_seen |= any("turnIdentity" in u for u in got)
    assert turn_identity_seen
