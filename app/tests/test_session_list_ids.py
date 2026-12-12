"""`session.list {ids}` returns the named rows, for a page that reads only the rows that changed
(#728, step 2). A row outside the window is returned too: `ctx.session(id)` asks for it.
"""

from __future__ import annotations

import time

import pytest
from conftest import call
from test_session_list_window import DAY, PAGE, listed

from hage.cli import RemoteError


def seed(store, now: float) -> None:
    cwd = "/srv/billing-api/src"
    for sid, activity in [("s_recent", now - 600), ("s_old", now - 10 * DAY)]:
        store.create_session(
            session_id=sid,
            agent_type="fake",
            origin="created",
            cwd=cwd,
            mode=None,
            created_at=activity,
            liveness="unknown",
        )
        store.set_activity(sid, activity)
    store.create_session(
        session_id="s_mate",
        agent_type="fake",
        origin="created",
        cwd=cwd,
        mode=None,
        created_at=now - 20 * DAY,
        liveness="unknown",
    )
    store.set_activity("s_mate", now - 20 * DAY)
    store.create_task(
        task_id="t_billing",
        name="billing",
        description="",
        roots=[],
        launch_cwd=None,
        created_at=now,
    )
    store.assign_session("s_recent", "t_billing", by="human", at=now)
    store.assign_session("s_mate", "t_billing", by="human", at=now)


async def ids(paths, sids: list[str], window: str | None = None) -> dict:
    params = dict(PAGE, ids=sids)
    if window is not None:
        params.update(window=window, keep=[])
    return await call(paths, "session.list", params)


async def test_ids_returns_the_named_row_outside_the_window_as_the_full_list_has_it(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    seed(daemon.store, time.time())
    full = {r["sessionId"]: r for r in (await listed(paths))["sessions"]}
    got = await ids(paths, ["s_old"], window="7d")
    assert [r["sessionId"] for r in got["sessions"]] == ["s_old"]
    assert got["sessions"][0] == full["s_old"]


async def test_ids_of_a_drawn_row_adds_its_task_and_its_ancestors(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    seed(daemon.store, time.time())
    got = await ids(paths, ["s_recent"], window="7d")
    assert {r["sessionId"] for r in got["sessions"]} == {"s_recent", "s_mate"}


async def test_ids_reply_has_the_task_counts(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    seed(daemon.store, time.time())
    got = await ids(paths, ["s_recent"], window="7d")
    full = await listed(paths)
    assert got["tasks"] == full["tasks"]


async def test_an_unknown_id_is_left_out(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    seed(daemon.store, time.time())
    got = await ids(paths, ["s_gone"], window="7d")
    assert got["sessions"] == []


async def test_a_window_names_every_agent_the_full_list_has(paths, daemon):
    # The model catalogs are read per agent; a row outside the window still names its agent.
    daemon.swept_at = daemon.swept_at or time.time()
    seed(daemon.store, time.time())
    daemon.store.create_session(
        session_id="s_omp_old",
        agent_type="omp",
        origin="created",
        cwd="/srv/billing-api/src",
        mode=None,
        created_at=time.time() - 30 * DAY,
        liveness="unknown",
    )
    full = await listed(paths)
    got = await listed(paths, "7d")
    assert "omp" not in {r["agent"] for r in got["sessions"]}
    assert got["agents"] == sorted({r["agent"] for r in full["sessions"]})
    assert "omp" in got["agents"]


async def test_ids_are_checked(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    with pytest.raises(RemoteError, match="ids is a list of session ids"):
        await call(paths, "session.list", {**PAGE, "ids": "s_x"})
