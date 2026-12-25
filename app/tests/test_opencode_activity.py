from __future__ import annotations

import time

import pytest
from conftest import call, running_daemon
from opencode_wire import Plugin
from test_opencode_adapter import Db, running_tool
from test_reclaim_rpc import inventory

from hage.extensions.opencode.adapter import OpencodeAdapter

SID = "ses_turn"


@pytest.fixture
def db(tmp_path):
    store = Db(tmp_path / "opencode.db")
    yield store
    store.close()


def turn_started(db: Db, at: int) -> None:
    """OpenCode sets `time_updated` once, at the turn start."""
    db.session(SID, updated=at)
    db.message(SID, "m1", "user", {"text": "Run the slow suite", "files": []}, at)
    db.message(SID, "m2", "assistant", {"content": []}, at + 1000)
    db.part(SID, "m2", 0, "tool", running_tool("toolu_1", "sleep 25"), at + 2000)
    db.set_session_times(SID, updated=at)


def tool_ended(db: Db, at: int) -> None:
    db.end_tool(SID, "m2", 0, "toolu_1", "sleep 25", "slept", at + 2000, at + 4000)
    db.set_session_times(SID, updated=at)


def listed_activity(adapter: OpencodeAdapter) -> float:
    return next(
        f.last_activity_at for f in adapter.inventory_sessions() if f.agent_session_id == SID
    )


def recent_ms() -> int:
    return int(time.time() * 1000) - 60_000


def test_a_read_in_a_turn_has_the_activity_of_the_listing(db):
    at = recent_ms()
    turn_started(db, at)
    adapter = OpencodeAdapter(db.path)
    path = adapter.read_path_for(SID)
    first = adapter.read_session(path, None)
    assert first.activity_at == listed_activity(adapter)
    tool_ended(db, at)
    assert adapter.read_session(path, first.cursor).activity_at == listed_activity(adapter)
    assert adapter.read_tail(path).activity_at == listed_activity(adapter)


async def test_a_session_in_a_turn_keeps_one_activity_through_reads_and_sweeps(paths, db):
    at = recent_ms()
    turn_started(db, at)
    adapter = OpencodeAdapter(db.path)

    async def shown() -> float:
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        return next(r["lastActivityAt"] for r in rows if r["agentSessionId"] == SID)

    async with running_daemon(paths, None, adapters={"opencode": adapter}):
        await call(paths, "session.discover")
        expected = listed_activity(adapter)
        seen = [await shown()]
        sid = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]["sessionId"]
        await call(paths, "session.read", {"sessionId": sid})
        seen.append(await shown())
        tool_ended(db, at)
        await call(paths, "session.read", {"sessionId": sid})
        seen.append(await shown())
        await call(paths, "session.discover")
        seen.append(await shown())
    assert seen == [expected] * 4


async def test_adopting_an_opencode_session_by_a_sweep_or_the_inventory_keeps_no_transcript_path(
    paths, db
):
    at = recent_ms()
    turn_started(db, at)
    db.session("ses_old", updated=at - 30 * 24 * 3600 * 1000)
    db.set_session_times("ses_old", updated=at - 30 * 24 * 3600 * 1000)
    async with running_daemon(paths, None, adapters={"opencode": OpencodeAdapter(db.path)}) as d:
        await call(paths, "session.discover")
        swept = d.store.find_binding("opencode", SID)
        page = await inventory(paths)
        picked = await call(
            paths,
            "session.inventoryAdopt",
            {"inventoryId": page["inventoryId"], "agent": "opencode", "agentSessionId": "ses_old"},
        )
        adopted = d.store.get(picked["sessionId"])
    assert (swept.agent_session_id, swept.transcript_path) == (SID, None)
    assert (adopted.agent_session_id, adopted.transcript_path) == ("ses_old", None)


@pytest.mark.parametrize("action", ["hold", "ask", "question"])
async def test_a_hook_action_keeps_its_activity_through_a_sweep(paths, db, live_pid, action):
    turn_started(db, recent_ms())
    async with (
        running_daemon(paths, None, adapters={"opencode": OpencodeAdapter(db.path)}) as d,
        Plugin(paths, live_pid, db.path) as plugin,
    ):
        if action == "hold":
            await plugin.start_turn(SID)
        elif action == "ask":
            await plugin.ask(session=SID)
        else:
            await plugin.question(session=SID)
        await call(paths, "session.discover")
        row = d.store.find_binding("opencode", SID)
    assert row.last_activity_at > time.time() - 30


def test_a_member_is_busy_while_its_turn_runs_and_not_once_it_ends(db):
    at = recent_ms()
    turn_started(db, at)
    db.db.execute("update session_v2 set time_busy = ? where id = ?", (at, SID))
    adapter = OpencodeAdapter(db.path)
    path = adapter.read_path_for(SID)
    assert adapter.member_busy(path) is True
    db.db.execute("update session_v2 set time_idle = ? where id = ?", (at + 5000, SID))
    assert adapter.member_busy(path) is False
