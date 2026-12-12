"""The built-in `search` extension's messages kind in a daemon: the feed's text messages of a
session, found with its place, the one-session scope, the context of a hit, a gone transcript,
and the backfill of a session that was there before the extractor was on."""

from __future__ import annotations

import shutil
import time

import pytest
from conftest import call, running_daemon
from test_message_feed import FeedAdapter, World, answer, said, settle, stamp

from hage import extension_host
from hage.daemon import _ExtensionCore
from hage.extension_host import BUILTINS

ID = "search"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def search(paths, query: str = "", **params) -> dict:
    return await call(paths, f"ext.{ID}.search", {"query": query, **params})


async def turned_on(paths) -> None:
    """Load the extension with no transcript yet: its extractor is on from now, so a
    transcript written later is read from its first message."""
    async with running_daemon(paths, FeedAdapter()) as d:
        await settle(d)


async def test_a_text_message_is_found_with_its_session_and_role(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("the ledger totals are off"), answer("the rounding is wrong"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        out = await search(paths, "rounding", kinds=["messages"])
        sid = d.store.find_binding("fake", "a-1").session_id
    (hit,) = out["messages"]["hits"]
    assert (hit["sessionId"], hit["place"], hit["role"]) == (sid, "live", "agent")
    assert (hit["binding"], hit["match"], hit["transcriptGone"]) == ("fake/a-1", "text", False)


async def test_injected_text_and_tool_output_are_not_indexed(paths, tmp_path):
    await turned_on(paths)
    injected = {
        "sessionUpdate": "user_message_chunk",
        "provenance": "injected",
        "timestamp": stamp(),
        "content": {"type": "text", "text": "reminder zebra"},
    }
    tool = {
        "sessionUpdate": "tool_call",
        "toolCallId": "t1",
        "title": "Bash",
        "rawInput": {"command": "zebra"},
        "status": "pending",
        "timestamp": stamp(),
    }
    result = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "t1",
        "status": "completed",
        "rawOutput": "zebra output",
        "timestamp": stamp(),
    }
    w = World(tmp_path, injected, tool, result, answer("zebra kept"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        out = await search(paths, "zebra", kinds=["messages"])
    assert out["messages"]["count"] == 1
    assert "zebra kept" in out["messages"]["hits"][0]["snippet"]


async def test_a_session_scope_searches_only_its_messages(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("the rounding is wrong"), answer("agreed"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        scoped = await search(paths, "rounding", scope=sid, kinds=["sessions", "messages"])
    assert set(scoped) - {"meaning"} == {"messages"}
    assert [h["sessionId"] for h in scoped["messages"]["hits"]] == [sid]


async def test_context_gives_the_messages_around_a_hit(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("first"), answer("the rounding is wrong"), said("last"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        out = await search(paths, "rounding", kinds=["messages"])
        (hit,) = out["messages"]["hits"]
        around = await call(
            paths,
            f"ext.{ID}.context",
            {"hit": {"key": hit["key"]}, "before": 1, "after": 1},
        )
    assert [m["text"] for m in around["messages"]] == ["first", "the rounding is wrong", "last"]
    assert [m["hit"] for m in around["messages"]] == [False, True, False]
    assert around["transcriptGone"] is False


async def test_context_marks_the_query_in_each_message_and_names_the_session(paths, tmp_path):
    await turned_on(paths)
    w = World(
        tmp_path, said("why is the rounding off"), answer("the rounding is wrong"), said("ok")
    )
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        await call(paths, "session.describe", {"sessionId": sid, "description": "Fix the ledger"})
        out = await search(paths, "the rounding", kinds=["messages"])
        hit = next(h for h in out["messages"]["hits"] if h["role"] == "agent")
        around = await call(
            paths,
            f"ext.{ID}.context",
            {"hit": {"key": hit["key"]}, "query": "the rounding", "before": 5, "after": 5},
        )
    first, middle, last = around["messages"]
    assert first["highlights"] == [[7, 19]]
    assert middle["highlights"] == [[0, 12]]
    assert last["highlights"] == []
    assert (around["position"], around["total"]) == (2, 3)
    facts = around["session"]
    assert (facts["sessionId"], facts["title"], facts["titleFrom"]) == (
        sid,
        "Fix the ledger",
        "description",
    )
    assert facts["place"] == "live" and facts["agent"] == "fake"


async def test_a_message_keeps_its_text_when_the_transcript_is_gone(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("the ledger totals are off"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        w.path.unlink()
        await settle(d)
        out = await search(paths, "ledger", kinds=["messages"])
    (hit,) = out["messages"]["hits"]
    assert hit["snippet"].startswith("the ledger totals are off")
    assert hit["transcriptGone"] is True


async def test_archiving_the_session_moves_its_messages_to_archived(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("the rounding is wrong"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        await call(paths, "session.archive", {"sessionId": sid})
        await d.extensions.drain()
        out = await search(paths, "rounding", kinds=["messages"], filters={"state": ["archived"]})
    assert [(h["sessionId"], h["place"]) for h in out["messages"]["hits"]] == [(sid, "archived")]


async def test_a_forget_that_keeps_nothing_removes_its_messages(paths, tmp_path):
    await turned_on(paths)
    w = World(tmp_path, said("the rounding is wrong"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        d.store.remove(sid)
        await d.extensions.drain()
        out = await search(paths, "rounding", kinds=["messages"])
    assert out["messages"]["count"] == 0


async def test_a_session_whose_label_row_is_skipped_at_a_sync_keeps_its_messages(
    paths, tmp_path, monkeypatch
):
    await turned_on(paths)
    w = World(tmp_path, said("the rounding is wrong"), answer("agreed"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        original = _ExtensionCore.name_sources

        def skipped(self, session_id):
            if session_id == sid:
                raise LookupError(session_id)
            return original(self, session_id)

        monkeypatch.setattr(_ExtensionCore, "name_sources", skipped)
        await d.sweep()
        await d.extensions.drain()
        out = await search(paths, "rounding", kinds=["messages"])
    assert out["messages"]["count"] == 1


async def test_a_session_from_before_the_extractor_was_on_is_read_again_from_its_start(
    paths, tmp_path
):
    await turned_on(paths)
    old = time.time() - 3600
    w = World(tmp_path, said("the rounding is wrong", at=old), answer("agreed"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        out = await search(paths, "rounding", kinds=["messages"])
    assert out["messages"]["count"] == 1
    assert out["messages"]["progress"] == {"done": 1, "total": 1}


@pytest.mark.parametrize("closing", ["archive", "forget"])
async def test_a_message_hit_of_a_closed_session_says_where_its_subject_title_came_from(
    paths, tmp_path, closing, monkeypatch
):
    await turned_on(paths)
    w = World(tmp_path, said("the rounding is wrong"), answer("agreed"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        d.extensions.state_store().put(
            "inferred",
            f"{sid}:subject",
            {"text": "Ledger rounding fix", "calculated_at": 120.0, "ran_at": 200.0},
        )
        original = _ExtensionCore.name_sources

        def with_subject(self, session_id):
            found = original(self, session_id)
            if session_id == sid:
                found = [{"source": "subject", "text": "Ledger rounding fix"}, *found]
            return found

        monkeypatch.setattr(_ExtensionCore, "name_sources", with_subject)
        if closing == "forget":
            await call(paths, "session.forget", {"sessionId": sid})
        else:
            await call(paths, "session.archive", {"sessionId": sid})
        await d.extensions.drain()
        out = await search(paths, "rounding", kinds=["messages"])
    (hit,) = out["messages"]["hits"]
    assert (hit["place"], hit["title"], hit["titleFrom"]) == (
        {"forget": "forgotten", "archive": "archived"}[closing],
        "Ledger rounding fix",
        "subject",
    )
