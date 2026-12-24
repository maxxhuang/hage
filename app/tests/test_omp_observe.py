"""omp, surface O: hage observes omp's own dialog and never answers it (#66).

omp's extension events say when its Approve/Deny dialog opens and closes, keyed by
`toolCallId` (`docs/research/observe-only-signal.md`). hage shows the wait, records how it
ended from omp's own record, and refuses an answer. One held connection per session closes
every open wait when omp goes away.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage.cli import RemoteError
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter

SESSION = "01JOMP000000000000000000AA"
CALL = "toolu_omp_1"


def payload(**more) -> dict:
    return {
        "sessionId": SESSION,
        "sessionFile": f"/tmp/omp/{SESSION}.jsonl",
        "cwd": "/tmp/omp-ws",
        **more,
    }


def event(name: str, **more) -> dict:
    return {"agent": "omp", "event": name, "payload": payload(**more)}


def requested(key: str = CALL, command: str = "echo one") -> dict:
    return event(
        "tool_approval_requested",
        toolName="bash",
        toolCallId=key,
        args={"command": command},
        approvalMode="always-ask",
    )


def resolved(key: str = CALL, approved: bool = True, reason: str | None = None) -> dict:
    return event(
        "tool_approval_resolved",
        toolName="bash",
        toolCallId=key,
        approved=approved,
        **({"reason": reason} if reason else {}),
    )


def daemon(paths, adapter):
    return running_daemon(paths, adapter, adapters={"omp": OmpAdapter()})


async def pending(paths) -> list[dict]:
    return (await call(paths, "ask.pending"))["asks"]


async def ended(paths, ask_id: str) -> dict:
    return await call(paths, "ask.show", {"askId": ask_id})


async def row(paths, session_id: str) -> dict:
    return next(
        s for s in (await call(paths, "session.list"))["sessions"] if s["sessionId"] == session_id
    )


# -- the installer -----------------------------------------------------------


def test_install_writes_the_extension_with_the_socket(tmp_path) -> None:
    sock = tmp_path / "daemon.sock"
    result = omp_hook.install(tmp_path, sock)
    target = Path(result["shim"])
    assert target == omp_hook.extension_path(tmp_path) and target.name.startswith("hage")
    assert json.dumps(str(sock)) in target.read_text()
    state = omp_hook.state(tmp_path)
    assert state["available"] and not state["stale"] and state["socket"] == str(sock)


def test_a_stale_extension_is_refreshed_with_its_own_socket(tmp_path) -> None:
    omp_hook.install(tmp_path, tmp_path / "a.sock")
    target = omp_hook.extension_path(tmp_path)
    target.write_text(target.read_text().replace("RETRY_MS = 5000", "RETRY_MS = 1"))
    assert omp_hook.state(tmp_path)["stale"] is True
    omp_hook.refresh(tmp_path, tmp_path / "b.sock")
    assert omp_hook.state(tmp_path)["stale"] is False
    assert omp_hook.installed_socket(target) == str(tmp_path / "a.sock")


def test_uninstall_removes_only_its_file(tmp_path) -> None:
    omp_hook.install(tmp_path, tmp_path / "daemon.sock")
    herdr = omp_hook.extension_path(tmp_path).with_name("herdr-omp-agent-state.ts")
    herdr.write_text("// herdr\n")
    assert omp_hook.uninstall(tmp_path)["removed"] == 1
    assert not omp_hook.extension_path(tmp_path).exists() and herdr.exists()
    assert omp_hook.state(tmp_path)["installed"] is False


def test_another_home_never_touches_the_live_extension(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    live, test = tmp_path / ".hage", tmp_path / "hgtest"
    assert omp_hook.extension_path(live).name == "hage.ts"
    omp_hook.install(live, live / "daemon.sock")
    assert omp_hook.state(test)["installed"] is False
    omp_hook.install(test, test / "daemon.sock")
    omp_hook.uninstall(test)
    assert omp_hook.installed_socket(omp_hook.extension_path(live)) == str(live / "daemon.sock")


# -- reading omp's events ----------------------------------------------------


@pytest.mark.parametrize(
    "approved, reason, expected",
    [
        (True, None, ("dialog", "ran")),
        (False, "denied by user", ("dialog", "not-run")),
        (False, "no interactive UI available", ("policy", "not-run")),
    ],
)
def test_how_omp_says_its_dialog_ended(approved, reason, expected) -> None:
    hook = omp_hook.read(
        "tool_approval_resolved", resolved(approved=approved, reason=reason)["payload"]
    )
    [ending] = hook.endings
    assert (ending.ended_by, ending.result) == expected and ending.call_key == CALL


def test_only_the_ask_tool_is_a_question() -> None:
    other = omp_hook.read("tool_execution_start", payload(toolName="bash", toolCallId=CALL))
    assert other.action == "pass"
    asked = omp_hook.read(
        "tool_execution_start",
        payload(toolName="ask", toolCallId=CALL, args={"questions": [{"question": "Go on?"}]}),
    )
    assert asked.action == "observe" and asked.tool_call["questions"] == ["Go on?"]


# -- the daemon's half -------------------------------------------------------


async def test_omp_at_its_dialog_is_waiting_on_you_until_it_is_approved(paths, adapter) -> None:
    async with daemon(paths, adapter):
        assert (await call(paths, "hook.permission", requested()))["stdout"] is None
        [ask] = await pending(paths)
        assert ask["kinds"] == [] and ask["title"] == "bash(echo one)"
        assert (await row(paths, ask["sessionId"]))["attention"] == "blocked-on-you"

        await call(paths, "hook.permission", resolved())
        assert await pending(paths) == []
        shown = await ended(paths, ask["askId"])
        assert (shown["state"], shown["endedBy"], shown["result"]) == (
            "ended-elsewhere",
            "dialog",
            "ran",
        )
        assert (await row(paths, ask["sessionId"]))["attention"] != "blocked-on-you"


async def test_deny_esc_and_ctrl_c_at_the_dialog_are_recorded_as_denied(paths, adapter) -> None:
    async with daemon(paths, adapter):
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        await call(paths, "hook.permission", resolved(approved=False, reason="denied by user"))
        shown = await ended(paths, ask["askId"])
        assert (shown["endedBy"], shown["result"]) == ("dialog", "not-run")


async def test_hage_offers_no_answer_and_says_where_to_answer(paths, adapter) -> None:
    async with daemon(paths, adapter):
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        with pytest.raises(RemoteError) as caught:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "answer it in omp's terminal" in str(caught.value)
        assert len(await pending(paths)) == 1


async def test_a_late_answer_names_where_the_observed_ask_ended(paths, adapter) -> None:
    async with daemon(paths, adapter):
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        await call(paths, "hook.permission", resolved())
        with pytest.raises(RemoteError) as caught:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        assert "omp's own dialog" in str(caught.value), caught.value


async def test_the_end_of_one_call_leaves_another_open(paths, adapter) -> None:
    async with daemon(paths, adapter):
        await call(paths, "hook.permission", requested("a"))
        await call(paths, "hook.permission", requested("b", "echo two"))
        await call(paths, "hook.permission", resolved("a"))
        [left] = await pending(paths)
        assert left["title"] == "bash(echo two)"


async def test_omps_question_is_observed_until_it_is_answered(paths, adapter) -> None:
    async with daemon(paths, adapter):
        await call(
            paths,
            "hook.permission",
            event(
                "tool_execution_start",
                toolName="ask",
                toolCallId=CALL,
                args={"questions": [{"id": "q", "question": "Go on?"}]},
            ),
        )
        [ask] = await pending(paths)
        assert ask["kinds"] == [] and "terminal" in ask["title"]
        await call(
            paths,
            "hook.permission",
            event(
                "tool_execution_end",
                toolName="ask",
                toolCallId=CALL,
                isError=False,
                result="User selected: Yes",
            ),
        )
        shown = await ended(paths, ask["askId"])
        assert (shown["endedBy"], shown["result"]) == ("dialog", "ran")
        assert "User selected: Yes" in shown["note"]


async def held(paths, **more) -> asyncio.StreamWriter:
    reader, writer = await asyncio.open_unix_connection(str(paths.socket))
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "hook.permission",
        "params": event("session_start", **more),
    }
    writer.write((json.dumps(request) + "\n").encode())
    await writer.drain()
    return writer


async def until(check, limit: float = 2.0) -> None:
    for _ in range(int(limit / 0.01)):
        if await check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never became true")


async def test_the_hold_adopts_the_session_before_any_ask(paths, adapter) -> None:
    async with daemon(paths, adapter):
        writer = await held(paths)
        try:

            async def ours() -> list[dict]:
                return [
                    s
                    for s in (await call(paths, "session.list"))["sessions"]
                    if s["agentSessionId"] == SESSION
                ]

            async def adopted() -> bool:
                return bool(await ours())

            await until(adopted)
            [found] = await ours()
            assert found["agent"] == "omp" and found["cwd"] == "/tmp/omp-ws"
        finally:
            writer.close()


async def test_omp_going_away_ends_its_open_wait_at_once(paths, adapter) -> None:
    """The drop is the fact: exit, SIGKILL and a session switch all close the socket."""
    async with daemon(paths, adapter):
        writer = await held(paths)
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        writer.close()

        async def gone() -> bool:
            return await pending(paths) == []

        await until(gone)
        shown = await ended(paths, ask["askId"])
        assert (shown["endedBy"], shown["result"]) == ("nobody", "not-run")
        assert "omp process ended" in shown["note"]


async def test_a_replaced_hold_still_ends_the_waits_of_its_process_once_its_replacement_left(
    paths, adapter
) -> None:
    async with daemon(paths, adapter):
        first = await held(paths, pid=os.getpid())
        await asyncio.sleep(0.2)
        second = await held(paths, pid=os.getpid())
        await asyncio.sleep(0.2)
        second.close()
        await asyncio.sleep(0.2)
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        first.close()

        async def gone() -> bool:
            return await pending(paths) == []

        await until(gone)
        shown = await ended(paths, ask["askId"])
        assert "omp process ended" in shown["note"]


async def test_an_omp_process_that_dies_while_another_holds_its_session_ends_its_waits(
    paths, adapter
) -> None:
    async with daemon(paths, adapter):
        first = await held(paths, pid=os.getpid())
        await asyncio.sleep(0.2)
        second = await held(paths, pid=os.getppid())
        await asyncio.sleep(0.2)
        await call(paths, "hook.permission", requested())
        [ask] = await pending(paths)
        first.close()
        try:

            async def gone() -> bool:
                return await pending(paths) == []

            await until(gone)
            shown = await ended(paths, ask["askId"])
            assert "omp process ended" in shown["note"]
        finally:
            second.close()


# -- the real extension, under bun --------------------------------------------

HOST = Path(__file__).with_name("fake_omp_host.ts")


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_reports_omps_dialog_end_to_end(paths, adapter, tmp_path) -> None:
    """The shipped file, loaded the way omp loads it, against a real daemon socket."""
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(paths.socket))
    async with daemon(paths, adapter):
        host = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(extension),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )

        async def emit(name: str, **data) -> None:
            host.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
            await host.stdin.drain()

        try:
            await emit("session_start")
            await emit(
                "tool_execution_start",
                toolName="bash",
                toolCallId=CALL,
                args={"command": "echo one"},
            )
            await emit(
                "tool_approval_requested",
                toolName="bash",
                toolCallId=CALL,
                approvalMode="always-ask",
            )

            async def asked() -> bool:
                return len(await pending(paths)) == 1

            await until(asked, 5)
            [ask] = await pending(paths)
            assert ask["title"] == "bash(echo one)"

            await emit("tool_approval_resolved", toolName="bash", toolCallId=CALL, approved=True)

            async def closed() -> bool:
                return await pending(paths) == []

            await until(closed, 5)
            assert (await ended(paths, ask["askId"]))["endedBy"] == "dialog"

            await emit(
                "tool_approval_requested",
                toolName="bash",
                toolCallId="second",
                approvalMode="always-ask",
            )
            await until(asked, 5)
            [second] = await pending(paths)
            host.kill()
            await until(closed, 5)
            assert (await ended(paths, second["askId"]))["endedBy"] == "nobody"
        finally:
            if host.returncode is None:
                host.kill()
            await host.wait()


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_extension_steers_a_running_turn_and_refuses_when_idle(paths, tmp_path) -> None:
    """#158: hage sends `session.steer` down the held connection; an idle omp is not steered,
    because the run would not show over ACP."""
    sock = paths.socket
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(sock))
    held: asyncio.Queue = asyncio.Queue()

    async def serve(reader, writer) -> None:
        await held.put((reader, writer))

    server = await asyncio.start_unix_server(serve, path=str(sock))
    host = await asyncio.create_subprocess_exec(
        "bun",
        str(HOST),
        str(extension),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def emit(name: str, **data) -> None:
        host.stdin.write((json.dumps({"event": name, "data": data}) + "\n").encode())
        await host.stdin.drain()

    async def steer(reader, writer, call_id: str) -> dict:
        writer.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": call_id,
                        "method": "session.steer",
                        "params": {"text": "also"},
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        while True:
            message = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if message.get("id") == call_id:
                return message["result"]

    try:
        await emit("session_start")
        reader, writer = await asyncio.wait_for(held.get(), 5)
        hello = json.loads(await asyncio.wait_for(reader.readline(), 5))
        assert hello["params"]["event"] == "session_start"

        assert await steer(reader, writer, "steer-1") == {"outcome": "idle"}

        await emit("busy", busy=True)
        await asyncio.sleep(0.1)
        assert await steer(reader, writer, "steer-2") == {"outcome": "queued"}
        sent = json.loads(await asyncio.wait_for(host.stdout.readline(), 5))
        assert sent == {"text": "also", "options": {"deliverAs": "steer"}}
        writer.close()
    finally:
        host.kill()
        await host.wait()
        server.close()
