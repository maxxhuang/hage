"""cursor-agent's read path (#787): the store reader, its format guard, the transcript fallback,
discovery, process recognition and the doctor check.

The stores here are built in the test from the measured layout (`store.py`): no real chat.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FakeAdapter, builtin, call, running_daemon
from test_message_feed import batches, extractor, settle
from test_prose import read_prose

from hage import daemon as daemon_mod
from hage.adapters.base import OperationUnavailable, ProcessHandle
from hage.cli import _main
from hage.daemon import LiveSession, _stat_key
from hage.extensions.cursor import store as cursor_store
from hage.extensions.cursor.adapter import CursorAdapter, CursorSignature
from hage.extensions.cursor.jobs import OUTPUT_LIMIT
from hage.extensions.cursor.store import StoreFormatError
from hage.extensions.cursor.transcripts import (
    cursor_records,
    cursor_updates,
    user_query,
    user_stamp,
)
from hage.turns import PendingEnd, RangeGone, read_range, scan_transcript, snapshot_of

FIXTURE = Path(__file__).parent / "fixtures" / "cursor" / "projects"
CHAT = "0c9d1f2e-3a4b-4c5d-8e6f-7a8b9c0d1e2f"
WORKSPACE = "/work/example"
VERSIONS_INDEX = "/opt/cursor-agent/versions/2026.11.22-e9042b2/index.js"
MS = int(time.time() * 1000)
FIXTURE_STAMP = "Monday, Nov 30, 2026, 9:15 AM (UTC+0)"


def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n & 0x7F, n >> 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def key(number: int, wire: int) -> bytes:
    return varint(number << 3 | wire)


def num(number: int, value: int) -> bytes:
    return key(number, 0) + varint(value)


def raw(number: int, data: bytes) -> bytes:
    return key(number, 2) + varint(len(data)) + data


def text(number: int, value: str) -> bytes:
    return raw(number, value.encode())


class Blobs:
    """Blobs by their SHA-256: a reference is the 32 raw bytes of the hash."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    def put(self, body: bytes) -> bytes:
        digest = hashlib.sha256(body).digest()
        self.data[digest.hex()] = body
        return digest


def user_message(words: str, started: int = MS) -> bytes:
    return text(1, words) + text(2, "message-1") + num(4, 1) + num(25, started)


def assistant_step(words: str, started: int = MS) -> bytes:
    return raw(1, text(1, words) + num(2, started) + num(3, started + 5))


def shell_step(call_id: str, command: str, output: str, started: int = MS) -> bytes:
    args = text(1, command) + text(2, WORKSPACE)
    success = text(5, output) + num(3, 0)
    result = raw(1, success)
    typed = raw(1, args) + raw(2, result)
    call = raw(1, typed) + text(57, call_id) + num(59, started) + num(60, started + 9)
    return raw(2, call)


def tool_step(call_id: str, number: int, args: bytes, result: bytes, started: int = MS) -> bytes:
    """A step of one typed call: `args` is its field 1 and `result` its field 2."""
    typed = raw(1, args) + raw(2, result)
    call = raw(number, typed) + text(57, call_id) + num(59, started) + num(60, started + 9)
    return raw(2, call)


