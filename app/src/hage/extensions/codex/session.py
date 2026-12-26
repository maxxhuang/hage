"""An app-created codex session: one `codex app-server` process (stdio JSON-RPC) per
session (#379, #383; `docs/research/codex-app-server.md`, codex 0.164.0).

What the app-server does that shapes this class:

- A `turn/start` during a turn joins it as a steer, so hage keeps its own FIFO queue and
  steers (`turn/steer`) only when asked to.
- `turn/interrupt` on an idle thread gets no reply until the next turn ends, so it is sent
  only while a turn runs, and its reply is never awaited.
- An approval request answered after codex resolved it is dropped with no error, so hage
  sends no answer to a request that `serverRequest/resolved` closed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hage.agent_api import (
    Capabilities,
    OperationUnavailable,
    PermissionGate,
    ReportedModel,
    SpawnedProcess,
    SteerResult,
    UpdateSink,
    reported_update,
)

from .transcripts import codex_live_updates, newest_turn_model, settings_model

# hage's `clientInfo.name`: codex writes it as the rollout's `originator`.
# `model` is stated on the thread and on each turn, `effort` on each turn.
CONFIG_KEYS = ("model", "effort")
CLIENT_NAME = "hage"
EXIT_WAIT = 5.0
LINE_LIMIT = 64 * 1024 * 1024
# How long a cancel or a steer waits for codex to name the turn it started.
TURN_ID_WAIT = 10.0

COMMAND_APPROVAL = "item/commandExecution/requestApproval"
APPROVALS = (COMMAND_APPROVAL, "item/fileChange/requestApproval")
QUESTION = "item/tool/requestUserInput"
# hage's answer kind -> codex's decision. `cancel` also interrupts the turn (measured).
DECISIONS = {"allow_once": "accept", "reject_once": "decline", "cancel": "cancel"}
APPROVAL_OPTIONS = [
    {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
    {"optionId": "decline", "name": "No, and go on", "kind": "reject_once"},
    {"optionId": "cancel", "name": "No, and stop the turn", "kind": "cancel"},
]

log = logging.getLogger(__name__)


@dataclass
class _Turn:
    text: str
    done: asyncio.Future[str]
    id: str | None = None
    named: asyncio.Event = field(default_factory=asyncio.Event)


class CodexSession(SpawnedProcess):
    # `turn/steer` joins the running turn (measured, #376).
    can_steer = True

    def __init__(
        self,
        argv: list[str],
        cwd: str,
        on_update: UpdateSink,
        caps: Capabilities,
        mode: str,
        config: dict[str, str],
        gate: PermissionGate | None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._argv = argv
        self._cwd = cwd
        self._env = {**os.environ, **env} if env else None
        self._on_update = on_update
        self._caps = caps
        self._gate = gate
        self.mode = mode
        self.config = dict(config)
        self._id = ""
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._calls: dict[int, asyncio.Future[Any]] = {}
        self._next_call = 0
        self._queue: deque[_Turn] = deque()
        self._running: _Turn | None = None
        # Turn ends that came before `turn/start` replied with the turn's id.
        self._ended: dict[str, dict[str, Any]] = {}
        # Open approval requests and questions, by request id: the item they ask about.
        self._open: dict[Any, str] = {}
        # A file change's diff comes on its `item/started`, not on its request (measured).
        self._changes: dict[str, list[dict[str, Any]]] = {}
        # What codex applied (`thread/settings/updated`), until hage changes its config.
        self._applied: ReportedModel | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stderr: deque[str] = deque(maxlen=20)
        self._ending = False
        self._dead: str | None = None
        # The thread's rollout, for its `turn_context`: the reply's path, else this lookup.
        self.rollout: str | None = None
        self.rollout_of: Callable[[str], str | None] | None = None

    @classmethod
    async def open(
        cls,
        argv: list[str],
        cwd: str,
        on_update: UpdateSink,
        caps: Capabilities,
        mode: str,
        config: dict[str, str],
        gate: PermissionGate | None,
        method: str,
        params: dict[str, Any],
        env: dict[str, str] | None = None,
    ) -> CodexSession:
        """Start the process and the thread: `thread/start`, `thread/resume` or `thread/fork`."""
        session = cls(argv, cwd, on_update, caps, mode, config, gate, env)
        await session._spawn()
        try:
            reply = await session._request(method, params)
            session._id = str(reply["thread"]["id"])
        except BaseException:
            await session._end()
            raise
        session.rollout = reply["thread"].get("path") or None
        session._report_thread(reply)
        session._spawn_task(session._list_skills())
        return session

    @property
    def agent_session_id(self) -> str:
        return self._id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    @property
    def in_turn(self) -> bool:
        return self._running is not None

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        if self._dead:
            raise OperationUnavailable(self._dead)
        turn = _Turn(text, asyncio.get_running_loop().create_future())
        self._queue.append(turn)
        self._next_turn()
        return await turn.done

    async def set_config_option(self, key: str, value: str | None) -> None:
        """From the next `turn/start` on (#595); a turn that runs keeps its own. None: codex's
        own default."""
        self._caps.require("set_config")
        if key not in CONFIG_KEYS:
            raise OperationUnavailable(
                f"codex takes no config {key}; it takes: {', '.join(CONFIG_KEYS)}"
            )
        if value is None:
            self.config.pop(key, None)
        else:
            self.config[key] = value
        self._applied = None

    async def steer(self, text: str) -> SteerResult:
        """Into the running turn, once codex names it. Raises when the session stops or dies
        before the id comes."""
        self._caps.require("prompt")
        turn = self._running
        if turn is None:
            return "idle"
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(turn.named.wait(), TURN_ID_WAIT)
        if turn.id is None:
            if self._ending or self._dead:
                raise OperationUnavailable(self._dead or "the session was stopped")
            return "refused"
        try:
            await self._request(
                "turn/steer",
                {"threadId": self._id, "expectedTurnId": turn.id, "input": _input(text)},
            )
        except OperationUnavailable as exc:
            # codex's "no active turn to steer" (-32600) means the turn ended; other refusals keep it.
            if self._ending or self._dead or "no active turn" not in str(exc):
                return "refused"
            return "idle"
        return "injected"

    async def cancel(self) -> list[str]:
        """Interrupts the running turn. The prompts queued behind it never ran: they end
        `not_sent`, and their text comes back. A command the turn started runs on (#376)."""
        self._caps.require("cancel")
        turn = self._running
        if turn is None or self._dead:
            return []
        not_sent = self._drop_queue()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(turn.named.wait(), TURN_ID_WAIT)
        if turn.id is not None and not turn.done.done():
            self._interrupt(turn.id)
            with contextlib.suppress(TimeoutError, Exception):
                await asyncio.wait_for(asyncio.shield(turn.done), EXIT_WAIT)
        return not_sent

    async def stop(self) -> None:
        if self._dead:
            return
        self._ending = True
        if self._running is not None and self._running.id is not None:
            self._interrupt(self._running.id)
        await self._end()
        self._dead = "the session was stopped"

    # -- the process --------------------------------------------------------------------

    async def _spawn(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._argv,
                cwd=self._cwd,
                env=self._env,
                limit=LINE_LIMIT,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise OperationUnavailable(f"could not start {self._argv[0]}: {exc}") from exc
        self._reader = asyncio.create_task(self._read(self._proc))
        await self._request(
            "initialize",
            {
                "clientInfo": {"name": CLIENT_NAME, "title": "hage", "version": "1"},
                # `request_user_input` is experimental.
                "capabilities": {"experimentalApi": True},
            },
        )
        self._send({"method": "initialized"})

    async def _end(self) -> None:
        """stdin EOF ends the app-server (exit 0, measured); a kill if it does not."""
        self._ending = True
        proc, reader = self._proc, self._reader
        for task in list(self._tasks):
            task.cancel()
        if self._running is not None:
            self._running.named.set()
        if proc is None or reader is None:
            return
        if proc.stdin is not None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
        try:
            await asyncio.wait_for(asyncio.shield(reader), EXIT_WAIT)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await reader
        self._settle_all("cancelled")

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None and proc.stderr is not None
        errors = asyncio.create_task(self._drain_stderr(proc.stderr))
        async for raw in proc.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if "method" in message and "id" in message:
                self._spawn_task(self._serve(message))
            elif "method" in message:
                self._notified(message["method"], message.get("params") or {})
            else:
                self._answered(message)
        code = await proc.wait()
        await errors
        reason = self._stderr[-1] if self._stderr else f"codex app-server exited with code {code}"
        for call in self._calls.values():
            if not call.done():
                call.set_exception(OperationUnavailable(reason))
                call.exception()
        self._calls.clear()
        if not self._ending:
            self._die(reason)

    async def _drain_stderr(self, stream: asyncio.StreamReader) -> None:
        async for raw in stream:
            if line := raw.decode(errors="replace").strip():
                self._stderr.append(line)

    def _die(self, reason: str) -> None:
        """An exit hage did not ask for. The daemon reads `session_exit` and lets the next
        prompt resume the thread."""
        self._dead = reason
        if self._running is not None:
            self._running.named.set()
        for turn in [*filter(None, [self._running]), *self._queue]:
            if not turn.done.done():
                turn.done.set_exception(OperationUnavailable(reason))
                turn.done.exception()
        self._running = None
        self._queue.clear()
        self._update({"sessionUpdate": "session_exit", "kind": "fatal", "reason": reason})

    def _spawn_task(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.warning("codex session %s: %r", self._id, exc)

    # -- JSON-RPC ---------------------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            raise OperationUnavailable(self._dead or "the codex app-server is gone")
        proc.stdin.write((json.dumps(message) + "\n").encode())

    def _request(self, method: str, params: dict[str, Any]) -> asyncio.Future[Any]:
        self._next_call += 1
        call = asyncio.get_running_loop().create_future()
        self._calls[self._next_call] = call
        try:
            self._send({"id": self._next_call, "method": method, "params": params})
        except OperationUnavailable:
            self._calls.pop(self._next_call)
            raise
        return call

    def _answered(self, message: dict[str, Any]) -> None:
        call = self._calls.pop(message.get("id"), None)
        if call is None or call.done():
            return
        error = message.get("error")
        if error is not None:
            reason = error.get("message") if isinstance(error, dict) else str(error)
            call.set_exception(OperationUnavailable(str(reason or "codex refused the request")))
        else:
            call.set_result(message.get("result") or {})

    def _interrupt(self, turn_id: str) -> None:
        """Never awaited: codex replies only when the turn ends."""
        with contextlib.suppress(OperationUnavailable):
            call = self._request("turn/interrupt", {"threadId": self._id, "turnId": turn_id})
            call.add_done_callback(lambda c: c.cancelled() or c.exception())

    # -- turns ------------------------------------------------------------------------

    def _next_turn(self) -> None:
        if self._running is not None or not self._queue or self._dead:
            return
        self._running = self._queue.popleft()
        self._spawn_task(self._start(self._running))

    async def _start(self, turn: _Turn) -> None:
        params: dict[str, Any] = {"threadId": self._id, "input": _input(turn.text)}
        params |= {k: v for k in CONFIG_KEYS if (v := self.config.get(k))}
        try:
            reply = await self._request("turn/start", params)
        except OperationUnavailable as exc:
            self._finish(turn, error=exc)
            return
        turn.id = str((reply.get("turn") or {}).get("id") or "")
        turn.named.set()
        if (ended := self._ended.pop(turn.id, None)) is not None:
            self._turn_completed(ended)

    def _turn_completed(self, params: dict[str, Any]) -> None:
        body = params.get("turn") or {}
        turn = self._running
        if turn is None or turn.id is None:
            if body.get("id"):
                self._ended[str(body["id"])] = params
            return
        if body.get("id") != turn.id:
            return
        status = body.get("status")
        if status == "failed":
            error = body.get("error") or {}
            info = error.get("codexErrorInfo")
            if isinstance(info, dict) and len(info) == 1:
                # An HTTP failure names itself as the one key: `{"httpConnectionFailed": {…}}`.
                info = next(iter(info))
            failure = OperationUnavailable(
                str(error.get("message") or "codex reported an error"),
                info if isinstance(info, str) else None,
            )
            self._finish(turn, error=failure)
        else:
            self._finish(turn, "cancelled" if status == "interrupted" else "end_turn")

    def _report_thread(self, reply: dict[str, Any]) -> None:
        """The thread's model at once. Its effort only when hage states none: a stated one
        goes on the next `turn/start`, so the thread's is not what the session runs."""
        model = reply.get("model")
        if isinstance(model, str) and model:
            effort = None if self.config.get("effort") else reply.get("reasoningEffort")
            self._update(reported_update(ReportedModel(model, effort or None)))

    async def _report_turn(self) -> None:
        if self._applied is not None:
            self._update(reported_update(self._applied))
            return
        path = self.rollout or (self.rollout_of(self._id) if self.rollout_of else None)
        if not path:
            return
        found = await asyncio.to_thread(newest_turn_model, path)
        if found is not None:
            self._update(reported_update(found))

    def _finish(
        self, turn: _Turn, stop: str = "end_turn", error: OperationUnavailable | None = None
    ) -> None:
        if turn.id is not None:
            self._spawn_task(self._report_turn())
        turn.named.set()
        if not turn.done.done():
            if error is not None:
                turn.done.set_exception(error)
            else:
                turn.done.set_result(stop)
        if self._running is turn:
            self._running = None
        self._next_turn()

    def _drop_queue(self) -> list[str]:
        not_sent = []
        while self._queue:
            turn = self._queue.popleft()
            if not turn.done.done():
                turn.done.set_result("not_sent")
                not_sent.append(turn.text)
        return not_sent

    def _settle_all(self, stop: str) -> None:
        self._drop_queue()
        turn, self._running = self._running, None
        if turn is not None and not turn.done.done():
            turn.done.set_result(stop)

    # -- what codex sends -------------------------------------------------------------

    def _update(self, update: dict[str, Any]) -> None:
        self._on_update({"sessionId": self._id, "update": update})

    def _notified(self, method: str, params: dict[str, Any]) -> None:
        if method == "turn/completed":
            self._turn_completed(params)
        elif method == "thread/settings/updated":
            if applied := settings_model(params):
                self._applied = applied
                self._update(reported_update(applied))
        elif method == "serverRequest/resolved":
            item_id = self._open.pop(params.get("requestId"), None)
            if item_id is not None:
                # codex closed it without hage's answer: a later one would be dropped.
                self._update({"sessionUpdate": "permission_withdrawn", "toolCallId": item_id})
        else:
            item = params.get("item") or {}
            if method == "item/started" and item.get("type") == "fileChange":
                self._changes[str(item.get("id"))] = list(item.get("changes") or [])
            for update in codex_live_updates(method, params):
                self._update(update)

    async def _serve(self, message: dict[str, Any]) -> None:
        request_id, method = message["id"], message["method"]
        params = message.get("params") or {}
        if method in APPROVALS or method == QUESTION:
            item_id = str(params.get("itemId") or "")
            self._open[request_id] = item_id
            if method == QUESTION:
                tool_call, options = _question(params), _question_options(params)
            else:
                tool_call, options = self._approval(method, params), APPROVAL_OPTIONS
            choice = await self._gate(tool_call, options) if self._gate else None
            if self._open.pop(request_id, None) is None:
                return
            result = (
                _answers(params, choice)
                if method == QUESTION
                else {"decision": DECISIONS.get(_kind(options, choice), "cancel")}
            )
            with contextlib.suppress(OperationUnavailable):
                self._send({"id": request_id, "result": result})
            return
        with contextlib.suppress(OperationUnavailable):
            self._send(
                {
                    "id": request_id,
                    "error": {"code": -32601, "message": f"hage does not answer {method}"},
                }
            )

    def _approval(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        item_id = params.get("itemId")
        if method == COMMAND_APPROVAL:
            command = params.get("command") or ""
            return {
                "toolCallId": item_id,
                "title": command or "a command",
                "kind": "execute",
                "rawInput": {
                    "command": command,
                    "cwd": params.get("cwd"),
                    "reason": params.get("reason"),
                },
            }
        return {
            "toolCallId": item_id,
            "title": "Edit files",
            "kind": "edit",
            "rawInput": {
                "changes": self._changes.get(str(item_id), []),
                "reason": params.get("reason"),
                "grantRoot": params.get("grantRoot"),
            },
        }

    async def _list_skills(self) -> None:
        """codex's skills as the session's slash commands; its own `/` commands are the TUI's
        and reach the model as text over the app-server (#376)."""
        try:
            reply = await self._request("skills/list", {"cwds": [self._cwd]})
        except OperationUnavailable as exc:
            log.warning("codex skills not listed: %s", exc.reason)
            return
        skills = [s for entry in reply.get("data") or [] for s in entry.get("skills") or []]
        self._update(
            {
                "sessionUpdate": "available_commands_update",
                "availableCommands": skill_commands(skills),
            }
        )


async def pages(
    argv: list[str],
    cwd: str,
    method: str,
    params: dict[str, Any],
    env: dict[str, str] | None = None,
) -> list[Any]:
    """Every page of one list method (`model/list`) on an app-server with no thread: the
    `data` of each reply, until `nextCursor` is null. The process ends here, also on a cancel."""
    server = CodexSession(argv, cwd, lambda _: None, Capabilities(), "auto", {}, None, env)
    try:
        await server._spawn()
        out: list[Any] = []
        cursor = None
        while True:
            reply = await server._request(
                method, {**params, **({"cursor": cursor} if cursor else {})}
            )
            out.extend(reply.get("data") or [])
            cursor = reply.get("nextCursor")
            if not cursor:
                return out
    finally:
        await server._end()


def _input(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text, "text_elements": []}]


def _kind(options: list[dict[str, Any]], choice: str | None) -> str | None:
    return next((o["kind"] for o in options if o["optionId"] == choice), None)


def _question(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "toolCallId": params.get("itemId"),
        "title": "codex asks",
        "kind": "other",
        "rawInput": {"questions": params.get("questions") or []},
    }


def _question_options(params: dict[str, Any]) -> list[dict[str, Any]]:
    questions = [
        {
            "question": q.get("question") or "",
            "header": q.get("header") or "",
            "choices": [o.get("label") for o in q.get("options") or [] if isinstance(o, dict)],
            "multiSelect": False,
        }
        for q in params.get("questions") or []
        if isinstance(q, dict)
    ]
    return [
        {
            "optionId": "answer",
            "name": "Answer the questions",
            "kind": "answer",
            "questions": questions,
        },
        {"optionId": "decline", "name": "No, decline to answer", "kind": "reject_once"},
    ]


def _answers(params: dict[str, Any], choice: str | None) -> dict[str, Any]:
    """codex keys answers by question id; hage by question text."""
    given = getattr(choice, "answers", None) or {}
    if choice != "answer":
        return {"answers": {}}
    return {
        "answers": {
            q["id"]: {"answers": [given[q["question"]]]}
            for q in params.get("questions") or []
            if isinstance(q, dict) and q.get("question") in given
        }
    }


def skill_commands(skills: list[dict[str, Any]]) -> list[dict[str, str]]:
    """ACP commands with the scope after the description, as for agy."""
    commands = []
    for skill in skills:
        name = skill.get("name")
        if isinstance(name, str) and name and skill.get("enabled", True):
            scope = "plugin" if skill.get("pluginId") else str(skill.get("scope") or "user")
            description = str(skill.get("description") or "")
            commands.append(
                {
                    "name": name,
                    "description": (f"{description} ({scope})" if description else f"({scope})"),
                }
            )
    return commands
