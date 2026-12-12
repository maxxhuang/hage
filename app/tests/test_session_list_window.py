"""`session.list {window}` leaves out only rows the fleet page does not draw (#728).

After each change, the page draws the same rows, with the same fields, from a window as from the
full list. The expected rows come from `page_shows`, a copy of the page's `shown()` (fleet.js).
"""

from __future__ import annotations

import time

import pytest
from conftest import call

from hage.cli import RemoteError

DAY = 86400.0
WINDOWS = ("live", "24h", "7d", "all")
PAGE = {"tempCwd": "hide", "subagents": True, "skills": True, "plan": True}


def page_shows(row: dict, window: str, now: float) -> bool:
    """fleet.js `shown()`, on the fields the page reads from a row."""
    if row["archived"]:
        return False
    if row["liveness"] == "alive" or row["attention"] == "blocked-on-you" or row["interrupted"]:
        return True
    if row["runsIn"] == "pane" and not row["transcript"] and now - (row["createdAt"] or 0) < DAY:
        return True
    if window == "live":
        return False
    if window == "all":
        return True
    span = DAY if window == "24h" else 7 * DAY
    return (row["lastActivityAt"] or 0) >= now - span


def drawn(rows: list[dict], window: str, now: float) -> set[str]:
    return {r["sessionId"] for r in rows if page_shows(r, window, now)}


async def listed(paths, window: str | None = None, keep: list[str] | None = None) -> dict:
    params = dict(PAGE)
    if window is not None:
        params.update(window=window, keep=keep or [])
    return await call(paths, "session.list", params)


async def assert_page_draws_the_same(paths, keep: list[str] | None = None) -> None:
    full = await listed(paths)
    full_rows = {r["sessionId"]: r for r in full["sessions"]}
    for window in WINDOWS:
        got = await listed(paths, window, keep)
        rows = {r["sessionId"]: r for r in got["sessions"]}
        now = time.time()
        shown = drawn(full["sessions"], window, now)
        assert drawn(got["sessions"], window, now) == shown, window
        for sid in shown:
            assert rows[sid] == full_rows[sid], (window, sid)
            parent = full_rows[sid]["parentId"]
            if parent in full_rows:
                assert parent in rows, (window, sid, parent)
        for sid in keep or []:
            if sid in full_rows:
                assert rows[sid] == full_rows[sid], (window, sid)
        assert got["tasks"] == full["tasks"]
        assert got["hiddenTempCwd"] == full["hiddenTempCwd"]


async def test_the_page_draws_the_same_rows_after_each_change(daemon, paths):
    store = daemon.store
    # A daemon that has not swept would sweep here, and the stored liveness would change.
    daemon.swept_at = daemon.swept_at or time.time()
    now = time.time()
    cwd = "/srv/billing-api/src"

    def adopt(sid: str, activity: float) -> None:
        store.adopt(
            session_id=sid,
            agent_type="fake",
            agent_session_id=f"{sid}-native",
            cwd=cwd,
            transcript_path=None,
            last_activity_at=activity,
            discovered_at=now,
        )

    adopt("s_recent", now - 600)
    adopt("s_old", now - 10 * DAY)
    adopt("s_old_plain", 1.0)
    adopt("s_waiting_old", now - 12 * DAY)
    adopt("s_interrupted_old", now - 12 * DAY)
    store.set_interrupted("s_interrupted_old", {"at": now - 12 * DAY, "turnCut": False})
    store.create_session(
        session_id="s_child_recent",
        agent_type="fake",
        origin="created",
        cwd=cwd,
        mode=None,
        created_at=now - 10 * DAY,
        liveness="unknown",
        parent_id="s_old",
    )
    store.set_activity("s_child_recent", now - 300)
    store.create_session(
        session_id="s_pane_new",
        agent_type="fake",
        origin="created",
        cwd=cwd,
        mode=None,
        created_at=now - 100,
        liveness="unknown",
        runs_in="pane",
    )
    store.create_task(
        task_id="t_billing",
        name="billing",
        description="",
        roots=[],
        launch_cwd=None,
        created_at=now,
    )
    store.assign_session("s_recent", "t_billing", by="human", at=now)
    store.create_session(
        session_id="s_task_mate",
        agent_type="fake",
        origin="created",
        cwd=cwd,
        mode=None,
        created_at=now - 20 * DAY,
        liveness="unknown",
    )
    store.set_activity("s_task_mate", now - 20 * DAY)
    store.assign_session("s_task_mate", "t_billing", by="human", at=now)

    await assert_page_draws_the_same(paths)
    week = await listed(paths, "7d")
    assert "s_old_plain" not in {r["sessionId"] for r in week["sessions"]}
    assert "s_old" in {r["sessionId"] for r in week["sessions"]}
    assert "s_task_mate" in {r["sessionId"] for r in week["sessions"]}

    store.set_activity("s_old_plain", now - 60)
    await assert_page_draws_the_same(paths)

    store.forget("s_recent", time.time())
    await assert_page_draws_the_same(paths)
    store.restore("s_recent")
    await assert_page_draws_the_same(paths)

    store.set_session_archived("s_recent", time.time())
    await assert_page_draws_the_same(paths, keep=["s_old_plain"])
    store.set_session_archived("s_recent", None)
    await assert_page_draws_the_same(paths)

    store.create_ask(
        ask_id="ask-1",
        session_id="s_waiting_old",
        tool_call_id=None,
        tool_call={"title": "Bash"},
        options=[],
        created_at=time.time(),
    )
    await assert_page_draws_the_same(paths, keep=["s_old_plain"])


async def test_window_and_keep_are_checked(paths, daemon):
    daemon.swept_at = daemon.swept_at or time.time()
    with pytest.raises(RemoteError, match="window is one of"):
        await listed(paths, "week")
    with pytest.raises(RemoteError, match="keep is a list of session ids"):
        await call(paths, "session.list", {**PAGE, "window": "7d", "keep": "s_x"})
