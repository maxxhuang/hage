"""The claude channel (ADR 0003): a live claude session hage does not drive gets an agent
message on claude's cross-session socket, only behind the opt-in queue, always
`priority: "later"`. The receiver here is a fake socket that records the frames; no real
claude socket is used."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_extension_daemon import no_builtins, probe, seen  # noqa: F401 - the fixture is autouse

from hage.extensions.claude import channel as claude_channel
from hage.extensions.claude.adapter import ClaudeAdapter

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class FakeClaude:
    """claude's inbox socket and its registry file, played by the test. It records each line
    sent to it, and sends receipts back to the `from` address as claude does."""

    def __init__(self, registry: Path, version: str = "2.1.285", protocol: int = 1) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="hcc", dir="/tmp"))
        # Not the test's pid: hage's own socket in this folder is named by that.
        self.pid = 4242
        self.socket = self.dir / f"{self.pid}.sock"
        self.lines: list[dict] = []
        self.entry = {
            "pid": self.pid,
            "sessionId": "cl-1",
            "cwd": "/tmp",
            "version": version,
            "peerProtocol": protocol,
            "messagingSocketPath": str(self.socket),
            "status": "idle",
        }
        registry.mkdir(parents=True, exist_ok=True)
        (registry / f"{self.pid}.json").write_text(json.dumps(self.entry))
        self.server: asyncio.Server | None = None

    async def start(self) -> FakeClaude:
        async def read(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            while line := await reader.readline():
                self.lines.append(json.loads(line))
            writer.close()

        self.server = await asyncio.start_unix_server(read, path=str(self.socket))
        return self

    async def frames(self, count: int = 1) -> list[dict]:
        for _ in range(300):
            if len(self.lines) >= count:
                break
            await asyncio.sleep(0.01)
        return self.lines

    async def receipt(self, frame: dict, status: str, **extra) -> None:
        address = frame["from"].removeprefix("uds:")
        _, writer = await asyncio.open_unix_connection(address)
        writer.write(
            (
                json.dumps(
                    {
                        "type": "control",
                        "action": "peer_message_status",
                        "status": status,
                        "orig_msg_id": frame["msg_id"],
                        "reason": "a reason",
                        **extra,
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        writer.close()

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class ClaudeFake(FakeAdapter):
    """claude's channel facts on a fake that reads no real claude folder."""

    agent_type = "claude"
    queue_only_channel = ClaudeAdapter.queue_only_channel
    channel_record = staticmethod(ClaudeAdapter.channel_record)
    queue_prompt, close, _channel = ClaudeAdapter.queue_prompt, ClaudeAdapter.close, None


def daemon(paths, adapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "claude": ClaudeFake()})


@pytest.fixture
def registry() -> Path:
    """The test's own registry (`HAGE_CLAUDE_SESSIONS`, set for every test)."""
    return Path(os.environ[claude_channel.REGISTRY_ENV])


@pytest.fixture
async def claude(registry):
    fake = await FakeClaude(registry).start()
    yield fake
    await fake.stop()


def live_claude(d, pid: int, transcript: Path | None = None) -> str:
    sid = "s_claude1"
    d.store.adopt(
        session_id=sid,
        agent_type="claude",
        agent_session_id="cl-1",
        cwd="/tmp",
        transcript_path=str(transcript) if transcript else None,
        last_activity_at=time.time(),
        discovered_at=time.time(),
    )
    d.live_pids[sid] = pid
    return sid


async def prompt(paths, sid: str, **params) -> dict:
    return await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", **params})


async def test_a_queued_send_is_one_later_frame_on_claudes_socket(paths, adapter, claude):
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        sent = await prompt(paths, sid, text="[hage agent message m-1]\nhi", queue=True)
        [frame] = await claude.frames()
    assert sent["sent"] == "queued" and sent["refused"] is None and sent["requestId"]
    assert frame["type"] == "user" and frame["priority"] == "later"
    assert frame["msgV"] == 1 and UUID.fullmatch(frame["msg_id"])
    assert frame["from"] == f"uds:{claude.dir / str(os.getpid())}.sock"
    assert frame["message"] == {
        "role": "user",
        "content": '<cross-session-message from-name="hage">\n'
        "[hage agent message m-1]\nhi\n</cross-session-message>",
    }
    assert "session_id" not in frame


async def test_without_the_queue_a_claude_session_has_no_channel(paths, adapter, claude):
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        refused = await prompt(paths, sid)
    assert refused == {"sent": None, "refused": "no-channel", "woke": False, "requestId": None}
    assert claude.lines == []


async def test_a_human_prompt_never_goes_through_claudes_socket(paths, adapter, claude):
    """claude shows a socket message as another session's, not the human's (#491)."""
    probe(paths, api=41)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        refused = await prompt(paths, sid, origin="prepared reply", queue=True)
    assert refused == {"sent": None, "refused": "no-channel", "woke": False, "requestId": None}
    assert claude.lines == []


@pytest.mark.parametrize(
    "change",
    [
        {"version": "2.1.284"},
        {"version": "2.1.317"},
        {"peerProtocol": 2},
        {"messagingSocketPath": None},
    ],
)
async def test_a_claude_outside_the_measured_range_or_with_no_socket_has_no_channel(
    paths, adapter, registry, change
):
    fake = await FakeClaude(registry).start()
    (registry / f"{fake.pid}.json").write_text(json.dumps({**fake.entry, **change}))
    probe(paths, api=24)
    try:
        async with daemon(paths, adapter) as d:
            sid = live_claude(d, fake.pid)
            refused = await prompt(paths, sid, queue=True)
    finally:
        await fake.stop()
    assert refused["refused"] == "no-channel" and fake.lines == []


