"""`session.list {schedules: true}`: an agent's own schedules, read only when a view asks (#716)."""

from __future__ import annotations

import threading
import time

from conftest import FakeAdapter, call, running_daemon

from hage.adapters.base import Discovered, ProcessHandle
from hage.paths import Paths


async def new_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


def cron(**more) -> dict:
    return {
        "id": "t1",
        "source": "session-cron",
        "cron": "*/5 * * * *",
        "prompt": "check build",
        "recurring": True,
        "createdAt": time.time() - 60,
        "nextFireAt": time.time() + 240,
        "endState": None,
        "endedAt": None,
        "fires": [],
        **more,
    }


async def test_the_list_gives_schedules_only_when_asked(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.schedule_list = [cron()]
    async with running_daemon(paths, adapter):
        await new_session(paths)
        asked = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ][0]
        plain = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
    assert [s["id"] for s in asked["schedules"]] == ["t1"]
    assert asked["schedules"][0]["state"] == "active"
    assert "schedules" not in plain


async def test_a_schedule_says_whether_its_agent_can_be_asked_to_cancel_it(paths: Paths) -> None:
    """#768: the Schedules page offers Ask to cancel from this, with no table of its own."""

    class Cancels(FakeAdapter):
        def cancel_schedule_prompt(self, schedule):
            return "cancel it" if schedule["source"] == "session-cron" else None

    adapter = Cancels()
    adapter.schedule_list = [cron(), cron(id="w1", source="wakeup")]
    async with running_daemon(paths, adapter):
        await new_session(paths)
        [row] = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
    assert {s["id"]: s["cancellable"] for s in row["schedules"]} == {"t1": True, "w1": False}


async def test_only_an_open_schedule_is_cancellable(paths: Paths) -> None:
    """#873: an ended row has nothing to cancel, though its agent has a cancel prompt for it."""

    class Cancels(FakeAdapter):
        def cancel_schedule_prompt(self, schedule):
            return "cancel it"

    adapter = Cancels()
    adapter.schedule_list = [
        cron(),
        cron(id="gone", endState="cancelled", endedAt=time.time() - 5),
        cron(id="old", createdAt=time.time() - 8 * 24 * 3600),
        cron(id="held", paused=True),
    ]
    async with running_daemon(paths, adapter):
        await new_session(paths)
        [row] = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
    assert {s["id"]: (s["state"], s["cancellable"]) for s in row["schedules"]} == {
        "t1": ("active", True),
        "gone": ("ended", False),
        "old": ("ended", False),
        "held": ("paused", True),
    }


async def test_an_agent_with_no_cancel_prompt_has_no_cancellable_schedule(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.schedule_list = [cron()]
    async with running_daemon(paths, adapter):
        await new_session(paths)
        [row] = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
    assert row["schedules"][0]["cancellable"] is False


async def test_an_agy_cron_of_a_terminal_agent_ends_when_its_process_is_newer(
    paths: Paths, live_pid: int
) -> None:
    """#798: hage does not drive an agent in a terminal; its process start comes from the
    sweep, so a cron made before a resume reads ended before the next prompt."""
    started = time.time() - 30
    adapter = FakeAdapter()
    adapter.processes[live_pid] = Discovered(
        agent_session_id="a-1", path="/t/a.jsonl", cwd="/work", last_activity_at=time.time()
    )
    adapter.schedule_list = [
        cron(id="old", source="agy-cron", createdAt=started - 600),
        cron(id="new", source="agy-cron", createdAt=started + 5),
    ]
    handles = [ProcessHandle(pid=live_pid, argv=("fake",), started_at=started)]
    async with running_daemon(paths, adapter, scan=lambda: handles) as daemon:
        await call(paths, "session.discover")
        [row] = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
        [facts] = daemon.extension_sessions(None)
    assert {s["id"]: s["state"] for s in row["schedules"]} == {"old": "ended", "new": "active"}
    assert facts["processStartedAt"] == started


async def test_an_archived_session_shows_its_schedules_on_its_own_page_only(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.schedule_list = [cron()]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.archive", {"sessionId": sid})
        own = (await call(paths, "session.list", {"ids": [sid], "schedules": True}))["sessions"]
        fleet = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
    assert [s["id"] for s in own[0]["schedules"]] == ["t1"]
    assert not any(s["sessionId"] == sid and s.get("schedules") for s in fleet)


async def test_the_reader_runs_off_the_daemon_loop(paths: Paths) -> None:
    loop_thread = threading.get_ident()
    seen: list[int] = []

    class Recording(FakeAdapter):
        def schedules(self, transcript_path, agent_session_id=None, cwd=None):
            seen.append(threading.get_ident())
            return []

    async with running_daemon(paths, Recording()):
        await new_session(paths)
        await call(paths, "session.list", {"schedules": True, "tempCwd": "show"})
    assert seen and all(ident != loop_thread for ident in seen)


async def test_an_agent_with_no_reader_gives_no_schedules(paths: Paths) -> None:
    class NoReader(FakeAdapter):
        schedules = None

    async with running_daemon(paths, NoReader()):
        await new_session(paths)
        row = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ][0]
    assert row["schedules"] == []


async def test_a_fire_names_the_stored_turn_its_record_started(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.schedule_list = [cron(fires=[{"at": time.time() - 30, "turnId": "u-1"}])]
    async with running_daemon(paths, adapter) as daemon:
        sid = await new_session(paths)
        turn = {
            "start_offset": 0,
            "end_offset": 9,
            "started_at": 1.0,
            "ended_at": 2.0,
            "end_reason": "completed",
            "source": "scheduled",
            "record_id": "u-1",
        }
        daemon.store.save_turns(sid, 1, {}, [turn], reset=False)
        row = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ][0]
    [fire] = row["schedules"][0]["fires"]
    assert (fire["hageTurnId"], fire["turnState"]) == (f"{sid}:0", "completed")


async def test_an_opencode_automation_of_a_stopped_session_sleeps_until_its_own_expiry(
    paths: Paths,
) -> None:
    """#1089: the row's `expiresAt` is used as is, and the store-wide resume note reaches the list."""

    class Cancels(FakeAdapter):
        def cancel_schedule_prompt(self, schedule):
            return "cancel it"

    adapter = Cancels()
    expires = time.time() + 3600
    adapter.schedule_list = [
        cron(id="aut_x", source="opencode-automation", expiresAt=expires),
    ]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        [row] = (await call(paths, "session.list", {"schedules": True, "tempCwd": "show"}))[
            "sessions"
        ]
    [only] = row["schedules"]
    assert only["state"] == "asleep"
    assert only["resumeNote"] == "Fires in any opencode that uses its store."
    assert only["cancellable"] is False
    assert only["expiresAt"] == expires
