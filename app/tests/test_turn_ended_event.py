"""What `turn.ended` carries for an extension: the turn's id, its final text and how it
ended, for driven and foreign sessions, once per turn (#490, decided in #256)."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import UTC, datetime

import pytest
from conftest import FakeAdapter, LoopingAdapter, call, running_daemon
from test_drive import until
from test_extension_daemon import no_builtins, probe, seen  # noqa: F401
from test_journal_watch import watched
from test_turn_index import FileAdapter, calls, said, write
from waits import stays

from hage.adapters import transcripts
from hage.adapters.base import Discovered, ProcessHandle
from hage.daemon import SCAN_WAIT
from hage.extensions.pi.hook import PiHook
from hage.turns import FINAL_TEXT_KEPT


def chunk(text):
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def ends(reason="completed", stop=None, at=None):
    end = {"sessionUpdate": "turn_end", "reason": reason}
    if stop is not None:
        end["stopReason"] = stop
    if at is not None:
        end["timestamp"] = datetime.fromtimestamp(at, UTC).isoformat()
    return end


def foreign(tmp_path, adapter=None):
    path = tmp_path / "a.jsonl"
    write(path, said("fix it"), chunk("first"), ends())
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter = adapter or FileAdapter()
    adapter.on_disk = [found]
    adapter.processes = {7: found}
    return adapter, path


async def settle(daemon):
    await daemon.sweep()
    await daemon.turns.drain()


async def turn_events(paths, daemon):
    return [(n, p) for n, p in await seen(paths, daemon) if n.startswith("turn.")]


@pytest.mark.parametrize(
    ("updates", "ended", "stop"),
    [
        ([ends("completed", "end_turn")], "completed", "end_turn"),
        ([ends("interrupted", "aborted")], "interrupted", "aborted"),
        ([ends("error", "error"), said("again")], "error", "error"),
        ([ends("inferred")], "unknown", None),
    ],
)
async def test_a_foreign_turn_end_carries_its_id_text_and_how_it_ended(
    paths, tmp_path, updates, ended, stop
):
    adapter, path = foreign(tmp_path)
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        start = path.stat().st_size
        write(path, said("and test it"), chunk("Look"), calls(), chunk("All "), chunk("done."))
        write(path, *updates)
        await settle(d)
        events = await turn_events(paths, d)
    sid = events[0][1]["sessionId"]
    started = next(p for n, p in events if n == "turn.started")
    end = next(p for n, p in events if n == "turn.ended")
    assert started["turnId"] == end["turnId"] == f"{sid}:{start}"
    assert (end["priorText"], end["finalText"], end["ended"], end["stopReason"], end["late"]) == (
        "Look",
        "All done.",
        ended,
        stop,
        False,
    )


async def test_the_final_text_is_its_last_characters(paths, tmp_path):
    adapter, path = foreign(tmp_path)
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("long"), chunk("a" * FINAL_TEXT_KEPT), chunk("tail"), ends())
        await settle(d)
        end = next(p for n, p in await turn_events(paths, d) if n == "turn.ended")
    assert len(end["finalText"]) == FINAL_TEXT_KEPT and end["finalText"].endswith("atail")


async def test_a_turn_that_ended_while_the_daemon_was_down_is_late(paths, tmp_path):
    adapter, path = foreign(tmp_path)
    handles = [ProcessHandle(7, ("fake",))]
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: handles) as d:
        await settle(d)
    write(path, said("while down"), chunk("did it"), ends(at=time.time() - 5))
    async with running_daemon(paths, adapter, scan=lambda: handles) as d:
        await settle(d)
        write(path, said("now"), chunk("again"), ends())
        await settle(d)
        ends_seen = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
    assert [(e["finalText"], e["late"]) for e in ends_seen] == [
        ("did it", True),
        ("again", False),
    ]


async def test_a_reopened_turn_ends_only_once(paths, tmp_path):
    adapter, path = foreign(tmp_path)
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("go"), chunk("part"), ends("inferred"))
        await settle(d)
        write(path, calls(), chunk("more"), ends("inferred"))
        await settle(d)
        ends_seen = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
    assert len(ends_seen) == 1


def thought(text):
    return {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": text}}


def message_end(message_id):
    return {**ends("completed", "end_turn"), "messageId": message_id}


async def test_an_end_message_read_in_two_parts_is_told_with_its_full_final_text(paths, tmp_path):
    """claude writes one record per content block, each with the end: thinking, then text."""
    adapter, path = foreign(tmp_path)
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("go"), thought("hm"), message_end("m1"))
        await settle(d)
        write(path, chunk("Want me to file it?"), message_end("m1"))
        await settle(d)
        ends_seen = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
    assert ends_seen[-1]["finalText"] == "Want me to file it?"
    assert len({e["turnId"] for e in ends_seen}) == 1


async def test_an_end_message_read_in_one_part_is_told_once(paths, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="hage.daemon")
    adapter, path = foreign(tmp_path)
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("go"), thought("hm"), message_end("m1"))
        write(path, chunk("Want me to file it?"), message_end("m1"))
        await settle(d)
        ends_seen = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
    assert [e["finalText"] for e in ends_seen] == ["Want me to file it?"]
    assert f"turn.ended {ends_seen[0]['turnId']}: final text 19 chars" in caplog.text


class HookedAdapter(FileAdapter):
    hook = PiHook()


async def test_a_turn_end_hook_tells_the_end_before_the_next_sweep(paths, tmp_path):
    adapter, path = foreign(tmp_path, HookedAdapter())
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("go"), chunk("done by hook"), ends("completed", "stop"))
        await call(
            paths,
            "hook.permission",
            {"agent": "fake", "event": "agent_end", "payload": {"sessionId": "a-1"}},
        )
        for _ in range(100):
            by_hook = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
            if by_hook:
                break
            await asyncio.sleep(0.02)
        await settle(d)
        after_sweep = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
    assert [e["finalText"] for e in by_hook] == ["done by hook"]
    assert after_sweep == by_hook


async def test_a_turn_end_hook_before_the_transcript_has_the_end_still_tells_it(paths, tmp_path):
    """claude runs its Stop hook before it writes the turn's last records (measured, 2.1.316)."""
    adapter, path = foreign(tmp_path, HookedAdapter())
    probe(paths)
    async with running_daemon(paths, adapter, scan=lambda: [ProcessHandle(7, ("fake",))]) as d:
        await settle(d)
        write(path, said("go"))
        await call(
            paths,
            "hook.permission",
            {"agent": "fake", "event": "agent_end", "payload": {"sessionId": "a-1"}},
        )
        await asyncio.sleep(0.3)
        write(path, chunk("written after the hook"), ends("completed", "stop"))
        for _ in range(150):
            by_hook = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
            if by_hook:
                break
            await asyncio.sleep(0.02)
    assert [e["finalText"] for e in by_hook] == ["written after the hook"]


