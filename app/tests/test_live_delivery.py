"""Live delivery (#387, decided in #360): an extension's idle prompt reaches a live session
hage does not drive through the agent's own channel, the hage extension of omp and pi."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_extension_daemon import no_builtins, probe  # noqa: F401 - the fixture is autouse

import hage
from hage import daemon as daemon_module
from hage import preflight
from hage.extensions.pi import hook as pi_hook
from hage.extensions.pi.adapter import PiAdapter
from hage.live_channel import Channels
from hage.store import Store

SESSION = "01JPI0000000000000000000LD"


class Channel:
    """The extension's held connection, played by the test: it reads each frame the daemon
    sends and answers with the outcome the test sets; None does not answer. Its events go on
    the same connection, as the extension's `send` does."""

    def __init__(
        self,
        socket: Path,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        outcome: str | None,
        session: str,
    ) -> None:
        self.socket, self.reader, self.writer, self.outcome = socket, reader, writer, outcome
        self.session = session
        self.frames: list[dict] = []
        # Run on each frame before the answer: what the extension sends in between.
        self.before_answer = None
        self._replies: dict[int, asyncio.Future] = {}
        self._ids = iter(range(1000, 10**6))
        self.task = asyncio.create_task(self._answer())

    async def _answer(self) -> None:
        while line := await self.reader.readline():
            message = json.loads(line)
            if "method" not in message:
                reply = self._replies.pop(message.get("id"), None)
                if reply is not None and not reply.done():
                    reply.set_result(message.get("result"))
                continue
            self.frames.append(message)
            if self.before_answer is not None:
                await self.before_answer(message)
            if self.outcome is None:
                continue
            self.writer.write(
                (
                    json.dumps(
                        {"jsonrpc": "2.0", "id": message["id"], "result": {"outcome": self.outcome}}
                    )
                    + "\n"
                ).encode()
            )
            await self.writer.drain()

    def write(self, event: str, **payload) -> int:
        id_ = next(self._ids)
        self.writer.write((json.dumps(_hook(event, payload, id_, self.session)) + "\n").encode())
        return id_

    async def report(self, event: str, **payload) -> None:
        """An event the extension sends, and the daemon's reply to it."""
        reply = asyncio.get_running_loop().create_future()
        self._replies[self.write(event, **payload)] = reply
        await self.writer.drain()
        await asyncio.wait_for(reply, 5)

    def close(self) -> None:
        self.task.cancel()
        self.writer.close()


def _hook(event: str, payload: dict, id_: int = 1, session: str = SESSION) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": id_,
        "method": "hook.permission",
        "params": {
            "agent": "pi",
            "event": event,
            "payload": {
                "sessionId": session,
                "sessionFile": f"/tmp/pi/{session}.jsonl",
                "cwd": "/tmp/pi-ws",
                "pid": os.getpid(),
                **payload,
            },
        },
    }


async def channel(
    paths,
    outcome: str | None = "sent",
    frames=("session.prompt",),
    session: str = SESSION,
    **hello_extra,
) -> Channel:
    reader, writer = await asyncio.open_unix_connection(str(paths.socket))
    transcript = paths.home / f"{session}.jsonl"
    if not transcript.exists():
        transcript.write_text('{"type":"session"}\n')
    hello = {"sessionFile": str(transcript), **hello_extra}
    if frames is not None:
        hello["frames"] = list(frames)
    writer.write((json.dumps(_hook("session_start", hello, session=session)) + "\n").encode())
    await writer.drain()
    held = Channel(paths.socket, reader, writer, outcome, session)
    for _ in range(200):
        if await _session(paths, session):
            return held
        await asyncio.sleep(0.01)
    raise AssertionError("the channel never held")


async def _session(paths, session: str = SESSION) -> str | None:
    found = next(
        (
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["agentSessionId"] == session and s["live"]
        ),
        None,
    )
    return found["sessionId"] if found else None


