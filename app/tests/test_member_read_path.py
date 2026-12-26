from __future__ import annotations

import asyncio
import os
import threading
import time
from contextvars import ContextVar
from pathlib import Path

from conftest import FakeAdapter, builtin, call, running_daemon
from test_drive import Refusing, refusal_decided, refused_first_turn
from test_reclaim_rpc import inventory

from hage.adapters.base import Discovered
from hage.daemon import _stat_key, _written_of
from hage.extension_api import store_file
from hage.extensions.cursor.adapter import CursorAdapter
from hage.paths import Paths

ASSISTANT_TEXT = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}


def member(store: Path, key: str = "ses_a") -> str:
    return f"{store}/{key}"


def test_the_file_to_stat_is_the_store_for_a_member_path_and_the_path_otherwise(tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    transcript = tmp_path / "chat" / "transcript.jsonl"
    transcript.parent.mkdir()
    transcript.write_text("{}\n")
    assert store_file(member(store)) == str(store)
    assert store_file(str(transcript)) == str(transcript)
    assert store_file(str(tmp_path / "gone" / "x")) == str(tmp_path / "gone" / "x")


async def test_a_member_branch_is_read_again_when_its_session_moves_and_a_plain_one_at_each_write(
    paths: Paths, tmp_path
):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    transcript = tmp_path / "plain.jsonl"
    transcript.write_text("{}\n")
    read_paths = {"ses_a": member(store, "ses_a"), "ses_b": member(store, "ses_b")}
    adapter = FakeAdapter()
    adapter.read_path_for = read_paths.get
    reads: list[str] = []
    adapter.branch = lambda path, key: (reads.append(key), "main")[1]
    async with running_daemon(paths, adapter) as d:
        for key, path in (*read_paths.items(), ("plain", str(transcript))):
            d.store.adopt(
                session_id=f"s_{key}",
                agent_type="fake",
                agent_session_id=key,
                cwd="/tmp",
                transcript_path=None if key in read_paths else path,
                last_activity_at=1.0,
                discovered_at=time.time(),
            )
        await call(paths, "session.list", {"tempCwd": "show"})
        assert sorted(set(reads)) == ["plain", "ses_a", "ses_b"]
        reads.clear()
        store.write_bytes(b"store, written by ses_b")
        (tmp_path / "store.db-wal").write_bytes(b"new writes")
        d.store.set_activity("s_ses_b", 2.0)
        await call(paths, "session.list", {"tempCwd": "show"})
        assert sorted(set(reads)) == ["ses_b"]
        for write in (
            lambda: transcript.write_text("{}\n{}\n"),
            lambda: (tmp_path / "plain.jsonl-wal").write_bytes(b"new writes"),
        ):
            reads.clear()
            write()
            await call(paths, "session.list", {"tempCwd": "show"})
            assert sorted(set(reads)) == ["plain"]


def test_a_member_path_of_a_store_that_is_not_there_has_no_key(tmp_path):
    assert _stat_key(member(tmp_path / "store.db"), 1.0) is None


def test_a_write_to_a_store_changes_the_prose_and_inferred_snapshots_of_a_session_by_its_activity(
    tmp_path,
):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    prose_ext, inferred_ext = builtin("prose"), builtin("inferred")
    path = member(store)
    before = (prose_ext._seen(path, 1.0), inferred_ext._seen(path, 1.0))
    assert before[0] is not None
    store.write_bytes(b"store, written by another session")
    (tmp_path / "store.db-wal").write_bytes(b"new writes")
    assert (prose_ext._seen(path, 1.0), inferred_ext._seen(path, 1.0)) == before
    assert prose_ext._seen(path, 2.0) != before[0]
    assert inferred_ext._seen(path, 2.0) != before[1]


async def test_a_member_path_is_found_once_and_kept(paths: Paths, tmp_path, monkeypatch):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = Refusing()
    looked: list[str] = []
    # The inferred extension reads an adopted row from its own thread; count only this test's reads.
    mine: ContextVar[bool] = ContextVar("mine", default=False)
    adapter.read_path_for = lambda key: (mine.get() and looked.append(key), member(store, key))[1]
    async with running_daemon(paths, adapter) as d:
        session_list = d._rpc_session_list

        async def listing(params: dict, send: object) -> dict:
            token = mine.set(True)
            try:
                return await session_list(params, send)
            finally:
                mine.reset(token)

        monkeypatch.setattr(d, "_rpc_session_list", listing)
        d.store.adopt(
            session_id="s_m",
            agent_type="fake",
            agent_session_id="ses_a",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        mine.set(True)
        row = d.store.get("s_m")
        assert [
            await asyncio.to_thread(d._read_path, row),
            await asyncio.to_thread(d._read_path, row),
        ] == [member(store)] * 2
        listed = await call(paths, "session.list", {"ids": ["s_m"]})
    # Empty when the extension found the path first.
    assert looked in ([], ["ses_a"])
    assert listed["sessions"][0]["transcript"] == member(store)


async def test_a_store_of_no_bytes_is_the_journal_record_for_its_member_path(
    paths: Paths, tmp_path, monkeypatch
):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    store = tmp_path / "store.db"
    store.write_bytes(b"")
    adapter = Refusing()
    adapter.read_path_for = lambda key: member(store, key)
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await refusal_decided(paths, sid)
        read = await call(paths, "session.read", {"sessionId": sid})
    assert read["journal"] is True


async def test_a_store_with_bytes_is_read_for_its_member_path(paths: Paths, tmp_path, monkeypatch):
    monkeypatch.setattr("hage.daemon.TURN_END_WAIT", 0.5)
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = Refusing()
    adapter.read_path_for = lambda key: member(store, key)
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        adapter.records[member(store, adapter.created[-1].agent_session_id)] = [ASSISTANT_TEXT]
        await refusal_decided(paths, sid)
        read = await call(paths, "session.read", {"sessionId": sid})
    assert read["journal"] is False
    assert [u["content"]["text"] for u in read["updates"] if "content" in u] == ["hi"]


async def test_a_session_whose_store_was_written_after_it_stopped_is_continued_elsewhere(
    paths: Paths, tmp_path
):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = Refusing()
    adapter.read_path_for = lambda key: member(store, key)
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_m",
            agent_type="fake",
            agent_session_id="ses_a",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        stopped_at = time.time() - 600
        d.store.set_interrupted("s_m", {"at": stopped_at, "turnCut": False})
        row = d.store.get("s_m")
        assert await asyncio.to_thread(d._written_after_stop, [row]) == ["s_m"]
        d.store.set_interrupted("s_m", {"at": time.time() + 600, "turnCut": False})
        assert await asyncio.to_thread(d._written_after_stop, [d.store.get("s_m")]) == []


def test_written_of_gives_no_time_for_a_file_that_is_gone(tmp_path):
    assert _written_of(FakeAdapter(), str(tmp_path / "gone.jsonl")) == {
        "writtenAt": None,
        "busy": False,
    }


def test_written_of_gives_no_time_for_a_member_the_store_does_not_hold(tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = FakeAdapter()
    adapter.member_written_at = lambda path: None
    assert _written_of(adapter, member(store, "ses_gone")) == {"writtenAt": None, "busy": False}


async def test_a_cursor_write_inside_the_acp_linger_is_still_the_stops(paths: Paths, tmp_path):
    """The cursor acp exits 2.15 to 2.23 s after its stop and may write its store until then. A
    write 4.5 s after the mark is inside that linger plus the grace, so the mark stays."""
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    wal = tmp_path / "store.db-wal"
    wal.write_bytes(b"writes")
    stopped_at = time.time() - 600
    os.utime(store, (stopped_at, stopped_at))
    os.utime(wal, (stopped_at + 4.5, stopped_at + 4.5))
    async with running_daemon(paths, FakeAdapter(), adapters={"cursor": CursorAdapter()}) as d:
        d.store.adopt(
            session_id="s_c",
            agent_type="cursor",
            agent_session_id="chat_c",
            cwd="/tmp",
            transcript_path=str(store),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.store.set_interrupted("s_c", {"at": stopped_at, "turnCut": False})
        await d._continued_elsewhere()
        assert d.store.get("s_c").interrupted is not None


async def test_an_on_disk_session_with_no_path_is_read_at_its_member_path(paths: Paths, tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = FakeAdapter()
    adapter.inventory_sessions = lambda: iter([Discovered("ses_a", None, "/work/example", 1.0)])
    adapter.read_path_for = lambda key: member(store, key)
    adapter.records[member(store)] = [ASSISTANT_TEXT]
    async with running_daemon(paths, adapter) as d:
        await inventory(paths)
        read = await d._disk_read("fake", "ses_a", None, 10_000)
    assert read["path"] == member(store)
    assert [m["text"] for m in read["messages"]] == ["hi"]


async def test_the_store_lookup_of_an_on_disk_read_runs_off_the_loop(paths: Paths, tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = FakeAdapter()
    adapter.inventory_sessions = lambda: iter([Discovered("ses_a", None, "/work/example", 1.0)])
    looked_on: list[int] = []

    def read_path_for(key: str) -> str:
        looked_on.append(threading.get_ident())
        return member(store, key)

    adapter.read_path_for = read_path_for
    adapter.records[member(store)] = [ASSISTANT_TEXT]
    async with running_daemon(paths, adapter) as d:
        await inventory(paths)
        read = await d._disk_read("fake", "ses_a", None, 10_000)
    assert read["path"] == member(store)
    assert looked_on and threading.get_ident() not in looked_on


async def test_a_member_the_store_does_not_hold_keeps_its_stop_mark(paths: Paths, tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    adapter = Refusing()
    adapter.read_path_for = lambda key: member(store, key)
    adapter.member_written_at = lambda path: None
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_m",
            agent_type="fake",
            agent_session_id="ses_gone",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.store.set_interrupted("s_m", {"at": time.time() - 600, "turnCut": False})
        assert await asyncio.to_thread(d._written_after_stop, [d.store.get("s_m")]) == []