async def _driven_end(paths, adapter, finish):
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        agent.emit(chunk("thinking aloud"))
        agent.emit({"sessionUpdate": "tool_call", "toolCallId": "t", "status": "pending"})
        agent.emit(chunk("Final "))
        agent.emit(chunk("answer."))
        await asyncio.sleep(0.02)
        finish(held)
        for _ in range(100):
            if not d.live[sid].turns:
                break
            await asyncio.sleep(0.01)
        return await turn_events(paths, d)


class StoreOnly(FakeAdapter):
    """A chat with no transcript: its store is one JSONL file the test writes."""

    def __init__(self, store) -> None:
        super().__init__()
        self.store = store

    def read_path_for(self, agent_session_id: str) -> str | None:
        return str(self.store) if self.store.exists() else None

    def read_session(self, path, cursor, budget=None):
        return transcripts.read_delta(path, cursor, lambda r: [r], budget)


async def test_an_acp_turn_end_closes_the_turn_of_a_chat_with_no_transcript(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, said("go"), calls())
        held.set_result("end_turn")
        for _ in range(200):
            turns = d.store.turns(sid)
            if turns and turns[-1]["end_offset"] is not None:
                break
            await asyncio.sleep(0.01)
        [turn] = d.store.turns(sid)
        assert turn["end_reason"] == "completed"


async def test_an_acp_turn_end_closes_a_turn_whose_store_appeared_after_a_missed_lookup(
    paths, tmp_path
):
    store = tmp_path / "store.jsonl"
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        # A lookup before the store exists holds a miss for a few seconds.
        await call(paths, "session.activity", {"sessionId": sid, "limit": 5})
        write(store, said("go"), calls())
        held.set_result("end_turn")
        entries = []
        for _ in range(200):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
        assert entries and entries[-1]["endReason"] == "completed"


async def test_an_acp_turn_end_closes_a_turn_whose_store_is_written_after_it(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        held.set_result("end_turn")
        # The end is read from the empty store first; the turn's records come after it.
        await asyncio.sleep(0.3)
        write(store, said("go"), calls())
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
        assert entries and entries[-1]["endReason"] == "completed"


async def test_an_errored_turn_whose_store_lags_is_open_until_its_store_is_read(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        # The records are stamped inside the turn, as the agent writes them while it runs.
        stamp = time.time()
        held.set_exception(RuntimeError("boom"))
        shown = []
        for _ in range(30):
            shown.append(
                (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))["entries"]
            )
            await asyncio.sleep(0.01)
        write(store, *[{**u, "_meta": {"timestamp": stamp}} for u in (said("go"), calls())])
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
    assert not any(e.get("journal") and not e["open"] for page in shown for e in page)
    assert any(e.get("journal") and e["open"] for page in shown for e in page)
    assert [(e["endReason"], e.get("journal")) for e in entries] == [("error", None)]


async def test_an_errored_turn_whose_store_never_lands_is_refused_once_its_end_poll_gives_up(
    paths, tmp_path, monkeypatch
):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        held.set_exception(RuntimeError("boom"))
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and not entries[-1]["open"]:
                break
            await asyncio.sleep(0.01)
    assert [(e["endReason"], e.get("journal")) for e in entries] == [("error", True)]


async def test_a_later_turn_whose_store_lags_its_end_closes_after_an_earlier_turn_closed(
    paths, tmp_path
):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, said("go"), calls())
        held.set_result("end_turn")
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "again", "wait": False})
        await until(lambda: agent.prompts == ["go", "again"], "the prompts")
        held.set_result("end_turn")
        await asyncio.sleep(0.3)
        write(store, said("again"), calls())
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if len(entries) == 2 and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
        assert [e["endReason"] for e in entries] == ["completed", "completed"]


class GatedStoreOnly(StoreOnly):
    """A store whose first read after `read_gate` is set waits until the test releases it. Its
    positions are its size, as a real store's are."""

    def __init__(self, store) -> None:
        super().__init__(store)
        self.read_gate: tuple[threading.Event, threading.Event] | None = None

    def journal_position(self, path: str) -> int:
        return os.path.getsize(path)

    def read_session(self, path, cursor, budget=None):
        if self.read_gate is not None:
            entered, release = self.read_gate
            self.read_gate = None
            entered.set()
            release.wait(10)
        return super().read_session(path, cursor, budget)