async def test_an_idle_live_session_gets_the_prompt_through_its_channel(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)
        sent = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", "hop": 2})
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        origins = d.store.turn_origins(sid)
        held.close()
    assert sent["sent"] == "started" and sent["refused"] is None and sent["woke"] is False
    assert sent["requestId"]
    [frame] = held.frames
    assert frame["method"] == "session.prompt"
    assert frame["params"] == {"text": "hi", "requestId": sent["requestId"]}
    assert (turn["source"], turn["extension"], turn["sender"], turn["hop"], turn["requestId"]) == (
        "extension",
        "probe",
        "s_from",
        2,
        sent["requestId"],
    )
    [origin] = origins
    assert (origin["request_id"], origin["extension"], origin["sender"], origin["hop"]) == (
        sent["requestId"],
        "probe",
        "s_from",
        2,
    )


async def test_turns_gives_a_live_sessions_channel_turn_as_list_and_turn_do(paths, adapter):
    """The session is live by its process, not driven: `turns` must not read `live` alone."""
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)
        sent = await call(paths, "ext.probe.prompt", {"id": sid})
        turns = await call(paths, "ext.probe.turns", {})
        expected = await call(paths, "ext.probe.listTurns", {})
        driven = sid in d.live
        held.close()
    assert not driven
    [found] = turns
    assert (found["id"], found["agent"], found["turn"]["requestId"]) == (
        sid,
        "pi",
        sent["requestId"],
    )
    assert turns == expected


async def test_turns_leaves_out_a_session_whose_agent_is_off_as_list_does(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)
        await call(paths, "ext.probe.prompt", {"id": sid})
        on = await call(paths, "ext.probe.turns", {})
        d.agents_off["pi"] = "off"
        turns = await call(paths, "ext.probe.turns", {})
        expected = await call(paths, "ext.probe.listTurns", {})
        held.close()
    assert [t["id"] for t in on] == [sid]
    assert turns == expected == []


async def test_the_channel_turn_ends_when_the_extension_says_so(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)
        sent = await call(paths, "ext.probe.prompt", {"id": sid})
        (paths.home / f"{SESSION}.jsonl").write_text('{"type":"session"}\n{"type":"message"}\n')
        await held.report("channel_turn_end", requestId=sent["requestId"])
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        [origin] = d.store.turn_origins(sid)
        held.close()
    assert turn is None
    assert origin["end_offset"] > origin["transcript_offset"]


async def test_a_busy_or_typing_agent_refuses_and_no_turn_is_recorded(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, outcome="busy")
        sid = await _session(paths)
        busy = await call(paths, "ext.probe.prompt", {"id": sid})
        held.outcome = "typing"
        typing = await call(paths, "ext.probe.prompt", {"id": sid})
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        origins = d.store.turn_origins(sid)
        held.close()
    assert busy == {"sent": None, "refused": "busy", "woke": False, "requestId": None}
    assert typing == {"sent": None, "refused": "typing", "woke": False, "requestId": None}
    assert turn is None and origins == []


async def test_a_second_idle_prompt_is_refused_while_the_first_is_not_yet_started(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths, outcome=None)
        sid = await _session(paths)
        first = asyncio.ensure_future(call(paths, "ext.probe.prompt", {"id": sid, "text": "one"}))
        for _ in range(200):
            if held.frames:
                break
            await asyncio.sleep(0.01)
        held.outcome = "busy"
        second = await call(paths, "ext.probe.prompt", {"id": sid, "text": "two"})
        held.writer.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": held.frames[0]["id"],
                        "result": {"outcome": "sent"},
                    }
                )
                + "\n"
            ).encode()
        )
        await held.writer.drain()
        started = await first
        held.close()
    assert second == {"sent": None, "refused": "busy", "woke": False, "requestId": None}
    assert [f["params"]["text"] for f in held.frames] == ["one"]
    assert started["sent"] == "started"


async def test_an_extension_without_the_frame_is_no_channel_and_is_not_asked(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths, frames=None)
        sid = await _session(paths)
        refused = await call(paths, "ext.probe.prompt", {"id": sid, "wake": True})
        held.close()
    assert refused == {"sent": None, "refused": "no-channel", "woke": False, "requestId": None}
    assert held.frames == []


