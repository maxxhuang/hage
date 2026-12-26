"""Seam: a store-only session's file lookup (`read_path_for`, `transcript_for`) made by the
message feed run, and by extension reads of sessions, resolve and transcripts (concern 30)."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any

import pytest
from conftest import FakeAdapter, call, running_daemon
from opencode_rig import until
from test_drive import Refusing, refused_first_turn, turn_end_work_done
from test_extension_daemon import probe
from test_message_feed import extractor
from test_turn_ended_event import chunk, ends, turn_events
from test_turn_index import FileAdapter, said, write

from hage import daemon as daemon_module
from hage import extension_host
from hage.adapters.base import OperationUnavailable
from hage.extensions.pi.hook import PiHook


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


def _adopt_chat(d) -> Any:
    """A store-only session of the fake adapter, with no transcript path on record."""
    d.store.adopt(
        session_id="s_chat",
        agent_type="fake",
        agent_session_id="chat-1",
        cwd="/w",
        transcript_path=None,
        last_activity_at=time.time(),
        discovered_at=time.time(),
    )
    return d.store.get("s_chat")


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
        _adopt_chat(d)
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
        _adopt_chat(d)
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
        row = _adopt_chat(d)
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
        row = _adopt_chat(d)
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
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        assert d._held_read_path(row) == (True, str(store))
        store.unlink()
        await d.sweep()
        assert d._held_read_path(row) == (True, None), (
            "the sweep dropped the path and the look missed"
        )


async def test_a_path_renewed_while_its_old_file_is_checked_is_kept(paths, tmp_path, monkeypatch):
    old, new = tmp_path / "old.db", tmp_path / "new.db"
    new.write_bytes(b"")
    real_exists = os.path.exists
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        key = (row.agent_type, row.agent_session_id)
        d._read_paths[key] = (str(old), time.monotonic())

        def renewed_while_checked(path: str) -> bool:
            if path == daemon_module.store_file(str(old)):
                d._read_paths[key] = (str(new), time.monotonic())
                return False
            return real_exists(path)

        monkeypatch.setattr(daemon_module.os.path, "exists", renewed_while_checked)
        await d._forget_gone_read_paths([key])
        assert d._read_paths[key][0] == str(new)


async def test_a_loop_read_of_a_missing_path_does_not_look(paths, tmp_path):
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
        row = _adopt_chat(d)
        d._read_paths.clear()
        looks.clear()
        assert d._read_path(row) is None, "the loop read holds nothing and does not look"
    assert loop not in looks


async def test_a_sweep_looks_again_for_a_moved_file_and_the_loop_read_finds_it_held(
    paths, tmp_path
):
    old, new = tmp_path / "old.db", tmp_path / "new.db"
    old.write_bytes(b"")
    current = [old]
    adapter = FakeAdapter()
    loop = threading.get_ident()
    looks: list[int] = []

    def looking(chat: str) -> str:
        looks.append(threading.get_ident())
        return str(current[0])

    adapter.read_path_for = looking
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        old.rename(new)
        current[0] = new
        looks.clear()
        await d.sweep()
        assert looks, "the sweep looked again for the moved file"
        assert loop not in looks
        looks.clear()
        found = d._read_path(row)
    assert found == str(new)
    assert not looks, "the loop read found the file held, without a look"


async def test_forgetting_a_session_drops_its_read_path(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        key = (row.agent_type, row.agent_session_id)
        assert key in d._read_paths
        await call(paths, "session.forget", {"sessionId": row.session_id})
        assert key not in d._read_paths, "the removed session's read path is dropped"


async def test_a_loop_miss_is_looked_for_off_the_loop_and_the_next_read_holds_it(paths, tmp_path):
    store = tmp_path / "chat.db"
    adapter = FakeAdapter()
    loop = threading.get_ident()
    looks: list[int] = []

    def looking(chat: str) -> str | None:
        looks.append(threading.get_ident())
        return str(store) if store.exists() else None

    adapter.read_path_for = looking
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        d._read_paths.clear()
        store.write_bytes(b"")
        assert d._read_path(row) is None, "the loop read does not wait for the look"
        await until(
            lambda: d._held_read_path(row) == (True, str(store)),
            "the scheduled look to hold the file",
        )
        assert d._read_path(row) == str(store)
    assert looks, "the look ran"
    assert loop not in looks


async def test_an_extension_read_finds_a_store_path_the_warm_did_not_hold(
    paths, tmp_path, monkeypatch
):
    probe(paths)
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    adapter.records[str(store)] = [
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hello"}}
    ]

    async def warm_nothing(self, ref: str) -> None:
        return None

    monkeypatch.setattr(daemon_module._ExtensionCore, "warm_read_paths", warm_nothing)
    async with running_daemon(paths, adapter) as d:
        _adopt_chat(d)
        d._read_paths.clear()
        tail = await call(paths, "ext.probe.tail", {"id": "s_chat"})
    assert tail["updates"][0]["content"]["text"] == "hello"


class _ClearsOnSecondRead(dict):
    """A cache that another thread empties between the forget step's check and its drop."""

    reads = 0

    def get(self, key, default=None):
        self.reads += 1
        value = super().get(key, default)
        if self.reads == 2:
            self.clear()
        return value


