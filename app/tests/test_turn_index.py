"""Turns kept in the store: live sessions on the sweep, the others on first read (#124)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from conftest import FakeAdapter, call, running_daemon

from hage.adapters import transcripts
from hage.adapters.base import Discovered, ProcessHandle
from hage.paths import Paths
from hage.store import Store


class FileAdapter(FakeAdapter):
    """Real bytes and real cursors: each JSONL line already is an update."""

    def read_session(self, path, cursor, budget=None):
        return transcripts.read_delta(path, cursor, lambda r: [r], budget)


def said(text, provenance="human"):
    return {
        "sessionUpdate": "user_message_chunk",
        "provenance": provenance,
        "content": {"type": "text", "text": text},
    }


def calls():
    return {"sessionUpdate": "tool_call", "toolCallId": "c", "status": "pending"}


def ends(reason="completed"):
    return {"sessionUpdate": "turn_end", "reason": reason}


def write(path: Path, *updates, mode="a") -> None:
    with path.open(mode) as fh:
        for u in updates:
            fh.write(json.dumps(u) + "\n")


def setup(tmp_path: Path, live: bool):
    path = tmp_path / "a.jsonl"
    write(path, said("fix it"), calls(), ends())
    found = Discovered(
        agent_session_id="a-1",
        path=str(path),
        cwd="/work",
        last_activity_at=time.time(),
        pid=7 if live else None,
    )
    adapter = FileAdapter()
    adapter.on_disk = [found]
    if live:
        adapter.processes = {7: found}
    return adapter, path


async def swept(paths: Paths, d) -> list[dict]:
    await call(paths, "session.discover")
    await d.turns.drain()
    [row] = d.store.list()
    return d.store.turns(row.session_id)


async def test_the_sweep_keeps_a_live_session_s_turns_and_closes_them_when_it_stops(
    paths: Paths,
    tmp_path,
):
    adapter, path = setup(tmp_path, live=True)
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles) as d:
        assert [r["end_reason"] for r in await swept(paths, d)] == ["completed"]

        write(path, said("and the docs"), calls())
        rows = await swept(paths, d)
        assert [r["end_reason"] for r in rows] == ["completed", None]
        assert rows[0]["inode"] == path.stat().st_ino

        handles.clear()
        rows = await swept(paths, d)
        assert [r["end_reason"] for r in rows] == ["completed", "session stopped"]
        assert (
            rows[1]["end_offset"]
            == rows[1]["start_offset"] + len(json.dumps(said("and the docs"))) + 1
        )


async def test_a_session_that_is_not_live_is_scanned_on_its_first_read(paths: Paths, tmp_path):
    adapter, path = setup(tmp_path, live=False)
    write(path, said("more"), calls())
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.discover")
        await d.turns.drain()
        [row] = d.store.list()
        assert d.store.turns(row.session_id) == []
        rows = await d.turns.turns(row.session_id, adapter, str(path), live=False)
        assert [r["end_reason"] for r in rows] == ["completed", "session stopped"]


async def test_a_rewritten_transcript_drops_the_old_turns_and_scans_from_the_start(
    paths: Paths,
    tmp_path,
):
    adapter, path = setup(tmp_path, live=False)
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.discover")
        [row] = d.store.list()
        await d.turns.turns(row.session_id, adapter, str(path), live=False)
        write(path, said("x" * 50, "skill"), mode="w")
        rows = await d.turns.turns(row.session_id, adapter, str(path), live=False)
        assert [(r["start_offset"], r["source"]) for r in rows] == [(0, "skill")]


async def test_a_restarted_daemon_scans_on_from_its_saved_cursor(paths: Paths, tmp_path):
    adapter, path = setup(tmp_path, live=True)
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    write(path, said("next"), calls())
    async with running_daemon(paths, adapter, scan=lambda: handles) as d:
        rows = await swept(paths, d)
    assert [r["end_reason"] for r in rows] == ["completed", None]
    write(path, ends())
    async with running_daemon(paths, adapter, scan=lambda: handles) as d:
        rows = await swept(paths, d)
    assert [r["end_reason"] for r in rows] == ["completed", "completed"]


async def test_forget_deletes_the_turns_and_archive_keeps_them(paths: Paths, tmp_path):
    adapter, path = setup(tmp_path, live=False)
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.discover")
        [row] = d.store.list()
        await d.turns.turns(row.session_id, adapter, str(path), live=False)
        await call(paths, "session.archive", {"sessionId": row.session_id})
        assert len(d.store.turns(row.session_id)) == 1
        await call(paths, "session.forget", {"sessionId": row.session_id})
        assert d.store.turns(row.session_id) == []
        assert d.store.turn_scan(row.session_id) is None


def test_a_reopened_turn_loses_its_end_line_and_keeps_its_request():
    store = Store.in_memory()
    turn = {
        "start_offset": 0,
        "end_offset": 90,
        "started_at": 1.0,
        "ended_at": 2.0,
        "end_reason": "completed",
        "source": "human",
    }
    store.save_turns("s", 1, {}, [turn], reset=False)
    store._conn.execute("UPDATE activity_turn SET request='fix', line='fixed', line_key='k'")
    store.save_turns(
        "s",
        1,
        {},
        [{**turn, "end_offset": None, "ended_at": None, "end_reason": None}],
        reset=False,
    )
    [row] = store.turns("s")
    assert (row["request"], row["line"], row["line_key"]) == ("fix", None, None)


def test_turns_scanned_before_prompt_keys_are_dropped_so_they_scan_again(tmp_path):
    import sqlite3

    from hage.store import _MIGRATIONS

    db = tmp_path / "hage.db"
    conn = sqlite3.connect(db)
    for version, script in enumerate(_MIGRATIONS[:10]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version + 1}")
    conn.execute(
        "INSERT INTO activity_turn (session_id, inode, start_offset, source)"
        " VALUES ('s', 1, 0, 'human')"
    )
    conn.execute("INSERT INTO activity_scan VALUES ('s', '{}')")
    conn.commit()
    conn.close()

    store = Store.open(db)
    assert store.turns("s") == [] and store.turn_scan("s") is None
    store.save_turns(
        "s",
        1,
        {},
        [
            {
                "start_offset": 0,
                "end_offset": None,
                "started_at": None,
                "ended_at": None,
                "end_reason": None,
                "source": "human",
                "prompt_key": "k",
            }
        ],
        reset=False,
    )
    assert store.turns("s")[0]["prompt_key"] == "k"


def test_a_stored_turn_keeps_its_record_id(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    turn = {
        "start_offset": 0,
        "end_offset": 9,
        "started_at": 1.0,
        "ended_at": 2.0,
        "end_reason": "completed",
        "source": "scheduled",
        "prompt_key": "k",
        "record_id": "u-1",
    }
    store.save_turns("s", 1, {}, [turn], reset=False)
    [row] = store.turns("s")
    assert row["record_id"] == "u-1"


def test_a_session_with_scheduled_turns_scans_again_for_their_record_ids(tmp_path):
    import sqlite3

    from hage.store import _MIGRATIONS

    db = tmp_path / "hage.db"
    conn = sqlite3.connect(db)
    before = next(i for i, m in enumerate(_MIGRATIONS) if "record_id" in m)
    for version, script in enumerate(_MIGRATIONS[:before]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version + 1}")
    conn.execute(
        "INSERT INTO activity_turn (session_id, inode, start_offset, source)"
        " VALUES ('s', 1, 0, 'scheduled'), ('h', 1, 0, 'human')"
    )
    conn.execute("INSERT INTO activity_scan VALUES ('s', '{}'), ('h', '{}')")
    conn.commit()
    conn.close()

    store = Store.open(db)
    assert store.turn_scan("s") is None
    assert store.turn_scan("h") == {}
    [row] = store.turns("s")
    assert row["record_id"] is None


def test_an_agy_session_scans_again_so_its_fires_get_their_turns(tmp_path):
    import sqlite3

    from hage.store import _MIGRATIONS

    db = tmp_path / "hage.db"
    conn = sqlite3.connect(db)
    before = next(i for i, m in enumerate(_MIGRATIONS) if "agent_type = 'agy'" in m)
    for version, script in enumerate(_MIGRATIONS[:before]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version + 1}")
    conn.execute(
        "INSERT INTO session (session_id, agent_type, origin, cwd, liveness, created_at)"
        " VALUES ('a', 'agy', 'foreign', '/', 'dead', 0), ('c', 'claude', 'foreign', '/', 'dead', 0)"
    )
    conn.execute("INSERT INTO activity_scan VALUES ('a', '{}'), ('c', '{}')")
    conn.commit()
    conn.close()

    store = Store.open(db)
    assert store.turn_scan("a") is None
    assert store.turn_scan("c") == {}


async def _first_scan(tmp_path: Path, tells_quietly):
    from hage.turns import TurnIndex

    path = tmp_path / "q.jsonl"
    write(path, said("tick", "scheduled"), calls(), ends())
    index = TurnIndex(Store.open(tmp_path / "hage.db"))
    told, reads = [], []
    index.on_turn = lambda sid, event, at, turn: told.append(event)
    index.tells_quietly = tells_quietly
    index.started_at = 0.0

    async def before_tell(sid):
        reads.append(sid)

    index.before_tell = before_tell
    await index.scan("s", FileAdapter(), str(path), live=True)
    return told, reads


async def test_a_quiet_scan_that_has_nothing_to_tell_reads_no_store_state_first(tmp_path):
    told, reads = await _first_scan(tmp_path, lambda sid, turn: False)
    assert (told, reads) == ([], [])


async def test_a_quiet_scan_tells_a_turn_that_is_news_after_reading_the_store(tmp_path):
    told, reads = await _first_scan(tmp_path, lambda sid, turn: turn["source"] == "scheduled")
    assert (told, reads) == (["turn.started", "turn.ended"], ["s"])