async def test_a_live_session_with_no_extension_held_is_no_channel(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)
        held.close()
        for _ in range(200):
            if sid not in d.held_pids:
                break
            await asyncio.sleep(0.01)
        d.live_pids[sid] = os.getpid()
        refused = await call(paths, "ext.probe.prompt", {"id": sid})
        del d.live_pids[sid]
        exited = await call(paths, "ext.probe.prompt", {"id": sid})
    assert refused["refused"] == "no-channel"
    assert exited["refused"] == "not-driven"


async def test_an_extension_from_before_level_22_still_sees_not_driven(paths, adapter):
    probe(paths, api=21)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths)
        sid = await _session(paths)
        old = await call(paths, "ext.probe.prompt", {"id": sid})
        not_if_idle = await call(paths, "ext.probe.prompt", {"id": sid, "ifIdle": False})
        held.close()
    assert old["refused"] == not_if_idle["refused"] == "not-driven"
    assert held.frames == []


async def test_an_agent_that_does_not_answer_is_no_answer_and_a_resend_keeps_its_request_id(
    paths, adapter, monkeypatch
):
    monkeypatch.setattr(daemon_module, "EXTENSION_REPLY", 0.2)
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, outcome=None)
        sid = await _session(paths)
        silent = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi"})
        held.outcome = "sent"
        again = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi"})
        other = await call(paths, "ext.probe.prompt", {"id": sid, "text": "another"})
        origins = d.store.turn_origins(sid)
        held.close()
    assert silent == {"sent": None, "refused": "no-answer", "woke": False, "requestId": None}
    first, second, third = held.frames
    assert second["params"]["requestId"] == first["params"]["requestId"] == again["requestId"]
    assert again["sent"] == "started"
    assert third["params"]["requestId"] != first["params"]["requestId"]
    assert [o["request_id"] for o in origins] == [again["requestId"], other["requestId"]]


async def test_a_turn_that_ends_before_the_send_is_answered_is_not_left_open(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths)
        sid = await _session(paths)

        async def ends_first(frame) -> None:
            (paths.home / f"{SESSION}.jsonl").write_text('{"type":"session"}\n{"type":"m"}\n')
            held.write("channel_turn_end", requestId=frame["params"]["requestId"])

        held.before_answer = ends_first
        sent = await call(paths, "ext.probe.prompt", {"id": sid})
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        [origin] = d.store.turn_origins(sid)
        held.close()
    assert sent["sent"] == "started"
    assert turn is None
    assert origin["end_offset"] > origin["transcript_offset"]


async def test_a_queued_prompt_the_human_dropped_is_forgotten(paths, adapter):
    probe(paths, api=23)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, outcome="queued")
        sid = await _session(paths)
        queued = await call(paths, "ext.probe.prompt", {"id": sid, "queue": True})
        await held.report("channel_queue_drop", requestIds=[queued["requestId"]])
        await held.report("channel_turn_start", requestId=queued["requestId"])
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        origins = d.store.turn_origins(sid)
        held.close()
    assert turn is None and origins == []


async def test_another_session_cannot_end_or_start_a_channel_turn(paths, adapter):
    probe(paths, api=23)
    other = "01JPI0000000000000000000XX"
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, outcome="queued")
        sid = await _session(paths)
        intruder = await channel(paths, session=other)
        queued = await call(paths, "ext.probe.prompt", {"id": sid, "queue": True})
        await intruder.report("channel_turn_start", requestId=queued["requestId"])
        not_started = d.store.turn_origins(sid)
        await held.report("channel_turn_start", requestId=queued["requestId"])
        await intruder.report("channel_turn_end", requestId=queued["requestId"])
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        held.close()
        intruder.close()
    assert not_started == []
    assert turn["requestId"] == queued["requestId"]


