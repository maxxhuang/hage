"""The built-in Assistant extension's queue in a daemon (#494, decided in #258)."""

from __future__ import annotations

import asyncio
import os
import shutil
import time

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage import extension_host
from hage.cli import RemoteError
from hage.extension_host import BUILTINS

ID = "assistant"

# Feeds loose ends as detection (#495) will, and keeps the Assistant's public events.
FEEDER = """
import time
from pydantic import RootModel


class Anything(RootModel):
    root: object = None


def register(hage):
    def keep(name):
        return lambda p: hage.state.put(f"{time.monotonic_ns():020d}", [name, p.model_dump()])

    hage.ext("assistant").on("changed", keep("changed"))
    hage.ext("assistant").on("late", keep("late"))
    hage.rpc("feed", lambda p, call: hage.ext("assistant").call("add", p.root),
             params=Anything, result=Anything)
    hage.rpc("heard", lambda p, call: [v for _, v in hage.state.items()],
             params=Anything, result=Anything)
"""


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


@pytest.fixture
def feeder(paths):
    write_ext(paths.home / "extensions", "feeder", daemon=FEEDER, api=44)


async def new(paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


async def feed(paths, sid, turn="t_1", at=None, kinds=("offer",), late=False):
    end = {
        "sessionId": sid,
        "turnId": turn,
        "at": time.time() - 5 if at is None else at,
        "late": late,
        "items": [{"kind": k, "quote": f"Shall I {k}?"} for k in kinds],
        "reason": "the agent offered to push",
        "found": "offer-phrase",
    }
    return await call(paths, "ext.feeder.feed", end)


async def queue(paths, daemon) -> list[dict]:
    await daemon.extensions.drain()
    return (await call(paths, f"ext.{ID}.queue", {}))["items"]


async def web(paths, method, params):
    return await call(
        paths, "extensions.fromWeb", {"method": f"ext.{ID}.{method}", "params": params}
    )


async def attention(paths, daemon, sid) -> str:
    await daemon.extensions.drain()
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r["attention"] for r in rows if r["sessionId"] == sid)


def open_ask(daemon, sid, ask_id="a_1"):
    daemon.store.create_ask(
        ask_id=ask_id,
        session_id=sid,
        tool_call_id=None,
        tool_call={"title": "Run the tests?"},
        options=[{"optionId": "allow_once", "name": "Yes", "kind": "allow_once"}],
        created_at=time.time(),
    )


def why_left(item) -> str:
    return item["left"]["why"]


async def item(paths, item_id):
    return (await call(paths, f"ext.{ID}.item", {"id": item_id}))["item"]


def stored(daemon, origin, runs_in, sid="s_term"):
    daemon.store.create_session(
        session_id=sid,
        agent_type="fake",
        origin=origin,
        cwd="/tmp",
        mode=None,
        created_at=time.time(),
        liveness="unknown",
        runs_in=runs_in,
    )
    return sid


async def swept(paths, daemon, at) -> list[str]:
    daemon.extensions.notify("sweep.done", {"adopted": [], "live": 0, "sweptAt": at})
    return [i["id"] for i in await queue(paths, daemon)]


async def test_an_ask_enters_first_and_leaves_when_it_closes(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid, kinds=("decision",), at=time.time() - 60)
        open_ask(daemon, sid)
        ranked = await queue(paths, daemon)
        daemon.store.cancel_ask("a_1", answered_at=time.time(), reason="test")
        after = await queue(paths, daemon)
        closed = await item(paths, "ask/a_1")
    assert [(i["id"], i["kind"]) for i in ranked] == [("ask/a_1", "ask"), ("t_1", "decision")]
    assert ranked[0]["ask"]["toolCall"] == {"title": "Run the tests?"}
    assert [i["id"] for i in after] == ["t_1"]
    assert (why_left(closed), closed["left"]["how"]) == ("closed", "cancelled")


