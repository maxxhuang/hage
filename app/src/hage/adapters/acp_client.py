"""The client half of an ACP connection, shared by every adapter.

One client, vended per session by the adapter (the seam's decision). Nothing in
here is agent-specific: both v1 agents speak the same `session/update` and
`session/request_permission` vocabulary, and everything they *don't* share lives
in the adapter that owns the connection.
"""

from __future__ import annotations

import asyncio
import collections
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any

import acp
from acp.connection import StreamDirection, StreamEvent
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    DeclineElicitationResponse,
    ElicitationCapabilities,
    ElicitationFormCapabilities,
    Implementation,
    PermissionOption,
    RequestPermissionResponse,
    ToolCallUpdate,
)
from acp.schema import (
    DeniedOutcome as CancelledOutcome,  # serialises to {"outcome": "cancelled"}
)
from acp.transports import spawn_stdio_transport

from . import elicitation
from .base import PermissionGate, UpdateSink

WITHDRAW = "$/cancel_request"
ELICIT = "elicitation/create"
# A frame can be larger than asyncio's default line limit (replayed history, a tool's output).
READ_CHUNK = 16 * 1024 * 1024
# A request the agent sends, and the answer an intercept gives it (None: the SDK takes it).
Intercept = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | None]

log = logging.getLogger(__name__)

CLIENT_INFO = Implementation(name="hage", version="0.1.0")
# `elicitation.form` (not `url`): a form is a Question ask (#425). claude-agent-acp turns
# `AskUserQuestion` on only when the client advertises it. The SDK marks the methods
# unstable (1.0.0rc1), so `spawn` opts in.
CLIENT_CAPABILITIES = ClientCapabilities(
    elicitation=ElicitationCapabilities(form=ElicitationFormCapabilities())
)


class AcpClient:
    """Fails closed on permission: a gate with nobody behind it must never answer
    `allow`."""

    def __init__(
        self,
        on_update: UpdateSink,
        on_permission: PermissionGate | None = None,
        annotate: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._on_update = on_update
        self._on_permission = on_permission
        # Adds what only the adapter can read to an ask's tool call, by agent session id.
        self._annotate = annotate
        # Replayed history arrives on the same channel as live output and is
        # otherwise indistinguishable from it. Only the client knows which call it
        # is inside, so marking the frames is its job and nobody else's.
        self.replaying = False
        # Open `session/request_permission` and `elicitation/create` requests: JSON-RPC id
        # -> (session, tool call).
        self._asking: dict[Any, tuple[str | None, str | None]] = {}
        # Each incoming form's key, in arrival order, for the handler the SDK calls next; a
        # form with no tool call is keyed by its request id, the one fact a withdrawal names.
        self._form_keys: collections.deque[str] = collections.deque()
        self._form_count = itertools.count(1)
        # What the agent's `initialize` reply offered, for the adapter to read.
        self.can_steer = False

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._on_update(
            {
                "sessionId": session_id,
                "replay": self.replaying,
                "update": update.model_dump(by_alias=True, exclude_none=True, mode="json"),
            }
        )

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        """Carry the ask out and the answer back, deciding nothing.

        `params.toolCall` is passed whole because it is self-contained: correlating by
        `toolCallId` against earlier frames yields a blank dialog on `omp`, which sends
        its `tool_call` frame *after* the ask. There is no timeout — a pending ask is a
        stopped agent, but a timeout is itself an answer.
        """
        if self._on_permission is None:
            # ACP has two outcomes: `selected` and `cancelled`. A *denial* is selecting
            # a reject option, so it is a human decision about the tool; cancelling is
            # not. With nobody behind the gate, cancelling stops the action without
            # fabricating a decision the record would attribute to a human.
            log.warning("permission requested on %s with no gate wired: cancelled", session_id)
            return RequestPermissionResponse(outcome=CancelledOutcome())
        payload = tool_call.model_dump(by_alias=True, exclude_none=True, mode="json")
        if self._annotate is not None:
            self._annotate(session_id, payload)
        offered = [o.model_dump(by_alias=True, exclude_none=True, mode="json") for o in options]
        try:
            option_id = await self._on_permission(payload, offered)
        except asyncio.CancelledError:
            # The turn was interrupted out from under the ask. That is not a decision
            # about the tool, so it must not become one.
            return RequestPermissionResponse(outcome=CancelledOutcome())
        if option_id is None:
            return RequestPermissionResponse(outcome=CancelledOutcome())
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=option_id))

    async def create_elicitation(self, message: str, mode: Any, **kwargs: Any) -> Any:
        """A form is a Question ask through the same gate as a permission (#425). The
        endings are one mapping (`elicitation.reply`): answers → accept, a human's decline
        → decline, no decision → cancel. A url elicitation was not advertised: declined."""
        schema = getattr(mode, "requested_schema", None)
        if schema is None:
            log.warning("a url elicitation was not advertised: declined")
            return DeclineElicitationResponse()
        key = (
            self._form_keys.popleft()
            if self._form_keys
            else _form_key(None, next(self._form_count))
        )
        if self._on_permission is None:
            log.warning("a form was asked with no gate wired: cancelled")
            return elicitation.reply([], None)
        return await elicitation.ask_form(
            self._on_permission,
            message,
            key,
            schema.model_dump(by_alias=True, exclude_none=True, mode="json"),
        )

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        # Only a url elicitation completes this way, and none was advertised.
        log.debug("elicitation %s completed", elicitation_id)

    def observe(self, event: StreamEvent) -> None:
        """The SDK routes no `$/cancel_request`, and its handlers never see a request id,
        so a withdrawn ask is matched here, on the raw stream."""
        message = event.message
        method = message.get("method")
        if event.direction is StreamDirection.OUTGOING:
            if method is None:
                self._asking.pop(message.get("id"), None)
            return
        params = message.get("params") or {}
        if method == "session/request_permission" and "id" in message:
            tool_call = params.get("toolCall") or {}
            self._asking[message["id"]] = (params.get("sessionId"), tool_call.get("toolCallId"))
        elif method == ELICIT and "id" in message and params.get("mode", "form") == "form":
            key = _form_key(params.get("toolCallId"), message["id"])
            self._form_keys.append(key)
            self._asking[message["id"]] = (params.get("sessionId"), key)
        elif method == WITHDRAW:
            asked = self._asking.pop(params.get("requestId"), None)
            if asked is not None:
                session_id, tool_call_id = asked
                self._on_update(
                    {
                        "sessionId": session_id,
                        "update": {
                            "sessionUpdate": "permission_withdrawn",
                            "toolCallId": tool_call_id,
                        },
                    }
                )

    async def watch_exit(self, proc: Any) -> None:
        code = await proc.wait()
        self._on_update(
            {
                "sessionId": None,
                "update": {
                    "sessionUpdate": "session_exit",
                    "kind": "fatal",
                    "reason": f"the agent process exited (code {code})",
                },
            }
        )

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        # Extension notifications carry vendor payloads, including account identity.
        # Counted, never persisted.
        log.debug("ext notification %s", method)

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    def on_connect(self, conn: Any) -> None:
        self._conn = conn