async def test_a_newer_turn_read_during_an_end_scan_is_not_closed_by_that_end(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = GatedStoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, said("go"), calls())
        entered, release = threading.Event(), threading.Event()
        adapter.read_gate = (entered, release)
        held.set_result("end_turn")
        assert await asyncio.to_thread(entered.wait, 10)
        newer = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "again", "wait": False})
        await until(lambda: agent.prompts == ["go", "again"], "the prompts")
        write(store, said("again"), calls())
        release.set()
        await asyncio.gather(*list(d._turn_end_scans))
        entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))["entries"]
        assert [e["endReason"] for e in entries] == ["completed", None]
        newer.set_result("end_turn")
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if len(entries) == 2 and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
        assert [e["endReason"] for e in entries] == ["completed", "completed"]


async def activity_until(paths, sid: str, reasons: list) -> list:
    """The session's activity entries once their end reasons are `reasons` (or the last read)."""
    entries = []
    for _ in range(300):
        entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))["entries"]
        if [e["endReason"] for e in entries] == reasons:
            break
        await asyncio.sleep(0.01)
    return entries


@pytest.mark.parametrize(
    "older_first", [True, False], ids=["below-newer-start", "above-newer-start"]
)
async def test_an_errored_turn_whose_records_land_after_a_newer_turn_starts_ends_with_its_error(
    paths, tmp_path, monkeypatch, older_first
):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 5.0)
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = GatedStoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        failed = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "old", "wait": False})
        await until(lambda: agent.prompts == ["old"], "the prompts")
        stamp = time.time()
        entered, release = threading.Event(), threading.Event()
        adapter.read_gate = (entered, release)
        failed.set_exception(RuntimeError("boom"))
        assert await asyncio.to_thread(entered.wait, 10)
        older = [{**u, "_meta": {"timestamp": stamp}} for u in (said("old"), calls())]
        if older_first:
            write(store, *older)
        newer = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new", "wait": False})
        await until(lambda: agent.prompts == ["old", "new"], "the prompts")
        if not older_first:
            write(store, *older)
        release.set()
        entries = await activity_until(paths, sid, ["error"])
        assert [e["endReason"] for e in entries] == ["error"]
        write(store, said("new"), calls())
        await d.turns.scan(sid, adapter, str(store), live=True)
        assert [t["end_reason"] for t in d.store.turns(sid)] == ["error", None]
        newer.set_result("end_turn")
        entries = await activity_until(paths, sid, ["error", "completed"])
        assert [e["endReason"] for e in entries] == ["error", "completed"]


async def test_an_errored_turn_takes_its_own_end_when_a_newer_turn_ends_before_its_records_land(
    paths, tmp_path, monkeypatch
):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 5.0)
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = GatedStoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        failed = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "old", "wait": False})
        await until(lambda: agent.prompts == ["old"], "the prompts")
        stamp = time.time()
        failed.set_exception(RuntimeError("boom"))
        await asyncio.sleep(0.3)
        newer = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new", "wait": False})
        await until(lambda: agent.prompts == ["old", "new"], "the prompts")
        newer.set_result("end_turn")
        await asyncio.sleep(0.3)
        write(store, *[{**u, "_meta": {"timestamp": stamp}} for u in (said("old"), calls())])
        write(store, said("new"), calls())
        entries = await activity_until(paths, sid, ["error", "completed"])
    assert [e["endReason"] for e in entries] == ["error", "completed"]


async def test_a_failed_store_scan_keeps_an_errored_turn_awaited_until_its_deadline(
    paths, tmp_path, monkeypatch
):
    import hage.turns as turns_module

    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 2.0)
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = GatedStoreOnly(store)
    real_scan = turns_module.scan_transcript
    scans = []

    def unreadable_once(*args, **kwargs):
        scans.append(1)
        if len(scans) == 1:
            raise RuntimeError("store unreadable")
        return real_scan(*args, **kwargs)

    monkeypatch.setattr("hage.turns.scan_transcript", unreadable_once)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        failed = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "old", "wait": False})
        await until(lambda: agent.prompts == ["old"], "the prompts")
        failed.set_exception(RuntimeError("boom"))
        await asyncio.sleep(0.3)
        shown = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))["entries"]
        assert [(e.get("journal"), e["open"]) for e in shown] == [(True, True)]
        entries = await activity_until(paths, sid, ["error"])
    assert [e["endReason"] for e in entries] == ["error"]


async def test_a_turn_started_inside_the_end_poll_of_a_refused_turn_is_closed_by_its_own_end(
    paths, tmp_path
):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        refused = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "refused", "wait": False})
        await until(lambda: agent.prompts == ["refused"], "the prompts")
        refused.set_result("refusal")
        await asyncio.sleep(0.3)
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["refused", "go"], "the prompts")
        await asyncio.sleep(0.5)
        write(store, said("go"), calls())
        await asyncio.sleep(0.5)
        held.set_result("end_turn")
        entries = []
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] == "completed":
                break
            await asyncio.sleep(0.01)
        assert entries and entries[-1]["endReason"] == "completed"


def shows_prompt(update: dict, text: str) -> bool:
    """A read update that carries the prompt: a journal turn's start, or a stored user record."""
    return update.get("prompt") == text or (update.get("content") or {}).get("text") == text