async def test_an_extension_from_before_level_24_gets_no_claude_channel(paths, adapter, claude):
    probe(paths, api=23)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        refused = await prompt(paths, sid, queue=True)
    assert refused["refused"] == "no-channel" and claude.lines == []


async def test_a_send_that_fails_turns_the_channel_off_for_that_process(paths, adapter, claude):
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        claude.server.close()
        await claude.server.wait_closed()
        claude.socket.unlink(missing_ok=True)
        # A socket file that no one listens on: the connect fails.
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(str(claude.socket))
        failed = await prompt(paths, sid, queue=True)
        dead.close()
        claude.socket.unlink()
        await claude.start()
        still_off = await prompt(paths, sid, queue=True)
    assert failed["refused"] == still_off["refused"] == "no-channel"
    assert claude.lines == []


async def receipts(paths, d, count: int) -> list[dict]:
    for _ in range(300):
        found = [p for n, p in await seen(paths, d) if n == "channel.receipt"]
        if len(found) >= count:
            return found
        await asyncio.sleep(0.01)
    return found


async def test_claudes_receipts_reach_extensions_by_request_id(paths, adapter, claude):
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        first = await prompt(paths, sid, text="one", queue=True)
        second = await prompt(paths, sid, text="two", queue=True)
        one, two = await claude.frames(2)
        await claude.receipt(one, "held")
        await claude.receipt(one, "delivered")
        await claude.receipt(two, "expired", status_detail="refused")
        await claude.receipt({**two, "msg_id": str(uuid.uuid4())}, "denied")
        events = await receipts(paths, d, 3)
        await asyncio.sleep(0.05)
        events = await receipts(paths, d, 3)
    assert [(e["requestId"], e["status"]) for e in events] == [
        (first["requestId"], "held"),
        (first["requestId"], "delivered"),
        (second["requestId"], "refused"),
    ]
    assert {e["sessionId"] for e in events} == {sid}


def record(**origin) -> str:
    return (
        json.dumps(
            {
                "type": "user",
                **({"origin": origin} if origin else {}),
                "message": {"role": "user", "content": "x"},
            }
        )
        + "\n"
    )


def peer_record(pid: int | None = None) -> str:
    return record(kind="peer", name="hage", verifiedPeerPid=pid or os.getpid())


async def test_a_queued_claude_message_has_its_turn_at_the_turn_with_its_own_record(
    paths, adapter, claude, tmp_path
):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(record())
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid, transcript)
        queued = await prompt(paths, sid, queue=True, hop=3)
        before = await call(paths, "ext.probe.turn", {"id": sid})
        with transcript.open("a") as fh:
            fh.write(peer_record())
        d.turns.on_turn(sid, "turn.started", time.time())
        during = await call(paths, "ext.probe.turn", {"id": sid})
        d.turns.on_turn(sid, "turn.ended", time.time())
        after = await call(paths, "ext.probe.turn", {"id": sid})
    assert before is None and after is None
    assert (during["requestId"], during["hop"], during["extension"]) == (
        queued["requestId"],
        3,
        "probe",
    )


async def test_a_turn_with_no_record_of_the_message_is_not_taken_for_it(
    paths, adapter, claude, tmp_path
):
    """The human types a turn while claude holds the message in its dialog; another daemon's
    message, or one from before the send, is not this one either."""
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(peer_record())
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid, transcript)
        queued = await prompt(paths, sid, queue=True)
        with transcript.open("a") as fh:
            fh.write(record() + peer_record(pid=1))
        d.turns.on_turn(sid, "turn.started", time.time())
        human = await call(paths, "ext.probe.turn", {"id": sid})
        d.turns.on_turn(sid, "turn.ended", time.time())
        with transcript.open("a") as fh:
            fh.write(peer_record())
        d.turns.on_turn(sid, "turn.started", time.time())
        mine = await call(paths, "ext.probe.turn", {"id": sid})
    assert human is None
    assert mine["requestId"] == queued["requestId"]


async def test_a_test_home_with_no_registry_override_reaches_no_claude_session(
    paths, adapter, claude, monkeypatch
):
    monkeypatch.delenv(claude_channel.REGISTRY_ENV)
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid)
        refused = await prompt(paths, sid, queue=True)
    assert refused["refused"] == "no-channel" and claude.lines == []


async def test_a_message_claude_let_go_gets_no_turn(paths, adapter, claude, tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("")
    probe(paths, api=24)
    async with daemon(paths, adapter) as d:
        sid = live_claude(d, claude.pid, transcript)
        await prompt(paths, sid, queue=True)
        [frame] = await claude.frames()
        await claude.receipt(frame, "expired")
        await receipts(paths, d, 1)
        transcript.write_text(peer_record())
        d.turns.on_turn(sid, "turn.started", time.time())
        turn = await call(paths, "ext.probe.turn", {"id": sid})
    assert turn is None


def test_claude_declares_a_channel_that_only_queues_and_its_record():
    assert ClaudeAdapter.queue_only_channel is True
    assert ClaudeAdapter.channel_record(
        {"type": "user", "origin": {"kind": "peer", "name": "hage", "verifiedPeerPid": os.getpid()}}
    )
    assert not ClaudeAdapter.channel_record({"type": "user", "origin": {"kind": "human"}})
