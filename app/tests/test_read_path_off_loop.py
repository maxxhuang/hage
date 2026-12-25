"""Seam: a store-only session's file lookup (`read_path_for`, `transcript_for`) made by the
message feed run, and by extension reads of sessions, resolve and transcripts (concern 30)."""

from __future__ import annotations

import threading
import time

import pytest
from conftest import FakeAdapter, call, running_daemon
from opencode_rig import until
from test_drive import Refusing, refused_first_turn, turn_end_work_done
from test_extension_daemon import probe
from test_message_feed import extractor

from hage import daemon as daemon_module
from hage import extension_host


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


async def test_the_message_feed_looks_for_a_store_only_session_off_the_loop(paths, tmp_path):
    extractor(paths)
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = Refusing()
    loop = threading.get_ident()
    looks: list[int] = []

    def looking(chat: str) -> str:
        looks.append(threading.get_ident())
        return str(store)

    adapter.read_path_for = looking
    adapter.transcript_for = looking
    async with running_daemon(paths, adapter) as d:
        sid = await refused_first_turn(paths, adapter, d)
        await turn_end_work_done(d)
        cursor = d.store.feed_cursor("probe.seen", sid)
    assert cursor is not None, "the message feed ran on the session"
    assert looks, "the message feed looked for the session's store"
    assert loop not in looks


async def test_extension_reads_of_a_store_only_session_look_off_the_loop(paths, tmp_path):
    probe(paths)
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    loop = threading.get_ident()
    looks: list[int] = []

    def looking(chat: str) -> str:
        looks.append(threading.get_ident())
        return str(store)

    adapter.read_path_for = looking
    adapter.records[str(store)] = [
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hello"}}
    ]
    async with running_daemon(paths, adapter) as d:
        sid = "s_chat"
        d.store.adopt(
            session_id=sid,
            agent_type="fake",
            agent_session_id="chat-1",
            cwd="/w",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d._read_paths.clear()
        looks.clear()
        form = await call(paths, "ext.probe.session", {"id": sid})
        found = await call(paths, "ext.probe.resolve", {"handle": sid})
        tail = await call(paths, "ext.probe.tail", {"id": sid})
    assert form["transcript"] == str(store)
    assert found["id"] == sid
    assert tail["updates"][0]["content"]["text"] == "hello"
    assert looks, "the extension reads looked for the session's file"
    assert loop not in looks


async def test_a_restart_finds_the_file_of_each_session_off_the_loop(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    loop = threading.get_ident()
    looks: list[int] = []

    def looking(chat: str) -> str:
        looks.append(threading.get_ident())
        return str(store)

    adapter.read_path_for = looking
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_chat",
            agent_type="fake",
            agent_session_id="chat-1",
            cwd="/w",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
    looks.clear()
    async with running_daemon(paths, adapter) as d:
        row = d.store.get("s_chat")
        await until(lambda: d._read_path(row, look=False), "the start to find the file")
        found = d._read_path(row)
    assert found == str(store)
    assert looks, "the start looked for the session's file"
    assert loop not in looks


async def test_a_held_read_path_is_checked_off_the_loop(paths, tmp_path, monkeypatch):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    loop = threading.get_ident()
    checked: list[int] = []
    real_store_file = daemon_module.store_file

    def checking(path: str) -> str:
        if path == str(store):
            checked.append(threading.get_ident())
        return real_store_file(path)

    monkeypatch.setattr(daemon_module, "store_file", checking)
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_chat",
            agent_type="fake",
            agent_session_id="chat-1",
            cwd="/w",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        row = d.store.get("s_chat")
        await d._warm_read_paths([row])
        checked.clear()
        found = d._read_path(row, look=False)
    assert found == str(store)
    assert loop not in checked, "the read on the loop checked the held file"


async def test_a_warm_forgets_a_held_path_whose_file_is_gone(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_chat",
            agent_type="fake",
            agent_session_id="chat-1",
            cwd="/w",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        row = d.store.get("s_chat")
        await d._warm_read_paths([row])
        assert d._read_path(row, look=False) == str(store)
        store.unlink()
        await d._warm_read_paths([row])
        assert d._read_path(row, look=False) is None


async def test_a_sweep_drops_a_held_path_whose_file_is_gone(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store) if store.exists() else None
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_chat",
            agent_type="fake",
            agent_session_id="chat-1",
            cwd="/w",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        row = d.store.get("s_chat")
        await d._warm_read_paths([row])
        assert d._held_read_path(row) == (True, str(store))
        store.unlink()
        await d.sweep()
        assert d._held_read_path(row) == (True, None), (
            "the sweep dropped the path and the look missed"
        )