@pytest.mark.parametrize("earlier_turn", [False, True], ids=["empty-store", "store-with-a-turn"])
async def test_an_errored_turn_whose_store_lags_is_not_refused_when_a_newer_turn_starts(
    paths, tmp_path, monkeypatch, earlier_turn
):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 5.0)
    store = tmp_path / "store.jsonl"
    store.touch()
    if earlier_turn:
        write(store, said("first"), calls(), ends())
    adapter = StoreOnly(store)
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        failed = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "old", "wait": False})
        await until(lambda: agent.prompts == ["old"], "the prompts")
        stamp = time.time()
        failed.set_exception(RuntimeError("boom"))
        await asyncio.sleep(0.3)
        newer = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new", "wait": False})
        await until(lambda: agent.prompts == ["old", "new"], "the prompts")
        shown_entries, shown_reads = [], []
        for _ in range(20):
            shown_entries.append(
                (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))["entries"]
            )
            shown_reads.append((await call(paths, "session.read", {"sessionId": sid}))["updates"])
            await asyncio.sleep(0.01)
        write(store, *[{**u, "_meta": {"timestamp": stamp}} for u in (said("old"), calls())])
        read = (await call(paths, "session.read", {"sessionId": sid}))["updates"]
        write(store, said("new"), calls())
        newer.set_result("end_turn")
        for _ in range(300):
            entries = (await call(paths, "session.activity", {"sessionId": sid, "limit": 5}))[
                "entries"
            ]
            if entries and entries[-1]["endReason"] is not None:
                break
            await asyncio.sleep(0.01)
    assert not any(e.get("journal") and not e["open"] for page in shown_entries for e in page)
    read_once = [u for page in [*shown_reads, read] for u in page if shows_prompt(u, "old")]
    assert len(read_once) == 1


async def test_a_session_stop_ends_the_store_lookups_of_a_refused_turns_poll(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    adapter = StoreOnly(store)
    looked: list[str] = []
    found = adapter.read_path_for
    adapter.read_path_for = lambda chat: (looked.append(chat), found(chat))[1]
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        refused = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "refused", "wait": False})
        await until(lambda: agent.prompts == ["refused"], "the prompts")
        refused.set_result("refusal")
        await asyncio.sleep(0.3)
        await call(paths, "session.stop", {"sessionId": sid})
        await asyncio.sleep(0.5)
        looked.clear()
        await asyncio.sleep(1.0)
    assert looked == []


async def test_a_store_path_found_once_is_not_looked_for_again_by_a_poll(paths, tmp_path):
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter = StoreOnly(store)
    looked: list[str] = []
    found = adapter.read_path_for
    adapter.read_path_for = lambda chat: (looked.append(chat), found(chat))[1]
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        row = d.store.get(sid)
        assert await asyncio.to_thread(d._read_path_fresh, row) == str(store)
        looked.clear()
        await asyncio.to_thread(d._read_path_fresh, row)
        await asyncio.to_thread(d._read_path_fresh, row)
    assert looked == []


@pytest.mark.parametrize(
    ("finish", "ended", "stop"),
    [
        (lambda f: f.set_result("end_turn"), "completed", "end_turn"),
        (lambda f: f.set_result("cancelled"), "interrupted", "cancelled"),
        (lambda f: f.set_result("max_tokens"), "error", "max_tokens"),
        (lambda f: f.set_result("refusal"), "error", "refusal"),
        (lambda f: f.set_exception(RuntimeError("boom")), "error", None),
        (lambda f: f.cancel(), "interrupted", None),
    ],
)
async def test_a_driven_turn_end_carries_its_id_text_and_how_it_ended(
    paths, adapter, finish, ended, stop
):
    events = await _driven_end(paths, adapter, finish)
    started = next(p for n, p in events if n == "turn.started")
    end = next(p for n, p in events if n == "turn.ended")
    assert started["turnId"] == end["turnId"] and end["turnId"].startswith(end["sessionId"])
    assert (end["priorText"], end["finalText"], end["ended"], end["stopReason"], end["late"]) == (
        "echo:gothinking aloud",
        "Final answer.",
        ended,
        stop,
        False,
    )


class StoreBacked(StoreOnly):
    """A store that writes its own turns, as OpenCode's does: its positions are the store's."""

    def journal_position(self, path: str) -> int:
        return os.path.getsize(path)


def stamped(update):
    return {**update, "_meta": {**update.get("_meta", {}), "timestamp": time.time()}}


def fire(text, record_id):
    return stamped({**said(text, "scheduled"), "_meta": {"recordId": record_id}})


async def _fired_after_a_driven_turn(
    paths, tmp_path, adapter, *, during_the_end_scan=False, history=(), then=None
):
    store = tmp_path / "store.jsonl"
    store.touch()
    write(store, *history)
    adapter.store = store
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, stamped(said("go")), chunk("done"), ends())
        if during_the_end_scan:
            write(store, fire("tick", "msg_aut_1"), chunk("ticked"), ends())
        held.set_result("end_turn")
        await until(lambda: not d.live[sid].turns, "the turn end")
        await settle(d)
        if not during_the_end_scan:
            write(store, fire("tick", "msg_aut_1"), chunk("ticked"), ends())
            await settle(d)
        if then is not None:
            await then(d, sid, store)
        events = await turn_events(paths, d)
        stored = {t["start_offset"]: t for t in d.store.turns(sid)}
    return sid, events, stored


async def test_a_fire_the_store_wrote_in_a_driven_session_is_a_turn_with_its_stored_id(
    paths, tmp_path
):
    sid, events, stored = await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None))
    (fired,) = (t for t in stored.values() if t["source"] == "scheduled")
    assert fired["record_id"] == "msg_aut_1"
    told = [(n, p["turnId"], p["source"]) for n, p in events]
    assert told[2:] == [
        ("turn.started", f"{sid}:{fired['start_offset']}", "scheduled"),
        ("turn.ended", f"{sid}:{fired['start_offset']}", "scheduled"),
    ]


