"""`sessions.changed {ids, all}` on the page's event stream (#728, step 2).

A hint names the sessions whose row changed, so the page reads only those rows. Hints that
arrive within 250 ms go out as one. A sweep names no row: `all` is set, and the page reads the
window again.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from conftest import call

from hage.agent_api import OperationUnavailable
from hage.extension_host import SESSION_HINT_WINDOW


def adopt(store, sid: str, cwd: str = "/srv/billing-api/src") -> None:
    now = time.time()
    store.adopt(
        session_id=sid,
        agent_type="fake",
        agent_session_id=f"{sid}-native",
        cwd=cwd,
        transcript_path=None,
        last_activity_at=now,
        discovered_at=now,
    )


async def stream_into(paths) -> tuple[asyncio.Queue, asyncio.Task]:
    hints: asyncio.Queue = asyncio.Queue()
    stream = asyncio.create_task(
        call(paths, "extensions.events", {}, on_notification=lambda m, p: hints.put_nowait(p))
    )
    assert (await asyncio.wait_for(hints.get(), 5))["event"] == "extensions.ready"
    return hints, stream


async def next_event(hints: asyncio.Queue, event: str, timeout: float = 5.0) -> dict:
    async def wait() -> dict:
        while True:
            got = await hints.get()
            if got["event"] == event:
                return got

    return await asyncio.wait_for(wait(), timeout)


async def test_a_name_change_hints_its_session(paths, daemon):
    adopt(daemon.store, "s_a")
    hints, stream = await stream_into(paths)
    await call(paths, "session.name", {"sessionId": "s_a", "name": "billing"})
    got = await next_event(hints, "sessions.changed")
    assert got == {"event": "sessions.changed", "data": {"ids": ["s_a"], "all": False}}
    stream.cancel()


async def test_hints_within_the_window_go_out_as_one(paths, daemon):
    # A daemon that has not swept sweeps on the first call, which can outlast the window.
    daemon.swept_at = daemon.swept_at or time.time()
    adopt(daemon.store, "s_a")
    adopt(daemon.store, "s_b")
    hints, stream = await stream_into(paths)
    await call(paths, "session.name", {"sessionId": "s_a", "name": "one"})
    await call(paths, "session.describe", {"sessionId": "s_b", "description": "two"})
    got = await next_event(hints, "sessions.changed")
    assert got["data"] == {"ids": ["s_a", "s_b"], "all": False}
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(next_event(hints, "sessions.changed"), 2 * SESSION_HINT_WINDOW + 0.3)
    stream.cancel()


async def test_each_source_hints_the_row_it_changed(paths, daemon):
    store = daemon.store
    daemon.swept_at = daemon.swept_at or time.time()
    adopt(store, "s_a")
    now = time.time()
    hints, stream = await stream_into(paths)

    async def found():
        adopt(store, "s_new")

    async def exited():
        store.mark_exited("s_a", liveness="exited-crashed", reason="test", exited_at=now)

    async def named():
        await call(paths, "session.name", {"sessionId": "s_a", "name": "billing"})

    async def described():
        await call(paths, "session.describe", {"sessionId": "s_a", "description": "words"})

    async def assigned():
        await call(paths, "task.new", {"description": "billing work", "name": "billing"})
        await call(paths, "session.assign", {"sessionId": "s_a", "task": "billing"})

    async def moded():
        store.set_mode("s_a", "plan")

    async def configured():
        store.set_config("s_a", {"model": "m-1"})

    async def standing():
        store.set_standing("s_a", "rule-1")

    async def interrupted():
        store.set_interrupted("s_a", {"at": now, "turnCut": False})

    async def unsent():
        store.set_unsent_prompt("s_a", {"text": "hi"})
        await call(paths, "session.dismissUnsentPrompt", {"sessionId": "s_a"})

    async def archived():
        await call(paths, "session.archive", {"sessionId": "s_a"})

    async def forgotten():
        await call(paths, "session.forget", {"sessionId": "s_a"})

    # One change at a time: each hint is read before the next change, so none merges into another.
    for act, sid in [
        (found, "s_new"),
        (named, "s_a"),
        (described, "s_a"),
        (assigned, "s_a"),
        (moded, "s_a"),
        (configured, "s_a"),
        (standing, "s_a"),
        (interrupted, "s_a"),
        (unsent, "s_a"),
        (exited, "s_a"),
        (archived, "s_a"),
        (forgotten, "s_a"),
    ]:
        await act()
        got = await next_event(hints, "sessions.changed")
        assert sid in got["data"]["ids"], (act.__name__, got)
    stream.cancel()


async def test_a_sweep_hints_that_any_row_may_have_changed(paths, daemon):
    hints, stream = await stream_into(paths)
    await daemon.sweep()
    got = await next_event(hints, "sessions.changed")
    assert got["data"]["all"] is True
    stream.cancel()


@pytest.mark.parametrize(
    ("event", "payload"),
    [
        ("turn.started", {"sessionId": "s_x", "source": "hage"}),
        ("turn.ended", {"sessionId": "s_x", "source": "hage"}),
        ("ask.opened", {"sessionId": "s_x", "askId": "a1"}),
        ("ask.closed", {"sessionId": "s_x", "askId": "a1", "how": "answered"}),
    ],
)
async def test_a_turn_or_ask_event_hints_its_session(paths, daemon, event, payload):
    hints, stream = await stream_into(paths)
    daemon.extensions.notify(event, payload)
    got = await next_event(hints, "sessions.changed")
    assert got["data"] == {"ids": ["s_x"], "all": False}
    stream.cancel()


async def test_each_store_setter_hints_the_row_it_changed(paths, daemon):
    """The setters that sent no event before #733: alive or dead, the activity time, the folder,
    the transcript, the pane, the reported model, the bound id, a fixed name, who started it."""
    store = daemon.store
    daemon.swept_at = daemon.swept_at or time.time()
    adopt(store, "s_a")
    hints, stream = await stream_into(paths)
    acts = {
        "liveness": lambda: store.set_liveness("s_a", "exited-crashed"),
        "activity": lambda: store.set_activity("s_a", time.time() + 1),
        "cwd": lambda: store.set_cwd("s_a", "/srv/billing-api/web"),
        "transcript": lambda: store.set_transcript("s_a", "/srv/billing-api/t.jsonl"),
        "runs_in": lambda: store.set_runs_in("s_a", "pane"),
        "reported": lambda: store.set_reported("s_a", "m-1", None, time.time()),
        "bind": lambda: store.bind_agent_session("s_a", "s_a-rebound"),
        "fix_name": lambda: store.fix_name("s_a"),
        "started_by": lambda: store.set_started_by("s_a", extension="ext", label="by ext"),
    }
    for name, act in acts.items():
        act()
        got = await next_event(hints, "sessions.changed")
        assert got["data"]["ids"] == ["s_a"], (name, got)
    stream.cancel()


async def _swept_quiet(daemon, hints) -> None:
    """Two sweeps, so the next one compares with values the daemon has seen; then no hint waits."""
    await daemon.sweep()
    await daemon.sweep()
    await asyncio.sleep(2 * SESSION_HINT_WINDOW)
    while not hints.empty():
        hints.get_nowait()


async def _next_sweep_names(daemon, hints) -> list[str]:
    await daemon.sweep()
    return (await next_event(hints, "sessions.changed"))["data"]["ids"]


async def test_a_sweep_with_no_world_change_names_no_row(paths, daemon):
    adopt(daemon.store, "s_a")
    hints, stream = await stream_into(paths)
    await _swept_quiet(daemon, hints)
    assert await _next_sweep_names(daemon, hints) == []
    stream.cancel()


async def test_a_removed_directory_hints_its_row_at_the_next_sweep(paths, daemon):
    adopt(daemon.store, "s_a")
    hints, stream = await stream_into(paths)
    await _swept_quiet(daemon, hints)
    daemon.is_directory = lambda path: path != "/srv/billing-api/src"
    assert await _next_sweep_names(daemon, hints) == ["s_a"]
    stream.cancel()


async def test_an_agent_off_path_hints_each_row_of_that_agent(paths, daemon, adapter, monkeypatch):
    adopt(daemon.store, "s_a")
    adopt(daemon.store, "s_b")
    hints, stream = await stream_into(paths)
    await _swept_quiet(daemon, hints)

    def gone() -> None:
        raise OperationUnavailable("fake is not on PATH")

    monkeypatch.setattr(adapter, "probe", gone)
    daemon._probed.clear()
    assert await _next_sweep_names(daemon, hints) == ["s_a", "s_b"]
    stream.cancel()


async def test_the_sweeps_world_check_never_runs_on_the_daemon_loop(paths, daemon, monkeypatch):
    adopt(daemon.store, "s_a")
    loop_thread = threading.current_thread()
    seen: list[threading.Thread] = []
    # Extensions read sessions on the loop when told an event; only the sweep's own check counts.
    await daemon.extensions.drain()
    monkeypatch.setattr(daemon.extensions, "notify", lambda event, payload: None)
    daemon.is_directory = lambda path: seen.append(threading.current_thread()) or True
    await daemon.sweep()
    assert seen and loop_thread not in seen


async def test_a_removed_conversation_hints_its_row(paths, daemon, adapter):
    adopt(daemon.store, "s_a")
    hints, stream = await stream_into(paths)
    await _swept_quiet(daemon, hints)
    adapter.no_conversation.add("s_a-native")
    assert await _next_sweep_names(daemon, hints) == ["s_a"]
    stream.cancel()


async def test_a_changed_branch_hints_its_row(paths, daemon, adapter, tmp_path, monkeypatch):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    adopt(daemon.store, "s_a")
    daemon.store.set_transcript("s_a", str(transcript))
    branch = {"now": "main"}
    monkeypatch.setattr(adapter, "branch", lambda path, sid: branch["now"], raising=False)
    hints, stream = await stream_into(paths)
    await _swept_quiet(daemon, hints)
    branch["now"] = "fix-export"
    transcript.write_text('{"gitBranch": "fix-export"}\n')
    assert await _next_sweep_names(daemon, hints) == ["s_a"]
    stream.cancel()


async def test_a_hinted_read_and_the_sweep_keep_the_branches_the_full_read_read(
    paths, daemon, adapter, tmp_path, monkeypatch
):
    for sid in ("s_a", "s_b", "s_c"):
        transcript = tmp_path / f"{sid}.jsonl"
        transcript.write_text("{}\n")
        adopt(daemon.store, sid)
        daemon.store.set_transcript(sid, str(transcript))
    reads: list[str | None] = []
    monkeypatch.setattr(
        adapter, "branch", lambda path, sid: reads.append(sid) or "main", raising=False
    )
    daemon.swept_at = time.time()
    await daemon._rpc_session_list({}, None)
    await daemon._rpc_session_list({"ids": ["s_a"]}, None)
    await daemon.sweep()
    await daemon._rpc_session_list({"ids": ["s_b"]}, None)
    await daemon._rpc_session_list({}, None)
    assert sorted(reads) == ["s_a-native", "s_b-native", "s_c-native"]


async def test_a_one_row_read_gives_the_row_the_full_read_gives(paths, daemon):
    for sid in ("s_a", "s_b"):
        adopt(daemon.store, sid)
    daemon.swept_at = time.time()
    full = await daemon._rpc_session_list({"tempCwd": "show"}, None)
    one = await daemon._rpc_session_list({"tempCwd": "show", "ids": ["s_a"]}, None)
    assert one["sessions"] == [r for r in full["sessions"] if r["sessionId"] == "s_a"]