def build_store(
    chats: Path,
    chat: str,
    turns: list[list[bytes]],
    *,
    corrupt: bool = False,
    root_extra: Callable[[Blobs], bytes] | None = None,
    meta_extra: dict | None = None,
    meta_json: bool = True,
) -> Path:
    """`chats/<md5>/<chat>/store.db` with one turn per (user message, steps...) list."""
    blobs = Blobs()
    turn_refs = []
    for turn in turns:
        user_ref = blobs.put(turn[0])
        step_refs = [blobs.put(step) for step in turn[1:]]
        agent = raw(1, user_ref) + b"".join(raw(2, ref) for ref in step_refs)
        turn_refs.append(blobs.put(raw(1, agent)))
    extra = root_extra(blobs) if root_extra else b""
    root = blobs.put(b"".join(raw(8, ref) for ref in turn_refs) + extra)
    meta = {
        "agentId": chat,
        "latestRootBlobId": root.hex(),
        "name": "New Agent",
        **(meta_extra or {}),
    }
    folder = chats / hashlib.md5(WORKSPACE.encode()).hexdigest() / chat
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "store.db"
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.execute("create table blobs (id TEXT PRIMARY KEY, data BLOB)")
    db.execute("create table meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("insert into blobs values (?, ?)", list(blobs.data.items()))
    db.execute("insert into meta values ('0', ?)", (json.dumps(meta).encode().hex(),))
    if corrupt:
        db.execute("update blobs set data = ? where id = ?", (b"not the blob", root.hex()))
    db.commit()
    db.close()
    if meta_json:
        (folder / "meta.json").write_text(
            json.dumps({"cwd": WORKSPACE, "title": "Example chat", "updatedAtMs": MS})
        )
    return path


def transcript(projects: Path, chat: str, slug: str = "workspace-example") -> Path:
    folder = projects / slug / "agent-transcripts" / chat
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{chat}.jsonl"
    body = (FIXTURE / "workspace-example/agent-transcripts" / CHAT / "transcript.jsonl").read_text()
    now = datetime.fromtimestamp(MS / 1000, UTC)
    stamp = f"{now:%A, %b %d, %Y}, {now.hour % 12 or 12}:{now:%M} {now:%p} (UTC+0)"
    path.write_text(body.replace(FIXTURE_STAMP, stamp))
    return path


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    chats, projects = tmp_path / "chats", tmp_path / "projects"
    chats.mkdir()
    projects.mkdir()
    return chats, projects


@pytest.fixture
def adapter(roots: tuple[Path, Path]) -> CursorAdapter:
    chats, projects = roots
    return CursorAdapter(chats=str(chats), projects=str(projects))


def one_turn_store(chats: Path, chat: str = CHAT, output: str = "hello\n") -> Path:
    return build_store(
        chats,
        chat,
        [
            [
                user_message("Say hello"),
                assistant_step("Running it."),
                shell_step("call-1", "echo hello", output),
            ],
            [user_message("Thanks"), assistant_step("You are welcome.")],
        ],
    )


def test_store_updates_carry_strictly_increasing_offsets(roots):
    chats, _ = roots
    store = one_turn_store(chats)
    offsets = [u["_meta"]["offset"] for u in cursor_store.chat_updates(str(store), CHAT)]
    assert len(offsets) == len(set(offsets))
    assert offsets == sorted(offsets)


def test_a_turn_keeps_its_offsets_when_the_chat_grows(roots):
    chats, _ = roots
    first = [user_message("Say hello"), assistant_step("Running it."), shell_step("c1", "ls", "x")]
    before = cursor_store.chat_updates(str(build_store(chats, CHAT, [first])), CHAT)
    grown = [first, [user_message("Thanks"), assistant_step("You are welcome.")]]
    after = cursor_store.chat_updates(str(build_store(chats, CHAT, grown)), CHAT)
    assert [u["_meta"]["offset"] for u in before] == [
        u["_meta"]["offset"] for u in after[: len(before)]
    ]


def test_the_store_reads_user_text_assistant_text_and_a_call_with_its_result(roots):
    chats, _ = roots
    store = one_turn_store(chats)
    updates = cursor_store.chat_updates(str(store), CHAT)
    kinds = [u["sessionUpdate"] for u in updates]
    assert kinds == [
        "user_message_chunk",
        "agent_message_chunk",
        "tool_call",
        "tool_call_update",
        "turn_end",
        "user_message_chunk",
        "agent_message_chunk",
    ]
    call, end = updates[2], updates[3]
    assert call["toolCallId"] == "call-1" and call["title"] == "Shell" and call["effect"] == "run"
    assert call["rawInput"]["command"] == "echo hello"
    assert end["status"] == "completed" and end["rawOutput"] == "hello\n"
    assert updates[0]["provenance"] == "human"
    assert updates[4]["reason"] == "inferred"
    assert all("timestamp" in u["_meta"] for u in updates if u["sessionUpdate"] != "turn_end")


def test_a_blob_that_is_not_its_hash_fails_the_guard(roots):
    chats, _ = roots
    store = build_store(chats, CHAT, [[user_message("hi"), assistant_step("hello")]], corrupt=True)
    with pytest.raises(StoreFormatError, match="not its SHA-256"):
        cursor_store.chat_updates(str(store), CHAT)


def test_a_store_of_another_chat_fails_the_guard(roots):
    chats, _ = roots
    store = one_turn_store(chats)
    with pytest.raises(StoreFormatError, match="not the folder's chat id"):
        cursor_store.chat_updates(str(store), "another-chat")


def test_a_step_of_an_unknown_kind_fails_the_guard(roots):
    chats, _ = roots
    store = build_store(chats, CHAT, [[user_message("hi"), num(9, 1)]])
    with pytest.raises(StoreFormatError, match="known kinds"):
        cursor_store.chat_updates(str(store), CHAT)


def test_a_call_with_no_id_fails_the_guard(roots):
    chats, _ = roots
    typed = raw(1, text(1, "ls")) + raw(2, raw(1, text(5, "x")))
    call = raw(2, raw(1, typed))
    store = build_store(chats, CHAT, [[user_message("hi"), call]])
    with pytest.raises(StoreFormatError, match="tool_call_id"):
        cursor_store.chat_updates(str(store), CHAT)


def test_read_session_reads_the_store_and_then_only_a_change(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    first = adapter.read_session(path, None)
    assert any(u.get("rawOutput") == "hello\n" for u in first.updates)
    assert first.reset is False
    again = adapter.read_session(path, first.cursor)
    assert again.updates == [] and again.reset is False
    build_store(
        chats,
        CHAT,
        [
            [user_message("Say hello"), assistant_step("Running it."), shell_step("c1", "ls", "x")],
            [user_message("Thanks"), assistant_step("You are welcome.")],
            [user_message("Once more"), assistant_step("Again.")],
        ],
    )
    changed = adapter.read_session(path, first.cursor)
    assert changed.reset is False
    assert "Once more" in str(changed.updates) and "Thanks" not in str(changed.updates)


def test_a_store_change_gives_only_the_updates_after_the_cursor(adapter, roots):
    chats, projects = roots
    first = [user_message("Say hello"), assistant_step("Running it.")]
    build_store(chats, CHAT, [first])
    path = str(transcript(projects, CHAT))
    seen = adapter.read_session(path, None)
    build_store(chats, CHAT, [first, [user_message("Thanks"), assistant_step("You are welcome.")]])
    more = adapter.read_session(path, seen.cursor)
    assert more.reset is False
    assert "Thanks" in str(more.updates) and "Say hello" not in str(more.updates)
    assert "Running it." not in str(more.updates)
    assert [u["sessionUpdate"] for u in more.updates][0] == "turn_end"


def test_a_budgeted_store_read_resumes_where_it_stopped(adapter, roots):
    chats, projects = roots
    build_store(
        chats,
        CHAT,
        [[user_message(f"q{i}"), assistant_step(f"a{i}" * 50)] for i in range(6)],
    )
    path = str(transcript(projects, CHAT))
    full = adapter.read_session(path, None).updates
    got, cursor, reads = [], None, 0
    while True:
        read = adapter.read_session(path, cursor, 300)
        got += read.updates
        cursor, reads = read.cursor, reads + 1
        if not read.truncated:
            break
    assert reads > 1
    assert [u["_meta"]["offset"] for u in got] == [u["_meta"]["offset"] for u in full]


def test_a_summary_that_lands_before_the_read_position_is_delivered_once(adapter, roots):
    chats, projects = roots
    turns = [
        [user_message("first")],
        [user_message("second"), assistant_step("answer two")],
        [user_message("third"), assistant_step("answer three")],
    ]
    build_store(chats, CHAT, turns)
    path = str(transcript(projects, CHAT))
    seen = adapter.read_session(path, None)
    archived = [query("first"), {"role": "assistant", "content": []}, query("second")]
    build_store(chats, CHAT, turns, root_extra=archive_of(archived))
    once = adapter.read_session(path, seen.cursor)
    assert [u["sessionUpdate"] for u in once.updates].count("compaction") == 1
    grown = [*turns, [user_message("fourth"), assistant_step("answer four")]]
    build_store(chats, CHAT, grown, root_extra=archive_of(archived))
    later = adapter.read_session(path, once.cursor)
    assert "compaction" not in [u["sessionUpdate"] for u in later.updates]
    assert "fourth" in str(later.updates)


def read_all(adapter, path, cursor=None):
    """Every update a store read gives from `cursor`, over its budgeted reads."""
    got = []
    while True:
        read = adapter.read_session(path, cursor, 4096)
        got += read.updates
        cursor = read.cursor
        if not read.truncated:
            return got, cursor


def test_a_running_tool_is_sent_again_when_it_completes(adapter, roots):
    chats, projects = roots
    running = [user_message("Run it"), tool_step("c1", 1, text(1, "echo hello"), b"")]
    build_store(chats, CHAT, [running])
    path = str(transcript(projects, CHAT))
    mid, cursor = read_all(adapter, path)
    assert [u["status"] for u in mid if u["sessionUpdate"] == "tool_call_update"] == ["in_progress"]
    done = [user_message("Run it"), shell_step("c1", "echo hello", "hello\n")]
    build_store(chats, CHAT, [done])
    again, _ = read_all(adapter, path, cursor)
    [end] = [u for u in again if u["sessionUpdate"] == "tool_call_update"]
    assert end["status"] == "completed" and end["rawOutput"] == "hello\n"
    assert [u["sessionUpdate"] for u in again].count("user_message_chunk") == 0


def test_a_step_text_that_changes_in_place_is_sent_again_once(adapter, roots):
    chats, projects = roots
    build_store(chats, CHAT, [[user_message("Say hello"), assistant_step("Run")]])
    path = str(transcript(projects, CHAT))
    _, cursor = read_all(adapter, path)
    build_store(chats, CHAT, [[user_message("Say hello"), assistant_step("Running it.")]])
    again, _ = read_all(adapter, path, cursor)
    said = [u for u in again if u["sessionUpdate"] == "agent_message_chunk"]
    assert [u["content"]["text"] for u in said] == ["Running it."]


def test_a_summary_in_the_last_turn_does_not_hide_the_steps_that_follow(adapter, roots):
    chats, projects = roots
    first = [[user_message("first"), assistant_step("answer one")]]
    last = [user_message("second"), assistant_step("answer two")]
    archived = [query("second")]
    build_store(chats, CHAT, [*first, last], root_extra=archive_of(archived))
    path = str(transcript(projects, CHAT))
    seen, cursor = read_all(adapter, path)
    assert [u["sessionUpdate"] for u in seen].count("compaction") == 1
    grown = [*first, [*last, assistant_step("answer two more")]]
    build_store(chats, CHAT, grown, root_extra=archive_of(archived))
    later, _ = read_all(adapter, path, cursor)
    assert "answer two more" in str(later)
    assert "compaction" not in [u["sessionUpdate"] for u in later]


def test_a_summary_after_the_last_turn_is_followed_by_the_old_turn_end(adapter, roots):
    chats, projects = roots
    turns = [[user_message("first"), assistant_step("answer one")]]
    archived = [query("first"), {"role": "assistant", "content": []}]
    build_store(chats, CHAT, turns, root_extra=archive_of(archived))
    path = str(transcript(projects, CHAT))
    _, cursor = read_all(adapter, path)
    grown = [*turns, [user_message("second"), assistant_step("answer two")]]
    build_store(chats, CHAT, grown, root_extra=archive_of(archived))
    later, _ = read_all(adapter, path, cursor)
    reasons = [u["reason"] for u in later if u["sessionUpdate"] == "turn_end"]
    assert reasons == ["inferred", "completed"]
    assert "compaction" not in [u["sessionUpdate"] for u in later]


def test_a_late_step_of_a_turn_the_transcript_ended_is_sent(adapter, roots):
    chats, projects = roots
    build_store(chats, CHAT, [[user_message("Say hello"), assistant_step("Running it.")]])
    path = str(transcript(projects, CHAT))
    _, cursor = read_all(adapter, path)
    late = [user_message("Say hello"), assistant_step("Running it."), assistant_step("Done.")]
    build_store(chats, CHAT, [late])
    later, _ = read_all(adapter, path, cursor)
    assert "Done." in str(later)


def test_a_turn_text_that_changes_in_place_is_the_final_text_once(adapter, roots):
    chats, projects = roots
    build_store(chats, CHAT, [[user_message("Say hello"), assistant_step("Run")]])
    path = str(transcript(projects, CHAT))
    first = scan_transcript(adapter, path, None, live=False)
    build_store(chats, CHAT, [[user_message("Say hello"), assistant_step("Running it.")]])
    second = scan_transcript(adapter, path, first.state, live=False)
    [turn] = [t for t in second.changed if t["final_text"]]
    assert turn["final_text"] == "Running it."


def test_the_turn_scan_finds_the_turns_of_a_store_read(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    assert len(scan_transcript(adapter, path, None, live=False).changed) == 2


def test_the_turn_scan_finds_the_turn_of_a_created_chat(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    assert scan_transcript(adapter, str(store), None, live=False).changed


def test_an_acp_turn_end_closes_the_open_turn_of_a_created_chat(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    [open_turn] = scan_transcript(adapter, str(store), None, live=True).changed
    assert open_turn["end_offset"] is None
    ended = scan_transcript(
        adapter,
        str(store),
        None,
        live=True,
        pendings=[
            PendingEnd(
                reason="completed",
                stop_reason="end_turn",
                since=None,
                started_at=None,
                ended_at=None,
            )
        ],
    )
    [closed] = ended.changed
    last = max(u["_meta"]["offset"] for u in adapter.read_session(str(store), None).updates)
    assert (closed["end_offset"], closed["end_reason"], closed["stop_reason"]) == (
        last,
        "completed",
        "end_turn",
    )
    assert scan_transcript(adapter, str(store), ended.state, live=True).changed == []


def test_a_store_that_fails_its_guard_reads_the_transcript(adapter, roots, caplog):
    chats, projects = roots
    build_store(chats, CHAT, [[user_message("hi"), assistant_step("hello")]], corrupt=True)
    path = str(transcript(projects, CHAT))
    result = adapter.read_session(path, None)
    tool_end = next(u for u in result.updates if u["sessionUpdate"] == "tool_call_update")
    assert tool_end["rawOutput"] == "" and tool_end["status"] == "completed"
    assert "reading its transcript instead" in caplog.text


def acp_store(tmp_path: Path, config: Path, *, corrupt: bool = False, started: int = MS) -> Path:
    """`acp-sessions/<chat>/store.db` in hage's config folder: the store a created chat keeps."""
    turns = [
        [user_message("Say hello", started), shell_step("call-1", "echo hello", "hello\n", started)]
    ]
    built = build_store(tmp_path / "scratch", CHAT, turns, corrupt=corrupt)
    target = config / "acp-sessions" / CHAT / "store.db"
    target.parent.mkdir(parents=True)
    shutil.move(str(built), target)
    return target


def test_a_created_chat_is_read_from_its_acp_store(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    assert adapter.read_path_for(CHAT) == str(store)
    first = adapter.read_session(str(store), None)
    assert any(u.get("rawOutput") == "hello\n" for u in first.updates)
    assert adapter.read_session(str(store), first.cursor).updates == []
    assert adapter.read_tail(str(store)).updates


def test_a_created_chat_whose_store_fails_its_guard_has_nothing_to_read(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config, corrupt=True)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    with pytest.raises(OperationUnavailable, match="cannot be read"):
        adapter.read_session(str(store), None)


async def test_session_read_of_a_created_chat_reads_its_acp_store(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        read = await call(paths, "session.read", {"sessionId": "s_c"})
    assert read["path"] == str(config / "acp-sessions" / CHAT / "store.db")
    assert any(u.get("rawOutput") == "hello\n" for u in read["updates"])


async def test_a_created_chat_has_activity_and_a_list_row_as_a_foreign_chat_has(
    tmp_path, roots, paths
):
    chats, projects = roots
    config = tmp_path / "config"
    acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        activity = await call(paths, "session.activity", {"sessionId": "s_c"})
        [row] = (await call(paths, "session.list"))["sessions"]
    assert len(activity["entries"]) == 1
    assert activity["entries"][0]["startOffset"] is not None
    assert row["readable"] is True
    assert row["transcript"] == str(config / "acp-sessions" / CHAT / "store.db")


async def test_a_chat_whose_transcript_is_gone_still_reads_its_store(roots, paths):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.adopt(
            session_id="s_c",
            agent_type="cursor",
            agent_session_id=CHAT,
            cwd=WORKSPACE,
            transcript_path=str(path),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        path.unlink()
        read = await call(paths, "session.read", {"sessionId": "s_c"})
        activity = await call(paths, "session.activity", {"sessionId": "s_c"})
    assert any(u.get("rawOutput") == "hello\n" for u in read["updates"])
    assert len(activity["entries"]) == 2


async def test_a_created_chat_shows_its_branch_in_the_list(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    turns = [[user_message("Say hello"), assistant_step("hi")]]
    repo = raw(21, text(1, WORKSPACE) + text(2, "feature/x"))
    built = build_store(tmp_path / "scratch", CHAT, turns, root_extra=lambda _: repo)
    target = config / "acp-sessions" / CHAT / "store.db"
    target.parent.mkdir(parents=True)
    shutil.move(str(built), target)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        [row] = (await call(paths, "session.list"))["sessions"]
    assert row["branch"] == "feature/x"


async def test_a_created_chat_seeds_a_child_as_a_foreign_chat_does(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    acp_store(tmp_path, config)
    cursor = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    fake = FakeAdapter()
    async with running_daemon(paths, fake, adapters={"fake": fake, "cursor": cursor}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        child = await call(
            paths, "session.new", {"parent": "s_c", "agent": "fake", "start": "seed"}
        )
    assert child["start"] == "seed"


async def test_a_created_chat_feeds_its_messages_to_an_extractor(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    cursor = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    extractor(paths)
    async with running_daemon(paths, FakeAdapter()) as d:
        await settle(d)
    acp_store(tmp_path, config, started=int(time.time() * 1000))
    async with running_daemon(paths, FakeAdapter(), adapters={"cursor": cursor}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        await settle(d)
        d.feed.poke("s_c")
        await settle(d)
        [messages] = [b["messages"] for b in batches(d)]
        assert d.store.get("s_c").transcript_path is None
    assert [m["type"] for m in messages] == ["text", "tool", "result"]
    assert messages[0]["text"] == "Say hello" and messages[2]["text"] == "hello\n"
    assert all(m["ref"]["offset"] is not None for m in messages)


async def test_a_store_that_grows_feeds_each_message_once(tmp_path, roots, paths):
    chats, projects = roots
    cursor = CursorAdapter(chats=str(chats), projects=str(projects))
    first = [user_message("Say hello"), assistant_step("Running it.")]
    build_store(chats, CHAT, [first])
    extractor(paths)
    async with running_daemon(paths, FakeAdapter(), adapters={"cursor": cursor}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        await settle(d)
        d.feed.poke("s_c")
        await settle(d)
        build_store(chats, CHAT, [first, [user_message("Thanks"), assistant_step("Welcome.")]])
        d.feed.poke("s_c")
        await settle(d)
        texts = [m["text"] for b in batches(d) for m in b["messages"] if m["type"] == "text"]
    assert texts == ["Thanks", "Welcome."]


async def test_a_running_tool_feeds_its_result_once_when_it_completes(tmp_path, roots, paths):
    chats, projects = roots
    cursor = CursorAdapter(chats=str(chats), projects=str(projects))
    running = [user_message("Run it"), tool_step("c1", 1, text(1, "echo hello"), b"")]
    build_store(chats, CHAT, [running])
    extractor(paths)
    async with running_daemon(paths, FakeAdapter(), adapters={"cursor": cursor}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        await settle(d)
        d.feed.poke("s_c")
        await settle(d)
        build_store(
            chats, CHAT, [[user_message("Run it"), shell_step("c1", "echo hello", "hello\n")]]
        )
        d.feed.poke("s_c")
        await settle(d)
        results = [m for b in batches(d) for m in b["messages"] if m["type"] == "result"]
    assert [(m["text"], m["failed"]) for m in results] == [("hello\n", False)]


def test_a_write_to_a_stores_wal_changes_what_its_readers_key_on(tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    before = _stat_key(str(store), None)
    (tmp_path / "store.db-wal").write_bytes(b"new writes")
    assert _stat_key(str(store), None) != before


def test_a_write_to_a_stores_wal_changes_the_prose_and_inferred_snapshots(tmp_path):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    prose_ext, inferred_ext = builtin("prose"), builtin("inferred")
    before = (prose_ext._seen(str(store), None), inferred_ext._seen(str(store), None))
    (tmp_path / "store.db-wal").write_bytes(b"new writes")
    assert prose_ext._seen(str(store), None) != before[0]
    assert inferred_ext._seen(str(store), None) != before[1]


def test_a_created_chat_has_the_prose_a_foreign_chat_has(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    assert read_prose(adapter, str(store))["firstMessage"] == "Say hello"


def test_a_range_of_a_store_read_gives_the_records_of_its_entries(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    scanned = scan_transcript(adapter, path, None, live=False)
    turn = scanned.changed[0]
    snapshot = snapshot_of(scanned.state)
    updates, truncated = read_range(
        adapter, path, scanned.inode, turn["start_offset"], None, 1 << 20, snapshot
    )
    assert updates[0]["sessionUpdate"] == "user_message_chunk"
    assert truncated is False


def test_a_range_of_a_store_that_grew_still_reads_its_turn(adapter, roots):
    chats, projects = roots
    store = one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    scanned = scan_transcript(adapter, path, None, live=False)
    fresh = build_store(
        chats.parent / "scratch",
        CHAT,
        [[user_message("Say hello"), shell_step("call-1", "echo hello", "changed\n")]],
    )
    store.write_bytes(fresh.read_bytes())
    updates, _ = read_range(
        adapter,
        path,
        scanned.inode,
        scanned.changed[0]["start_offset"],
        None,
        1 << 20,
        snapshot_of(scanned.state),
    )
    assert updates[0]["sessionUpdate"] == "user_message_chunk"
    assert any(u.get("rawOutput") == "changed\n" for u in updates)


def test_a_range_of_a_store_that_was_replaced_is_gone(adapter, roots):
    chats, projects = roots
    store = one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    scanned = scan_transcript(adapter, path, None, live=False)
    replacement = store.parent / "replacement.db"
    shutil.copy(store, replacement)
    os.replace(replacement, store)
    with pytest.raises(RangeGone):
        read_range(
            adapter,
            path,
            scanned.inode,
            scanned.changed[0]["start_offset"],
            None,
            1 << 20,
            snapshot_of(scanned.state),
        )


async def test_the_turn_sweep_scans_a_created_chat_from_its_store(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        await d._warm_read_paths(d.store.list())
        targets = d._turn_targets({"s_c"})
    assert targets["s_c"][1] == str(store)


async def test_a_session_list_poll_finds_no_read_path_again(tmp_path, roots, paths):
    """Concern 30: a session's store is found by a glob. A poll reads what the first found."""
    chats, projects = roots
    config = tmp_path / "config"
    acp_store(tmp_path, config)
    cursor = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    seen: list[str] = []
    real = cursor.read_path_for

    def counted(agent_session_id):
        seen.append(agent_session_id)
        return real(agent_session_id)

    cursor.read_path_for = counted
    async with running_daemon(paths, FakeAdapter(), adapters={"cursor": cursor}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        [first] = (await call(paths, "session.list"))["sessions"]
        seen.clear()
        [again] = (await call(paths, "session.list"))["sessions"]
    assert first["transcript"] == again["transcript"] and first["transcript"]
    assert seen == []


async def test_a_created_chat_gives_the_records_of_its_entries(tmp_path, roots, paths):
    chats, projects = roots
    config = tmp_path / "config"
    acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        activity = await call(paths, "session.activity", {"sessionId": "s_c"})
        got = await call(
            paths,
            "session.range",
            {"sessionId": "s_c", "start": activity["entries"][0]["startOffset"]},
        )
    assert got["updates"][0]["sessionUpdate"] == "user_message_chunk"


def test_the_records_of_a_created_chat_are_its_store_as_handoff_records(tmp_path, roots):
    chats, projects = roots
    config = tmp_path / "config"
    store = acp_store(tmp_path, config)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    entries = [(r["record"], r["said"]) for r in adapter.read_records(str(store))]
    items = list(cursor_records(entries))
    assert items[0] == ("user", "Say hello")
    assert [kind for kind, _ in items] == ["user", "calls"]


def test_the_transcript_normalizer_reads_user_query_and_stamps_the_minute():
    record = {
        "role": "user",
        "message": {
            "content": [
                {
                    "type": "text",
                    "text": "<timestamp>Monday, Nov 30, 2026, 9:15 AM (UTC+2)</timestamp>\n<user_query>\nHi there\n</user_query>",
                }
            ]
        },
    }
    (update,) = cursor_updates(record)
    assert update["content"]["text"] == "Hi there"
    assert update["provenance"] == "unknown"
    assert update["_meta"]["timestamp"] == user_stamp(record["message"]["content"][0]["text"])
    assert user_query("plain words") == "plain words"


def test_discovery_skips_subagents_and_keeps_one_row_per_chat_id(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    sub = path.parent / "subagents"
    sub.mkdir()
    (sub / "sub-1.jsonl").write_text("{}\n")
    os.utime(sub / "sub-1.jsonl", (1_000_000, 1_000_000))
    copy = transcript(projects, CHAT, slug="another-slug")
    os.utime(copy, (path.stat().st_mtime + 60, path.stat().st_mtime + 60))
    rows = adapter.enumerate_sessions(None)
    assert [r.agent_session_id for r in rows] == [CHAT]
    assert rows[0].path in {str(path), str(copy)}
    assert rows[0].cwd == WORKSPACE


def test_a_subagent_transcript_is_activity_of_its_session(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    sub = path.parent / "subagents"
    sub.mkdir()
    child = sub / "sub-1.jsonl"
    child.write_text("{}\n")
    later = path.stat().st_mtime + 3600
    os.utime(child, (later, later))
    (row,) = adapter.enumerate_sessions(None)
    assert row.last_activity_at >= later


def test_the_title_comes_from_meta_and_is_read_again_only_when_meta_changes(adapter, roots):
    chats, _ = roots
    one_turn_store(chats)
    assert adapter.reported_title(CHAT) == "Example chat"
    meta = next(chats.glob(f"*/{CHAT}/meta.json"))
    meta.write_text(json.dumps({"cwd": WORKSPACE, "title": "Renamed", "updatedAtMs": MS}))
    assert adapter.reported_title(CHAT) == "Renamed"


def process(argv: tuple[str, ...], open_files: tuple[str, ...]) -> ProcessHandle:
    return ProcessHandle(pid=4242, argv=argv, open_files=open_files, ppid=1)


def test_a_tui_holding_its_store_is_the_session_and_the_argv_is_not_read(adapter, roots):
    chats, projects = roots
    store = one_turn_store(chats)
    transcript(projects, CHAT)
    handle = process(
        (
            "cursor-agent",
            "--disable-sigusr1",
            "--use-system-ca",
            VERSIONS_INDEX,
            "--resume=ffffffff-0000-0000-0000-000000000000",
        ),
        (str(store),),
    )
    (found,) = adapter.recognize_processes(handle)
    assert found.agent_session_id == CHAT
    assert found.terminal == "own"
    assert found.cwd == WORKSPACE


def test_a_persist_agent_has_no_known_terminal(adapter, roots):
    chats, _ = roots
    store = one_turn_store(chats)
    handle = process(
        ("node", VERSIONS_INDEX, "--cursor-persist-restore", "abc", "cursor-x"), (str(store),)
    )
    (found,) = adapter.recognize_processes(handle)
    assert found.terminal == "none"


@pytest.mark.parametrize("tui_first", [True, False])
async def test_a_chat_a_persist_agent_also_writes_stays_a_shared_writers_beside_its_tui(
    adapter, roots, paths, live_pid, tui_first
):
    """Only an adapter that asks for it lets a terminal of its own beat a shared writer: a take
    over of the TUI here would leave the persist agent writing the chat."""
    chats, _ = roots
    store = one_turn_store(chats)
    persist = await asyncio.create_subprocess_exec("sleep", "60")
    handles = [
        ProcessHandle(
            pid=live_pid, argv=("cursor-agent", VERSIONS_INDEX), open_files=(str(store),)
        ),
        ProcessHandle(
            pid=persist.pid,
            argv=("node", VERSIONS_INDEX, "--cursor-persist-restore", "abc", "cursor-x"),
            open_files=(str(store),),
        ),
    ]
    if not tui_first:
        handles.reverse()
    try:
        async with running_daemon(
            paths, None, scan=lambda: list(handles), adapters={"cursor": adapter}
        ):
            await call(paths, "session.discover", {"since": 0})
            (row,) = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
            assert (row["sharedWriter"], row["noTerminal"]) == (True, True)
    finally:
        persist.kill()
        await persist.wait()


def test_a_store_with_no_meta_is_a_subagent_and_not_a_session(adapter, roots):
    chats, _ = roots
    store = one_turn_store(chats)
    (store.parent / "meta.json").unlink()
    handle = process(("cursor-agent", VERSIONS_INDEX), (str(store),))
    assert adapter.recognize_processes(handle) == []


def test_a_store_of_another_home_is_not_adopted(adapter, roots, tmp_path):
    other = tmp_path / "elsewhere"
    store = one_turn_store(other)
    handle = process(("cursor-agent", VERSIONS_INDEX), (str(store),))
    assert adapter.recognize_processes(handle) == []


def test_the_worker_server_is_no_session():
    handle = process(("node", VERSIONS_INDEX, "worker-server"), ())
    assert not CursorSignature(names=("cursor-agent",), interpreters=("node",)).matches(handle)


def test_resume_argv_needs_a_conversation_on_disk(adapter, roots):
    chats, projects = roots
    assert adapter.resume_argv({"agentSessionId": CHAT}) is None
    one_turn_store(chats)
    assert adapter.resume_argv({"agentSessionId": CHAT}) == ["cursor-agent", f"--resume={CHAT}"]


def test_resume_argv_reads_the_transcript_a_row_carries(adapter, roots, tmp_path, monkeypatch):
    transcript = tmp_path / "chat.jsonl"
    transcript.write_text("{}")
    monkeypatch.setattr(adapter, "_acp_store", lambda chat: None)
    looked_up: list[str] = []
    monkeypatch.setattr(adapter, "_conversation", lambda chat: looked_up.append(chat))
    row = {"agentSessionId": CHAT, "transcript": str(transcript)}
    assert adapter.resume_argv(row) == ["cursor-agent", f"--resume={CHAT}"]
    assert looked_up == []


def test_the_store_check_is_ok_for_a_readable_store_and_broken_for_one_it_cannot_read(
    adapter, roots
):
    chats, _ = roots
    checks, _ = adapter.checks()
    store_check = next(c for c in checks if c.id == "cursor-store")
    assert store_check.probe(None).state == "ok"
    build_store(chats, CHAT, [[user_message("hi"), num(9, 1)]])
    found = store_check.probe(None)
    assert found.state == "broken" and "hage shows transcripts" in found.reason
    assert found.found.endswith(f"{CHAT}/store.db")
    assert "do not use" not in store_check.fix.text


# -- the handoff reader (#176): a seeded child reads the transcript's text and calls ------


def test_the_handoff_reads_the_transcript_text_and_calls():
    from hage.extensions.cursor.transcripts import cursor_records

    entries = [
        (
            {
                "role": "user",
                "message": {
                    "content": [{"type": "text", "text": "<user_query>say hi</user_query>"}]
                },
            },
            None,
        ),
        (
            {
                "role": "assistant",
                "message": {
                    "content": [
                        {"type": "text", "text": "hello"},
                        {"type": "tool_use", "name": "Shell", "input": {"command": "ls"}},
                    ]
                },
            },
            None,
        ),
        ({"type": "turn_ended", "status": "success"}, None),
    ]
    items = list(cursor_records(entries))
    assert [kind for kind, _ in items] == ["user", "assistant", "calls"]
    assert items[0][1] == "say hi" and items[1][1] == "hello"


# -- the git branch (#780): root field 21 holds the tracked repo and its branch -----------


def test_the_branch_is_the_one_the_chats_tracked_repo_was_on(adapter, roots):
    chats, projects = roots
    tracked = raw(21, text(1, WORKSPACE) + text(2, "feature-x"))
    build_store(
        chats,
        CHAT,
        [[user_message("hi"), assistant_step("hello")]],
        root_extra=lambda blobs: tracked,
    )
    assert adapter.branch(str(transcript(projects, CHAT))) == "feature-x"
    one_turn_store(chats)
    assert adapter.branch(str(transcript(projects, CHAT))) is None


# -- subagents, background jobs, skill uses and plan (#791) --------------------------------

CHILD = "9aaede69-5067-4ef3-81e4-20984f696311"
TASK, SHELL, READ = 19, 1, 8
SKILL_PATH = f"{WORKSPACE}/.agents/skills/probe-skill/SKILL.md"


def child_store(chats: Path, parent: str = CHAT) -> Path:
    """A subagent's store: its own chat id, its parent in `subagentInfo`, and no `meta.json`."""
    info = {"subagentInfo": {"parentAgentId": parent, "typeName": "explore"}}
    return build_store(
        chats,
        CHILD,
        [[user_message("Count the files"), assistant_step("Counted one file.", MS + 4000)]],
        meta_extra=info,
        meta_json=False,
    )


def task_store(chats: Path) -> Path:
    task = tool_step(
        "toolu-task",
        TASK,
        text(1, "Count files") + text(2, "Count the files in the folder"),
        raw(1, text(2, CHILD) + num(4, 7345)),
    )
    return build_store(chats, CHAT, [[user_message("Count the files with a subagent"), task]])


def test_a_subagent_is_listed_under_its_parent_with_its_type_and_last_step(adapter, roots):
    chats, projects = roots
    task_store(chats)
    child_store(chats)
    rows = adapter.subagents(str(transcript(projects, CHAT)), CHAT)
    (row,) = rows
    assert row["id"] == CHILD and row["toolUseId"] == "toolu-task"
    assert row["type"] == "explore" and row["description"] == "Count files"
    assert row["state"] == "done"
    assert row["lastStep"] == "Counted one file."
    assert row["startedAt"] == MS / 1000 and row["endedAt"] == (MS + 9) / 1000


def test_a_subagent_store_is_no_session_of_its_own(adapter, roots):
    chats, projects = roots
    task_store(chats)
    child = child_store(chats)
    transcript(projects, CHAT)
    assert [r.agent_session_id for r in adapter.enumerate_sessions(None)] == [CHAT]
    handle = process(("cursor-agent", VERSIONS_INDEX), (str(child),))
    assert adapter.recognize_processes(handle) == []


def test_a_subagent_is_not_read_for_a_chat_with_no_store(adapter, roots):
    assert adapter.subagents(None, None) is None
    assert adapter.subagents(None, CHAT) is None


def background_store(
    chats: Path,
    shell_id: str = "419292",
    *,
    chat: str = CHAT,
    meta_extra: dict | None = None,
    pid: int | None = None,
) -> Path:
    """A shell call that moved to the background: its result names the terminal and the pid,
    by default one that runs."""
    args = text(1, "sleep 8") + text(15, "Sleep 8s")
    result = raw(1, num(9, int(shell_id)) + num(11, os.getpid() if pid is None else pid))
    return build_store(
        chats,
        chat,
        [[user_message("Sleep in the background"), tool_step("toolu-shell", SHELL, args, result)]],
        meta_extra=meta_extra,
    )


def terminal(projects: Path, shell_id: str, body: str) -> Path:
    folder = projects / "workspace-example" / "terminals"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{shell_id}.txt"
    path.write_text(body)
    return path


FINISHED = """---
pid: 987
command: "sleep 8"
status: succeeded
---
done
---
exit_code: 0
elapsed_ms: 8583
ended_at: 2026-11-29T18:20:06.666Z
---
"""


def test_a_background_shell_is_a_job_that_ends_with_its_terminal_file(adapter, roots):
    chats, projects = roots
    background_store(chats)
    transcript(projects, CHAT)
    terminal(projects, "419292", FINISHED)
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["id"] == "419292" and job["toolUseId"] == "toolu-shell"
    assert job["label"] == "Sleep 8s" and job["command"] == "sleep 8"
    assert job["state"] == "done" and job["exitCode"] == 0
    assert job["output"] == "done"
    assert job["endedAt"] > 0


def test_a_background_shell_without_its_footer_is_running(adapter, roots):
    chats, projects = roots
    background_store(chats)
    terminal(projects, "419292", "---\npid: 987\n---\nstill going\n")
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["state"] == "running" and job["exitCode"] is None


def test_a_background_shell_whose_process_is_gone_without_its_footer_has_ended(adapter, roots):
    chats, projects = roots
    gone = subprocess.Popen(["true"])
    gone.wait()
    background_store(chats, pid=gone.pid)
    terminal(projects, "419292", f"---\npid: {gone.pid}\n---\nstill going\n")
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["state"] == "ended" and job["exitCode"] is None and job["output"] == "still going"


def test_a_killed_background_shell_is_stopped(adapter, roots):
    chats, projects = roots
    background_store(chats)
    footer = "---\nexit_code: unknown\nelapsed_ms: 24221\nended_at: 2026-12-22T09:37:14.404Z\n---\n"
    terminal(projects, "419292", "---\npid: 312\nstatus: failed\n---\nslept\n\n" + footer)
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["state"] == "stopped" and job["exitCode"] is None
    assert job["endedAt"] == datetime(2026, 12, 22, 9, 37, 14, 404000, tzinfo=UTC).timestamp()
    assert job["output"] == "slept"


def long_output(lines: int) -> str:
    return "".join(f"log line {n:07d}\n" for n in range(lines))


def test_a_long_running_shell_is_read_quickly_and_clipped(adapter, roots):
    chats, projects = roots
    background_store(chats)
    output = long_output(7_000)
    terminal(projects, "419292", "---\npid: 987\n---\n" + output)
    started = time.monotonic()
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    elapsed = time.monotonic() - started
    assert elapsed < 1
    assert job["state"] == "running" and job["exitCode"] is None
    assert job["output"] == output.rstrip("\n")[-OUTPUT_LIMIT:]


def test_a_long_finished_shell_keeps_its_exit_code_and_output_tail(adapter, roots):
    chats, projects = roots
    background_store(chats)
    output = long_output(200_000)
    footer = "---\nexit_code: 3\nelapsed_ms: 8583\nended_at: 2026-11-29T18:20:06.666Z\n---\n"
    terminal(projects, "419292", "---\npid: 987\n---\n" + output + footer)
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["state"] == "failed" and job["exitCode"] == 3 and job["endedAt"] > 0
    assert job["output"] == output.rstrip("\n")[-OUTPUT_LIMIT:]


@pytest.mark.parametrize("footer", ["", FINISHED[FINISHED.index("---\nexit_code") :]])
def test_a_shell_with_a_very_long_command_shows_only_its_output(adapter, roots, footer):
    chats, projects = roots
    background_store(chats)
    header = f'---\npid: 987\ncommand: "cat <<EOF\n{"x" * 70_000}\nEOF"\n---\n'
    terminal(projects, "419292", header + "out\n" + footer)
    (job,) = adapter.background_jobs(str(transcript(projects, CHAT)), CHAT)
    assert job["output"] == "out"


async def test_a_created_cursor_chats_rails_read_the_subagent_store(paths, roots, tmp_path):
    chats, projects = roots
    config = tmp_path / "config"
    parent = task_store(config / "chats")
    acp_store = config / "acp-sessions" / CHAT / "store.db"
    acp_store.parent.mkdir(parents=True)
    parent.rename(acp_store)
    background_store(
        config / "chats",
        chat=CHILD,
        meta_extra={"subagentInfo": {"parentAgentId": CHAT, "typeName": "generalPurpose"}},
    )
    terminal(projects, "419292", "---\npid: 987\n---\nstill going\n")
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_cursor",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode="auto",
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_cursor", CHAT)
        params = {"sessionId": "s_cursor"}
        (row,) = (await call(paths, "session.list", {"subagents": True}))["sessions"]
        (sub,) = row["subagents"]
        jobs = await call(paths, "session.backgroundJobs", params)
        assert (sub["id"], sub["type"], len(jobs["backgroundJobs"])) == (
            CHILD,
            "generalPurpose",
            1,
        )
        (job,) = jobs["backgroundJobs"]
        assert (job["state"], job["subagentId"], job["subagentLabel"]) == (
            "running",
            CHILD,
            "Count files",
        )


def test_a_read_of_a_skill_file_is_a_skill_use_of_the_model(adapter, roots):
    chats, projects = roots
    args = text(1, SKILL_PATH)
    build_store(
        chats,
        CHAT,
        [[user_message("Use the probe skill"), tool_step("toolu-read", READ, args, b"", MS)]],
    )
    (use,) = adapter.skills(str(transcript(projects, CHAT)), CHAT)
    assert use["short"] == "probe-skill" and use["origin"] == "model"
    assert use["at"] == MS / 1000 and use["subagentId"] is None


def test_the_root_todos_are_the_plan_progress(adapter, roots):
    chats, projects = roots

    def todos(blobs: Blobs) -> bytes:
        def item(content: str, status: int) -> bytes:
            return text(2, content) + num(3, status) + num(5, MS)

        return b"".join(raw(3, blobs.put(item(c, s))) for c, s in [("Count", 3), ("Report", 2)])

    build_store(chats, CHAT, [[user_message("Plan it")]], root_extra=todos)
    plan = adapter.plan(str(transcript(projects, CHAT)), CHAT)
    assert plan["done"] == 1 and plan["total"] == 2
    assert plan["current"] == "Report"
    assert [i["status"] for i in plan["items"]] == ["completed", "in_progress"]


def test_a_chat_with_no_store_has_no_readers(adapter, roots):
    chats, projects = roots
    path = str(transcript(projects, CHAT))
    assert adapter.background_jobs(path, CHAT) is None
    assert adapter.skills(path, CHAT) is None
    assert adapter.plan(path, CHAT) is None


def archive_of(messages: list[dict]) -> Callable[[Blobs], bytes]:
    """A summary of the first turns: its archive holds the model's messages, as JSON."""

    def build(blobs: Blobs) -> bytes:
        refs = [blobs.put(json.dumps(m).encode()) for m in messages]
        archive = blobs.put(b"".join(raw(1, ref) for ref in refs))
        summary = blobs.put(text(1, "Summary: the first two questions."))
        return raw(6, summary) + raw(13, archive)

    return build


def query(words: str) -> dict:
    body = f"<timestamp>Monday, Nov 30, 2026, 2:22 AM (UTC+8)</timestamp>\n<user_query>\n{words}\n</user_query>"
    return {"role": "user", "content": [{"type": "text", "text": body}]}


def test_a_summary_is_a_compaction_after_the_last_turn_it_archives(roots):
    chats, _ = roots
    turns = [
        [user_message("first")],
        [user_message("second"), assistant_step("answer two")],
        [user_message("third"), assistant_step("answer three")],
    ]
    archived = [query("first"), {"role": "assistant", "content": []}, query("second")]
    store = build_store(chats, CHAT, turns, root_extra=archive_of(archived))
    updates = cursor_store.chat_updates(str(store), CHAT)
    kinds = [u["sessionUpdate"] for u in updates]
    assert kinds == [
        "user_message_chunk",
        "turn_end",
        "user_message_chunk",
        "agent_message_chunk",
        "turn_end",
        "compaction",
        "user_message_chunk",
        "agent_message_chunk",
    ]
    compaction = updates[5]
    assert compaction["content"]["text"].startswith("Summary: the first two")
    assert "timestamp" in compaction["_meta"]


def test_a_store_summary_is_the_latest_compaction_at_its_offset(adapter, roots):
    chats, _ = roots
    turns = [
        [user_message("first")],
        [user_message("second"), assistant_step("answer two")],
        [user_message("third"), assistant_step("answer three")],
    ]
    archived = [query("first"), {"role": "assistant", "content": []}, query("second")]
    store = build_store(chats, CHAT, turns, root_extra=archive_of(archived))
    updates = cursor_store.chat_updates(str(store), CHAT)
    summary = next(u for u in updates if u["sessionUpdate"] == "compaction")

    cursor = adapter.latest_compaction(str(store))

    assert cursor is not None
    assert cursor.offset == summary["_meta"]["offset"]
    assert cursor.offset < updates[-1]["_meta"]["offset"]


def test_a_store_with_no_summary_has_no_latest_compaction(adapter, roots):
    chats, _ = roots
    store = one_turn_store(chats)

    assert adapter.latest_compaction(str(store)) is None


def test_a_jsonl_chat_has_no_latest_compaction(adapter, roots):
    _, projects = roots
    path = transcript(projects, CHAT)

    assert adapter.latest_compaction(str(path)) is None


def test_the_transcripts_turn_ended_ends_the_last_turn(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    lines = [line for line in path.read_text().splitlines() if '"turn_ended"' not in line]
    path.write_text(
        "\n".join(lines + [json.dumps({"type": "turn_ended", "status": "success"})]) + "\n"
    )
    last = adapter.read_session(str(path), None).updates[-1]
    assert last["sessionUpdate"] == "turn_end" and last["reason"] == "completed"
    assert last["stopReason"] == "success"


def test_a_running_turn_has_no_end_marker_from_the_transcript(adapter, roots):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    lines = [line for line in path.read_text().splitlines() if '"turn_ended"' not in line]
    path.write_text("\n".join(lines) + "\n")
    last = adapter.read_session(str(path), None).updates[-1]
    assert last["sessionUpdate"] == "agent_message_chunk"


# -- fidelity (#807): a store that fails its guard reads as a reduced session ---------------


def test_a_chat_with_no_store_is_reduced_and_one_with_no_transcript_is_not(adapter, roots):
    chats, projects = roots
    path = str(transcript(projects, CHAT))
    assert adapter.fidelity(path) == "reduced"
    assert adapter.fidelity(str(projects / "none" / f"{CHAT}.jsonl")) is None
    one_turn_store(chats)
    assert adapter.fidelity(path) is None


def test_the_fidelity_is_reduced_only_while_the_store_fails_its_guard(adapter, roots):
    chats, projects = roots
    path = str(transcript(projects, CHAT))
    one_turn_store(chats)
    assert adapter.fidelity(path) is None
    build_store(chats, CHAT, [[user_message("hi"), assistant_step("hello")]], corrupt=True)
    assert adapter.fidelity(path) == "reduced"
    one_turn_store(chats)
    assert adapter.fidelity(path) is None


def test_the_guard_runs_again_only_when_the_store_changed(adapter, roots, monkeypatch):
    chats, projects = roots
    path = str(transcript(projects, CHAT))
    one_turn_store(chats)
    reads = []
    real = cursor_store.chat_updates

    def counted(*args, **kwargs):
        reads.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(cursor_store, "chat_updates", counted)
    assert adapter.fidelity(path) is None and adapter.fidelity(path) is None
    assert len(reads) == 1


async def test_the_fidelity_read_runs_off_the_daemon_loop(roots, paths):
    """Concern 30: the store guard reads the whole chat, so the daemon reads it in a thread."""
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    loop_thread = threading.get_ident()
    seen: list[int] = []

    class Recording(CursorAdapter):
        def fidelity(self, transcript_path, agent_session_id=None):
            seen.append(threading.get_ident())
            return super().fidelity(transcript_path, agent_session_id)

    adapter = Recording(chats=str(chats), projects=str(projects))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.adopt(
            session_id="s_c",
            agent_type="cursor",
            agent_session_id=CHAT,
            cwd=WORKSPACE,
            transcript_path=str(path),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        await call(paths, "session.list", {"ids": ["s_c"]})
    assert seen and loop_thread not in seen


async def test_a_reduced_chat_is_reduced_in_the_list_the_read_and_the_cli(roots, paths, capsys):
    chats, projects = roots
    one_turn_store(chats)
    path = transcript(projects, CHAT)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.adopt(
            session_id="s_c",
            agent_type="cursor",
            agent_session_id=CHAT,
            cwd=WORKSPACE,
            transcript_path=str(path),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        before = d._world_of([d.store.get("s_c")])
        listed = await call(paths, "session.list", {"ids": ["s_c"]})
        assert listed["sessions"][0]["fidelity"] is None
        build_store(chats, CHAT, [[user_message("hi"), assistant_step("hello")]], corrupt=True)
        assert d._world_of([d.store.get("s_c")]) != before
        listed = await call(paths, "session.list", {"ids": ["s_c"]})
        assert listed["sessions"][0]["fidelity"] == "reduced"
        read = await call(paths, "session.read", {"sessionId": "s_c"})
        assert read["fidelity"] == "reduced"
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        assert "reduced fidelity" in capsys.readouterr().out
        assert await _main(["--home", str(paths.home), "read", "s_c", "--peek"]) == 0
        assert "reduced fidelity" in capsys.readouterr().err


# -- the sign-in and process-file checks (#865) -------------------------------------


def fake_status(tmp_path: Path, body: str) -> str:
    script = tmp_path / "cursor-agent"
    script.write_text(f"#!/bin/sh\ncat <<'JSON'\n{body}\nJSON\n")
    script.chmod(0o755)
    return str(script)


def test_the_login_check_reads_is_authenticated_not_the_exit_code(tmp_path, roots):
    chats, projects = roots
    signed_out = fake_status(tmp_path, '{"status": "unauthenticated", "isAuthenticated": false}')
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), command=signed_out)
    checks, _ = adapter.checks()
    login = next(c for c in checks if c.id == "cursor-login")
    found = login.probe(None)
    assert found.state == "broken" and found.reason == "not signed in"

    signed_in = fake_status(tmp_path, '{"status": "authenticated", "isAuthenticated": true}')
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), command=signed_in)
    checks, _ = adapter.checks()
    login = next(c for c in checks if c.id == "cursor-login")
    assert login.probe(None).state == "ok"


def test_an_older_cursor_agent_without_json_status_is_unknown_not_signed_out(tmp_path, roots):
    chats, projects = roots
    text_only = fake_status(tmp_path, "Logged in as someone@example.com")
    adapter = CursorAdapter(chats=str(chats), projects=str(projects), command=text_only)
    checks, _ = adapter.checks()
    login = next(c for c in checks if c.id == "cursor-login")
    found = login.probe(None)
    assert found.state == "unknown" and "cannot tell" in found.reason


def test_the_process_files_check_is_broken_on_linux_and_ok_on_macos():
    from hage.extensions.cursor.adapter import process_files_found

    linux = process_files_found("linux")
    assert linux.state == "broken"
    assert "NOFD" in linux.reason and "not matched" in linux.reason
    assert process_files_found("darwin").state == "ok"


def test_the_linux_live_feature_is_unavailable_on_linux(roots):
    from hage.extensions.cursor.adapter import LIVE, PROCESS_FILES, process_files_found

    adapter = CursorAdapter(chats=str(roots[0]), projects=str(roots[1]))
    checks, features = adapter.checks()
    assert LIVE in features and PROCESS_FILES in {c.id for c in checks}
    assert process_files_found("linux").state == "broken"


def test_the_process_cleanup_feature_needs_ps_and_a_folder_reader(roots, monkeypatch):
    from hage.extensions.cursor import adapter as cursor_adapter

    adapter = CursorAdapter(chats=str(roots[0]), projects=str(roots[1]))
    checks, features = adapter.checks()
    assert cursor_adapter.PROCESS_CLEANUP in features
    assert cursor_adapter.FOLDER_READER in {c.id for c in checks}
    monkeypatch.setattr(cursor_adapter.os.path, "isdir", lambda path: False)
    monkeypatch.setattr(cursor_adapter.shutil, "which", lambda name: None)
    assert adapter._folder_reader_found(None).state == "missing"
    monkeypatch.setattr(cursor_adapter.shutil, "which", lambda name: "/usr/sbin/lsof")
    assert adapter._folder_reader_found(None).state == "ok"


async def test_a_replay_scan_of_a_store_from_its_summary_is_the_scan_from_the_start(roots, paths):
    chats, projects = roots
    turns = [
        [user_message("first")],
        [user_message("second"), assistant_step("answer two")],
        [user_message("third"), assistant_step("answer three")],
    ]
    archived = [query("first"), {"role": "assistant", "content": []}, query("second")]
    store = build_store(chats, CHAT, turns, root_extra=archive_of(archived))
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    key = (str(store), 0, True)
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        from_summary = await d._replay_scan(adapter, key)
        d._replay_scans.clear()
        adapter.latest_compaction = None
        from_start = await d._replay_scan(adapter, key)
    assert from_summary == from_start
    assert any(u["sessionUpdate"] == "compaction" for u in from_summary)


async def fresh_size(d, session_id: str) -> int | None:
    await d._fresh_size(session_id)
    return d._transcript_size(session_id)


def journal_turn(d, session_id: str, prompt: str, size: int | None) -> None:
    request_id = f"r-{prompt}"
    start = {"sessionUpdate": "turn_started", "requestId": request_id, "from": "cli"}
    d.journal.append(
        session_id,
        {"sessionId": session_id, "update": {**start, "prompt": prompt}},
        transcript_size=size,
    )
    end = {"sessionUpdate": "turn_ended", "requestId": request_id, "stopReason": "end_turn"}
    d.journal.append(session_id, {"sessionId": session_id, "update": end})


def test_a_jsonl_only_cursor_chat_replays_within_a_byte_budget(adapter, roots):
    chats, projects = roots
    path = str(transcript(projects, CHAT))
    assert daemon_mod._budgeted(adapter, path) is True
    assert daemon_mod._replay_size(adapter, path, 500000) == (500000, True)


def test_a_store_chat_replay_reads_past_a_legacy_byte_size(adapter, roots):
    chats, projects = roots
    store = one_turn_store(chats)
    path = str(store)
    assert daemon_mod._budgeted(adapter, path) is False
    size, budgeted = daemon_mod._replay_size(adapter, path, 500000)
    assert budgeted is False and size > 10**15
    assert daemon_mod._replay_size(adapter, path, cursor_store.TURN_SPAN * 2) == (
        cursor_store.TURN_SPAN * 2,
        False,
    )


async def test_a_store_chat_with_a_legacy_journal_replays_its_history(tmp_path, roots, paths):
    chats, projects = roots
    store = one_turn_store(chats)
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        updates = await d._replay_scan(adapter, (str(store), 500000, False))
    assert "Say hello" in str(updates)


class _Agent:
    """A stand-in agent: a prompt ends at once, or when the test sets its gate."""

    agent_session_id = CHAT
    process_started_at = None

    def __init__(self, *, auto: bool = True) -> None:
        self.auto = auto
        self.gates: list[asyncio.Future[str]] = []

    async def prompt(self, text: str) -> str:
        if self.auto:
            return "end_turn"
        gate = asyncio.get_running_loop().create_future()
        self.gates.append(gate)
        return await gate


def _create_cursor_session(d) -> None:
    d.store.create_session(
        session_id="s_c",
        agent_type="cursor",
        origin="created",
        cwd=WORKSPACE,
        mode=None,
        created_at=time.time(),
    )
    d.store.bind_agent_session("s_c", CHAT)


def _origin(text_extension: str = "ext") -> dict:
    return {
        "from": "extension",
        "extension": text_extension,
        "sender": None,
        "hop": 0,
        "origin": None,
        "rule": None,
    }


async def test_a_turn_boundary_reads_the_store_off_the_loop(adapter, roots, paths, monkeypatch):
    """A turn's start reads the store's position in a thread, never on the loop. Its end is
    derived from its start, so the turn's end is not read at all (#869)."""
    chats, _ = roots
    build_store(chats, CHAT, [[user_message("first")]])
    loop_thread = threading.get_ident()
    read_on: list[int] = []
    position = adapter.journal_position

    def recording(path: str) -> int | None:
        read_on.append(threading.get_ident())
        return position(path)

    monkeypatch.setattr(adapter, "journal_position", recording)
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        _create_cursor_session(d)
        live = LiveSession("s_c", d.journal)
        live.agent = _Agent()
        d.live["s_c"] = live
        read_on.clear()
        await d._send_prompt(d.store.get("s_c"), "hello", _origin(), True)
        [turn] = d.store.turn_origins("s_c")
    assert read_on and loop_thread not in read_on
    assert len(read_on) == 1
    assert turn["transcript_offset"] == 2 * cursor_store.TURN_SPAN
    assert turn["end_offset"] == 3 * cursor_store.TURN_SPAN


async def test_a_queued_turn_does_not_move_the_end_of_the_turn_before(adapter, roots, paths):
    """Turn A's end is the start of the turn queued behind it, even when the store already
    holds that turn when A ends (its records were written before A's end was read) (#869)."""
    chats, _ = roots
    span = cursor_store.TURN_SPAN
    build_store(chats, CHAT, [[user_message("first")]])
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        _create_cursor_session(d)
        agent = _Agent(auto=False)
        live = LiveSession("s_c", d.journal)
        live.agent = agent
        d.live["s_c"] = live
        await d._send_prompt(d.store.get("s_c"), "second", _origin("a"), False)
        [turn_a] = live.turns
        build_store(chats, CHAT, [[user_message("first")], [user_message("second")]])
        await d._send_prompt(d.store.get("s_c"), "third", _origin("b"), False)
        [turn_b] = set(live.turns) - {turn_a}
        build_store(
            chats,
            CHAT,
            [[user_message("first")], [user_message("second")], [user_message("third")]],
        )
        agent.gates[0].set_result("end_turn")
        await asyncio.wait({turn_a})
        agent.gates[1].set_result("end_turn")
        await asyncio.wait({turn_b})
        first, queued = sorted(d.store.turn_origins("s_c"), key=lambda o: o["transcript_offset"])
    assert first["transcript_offset"] == 2 * span
    assert first["end_offset"] == 3 * span
    assert queued["transcript_offset"] == 3 * span


async def test_a_byte_transcript_turn_ends_its_origin_before_turn_ended_is_told(
    paths, tmp_path, monkeypatch
):
    """A byte transcript's end is its size as the turn ends: written synchronously, so the
    extensions see it when they are told the turn ended (#869)."""
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 40)
    async with running_daemon(paths, FakeAdapter()) as d:
        d.store.create_session(
            session_id="s_b",
            agent_type="fake",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.set_transcript("s_b", str(transcript))
        live = LiveSession("s_b", d.journal)
        live.agent = _Agent()
        d.live["s_b"] = live
        seen: list[tuple[str, list]] = []
        notify = d._notify_turn

        def recording(live_, event, *args, **kw):
            if event == "turn.ended":
                seen.append((event, d.store.turn_origins("s_b")))
            notify(live_, event, *args, **kw)

        monkeypatch.setattr(d, "_notify_turn", recording)
        await d._send_prompt(d.store.get("s_b"), "hello", _origin(), True)
    [(_, origins)] = seen
    [turn] = origins
    assert turn["end_offset"] == 40


async def test_a_store_turn_is_not_opened_from_the_unprompted_sink(
    adapter, roots, paths, monkeypatch
):
    """Only a byte transcript opens an unprompted turn: a store's start is read off the loop,
    and the sink cannot wait for it (#869)."""
    chats, _ = roots
    build_store(chats, CHAT, [[user_message("first")]])
    monkeypatch.setattr(adapter, "unprompted_turn_end", lambda body: "end_turn")
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        _create_cursor_session(d)
        d.journal.begin("s_c", transcript_size=None)
        live = LiveSession("s_c", d.journal)
        live.agent = _Agent()
        live.journaling = True
        d.live["s_c"] = live
        sink = d._sink_for(live, adapter)
        sink({"sessionId": "s_c", "update": {"sessionUpdate": "agent_message_chunk"}})
        kinds = [e["update"]["sessionUpdate"] for e in d.journal.read("s_c").entries]
    assert live.unprompted_turn is None
    assert "turn_started" not in kinds


async def test_a_session_that_leaves_live_forgets_its_position(adapter, roots, paths):
    chats, _ = roots
    build_store(chats, CHAT, [[user_message("first")]])
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        _create_cursor_session(d)
        live = LiveSession("s_c", d.journal)
        live.agent = _Agent()
        d.live["s_c"] = live
        await d._fresh_size("s_c")
        assert d._sizes["s_c"] == 2 * cursor_store.TURN_SPAN
        d._forget_position("s_c")
    assert "s_c" not in d._sizes and "s_c" not in d._size_locks


async def test_a_store_chat_replays_its_journal_from_the_compacted_turn(tmp_path, roots, paths):
    chats, projects = roots
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    first, second, third = (
        [user_message("first")],
        [user_message("second")],
        [user_message("third")],
    )
    archived = [query("first"), {"role": "assistant", "content": []}, query("second")]
    archived += [{"role": "assistant", "content": []}, query("third")]
    build_store(chats, CHAT, [first])
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        d.journal.begin("s_c", transcript_size=await fresh_size(d, "s_c"))
        journal_turn(d, "s_c", "second", await fresh_size(d, "s_c"))
        build_store(chats, CHAT, [first, second])
        journal_turn(d, "s_c", "third", await fresh_size(d, "s_c"))
        build_store(chats, CHAT, [first, second, third], root_extra=archive_of(archived))
        got: list[dict] = []
        await call(
            paths,
            "session.watch",
            {"sessionId": "s_c", "follow": False, "fromCompaction": True},
            on_notification=lambda _m, p: got.append(p),
        )
    updates = [p["update"] for p in got]
    assert updates[0]["sessionUpdate"] == "compaction"
    assert updates[0]["content"]["text"]
    assert [u["prompt"] for u in updates if u["sessionUpdate"] == "turn_started"] == ["third"]


def test_the_journal_position_of_an_unchanged_store_is_not_read_again(adapter, roots, monkeypatch):
    chats, projects = roots
    one_turn_store(chats)
    path = str(transcript(projects, CHAT))
    reads = []
    real = cursor_store.next_turn_offset

    def counted(*args, **kwargs):
        reads.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(cursor_store, "next_turn_offset", counted)
    first = adapter.journal_position(path)
    assert adapter.journal_position(path) == first and len(reads) == 1
    one_turn_store(chats, output="changed\n")
    assert adapter.journal_position(path) == first and len(reads) == 2


def test_the_next_turn_offset_is_where_the_next_turn_starts(adapter, roots):
    chats, _ = roots
    store = build_store(chats, CHAT, [[user_message("first")], [user_message("second")]])
    before = adapter.journal_position(str(store))
    build_store(
        chats, CHAT, [[user_message("first")], [user_message("second")], [user_message("third")]]
    )
    third = next(
        u
        for u in cursor_store.chat_updates(str(store), CHAT)
        if u["sessionUpdate"] == "user_message_chunk" and u["content"]["text"] == "third"
    )
    assert before == third["_meta"]["offset"]


def test_a_chat_with_no_store_has_no_journal_position(adapter, roots):
    _, projects = roots
    path = transcript(projects, CHAT)
    assert adapter.journal_position(str(path)) is None


async def test_a_store_chat_replays_from_the_start_with_the_turns_before_its_journal(
    tmp_path, roots, paths
):
    chats, projects = roots
    adapter = CursorAdapter(chats=str(chats), projects=str(projects))
    first, second = [user_message("first")], [user_message("second")]
    build_store(chats, CHAT, [first, second])
    async with running_daemon(paths, None, adapters={"cursor": adapter}) as d:
        d.store.create_session(
            session_id="s_c",
            agent_type="cursor",
            origin="created",
            cwd=WORKSPACE,
            mode=None,
            created_at=time.time(),
        )
        d.store.bind_agent_session("s_c", CHAT)
        d.journal.begin("s_c", transcript_size=await fresh_size(d, "s_c"))
        journal_turn(d, "s_c", "third", await fresh_size(d, "s_c"))
        got: list[dict] = []
        await call(
            paths,
            "session.watch",
            {"sessionId": "s_c", "follow": False},
            on_notification=lambda _m, p: got.append(p),
        )
    said = [
        p["update"]["content"]["text"]
        for p in got
        if p["update"]["sessionUpdate"] == "user_message_chunk"
    ]
    assert said == ["first", "second"]
    assert [p["update"].get("prompt") for p in got if "prompt" in p["update"]] == ["third"]
