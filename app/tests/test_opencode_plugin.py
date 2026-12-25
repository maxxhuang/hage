"""The OpenCode plugin (#1014), as the shipped file: rendered, loaded in a fake OpenCode server
(`fake_opencode_host.ts`, under bun) and talking to a real daemon, or to a fake that records.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from conftest import call
from opencode_wire import (
    CHILD,
    CWD,
    FORM,
    OTHER,
    REQUEST,
    SESSION,
    asked,
    form,
    hage,
    is_live,
    live,
    none_pending,
    not_live,
    one_pending,
    pending,
    replied,
    row,
    shown,
    until,
)
from waits import stays

from hage.cli import RemoteError
from hage.extensions.opencode import hook as opencode_hook
from hage.extensions.opencode.store import member_path, store_path

pytestmark = pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")

HOST = Path(__file__).with_name("fake_opencode_host.ts")


def info(parent: str | None = None, agent: str | None = None) -> dict:
    return {"id": "x", "location": {"directory": CWD}, "parentID": parent, "agent": agent}


class Host:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.lines: list[dict] = []
        self.errors: list[str] = []
        self._tasks = [
            asyncio.create_task(self._read(process.stdout, self._line)),
            asyncio.create_task(self._read(process.stderr, self.errors.append)),
        ]

    @classmethod
    async def start(cls, plugin: Path, env: dict[str, str], *args: str) -> Host:
        process = await asyncio.create_subprocess_exec(
            "bun",
            str(HOST),
            str(plugin),
            *args,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        return cls(process)

    def _line(self, text: str) -> None:
        with contextlib.suppress(ValueError):
            self.lines.append(json.loads(text))

    async def _read(self, stream: asyncio.StreamReader, take: Any) -> None:
        while text := await stream.readline():
            take(text.decode().rstrip("\n"))

    @property
    def pid(self) -> int:
        return self.process.pid

    async def send(self, **command: Any) -> None:
        self.process.stdin.write((json.dumps(command) + "\n").encode())
        await self.process.stdin.drain()

    async def setup(self, instance: int = 0) -> dict:
        await self.send(cmd="setup", instance=instance)
        return await self.line("setup", instance)

    async def emit(self, type_: str, data: dict) -> None:
        await self.send(cmd="emit", type=type_, data=data)

    async def session(
        self,
        session_id: str,
        parent: str | None = None,
        agent: str | None = None,
        instance: int | None = None,
    ):
        await self.send(cmd="session", id=session_id, info=info(parent, agent), instance=instance)

    async def line(self, key: str, value: Any = None, limit: float = 5) -> dict:
        found: dict | None = None

        async def seen() -> bool:
            nonlocal found
            found = next(
                (
                    line
                    for line in self.lines
                    if key in line and (value is None or line[key] == value)
                ),
                None,
            )
            return found is not None

        await until(seen, limit)
        return found

    async def pure(self, name: str, *args: Any) -> Any:
        before = len([line for line in self.lines if "pure" in line])
        await self.send(cmd="pure", name=name, args=list(args))

        async def answered() -> bool:
            return len([line for line in self.lines if "pure" in line]) > before

        await until(answered)
        return [line for line in self.lines if "pure" in line][before]["pure"]

    async def context(self, session_id: str, system: list[dict], instance: int = 0) -> list[dict]:
        before = len([line for line in self.lines if "context" in line])
        await self.send(cmd="context", instance=instance, sessionID=session_id, system=system)

        async def answered() -> bool:
            return len([line for line in self.lines if "context" in line]) > before

        await until(answered, 10)
        return [line for line in self.lines if "context" in line][before]["context"]

    async def stop(self) -> None:
        if self.process.returncode is None:
            self.process.kill()
        await self.process.wait()
        for task in self._tasks:
            task.cancel()


@pytest.fixture
def server_env(tmp_path) -> dict[str, str]:
    data = tmp_path / "data"
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(data),
    }


@pytest.fixture
def store(server_env) -> str:
    return str(Path(server_env["XDG_DATA_HOME"]) / "opencode" / "opencode.db")


@pytest.fixture
def plugin(paths, tmp_path) -> Path:
    target = tmp_path / "plugins" / "hage.ts"
    target.parent.mkdir()
    target.write_text(opencode_hook.HOOK.render(paths.socket))
    return target


@contextlib.asynccontextmanager
async def server(plugin: Path, env: dict[str, str], *args: str, instances: int = 1):
    host = await Host.start(plugin, env, *args)
    try:
        for instance in range(instances):
            await host.setup(instance)
        yield host
    finally:
        await host.stop()


class Recorder:
    def __init__(
        self,
        path: Path,
        standing: str | None = "hage standing text",
        declines: tuple[str, ...] = (),
        answers: dict[str, dict] | None = None,
    ) -> None:
        self.path = path
        self.standing = standing
        self.declines = declines
        self.answers = answers or {}
        self.requests: list[dict] = []
        self.connections = 0
        self.closed = 0
        self._server: asyncio.AbstractServer | None = None

    async def __aenter__(self) -> Recorder:
        self._server = await asyncio.start_unix_server(self._serve, path=str(self.path))
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def _serve(self, reader, writer) -> None:
        self.connections += 1
        try:
            await self._read(reader, writer)
        finally:
            self.closed += 1

    async def _read(self, reader, writer) -> None:
        while text := await reader.readline():
            message = json.loads(text)
            self.requests.append(message)
            params = message.get("params") or {}
            key = (params.get("payload") or {}).get("callKey")
            is_ask = params.get("event") == "permission.asked"
            reply = None
            if message["method"] == "hook.standing" and self.standing:
                reply = {"stdout": {"text": self.standing}}
            elif message["method"] == "hook.standing":
                reply = {"stdout": None}
            elif key in self.declines and is_ask:
                reply = {"stdout": None, "declined": "a hage prompt is open"}
            elif key in self.answers and is_ask:
                reply = {"stdout": self.answers[key]}
            elif params.get("event") not in ("session.execution.started", "permission.asked"):
                reply = {"stdout": None}
            if reply is not None:
                writer.write(
                    (
                        json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": reply}) + "\n"
                    ).encode()
                )
                await writer.drain()

    def events(self, name: str | None = None) -> list[dict]:
        found = [r["params"] for r in self.requests if r["method"] == "hook.permission"]
        return [p for p in found if name is None or p["event"] == name]


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"XDG_DATA_HOME": "/xdg/data"},
        {"XDG_DATA_HOME": "/xdg/data/"},
        {"OPENCODE_DB": "/elsewhere/oc.db"},
        {"OPENCODE_DB": "oc-dev.db"},
        {"OPENCODE_DB": "oc-dev.db", "XDG_DATA_HOME": "/xdg/data"},
        {"OPENCODE_DB": ":memory:"},
    ],
)
async def test_the_plugin_finds_the_store_the_way_hage_does(plugin, server_env, env, monkeypatch):
    for name in ("OPENCODE_DB", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", server_env["HOME"])
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    expected = store_path()
    async with server(plugin, server_env, instances=0) as host:
        found = await host.pure("storePath", env, server_env["HOME"])
        assert found == expected
        said = await host.pure("memberPath", found, SESSION)
        assert said == (member_path(expected, SESSION) if expected else "")


@pytest.mark.parametrize(
    "env, argv, kind",
    [
        ({"HAGE_STARTED": "1"}, ["bun", "x", "serve", "--service"], "service"),
        ({}, ["bun", "x", "serve", "--service"], "service"),
        ({"HAGE_STARTED": "1"}, ["bun", "x", "serve", "--stdio"], "driven"),
        ({}, ["bun", "x", "serve", "--stdio"], "private"),
        ({}, ["bun", "x", "acp"], "private"),
    ],
)
async def test_the_server_kind_is_the_shared_service_a_server_hage_drives_or_a_private_one(
    plugin, server_env, env, argv, kind
):
    async with server(plugin, server_env, instances=0) as host:
        assert await host.pure("serverKind", env, argv) == kind


async def test_only_a_humans_once_or_reject_reaches_opencode(plugin, server_env):
    async with server(plugin, server_env, instances=0) as host:
        for stdout, expected in [
            ({"decision": "once"}, "once"),
            ({"decision": "reject"}, "reject"),
            ({"decision": "always"}, None),
            ({"decision": "ALLOW"}, None),
            ({"cancelled": "stopped"}, None),
            (None, None),
        ]:
            assert await host.pure("replyFor", stdout) == expected


async def test_in_a_server_hage_started_the_plugin_sends_only_its_asks_and_adds_no_text(
    paths, plugin, server_env
):
    async with Recorder(paths.socket) as daemon:
        async with server(plugin, {**server_env, "HAGE_STARTED": "1"}) as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await host.emit("form.created", form())
            await host.emit("permission.asked", asked())
            await until(lambda: _async(len(daemon.requests) == 1))
            await host.emit("session.execution.succeeded", {"sessionID": SESSION})
            system = [{"text": "OpenCode's prompt"}]
            assert await host.context(SESSION, system) == system
            await stays(lambda: len(daemon.requests) == 1 and daemon.connections == 1)
            [ask] = daemon.events()
            assert ask["event"] == "permission.asked"
            assert (ask["payload"]["server"], ask["payload"]["callKey"]) == ("driven", REQUEST)
            assert host.errors == []


async def test_a_declined_driven_ask_is_forgotten_and_sends_no_end(paths, plugin, server_env):
    held = "per_2a3c26914001HeldHeldHeldHeld"
    async with Recorder(paths.socket, declines=(REQUEST,)) as daemon:
        async with server(plugin, {**server_env, "HAGE_STARTED": "1"}) as host:
            await host.session(SESSION)
            await host.emit("permission.asked", asked())
            await host.emit("permission.asked", asked(request=held))
            await until(lambda: _async(len(daemon.events("permission.asked")) == 2))
            await until(lambda: _async(daemon.closed == 1))
            await host.emit("permission.replied", replied())
            await host.emit("permission.replied", replied(request=held))
            await until(lambda: _async(len(daemon.events("permission.replied")) == 1))
            await stays(lambda: len(daemon.events("permission.replied")) == 1)
            [end] = daemon.events("permission.replied")
            assert (end["payload"]["callKey"], end["payload"]["server"]) == (held, "driven")
            assert host.errors == []


@pytest.mark.parametrize(
    "stdout, decision",
    [
        ({"decision": "once"}, "once"),
        ({"decision": "reject"}, "reject"),
        ({"cancelled": "the turn was interrupted"}, "reject"),
    ],
)
async def test_a_driven_server_replies_the_daemons_decision_and_rejects_a_cancelled_ask(
    paths, plugin, server_env, stdout, decision
):
    async with Recorder(paths.socket, answers={REQUEST: stdout}):
        async with server(plugin, {**server_env, "HAGE_STARTED": "1"}) as host:
            await host.session(SESSION)
            await host.emit("permission.asked", asked())
            sent = await host.line("reply")
            assert sent["reply"] == {
                "sessionID": SESSION,
                "requestID": REQUEST,
                "decision": decision,
            }
            assert host.errors == []


async def test_outside_a_driven_server_a_cancelled_ask_sends_no_reply(paths, plugin, server_env):
    async with Recorder(
        paths.socket, answers={REQUEST: {"cancelled": "the turn was interrupted"}}
    ) as daemon:
        async with server(plugin, server_env) as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await host.emit("permission.asked", asked())
            await until(lambda: _async(len(daemon.events("permission.asked")) == 1))
            await stays(lambda: not [line for line in host.lines if "reply" in line], seconds=0.5)
            assert host.errors == []


async def test_in_the_shared_service_the_plugin_reports_whatever_the_environment_says(
    paths, plugin, server_env
):
    async with Recorder(paths.socket) as daemon:
        env = {**server_env, "HAGE_STARTED": "1"}
        async with server(plugin, env, "serve", "--service") as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await until(lambda: _async(len(daemon.events("session.execution.started")) == 1))
            [hello] = daemon.events("session.execution.started")
            assert hello["payload"]["server"] == "service"
            assert hello["payload"]["pid"] == host.pid


async def _async(value):
    return value


async def test_a_turn_is_held_with_the_session_the_store_path_the_pid_and_the_server_kind(
    paths, plugin, server_env, store
):
    async with Recorder(paths.socket) as daemon:
        async with server(plugin, server_env) as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await until(lambda: _async(len(daemon.events()) == 1))
        [hello] = daemon.events()
        assert hello["agent"] == "opencode"
        assert hello["event"] == "session.execution.started"
        assert hello["payload"] == {
            "sessionId": SESSION,
            "sessionFile": f"{store}/{SESSION}",
            "cwd": CWD,
            "pid": host.pid,
            "server": "private",
        }


async def test_a_session_is_live_while_its_turn_runs_and_not_after(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        found = await row(paths)
        assert (found["agent"], found["pid"]) == ("opencode", host.pid)
        await host.emit("session.execution.succeeded", {"sessionID": SESSION})
        await not_live(paths)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        await host.emit("session.execution.interrupted", {"sessionID": SESSION, "reason": "user"})
        await not_live(paths)


async def test_a_killed_server_ends_liveness_and_its_open_ask(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store):
        host = await Host.start(plugin, server_env)
        try:
            await host.setup()
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await is_live(paths)
            await host.emit("permission.asked", asked())
            ask = await one_pending(paths)
        finally:
            await host.stop()
        await not_live(paths)
        await none_pending(paths)
        assert (await shown(paths, ask["askId"]))["state"] != "pending"


async def test_two_sessions_of_one_server_are_live_by_their_own_connections(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        for native in (SESSION, OTHER):
            await host.session(native)
            await host.emit("session.execution.started", {"sessionID": native})
            await is_live(paths, native)
        await host.emit("session.execution.succeeded", {"sessionID": SESSION})
        await not_live(paths, SESSION)
        assert await live(paths, OTHER)
        assert (await row(paths, OTHER))["pid"] == host.pid


@pytest.mark.parametrize(
    "kind, decision, result",
    [("allow_once", "once", "ran"), ("reject_once", "reject", "not-run")],
)
async def test_a_hage_answer_is_the_reply_opencode_takes_and_its_dialog_end_is_the_result(
    paths, adapter, plugin, server_env, store, kind, decision, result
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("permission.asked", asked())
        ask = await one_pending(paths)
        detail = await shown(paths, ask["askId"])
        assert detail["toolCall"]["title"] == "shell(echo hvask1)"
        assert [o["kind"] for o in detail["options"]] == ["allow_once", "reject_once"]
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": kind})
        sent = await host.line("reply")
        assert sent["reply"] == {"sessionID": SESSION, "requestID": REQUEST, "decision": decision}
        await host.emit("permission.replied", replied(reply=decision))
        await none_pending(paths)

        async def learned() -> bool:
            return (await shown(paths, ask["askId"])).get("result") == result

        await until(learned)
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["chosenKind"]) == ("answered", kind)


async def test_an_ask_answered_at_opencodes_dialog_first_ends_there_and_a_late_answer_is_refused(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("permission.asked", asked())
        ask = await one_pending(paths)
        await host.emit("permission.replied", replied(reply="reject"))
        await none_pending(paths)
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["endedBy"], done["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert [line for line in host.lines if "reply" in line] == []


async def test_an_ask_that_hage_opens_after_its_end_arrived_still_ends_at_the_dialog(
    paths, adapter, plugin, server_env, store, monkeypatch
):
    async with hage(paths, adapter, store) as daemon, server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)

        end_seen = asyncio.Event()
        open_ask, take_end = daemon.asks.from_hook, daemon.asks.end_calls

        async def opens_after_the_end(*args: Any, **kwargs: Any) -> dict:
            await end_seen.wait()
            return await open_ask(*args, **kwargs)

        def end_calls(agent_type: str, hook: Any) -> None:
            take_end(agent_type, hook)
            if any(e.call_key == REQUEST for e in hook.endings):
                end_seen.set()

        monkeypatch.setattr(daemon.asks, "from_hook", opens_after_the_end)
        monkeypatch.setattr(daemon.asks, "end_calls", end_calls)

        await host.emit("permission.asked", asked())
        await host.emit("permission.replied", replied(reply="reject"))
        await asyncio.wait_for(end_seen.wait(), 5)

        async def resolved() -> bool:
            seen = (await call(paths, "ask.pending"))["recentlyResolved"]
            return len(seen) == 1

        await until(resolved)
        assert await pending(paths) == []
        [ask] = (await call(paths, "ask.pending"))["recentlyResolved"]
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["endedBy"], done["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )
        assert [line for line in host.lines if "reply" in line] == []


async def test_a_subagents_ask_is_the_top_level_sessions_and_the_reply_goes_to_the_subagent(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.session(CHILD, parent=SESSION, agent="general")
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("session.execution.started", {"sessionID": CHILD})
        await host.emit("permission.asked", asked(session=CHILD, command="echo from child"))
        ask = await one_pending(paths)
        top = await row(paths)
        assert ask["sessionId"] == top["sessionId"]
        assert await row(paths, CHILD) is None
        assert ask["subagent"] == {"id": CHILD, "type": "general"}
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        sent = await host.line("reply")
        assert sent["reply"]["sessionID"] == CHILD
        await host.emit("session.execution.succeeded", {"sessionID": CHILD})
        assert await live(paths)


async def test_a_session_the_plugin_cannot_look_up_is_taken_for_a_top_level_one(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.send(cmd="fail", get=True)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        assert (await row(paths))["cwd"] != ""


async def test_a_session_the_first_instance_cannot_look_up_is_found_through_another_instance(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env, instances=2) as host:
        await host.session(SESSION, instance=1)
        await host.session(CHILD, parent=SESSION, agent="general", instance=1)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        assert (await row(paths))["cwd"] == CWD
        await host.emit("session.execution.started", {"sessionID": CHILD})
        await host.emit("permission.asked", asked(session=CHILD, command="echo from child"))
        ask = await one_pending(paths)
        assert ask["subagent"] == {"id": CHILD, "type": "general"}
        assert await row(paths, CHILD) is None
        assert host.errors == []


async def test_a_turn_whose_connection_fails_to_end_leaves_no_unhandled_rejection(
    paths, plugin, server_env
):
    async with Recorder(paths.socket) as daemon:
        async with server(plugin, server_env) as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await until(lambda: _async(len(daemon.events("session.execution.started")) == 1))
            await host.send(cmd="fail", end=True)
            await host.emit("session.execution.succeeded", {"sessionID": SESSION})
            await host.line("ended", True)
            await host.pure("serverKind", {}, [])
            assert [line for line in host.lines if "unhandled" in line] == []
            assert host.errors == []
            assert host.process.returncode is None


async def test_a_question_form_is_an_observed_ask_that_ends_at_its_cancel_or_its_tool_call(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("form.created", form(form_id="frm_other", kind="other"))
        await host.emit("form.created", form())
        ask = await one_pending(paths)
        detail = await shown(paths, ask["askId"])
        assert detail["toolCall"]["questions"] == ["Pick one"] and detail["options"] == []
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await host.emit("form.cancelled", {"id": FORM, "sessionID": SESSION})
        await none_pending(paths)
        assert (await shown(paths, ask["askId"]))["endedBy"] == "dialog"

        await host.emit("form.created", form(form_id="frm_second", tool="call_q2"))
        second = await one_pending(paths)
        await host.emit("session.tool.success", {"sessionID": SESSION, "id": "call_q2"})
        await none_pending(paths)
        done = await shown(paths, second["askId"])
        assert (done["endedBy"], done["result"]) == ("dialog", "ran")


async def test_several_instances_in_one_server_report_each_event_once_and_a_reload_keeps_one(
    paths, plugin, server_env
):
    async with Recorder(paths.socket) as daemon:
        async with server(plugin, server_env, instances=3) as host:
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await host.emit("permission.asked", asked())
            await host.emit("session.execution.started", {"sessionID": OTHER})
            await until(lambda: _async(len(daemon.events("session.execution.started")) == 2))
            assert len(daemon.events("permission.asked")) == 1

            await host.send(cmd="cleanup", instance=0)
            await host.line("cleanup", 0)
            await host.emit("permission.replied", replied())
            await until(lambda: _async(len(daemon.events("permission.replied")) == 1))
            await host.emit("session.execution.succeeded", {"sessionID": SESSION})
            await until(lambda: _async(len(daemon.events("session.execution.succeeded")) == 1))

            for instance in (1, 2):
                await host.send(cmd="cleanup", instance=instance)
                await host.line("cleanup", instance)
            await host.setup(5)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await until(lambda: _async(len(daemon.events("session.execution.started")) == 3))
            await host.emit("permission.asked", asked(request="per_after"))
            await until(lambda: _async(len(daemon.events("permission.asked")) == 2))
            assert host.errors == []
        starts = [e["payload"]["sessionId"] for e in daemon.events("session.execution.started")]
        assert sorted(starts) == sorted([SESSION, OTHER, SESSION])


async def test_known_limit_a_reload_during_a_turn_drops_its_hold_until_the_next_turn_starts(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        await host.emit("permission.asked", asked())
        await one_pending(paths)
        await host.send(cmd="cleanup", instance=0)
        await host.line("cleanup", 0)
        await host.setup(1)
        await not_live(paths)
        await none_pending(paths)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await is_live(paths)
        assert host.errors == []


async def test_the_standing_text_is_added_at_each_step_and_asked_once_for_the_top_level_session(
    paths, plugin, server_env
):
    async with Recorder(paths.socket) as daemon:
        async with server(plugin, server_env) as host:
            await host.session(SESSION)
            await host.session(CHILD, parent=SESSION, agent="general")
            prompt = [{"text": "OpenCode's prompt", "metadata": {"a": 1}}]
            first = await host.context(SESSION, prompt)
            assert [p["text"] for p in first] == ["OpenCode's prompt", "hage standing text"]
            assert first[1]["metadata"] == {"a": 1}
            again = await host.context(SESSION, prompt)
            assert [p["text"] for p in again][-1] == "hage standing text"
            child = await host.context(CHILD, prompt)
            assert [p["text"] for p in child][-1] == "hage standing text"
            already = [{"text": "prompt"}, {"text": "see: hage standing text."}]
            assert await host.context(SESSION, already) == already
            asks = [r for r in daemon.requests if r["method"] == "hook.standing"]
            assert len(asks) == 1
            assert asks[0]["params"]["agent"] == "opencode"
            assert asks[0]["params"]["payload"]["sessionId"] == SESSION
            assert host.errors == []


async def test_the_standing_text_of_a_real_daemon_reaches_the_model_of_a_foreign_session(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        system = await host.context(SESSION, [{"text": "OpenCode's prompt"}])
        assert len(system) == 2 and "hage" in system[1]["text"]


async def test_with_no_daemon_nothing_is_sent_nothing_is_added_and_nothing_throws(
    plugin, server_env
):
    async with server(plugin, server_env) as host:
        await host.session(SESSION)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("permission.asked", asked())
        await host.emit("form.created", form())
        await host.emit("permission.replied", replied())
        await host.emit("session.execution.succeeded", {"sessionID": SESSION})
        system = [{"text": "OpenCode's prompt"}]
        assert await host.context(SESSION, system) == system
        assert await host.pure("serverKind", {}, []) == "private"
        assert host.errors == []


async def test_broken_input_and_failing_calls_never_throw_out_of_the_plugin(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store), server(plugin, server_env) as host:
        await host.session(SESSION)
        for type_, data in [
            ("permission.asked", None),
            ("permission.asked", {"id": 5}),
            ("form.created", {"form": None}),
            ("session.tool.failed", {}),
            ("session.created", None),
            ("session.execution.started", {}),
        ]:
            await host.emit(type_, data)
        await host.send(cmd="fail", reply=True)
        await host.emit("session.execution.started", {"sessionID": SESSION})
        await host.emit("permission.asked", asked())
        ask = await one_pending(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await host.emit("permission.replied", replied())
        await none_pending(paths)
        assert [line for line in host.lines if "reply" in line] == []
        assert await host.pure("serverKind", {}, []) == "private"
        assert host.errors == []


async def test_a_refused_hook_registration_still_leaves_a_plugin_that_reports(
    paths, adapter, plugin, server_env, store
):
    async with hage(paths, adapter, store):
        host = await Host.start(plugin, server_env)
        try:
            await host.send(cmd="fail", hook=True)
            setup = await host.setup()
            assert setup["cleanup"] == "function"
            await host.session(SESSION)
            await host.emit("session.execution.started", {"sessionID": SESSION})
            await is_live(paths)
            assert host.errors == []
        finally:
            await host.stop()
