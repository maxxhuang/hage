"""`hage acp-proxy [session]`: any ACP client as a view of a session hage drives (#179, #180).

A stdio ACP agent that never starts an agent process. It attaches to a session through the
daemon's socket, replays what hage saw of it, follows it live and drives it as the web does: hage
stays the one writer. Every view gets each ask; the first answer wins.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from . import jsonrpc, toad
from .client import TURN_FAILED, Client, DaemonUnreachable, RemoteError
from .open_trace import Marks
from .paths import Paths
from .turns import STARTS, turn_id

log = logging.getLogger(__name__)

# The base kinds every client checked accepts. Toad 0.6.20 answers -32602 to `session_info_update`
# and to hage's own kinds; Qt Creator drops the whole notification.
ACP_KINDS = frozenset(
    {
        "user_message_chunk",
        "agent_message_chunk",
        "agent_thought_chunk",
        "tool_call",
        "tool_call_update",
        "plan",
        "available_commands_update",
        "current_mode_update",
        "usage_update",
    }
)
STOP_REASONS = frozenset({"end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled"})
# Only what hage forwards: `session.prompt` takes text.
PROMPT_CAPABILITIES = {"image": False, "audio": False, "embeddedContent": False}
RECONNECT = 1.0
SUBAGENT_POLL = 2.0
# Updates a view replays at most, about: Toad needs ~20 ms each, and prunes to ~1,500 lines.
REPLAY_LIMIT = 250
LIVE = {"hage": {"live": True}}
# On each replayed update: hage's Toad patch holds its repaints across them (#561).
REPLAYED = {"hage": {"replay": True}}
# A latest-first replay (#746): the last updates come first, then the older ones fill in above.
# Updates from `LATEST_TAIL` on are the tail; the rest carry `fill`, and `fillEnd` ends them.
LATEST_TAIL = 40
FILL_END = {"hage": {"fillEnd": True}}
# The prompts a person typed: what Toad's Up and Down recall.
TYPED = frozenset({"human", "steering", "skill"})
# Turn starts whose prompt no person typed: a note on the turn's card.
UNTYPED_STARTS = frozenset({"agent", "scheduled", "extension", "session"})
NO_SESSION = (
    "hage acp-proxy was started with no session: open one from session/list,"
    " or run hage acp-proxy <session>"
)
# The option kinds Toad 0.6.20 takes; any other kind gets -32602 and no dialog (#427).
PERMISSION_KINDS = frozenset({"allow_once", "allow_always", "reject_once", "reject_always"})
# The proxy's own buttons in a Question's dialog; a choice is `choice-<n>`.
OWN, DONE, DECLINE = "hage-own", "hage-done", "hage-decline"
OWN_NAME = "✎ Other: type my own answer"


def latest_first(messages: list[dict[str, Any]], tail: int = LATEST_TAIL) -> int | None:
    """Where the tail of a latest-first replay starts, or None when it cannot split.

    The cut is where Toad's message state is fresh: a user message, else a tool card's start or
    an agent message after a block that ended (#746). At least `tail` messages come after it, and
    no tool call may have messages on both sides of it.
    """
    bodies = [_update_of(message) for message in messages]
    spans: dict[str, list[int]] = {}
    for index, message in enumerate(messages):
        body = _update_of(message)
        call = body.get("toolCallId")
        if body.get("sessionUpdate") in ("tool_call", "tool_call_update") and isinstance(call, str):
            spans.setdefault(call, [index, index])[1] = index
    steps = [0] * (len(messages) + 2)
    for first, last in spans.values():
        steps[first + 1] += 1
        steps[last + 1] -= 1
    crossing, open_spans = [], 0
    for step in steps[: len(messages) + 1]:
        open_spans += step
        crossing.append(open_spans > 0)
    for cut in range(len(messages) - tail, 0, -1):
        if bodies[cut].get("sessionUpdate") == "user_message_chunk" and not crossing[cut]:
            return cut
    for cut in range(len(messages) - tail, 0, -1):
        if _starts_block(bodies, cut) and not crossing[cut]:
            return cut
    return None


def _starts_block(bodies: list[dict[str, Any]], cut: int) -> bool:
    """Whether Toad's message state is fresh before `bodies[cut]`: it starts a tool card, or it is
    an agent message after an update that ends a block."""
    kind = bodies[cut].get("sessionUpdate")
    if kind == "tool_call":
        return True
    if kind != "agent_message_chunk":
        return False
    before = bodies[cut - 1]
    return before.get("sessionUpdate") in ("user_message_chunk", "tool_call") or (
        before.get("sessionUpdate") == "tool_call_update"
        and before.get("status") in (None, "completed")
    )


def _update_of(message: dict[str, Any]) -> dict[str, Any]:
    return (message.get("params") or {}).get("update") or {}


def _hage(holder: dict[str, Any]) -> dict[str, Any]:
    """The `_meta.hage` facts of a params or update dict."""
    return (holder.get("_meta") or {}).get("hage") or {}


def _tagged(message: dict[str, Any], **flags: Any) -> dict[str, Any]:
    params = message["params"]
    meta = params.get("_meta") or {}
    return {**message, "params": {**params, "_meta": {**meta, "hage": {**_hage(params), **flags}}}}


class _Declined(Exception):
    """The person declined the Question."""


def _untyped_text(body: dict[str, Any]) -> str:
    """What a view shows for an untyped turn's prompt: its handoff line, then the prompt."""
    line = body.get("handoffLine")
    parts = [line] if isinstance(line, str) and line else []
    if body.get("prompt"):
        parts.append(body["prompt"])
    return "\n\n".join(parts)


def _turn_card(request_id: str, title: str, status: str, note: str | None) -> dict[str, Any]:
    card: dict[str, Any] = {
        "sessionUpdate": "tool_call",
        "toolCallId": f"hage-turn-{request_id}",
        "title": title,
        "kind": "other",
        "status": status,
    }
    if note is not None:
        card["content"] = [{"type": "content", "content": {"type": "text", "text": note}}]
    return card


class _Sink:
    """A replay's updates: held until its view starts the replay, then passed on in order, so
    the watch can go out with the attach (#810)."""

    def __init__(self) -> None:
        self.held: list[tuple[str, dict[str, Any]]] = []
        self.send: Callable[[str, dict[str, Any]], None] | None = None

    def __call__(self, method: str, params: dict[str, Any]) -> None:
        if self.send is None:
            self.held.append((method, params))
        else:
            self.send(method, params)

    def release(self, send: Callable[[str, dict[str, Any]], None]) -> None:
        self.send = send
        held, self.held = self.held, []
        for method, params in held:
            send(method, params)


def _cancel(task: asyncio.Future) -> None:
    """Cancel a request nobody will await; retrieve its error so none is logged (#810)."""
    task.cancel()
    task.add_done_callback(lambda done: done.cancelled() or done.exception())


@dataclass
class _Turn:
    """A turn another view started: its card's title, prompt note, and whether it is shown.
    `mine` is a turn this view sent: its own prompt already says a failure."""

    title: str
    note: str | None = None
    shown: bool = False
    mine: bool = False


class Proxy:
    def __init__(
        self,
        paths: Paths,
        session: str | None,
        *,
        view: str,
        write: Callable[[dict[str, Any]], None],
        full_history: bool = False,
        trace: Marks | None = None,
    ) -> None:
        self.paths = paths
        # The open trace's marks of this view's open (#742), from HAGE_TRACE_OPEN by default.
        self.trace = trace if trace is not None else Marks.from_env("proxy")
        self._mark("proxyStart")
        self.bound = session
        self.view = view
        self.full_history = full_history
        self._write = write
        self.session: str | None = None
        # The id the client uses: a client may load any id into a proxy bound to one session.
        self.client_id: str | None = None
        self.info: dict[str, Any] = {}
        self.seq = 0
        self._live = False
        self._replaying = False
        self._next_id = 0
        self._replies: dict[int, asyncio.Future[Any]] = {}
        # askId -> the id of the request this view shows it under; None between a Question's
        # dialogs.
        self._asks: dict[str, int | None] = {}
        self._closed_asks: set[str] = set()
        # Questions that wait for an own answer, oldest first: the next prompt this view sends
        # answers the first (#427).
        self._own_answers: list[tuple[str, asyncio.Future[str | None]]] = []
        self._tasks: set[asyncio.Task[Any]] = set()
        self._ended = asyncio.Event()
        self._in_message = False
        # `Agent` call id -> its subagent's description.
        self._subagent_names: dict[str, str] = {}
        self._background: set[str] = set()
        self._waiting: set[str] = set()
        # omp `task` calls whose card lists their subagents, and the calls the proxy ended.
        self._listed: set[str] = set()
        self._ended_calls: set[str] = set()
        self._polling = False
        # requestId -> card title, for each turn another view started that has not ended.
        self._turns: dict[str, _Turn] = {}
        # Call id -> its input text, for each call that came with no `content`.
        self._raw_inputs: dict[str, str] = {}
        self._typed: list[tuple[str, float]] = []
        self._compactions = 0
        self._mark_view = bool(os.environ.get("HAGE_TOAD_DRAFT"))
        # Set by hage's Toad patch: its replay can fill in above a latest-first tail (#746).
        self._latest = bool(os.environ.get("HAGE_TOAD_LATEST"))
        self._replay_batch: list[dict[str, Any]] | None = None
        self._mark_turn_id: str | None = None
        self._marks_ready = asyncio.Event()
        self._marks_dirty = asyncio.Event()

    async def run(self, reader: asyncio.StreamReader) -> None:
        """Until the client closes stdin or the session ends."""
        reading = asyncio.ensure_future(self._read(reader))
        ended = asyncio.ensure_future(self._ended.wait())
        try:
            await asyncio.wait({reading, ended}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (reading, ended, *self._tasks):
                task.cancel()
            await asyncio.gather(reading, ended, *self._tasks, return_exceptions=True)

    # -- stdio ------------------------------------------------------------------------

    async def _read(self, reader: asyncio.StreamReader) -> None:
        while True:
            message = await jsonrpc.read_message(reader)
            if message is None:
                return
            if "method" in message:
                self._spawn(self._dispatch(message))
                continue
            reply = self._replies.pop(message.get("id"), None)
            if reply is not None and not reply.done():
                reply.set_result(message)

    def _mark(self, name: str, **extra: Any) -> None:
        if self.trace is not None:
            self.trace.mark(name, **extra)

    def _send(self, message: dict[str, Any]) -> None:
        if self._replay_batch is not None and message.get("method") == "session/update":
            if "marks" not in _hage(message["params"]):
                self._replay_batch.append(message)
                return
        self._write({"jsonrpc": "2.0", **message})

    def _flush_replay(self) -> None:
        batch, self._replay_batch = self._replay_batch or [], None
        cut = latest_first(batch)
        if cut is None:
            for message in batch:
                self._write({"jsonrpc": "2.0", **message})
            return
        for message in batch[cut:]:
            if "live" in _hage(message["params"]):
                message = _tagged(message, tail=True)
            self._write({"jsonrpc": "2.0", **message})
        for message in batch[:cut]:
            self._write({"jsonrpc": "2.0", **_tagged(message, fill=True)})
        self._send_update(
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""}},
            FILL_END,
        )

    def _request(self, method: str, params: dict[str, Any]) -> tuple[int, asyncio.Future[Any]]:
        self._next_id += 1
        reply = asyncio.get_running_loop().create_future()
        self._replies[self._next_id] = reply
        self._send({"id": self._next_id, "method": method, "params": params})
        return self._next_id, reply

    async def _dispatch(self, message: dict[str, Any]) -> None:
        method, id_ = message["method"], message.get("id")
        handler = HANDLERS.get(method)
        try:
            if handler is None:
                raise jsonrpc.RpcError(jsonrpc.METHOD_NOT_FOUND, f"hage does not answer {method}")
            result = await handler(self, message.get("params") or {})
        except (jsonrpc.RpcError, RemoteError) as exc:
            error = {"code": getattr(exc, "code", jsonrpc.INTERNAL_ERROR), "message": str(exc)}
        except Exception as exc:
            log.exception("%s", method)
            error = {"code": jsonrpc.INTERNAL_ERROR, "message": str(exc)}
        else:
            if id_ is not None:
                self._send({"id": id_, "result": result})
            return
        if id_ is not None:
            self._send({"id": id_, "error": error})

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _update(self, body: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
        # Toad 0.6.20 (Textual 8.2) builds a message from its first chunk and later re-reads only
        # that chunk's last line, so a closing code fence there loses its block. An empty first
        # chunk makes Toad build the message from appends, which re-read from the block's start.
        if self._replaying and meta is None:
            meta = REPLAYED
        if self._mark_view and body.get("sessionUpdate") == "agent_message_chunk":
            meta = {
                **(meta or {}),
                "hage": {**((meta or {}).get("hage") or {}), "turnId": self._mark_turn_id},
            }
        message = body.get("sessionUpdate") == "agent_message_chunk"
        if message and not self._in_message:
            empty = {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": ""},
            }
            empty_meta = REPLAYED if self._replaying else None
            if self._mark_view:
                empty_meta = {
                    "hage": {**((empty_meta or {}).get("hage") or {}), "turnId": self._mark_turn_id}
                }
            self._send_update(empty, empty_meta)
        self._in_message = message
        if body.get("sessionUpdate") in ("tool_call", "tool_call_update"):
            body = _raw_objects(body)
        self._send_update(body, meta)

    def _send_update(self, body: dict[str, Any], meta: dict[str, Any] | None) -> None:
        params: dict[str, Any] = {"sessionId": self.client_id, "update": body}
        if meta:
            params["_meta"] = meta
        self._send({"method": "session/update", "params": params})

    def _note(self, text: str, meta: dict[str, Any] | None = None) -> None:
        self._update(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"\n_[hage] {text}_\n"},
            },
            meta,
        )

    async def _call(self, method: str, params: dict[str, Any]) -> Any:
        client = await Client.connect(self.paths)
        try:
            return await client.call(method, params)
        finally:
            await client.close()

    # -- the client's requests --------------------------------------------------------

    async def initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "protocolVersion": 1,
            "agentCapabilities": {
                "loadSession": True,
                "promptCapabilities": PROMPT_CAPABILITIES,
                "sessionCapabilities": {"list": {}, "resume": {}},
            },
            "agentInfo": {"name": "hage", "title": "hage"},
            "authMethods": [],
        }

    async def session_new(self, params: dict[str, Any]) -> dict[str, Any]:
        """Attach, never create: the session is the one the proxy was started for."""
        if self.bound is None:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, NO_SESSION)
        await self._attach(self.bound, None)
        self._spawn(self._replay_then_follow())
        return {"sessionId": self.client_id, **self._controls()}

    async def session_load(self, params: dict[str, Any]) -> dict[str, Any]:
        sid = self.bound or params.get("sessionId")
        sink = _Sink()
        watch = asyncio.ensure_future(self._watch(sid, sink))
        try:
            await self._attach(sid, params.get("sessionId"))
        except BaseException:
            _cancel(watch)
            raise
        await self._replay(watch, sink)
        self._spawn(self._follow())
        return self._controls()

    async def session_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        """Like load, without the history."""
        await self._attach(self.bound or params.get("sessionId"), params.get("sessionId"))
        self.seq = (
            await self._call(
                "session.watch", {"sessionId": self.session, "replay": False, "follow": False}
            )
        )["seq"]
        for request_id in self.info.get("openTurns") or []:
            self._turns[request_id] = _Turn("Turn running")
        self._show_turns()
        await self._open_pending_asks()
        self._spawn(self._follow())
        return self._controls()

    async def session_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """The sessions a view can attach to: those hage drives now."""
        rows = (await self._call("session.list", {"tempCwd": "show"}))["sessions"]
        return {
            "sessions": [
                {
                    "sessionId": r["sessionId"],
                    "cwd": r["cwd"],
                    "title": r.get("description") or r.get("title") or r["sessionId"],
                    "updatedAt": _iso(r.get("lastActivityAt") or r.get("createdAt")),
                }
                for r in rows
                if r.get("turn") is not None
                and (self.bound is None or r["sessionId"] == self.bound)
            ]
        }

    async def session_prompt(self, params: dict[str, Any]) -> dict[str, Any]:
        """As Send in the web: during a turn it steers, queues or interrupts (#145)."""
        text = "".join(
            b.get("text", "") for b in params.get("prompt") or [] if b.get("type") == "text"
        )
        if self._own_answers and text.strip():
            _, answer = self._own_answers.pop(0)
            answer.set_result(text.strip())
            return {"stopReason": "end_turn"}
        try:
            reply = await self._call(
                "session.prompt",
                {
                    "sessionId": self._attached(),
                    "text": text,
                    "from": "acp-proxy",
                    "view": self.view,
                    "wait": True,
                },
            )
        except RemoteError as exc:
            if exc.code == TURN_FAILED:
                self._note(f"the turn failed: {exc}")
                return {"stopReason": "end_turn"}
            self._note(f"not sent: {exc}")
            return {"stopReason": "refusal"}
        if reply.get("sent") == "held":
            self._note("held: hage is updating; it is sent after the update")
            return {"stopReason": "end_turn"}
        if reply.get("sent") != "started":
            self._note(f"sent during the running turn: {reply.get('sent')}")
            return {"stopReason": "end_turn"}
        stop = reply.get("stopReason")
        return {"stopReason": stop if stop in STOP_REASONS else "end_turn"}

    async def session_cancel(self, params: dict[str, Any]) -> None:
        try:
            await self._call("session.cancel", {"sessionId": self._attached()})
        except RemoteError as exc:
            self._note(f"not interrupted: {exc}")

    async def session_set_mode(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._set_mode(params.get("modeId"))
        return {}

    async def session_set_config_option(self, params: dict[str, Any]) -> dict[str, Any]:
        key, value = params.get("configId"), params.get("value")
        if key == "mode":
            await self._set_mode(value)
        else:
            reply = await self._call(
                "session.setConfig", {"sessionId": self._attached(), "config": {key: value}}
            )
            self.info["config"] = reply["config"]
        return {"configOptions": self._config_options()}

    async def _set_mode(self, mode: Any) -> None:
        reply = await self._call("session.setMode", {"sessionId": self._attached(), "mode": mode})
        self.info["mode"] = reply["mode"]

    # -- attach, replay, follow -------------------------------------------------------

    async def _attach(self, session: str | None, client_id: str | None) -> None:
        if not session:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, NO_SESSION)
        if self.session is not None:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_REQUEST, f"this view is attached to {self.session} already"
            )
        self.info = await self._call("session.attach", {"sessionId": session})
        self._mark("proxyAttach")
        self.session = self.info["sessionId"]
        self.client_id = client_id or self.session
        if self._mark_view:
            self._spawn(self._follow_marks())
            self._spawn(self._send_marks())
            await self._marks_ready.wait()
        self._mark("marksReady")

    async def _follow_marks(self) -> None:
        while True:
            try:
                client = await Client.connect(self.paths)
                try:

                    def event(_method: str, params: dict[str, Any]) -> None:
                        name, data = params.get("event"), params.get("data") or {}
                        if name == "extensions.ready":
                            self._marks_ready.set()
                            self._marks_dirty.set()
                        elif (
                            name == "assistant.marksChanged"
                            and data.get("sessionId") == self.session
                        ):
                            self._marks_dirty.set()

                    await client.call("extensions.events", {}, on_notification=event)
                finally:
                    await client.close()
            except OSError, DaemonUnreachable, RemoteError:
                await asyncio.sleep(RECONNECT)

    async def _send_marks(self) -> None:
        while True:
            await self._marks_dirty.wait()
            self._marks_dirty.clear()
            try:
                snapshot = await self._call("ext.assistant.marks", {"sessionId": self.session})
            except OSError, DaemonUnreachable, RemoteError:
                continue
            self._send_update(
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""}},
                {"hage": {"marks": snapshot["marks"]}},
            )

    def _attached(self) -> str:
        if self.session is None:
            raise jsonrpc.RpcError(jsonrpc.INVALID_REQUEST, "no session: send session/new first")
        return self.session

    def _controls(self) -> dict[str, Any]:
        modes = self.info.get("modes") or []
        if not modes:
            return {}
        return {
            "modes": {
                "currentModeId": self.info.get("mode"),
                "availableModes": [{"id": m, "name": m} for m in modes],
            },
            "configOptions": self._config_options(),
        }

    def _config_options(self) -> list[dict[str, Any]]:
        modes = self.info.get("modes") or []
        if not modes:
            return []
        return [
            {
                "id": "mode",
                "name": "Mode",
                "category": "mode",
                "type": "select",
                "currentValue": self.info.get("mode"),
                "options": [{"value": m, "name": m} for m in modes],
            }
        ]

    async def _watch(self, session: str, sink: _Sink) -> tuple[dict[str, Any], float]:
        """The replay's `session.watch`, on its own connection: its updates go to `sink`. Returns
        the reply and the time the request went out."""
        client = await Client.connect(self.paths)
        try:
            requested = time.time()
            self._mark("replayRequest")
            reply = await client.call(
                "session.watch",
                {
                    "sessionId": session,
                    "follow": False,
                    "fromCompaction": not self.full_history,
                    "fold": True,
                    "limit": 0 if self.full_history else REPLAY_LIMIT,
                    **({"turnIdentity": True} if self._mark_view else {}),
                    **({"timing": True} if self.trace is not None else {}),
                },
                on_notification=sink,
            )
        finally:
            await client.close()
        return reply, requested

    async def _replay_then_follow(self) -> None:
        await self._replay()
        await self._follow()

    async def _replay(self, watch: asyncio.Future | None = None, sink: _Sink | None = None) -> None:
        """All that hage saw: the transcript before the journal, then the journal (#179 item 5).
        `watch` is the replay already asked for, with the attach (#810); else it is asked now."""
        # The replay limit can cut a long turn's start (#473).
        for request_id in self.info.get("openTurns") or []:
            self._turns[request_id] = _Turn("Turn running")
        self._replaying = True
        replayed = 0
        if self._latest:
            self._replay_batch = []

        proxy_s = 0.0

        def on_replayed(method: str, params: dict[str, Any]) -> None:
            nonlocal replayed, proxy_s
            replayed += 1
            started = time.perf_counter()
            self._on_daemon(method, params)
            proxy_s += time.perf_counter() - started

        if sink is None:
            sink = _Sink()
        sink.release(on_replayed)
        try:
            if watch is None:
                watch = asyncio.ensure_future(self._watch(self.session, sink))
            reply, requested = await watch
            self.seq = max(self.seq, reply["seq"])
            self._show_turns()
        except BaseException:
            _cancel(watch)
            if self._replay_batch is not None:
                self._flush_replay()
            raise
        finally:
            self._replaying = False
        timing = reply.get("timing") or {}
        daemon = (
            {**timing, "queued": round((timing["started"] - requested) * 1000, 2)}
            if "started" in timing
            else {}
        )
        self._mark(
            "replayReply",
            updates=replayed,
            trimmed=bool(reply.get("trimmed")),
            proxy=round(proxy_s * 1000, 2),
            daemon=daemon,
        )
        self._seed_history()
        if reply.get("trimmed"):
            said = "the latest history above (hage acp-proxy --full-history shows all)"
        elif reply.get("fromCompaction"):
            said = (
                "history from the latest compaction above (hage acp-proxy --full-history shows all)"
            )
        else:
            said = "history above"
        # The replay's cursor goes to the follow from here; hage's Toad patch tells the
        # Conversation tab it may take input (#560). Other ACP clients ignore `_meta`.
        self._note(f"{said}; live from here", LIVE)
        if self._replay_batch is not None:
            self._flush_replay()
        await self._open_pending_asks()

    def _seed_history(self) -> None:
        path = toad.history_file(self.paths, self.session or "", self.info.get("cwd") or "")
        if path is None or not self._typed:
            return
        try:
            toad.seed_history(path, self._typed)
        except OSError:
            log.exception("prompt history %s", path)

    def _typed_prompt(self, params: dict[str, Any], body: dict[str, Any]) -> None:
        if body.get("sessionUpdate") == "turn_started":
            if body.get("from") in UNTYPED_STARTS:
                return
            text, at = body.get("prompt"), params.get("at")
        elif body.get("provenance") in TYPED:
            text = (body.get("content") or {}).get("text")
            at = (body.get("_meta") or {}).get("timestamp")
        else:
            return
        if not isinstance(text, str) or not text.strip():
            return
        if not isinstance(at, (int, float)):
            at = self._typed[-1][1] if self._typed else 0.0
        self._typed.append((text, at))

    async def _open_pending_asks(self) -> None:
        self._live = True
        pending = await self._call("ask.pending", {"sessionId": self.session})
        self._mark("askPending")
        for ask in [a for a in pending.get("asks", []) if a.get("held")]:
            detail = await self._call("ask.show", {"askId": ask["askId"]})
            self._spawn(
                self._ask(ask["askId"], detail.get("toolCall") or {}, detail.get("options") or [])
            )

    async def _follow(self) -> None:
        """From the cursor this view holds, across a daemon restart, until the session ends."""
        while True:
            try:
                client = await Client.connect(self.paths)
                try:
                    reply = await client.call(
                        "session.watch",
                        {"sessionId": self.session, "since": self.seq},
                        on_notification=self._on_daemon,
                    )
                finally:
                    await client.close()
            except (OSError, DaemonUnreachable) as exc:
                log.info("watch: %s; again in %.0f s", exc, RECONNECT)
                await asyncio.sleep(RECONNECT)
                continue
            except RemoteError as exc:
                self._note(f"the session ended: {exc}")
                break
            if reply.get("ended"):
                self._note("the session ended")
                break
        self._ended.set()

    def _on_daemon(self, method: str, params: dict[str, Any]) -> None:
        if isinstance(params.get("seq"), int):
            self.seq = max(self.seq, params["seq"])
        # An exception here ends the watch, and the view then shows nothing more (#265).
        try:
            self._on_update(params)
        except Exception:
            log.exception("skipped update seq %s", params.get("seq"))

    def _on_update(self, params: dict[str, Any]) -> None:
        body = params.get("update") or {}
        kind = body.get("sessionUpdate")
        if self._mark_view and isinstance(params.get("turnIdentity"), str):
            self._mark_turn_id = params["turnIdentity"]
        if self._mark_view and kind == "turn_started":
            start = params.get("transcriptSize")
            self._mark_turn_id = turn_id(
                self.session or "", body.get("requestId") if start is None else start
            )
        elif (
            self._mark_view
            and kind == "user_message_chunk"
            and (body.get("provenance") or "human") in STARTS
        ):
            offset = (body.get("_meta") or {}).get("offset")
            if offset is not None:
                self._mark_turn_id = turn_id(self.session or "", offset)
        own = self._live and body.get("view") == self.view
        if not self._live and kind in ("turn_started", "user_message_chunk"):
            self._typed_prompt(params, body)
        if kind == "turn_started":
            if isinstance(body.get("woken"), str):
                self._note(body["woken"])
            line = body.get("handoffLine")
            if isinstance(line, str) and line and body.get("from") not in UNTYPED_STARTS:
                self._note(line)
            if not own and body.get("from") not in UNTYPED_STARTS and body.get("prompt"):
                self._update(
                    {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": body["prompt"]},
                    }
                )
            if not own:
                self._turn_started(body)
        elif kind == "turn_ended":
            self._turn_ended(body)
        elif kind == "permission_requested":
            if self._live:
                self._spawn(
                    self._ask(body["askId"], body.get("toolCall") or {}, body.get("options") or [])
                )
        elif kind == "permission_resolved":
            self._close_ask(body["askId"], answered=body.get("optionId") is not None)
        elif kind == "compaction":
            self._compacted(body)
        elif kind == "session_exit":
            self._note(f"the agent exited: {body.get('reason') or 'no reason given'}")
        elif kind in ACP_KINDS and not own:
            update = self._subagent_view(
                {k: v for k, v in body.items() if k not in ("provenance", "from", "view")}
            )
            if update is not None:
                self._update(self._raw_content(update))

    def _compacted(self, body: dict[str, Any]) -> None:
        """ACP has no kind for it: a card with the summary. claude's boundary has none."""
        summary = (body.get("content") or {}).get("text")
        if not summary:
            return
        self._compactions += 1
        self._update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": f"hage-compaction-{self._compactions}",
                "title": "Context compacted",
                "kind": "think",
                "status": "completed",
                "content": [{"type": "content", "content": {"type": "text", "text": summary}}],
            }
        )

    def _raw_content(self, body: dict[str, Any]) -> dict[str, Any]:
        """Toad 0.6.20 opens a tool card only when it has `content`. agy and codex send only
        rawInput and rawOutput: show them as text. Toad replaces `content` on each update, so
        the output comes with the input again."""
        kind, call = body.get("sessionUpdate"), body.get("toolCallId")
        if kind not in ("tool_call", "tool_call_update") or not isinstance(call, str):
            return body
        if "content" in body:
            self._raw_inputs.pop(call, None)
            return body
        if kind == "tool_call_update" and call not in self._raw_inputs:
            return body
        if "rawInput" in body:
            self._raw_inputs[call] = _input_text(
                body["rawInput"], (self.info or {}).get("commandKeys") or ()
            )
        else:
            self._raw_inputs.setdefault(call, "")
        texts = [self._raw_inputs[call], _raw_text(body.get("rawOutput"))]
        if not texts[1] and "rawInput" not in body:
            return body
        content = [
            {"type": "content", "content": {"type": "text", "text": text}} for text in texts if text
        ]
        return {**body, "content": content} if content else body

    # -- turns another view started -----------------------------------------------------

    def _turn_started(self, body: dict[str, Any]) -> None:
        """Toad shows busy only while its own `session/prompt` runs: a turn from elsewhere gets
        a card that runs until the turn ends (#228). A replayed turn with a prompt gets its card
        here too, so the card comes before the reply and turn_ended finishes it."""
        origin = body.get("from")
        where = {
            "acp-proxy": "another view",
            "agent": self.info.get("agent") or "the agent",
            "extension": f"the extension {body.get('extension')}",
            "session": body.get("senderLabel") or "another session",
        }.get(origin, origin)
        title = f"Turn running (from {where})" if where else "Turn running"
        note = _untyped_text(body) if origin in UNTYPED_STARTS else ""
        mine = origin == "acp-proxy" and body.get("view") == self.view
        self._turns[body["requestId"]] = _Turn(title, note or None, mine=mine)
        if self._live or note:
            self._show_turn(body["requestId"])

    def _show_turns(self) -> None:
        """The turns still open when the replay ends get their running card."""
        for request_id, turn in self._turns.items():
            if not turn.shown:
                self._show_turn(request_id)

    def _show_turn(self, request_id: str) -> None:
        turn = self._turns[request_id]
        turn.shown = True
        self._update(_turn_card(request_id, turn.title, "in_progress", turn.note))

    def _turn_ended(self, body: dict[str, Any]) -> None:
        request_id = body.get("requestId")
        turn = self._turns.pop(request_id, None)
        if turn is None:
            return
        if turn.shown:
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": f"hage-turn-{request_id}",
                    "status": "failed" if body.get("outcome") == "unknown" else "completed",
                }
            )
        if body.get("error") and not turn.mine:
            self._note(f"the turn failed: {body['error']}")

    # -- subagents --------------------------------------------------------------------

    def _subagent_view(self, body: dict[str, Any]) -> dict[str, Any] | None:
        """Toad shows a subagent's calls flat among the main agent's, and a background `Agent`
        call ends at its launch: name each call, and keep that call open (#217). omp sends no
        subagent calls, only a progress list on its `task` call: write it in the card (#220).
        The adapter says which call starts a subagent, which is in the background and which
        is a subagent's own, in `_meta.hage`."""
        facts = _hage(body)
        call = body.get("toolCallId")
        if call in self._ended_calls:
            # omp sends a background call's last progress after its result.
            return None
        details = body.get("rawOutput")
        details = details.get("details") if isinstance(details, dict) else None
        if isinstance(details, dict) and isinstance(details.get("progress"), list):
            self._listed.add(call)
            body = {**body, "content": _listed(details["progress"])}
            if "async" in details:
                self._background.add(call)
        if isinstance(name := facts.get("subagent"), str) and name:
            self._subagent_names[call] = name
        if facts.get("background") is True:
            self._background.add(call)
        parent = facts.get("parentCall")
        if parent and "title" in body:
            name = self._subagent_names.get(parent, "subagent")
            body = {**body, "title": f"[{name}] {body['title']}"}
        if call in self._background and body.get("status") == "completed":
            self._background.discard(call)
            self._waiting.add(call)
            body = {**body, "status": "in_progress"}
            if not self._polling:
                self._polling = True
                self._spawn(self._poll_subagents())
        return body

    async def _poll_subagents(self) -> None:
        try:
            while self._waiting:
                try:
                    found = (await self._call("session.subagents", {"sessionId": self.session}))[
                        "subagents"
                    ]
                except (OSError, DaemonUnreachable) as exc:
                    log.info("subagents: %s; again in %.0f s", exc, SUBAGENT_POLL)
                except RemoteError as exc:
                    # A daemon that cannot tell: show the calls as the agent ended them.
                    log.info("subagents: %s", exc)
                    found = [{"toolUseId": call, "state": "done"} for call in self._waiting]
                    self._end_subagents(found)
                    return
                else:
                    self._end_subagents(found)
                await asyncio.sleep(SUBAGENT_POLL)
        finally:
            self._polling = False

    def _end_subagents(self, found: list[dict[str, Any]]) -> None:
        """A call ends when every subagent it started has ended: omp starts several."""
        by_call: dict[str, list[dict[str, Any]]] = {}
        for subagent in found:
            by_call.setdefault(subagent.get("toolUseId"), []).append(subagent)
        for call, subagents in by_call.items():
            states = [subagent.get("state") for subagent in subagents]
            if call not in self._waiting or any(s in (None, "running", "pending") for s in states):
                continue
            self._waiting.discard(call)
            self._ended_calls.add(call)
            update = {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call,
                "status": "completed" if all(s == "done" for s in states) else "failed",
            }
            if call in self._listed and any(subagent.get("id") for subagent in subagents):
                update["content"] = _listed(subagents)
            self._update(update)

    # -- asks -------------------------------------------------------------------------

    async def _ask(
        self, ask_id: str, tool_call: dict[str, Any], options: list[dict[str, Any]]
    ) -> None:
        if ask_id in self._asks or ask_id in self._closed_asks:
            return
        self._asks[ask_id] = None
        try:
            question = next((o for o in options if o.get("kind") == "answer"), None)
            if question is not None:
                answer = await self._question(ask_id, tool_call, question)
            else:
                shown = [o for o in options if o.get("kind") in PERMISSION_KINDS]
                chosen = await self._dialog(ask_id, _raw_objects(tool_call), shown)
                kind = next((o.get("kind") for o in shown if o.get("optionId") == chosen), None)
                answer = None if chosen is None else {"kind": kind}
        finally:
            self._asks.pop(ask_id, None)
            self._drop_own_answer(ask_id)
        if answer is None:
            return
        # A late `ask.pending` reply must not open it again.
        self._closed_asks.add(ask_id)
        try:
            await self._call(
                "ask.answer", {"askId": ask_id, **answer, "answeredBy": f"view:{self.view}"}
            )
        except RemoteError as exc:
            self._note(f"your answer came too late: {exc}")

    async def _dialog(
        self, ask_id: str, tool_call: dict[str, Any], options: list[dict[str, Any]]
    ) -> str | None:
        """One `session/request_permission`: the optionId picked, or None when nothing counts."""
        if ask_id in self._closed_asks:
            return None
        request_id, reply = self._request(
            "session/request_permission",
            {"sessionId": self.client_id, "toolCall": tool_call, "options": options},
        )
        self._asks[ask_id] = request_id
        try:
            message = await reply
        finally:
            self._asks[ask_id] = None
        if "error" in message:
            log.warning("ask %s: the view refused the dialog: %s", ask_id, message["error"])
            self._note(f"this view cannot show this ask: {message['error'].get('message')}")
            return None
        outcome = (message.get("result") or {}).get("outcome") or {}
        if outcome.get("outcome") != "selected":
            return None
        if ask_id in self._closed_asks:
            self._note("your answer came too late: this ask was closed in another view")
            return None
        return outcome.get("optionId")

    async def _question(
        self, ask_id: str, tool_call: dict[str, Any], option: dict[str, Any]
    ) -> dict[str, Any] | None:
        """A Question as one Toad dialog per question: Toad takes only the four permission
        kinds and has no text field, so each choice is a button and an own answer is the next
        prompt this view sends (#427)."""
        questions = option.get("questions") or []
        answers: dict[str, str] = {}
        try:
            for n, question in enumerate(questions):
                answer = await self._answer_one(ask_id, tool_call, question, n, len(questions))
                if answer is None:
                    return None
                answers[question["question"]] = answer
        except _Declined:
            return {"kind": "reject_once"}
        return {"kind": "answer", "answers": answers}

    async def _answer_one(
        self, ask_id: str, tool_call: dict[str, Any], question: dict[str, Any], n: int, of: int
    ) -> str | None:
        choices = [str(c) for c in question.get("choices") or []]
        descriptions = _descriptions(tool_call, question)
        many = bool(question.get("multiSelect"))
        picks: list[str] = []
        while True:
            buttons = [
                {
                    "optionId": f"choice-{i}",
                    "name": _choice_name(c, many, c in picks),
                    "kind": "allow_once",
                }
                for i, c in enumerate(choices)
            ]
            if picks:
                buttons.append(
                    {"optionId": DONE, "name": f"Done ({len(picks)} checked)", "kind": "allow_once"}
                )
            buttons += [
                {"optionId": OWN, "name": OWN_NAME, "kind": "allow_once"},
                {"optionId": DECLINE, "name": "Decline", "kind": "reject_once"},
            ]
            card = _question_card(ask_id, question, n, of, choices, descriptions, picks)
            chosen = await self._dialog(ask_id, card, buttons)
            if chosen is None:
                return None
            if chosen == DECLINE:
                raise _Declined
            if chosen == DONE:
                return ", ".join(picks)
            if chosen == OWN:
                own = await self._typed_answer(ask_id, question)
                return None if own is None else ", ".join([*picks, own])
            choice = choices[int(chosen.removeprefix("choice-"))]
            if not many:
                return choice
            picks = [c for c in choices if (c in picks) != (c == choice)]

    async def _typed_answer(self, ask_id: str, question: dict[str, Any]) -> str | None:
        answer: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        self._own_answers.append((ask_id, answer))
        self._note(
            f'type your answer to "{question.get("question")}" in the prompt box and'
            " send it: hage takes it as the answer, not as a prompt"
        )
        return await answer

    def _drop_own_answer(self, ask_id: str) -> None:
        for wait in [w for w in self._own_answers if w[0] == ask_id]:
            self._own_answers.remove(wait)
            if not wait[1].done():
                wait[1].set_result(None)

    def _close_ask(self, ask_id: str, *, answered: bool) -> None:
        """Decided elsewhere. Toad 0.6.20 ignores `$/cancel_request`, so its dialog stays and a
        late answer gets a note (toad#312)."""
        self._closed_asks.add(ask_id)
        if ask_id not in self._asks:
            return
        request_id = self._asks[ask_id]
        if request_id is not None:
            self._send({"method": "$/cancel_request", "params": {"requestId": request_id}})
        self._drop_own_answer(ask_id)
        self._note(
            "this ask was answered in another view"
            if answered
            else "this ask was closed: the turn ended under it"
        )


