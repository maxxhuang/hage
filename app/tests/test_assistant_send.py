"""Send a prepared reply from the Assistant's queue (#500, decided in #261)."""

from __future__ import annotations

import asyncio
import time

import pytest
from conftest import call, running_daemon
from test_assistant import (  # noqa: F401
    ID,
    item,
    new,
    only_this_builtin,
    open_ask,
    queue,
    web,
)
from test_extension_load import write_ext

from hage.cli import RemoteError

DRAFTER = """
from pydantic import RootModel


class Anything(RootModel):
    root: object = None


def register(hage):
    hage.rpc("feed", lambda p, call: hage.ext("assistant").call("add", p.root),
             params=Anything, result=Anything)
"""


@pytest.fixture
def drafter(paths):
    write_ext(paths.home / "extensions", "drafter", daemon=DRAFTER, api=44)


async def feed(paths, sid, draft="Take the first.", turn="t_1"):
    end = {
        "sessionId": sid,
        "turnId": turn,
        "at": time.time() - 5,
        "items": [{"kind": "decision", "quote": "Which one do you want?"}],
        "draft": draft,
    }
    return await call(paths, "ext.drafter.feed", end)


async def settled(paths, item_id, key):
    for _ in range(200):
        got = await item(paths, item_id)
        if got.get(key):
            return got
        await asyncio.sleep(0.01)
    raise AssertionError(f"no {key} on {item_id}")


async def test_send_prompts_a_driven_idle_session_as_the_human(paths, adapter, drafter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        adapter.created[0].hold_turn()
        await web(paths, "send", {"id": "t_1", "text": "Take the first."})
        got = await settled(paths, "t_1", "sent")
        running = daemon.extension_turn(sid)
    assert adapter.created[0].prompts == ["Take the first."]
    assert (running["sender"], running["hop"], running["origin"]) == ("human", 0, "prepared reply")
    sent = got["sent"]
    assert (sent["text"], sent["draft"], sent["edited"], sent["how"]) == (
        "Take the first.",
        "Take the first.",
        False,
        "started",
    )


async def test_the_item_leaves_when_the_sent_turn_starts(paths, adapter, drafter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await web(paths, "send", {"id": "t_1", "text": "Take the second."})
        got = await settled(paths, "t_1", "left")
        left = await queue(paths, daemon)
    assert "t_1" not in [i["id"] for i in left] and got["left"]["why"] == "superseded"


async def test_an_edited_reply_is_recorded_with_its_draft(paths, adapter, drafter):
    async with running_daemon(paths, adapter):
        sid = await new(paths)
        await feed(paths, sid)
        await web(paths, "send", {"id": "t_1", "text": "Take the second, and add a test."})
        got = await settled(paths, "t_1", "sent")
        record = (await call(paths, f"ext.{ID}.record", {}))["record"]
    assert got["sent"]["edited"] is True
    (row,) = [r for r in record if r["event"] == "sent"]
    assert (row["itemId"], row["text"], row["draft"], row["edited"]) == (
        "t_1",
        "Take the second, and add a test.",
        "Take the first.",
        True,
    )


async def test_a_reply_the_session_refuses_stays_with_why(paths, adapter, drafter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        open_ask(daemon, sid)
        await web(paths, "send", {"id": "t_1", "text": "Take the first."})
        got = await settled(paths, "t_1", "refused")
        record = (await call(paths, f"ext.{ID}.record", {}))["record"]
    assert got["refused"]["why"] == "ask" and got["refused"]["text"] == "Take the first."
    assert "sent" not in got or got["sent"] is None
    assert [r["how"] for r in record if r["event"] == "refused"] == ["ask"]


async def test_send_is_the_humans_act_in_hage_web(paths, adapter, drafter):
    async with running_daemon(paths, adapter):
        sid = await new(paths)
        await feed(paths, sid)
        with pytest.raises(RemoteError, match="hage web"):
            await call(paths, f"ext.{ID}.send", {"id": "t_1", "text": "yes"})
    assert adapter.created[0].prompts == []


@pytest.mark.parametrize(("params", "says"), [({"text": "  "}, "empty"), ({"id": "t_9"}, "no")])
async def test_send_refuses_an_empty_reply_or_an_unknown_item(
    paths, adapter, drafter, params, says
):
    async with running_daemon(paths, adapter):
        sid = await new(paths)
        await feed(paths, sid)
        with pytest.raises(RemoteError, match=says):
            await web(paths, "send", {"id": "t_1", "text": "yes", **params})


async def test_a_sent_reply_stays_listed_after_its_item_left(paths, adapter, drafter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await feed(paths, sid, turn="t_0")
        adapter.created[0].hold_turn()
        await web(paths, "send", {"id": "t_1", "text": "Take the second."})
        await settled(paths, "t_1", "sent")
        daemon.extensions.notify(
            "turn.started", {"sessionId": sid, "source": "hage", "at": time.time()}
        )
        await daemon.extensions.drain()
        listed = (await web(paths, "sentReplies", {}))["items"]
    assert [(i["id"], i["sent"]["text"], i["left"]["why"]) for i in listed] == [
        ("t_1", "Take the second.", "superseded")
    ]
