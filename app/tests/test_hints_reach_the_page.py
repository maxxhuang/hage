"""A row changed through any store setter, or through a world value the sweep checks, reaches
the fleet page by a hint: the page's copy, kept only by hint reads, equals the next full read
(#733). A change that sends no hint is what the full read's check reports.

The page here is the board's own steps on the wire: a windowed full read, the hints on the
event stream, a `session.list {ids}` read for each, and the field check of
`SessionList.missedHints` with its `UNHINTED` fields.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from pathlib import Path

import pytest
from conftest import call
from test_session_changed_hints import SESSION_HINT_WINDOW, adopt, stream_into

from hage.adapters.base import Discovered, ProcessHandle
from hage.agent_api import OperationUnavailable

PAGE = {"tempCwd": "hide", "window": "7d", "keep": []}
SESSION_LIST_JS = Path(__file__).parent.parent / "src/hage/web/static/session-list.js"
UNHINTED = set(
    json.loads(re.search(r"const UNHINTED = (\[.*?\]);", SESSION_LIST_JS.read_text()).group(1))
)


class Page:
    def __init__(self, paths, hints: asyncio.Queue) -> None:
        self.paths, self.hints, self.rows = paths, hints, {}

    async def full_read(self) -> dict:
        got = await call(self.paths, "session.list", PAGE)
        return {r["sessionId"]: r for r in got["sessions"]}

    async def take_hints(self) -> None:
        """Read the rows of every hint that comes within a quiet spell."""
        while True:
            try:
                event = await asyncio.wait_for(self.hints.get(), 4 * SESSION_HINT_WINDOW)
            except TimeoutError:
                return
            ids = event["data"]["ids"] if event["event"] == "sessions.changed" else []
            if not ids:
                continue
            got = await call(self.paths, "session.list", {**PAGE, "ids": ids})
            fresh = {r["sessionId"]: r for r in got["sessions"]}
            for sid in ids:
                self.rows.pop(sid, None)
            self.rows.update(fresh)

    def missed(self, full: dict) -> list[tuple[str, str]]:
        out = []
        for sid, held in self.rows.items():
            now = full.get(sid)
            if now is None:
                continue
            for field in sorted(set(held) | set(now)):
                if field not in UNHINTED and held.get(field) != now.get(field):
                    out.append((sid, field))
        return out


@contextlib.asynccontextmanager
async def _page(paths, daemon):
    hints, stream = await stream_into(paths)
    await daemon.sweep()
    await daemon.sweep()
    page = Page(paths, hints)
    await page.take_hints()
    page.rows = await page.full_read()
    try:
        yield page
    finally:
        stream.cancel()
        await asyncio.gather(stream, return_exceptions=True)


async def _act_and_check(page: Page, daemon, act) -> list[tuple[str, str]]:
    act()
    await daemon.sweep()
    await page.take_hints()
    return page.missed(await page.full_read())


@pytest.fixture
async def page(paths, daemon):
    daemon.swept_at = time.time()
    adopt(daemon.store, "s_a")
    adopt(daemon.store, "s_b")
    async with _page(paths, daemon) as page:
        yield page


def _store_acts(store):
    return {
        "liveness": lambda: store.set_liveness("s_a", "exited-crashed"),
        "activity": lambda: store.set_activity("s_a", time.time() + 1),
        "cwd": lambda: store.set_cwd("s_a", "/srv/billing-api/web"),
        "transcript": lambda: store.set_transcript("s_a", "/srv/billing-api/t.jsonl"),
        "runs_in": lambda: store.set_runs_in("s_a", "pane"),
        "reported": lambda: store.set_reported("s_a", "m-1", None, time.time()),
        "bind": lambda: store.bind_agent_session("s_a", "s_a-rebound"),
        "fix_name": lambda: store.fix_name("s_a"),
        "started_by": lambda: store.set_started_by("s_a", extension="ext", label="by ext"),
        "mode": lambda: store.set_mode("s_a", "plan"),
        "config": lambda: store.set_config("s_a", {"model": "m-2"}),
        "standing": lambda: store.set_standing("s_a", "rule-1"),
        "describe": lambda: store.describe_session("s_a", "the export fix"),
        "interrupted": lambda: store.set_interrupted("s_a", {"at": time.time(), "turnCut": False}),
    }


@pytest.mark.parametrize("name", list(_store_acts(None)))
async def test_a_change_through_each_setter_reaches_the_page_by_a_hint(page, daemon, name):
    assert await _act_and_check(page, daemon, _store_acts(daemon.store)[name]) == []


async def test_a_removed_directory_reaches_the_page_by_a_hint(page, daemon):
    def act():
        daemon.is_directory = lambda path: path != "/srv/billing-api/src"

    assert await _act_and_check(page, daemon, act) == []
    assert page.rows["s_a"]["resumable"] is False


async def test_an_agent_off_path_reaches_the_page_by_a_hint(page, daemon, adapter, monkeypatch):
    def act():
        def gone() -> None:
            raise OperationUnavailable("fake is not on PATH")

        monkeypatch.setattr(adapter, "probe", gone)
        daemon._probed.clear()

    assert await _act_and_check(page, daemon, act) == []
    assert not page.rows["s_a"]["resumable"] and not page.rows["s_b"]["resumable"]


async def test_a_removed_conversation_reaches_the_page_by_a_hint(page, daemon, adapter):
    assert (
        await _act_and_check(page, daemon, lambda: adapter.no_conversation.add("s_a-native")) == []
    )
    assert page.rows["s_a"]["resumable"] is False


async def test_a_changed_branch_reaches_the_page_by_a_hint(
    paths, daemon, adapter, tmp_path, monkeypatch
):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    adopt(daemon.store, "s_a")
    daemon.store.set_transcript("s_a", str(transcript))
    branch = {"now": "main"}
    monkeypatch.setattr(adapter, "branch", lambda path, sid: branch["now"], raising=False)

    def act():
        branch["now"] = "fix-export"
        transcript.write_text('{"gitBranch": "fix-export"}\n')

    async with _page(paths, daemon) as page:
        assert await _act_and_check(page, daemon, act) == []
        assert page.rows["s_a"]["branch"] == "fix-export"


async def test_a_take_over_refused_while_its_terminal_runs_reaches_the_page_by_a_hint(
    paths, daemon, adapter, monkeypatch
):
    adopt(daemon.store, "s_a")
    daemon.store.set_runs_in("s_a", "pane")
    # Take over needs the pane's writer seen: this test's own process stands in for it.
    pid = os.getpid()
    adapter.processes[pid] = Discovered(
        agent_session_id="s_a-native",
        path=None,
        cwd="/srv/billing-api/src",
        last_activity_at=time.time(),
        pid=pid,
    )
    daemon.scan = lambda: [ProcessHandle(pid=pid, argv=("fake",))]

    def act():
        monkeypatch.setattr(adapter, "refuse_resume", lambda *_: "is not ours", raising=False)

    async with _page(paths, daemon) as page:
        assert page.rows["s_a"]["takeOver"] is True
        assert await _act_and_check(page, daemon, act) == []
        assert page.rows["s_a"]["takeOver"] is False


async def test_a_change_that_sends_no_hint_is_what_the_full_read_reports(page, daemon):
    store = daemon.store
    told, store.observe = store.observe, None
    store.describe_session("s_a", "a change with its hint taken out")
    store.observe = told
    assert await _act_and_check(page, daemon, lambda: None) == [("s_a", "description")]