def _form_key(tool_call_id: Any, request_id: Any) -> str:
    return (
        tool_call_id
        if isinstance(tool_call_id, str) and tool_call_id
        else (f"elicitation-{request_id}")
    )


class Wire:
    """The SDK's message-level transport over a process's stdio: newline-delimited JSON. A
    request that `intercept` answers is taken out of the stream before the SDK routes it."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        intercept: Intercept,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._intercept = intercept
        self._write_lock = asyncio.Lock()
        self._answers: set[asyncio.Task[None]] = set()

    async def send(self, message: dict[str, Any]) -> None:
        data = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        async with self._write_lock:
            self._writer.write(data)
            await self._writer.drain()

    async def receive(self) -> dict[str, Any] | None:
        while True:
            line = await self._read_line()
            if not line:
                return None
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                log.warning("the agent wrote a line that is not JSON: %r", line[:200])
                continue
            if not isinstance(message, dict):
                continue
            answer = self._intercept(message) if "id" in message else None
            if answer is not None:
                # Answered on its own task: a human may take a long time to decide.
                task = asyncio.ensure_future(self._answer(message["id"], answer))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
                continue
            return message

    async def close(self) -> None:
        for task in list(self._answers):
            task.cancel()

    async def _answer(self, request_id: Any, answer: Awaitable[dict[str, Any]]) -> None:
        try:
            result = await answer
        except asyncio.CancelledError:
            return
        try:
            await self.send({"jsonrpc": "2.0", "id": request_id, "result": result})
        except (ConnectionError, RuntimeError) as exc:
            log.debug("an intercepted answer was not sent: %s", exc)

    async def _read_line(self) -> bytes:
        chunks: list[bytes] = []
        while True:
            try:
                chunks.append(await self._reader.readuntil(b"\n"))
            except asyncio.LimitOverrunError as exc:
                chunks.append(await self._reader.readexactly(exc.consumed))
            except asyncio.IncompleteReadError as exc:
                chunks.append(exc.partial)
                return b"".join(chunks)
            else:
                return b"".join(chunks)


def acp_error_text(exc: BaseException) -> str:
    """Include JSON-RPC error `data` details that `acp.RequestError.__str__` omits."""
    base = str(exc).strip()
    data = getattr(exc, "data", None)
    detail: str | None = None
    if isinstance(data, dict):
        for key in ("details", "message", "error"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                detail = value.strip()
                break
    elif isinstance(data, str) and data.strip():
        detail = data.strip()
    if not detail:
        return base
    if not base or base == detail or base == "Internal error":
        return detail
    return f"{base}: {detail}"


async def spawn(
    stack: AsyncExitStack,
    client: AcpClient,
    command: str,
    *args: str,
    cwd: str,
    env: dict[str, str] | None = None,
    intercept: Intercept | None = None,
) -> tuple[Any, Any]:
    """Spawn an ACP agent whose exit and withdrawn asks reach `client`'s update sink.
    Closing `stack` stops the exit watcher first: a stop hage asked for is no crash.

    With `intercept`, the agent's requests pass it first (`Wire`): an answer it gives is sent
    back, and the SDK never sees that request."""
    if intercept is None:
        conn, proc = await stack.enter_async_context(
            acp.spawn_agent_process(
                client,
                command,
                *args,
                env=env,
                cwd=cwd,
                observers=[client.observe],
                use_unstable_protocol=True,
            )
        )
    else:
        reader, writer, proc = await stack.enter_async_context(
            spawn_stdio_transport(command, *args, env=env, cwd=cwd, limit=READ_CHUNK)
        )
        conn = acp.connect_to_agent(
            client,
            Wire(reader, writer, intercept),
            observers=[client.observe],
            use_unstable_protocol=True,
        )
        stack.push_async_callback(conn.close)
    watcher = asyncio.create_task(client.watch_exit(proc))
    stack.callback(watcher.cancel)
    return conn, proc