async def test_a_fire_the_driven_turns_end_scan_reads_is_a_turn_too(paths, tmp_path):
    sid, events, stored = await _fired_after_a_driven_turn(
        paths, tmp_path, StoreBacked(None), during_the_end_scan=True
    )
    (fired,) = (t for t in stored.values() if t["source"] == "scheduled")
    told = [(n, p["turnId"]) for n, p in events if p["source"] == "scheduled"]
    assert told == [
        ("turn.started", f"{sid}:{fired['start_offset']}"),
        ("turn.ended", f"{sid}:{fired['start_offset']}"),
    ]


async def test_a_fire_from_before_the_daemon_started_is_history_not_news(paths, tmp_path):
    old = {**fire("early", "msg_aut_0"), "_meta": {"recordId": "msg_aut_0", "timestamp": 1.0}}
    _, events, stored = await _fired_after_a_driven_turn(
        paths, tmp_path, StoreBacked(None), history=(old, chunk("early"), ends())
    )
    assert [t["record_id"] for t in stored.values() if t["source"] == "scheduled"] == [
        "msg_aut_0",
        "msg_aut_1",
    ]
    assert [
        p["turnId"] for n, p in events if n == "turn.started" and p["source"] == "scheduled"
    ] == [f"{events[0][1]['sessionId']}:{max(stored)}"]


async def test_a_fire_that_started_before_the_session_did_is_history_not_news(paths, tmp_path):
    """A fork's first scan reads its parent's fires, which started after the daemon did."""
    copied_at = time.time() + 1800
    copied = {
        **fire("parent fire", "msg_aut_0"),
        "_meta": {"recordId": "msg_aut_0", "timestamp": copied_at},
    }
    store = tmp_path / "store.jsonl"
    write(store, copied, chunk("parent fire"), ends())
    adapter = StoreBacked(store)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        d.store._conn.execute(
            "UPDATE session SET created_at = ? WHERE session_id = ?", (copied_at + 60, sid)
        )
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, stamped(said("go")), chunk("done"), ends())
        held.set_result("end_turn")
        await until(lambda: not d.live[sid].turns, "the turn end")
        await settle(d)
        events = await turn_events(paths, d)
        stored = d.store.turns(sid)
    assert "msg_aut_0" in [t["record_id"] for t in stored]
    assert [p["turnId"] for _, p in events if p["source"] == "scheduled"] == []


async def test_a_driven_prompts_turn_is_told_once_beside_the_fire_the_store_wrote(paths, tmp_path):
    sid, events, _ = await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None))
    driven = [n for n, p in events if p["turnId"] == f"{sid}:0"]
    assert driven == ["turn.started", "turn.ended"]


def _fire_starts(d, sid):
    return [
        e
        for e in d.journal.entries(sid)
        if (e.get("update") or {}).get("sessionUpdate") == "turn_started"
        and e["update"].get("from") == "scheduled"
    ]


async def test_a_fire_the_store_wrote_in_a_driven_session_shows_in_its_conversation(
    paths, tmp_path
):
    replay = []

    async def watch(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the fire in the journal")
        replay.extend(await watched(paths, sid))

    sid, _, stored = await _fired_after_a_driven_turn(
        paths, tmp_path, StoreBacked(None), then=watch
    )
    (fired,) = (t for t in stored.values() if t["source"] == "scheduled")
    updates = [u["update"] for u in replay]
    start = next(i for i, u in enumerate(updates) if u.get("from") == "scheduled")
    assert [u["sessionUpdate"] for u in updates[start:]] == [
        "turn_started",
        "agent_message_chunk",
        "turn_ended",
    ]
    assert updates[start]["prompt"] == "tick"
    assert updates[start + 1]["content"]["text"] == "ticked"
    assert updates[start + 2]["stopReason"] == "end_turn"
    assert replay[start]["transcriptSize"] == fired["start_offset"]


async def test_a_fire_whose_end_is_told_twice_shows_once_in_its_conversation(paths, tmp_path):
    async def tell_again(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the fire in the journal")
        (fired,) = (t for t in d.store.turns(sid) if t["source"] == "scheduled")
        d._transcript_turn(sid, "turn.ended", time.time(), {**fired, "final_text": "again"})
        await stays(lambda: len(_fire_starts(d, sid)) <= 1, 0.1, "one fire in the journal")
        await settle(d)
        assert len(_fire_starts(d, sid)) == 1

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=tell_again)


async def test_a_fire_whose_end_is_told_twice_at_once_shows_once_in_its_conversation(
    paths, tmp_path
):
    """Both tells wait behind a driven turn, so neither has journaled the fire."""

    async def tell_twice(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        write(store, fire("again", "msg_aut_2"), chunk("again"), ends())
        agent = d.live[sid].agent
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        await until(lambda: agent.prompts == ["go", "next"], "the second prompt")
        await settle(d)
        fired = max(d.store.turns(sid), key=lambda t: t["start_offset"])
        d._transcript_turn(sid, "turn.ended", time.time(), fired)
        write(store, stamped(said("next")), chunk("second"), ends())
        held.set_result("end_turn")
        await until(lambda: len(_fire_starts(d, sid)) == 2, "the second fire in the journal")
        await stays(lambda: len(_fire_starts(d, sid)) == 2, 0.1, "two fires in the journal")
        assert [e["update"]["prompt"] for e in _fire_starts(d, sid)] == ["tick", "again"]

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=tell_twice)


async def test_an_errored_fire_shows_once_in_activity_and_in_the_read(paths, tmp_path):
    got = {}

    async def fail_a_fire(d, sid, store):
        write(store, fire("boom", "msg_aut_2"), chunk("partial"), ends("error", "error"))
        write(store, said("after"))
        await settle(d)
        await until(lambda: len(_fire_starts(d, sid)) == 2, "both fires in the journal")
        got["activity"] = await call(paths, "session.activity", {"sessionId": sid, "limit": 20})
        got["read"] = await call(paths, "session.read", {"sessionId": sid})

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=fail_a_fire)
    reasons = [e.get("endReason") for e in got["activity"]["entries"]]
    assert reasons.count("error") == 1, reasons
    texts = [(u.get("content") or {}).get("text") for u in got["read"]["updates"]]
    assert texts.count("partial") == 1, texts