HANDLERS: dict[str, Callable[[Proxy, dict[str, Any]], Any]] = {
    "initialize": Proxy.initialize,
    "session/new": Proxy.session_new,
    "session/load": Proxy.session_load,
    "session/resume": Proxy.session_resume,
    "session/list": Proxy.session_list,
    "session/prompt": Proxy.session_prompt,
    "session/cancel": Proxy.session_cancel,
    "session/set_mode": Proxy.session_set_mode,
    "session/set_config_option": Proxy.session_set_config_option,
}


def _raw_objects(call: dict[str, Any]) -> dict[str, Any]:
    """ACP lets rawInput and rawOutput be any value, such as a command's output text. Toad 0.6.20
    rejects a whole tool call or update where one is not an object, and the card then keeps its
    last state (#396)."""
    raw = {
        k: {"value": call[k]}
        for k in ("rawInput", "rawOutput")
        if k in call and not isinstance(call[k], dict)
    }
    return {**call, **raw} if raw else call


def _descriptions(tool_call: dict[str, Any], question: dict[str, Any]) -> dict[str, str]:
    """Choice label -> description. The Question keeps only labels; the agent's own input has
    the rest: `questions[].options` (an agent's question tool) or a form's schema field (elicitation)."""
    raw = tool_call.get("rawInput")
    if not isinstance(raw, dict):
        return {}
    for asked in raw.get("questions") or []:
        if isinstance(asked, dict) and asked.get("question") == question.get("question"):
            return {
                str(o.get("label")): o["description"]
                for o in asked.get("options") or []
                if isinstance(o, dict) and isinstance(o.get("description"), str)
            }
    field = ((raw.get("requestedSchema") or {}).get("properties") or {}).get(question.get("field"))
    if isinstance(field, dict):
        source = field.get("items") or {} if field.get("type") == "array" else field
        return {
            str(o.get("title") or o.get("const")): o["description"]
            for o in source.get("oneOf") or source.get("anyOf") or []
            if isinstance(o, dict) and isinstance(o.get("description"), str)
        }
    return {}


