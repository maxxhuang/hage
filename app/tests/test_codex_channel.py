"""Agent messages queued in a live Codex session through the daemon."""

import time

from conftest import call, running_daemon
from test_extension_daemon import no_builtins, probe  # noqa: F401

from hage.extensions.codex.adapter import CodexAdapter


async def test_a_live_codex_session_queues_with_the_setting_on(
    paths, adapter, tmp_path, monkeypatch
):
    home = tmp_path / "codex"
    home.mkdir()
    calls = tmp_path / "calls"
    binary = tmp_path / "codex-bin"
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.164.0; exit; fi\n[ "$1" = app-server ] && exit 1\nprintf "%s\\n" "$@" > "$CALLS"\n'
    )
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    monkeypatch.setenv("CALLS", str(calls))
    probe(paths, api=24)
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "codex": CodexAdapter(home=str(home))}
    ) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        result = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hello", "queue": True})
    assert result["sent"] == "queued" and result["requestId"]
    assert calls.read_text().splitlines() == ["queue", "--thread", "thread-1", "--message", "hello"]


async def test_each_queued_codex_message_starts_only_its_own_turn(
    paths, adapter, tmp_path, monkeypatch
):
    import json

    home = tmp_path / "codex"
    home.mkdir()
    binary = tmp_path / "codex-bin"
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.164.0; fi\nexit 0\n'
    )
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "thread-1"}}) + "\n"
    )
    codex = CodexAdapter(home=str(home))
    probe(paths, api=24)
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex}) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=str(transcript),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        await d.turns.scan(sid, codex, str(transcript), live=True)
        first = await call(
            paths, "ext.probe.prompt", {"id": sid, "text": "first", "queue": True, "hop": 2}
        )
        second = await call(
            paths, "ext.probe.prompt", {"id": sid, "text": "second", "queue": True, "hop": 3}
        )

        def append(record):
            with transcript.open("a") as fh:
                fh.write(json.dumps(record) + "\n")

        def message(text):
            return {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            }

        append(message("human"))
        await d.turns.scan(sid, codex, str(transcript), live=True)
        assert await call(paths, "ext.probe.turn", {"id": sid}) is None
        append({"type": "event_msg", "payload": {"type": "task_complete"}})
        append(message("second"))
        await d.turns.scan(sid, codex, str(transcript), live=True)
        during = await call(paths, "ext.probe.turn", {"id": sid})
        assert during["requestId"] == second["requestId"] and during["hop"] == 3
        append({"type": "event_msg", "payload": {"type": "task_complete"}})
        append(message("first"))
        await d.turns.scan(sid, codex, str(transcript), live=True)
        during = await call(paths, "ext.probe.turn", {"id": sid})
        assert during["requestId"] == first["requestId"] and during["hop"] == 2


async def test_a_codex_socket_or_disabled_queue_refuses_delivery(
    paths, adapter, tmp_path, monkeypatch
):
    import socket

    home = paths.home / "codex"
    folder = home / "app-server-control"
    folder.mkdir(parents=True)
    binary = tmp_path / "codex-bin"
    binary.write_text('#!/bin/sh\n[ "$1" = app-server ] && exit 1\nprintf invoked > "$CALLS"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    probe(paths, api=24)
    codex = CodexAdapter(home=str(home))
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex}) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        off = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi"})
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(str(folder / "app-server-control.sock"))
        try:
            refused = await call(
                paths, "ext.probe.prompt", {"id": sid, "text": "hi", "queue": True}
            )
        finally:
            sock.close()
    assert off["refused"] == refused["refused"] == "no-channel"
    assert not (tmp_path / "calls").exists()


async def test_a_test_home_without_an_explicit_scratch_queue_home_cannot_send(
    paths, adapter, tmp_path, monkeypatch
):
    home = tmp_path / "codex"
    home.mkdir()
    binary = tmp_path / "codex-bin"
    binary.write_text('#!/bin/sh\n[ "$1" = app-server ] && exit 1\nprintf invoked > "$CALLS"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.delenv("HAGE_CODEX_QUEUE_HOME", raising=False)
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    probe(paths, api=24)
    codex = CodexAdapter(home=str(home))
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex}) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        result = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", "queue": True})
    assert result["refused"] == "no-channel"
    assert not (tmp_path / "calls").exists()