async def test_fires_told_in_one_sweep_show_in_store_order(paths, tmp_path):
    order = []

    async def fire_four_times(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        for name in "abcd":
            write(store, fire(name, f"msg_aut_{name}"), chunk(name.upper()), ends())
        await settle(d)
        await until(lambda: len(_fire_starts(d, sid)) == 5, "five fires in the journal")
        order.extend(e["update"]["prompt"] for e in _fire_starts(d, sid))

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=fire_four_times)
    assert order == ["tick", "a", "b", "c", "d"]


async def test_a_fire_told_while_a_driven_turn_runs_shows_after_that_turn(paths, tmp_path):
    """A fire the store wrote after the prompt's turn began waits for that turn to end."""
    replay = []

    async def prompt_then_tell(d, sid, store):
        agent = d.live[sid].agent
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        await until(lambda: agent.prompts == ["go", "next"], "the second prompt")
        write(store, stamped(said("next")), chunk("second"), ends())
        write(store, fire("tick", "msg_aut_1"), chunk("ticked"), ends())
        await settle(d)
        await stays(lambda: _fire_starts(d, sid) == [], 0.1, "no fire in the journal")
        assert ("turn.ended", "scheduled") in [
            (n, p["source"]) for n, p in await turn_events(paths, d)
        ]
        assert _fire_starts(d, sid) == []
        held.set_result("end_turn")
        await until(lambda: _fire_starts(d, sid), "the fire in the journal")
        replay.extend(await watched(paths, sid))

    adapter = StoreBacked(None)
    store = tmp_path / "store.jsonl"
    store.touch()
    adapter.store = store
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go", "wait": False})
        await until(lambda: agent.prompts == ["go"], "the prompts")
        write(store, stamped(said("go")), chunk("done"), ends())
        held.set_result("end_turn")
        await until(lambda: not d.live[sid].turns, "the turn end")
        await settle(d)
        await prompt_then_tell(d, sid, store)
        events = await turn_events(paths, d)
    kinds_seen = [(u["update"]["sessionUpdate"], u["update"].get("from")) for u in replay]
    fire_start = kinds_seen.index(("turn_started", "scheduled"))
    assert kinds_seen[fire_start:] == [
        ("turn_started", "scheduled"),
        ("agent_message_chunk", None),
        ("turn_ended", None),
    ]
    assert [k for k, _ in kinds_seen[:fire_start]].count("turn_ended") == 2
    ended = [p for n, p in events if n == "turn.ended" and p["source"] != "scheduled"]
    assert ended[-1]["finalText"] == "echo:next"


async def _prompt_from(how, paths, d, sid, text):
    if how == "cli":
        return await call(paths, "session.prompt", {"sessionId": sid, "text": text, "wait": False})
    return await d.extension_prompt(
        sid,
        text,
        extension="agent-messages",
        sender="s_a",
        hop=1,
        if_idle=True,
        wake=False,
        channel=False,
        queue=False,
    )


