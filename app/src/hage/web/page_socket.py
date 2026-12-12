"""The page socket (#839): one WebSocket per hage web page for its rpc calls, the extension events
and its journal follows. A browser keeps six HTTP connections per host for every tab and the Toad
frame together; held polls and streams no longer take them.

From the page: `{token}` first, then `{id, method, params}` (a call), `{subscribe: "events"}`,
`{follow, sessionId, since?, lastTurn?}` and `{unfollow}`. To the page: `{ready: true}` once the
token is good, `{id, result}` or `{id, status, body}` (the status and body POST /api/rpc gives),
the `/api/events` lines as they are, and `{follow, line}` for each journal line.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

# The browser's own limit for HTTP: more would only move the queue into the daemon.
CALLS_AT_ONCE = 6
# A socket that names no token in this time is closed.
TOKEN_WAIT = 10.0
# A policy violation: another origin, or a missing or wrong token.
REFUSED = 1008


class Call(BaseModel):
    method: str
    params: dict[str, Any] | None = None


class Follow(BaseModel):
    sessionId: str
    since: int = 0
    lastTurn: bool = False


class PageLink:
    def __init__(
        self,
        socket: WebSocket,
        *,
        token: str,
        forward: Callable[[str, dict[str, Any] | None], Awaitable[Any]],
        events: Callable[[], AsyncGenerator[dict[str, Any]]],
        journal: Callable[[dict[str, Any]], AsyncGenerator[dict[str, Any]]],
        stopping: asyncio.Event,
    ) -> None:
        self.socket = socket
        self.token = token
        self.forward = forward
        self.events = events
        self.journal = journal
        self.stopping = stopping
        self.slots = asyncio.Semaphore(CALLS_AT_ONCE)
        self.sending = asyncio.Lock()
        self.tasks: set[asyncio.Task[None]] = set()
        self.follows: dict[int | str, asyncio.Task[None]] = {}
        self.subscribed: asyncio.Task[None] | None = None

    async def run(self) -> None:
        """Serve the socket until the page closes it or hage web stops. Its calls and streams
        end with it."""
        first = await self.receive(TOKEN_WAIT)
        given = first.get("token") if isinstance(first, dict) else None
        if not isinstance(given, str) or not secrets.compare_digest(
            given.encode(), self.token.encode()
        ):
            await self.close(REFUSED)
            return
        await self.send({"ready": True})
        try:
            while (message := await self.receive()) is not None:
                if isinstance(message, dict):
                    self.take(message)
        finally:
            for task in list(self.tasks):
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.close(1001 if self.stopping.is_set() else 1000)

    async def receive(self, timeout: float | None = None) -> Any:
        """The next message, parsed; None when the page left, hage web stops, or `timeout` ran
        out. A message that is not JSON is {}."""
        get = asyncio.ensure_future(self.socket.receive())
        stop = asyncio.ensure_future(self.stopping.wait())
        try:
            await asyncio.wait({get, stop}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            if not get.done():
                get.cancel()
        if not get.done() or get.cancelled() or self.stopping.is_set():
            return None
        try:
            message = get.result()
        except RuntimeError, WebSocketDisconnect:
            return None
        if message["type"] == "websocket.disconnect":
            return None
        try:
            return json.loads(message.get("text") or "")
        except ValueError:
            return {}

    def take(self, message: dict[str, Any]) -> None:
        if "id" in message:
            self.spawn(self.call(message))
        elif message.get("subscribe") == "events":
            if self.subscribed:
                self.subscribed.cancel()
            self.subscribed = self.spawn(self.pump_events())
        elif _key(message.get("follow")):
            fid = message["follow"]
            if fid in self.follows:
                self.follows.pop(fid).cancel()
            self.follows[fid] = self.spawn(self.pump_follow(fid, message))
        elif _key(message.get("unfollow")) and message["unfollow"] in self.follows:
            self.follows.pop(message["unfollow"]).cancel()

    def spawn(self, work: Awaitable[None]) -> asyncio.Task[None]:
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def call(self, message: dict[str, Any]) -> None:
        cid = message["id"]
        try:
            asked = Call.model_validate(message)
        except ValidationError as exc:
            await self.send({"id": cid, "status": 422, "body": {"detail": _errors(exc)}})
            return
        async with self.slots:
            try:
                answer = await self.forward(asked.method, asked.params)
            except Exception:
                # POST /api/rpc answers such a fault with a bare 500, whose body is no JSON.
                log.exception("the page call %s failed", asked.method)
                await self.send({"id": cid, "status": 500, "body": {}})
                return
        if isinstance(answer, Response):
            await self.send(
                {"id": cid, "status": answer.status_code, "body": json.loads(answer.body)}
            )
        else:
            await self.send({"id": cid, **answer})

    async def pump_events(self) -> None:
        async with contextlib.aclosing(self.events()) as lines:
            async for line in lines:
                await self.send(line)

    async def pump_follow(self, fid: int | str, message: dict[str, Any]) -> None:
        try:
            try:
                asked = Follow.model_validate(message)
            except ValidationError as exc:
                await self.send(
                    {"follow": fid, "line": {"error": "bad-follow", "message": str(_errors(exc))}}
                )
                return
            async with contextlib.aclosing(self.journal(asked.model_dump())) as lines:
                async for line in lines:
                    await self.send({"follow": fid, "line": line})
        finally:
            if self.follows.get(fid) is asyncio.current_task():
                del self.follows[fid]

    async def send(self, message: dict[str, Any]) -> None:
        async with self.sending:
            with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
                await self.socket.send_text(json.dumps(message))

    async def close(self, code: int) -> None:
        with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
            await self.socket.close(code=code)


def _key(value: Any) -> bool:
    return isinstance(value, (int, str)) and not isinstance(value, bool)


def _errors(exc: ValidationError) -> list[dict[str, Any]]:
    return json.loads(exc.json(include_url=False))
