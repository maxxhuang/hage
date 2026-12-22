"""The built-in extension `prose`: the verbatim words on a fleet row (the agent's own title,
the first user message, the quote), pushed as `ext.prose`, cached in `hage.state`."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import traceback

from conftest import FakeAdapter, builtin, call, running_daemon

from hage.adapters.base import Discovered
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.paths import Paths

prose_ext = builtin("prose")


def read_prose(adapter, path):
    """What the extension reads through `hage.transcripts`: a head and a tail."""
    return prose_ext.prose_of(
        adapter.read_session(path, None, prose_ext.HEAD_BUDGET).updates,
        adapter.read_tail(path, prose_ext.TAIL_BUDGET).updates,
    )


def _write(tmp_path, records, name="s.jsonl"):
    path = tmp_path / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def _user(content, **extra):
    return {"type": "user", "message": {"role": "user", "content": content}, **extra}


def _agent(text, **extra):
    return {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        **extra,
    }


def _tool(**extra):
    return {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}],
        },
        **extra,
    }


def test_the_quote_is_the_agents_last_words_with_the_time_it_said_them(tmp_path):
    path = _write(
        tmp_path,
        [
            _user("fix it"),
            _agent("Looking.", timestamp="2026-10-02T11:00:00Z"),
            _agent("Fixed the cache key.", timestamp="2026-10-02T11:08:47.500Z"),
            _tool(timestamp="2026-10-02T11:09:00Z"),
        ],
    )
    prose = read_prose(ClaudeAdapter(), path)
    assert prose["quote"] == "Fixed the cache key."
    assert prose["quoteAt"] == 1790939327.5


def test_the_quote_survives_a_session_far_larger_than_a_forward_read(tmp_path):
    """86 of 115 sessions truncated before the end under a forward read."""
    path = _write(tmp_path, [_user("go")] + [_agent("x" * 1000)] * 3000 + [_agent("last")])
    assert read_prose(ClaudeAdapter(), path)["quote"] == "last"


def test_a_long_quote_is_clipped_and_says_so(tmp_path):
    path = _write(tmp_path, [_agent("y" * 5000)])
    quote = read_prose(ClaudeAdapter(), path)["quote"]
    assert quote == "y" * 1000 + "…"


def test_a_session_with_no_narration_has_no_quote(tmp_path):
    """275 of 408 claude transcripts hold no assistant text. Nothing is invented."""
    path = _write(tmp_path, [_user("go"), _tool()])
    prose = read_prose(ClaudeAdapter(), path)
    assert prose["quote"] is None and prose["quoteAt"] is None


def test_the_reported_title_is_the_latest_one_the_agent_gave(tmp_path):
    path = _write(
        tmp_path,
        [
            _user("go"),
            {"type": "ai-title", "aiTitle": "Old name"},
            *[_agent("x" * 1000)] * 200,
            {"type": "ai-title", "aiTitle": "Current name"},
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["title"] == "Current name"


def test_omps_title_lives_in_the_head_slot_and_is_read_from_there(tmp_path):
    path = _write(
        tmp_path,
        [
            {"type": "title", "title": "Implement planning cycles", "pad": " " * 200},
            {"type": "session", "id": "01a0", "cwd": "/x"},
        ]
        + [
            {
                "type": "message",
                "message": {"role": "assistant", "content": [{"type": "text", "text": "z" * 1000}]},
            }
        ]
        * 400,
    )
    assert read_prose(OmpAdapter(), path)["title"] == "Implement planning cycles"


def test_the_first_user_message_is_what_the_human_typed_first(tmp_path):
    path = _write(
        tmp_path,
        [
            {"type": "file-history-snapshot"},
            _user("read the knowledge to learn the context"),
            _user("now fix the bug"),
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == (
        "read the knowledge to learn the context"
    )


def test_a_compaction_summary_is_never_the_first_user_message(tmp_path):
    """claude files the model's summary as `type: user`; it is not the human's words."""
    path = _write(
        tmp_path,
        [
            {"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted"},
            _user(
                "This session is being continued from a previous conversation.",
                isCompactSummary=True,
            ),
            _user("now fix the bug"),
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == "now fix the bug"


def test_harness_text_is_skipped_and_the_next_message_taken(tmp_path):
    path = _write(
        tmp_path,
        [
            _user(
                "<local-command-caveat>Caveat: The messages below were generated by the "
                "user while running local commands.</local-command-caveat>"
            ),
            _user([{"type": "text", "text": "<system-reminder>be careful</system-reminder>"}]),
            _user("<system-reminder>x</system-reminder>\nwhy is web-03 slow?"),
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == "why is web-03 slow?"


def test_a_slash_command_shows_as_the_user_typed_it(tmp_path):
    path = _write(
        tmp_path,
        [
            _user(
                "<command-message>wayfinder</command-message>\n"
                "<command-name>/wayfinder</command-name>\n"
                "<command-args>29 55</command-args>"
            )
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == "/wayfinder 29 55"


def test_a_slash_command_without_arguments_is_just_the_command(tmp_path):
    path = _write(
        tmp_path,
        [
            _user(
                "<command-name>/clear</command-name>\n<command-message>clear</command-message>\n"
                "<command-args></command-args>"
            )
        ],
    )
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == "/clear"


def test_an_empty_transcript_has_no_prose_at_all(tmp_path):
    prose = read_prose(ClaudeAdapter(), _write(tmp_path, []))
    assert (prose["title"], prose["firstMessage"], prose["quote"]) == (None, None, None)


def test_a_long_first_message_is_clipped_and_says_so(tmp_path):
    """Measured: one first message was 31,514 characters, a third of every poll."""
    path = _write(tmp_path, [_user("p" * 5000)])
    assert read_prose(ClaudeAdapter(), path)["firstMessage"] == "p" * 1000 + "…"


# -- in the daemon --------------------------------------------------------------------


def _found(path: str) -> Discovered:
    return Discovered(agent_session_id="a-1", path=path, cwd="/work", last_activity_at=time.time())


def _transcript(tmp_path, adapter, updates):
    """A real file, so its stat is real; its content comes from the fake adapter."""
    path = tmp_path / "a.jsonl"
    path.write_text("x\n")
    adapter.on_disk = [_found(str(path))]
    adapter.records[str(path)] = updates
    return path


SAID = [
    {"sessionUpdate": "session_info_update", "title": "Fix the cache"},
    {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "go"}},
    {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": "Done."},
        "_meta": {"timestamp": 1790939327.5},
    },
]


def _tick(d):
    (tick,) = [fn for _, fn in d.extensions.current.loaded["prose"].timers]
    return tick


async def _ticked(d) -> None:
    """The sweep leaves the transcript checks to the next ticks; run them now."""
    if "prose" not in d.extensions.current.loaded:
        return
    tick = _tick(d)
    await asyncio.to_thread(tick)
    while tick.__self__._due:
        await asyncio.to_thread(tick)
    await d.extensions.drain()


async def _rows(paths: Paths, d) -> list[dict]:
    await call(paths, "session.discover")
    await d.extensions.drain()
    await _ticked(d)
    return (await call(paths, "session.list"))["sessions"]


def _prose(row: dict) -> dict:
    return row["ext"].get("prose", {})


async def test_a_row_carries_the_agents_own_words(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        (row,) = await _rows(paths, d)
        assert _prose(row) == {
            "title": "Fix the cache",
            "firstMessage": "go",
            "quote": "Done.",
            "quoteAt": 1790939327.5,
        }
        assert "quote" not in row and "reportedTitle" not in row
        form = d.extension_sessions(row["sessionId"])[0]
        assert (form["line"], form["said"]) == ("Fix the cache", "Done.")


async def test_the_agents_title_kept_outside_its_transcript_is_the_title(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID[1:])
    adapter.reported_title = lambda agent_session_id: "Late Title"
    async with running_daemon(paths, adapter) as d:
        (row,) = await _rows(paths, d)
        assert _prose(row)["title"] == "Late Title"


async def test_a_late_agent_title_shows_at_the_next_sweep_with_no_new_bytes(
    paths: Paths,
    tmp_path,
):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID[1:])
    async with running_daemon(paths, adapter) as d:
        assert "title" not in _prose((await _rows(paths, d))[0])
        adapter.reported_title = lambda agent_session_id: "Late Title"
        assert _prose((await _rows(paths, d))[0])["title"] == "Late Title"


async def test_reading_the_prose_never_eats_another_readers_deltas(paths: Paths, tmp_path):
    """The read cursor is shared with `hage read`."""
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, [{"sessionUpdate": "agent_message_chunk"}])
    async with running_daemon(paths, adapter) as d:
        sid = (await _rows(paths, d))[0]["sessionId"]
        assert len((await call(paths, "session.read", {"sessionId": sid}))["updates"]) == 1


async def test_only_a_transcript_that_changed_is_read_again(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    path = _transcript(tmp_path, adapter, [])
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
        await _rows(paths, d)
        assert adapter.tail_reads == 1
        with open(path, "a") as fh:
            fh.write("more\n")
        adapter.records[str(path)] = SAID
        await _rows(paths, d)
        assert adapter.tail_reads == 2
        assert _prose((await call(paths, "session.list"))["sessions"][0])["quote"] == "Done."


async def test_the_timer_carries_a_new_quote_without_a_sweep(paths: Paths, tmp_path):
    """A session hage does not drive tells its turns only at the 60 s sweep; the halo
    needs the quote within a poll."""
    adapter = FakeAdapter()
    path = _transcript(tmp_path, adapter, [])
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
        with open(path, "a") as fh:
            fh.write("more\n")
        adapter.records[str(path)] = SAID
        for _ in range(60):
            await asyncio.sleep(0.1)
            if _prose((await call(paths, "session.list"))["sessions"][0]).get("quote"):
                return
        raise AssertionError("no quote within 6 s")


async def test_the_timer_leaves_a_quiet_session_that_is_not_live_to_the_sweep(
    paths: Paths, tmp_path
):
    """A stat for every row every 2 s starved a busy daemon; the timer stats only a session
    that can be writing, and the sweep still sees every change."""
    adapter = FakeAdapter()
    path = _transcript(tmp_path, adapter, [])
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
    adapter.tail_reads = 0
    async with running_daemon(paths, adapter) as d:
        (row,) = await _rows(paths, d)
        assert not row["live"]
        with open(path, "a") as fh:
            fh.write("more\n")
        adapter.records[str(path)] = SAID
        await asyncio.sleep(prose_ext.TICK * 2.5)
        assert adapter.tail_reads == 0
        assert _prose((await _rows(paths, d))[0])["quote"] == "Done."


async def test_a_live_session_quiet_for_long_still_shows_new_words_by_the_timer(
    paths: Paths, tmp_path, monkeypatch
):
    """A pane session resumed after a quiet spell is live at once, with no event."""
    adapter = FakeAdapter()
    path = tmp_path / "live.jsonl"
    path.write_text("x\n")
    adapter.records[str(path)] = []
    async with running_daemon(paths, adapter) as d:
        monkeypatch.setitem(_tick(d).__globals__, "WATCH", 0.001)
        await _rows(paths, d)
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await d.extensions.drain()
        d.store.set_transcript(sid, str(path))
        await asyncio.sleep(prose_ext.TICK * 1.5)
        with open(path, "a") as fh:
            fh.write("more\n")
        adapter.records[str(path)] = SAID
        assert await _until_quote(paths, sid) == "Done."


async def test_the_sweep_leaves_every_transcript_check_to_the_tick(
    paths: Paths, tmp_path, monkeypatch
):
    """Each stat waits up to 5 ms for a busy GIL: 1,500 of them in the `sweep.done` handler
    passed its 5 s limit and held the extension event queue."""
    adapter = FakeAdapter()
    path = _transcript(tmp_path, adapter, [])
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
        stack_of_each_stat = []
        scope = _tick(d).__globals__
        seen = scope["_seen"]

        def recorded(p, at):
            stack_of_each_stat.append({f.name for f in traceback.extract_stack()})
            return seen(p, at)

        monkeypatch.setitem(scope, "_seen", recorded)
        with open(path, "a") as fh:
            fh.write("more\n")
        adapter.records[str(path)] = SAID
        await call(paths, "session.discover")
        await d.extensions.drain()
        await _ticked(d)
        assert stack_of_each_stat
        assert not [names for names in stack_of_each_stat if "swept" in names]
        assert _prose((await call(paths, "session.list"))["sessions"][0])["quote"] == "Done."


async def test_a_restarted_daemon_serves_the_cache_without_a_read(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        before = _prose((await _rows(paths, d))[0])
    adapter.tail_reads = 0
    async with running_daemon(paths, adapter) as d:
        assert _prose((await _rows(paths, d))[0]) == before
        assert adapter.tail_reads == 0


async def test_a_row_with_no_transcript_carries_no_prose(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found("/nowhere/a.jsonl")]
    async with running_daemon(paths, adapter) as d:
        assert _prose((await _rows(paths, d))[0]) == {}


async def test_one_unreadable_transcript_does_not_take_the_fleet_view_down(
    paths: Paths,
    tmp_path,
):
    """Measured: one malformed record once failed every read of its session."""
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, [])

    def broken(path, budget=None):
        raise AttributeError("'str' object has no attribute 'get'")

    adapter.read_tail = broken
    async with running_daemon(paths, adapter) as d:
        (row,) = await _rows(paths, d)
        assert _prose(row) == {} and row["liveness"]


async def test_a_forgotten_session_loses_its_cache(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        sid = (await _rows(paths, d))[0]["sessionId"]
        await call(paths, "session.forget", {"sessionId": sid})
        await d.extensions.drain()
    with sqlite3.connect(paths.db) as db:
        assert db.execute("SELECT key FROM extension_state WHERE ext = 'prose'").fetchall() == []


async def test_switched_off_the_row_has_no_prose_and_hage_still_lists(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        sid = (await _rows(paths, d))[0]["sessionId"]
        await call(paths, "extensions.setOn", {"id": "prose", "on": False})
        (row,) = (await call(paths, "session.list"))["sessions"]
        assert row["ext"] == {}
        form = d.extension_sessions(sid)[0]
        assert (form["name"], form["said"]) == (None, None)
        await call(paths, "extensions.setOn", {"id": "prose", "on": True})
        assert _prose((await _rows(paths, d))[0])["quote"] == "Done."


async def _until_quote(paths: Paths, sid: str) -> str | None:
    for _ in range(60):
        await asyncio.sleep(0.1)
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        quote = _prose(next(r for r in rows if r["sessionId"] == sid)).get("quote")
        if quote:
            return quote
    return None


async def test_a_transcript_bound_after_the_session_was_found_shows_without_a_sweep(
    paths: Paths,
    tmp_path,
):
    """A pane session learns its transcript at the first prompt, with no event."""
    adapter = FakeAdapter()
    path = tmp_path / "late.jsonl"
    path.write_text("x\n")
    adapter.records[str(path)] = SAID
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await d.extensions.drain()
        d.store.set_transcript(sid, str(path))
        assert await _until_quote(paths, sid) == "Done."


async def test_one_row_that_cannot_be_pushed_does_not_stop_the_others(paths: Paths, tmp_path):
    adapter = FakeAdapter()
    names = ("good-1", "bad", "good-2")
    for n in names:
        (tmp_path / n).write_text("x\n")
        adapter.records[str(tmp_path / n)] = SAID
    adapter.records[str(tmp_path / "bad")] = [
        {"sessionUpdate": "session_info_update", "title": ["not text"]}
    ]
    adapter.on_disk = [
        Discovered(
            agent_session_id=n, path=str(tmp_path / n), cwd="/work", last_activity_at=time.time()
        )
        for n in names
    ]
    async with running_daemon(paths, adapter) as d:
        await _rows(paths, d)
    async with running_daemon(paths, adapter) as d:
        rows = await _rows(paths, d)
        assert [_prose(r).get("quote") for r in rows].count("Done.") == 2


async def test_after_switching_on_one_found_session_does_not_leave_the_rest_blank(
    paths: Paths,
    tmp_path,
):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        sid = (await _rows(paths, d))[0]["sessionId"]
        await call(paths, "extensions.setOn", {"id": "prose", "on": False})
        await call(paths, "extensions.setOn", {"id": "prose", "on": True})
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        await d.extensions.drain()
        await _ticked(d)
        row = next(
            r for r in (await call(paths, "session.list"))["sessions"] if r["sessionId"] == sid
        )
        assert _prose(row)["quote"] == "Done."


async def test_a_sweep_drops_the_cache_of_a_session_no_longer_listed(paths: Paths, tmp_path):
    """A session forgotten while prose was off left its cache behind."""
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID)
    async with running_daemon(paths, adapter) as d:
        sid = (await _rows(paths, d))[0]["sessionId"]
        await call(paths, "extensions.setOn", {"id": "prose", "on": False})
        await call(paths, "session.forget", {"sessionId": sid})
        await call(paths, "extensions.setOn", {"id": "prose", "on": True})
        await _rows(paths, d)
    with sqlite3.connect(paths.db) as db:
        assert db.execute("SELECT key FROM extension_state WHERE ext = 'prose'").fetchall() == []


async def test_a_forgotten_session_keeps_its_first_message_and_search_titles_it_by_it(
    paths: Paths, tmp_path
):
    adapter = FakeAdapter()
    _transcript(tmp_path, adapter, SAID[1:])
    async with running_daemon(paths, adapter) as d:
        (row,) = await _rows(paths, d)
        await call(paths, "session.forget", {"sessionId": row["sessionId"]})
        await d.extensions.drain()
        (tombstone,) = (await call(paths, "session.forgotten"))["tombstones"]
        out = await call(
            paths,
            "ext.search.search",
            {"query": "", "kinds": ["sessions"], "filters": {"state": ["forgotten"]}},
        )
    assert tombstone["firstMessage"] == "go"
    (hit,) = out["sessions"]["hits"]
    assert (hit["place"], hit["title"]) == ("forgotten", "go")