async def test_after_a_daemon_restart_the_channel_turn_is_recovered_or_closed(paths, adapter):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths)
        sid = await _session(paths)
        running = await call(paths, "ext.probe.prompt", {"id": sid, "text": "one"})
        done = await call(paths, "ext.probe.prompt", {"id": sid, "text": "two"})
    held.close()
    transcript = paths.home / f"{SESSION}.jsonl"
    transcript.write_text('{"type":"session"}\n{"type":"message"}\n')
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, channelTurn=running["requestId"])
        sid = await _session(paths)
        turn = await call(paths, "ext.probe.turn", {"id": sid})
        closed = {o["request_id"]: o["end_offset"] for o in d.store.turn_origins(sid)}
        transcript.write_text('{"type":"session"}\n{"type":"message"}\n{"type":"more"}\n')
        await held.report("channel_turn_end", requestId=running["requestId"])
        ended = {o["request_id"]: o["end_offset"] for o in d.store.turn_origins(sid)}
        held.close()
    assert turn["requestId"] == running["requestId"] and turn["extension"] == "probe"
    assert closed[running["requestId"]] is None and closed[done["requestId"]] is not None
    assert ended[running["requestId"]] == transcript.stat().st_size


@pytest.mark.usefixtures("present_agents")
async def test_doctor_names_a_running_agent_that_loaded_an_older_extension(paths, adapter):
    probe(paths, api=22)
    # pi's doctor checks are its adapter extension's.
    shutil.copytree(
        Path(hage.__file__).parent / "extensions" / "pi", paths.home / "extensions" / "pi"
    )
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths, frames=("session.steer",))
        diagnosis = await asyncio.to_thread(preflight.diagnose, paths)
        held.close()
    found = diagnosis.found["pi-channel"]
    assert found.state == "broken"
    assert "restart the agent process" in found.reason and str(os.getpid()) in found.reason
    assert (
        next(d for d in diagnosis.features if d.feature.id == "pi-live-delivery").state
        == "unavailable"
    )


# -- queue behind a running turn (#389) ----------------------------------------


async def test_a_queued_prompt_has_no_turn_until_the_extension_says_it_started(paths, adapter):
    probe(paths, api=23)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        held = await channel(paths, outcome="queued")
        sid = await _session(paths)
        queued = await call(paths, "ext.probe.prompt", {"id": sid, "text": "later", "queue": True})
        before = await call(paths, "ext.probe.turn", {"id": sid})
        origins_before = d.store.turn_origins(sid)
        await held.report("channel_turn_start", requestId=queued["requestId"])
        during = await call(paths, "ext.probe.turn", {"id": sid})
        [origin] = d.store.turn_origins(sid)
        (paths.home / f"{SESSION}.jsonl").write_text('{"type":"session"}\n{"type":"message"}\n')
        await held.report("channel_turn_end", requestId=queued["requestId"])
        after = await call(paths, "ext.probe.turn", {"id": sid})
        [ended] = d.store.turn_origins(sid)
        held.close()
    assert queued["sent"] == "queued" and queued["refused"] is None and queued["requestId"]
    [frame] = held.frames
    assert frame["params"] == {"text": "later", "requestId": queued["requestId"], "queue": True}
    assert before is None and origins_before == []
    assert (during["source"], during["extension"], during["hop"], during["requestId"]) == (
        "extension",
        "probe",
        1,
        queued["requestId"],
    )
    assert (origin["request_id"], origin["extension"], origin["sender"]) == (
        queued["requestId"],
        "probe",
        "s_from",
    )
    assert after is None and ended["end_offset"] > ended["transcript_offset"]


# -- the real extension, under bun --------------------------------------------