async def test_a_loose_end_marks_its_session_unseen_until_the_human_sees_it(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        marked = await attention(paths, daemon, sid)
        await web(paths, "seen", {"sessionId": sid})
        cleared = await attention(paths, daemon, sid)
        (kept,) = await queue(paths, daemon)
    assert (marked, cleared) == ("unseen-result", "none")
    assert kept["id"] == "t_1" and kept["seenAt"] is not None


async def test_a_result_to_review_marks_its_session_unseen_and_leaves_once_read(
    paths, adapter, feeder
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid, kinds=("result",))
        marked = await attention(paths, daemon, sid)
        row_field = await looseend_field(paths, daemon, sid)
        await web(paths, "seen", {"id": "t_1"})
        (kept,) = await queue(paths, daemon)
        await web(paths, "seen", {"sessionId": sid})
        after = await queue(paths, daemon)
        cleared = await attention(paths, daemon, sid)
        read = await item(paths, "t_1")
    assert (marked, row_field, cleared) == ("unseen-result", None, "none")
    assert (kept["kind"], kept["tier"]) == ("result", 6) and kept["seenAt"] is not None
    assert after == [] and why_left(read) == "read"


async def test_opening_the_session_keeps_its_loose_ends(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid, kinds=("offer",))
        await web(paths, "seen", {"sessionId": sid})
        (kept,) = await queue(paths, daemon)
    assert kept["kind"] == "offer" and kept["seenAt"] is not None


async def test_toad_receives_current_and_late_marks_and_their_removal(
    paths, adapter, feeder, monkeypatch
):
    from test_acp_proxy import View

    monkeypatch.setenv("HAGE_TOAD_DRAFT", "web")
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        view = View(paths, sid, "web")
        try:
            await view.attached(sid)
            await feed(paths, sid)

            def snapshot(message, expected):
                meta = (message.get("params") or {}).get("_meta") or {}
                marks = (meta.get("hage") or {}).get("marks")
                return marks == expected

            marks = [{"turnId": "t_1", "parts": [{"kind": "offer", "quote": "Shall I offer?"}]}]
            await view.until(lambda m: snapshot(m, marks))
            await web(paths, "dismiss", {"id": "t_1"})
            await daemon.extensions.drain()
            async with asyncio.timeout(5):
                while not snapshot(view.got[-1], []):
                    await asyncio.sleep(0.01)
        finally:
            await view.close()


async def test_seen_by_the_item_in_the_queue(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await web(paths, "seen", {"id": "t_1"})
        assert await attention(paths, daemon, sid) == "none"


async def test_a_new_turn_supersedes_the_loose_end(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        daemon.extensions.notify(
            "turn.started", {"sessionId": sid, "source": "hage", "at": time.time()}
        )
        left = await queue(paths, daemon)
        mark = await attention(paths, daemon, sid)
        gone = await item(paths, "t_1")
    assert left == [] and mark == "none" and why_left(gone) == "superseded"


async def test_the_human_dismisses_a_loose_end_from_hage_web_only(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        with pytest.raises(RemoteError, match="hage web"):
            await call(paths, f"ext.{ID}.dismiss", {"id": "t_1"})
        await web(paths, "dismiss", {"id": "t_1"})
        await feed(paths, sid)
        left = await queue(paths, daemon)
        mark = await attention(paths, daemon, sid)
    assert left == [] and mark == "none"


async def test_the_human_clears_all_loose_ends_of_a_session_from_hage_web_only(
    paths, adapter, feeder
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        with pytest.raises(RemoteError, match="hage web"):
            await call(paths, f"ext.{ID}.dismissSession", {"sessionId": sid})
        await web(paths, "dismissSession", {"sessionId": sid})
        left = await queue(paths, daemon)
        mark = await attention(paths, daemon, sid)
    assert left == [] and mark == "none"


async def test_dismiss_session_is_public_so_the_session_node_s_bead_can_call_it(paths, adapter):
    async with running_daemon(paths, adapter):
        rows = (await call(paths, "extensions.list"))["extensions"]
    assert "dismissSession" in next(r for r in rows if r["id"] == ID)["public"]["methods"]


async def test_an_ask_cannot_be_dismissed(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        open_ask(daemon, sid)
        await queue(paths, daemon)
        with pytest.raises(RemoteError, match="cannot be dismissed"):
            await web(paths, "dismiss", {"id": "ask/a_1"})


async def test_a_forgotten_session_takes_its_items(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        daemon.store.remove(sid)
        left = await queue(paths, daemon)
        gone = await item(paths, "t_1")
    assert left == [] and (why_left(gone), gone["left"]["how"]) == ("gone", "forgotten")


async def test_an_archived_session_takes_its_items(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await call(paths, "session.archive", {"sessionId": sid})
        left = await queue(paths, daemon)
        mark = await attention(paths, daemon, sid)
        gone = await item(paths, "t_1")
    assert left == [] and mark == "none"
    assert (why_left(gone), gone["left"]["how"]) == ("gone", "archived")


async def test_a_process_exit_keeps_the_item(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        daemon.store.mark_exited(sid, liveness="exited-crashed", reason="x", exited_at=time.time())
        await daemon.sweep()
        assert [i["id"] for i in await queue(paths, daemon)] == ["t_1"]


@pytest.mark.parametrize(("origin", "runs_in"), [("foreign", "hage"), ("created", "pane")])
async def test_a_terminal_session_seen_running_then_closed_takes_its_items_after_two_minutes(
    paths, adapter, feeder, origin, runs_in
):
    async with running_daemon(paths, adapter) as daemon:
        sid = stored(daemon, origin, runs_in)
        daemon.live_pids[sid] = os.getpid()
        await feed(paths, sid)
        del daemon.live_pids[sid]
        at = time.time()
        first = await swept(paths, daemon, at)
        soon = await swept(paths, daemon, at + 60)
        later = await swept(paths, daemon, at + 120)
        gone = await item(paths, "t_1")
    assert first == soon == ["t_1"] and later == []
    assert (why_left(gone), gone["left"]["how"]) == ("gone", "terminal-closed")


async def test_a_turn_told_after_its_terminal_closed_leaves_with_it(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = stored(daemon, "foreign", "hage")
        daemon.live_pids[sid] = os.getpid()
        at = time.time()
        await swept(paths, daemon, at)
        del daemon.live_pids[sid]
        await feed(paths, sid, at=at)
        first = await swept(paths, daemon, at + 60)
        later = await swept(paths, daemon, at + 180)
    assert first == ["t_1"] and later == []


async def test_a_closed_terminal_sessions_late_loose_end_enters_gone(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = stored(daemon, "foreign", "hage")
        daemon.live_pids[sid] = os.getpid()
        await feed(paths, sid)
        del daemon.live_pids[sid]
        at = time.time()
        await swept(paths, daemon, at)
        await swept(paths, daemon, at + 120)
        await feed(paths, sid, turn="t_late", at=at)
        left = await queue(paths, daemon)
        late = await item(paths, "t_late")
    assert left == []
    assert (why_left(late), late["left"]["how"]) == ("gone", "terminal-closed")


async def test_sessions_not_seen_closed_in_their_terminal_keep_their_items(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        live = stored(daemon, "foreign", "hage", sid="s_live")
        unseen = stored(daemon, "foreign", "hage", sid="s_unseen")
        driven = stored(daemon, "created", "hage", sid="s_driven")
        resumed = stored(daemon, "created", "pane", sid="s_resumed")
        daemon.live_pids[live] = daemon.live_pids[resumed] = os.getpid()
        for sid in (live, unseen, driven, resumed):
            await feed(paths, sid, turn=f"t_{sid}")
        daemon.store.set_runs_in(resumed, "hage")
        del daemon.live_pids[resumed]
        at = time.time()
        await swept(paths, daemon, at)
        await swept(paths, daemon, at + 3600)
        kept = set(await swept(paths, daemon, at + 3720))
    assert kept == {"t_s_live", "t_s_unseen", "t_s_driven", "t_s_resumed"}


async def test_a_stopped_session_takes_its_items(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await call(paths, "session.stop", {"sessionId": sid})
        left = await queue(paths, daemon)
        mark = await attention(paths, daemon, sid)
        gone = await item(paths, "t_1")
    assert left == [] and mark == "none"
    assert (why_left(gone), gone["left"]["how"]) == ("gone", "stopped")


async def test_the_turn_a_stop_cuts_leaves_no_loose_end(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        agent = adapter.created[0]
        held = agent.hold_turn()

        async def stop() -> None:
            # A real agent's exit ends the prompt it was in.
            held.cancel()

        agent.stop = stop
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        await asyncio.sleep(0.05)
        cut_at = time.time()
        await call(paths, "session.stop", {"sessionId": sid})
        # The transcript reader tells the cut turn again, after the stop.
        await feed(paths, sid, turn="t_cut", at=cut_at, kinds=("interrupted",))
        record = []
        async with asyncio.timeout(5):
            while not any(r["sessionId"] == sid and r["itemId"] != "t_cut" for r in record):
                await asyncio.sleep(0.02)
                record = (await call(paths, f"ext.{ID}.record", {}))["record"]
        left = await queue(paths, daemon)
        cut = await item(paths, "t_cut")
    assert left == []
    assert (why_left(cut), cut["left"]["how"]) == ("gone", "stopped")
    assert {(r["kind"], r["event"], r["how"]) for r in record if r["itemId"] != "t_cut"} == {
        ("interrupted", "gone", "stopped")
    }


async def test_a_turn_after_a_stop_and_resume_enters(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        await feed(paths, sid, turn="t_cut")
        await call(paths, "session.resume", {"sessionId": sid})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go on", "wait": True})
        await daemon.extensions.drain()
        await feed(paths, sid, at=time.time())
        assert [i["id"] for i in await queue(paths, daemon)] == ["t_1"]


async def test_the_queue_and_the_unseen_mark_survive_a_restart(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        other = await new(paths)
        await feed(paths, sid, turn="t_1")
        await feed(paths, other, turn="t_2", kinds=("error",))
        await web(paths, "seen", {"id": "t_2"})
        await queue(paths, daemon)
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        ranked = await queue(paths, daemon)
        marks = [await attention(paths, daemon, s) for s in (sid, other)]
        await feed(paths, sid, turn="t_1", kinds=("error",))
        again = await queue(paths, daemon)
    assert [(i["id"], i["seenAt"] is None) for i in ranked] == [("t_2", False), ("t_1", True)]
    assert marks == ["unseen-result", "none"]
    assert [i["kind"] for i in again] == ["error", "offer"]


async def test_after_a_restart_closed_asks_leave_and_open_ones_enter(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        open_ask(daemon, sid, "a_gone")
        await queue(paths, daemon)
        # As if the ask closed while no Assistant listened.
        daemon.extensions.set_disabled(ID, True)
        await daemon.extensions.reload(None)
        daemon.store.cancel_ask("a_gone", answered_at=time.time(), reason="test")
        open_ask(daemon, sid, "a_new")
        daemon.extensions.set_disabled(ID, False)
        await daemon.extensions.reload(None)
        await daemon.sweep()
        ranked = await queue(paths, daemon)
    assert [i["id"] for i in ranked] == ["ask/a_new"]


async def test_the_loose_ends_row_field_is_every_open_kind_by_tier(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        before = await looseend_field(paths, daemon, sid, "looseEnds")
        await feed(paths, sid, kinds=("offer", "decision"))
        open_item = await looseend_field(paths, daemon, sid, "looseEnds")
        await web(paths, "dismiss", {"id": "t_1"})
        dismissed = await looseend_field(paths, daemon, sid, "looseEnds")
    assert (before, open_item, dismissed) == (None, ["decision", "offer"], None)


async def test_watchers_hear_each_change(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await web(paths, "seen", {"id": "t_1"})
        await web(paths, "dismiss", {"id": "t_1"})
        await daemon.extensions.drain()
        await daemon.extensions.drain()
        heard = await call(paths, "ext.feeder.heard", {})
    assert [(n, p["itemId"], p["change"], p["why"]) for n, p in heard] == [
        ("changed", "t_1", "came", None),
        ("changed", "t_1", "seen", None),
        ("changed", "t_1", "left", "dismissed"),
    ]


async def test_late_turns_enter_with_one_summary(paths, adapter, feeder, monkeypatch):
    async with running_daemon(paths, adapter) as daemon:
        a, b = await new(paths), await new(paths)
        await feed(paths, a, turn="t_1", late=True, at=time.time() - 3600)
        await feed(paths, b, turn="t_2", late=True, at=time.time() - 1800)
        end = asyncio.get_running_loop().time() + 10
        while True:
            await daemon.extensions.drain()
            late = [p for n, p in await call(paths, "ext.feeder.heard", {}) if n == "late"]
            if late or asyncio.get_running_loop().time() > end:
                break
            await asyncio.sleep(0.1)
        ranked = await queue(paths, daemon)
    assert late == [{"count": 2, "items": ["t_1", "t_2"]}]
    assert [(i["id"], i["late"]) for i in ranked] == [("t_1", True), ("t_2", True)]


async def test_the_record_says_what_came_and_why_it_left(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        await feed(paths, sid)
        await web(paths, "dismiss", {"id": "t_1"})
        await daemon.extensions.drain()
        rows = (await call(paths, f"ext.{ID}.record", {}))["record"]
    assert [(r["event"], r["itemId"]) for r in rows] == [("came", "t_1"), ("dismissed", "t_1")]


async def test_only_an_extension_feeds_the_queue(paths, adapter):
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError):
            await call(paths, f"ext.{ID}.add", {"sessionId": "s", "turnId": "t", "at": 1})


async def looseend_field(paths, daemon, sid, key="looseEnd"):
    await daemon.extensions.drain()
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    row = next(r for r in rows if r["sessionId"] == sid)
    return row.get("ext", {}).get(ID, {}).get(key)


async def test_the_loose_end_row_field_is_the_kind_of_the_open_item(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        before = await looseend_field(paths, daemon, sid)
        await feed(paths, sid, kinds=("offer", "decision"))
        open_item = await looseend_field(paths, daemon, sid)
        await web(paths, "dismiss", {"id": "t_1"})
        dismissed = await looseend_field(paths, daemon, sid)
        await call(
            paths,
            "ext.feeder.feed",
            {
                "sessionId": sid,
                "turnId": "t_2",
                "at": time.time() - 1,
                "items": [{"kind": "approval", "quote": "Push?", "rule": "landing offers"}],
            },
        )
        promoted = await looseend_field(paths, daemon, sid)
    assert (before, open_item, dismissed, promoted) == (None, "decision", None, "approval")


async def test_the_top_row_field_is_the_kind_and_quote_of_the_most_blocking_loose_end(
    paths, adapter, feeder
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        before = await looseend_field(paths, daemon, sid, "top")
        await feed(paths, sid, kinds=("offer", "decision"))
        open_item = await looseend_field(paths, daemon, sid, "top")
        await web(paths, "dismiss", {"id": "t_1"})
        dismissed = await looseend_field(paths, daemon, sid, "top")
    assert (before, open_item, dismissed) == (
        None,
        {"kind": "decision", "quote": "Shall I decision?", "red": True, "tier": 2},
        None,
    )