def _question_card(
    ask_id: str,
    question: dict[str, Any],
    n: int,
    of: int,
    choices: list[str],
    descriptions: dict[str, str],
    picks: list[str],
) -> dict[str, Any]:
    """What Toad's dialog shows: the question as its title, the choices in its content."""
    header = question.get("header")
    many = bool(question.get("multiSelect"))
    lines = [f"Question {n + 1} of {of}"] if of > 1 else []
    if many:
        lines.append("Check one or more: each pick checks or clears a choice; Done sends them.")
    lines.append(
        "\n".join(
            f"- {_choice_name(c, many, c in picks, markdown=True)}"
            + (f": {_escaped(descriptions[c])}" if descriptions.get(c) else "")
            for c in choices
        )
    )
    lines.append(
        f"**Not in the list?** Pick {OWN_NAME.split(':')[0]}, then type your answer in the"
        " prompt box."
    )
    return {
        "toolCallId": f"hage-question-{ask_id}-{n}",
        "kind": "other",
        "title": f"{header}: {question['question']}" if header else question["question"],
        "content": [{"type": "content", "content": {"type": "text", "text": "\n\n".join(lines)}}],
    }


def _choice_name(choice: str, many: bool, checked: bool, *, markdown: bool = False) -> str:
    label = f"**{_escaped(choice)}**" if markdown else choice
    return f"{'☑' if checked else '☐'} {label}" if many else label