HOST = Path(__file__).with_name("fake_omp_host.ts")


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_sends_only_when_idle_with_an_empty_editor(paths, adapter, tmp_path):
    probe(paths, api=22)
    extension = tmp_path / "hage.ts"
    extension.write_text(pi_hook.HOOK.render(paths.socket))
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            SESSION,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        async def emit(name: str, **data) -> None:
            host.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
            await host.stdin.drain()

        async def prompt(text: str) -> dict:
            return await call(paths, "ext.probe.prompt", {"id": sid, "text": text})

        async def settled() -> None:
            # The host runs its stdin events in order, so its reply to "tools" comes after them.
            await emit("tools")
            while "tools" not in json.loads(await asyncio.wait_for(host.stdout.readline(), 5)):
                pass

        try:
            await emit("session_start", reason="startup")
            for _ in range(500):
                if sid := await _session(paths):
                    break
                await asyncio.sleep(0.01)
            first = await prompt("first")
            said = json.loads(await asyncio.wait_for(host.stdout.readline(), 5))
            during = await prompt("during the run")
            await emit("agent_end")
            for _ in range(500):
                if await call(paths, "ext.probe.turn", {"id": sid}) is None:
                    break
                await asyncio.sleep(0.01)
            await emit("busy", busy=True)
            await settled()
            busy = await prompt("busy")
            await emit("busy", busy=False)
            await emit("editor", text="half a thought")
            await settled()
            typing = await prompt("typing")
        finally:
            host.kill()
            await host.wait()
    assert first["sent"] == "started" and first["requestId"]
    assert said == {"text": "first", "options": {"expandPromptTemplates": False}}
    assert [r["refused"] for r in (during, busy, typing)] == ["busy", "busy", "typing"]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_queues_behind_a_turn_and_reports_each_queued_turn(
    paths, adapter, tmp_path
):
    probe(paths, api=23)
    extension = tmp_path / "hage.ts"
    extension.write_text(pi_hook.HOOK.render(paths.socket))
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            SESSION,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        async def emit(name: str, **data) -> None:
            host.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
            await host.stdin.drain()

        async def prompt(text: str) -> dict:
            return await call(paths, "ext.probe.prompt", {"id": sid, "text": text, "queue": True})

        async def turn_becomes(request_id) -> None:
            for _ in range(500):
                turn = await call(paths, "ext.probe.turn", {"id": sid})
                if (turn or {}).get("requestId") == request_id:
                    return
                await asyncio.sleep(0.01)
            raise AssertionError(f"the turn never became {request_id}")

        try:
            await emit("session_start", reason="startup")
            for _ in range(500):
                if sid := await _session(paths):
                    break
                await asyncio.sleep(0.01)
            await emit("busy", busy=True)
            await emit("editor", text="the human's draft")
            one = await prompt("one")
            two = await prompt("two")
            said = [json.loads(await asyncio.wait_for(host.stdout.readline(), 5)) for _ in range(2)]
            before = await call(paths, "ext.probe.turn", {"id": sid})
            await emit("turn_start")
            await emit(
                "message_start",
                message={"role": "user", "content": [{"type": "text", "text": "one"}]},
            )
            await turn_becomes(one["requestId"])
            await emit("message_start", message={"role": "user", "content": "two"})
            await turn_becomes(two["requestId"])
            await emit("busy", busy=False)
            await emit("agent_end")
            await turn_becomes(None)
            idle_with_draft = await prompt("three")
        finally:
            host.kill()
            await host.wait()
    assert [r["sent"] for r in (one, two)] == ["queued", "queued"]
    assert said == [
        {"text": t, "options": {"deliverAs": "followUp", "expandPromptTemplates": False}}
        for t in ("one", "two")
    ]
    assert before is None
    assert idle_with_draft["refused"] == "typing"


class Host:
    """The real hage.ts under bun, in the fake host."""

    def __init__(self, paths, extension: Path) -> None:
        self.paths, self.extension, self.sid = paths, extension, None

    async def __aenter__(self) -> Host:
        self.proc = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(self.extension),
            SESSION,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await self.emit("session_start", reason="startup")
        for _ in range(500):
            self.sid = await _session(self.paths)
            if self.sid:
                return self
            await asyncio.sleep(0.01)
        raise AssertionError("the extension never held")

    async def __aexit__(self, *_) -> None:
        self.proc.kill()
        await self.proc.wait()

    async def emit(self, name: str, **data) -> None:
        self.proc.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
        await self.proc.stdin.drain()

    async def prompt(self, text: str, **params) -> dict:
        return await call(self.paths, "ext.probe.prompt", {"id": self.sid, "text": text, **params})

    async def said(self, timeout: float = 5) -> dict | None:
        """The next line the host prints (a `sendUserMessage`), or None within `timeout`."""
        try:
            return json.loads(await asyncio.wait_for(self.proc.stdout.readline(), timeout))
        except TimeoutError:
            return None


