"""The daemon's socket surface — the contract the CLI and any future GUI share."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys
import time

import pytest
from conftest import FAKE_TEMP_ROOT, FakeAdapter, call, gated, running_daemon

from hage import jsonrpc
from hage.adapters.base import Discovered, Gate, OperationUnavailable, ProcessHandle, read_only
from hage.cli import Client, RemoteError
from hage.daemon import GRANT_TOO_WIDE, UNSUPPORTED, Daemon, DaemonAlreadyRunning, run
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths
from hage.store import Store


async def connect(paths: Paths) -> Client:
    return await Client.connect(paths)


async def test_the_daemon_answers_a_ping(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    assert (await client.call("daemon.ping"))["ok"] is True
    await client.close()


async def test_an_unknown_method_is_refused_by_name(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call("session.teleport")
    assert "session.teleport" in str(exc.value)
    await client.close()


async def test_creating_a_session_returns_the_apps_id_not_the_agents(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    client = await connect(paths)
    result = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    assert result["sessionId"].startswith("s_")
    assert result["agentSessionId"] == "agent-1"
    assert result["sessionId"] != result["agentSessionId"]
    await client.close()


async def test_an_extension_reads_when_the_driven_agents_process_started(
    daemon: Daemon, paths: Paths
):
    """#768: the scheduler judges an agy schedule by the process it was made in (#798)."""
    client = await connect(paths)
    sid = (await client.call("session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    daemon.live[sid].agent.process_started_at = 1700000000.0
    [facts] = daemon.extension_sessions(sid)
    assert facts["processStartedAt"] == 1700000000.0
    await client.close()


async def test_an_extension_reads_whether_a_session_runs_in_its_own_terminal(
    daemon: Daemon, paths: Paths
):
    client = await connect(paths)
    driven = (await client.call("session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    for sid, origin, runs_in in (("s_term", "foreign", "hage"), ("s_pane", "created", "pane")):
        daemon.store.create_session(
            session_id=sid,
            agent_type="fake",
            origin=origin,
            cwd="/tmp",
            mode=None,
            created_at=1.0,
            runs_in=runs_in,
        )
    own = {s: daemon.extension_sessions(s)[0]["ownTerminal"] for s in (driven, "s_term", "s_pane")}
    assert own == {driven: False, "s_term": True, "s_pane": True}
    await client.close()


async def test_the_agents_id_is_bound_to_the_apps_in_the_store(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    result = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    row = daemon.store.get(result["sessionId"])
    assert row.agent_session_id == "agent-1"
    await client.close()


async def test_a_sweep_during_creation_leaves_one_row_not_a_foreign_twin(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    create = adapter.create_session

    async def swept_before_the_reply(**kwargs):
        session = await create(**kwargs)
        daemon._adopt(
            "fake",
            Discovered(
                agent_session_id=session.agent_session_id,
                path=None,
                cwd="/tmp",
                last_activity_at=0.0,
                pid=4242,
            ),
            time.time(),
            [],
        )
        return session

    monkeypatch.setattr(adapter, "create_session", swept_before_the_reply)
    client = await connect(paths)
    result = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    rows = [r for r in daemon.store.list() if r.agent_session_id == "agent-1"]
    assert [(r.session_id, r.origin) for r in rows] == [(result["sessionId"], "created")]
    await client.close()


async def test_the_mode_is_always_stated_even_when_the_caller_omits_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    client = await connect(paths)
    result = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    assert result["mode"] == "bypassPermissions"
    assert adapter.created[0].mode == "bypassPermissions"
    assert daemon.store.get(result["sessionId"]).mode == "bypassPermissions"
    await client.close()


@pytest.mark.parametrize("runs_in", ["hage", "pane"])
async def test_a_mode_the_agent_does_not_have_is_refused_before_any_row(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, runs_in: str
):
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call(
            "session.new",
            {"agent": "fake", "cwd": "/tmp", "mode": "yolo", "runsIn": runs_in, "name": "helper"},
        )
    assert str(exc.value) == (
        "fake has no mode 'yolo'; it offers: bypassPermissions, default, plan"
    )
    assert (daemon.store.list(), daemon.live, adapter.created) == ([], {}, [])
    await client.close()


async def test_an_agent_with_no_adapter_is_an_unsupported_operation(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call("session.new", {"agent": "nosuch", "cwd": "/tmp"})
    assert exc.value.code == -32002
    await client.close()


async def test_a_failed_creation_leaves_no_live_session_and_records_the_crash(paths: Paths):
    broken = FakeAdapter(unavailable="binary missing")
    d = Daemon(paths, Store.open(paths.db), {"fake": broken})
    task = asyncio.create_task(d.serve())
    for _ in range(100):
        if paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    assert exc.value.code == -32003
    assert d.live == {}
    assert d.store.list()[0].liveness == "exited-crashed"
    await client.close()
    await d.shutdown()
    task.cancel()


class RefusedBeforeStart(FakeAdapter):
    async def check_create(self, config):
        raise OperationUnavailable("fake has no model 'nope'")


async def test_a_create_refused_before_any_process_starts_leaves_no_row(paths: Paths):
    d = Daemon(paths, Store.open(paths.db), {"fake": RefusedBeforeStart()})
    task = asyncio.create_task(d.serve())
    for _ in range(100):
        if paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call(
            "session.new", {"agent": "fake", "cwd": "/tmp", "config": {"model": "nope"}}
        )
    assert exc.value.code == -32003
    assert d.store.list() == []
    await client.close()
    await d.shutdown()
    task.cancel()


async def test_a_session_is_addressable_by_prefix(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    result = await client.call(
        "session.prompt", {"sessionId": created["sessionId"][:6], "text": "hi"}
    )
    assert result["sessionId"] == created["sessionId"]
    await client.close()


async def test_a_session_is_addressable_by_the_agents_own_id(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    result = await client.call(
        "session.prompt", {"sessionId": created["agentSessionId"], "text": "hi"}
    )
    assert result["sessionId"] == created["sessionId"]
    assert adapter.created[0].prompts == ["hi"]
    await client.close()


async def test_prompting_returns_the_stop_reason(daemon: Daemon, paths: Paths, adapter):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    result = await client.call(
        "session.prompt", {"sessionId": created["sessionId"], "text": "hello"}
    )
    assert result["stopReason"] == "end_turn"
    assert adapter.created[0].prompts == ["hello"]
    await client.close()


async def test_a_watcher_receives_updates_while_the_session_answers(daemon: Daemon, paths: Paths):
    driver = await connect(paths)
    created = await driver.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    session_id = created["sessionId"]

    watcher = await connect(paths)
    seen: list[dict] = []
    watch = asyncio.create_task(
        watcher.call(
            "session.watch",
            {"sessionId": session_id, "replay": False},
            on_notification=lambda method, params: seen.append(params),
        )
    )
    await asyncio.sleep(0.05)

    await driver.call("session.prompt", {"sessionId": session_id, "text": "hello"})
    await asyncio.sleep(0.05)

    said = [u["update"]["content"]["text"] for u in seen if "content" in u["update"]]
    assert said == ["echo:hello"], "watcher saw nothing"

    await driver.call("session.stop", {"sessionId": session_id})
    await asyncio.wait_for(watch, timeout=2)
    await driver.close()
    await watcher.close()


async def test_a_late_watcher_can_replay_what_it_missed(daemon: Daemon, paths: Paths):
    driver = await connect(paths)
    created = await driver.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    session_id = created["sessionId"]
    await driver.call("session.prompt", {"sessionId": session_id, "text": "earlier"})

    watcher = await connect(paths)
    seen: list[dict] = []
    watch = asyncio.create_task(
        watcher.call(
            "session.watch",
            {"sessionId": session_id, "replay": True},
            on_notification=lambda method, params: seen.append(params),
        )
    )
    await asyncio.sleep(0.05)
    assert any(s["update"].get("content", {}).get("text") == "echo:earlier" for s in seen)

    await driver.call("session.stop", {"sessionId": session_id})
    await asyncio.wait_for(watch, timeout=2)
    await driver.close()
    await watcher.close()


async def test_a_watcher_that_leaves_mid_watch_logs_no_error(daemon: Daemon, paths: Paths, caplog):
    """A view that closes is normal: one quiet line, no ERROR and no traceback (#548)."""
    driver = await connect(paths)
    session_id = (await driver.call("session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    for _ in range(20):
        await driver.call("session.prompt", {"sessionId": session_id, "text": "x" * 200_000})
    errors: list = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))

    for _ in range(5):
        reader, writer = await asyncio.open_unix_connection(str(paths.socket))
        writer.write(jsonrpc.request(1, "session.watch", {"sessionId": session_id, "replay": True}))
        await writer.drain()
        await reader.readexactly(1)
        writer.transport.abort()
    await asyncio.sleep(0.2)
    loop.set_exception_handler(None)
    await driver.close()

    assert errors == []
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert [r for r in caplog.records if r.exc_info] == []


async def test_stopping_a_session_stops_the_agent_and_records_clean_exit(
    daemon: Daemon, paths: Paths, adapter
):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    result = await client.call("session.stop", {"sessionId": created["sessionId"]})
    assert result["liveness"] == "exited-clean"
    assert adapter.created[0].stopped is True
    assert daemon.store.get(created["sessionId"]).liveness == "exited-clean"
    await client.close()


async def test_the_daemon_outlives_the_session_it_stopped(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    await client.call("session.stop", {"sessionId": created["sessionId"]})
    assert (await client.call("daemon.ping"))["ok"] is True
    await client.close()


async def test_prompting_a_stopped_session_brings_it_back_rather_than_refusing(
    daemon: Daemon, paths: Paths
):
    """Stopping ends a process, not a conversation. Prompting one that is not live
    resumes it and reports that it did — the caller is never left to infer that a
    fresh agent was spawned."""
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    await client.call("session.stop", {"sessionId": created["sessionId"]})
    result = await client.call("session.prompt", {"sessionId": created["sessionId"], "text": "hi"})
    assert result["resumed"] is True
    assert result["stopReason"] == "end_turn"
    await client.close()


async def test_a_session_that_never_bound_an_agent_cannot_be_resumed(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """A crashed creation has no agent id to resume, and saying so is not the same
    as saying the session is unsupported."""
    adapter.unavailable = "binary missing"
    with pytest.raises(RemoteError):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    adapter.unavailable = None
    stuck = (await call(paths, "session.list"))["sessions"][-1]
    assert stuck["resumable"] is False
    with pytest.raises(RemoteError) as exc:
        await call(paths, "session.resume", {"sessionId": stuck["sessionId"]})
    assert exc.value.code == -32003


async def test_a_stopped_session_is_still_listed(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    created = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    await client.call("session.stop", {"sessionId": created["sessionId"]})
    listed = (await client.call("session.list"))["sessions"]
    assert [r["sessionId"] for r in listed] == [created["sessionId"]]
    assert listed[0]["live"] is False
    assert listed[0]["liveness"] == "exited-clean"
    await client.close()


async def test_an_unknown_session_is_reported_as_such(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    with pytest.raises(RemoteError) as exc:
        await client.call("session.prompt", {"sessionId": "s_nope", "text": "hi"})
    assert exc.value.code == -32001
    await client.close()


async def test_an_ambiguous_handle_is_reported_as_ambiguous(daemon: Daemon, paths: Paths):
    client = await connect(paths)
    first = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    second = await client.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    with pytest.raises(RemoteError) as exc:
        await client.call("session.prompt", {"sessionId": "agent-", "text": "hi"})
    assert exc.value.code == -32001
    assert "'agent-' matches 2 sessions" in str(exc.value)
    assert first["sessionId"] in str(exc.value) and second["sessionId"] in str(exc.value)
    await client.close()


async def test_a_second_daemon_refuses_to_start(daemon: Daemon, paths: Paths):
    other = Daemon(paths, Store.open(paths.db), {"fake": FakeAdapter()})
    with pytest.raises(DaemonAlreadyRunning):
        other.acquire_lock()


async def test_a_second_daemon_that_cannot_lock_leaves_open_asks_open(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    with pytest.raises(DaemonAlreadyRunning):
        await run(paths)
    assert daemon.store.get_ask(ask_id).state == "pending"
    task.cancel()


async def test_a_socket_path_too_long_to_bind_says_so_plainly(tmp_path):
    from hage.paths import SocketPathTooLong

    deep = tmp_path / ("x" * 90) / ("y" * 40)
    with pytest.raises(SocketPathTooLong):
        _ = Paths.resolve(deep).socket


async def test_an_update_larger_than_asyncios_default_buffer_still_arrives(
    daemon: Daemon, paths: Paths
):
    """A single available_commands_update frame can exceed 64 KB."""
    driver = await connect(paths)
    created = await driver.call("session.new", {"agent": "fake", "cwd": "/tmp"})
    session_id = created["sessionId"]

    watcher = await connect(paths)
    seen: list[dict] = []
    watch = asyncio.create_task(
        watcher.call(
            "session.watch",
            {"sessionId": session_id, "replay": False},
            on_notification=lambda method, params: seen.append(params),
        )
    )
    await asyncio.sleep(0.05)

    daemon.live[session_id].publish({"sessionId": "a", "update": {"big": "x" * 200_000}})
    await asyncio.sleep(0.1)

    assert seen and len(seen[0]["update"]["big"]) == 200_000

    await driver.call("session.stop", {"sessionId": session_id})
    await asyncio.wait_for(watch, timeout=2)
    await driver.close()
    await watcher.close()


async def test_a_client_connection_takes_a_large_reply_in_few_socket_turns(
    daemon: Daemon, paths: Paths
):
    """macOS gives a Unix socket an 8 KiB send buffer: a replay of a few MB then took seconds
    under machine load (#875). Linux caps the asked size at `net.core.wmem_max`."""
    client = await connect(paths)
    await client.call("daemon.ping")
    (writer,) = daemon._clients
    default_a, default_b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with default_a, default_b:
        default = default_a.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)

    sent = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)

    assert sent > default
    if sys.platform == "darwin":
        assert sent >= 1024 * 1024
    await client.close()


async def test_a_restarted_daemon_lists_what_it_lost_and_marks_it_resumable(
    paths: Paths, adapter: FakeAdapter
):
    """The ticket's done-when: kill the daemon mid-session, restart, and the session
    is still listed, correctly marked, and resumable."""
    async with running_daemon(paths, adapter):
        result = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        session_id = result["sessionId"]

    async with running_daemon(paths, adapter):
        listed = (await call(paths, "session.list"))["sessions"]
        row = next(r for r in listed if r["sessionId"] == session_id)
        assert row["live"] is False
        assert row["liveness"] == "unknown", "a crash was never observed, so it is not asserted"
        assert "daemon" in row["livenessReason"]
        assert row["resumable"] is True


async def test_a_session_with_no_conversation_on_disk_is_not_resumable(
    paths: Paths, adapter: FakeAdapter
):
    """A claude session never prompted: claude wrote no transcript, so nothing can load (#407)."""
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    adapter.no_conversation.add(created["agentSessionId"])

    async with running_daemon(paths, adapter):
        listed = (await call(paths, "session.list"))["sessions"]
        row = next(r for r in listed if r["sessionId"] == created["sessionId"])
        assert row["resumable"] is False


async def test_a_resumable_session_has_no_reason_and_a_refusal_names_the_same_cause(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        kept = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        homeless = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter) as daemon:
        daemon.store.set_cwd(homeless["sessionId"], "")
        rows = {r["sessionId"]: r for r in (await call(paths, "session.list"))["sessions"]}
        assert rows[kept["sessionId"]]["notResumableReason"] is None
        assert rows[homeless["sessionId"]]["resumable"] is False
        with pytest.raises(RemoteError, match="has no directory on record"):
            await call(paths, "session.resume", {"sessionId": homeless["sessionId"]})


async def test_a_failed_resume_keeps_its_reason_on_the_mark_until_a_resume_or_dismiss(
    paths: Paths, adapter: FakeAdapter
):
    """The stop box shows why after a page reload: the daemon keeps it, not the page (#408)."""
    async with running_daemon(paths, adapter):
        failing = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        healing = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter):
        adapter.no_conversation.update({failing["agentSessionId"], healing["agentSessionId"]})
        for created in (failing, healing):
            with pytest.raises(RemoteError):
                await call(paths, "session.resume", {"sessionId": created["sessionId"]})
        rows = {r["sessionId"]: r for r in (await call(paths, "session.list"))["sessions"]}
        assert "conversation" in rows[failing["sessionId"]]["interrupted"]["notResumed"]

        adapter.no_conversation.clear()
        await call(paths, "session.resume", {"sessionId": healing["sessionId"]})
        await call(paths, "session.dismissInterrupted", {"sessionId": failing["sessionId"]})
        rows = {r["sessionId"]: r for r in (await call(paths, "session.list"))["sessions"]}
        assert rows[failing["sessionId"]]["interrupted"] is None
        assert rows[healing["sessionId"]]["interrupted"] is None


async def test_a_resume_with_nothing_to_resume_says_why_and_starts_no_process(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    adapter.no_conversation.add(created["agentSessionId"])

    async with running_daemon(paths, adapter):
        session_id = created["sessionId"]
        with pytest.raises(RemoteError, match="conversation"):
            await call(paths, "session.resume", {"sessionId": session_id})
        with pytest.raises(RemoteError, match="conversation"):
            await call(paths, "session.prompt", {"sessionId": session_id, "text": "hello"})
    assert adapter.resumed == []


async def test_resuming_brings_the_session_back_and_re_states_its_mode(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "mode": "plan"})
        session_id = created["sessionId"]

    async with running_daemon(paths, adapter):
        resumed = await call(paths, "session.resume", {"sessionId": session_id})
        assert resumed["mode"] == "plan"
        assert resumed["replayed"] is False
        row = next(
            r
            for r in (await call(paths, "session.list"))["sessions"]
            if r["sessionId"] == session_id
        )
        assert row["live"] is True
        assert row["liveness"] == "alive"
    assert adapter.resumed[-1].mode == "plan"


async def test_a_resumed_session_keeps_the_app_id_and_the_agents_binding(
    paths: Paths, adapter: FakeAdapter
):
    """The app's id was minted first and never changes; the agent's is the one bound."""
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter):
        resumed = await call(paths, "session.resume", {"sessionId": created["sessionId"]})
        assert resumed["sessionId"] == created["sessionId"]
        assert resumed["agentSessionId"] == created["agentSessionId"]


async def test_prompting_a_resumable_session_resumes_it_and_says_so(
    paths: Paths, adapter: FakeAdapter
):
    """Convenient, but never silent: a new process was spawned and the caller is told."""
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter):
        result = await call(
            paths, "session.prompt", {"sessionId": created["sessionId"], "text": "hello"}
        )
        assert result["resumed"] is True
        assert result["stopReason"] == "end_turn"
    assert adapter.resumed[-1].prompts == ["hello"]


async def test_a_session_the_app_stopped_is_not_blurred_into_the_orphans(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        await call(paths, "session.stop", {"sessionId": created["sessionId"]})

    async with running_daemon(paths, adapter):
        row = next(
            r
            for r in (await call(paths, "session.list"))["sessions"]
            if r["sessionId"] == created["sessionId"]
        )
        assert row["liveness"] == "exited-clean"
        assert row["resumable"] is True, "a clean stop is not the end of the conversation"


async def test_history_a_resume_replays_is_not_journaled_again(paths: Paths, adapter: FakeAdapter):
    """The journal and the transcript hold the history already; a view gets it once."""
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter):
        await call(paths, "session.resume", {"sessionId": created["sessionId"], "replay": True})
        frames: list[dict] = []
        await call(
            paths,
            "session.watch",
            {"sessionId": created["sessionId"], "replay": True, "follow": False},
            on_notification=lambda m, p: frames.append(p),
        )
        assert not any(f.get("replay") for f in frames)


async def test_a_gated_tool_call_surfaces_as_a_pending_ask(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    created, task = await gated(paths, adapter, daemon)
    pending = (await call(paths, "ask.pending"))["asks"]
    assert len(pending) == 1
    ask = pending[0]
    assert ask["askId"].startswith("a_")
    assert ask["sessionId"] == created["sessionId"]
    assert ask["kind"] == "execute"
    assert ask["command"] == "rm -rf ."
    task.cancel()


async def test_the_ask_payload_is_shown_byte_for_byte(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """Never summarized: what the human answers must be what the agent asked."""
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    shown = await call(paths, "ask.show", {"askId": ask_id})
    assert shown["toolCall"]["rawInput"]["command"] == "rm -rf ."
    assert [o["kind"] for o in shown["options"]] == ["allow_once", "allow_always", "reject_once"]
    task.cancel()


async def test_allowing_an_ask_selects_the_option_with_that_kind(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    answered = await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    assert answered["optionId"] == "allow-once"
    assert await task == {"outcome": "selected", "optionId": "allow-once"}


async def test_denying_an_ask_selects_a_reject_option_not_a_cancellation(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """A denial is a decision about the tool, and the agent carries on."""
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "reject_once"})
    assert await task == {"outcome": "selected", "optionId": "reject"}


async def test_a_kind_the_agent_did_not_offer_fails_loudly(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """claude offers three options and no reject_always. Substituting the nearest one
    would answer something the human did not choose."""
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    with pytest.raises(RemoteError) as exc:
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "reject_always"})
    assert "reject_always" in str(exc.value)
    assert daemon.store.get_ask(ask_id).state == "pending"
    task.cancel()


async def test_answering_an_already_answered_ask_fails_loudly(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    await task
    with pytest.raises(RemoteError) as exc:
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "reject_once"})
    assert "already" in str(exc.value)


async def test_an_answer_with_nothing_waiting_on_it_is_refused(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The worst thing this app can do: report success, record that a human decided,
    and leave the agent at its dialog.

    Reached through the ACP gate rather than the hook, so what holds here is the guard
    in `ask.answer` itself. The hook-path test cannot show this — `_park` resolves the
    row on disconnect, so the answer is refused for having been resolved already and
    the guard is never reached.
    """
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    agent = adapter.created[-1]
    # Stopping drops the session from `live`, so the gate has nowhere to register the
    # future it waits on. The row is pending and nothing is listening.
    await call(paths, "session.stop", {"sessionId": created["sessionId"]})
    asking = asyncio.create_task(
        agent.request_permission(
            {
                "toolCallId": "t9",
                "kind": "execute",
                "title": "rm -rf .",
                "rawInput": {"command": "rm -rf ."},
            },
            [{"optionId": "allow-once", "kind": "allow_once", "name": "Yes"}],
        )
    )
    for _ in range(200):
        if daemon.store.pending_asks():
            break
        await asyncio.sleep(0.01)
    ask_id = daemon.store.pending_asks()[0].ask_id

    with pytest.raises(RemoteError) as exc:
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    assert "no longer listening" in str(exc.value)

    # The half that matters more than the message: nothing was recorded. A stored
    # `answered` would be this app claiming a human settled a question the agent
    # never heard the answer to.
    after = daemon.store.get_ask(ask_id)
    assert after.state == "pending"
    assert after.answered_by is None and after.chosen_option_id is None
    assert not asking.done(), "the agent was never told anything"
    asking.cancel()


async def test_an_ask_is_answered_by_id_and_never_by_session(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """Answering 'whatever this session is asking' races the agent."""
    created, task = await gated(paths, adapter, daemon)
    with pytest.raises(RemoteError):
        await call(paths, "ask.answer", {"sessionId": created["sessionId"], "kind": "allow_once"})
    task.cancel()


async def test_a_pending_ask_makes_the_session_blocked_on_you(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    created, task = await gated(paths, adapter, daemon)
    row = next(
        r
        for r in (await call(paths, "session.list"))["sessions"]
        if r["sessionId"] == created["sessionId"]
    )
    assert row["attention"] == "blocked-on-you"
    task.cancel()


async def test_a_standing_grant_is_visible_on_the_session_afterwards(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The agent remembers it; the app stores no rule, only that it happened."""
    created, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_always"})
    await task
    row = next(
        r
        for r in (await call(paths, "session.list"))["sessions"]
        if r["sessionId"] == created["sessionId"]
    )
    assert row["standingGrant"] is True


async def test_interrupting_a_session_cancels_its_ask_rather_than_rejecting_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    created, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    await call(paths, "session.cancel", {"sessionId": created["sessionId"]})
    assert await task == {"outcome": "cancelled"}
    record = daemon.store.get_ask(ask_id)
    assert record.state == "cancelled"
    assert record.chosen_kind is None


async def test_an_ask_open_when_the_daemon_stops_is_unreachable_at_the_stop(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter) as first:
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        agent = adapter.created[-1]
        task = asyncio.create_task(
            agent.request_permission(
                {"toolCallId": "t9"}, [{"optionId": "a", "kind": "allow_once"}]
            )
        )
        for _ in range(200):
            if first.store.pending_asks():
                break
            await asyncio.sleep(0.01)
        ask_id = first.store.pending_asks()[0].ask_id
        task.cancel()
        stopping = time.time()

    record = Store.open(paths.db).get_ask(ask_id)
    assert record.state == "unreachable"
    assert record.note == "the daemon stopped while this ask was open"
    assert (record.ended_by, record.result) == ("nobody", "unknown")
    assert record.answered_at >= stopping
    assert record.chosen_option_id is None

    async with running_daemon(paths, adapter) as second:
        assert second.store.get_ask(ask_id).state == "unreachable"
        assert (await call(paths, "ask.pending"))["asks"] == []
        with pytest.raises(RemoteError) as exc:
            await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
        assert "no dialog of its own" in str(exc.value)
        assert f"hage resume {created['sessionId']}" in str(exc.value)
        assert "still be sitting" not in str(exc.value)


async def test_sigterm_stops_the_daemon_cleanly_and_ends_its_open_asks(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        agent = adapter.created[-1]
        task = asyncio.create_task(
            agent.request_permission(
                {"toolCallId": "t9"}, [{"optionId": "a", "kind": "allow_once"}]
            )
        )
        for _ in range(200):
            if d.store.pending_asks():
                break
            await asyncio.sleep(0.01)
        ask_id = d.store.pending_asks()[0].ask_id
        os.kill(os.getpid(), signal.SIGTERM)
        for _ in range(200):
            if not paths.socket.exists():
                break
            await asyncio.sleep(0.01)
        assert not paths.socket.exists()
        record = d.store.get_ask(ask_id)
        assert (record.state, record.note) == (
            "unreachable",
            "the daemon stopped while this ask was open",
        )
        task.cancel()


async def test_the_decision_record_survives_a_daemon_restart(paths: Paths, adapter: FakeAdapter):
    async with running_daemon(paths, adapter) as first:
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        agent = adapter.created[-1]
        task = asyncio.create_task(
            agent.request_permission(
                {"toolCallId": "t5", "kind": "execute", "rawInput": {"command": "make install"}},
                [{"optionId": "yes", "kind": "allow_once", "name": "Yes"}],
            )
        )
        for _ in range(200):
            if first.store.pending_asks():
                break
            await asyncio.sleep(0.01)
        ask_id = first.store.pending_asks()[0].ask_id
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
        await task

    async with running_daemon(paths, adapter):
        shown = await call(paths, "ask.show", {"askId": ask_id})
        assert shown["toolCall"]["rawInput"]["command"] == "make install"
        assert shown["state"] == "answered"
        assert shown["chosenKind"] == "allow_once"
        assert shown["chosenOptionId"] == "yes"


async def test_the_outcome_of_an_approved_call_is_recorded_against_the_ask(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The record has to say what the decision led to, not only what was decided."""
    created, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    await task
    adapter.created[-1]._on_update(
        {
            "sessionId": "agent-1",
            "update": {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "t1",
                "status": "completed",
            },
        }
    )
    shown = await call(paths, "ask.show", {"askId": ask_id})
    assert shown["outcome"]["status"] == "completed"


# -- what the second adapter forced above the seam ------------------------------


async def test_a_session_reports_what_its_gate_covers(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The mode alone does not say how much the agent will stop for. Two agents in the
    same named mode cover different ground, so the coverage is reported beside it."""
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    assert created["gate"]["coverage"] == "full"
    listed = (await call(paths, "session.list"))["sessions"]
    assert listed[0]["gate"]["coverage"] == "full"


async def test_a_partial_gate_is_stated_rather_than_left_to_be_discovered(paths: Paths):
    adapter = FakeAdapter(gate=Gate(coverage="partial", note="writes are not gated"))
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        assert created["gate"] == {
            "coverage": "partial",
            "note": "writes are not gated",
            "standingGrant": "agent-defined",
        }


async def test_a_standing_grant_wider_than_the_ask_is_refused(paths: Paths):
    """omp keys the grant on the tool's name, so allowing one `bash` call always would
    allow every later one. The app will not collect consent for calls nobody has read."""
    adapter = FakeAdapter(gate=Gate(coverage="partial", standing_grant="per-tool"))
    async with running_daemon(paths, adapter) as daemon:
        _, task = await gated(paths, adapter, daemon)
        ask_id = daemon.store.pending_asks()[0].ask_id
        with pytest.raises(RemoteError) as exc:
            await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_always"})
        assert exc.value.code == GRANT_TOO_WIDE
        assert "per tool" in str(exc.value)
        task.cancel()


async def test_refusing_the_wide_answer_leaves_the_narrow_one_available(paths: Paths):
    """The refusal is about scope, not about allowing. This one call can still be allowed."""
    adapter = FakeAdapter(gate=Gate(coverage="partial", standing_grant="per-tool"))
    async with running_daemon(paths, adapter) as daemon:
        _, task = await gated(paths, adapter, daemon)
        ask_id = daemon.store.pending_asks()[0].ask_id
        answered = await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
        assert answered["kind"] == "allow_once"
        assert await task == {"outcome": "selected", "optionId": "allow-once"}


async def test_a_refused_grant_leaves_the_ask_pending_and_unrecorded(paths: Paths):
    """A refusal by the app is not an answer. The ask must still be waiting on a human."""
    adapter = FakeAdapter(gate=Gate(coverage="partial", standing_grant="per-tool"))
    async with running_daemon(paths, adapter) as daemon:
        _, task = await gated(paths, adapter, daemon)
        ask_id = daemon.store.pending_asks()[0].ask_id
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_always"})
        assert [a.ask_id for a in daemon.store.pending_asks()] == [ask_id]
        task.cancel()


async def test_an_agent_whose_grant_scope_is_unmodelled_still_passes_it_through(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    """The refusal is keyed on a measured fact, not on suspicion. Where the app has not
    measured the scope it carries the human's answer as it always did."""
    _, task = await gated(paths, adapter, daemon)
    ask_id = daemon.store.pending_asks()[0].ask_id
    answered = await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_always"})
    assert answered["optionId"] == "allow-all"
    assert await task == {"outcome": "selected", "optionId": "allow-all"}


# -- foreign sessions ------------------------------------------------------------


def _found(session_id="a-1", path="/t/a.jsonl", cwd="/work", when=None, pid=None):
    return Discovered(
        agent_session_id=session_id,
        path=path,
        cwd=cwd,
        last_activity_at=time.time() if when is None else when,
        pid=pid,
    )


async def test_a_running_agent_the_app_never_started_appears_in_the_listing(paths: Paths, live_pid):
    adapter = FakeAdapter()
    adapter.processes[live_pid] = _found(pid=live_pid)
    handles = [ProcessHandle(pid=live_pid, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        result = await call(paths, "session.discover")
        assert len(result["adopted"]) == 1
        rows = (await call(paths, "session.list"))["sessions"]
        assert rows[0]["origin"] == "foreign"
        assert rows[0]["live"] is True
        assert rows[0]["pid"] == live_pid
        assert rows[0]["cwd"] == "/work"


async def test_a_sweep_whose_process_read_fails_keeps_a_live_session_live(paths: Paths, live_pid):
    """A `ps` that fails says nothing about which process runs (#1018)."""
    adapter = FakeAdapter()
    adapter.processes[live_pid] = _found(pid=live_pid)
    handles: list[ProcessHandle] | None = [ProcessHandle(pid=live_pid, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        await call(paths, "session.discover")
        handles = None
        await call(paths, "session.discover")
        [row] = (await call(paths, "session.list"))["sessions"]
        assert row["live"] is True
        assert row["pid"] == live_pid


async def test_a_foreign_session_with_a_process_is_live_in_the_extension_form(
    paths: Paths, live_pid
):
    adapter = FakeAdapter()
    adapter.processes[live_pid] = _found(pid=live_pid)
    handles = [ProcessHandle(pid=live_pid, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles) as daemon:
        await call(paths, "session.discover")
        (form,) = daemon.extension_sessions(None)
        assert form["live"] is True


async def test_a_session_found_twice_is_adopted_once(paths: Paths):
    """The same session turns up in the process table and on disk, and a sweep runs
    every minute. Adoption is keyed on the agent's id, so it happens once."""
    adapter = FakeAdapter()
    adapter.processes[7] = _found(pid=7)
    adapter.on_disk = [_found()]
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        first = await call(paths, "session.discover")
        second = await call(paths, "session.discover")
        assert len(first["adopted"]) == 1
        assert second["adopted"] == []
        assert len((await call(paths, "session.list"))["sessions"]) == 1


async def test_a_foreign_session_is_unknown_not_crashed_when_no_process_is_found(
    paths: Paths,
):
    """Never infer a crash from silence. Nobody watched this session end."""
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["liveness"] == "unknown"
        assert "nobody watched" in row["livenessReason"]


async def test_a_live_process_that_cannot_be_attributed_is_counted_not_dropped(
    paths: Paths,
):
    """ "I can see one I cannot name" is true; silence would read as "there are none"."""
    adapter = FakeAdapter()
    handles = [ProcessHandle(pid=99, argv=("/usr/local/bin/fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        result = await call(paths, "session.discover")
        assert result["unattributed"] == {"fake": 1}
        assert result["adopted"] == []


async def test_a_claude_model_call_is_not_counted_as_unmatched(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    """hage's own `claude -p --no-session-persistence` calls are no session (#417)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    handles = [
        ProcessHandle(pid=98, argv=("claude", "-p", "--no-session-persistence")),
        ProcessHandle(pid=99, argv=("claude",)),
    ]
    async with running_daemon(
        paths, FakeAdapter(), scan=lambda: handles, adapters={"claude": ClaudeAdapter()}
    ):
        result = await call(paths, "session.discover")
        assert result["unattributed"] == {"claude": 1}


async def test_an_agent_process_below_the_daemon_is_not_counted_as_unmatched(paths: Paths):
    """omp, which hage drives, runs `codex app-server` helpers of its own (#418)."""
    handles = [
        ProcessHandle(pid=98, argv=("/usr/local/bin/fake",), ppid=os.getpid()),
        ProcessHandle(pid=99, argv=("/usr/local/bin/fake",), ppid=1),
    ]
    async with running_daemon(paths, FakeAdapter(), scan=lambda: handles):
        result = await call(paths, "session.discover")
        assert result["unattributed"] == {"fake": 1}


async def test_a_foreign_session_reports_no_gate_rather_than_a_permissive_one(
    paths: Paths,
):
    """`none` would read as "wide open by choice". The app is not the client here."""
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["gate"]["coverage"] == "unobserved"


async def test_reading_a_foreign_session_states_when_it_read_and_when_the_agent_wrote(
    paths: Paths,
):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    adapter.records["/t/a.jsonl"] = [
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}
    ]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        result = await call(paths, "session.read", {"sessionId": sid})
        assert len(result["updates"]) == 1
        assert result["readAt"] >= result["activityAt"]
        assert result["reset"] is False


async def test_a_second_read_returns_only_what_the_agent_added(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    adapter.records["/t/a.jsonl"] = [{"sessionUpdate": "agent_message_chunk"}]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.read", {"sessionId": sid})
        adapter.records["/t/a.jsonl"].append({"sessionUpdate": "user_message_chunk"})
        second = await call(paths, "session.read", {"sessionId": sid})
        assert [u["sessionUpdate"] for u in second["updates"]] == ["user_message_chunk"]


async def test_a_peek_does_not_advance_the_cursor(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    adapter.records["/t/a.jsonl"] = [{"sessionUpdate": "agent_message_chunk"}]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.read", {"sessionId": sid, "peek": True})
        again = await call(paths, "session.read", {"sessionId": sid})
        assert len(again["updates"]) == 1


async def test_a_rewritten_prefix_is_reported_as_a_reset_not_as_new_content(
    paths: Paths,
):
    """Compaction rewrites history. Reading the new prefix as an append would present
    old turns as things that just happened."""
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    adapter.records["/t/a.jsonl"] = [{"sessionUpdate": "agent_message_chunk"}]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.read", {"sessionId": sid})
        adapter.head_hash = "h1"
        after = await call(paths, "session.read", {"sessionId": sid})
        assert after["reset"] is True
        assert len(after["updates"]) == 1


async def test_forgetting_a_session_removes_the_apps_record_only(paths: Paths):
    """Explicit, never automatic — and the agent's own files are not this app's."""
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.forget", {"sessionId": sid})
        assert (await call(paths, "session.list"))["sessions"] == []


async def test_a_forgotten_session_stays_forgotten(paths: Paths):
    """Forgetting drops the record, not the file — and the record stays dropped.

    Corrects the behaviour this ticket's predecessor shipped: without a tombstone the
    next sweep re-adopts what was just forgotten a minute later, which makes `forget`
    a no-op with a delay rather than the app's opinion.
    """
    adapter = FakeAdapter()
    adapter.on_disk = [_found()]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        assert (await call(paths, "session.forget", {"sessionId": sid}))["entombed"]
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"] == []

        stones = (await call(paths, "session.forgotten"))["tombstones"]
        assert [t["sessionId"] for t in stones] == [sid]
        restored = await call(paths, "session.unforget", {"sessionId": sid})
        assert restored["sessionId"] == sid
        rows = (await call(paths, "session.list"))["sessions"]
        assert [r["sessionId"] for r in rows] == [sid]


async def test_a_session_older_than_the_window_is_not_newly_adopted(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found(when=1000.0)]
    async with running_daemon(paths, adapter):
        assert (await call(paths, "session.discover", {"since": 60}))["adopted"] == []
        assert len((await call(paths, "session.discover", {"since": 0}))["adopted"]) == 1


async def test_a_connected_client_does_not_keep_a_cancelled_daemon_alive(
    paths: Paths, adapter: FakeAdapter
):
    """Cancelling serve() is what the first SIGINT does. A shutdown must never depend on
    a client choosing to disconnect."""
    d = Daemon(paths, Store.open(paths.db), {"fake": adapter}, scan=lambda: [])
    serving = asyncio.create_task(d.serve())
    for _ in range(200):
        if paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    client = await connect(paths)
    await client.call("daemon.ping")
    serving.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(serving), timeout=2)
    except asyncio.CancelledError:
        pass
    except TimeoutError:
        serving.cancel()
        pytest.fail("the daemon was still waiting on a connected client")
    finally:
        await client.close()
        d.store.close()


async def test_a_session_found_before_its_transcript_has_it_attached_once_it_exists(
    paths: Paths,
):
    """A live agent that has not written its first record is adopted with nothing to
    read, and a later sweep binds the transcript when it appears."""
    adapter = FakeAdapter()
    adapter.processes[5] = _found(path=None, pid=5)
    handles = [ProcessHandle(pid=5, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles):
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["transcript"] is None
        assert row["readable"] is False

        adapter.processes[5] = _found(path="/t/a.jsonl", pid=5)
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["transcript"] == "/t/a.jsonl"
        assert row["readable"] is True


async def test_a_sweep_that_finds_no_transcript_keeps_the_one_already_bound(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found(path="/t/a.jsonl")]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        adapter.on_disk = [_found(path=None)]
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["transcript"] == "/t/a.jsonl"


async def test_a_transcript_already_attached_is_not_swapped_for_another_naming_it(
    paths: Paths,
    tmp_path,
):
    """Two files can name one session; the row must not flip between them each sweep."""
    first = tmp_path / "first.jsonl"
    first.write_text("{}\n")
    adapter = FakeAdapter()
    adapter.on_disk = [_found(path=str(first))]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        adapter.on_disk = [_found(path="/t/other.jsonl")]
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["transcript"] == str(first)

        first.unlink()
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["transcript"] == "/t/other.jsonl"


async def test_a_cwd_found_later_fills_an_empty_one_and_files_the_session(
    paths: Paths,
    tmp_path,
):
    """An agy `-p` run was adopted with no cwd before hage read agy's own summary."""
    root = tmp_path / "repo"
    root.mkdir()
    adapter = FakeAdapter()
    adapter.on_disk = [_found(cwd="")]
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Repo work", "roots": [str(root)]})
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"][0]["cwd"] == ""
        adapter.on_disk = [_found(cwd=str(root))]
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert (row["cwd"], row["task"], row["taskAssignedBy"]) == (str(root), "repo-work", "rule")
        adapter.on_disk = [_found(cwd="/elsewhere")]
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"][0]["cwd"] == str(root)


# -- temporary cwds ----------------------------------------------------------------


async def test_a_session_in_a_temp_folder_is_hidden_by_default_and_counted(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [
        _found("a-1", "/t/a.jsonl", cwd="/work"),
        _found("a-2", "/t/b.jsonl", cwd=f"{FAKE_TEMP_ROOT}/scratchpad/A"),
    ]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        hidden = await call(paths, "session.list")
        assert [r["cwd"] for r in hidden["sessions"]] == ["/work"]
        assert hidden["sessions"][0]["tempCwd"] is False
        assert hidden["hiddenTempCwd"] == 1
        shown = await call(paths, "session.list", {"tempCwd": "show"})
        assert {r["cwd"]: r["tempCwd"] for r in shown["sessions"]} == {
            "/work": False,
            f"{FAKE_TEMP_ROOT}/scratchpad/A": True,
        }
        assert shown["hiddenTempCwd"] == 0


async def test_a_temp_folder_session_waiting_on_you_is_never_hidden(paths: Paths):
    adapter = FakeAdapter()
    adapter.on_disk = [_found("a-2", "/t/b.jsonl", cwd=f"{FAKE_TEMP_ROOT}/x")]
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "session.discover")
        sid = daemon.store.list()[0].session_id
        daemon.store.create_ask(
            ask_id="k1",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=[],
            created_at=time.time(),
        )
        listed = await call(paths, "session.list")
        assert [r["sessionId"] for r in listed["sessions"]] == [sid]
        assert listed["sessions"][0]["tempCwd"] is True
        assert listed["hiddenTempCwd"] == 0


async def test_an_unknown_temp_cwd_switch_is_refused(paths: Paths):
    async with running_daemon(paths, FakeAdapter()):
        with pytest.raises(RemoteError):
            await call(paths, "session.list", {"tempCwd": "sometimes"})


async def test_an_agent_that_cannot_start_sessions_is_refused_before_any_row(paths: Paths):
    from hage.extensions.agy.adapter import AgyAdapter

    class ReadOnly(AgyAdapter):
        def session_capabilities(self, origin):
            return read_only(super().session_capabilities(origin))

    async with running_daemon(paths, FakeAdapter(), adapters={"agy": ReadOnly()}) as d:
        with pytest.raises(RemoteError) as exc:
            await call(paths, "session.new", {"agent": "agy", "cwd": "/tmp", "mode": "default"})
        assert exc.value.code == UNSUPPORTED
        assert "agy cannot start sessions" in str(exc.value)
        assert d.store.list() == []


async def test_stopping_a_session_that_is_not_live_is_refused_and_writes_nothing(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async with running_daemon(paths, adapter) as d:
        before = d.store.get(created["sessionId"])
        with pytest.raises(RemoteError) as exc:
            await call(paths, "session.stop", {"sessionId": created["sessionId"]})
        assert exc.value.code == -32003
        assert "not live" in str(exc.value)
        after = d.store.get(created["sessionId"])
        assert (after.liveness, after.liveness_reason, after.exited_at) == (
            before.liveness,
            before.liveness_reason,
            before.exited_at,
        )


async def test_stopping_an_agent_that_already_died_records_no_clean_exit(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async def gone() -> None:
        raise ConnectionResetError("Connection lost")

    adapter.created[0].stop = gone
    result = await call(paths, "session.stop", {"sessionId": created["sessionId"]})
    row = daemon.store.get(created["sessionId"])
    assert result["liveness"] == row.liveness == "unknown"
    assert "already gone" in row.liveness_reason
    assert created["sessionId"] not in daemon.live


async def test_a_missing_agent_binary_is_refused_before_any_row(paths: Paths):
    class Unprobed(FakeAdapter):
        def probe(self) -> None:
            raise OperationUnavailable("'fake-acp' is not on PATH")

    async with running_daemon(paths, Unprobed()) as d:
        with pytest.raises(RemoteError) as exc:
            await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        assert exc.value.code == -32003
        assert d.store.list() == []


async def test_the_session_forms_read_the_asks_once_when_none_is_pending(
    daemon: Daemon, paths: Paths, monkeypatch
):
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    reads = []
    original = daemon.store.session_asks

    def counted(*args, **kwargs):
        reads.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(daemon.store, "session_asks", counted)
    assert len(daemon.extension_sessions(None)) == 2
    assert len(reads) == 1