async def test_a_forget_whose_path_another_thread_cleared_does_not_raise(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        key = (row.agent_type, row.agent_session_id)
        d._read_paths = _ClearsOnSecondRead(d._read_paths)
        store.unlink()
        await d._forget_gone_read_paths([key])


async def test_a_look_for_a_row_without_an_agent_session_holds_its_miss(paths, tmp_path):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        d.store.create_session(
            session_id="s_new",
            agent_type="fake",
            origin="created",
            cwd="/w",
            mode=None,
            created_at=time.time(),
        )
        row = d.store.get("s_new")
        assert d._read_path(row) is None
        await until(lambda: d._held_read_path(row)[0], "the look to hold the miss")


async def test_a_sweep_warms_only_the_rows_whose_path_it_dropped(paths, tmp_path, monkeypatch):
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: None
    warmed: list[str] = []
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        key = (row.agent_type, row.agent_session_id)
        d._read_paths[key] = (None, time.monotonic() - daemon_module.READ_PATH_MISS_SECONDS - 1)
        real_warm = d._warm_read_paths

        async def spy(rows: list[Any]) -> None:
            warmed.extend(r.session_id for r in rows)
            await real_warm(rows)

        monkeypatch.setattr(d, "_warm_read_paths", spy)
        await d.sweep()
    assert "s_chat" not in warmed, "the sweep looked again for a miss it did not drop"


async def test_stopping_the_daemon_ends_a_look_still_running(paths, tmp_path):
    entered, release = threading.Event(), threading.Event()
    adapter = FakeAdapter()

    def blocked(chat: str) -> None:
        entered.set()
        release.wait(10)
        return None

    adapter.read_path_for = blocked
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        d._read_paths.clear()
        d._read_path(row)
        await asyncio.to_thread(entered.wait, 10)
        looks = set(d._look_tasks)
        assert looks, "the look is running"
        stopping = asyncio.create_task(d.shutdown())
        await asyncio.wait({stopping}, timeout=10)
        ended = all(task.done() for task in looks)
    release.set()
    assert ended, "the daemon stopped with a look still running"


async def test_a_row_removed_while_its_warm_looks_is_not_remembered(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    entered, release = threading.Event(), threading.Event()
    adapter = FakeAdapter()

    def blocked(chat: str) -> str:
        entered.set()
        release.wait(10)
        return str(store)

    adapter.read_path_for = blocked
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        key = (row.agent_type, row.agent_session_id)
        d._read_paths.clear()
        warm = asyncio.create_task(d._warm_read_paths([row]))
        await asyncio.to_thread(entered.wait, 10)
        d.store.remove(row.session_id)
        release.set()
        await warm
        assert key not in d._read_paths


async def test_a_foreign_row_taken_by_another_daemon_drops_its_read_path(
    paths, tmp_path, monkeypatch
):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    monkeypatch.setattr(daemon_module.ledger, "owner", lambda *args: "/elsewhere")
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        key = (row.agent_type, row.agent_session_id)
        assert key in d._read_paths
        assert d._owned_elsewhere(row.agent_type, row.agent_session_id) == "/elsewhere"
        assert key not in d._read_paths


async def test_a_foreign_row_adopted_into_a_bound_session_drops_its_read_path(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d._warm_read_paths([row])
        key = (row.agent_type, row.agent_session_id)
        d.store.create_session(
            session_id="s_mine",
            agent_type="fake",
            origin="created",
            cwd="/w",
            mode=None,
            created_at=time.time(),
        )
        d._bind(d.store.get("s_mine"), "chat-1")
        assert key not in d._read_paths


async def test_a_spawn_refused_for_its_name_drops_the_read_path_it_held(
    paths, tmp_path, monkeypatch
):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as d:
        d.store.create_session(
            session_id="s_named",
            agent_type="fake",
            origin="created",
            cwd="/w",
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_named", "chat-9")
        key = ("fake", "chat-9")
        d._read_paths[key] = (str(tmp_path / "chat.db"), time.monotonic())

        def refuse(*args, **kwargs):
            raise daemon_module.SessionNameRefused("taken")

        monkeypatch.setattr(d.store, "name_session", refuse)
        with pytest.raises(daemon_module.SessionNameRefused):
            d._name_spawn("s_named", None, "taken")
        assert key not in d._read_paths


class ChatHookAdapter(FileAdapter):
    hook = PiHook()


async def test_a_loop_read_of_a_session_not_found_yet_says_so(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        d._read_paths.clear()
        core = daemon_module._ExtensionCore(d)
        with pytest.raises(OperationUnavailable, match="not found yet; try again"):
            core.transcript_held(row.session_id)
        await until(lambda: d._held_read_path(row)[0], "the scheduled look to hold the file")
        _, path = core.transcript_held(row.session_id)
        assert path == str(store)
        d._read_paths[(row.agent_type, row.agent_session_id)] = (None, time.monotonic())
        with pytest.raises(OperationUnavailable, match="has no transcript on disk to read"):
            core.transcript_held(row.session_id)


async def test_a_read_path_looked_for_in_another_threads_loop_is_found_there(paths, tmp_path):
    store = tmp_path / "chat.db"
    store.write_bytes(b"")
    adapter = FakeAdapter()
    adapter.read_path_for = lambda chat: str(store)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        d._read_paths.clear()

        def read_in_a_loop_of_its_own() -> str | None:
            async def read() -> str | None:
                return d._read_path(row)

            return asyncio.run(read())

        found = await asyncio.to_thread(read_in_a_loop_of_its_own)
    assert found == str(store), "a loop that is not the daemon's does not defer the look"


async def test_a_turn_end_hook_of_a_chat_whose_file_is_not_looked_for_yet_tells_its_end(
    paths, tmp_path
):
    store = tmp_path / "chat.jsonl"
    write(store, said("first"), chunk("first done"), ends("completed"))
    adapter = ChatHookAdapter()
    adapter.read_path_for = lambda chat: str(store)
    probe(paths)
    async with running_daemon(paths, adapter) as d:
        row = _adopt_chat(d)
        await d.turns.scan(row.session_id, adapter, str(store), live=False)
        d._read_paths.clear()
        write(store, said("second"), chunk("done at once"), ends("completed"))
        await call(
            paths,
            "hook.permission",
            {"agent": "fake", "event": "agent_end", "payload": {"sessionId": "chat-1"}},
        )
        told: list = []
        for _ in range(100):
            told = [p for n, p in await turn_events(paths, d) if n == "turn.ended"]
            if told:
                break
            await asyncio.sleep(0.02)
    assert [e["finalText"] for e in told] == ["done at once"], (
        "the turn end was told before the next sweep"
    )
