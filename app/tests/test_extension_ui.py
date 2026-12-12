"""Seam 1: tier-1 UI from a daemon half (badge, line, status, notice) through the socket."""

from __future__ import annotations

import asyncio
import contextlib

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage.cli import RemoteError

SHOWER = """
from pydantic import BaseModel, RootModel


class Anything(RootModel):
    root: object = None


def register(hage):
    def run(fn):
        return lambda p, call: fn(p.root or {})

    hage.rpc("badge", run(lambda p: hage.session.badge(
        p["id"], p["key"], p.get("text"), tone=p.get("tone", "quiet"), icon=p.get("icon"),
        title=p.get("title"))), params=Anything)
    hage.rpc("line", run(lambda p: hage.session.line(p["id"], p["key"], p.get("text"))),
             params=Anything)
    hage.rpc("status", run(lambda p: hage.status(p["key"], p.get("text"),
                                                 tone=p.get("tone", "quiet"))), params=Anything)
    hage.rpc("notice", run(lambda p: hage.notice(p["text"], tone=p.get("tone", "info"))),
             params=Anything)
"""


def shower(paths, id_="shower"):
    folder = write_ext(paths.home / "extensions", id_, daemon=SHOWER)
    (folder / "coin.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    return folder


@contextlib.asynccontextmanager
async def following(paths):
    """The `/api/events` stream, as the bridge reads it."""
    got: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(
        call(paths, "extensions.events", {}, on_notification=lambda m, p: got.put_nowait(p))
    )
    assert (await asyncio.wait_for(got.get(), 2))["event"] == "extensions.ready"
    try:
        yield got
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_badges_lines_and_status_are_one_snapshot(paths, adapter):
    shower(paths)
    async with running_daemon(paths, adapter):
        await call(
            paths,
            "ext.shower.badge",
            {
                "id": "s_1",
                "key": "cost",
                "text": "12k",
                "tone": "info",
                "icon": "coin.svg",
                "title": "tokens",
            },
        )
        await call(paths, "ext.shower.line", {"id": "s_1", "key": "focus", "text": "fixing"})
        await call(
            paths, "ext.shower.status", {"key": "sync", "text": "3 behind", "tone": "caution"}
        )
        ui = await call(paths, "extensions.ui")
    assert ui == {
        "badges": [
            {
                "ext": "shower",
                "sessionId": "s_1",
                "key": "cost",
                "text": "12k",
                "tone": "info",
                "icon": "coin.svg",
                "title": "tokens",
            }
        ],
        "lines": [{"ext": "shower", "sessionId": "s_1", "key": "focus", "text": "fixing"}],
        "status": [
            {
                "ext": "shower",
                "key": "sync",
                "text": "3 behind",
                "tone": "caution",
                "icon": None,
                "title": None,
            }
        ],
    }


async def test_a_new_value_replaces_the_old_and_none_removes_it(paths, adapter):
    shower(paths)
    async with running_daemon(paths, adapter):
        await call(paths, "ext.shower.badge", {"id": "s_1", "key": "cost", "text": "1"})
        await call(paths, "ext.shower.badge", {"id": "s_1", "key": "cost", "text": "2"})
        await call(paths, "ext.shower.line", {"id": "s_1", "key": "focus", "text": "x"})
        await call(paths, "ext.shower.status", {"key": "sync", "text": "y"})
        replaced = (await call(paths, "extensions.ui"))["badges"]
        await call(paths, "ext.shower.badge", {"id": "s_1", "key": "cost"})
        await call(paths, "ext.shower.line", {"id": "s_1", "key": "focus"})
        await call(paths, "ext.shower.status", {"key": "sync"})
        emptied = await call(paths, "extensions.ui")
    assert [b["text"] for b in replaced] == ["2"]
    assert emptied == {"badges": [], "lines": [], "status": []}


@pytest.mark.parametrize(
    "params, words",
    [
        ({"tone": "crimson"}, "tone is one of quiet, ok, caution, info"),
        ({"icon": "missing.svg"}, "icon 'missing.svg' is not a file in the extension's folder"),
        ({"icon": "../../x.svg"}, "is not a file in the extension's folder"),
        ({"title": 7}, "title is text or None"),
    ],
)
async def test_a_bad_tone_or_icon_is_refused_with_why(paths, adapter, params, words):
    shower(paths)
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError) as exc:
            await call(paths, "ext.shower.badge", {"id": "s_1", "key": "k", "text": "t", **params})
        assert (await call(paths, "extensions.ui"))["badges"] == []
    assert words in str(exc.value)


async def test_a_change_sends_one_hint_and_a_notice_is_an_event(paths, adapter):
    shower(paths)
    async with running_daemon(paths, adapter), following(paths) as events:
        await call(paths, "ext.shower.badge", {"id": "s_1", "key": "cost", "text": "1"})
        hint = await asyncio.wait_for(events.get(), 2)
        await call(paths, "ext.shower.notice", {"text": "tree rebuilt", "tone": "ok"})
        notice = await asyncio.wait_for(events.get(), 2)
    assert hint == {"event": "extensions.ui", "data": None}
    assert notice == {
        "event": "extensions.notice",
        "data": {"ext": "shower", "text": "tree rebuilt", "tone": "ok"},
    }


async def test_a_reload_drops_what_an_extension_no_longer_loaded_showed(paths, adapter):
    shower(paths)
    shower(paths, "other")
    async with running_daemon(paths, adapter):
        await call(paths, "ext.shower.status", {"key": "sync", "text": "y"})
        await call(paths, "ext.other.status", {"key": "sync", "text": "z"})
        await call(paths, "extensions.setOn", {"id": "other", "on": False})
        ui = await call(paths, "extensions.ui")
    assert [(s["ext"], s["text"]) for s in ui["status"]] == [("shower", "y")]


async def test_a_forgotten_session_takes_its_badges_and_lines(paths, adapter):
    shower(paths)
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "ext.shower.badge", {"id": "s_1", "key": "cost", "text": "1"})
        await call(paths, "ext.shower.line", {"id": "s_1", "key": "focus", "text": "x"})
        daemon.extensions.notify("session.forgotten", {"sessionId": "s_1"})
        ui = await call(paths, "extensions.ui")
    assert ui["badges"] == [] and ui["lines"] == []