def _escaped(text: str) -> str:
    return "".join("\\" + c if c in "\\`*_[]<>#|~" else c for c in text)


def _input_text(value: Any, command_keys: Any) -> str:
    """A command as its command line (the adapter's `command_keys`); a patch as diffs."""
    if isinstance(value, dict):
        command = next((value[k] for k in command_keys if isinstance(value.get(k), str)), None)
        if command is not None:
            return command
        changes = value.get("changes")
        if (
            changes
            and isinstance(changes, list)
            and all(isinstance(c, dict) and isinstance(c.get("diff"), str) for c in changes)
        ):
            return "\n\n".join(f"{c.get('path')}\n````diff\n{c['diff']}\n````" for c in changes)
    return _raw_text(value)


def _raw_text(value: Any) -> str:
    """A string as it is; a one-key object (`{"AbsolutePath": ...}`) as its value."""
    if value is None or isinstance(value, str):
        return value or ""
    if isinstance(value, dict) and len(value) == 1:
        (only,) = value.values()
        if isinstance(only, str):
            return only
    return json.dumps(value, indent=2, ensure_ascii=False) if value else ""


def _iso(when: float | None) -> str | None:
    if when is None:
        return None
    return datetime.datetime.fromtimestamp(when, datetime.UTC).isoformat()


async def serve(
    paths: Paths, session: str | None, view: str, *, full_history: bool = False
) -> None:
    """The proxy on this process's stdio. Logs go to a file: stdout is the protocol."""
    handler = logging.FileHandler(paths.home / "acp-proxy.log")
    handler.setFormatter(logging.Formatter(f"%(asctime)s [{view}] %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=jsonrpc.STREAM_LIMIT)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    out = sys.stdout.buffer

    def write(message: dict[str, Any]) -> None:
        out.write((json.dumps(message) + "\n").encode())
        out.flush()

    await Proxy(paths, session, view=view, write=write, full_history=full_history).run(reader)


def _listed(subagents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One line per subagent: an omp progress entry, or a `session.subagents` row."""
    lines = []
    for subagent in subagents:
        state = subagent.get("status") or subagent.get("state") or "running"
        step = state == "running" and (subagent.get("currentTool") or subagent.get("lastIntent"))
        parts = [subagent.get("description") or subagent.get("id") or "subagent", state]
        lines.append(" — ".join(parts + [step] if step else parts))
    return [{"type": "content", "content": {"type": "text", "text": "\n".join(lines)}}]