async def test_an_explicit_queue_home_allows_a_custom_hage_home_to_use_the_standard_codex_home(
    paths, adapter, tmp_path, monkeypatch
):
    from pathlib import Path

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    home = tmp_path / ".codex"
    home.mkdir()
    binary = tmp_path / "codex-bin"
    binary.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.164.0; fi\n')
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    probe(paths, api=24)
    codex = CodexAdapter(home=str(home))
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex}) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        result = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", "queue": True})
    assert result["sent"] == "queued"


async def test_a_human_prompt_uses_codex_queue_whatever_queue_in_turn_is(
    paths, adapter, tmp_path, monkeypatch
):
    """A prepared reply or an act is the human's prompt: `queue` (the `queueInTurn` setting
    of agent messages) does not gate it (#491)."""
    home = tmp_path / "codex"
    home.mkdir()
    calls = tmp_path / "calls"
    binary = tmp_path / "codex-bin"
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.164.0; exit; fi\n[ "$1" = app-server ] && exit 1\nprintf "%s\\n" "$@" > "$CALLS"\n'
    )
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    monkeypatch.setenv("CALLS", str(calls))
    probe(paths, api=41)
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "codex": CodexAdapter(home=str(home))}
    ) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        plain = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hello"})
        result = await call(
            paths, "ext.probe.prompt", {"id": sid, "text": "yes", "origin": "prepared reply"}
        )
    assert plain["refused"] == "no-channel"
    assert result["sent"] == "queued" and result["requestId"]
    assert calls.read_text().splitlines() == ["queue", "--thread", "thread-1", "--message", "yes"]


async def test_a_queued_prepared_reply_turn_is_told_as_the_humans(
    paths, adapter, tmp_path, monkeypatch
):
    """A session hage does not drive: the turn a queued prepared reply started is read from
    the transcript, and `turn.started`/`turn.ended` carry its origin (#491)."""
    import json

    from test_extension_daemon import seen

    home = tmp_path / "codex"
    home.mkdir()
    binary = tmp_path / "codex-bin"
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.164.0; fi\nexit 0\n'
    )
    binary.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX", str(binary))
    transcript = tmp_path / "rollout.jsonl"

    def append(record):
        with transcript.open("a") as fh:
            fh.write(json.dumps(record) + "\n")

    def message(role, text):
        kind = "input_text" if role == "user" else "output_text"
        return {
            "type": "response_item",
            "payload": {"type": "message", "role": role, "content": [{"type": kind, "text": text}]},
        }

    append({"type": "session_meta", "payload": {"id": "thread-1"}})
    codex = CodexAdapter(home=str(home))
    probe(paths, api=41)
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex}) as d:
        sid = "s_codex1"
        d.store.adopt(
            session_id=sid,
            agent_type="codex",
            agent_session_id="thread-1",
            cwd="/tmp",
            transcript_path=str(transcript),
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.live_pids[sid] = 4242
        await d.turns.scan(sid, codex, str(transcript), live=True)
        sent = await call(
            paths, "ext.probe.prompt", {"id": sid, "text": "yes", "origin": "prepared reply"}
        )
        append(message("user", "yes"))
        append(message("assistant", "done"))
        append({"type": "event_msg", "payload": {"type": "task_complete"}})
        await d.turns.scan(sid, codex, str(transcript), live=True)
        events = [(n, p) for n, p in await seen(paths, d) if n.startswith("turn.")]
    assert sent["sent"] == "queued"
    want = ("extension", "probe", "human", 0, "prepared reply")
    told = [
        (n, (p["source"], p["extension"], p["sender"], p["hop"], p["origin"])) for n, p in events
    ]
    assert told == [("turn.started", want), ("turn.ended", want)]