@pytest.mark.parametrize("how", ["cli", "extension"])
async def test_a_fire_that_ended_before_a_prompt_shows_before_its_turn(paths, tmp_path, how):
    """No sweep has told the fire yet: the prompt's turn must not go into the journal first,
    or a journal trim or a replay from a compaction loses or repeats a turn (#1157)."""
    entries = []

    async def prompt_before_the_sweep(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        write(store, fire("again", "msg_aut_2"), chunk("again"), ends())
        await _prompt_from(how, paths, d, sid, "next")
        write(store, stamped(said("next")), chunk("second"), ends())
        await until(lambda: len(_fire_starts(d, sid)) == 2, "the second fire in the journal")
        entries.extend(d.journal.entries(sid))

    await _fired_after_a_driven_turn(
        paths, tmp_path, StoreBacked(None), then=prompt_before_the_sweep
    )
    starts = [e for e in entries if e["update"].get("sessionUpdate") == "turn_started"]
    assert [s["update"]["prompt"] for s in starts] == ["go", "tick", "again", "next"]
    sizes = [s["transcriptSize"] for s in starts]
    assert sizes == sorted(sizes)


@pytest.mark.parametrize("how", ["cli", "cli-steering", "extension"])
async def test_a_prompt_sent_while_a_fire_runs_waits_for_the_fire_to_end(paths, tmp_path, how):
    """OpenCode tells no fire over ACP, so hage sees the session idle, and OpenCode folds a
    prompt or a steer into the running fire (#1163). The prompt waits for the fire's end, as
    for any turn the agent started by itself, so the journal keeps the store's order."""
    entries, replies, prompts_during, steers, flags = [], [], [], [], []

    async def steer(text):
        steers.append(text)
        return "injected"

    async def prompt_while_the_fire_runs(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        agent = d.live[sid].agent
        if how == "cli-steering":
            agent.can_steer, agent.steer = True, steer
        write(store, fire("again", "msg_aut_2"), chunk("working"))
        replies.append(await _prompt_from(how.removesuffix("-steering"), paths, d, sid, "next"))
        prompts_during.append(list(agent.prompts))
        flags.append(d._turn_flags(d.store.get(sid)))
        write(store, chunk("again done"), ends())
        if how != "extension":
            await until(lambda: agent.prompts == ["go", "next"], "the held prompt")
            write(store, stamped(said("next")), chunk("second"), ends())
        await until(lambda: len(_fire_starts(d, sid)) == 2, "the second fire in the journal")
        await until(lambda: not d.live[sid].in_turn, "the turn end")
        entries.extend(d.journal.entries(sid))

    await _fired_after_a_driven_turn(
        paths, tmp_path, StoreBacked(None), then=prompt_while_the_fire_runs
    )
    assert (prompts_during, steers) == ([["go"]], [])
    assert flags == [{"turn": "running", "duringTurn": "queue", "ownTurn": True}]
    starts = [e for e in entries if e["update"].get("sessionUpdate") == "turn_started"]
    if how != "extension":
        assert replies[0]["sent"] == "queued"
        assert [s["update"]["prompt"] for s in starts] == ["go", "tick", "again", "next"]
        sizes = [s["transcriptSize"] for s in starts]
        assert sizes == sorted(sizes)
    else:
        assert replies[0]["refused"] == "busy"
        assert [s["update"]["prompt"] for s in starts] == ["go", "tick", "again"]


class GateAfterHold(StoreBacked):
    """Reads after `gate_when()` turns true wait on `release`, once."""

    def __init__(self, store) -> None:
        super().__init__(store)
        self.gate_when = lambda: False
        self.entered, self.release = threading.Event(), threading.Event()

    def read_session(self, path, cursor, budget=None):
        if not self.entered.is_set() and self.gate_when():
            self.entered.set()
            self.release.wait(10)
        return super().read_session(path, cursor, budget)


@pytest.mark.parametrize("slow_scan", [True, False])
async def test_two_prompts_held_by_a_fire_keep_their_order(paths, tmp_path, slow_scan):
    adapter = GateAfterHold(None)
    order = []

    async def two_prompts(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        agent = d.live[sid].agent
        write(store, fire("again", "msg_aut_2"), chunk("working"))
        a = await call(paths, "session.prompt", {"sessionId": sid, "text": "A", "wait": False})
        b = await call(paths, "session.prompt", {"sessionId": sid, "text": "B", "wait": False})
        assert (a["sent"], b["sent"]) == ("queued", "queued")
        live = d.live[sid]
        if slow_scan:
            adapter.gate_when = lambda: live.own_turn is None
        write(store, chunk("again done"), ends())
        if slow_scan:
            assert await asyncio.to_thread(adapter.entered.wait, 10)
            await stays(
                lambda: agent.prompts in (["go"], ["go", "A"]),
                SCAN_WAIT + 0.5,
                "the held prompts' order while one scan is slow",
            )
            adapter.release.set()
        await until(lambda: len(agent.prompts) >= 3, "both held prompts")
        order.extend(agent.prompts)

    await _fired_after_a_driven_turn(paths, tmp_path, adapter, then=two_prompts)
    assert order == ["go", "A", "B"]


class FiresOnResume(StoreBacked):
    """The resumed process starts a due fire at once."""

    async def resume_session(self, **kwargs):
        session = await super().resume_session(**kwargs)
        write(self.store, fire("again", "msg_aut_2"), chunk("working"))
        return session


async def test_a_prompt_that_resumes_into_a_running_fire_waits_for_it(paths, tmp_path):
    replies, prompts = [], []

    async def stop_then_resume(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        await call(paths, "session.stop", {"sessionId": sid})
        replies.append(
            await call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        )
        agent = d.live[sid].agent
        prompts.append(list(agent.prompts))
        write(store, chunk("again done"), ends())
        await until(lambda: agent.prompts == ["next"], "the held prompt")

    await _fired_after_a_driven_turn(paths, tmp_path, FiresOnResume(None), then=stop_then_resume)
    assert (replies[0]["sent"], replies[0]["resumed"], prompts) == ("queued", True, [[]])


async def test_a_fire_left_open_by_an_earlier_process_does_not_hold_a_prompt(paths, tmp_path):
    """A killed process leaves its fire open in the store: no end will come for it."""
    replies, prompts = [], []

    async def fire_cut_then_resume(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        write(store, fire("again", "msg_aut_2"), chunk("working"))
        await d.turns.scan(sid, d.adapters["fake"], str(store), live=True)
        await call(paths, "session.stop", {"sessionId": sid})
        replies.append(
            await call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        )
        prompts.append(list(d.live[sid].agent.prompts))

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=fire_cut_then_resume)
    assert (replies[0]["sent"], replies[0]["resumed"]) == ("started", True)
    assert prompts == [["next"]]


async def test_a_fire_that_ended_before_a_prompt_that_resumes_shows_before_its_turn(
    paths, tmp_path
):
    entries = []

    async def stop_fire_resume(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        await call(paths, "session.stop", {"sessionId": sid})
        write(store, fire("again", "msg_aut_2"), chunk("again"), ends())
        sent = await call(
            paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False}
        )
        assert sent["resumed"] is True
        write(store, stamped(said("next")), chunk("second"), ends())
        await until(lambda: len(_fire_starts(d, sid)) == 2, "the second fire in the journal")
        entries.extend(d.journal.entries(sid))

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=stop_fire_resume)
    starts = [e for e in entries if e["update"].get("sessionUpdate") == "turn_started"]
    assert [s["update"]["prompt"] for s in starts] == ["go", "tick", "again", "next"]


class GatedStoreBacked(StoreBacked):
    """A store whose next read waits until the test releases it."""

    def __init__(self, store) -> None:
        super().__init__(store)
        self.read_gate: tuple[threading.Event, threading.Event] | None = None

    def read_session(self, path, cursor, budget=None):
        if self.read_gate is not None:
            entered, release = self.read_gate
            self.read_gate = None
            entered.set()
            release.wait(10)
        return super().read_session(path, cursor, budget)


async def test_a_fire_a_running_scan_reads_shows_before_the_prompt_sent_during_it(paths, tmp_path):
    """The scan tells the fire only after its read; the prompt waits that long."""
    entries = []
    adapter = GatedStoreBacked(None)

    async def prompt_during_a_scan(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        write(store, fire("again", "msg_aut_2"), chunk("again"), ends())
        entered, release = threading.Event(), threading.Event()
        adapter.read_gate = (entered, release)
        scan = asyncio.ensure_future(d.turns.scan(sid, adapter, str(store), live=True))
        assert await asyncio.to_thread(entered.wait, 10)
        seen = asyncio.Event()
        scanning = d.turns.scanning

        def scanning_seen(session_id):
            busy = scanning(session_id)
            if busy:
                seen.set()
            return busy

        d.turns.scanning = scanning_seen
        sent = asyncio.ensure_future(
            call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        )
        await asyncio.wait_for(seen.wait(), 5)
        release.set()
        await scan
        await sent
        write(store, stamped(said("next")), chunk("second"), ends())
        await until(lambda: len(_fire_starts(d, sid)) == 2, "the second fire in the journal")
        entries.extend(d.journal.entries(sid))

    await _fired_after_a_driven_turn(paths, tmp_path, adapter, then=prompt_during_a_scan)
    starts = [e for e in entries if e["update"].get("sessionUpdate") == "turn_started"]
    assert [s["update"]["prompt"] for s in starts] == ["go", "tick", "again", "next"]


async def test_a_prompt_that_waits_for_a_fire_goes_on_when_a_turn_starts(paths, tmp_path):
    """The fire then waits for that turn; the prompt does not."""
    replies = []

    async def wait_then_turn(d, sid, store):
        stuck = asyncio.ensure_future(asyncio.Event().wait())
        d._fire_tasks[sid] = stuck
        scanned = asyncio.Event()
        scan = d.turns.scan

        async def scan_and_mark(*args, **kwargs):
            try:
                return await scan(*args, **kwargs)
            finally:
                scanned.set()

        d.turns.scan = scan_and_mark
        agent = d.live[sid].agent
        held = agent.hold_turn()
        sent = asyncio.ensure_future(
            call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        )
        await asyncio.wait_for(scanned.wait(), 5)
        d._start_turn(d.live[sid], "other", {})
        replies.append(await asyncio.wait_for(sent, 5))
        held.set_result("end_turn")
        stuck.cancel()

    await _fired_after_a_driven_turn(paths, tmp_path, StoreBacked(None), then=wait_then_turn)
    assert replies[0]["sent"] == "queued"


async def test_a_fire_in_a_driven_session_whose_stream_tells_it_is_told_only_by_the_stream(
    paths, tmp_path
):
    class Streaming(LoopingAdapter):
        """A byte transcript: the stream tells a fire, and the scan reads the same file."""

        def read_session(self, path, cursor, budget=None):
            return transcripts.read_delta(path, cursor, lambda r: [r], budget)

    transcript = tmp_path / "t.jsonl"
    adapter = Streaming(transcript)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        scheduled_record = {
            "type": "user",
            "turnOrigin": "scheduled",
            "isMeta": True,
            "promptSource": "system",
            "message": {"role": "user", "content": "tick"},
        }
        write(transcript, {**scheduled_record, **fire("tick", "u-1")}, chunk("ticked"), ends())
        adapter.created[0].emit(chunk("ticked"))
        adapter.created[0].emit(
            {
                "sessionUpdate": "usage_update",
                "used": 9,
                "size": 100,
                "cost": {"amount": 0.01, "currency": "USD"},
            }
        )
        await asyncio.sleep(0.05)
        await settle(d)
        events = await turn_events(paths, d)
        scanned = d.store.turns(next(iter(d.live)))
    assert [t["source"] for t in scanned] == ["scheduled"]
    assert [n for n, _ in events] == ["turn.started", "turn.ended"]


@pytest.mark.parametrize(
    ("slow_scan", "late"), [(True, "cli"), (False, "cli"), (True, "agent message")]
)
async def test_a_prompt_sent_after_the_fire_ends_goes_after_the_held_one(
    paths, tmp_path, slow_scan, late
):
    adapter = GateAfterHold(None)
    order, replies = [], []

    async def send_c(d, sid):
        if late == "cli":
            return await call(
                paths, "session.prompt", {"sessionId": sid, "text": "C", "wait": False}
            )
        return await d.extension_prompt(
            sid,
            "C",
            extension="agent-messages",
            sender="s_a",
            hop=1,
            if_idle=False,
            wake=False,
            channel=False,
            queue=False,
        )

    async def held_then_fresh(d, sid, store):
        await until(lambda: _fire_starts(d, sid), "the first fire in the journal")
        agent = d.live[sid].agent
        write(store, fire("again", "msg_aut_2"), chunk("working"))
        a = await call(paths, "session.prompt", {"sessionId": sid, "text": "A", "wait": False})
        assert a["sent"] == "queued"
        live = d.live[sid]
        if slow_scan:
            adapter.gate_when = lambda: live.own_turn is None
        write(store, chunk("again done"), ends())
        await until(lambda: live.own_turn is None, "the fire end")
        if slow_scan:
            assert await asyncio.to_thread(adapter.entered.wait, 10)
            replies.append(await asyncio.wait_for(send_c(d, sid), 5))
            adapter.release.set()
        else:
            replies.append(
                await call(paths, "session.prompt", {"sessionId": sid, "text": "C", "wait": False})
            )
        await until(lambda: len(agent.prompts) >= 3, "both prompts")
        order.extend(agent.prompts)

    await _fired_after_a_driven_turn(paths, tmp_path, adapter, then=held_then_fresh)
    assert order == ["go", "A", "C"], replies