async def until(check) -> None:
    for _ in range(500):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


def _extension(paths, tmp_path, start_ms: int | None = None) -> Path:
    extension = tmp_path / "hage.ts"
    text = pi_hook.HOOK.render(paths.socket)
    if start_ms is not None:
        assert "const START_MS = " in text
        text = re.sub(r"const START_MS = \d+;", f"const START_MS = {start_ms};", text)
    extension.write_text(text)
    return extension


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_answers_a_resend_again_and_does_not_send_twice(
    paths, adapter, tmp_path, monkeypatch
):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        async with Host(paths, _extension(paths, tmp_path)) as host:
            monkeypatch.setattr(daemon_module, "EXTENSION_REPLY", 0)
            silent = await host.prompt("once")
            first = await host.said()
            monkeypatch.setattr(daemon_module, "EXTENSION_REPLY", 2.0)
            again = await host.prompt("once")
            second = await host.said(0.3)
            turn = await call(paths, "ext.probe.turn", {"id": host.sid})
    assert silent["refused"] == "no-answer"
    assert first["text"] == "once" and second is None
    assert again["sent"] == "started" and turn["requestId"] == again["requestId"]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_a_send_that_starts_no_turn_does_not_hold_the_channel_busy(paths, adapter, tmp_path):
    probe(paths, api=22)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        async with Host(paths, _extension(paths, tmp_path, start_ms=50)) as host:
            lost = await host.prompt("lost")
            await host.said()
            await asyncio.sleep(0.1)
            later = await host.prompt("later")
            turn = await call(paths, "ext.probe.turn", {"id": host.sid})
    assert lost["sent"] == later["sent"] == "started"
    assert turn["requestId"] == later["requestId"]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_a_queued_prompt_the_human_cleared_is_reported_dropped(paths, adapter, tmp_path):
    probe(paths, api=23)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}) as d:
        async with Host(paths, _extension(paths, tmp_path)) as host:
            await host.emit("busy", busy=True)
            queued = await host.prompt("one", queue=True)
            await host.said()
            await host.emit("busy", busy=False)
            await host.emit("agent_end")
            await until(lambda: not d._channels._requests)
    assert queued["sent"] == "queued"


async def test_a_prompt_with_the_channel_off_refuses_a_live_session_and_writes_nothing(
    paths, adapter
):
    """A scheduled prompt never writes to a session live in a terminal (ADR 0010)."""
    probe(paths, api=91)
    async with running_daemon(paths, adapter, adapters={"pi": PiAdapter()}):
        held = await channel(paths)
        sid = await _session(paths)
        idle = await call(paths, "ext.probe.prompt", {"id": sid, "channel": False})
        woken = await call(paths, "ext.probe.prompt", {"id": sid, "channel": False, "wake": True})
        held.close()
    refused = {"sent": None, "refused": "not-driven", "woke": False, "requestId": None}
    assert idle == woken == refused
    assert held.frames == []


def test_a_channel_turn_an_agent_session_started_is_a_session_turn():
    store = Store.in_memory()
    store.add_turn_origin("s_target", 0, 1.0, request_id="r1", extension=None, sender="s_a", hop=1)
    channels = Channels(store=store, transcript_size=lambda _: 0)
    channels.hold("s_target", "pi", None, ["session.prompt"], "r1", driven=False)
    turn = channels.turn("s_target")
    assert (turn["source"], turn["extension"], turn["sender"], turn["hop"]) == (
        "session",
        None,
        "s_a",
        1,
    )
