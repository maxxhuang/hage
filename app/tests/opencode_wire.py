from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any

from conftest import call, running_daemon

from hage import jsonrpc
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.store import member_path

SESSION = "ses_d6bc19000001AbCdEfGhIjKlMn"
CHILD = "ses_d6bc19000002ChildChildChildCh"
OTHER = "ses_d6bc19000003OtherOtherOtherOt"
REQUEST = "per_2a3c26914001PLHMHXM7zUj350"
FORM = "frm_29448fe74001UJrOgFs1NxdSq1"
TOOL = "call_hv2"
CWD = "/work/proj"


def asked(session: str = SESSION, request: str = REQUEST, command: str = "echo hvask1") -> dict:
    return {
        "id": request,
        "sessionID": session,
        "action": "shell",
        "resources": [command],
        "save": ["echo *"],
        "source": {"type": "tool", "messageID": "msg_1", "id": TOOL},
    }


def replied(session: str = SESSION, request: str = REQUEST, reply: str = "once") -> dict:
    return {"sessionID": session, "requestID": request, "reply": reply}


def form(form_id: str = FORM, kind: str = "question", tool: str = "call_q1") -> dict:
    return {
        "form": {
            "id": form_id,
            "sessionID": SESSION,
            "title": "Questions",
            "metadata": {"kind": kind, "tool": {"messageID": "msg_1", "id": tool}},
            "fields": [
                {
                    "key": "q0",
                    "title": "hvq1",
                    "description": "Pick one",
                    "options": [
                        {"value": "Red", "label": "Red"},
                        {"value": "Blue", "label": "Blue"},
                    ],
                }
            ],
        }
    }


async def until(check, limit: float = 5.0) -> None:
    for _ in range(int(limit / 0.01)):
        if await check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never became true")


def hage(paths, adapter, store: str):
    return running_daemon(paths, adapter, adapters={"opencode": OpencodeAdapter(store=store)})


async def rows(paths) -> list[dict]:
    return (await call(paths, "session.list"))["sessions"]


async def row(paths, native: str = SESSION) -> dict | None:
    return next((s for s in await rows(paths) if s["agentSessionId"] == native), None)


async def pending(paths) -> list[dict]:
    return (await call(paths, "ask.pending"))["asks"]


async def shown(paths, ask_id: str) -> dict:
    return await call(paths, "ask.show", {"askId": ask_id})


async def one_pending(paths) -> dict:
    async def there() -> bool:
        return len(await pending(paths)) == 1

    await until(there)
    return (await pending(paths))[0]


async def none_pending(paths) -> None:
    async def gone() -> bool:
        return await pending(paths) == []

    await until(gone)


async def live(paths, native: str = SESSION) -> bool:
    found = await row(paths, native)
    return bool(found and found["live"])


async def is_live(paths, native: str = SESSION) -> None:
    async def check() -> bool:
        return await live(paths, native)

    await until(check)


async def not_live(paths, native: str = SESSION) -> None:
    async def check() -> bool:
        found = await row(paths, native)
        return bool(found) and not found["live"]

    await until(check)


@contextlib.contextmanager
def intercepted_signals(monkeypatch, pid: int):
    signalled: list[tuple[int, int]] = []
    real_kill, real_killpg = os.kill, os.killpg

    def kill(target: int, sig: int) -> None:
        if target == pid and sig != 0:
            signalled.append((target, sig))
            return
        real_kill(target, sig)

    def killpg(target: int, sig: int) -> None:
        if target == pid and sig != 0:
            signalled.append((target, sig))
            return
        real_killpg(target, sig)

    with monkeypatch.context() as patched:
        patched.setattr(os, "kill", kill)
        patched.setattr(os, "killpg", killpg)
        yield signalled


class Wire:
    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, agent: str
    ) -> None:
        self._writer = writer
        self._agent = agent
        self._next = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._reading = asyncio.create_task(self._read(reader))

    @classmethod
    async def open(cls, paths, agent: str = "opencode") -> Wire:
        reader, writer = await asyncio.open_unix_connection(
            str(paths.socket), limit=jsonrpc.STREAM_LIMIT
        )
        return cls(reader, writer, agent)

    async def _read(self, reader: asyncio.StreamReader) -> None:
        while (message := await jsonrpc.read_message(reader)) is not None:
            waiting = self._waiting.pop(message.get("id"), None)
            if waiting is not None and not waiting.done():
                waiting.set_result(message)

    def _write(self, event: str, payload: dict[str, Any]) -> int:
        self._next += 1
        params = {"agent": self._agent, "event": event, "payload": payload}
        self._writer.write(jsonrpc.request(self._next, "hook.permission", params))
        return self._next

    def send(self, event: str, payload: dict[str, Any]) -> asyncio.Future:
        waiting = asyncio.get_running_loop().create_future()
        self._waiting[self._write(event, payload)] = waiting
        return waiting

    def hold(self, payload: dict[str, Any]) -> None:
        self._write("session.execution.started", payload)

    async def half_close(self) -> None:
        """End the writes and wait until the daemon closes its end."""
        self._writer.write_eof()
        await asyncio.wait({self._reading})
        self._writer.close()

    async def close(self) -> None:
        self._writer.close()
        self._reading.cancel()
        await asyncio.wait({self._reading})


class Plugin:
    def __init__(self, paths, pid: int, store: str) -> None:
        self.paths = paths
        self.pid = pid
        self.store = store
        self.wires: list[Wire] = []
        self.turn: Wire | None = None

    def who(self, session: str = SESSION, server: str = "private") -> dict[str, Any]:
        return {
            "sessionId": session,
            "sessionFile": member_path(self.store, session),
            "cwd": CWD,
            "pid": self.pid,
            "server": server,
        }

    async def wire(self) -> Wire:
        opened = await Wire.open(self.paths)
        self.wires.append(opened)
        return opened

    async def start_turn(self, session: str = SESSION, **hello: Any) -> Wire:
        self.turn = await self.wire()
        self.turn.hold({**self.who(session), **hello})
        return self.turn

    def say(self, event: str, session: str = SESSION, **extra: Any) -> asyncio.Future:
        assert self.turn is not None, "start_turn first"
        return self.turn.send(event, {**self.who(session), **extra})

    async def ask(
        self,
        command: str = "echo hvask1",
        session: str = SESSION,
        request: str = REQUEST,
        server: str = "private",
        **extra: Any,
    ) -> asyncio.Future:
        payload = {
            **self.who(session, server),
            "toolCallId": TOOL,
            "action": "shell",
            "resources": [command],
            "save": ["echo *"],
            "callKey": request,
            **extra,
        }
        return (await self.wire()).send("permission.asked", payload)

    async def tell(
        self, event: str, session: str = SESSION, server: str = "private", **extra: Any
    ) -> asyncio.Future:
        """One event on a connection of its own, as the plugin in a driven server sends an end."""
        return (await self.wire()).send(event, {**self.who(session, server), **extra})

    async def question(self, session: str = SESSION) -> asyncio.Future:
        payload = {**self.who(session), "callKey": FORM, "questions": [{"question": "Pick one"}]}
        return (await self.wire()).send("form.created", payload)

    async def cancel_question(self, session: str = SESSION) -> asyncio.Future:
        return (await self.wire()).send("form.cancelled", {**self.who(session), "callKey": FORM})

    async def __aenter__(self) -> Plugin:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        for wire in self.wires:
            await wire.close()
        self.wires.clear()
