"""A `cursor-agent acp` process that hage drives: one process per session (#789).

Cursor's own flags are fixed when the process starts. `--force` (before `acp`) turns the
ACP gate off, so the gate is set on argv and a live change of it is refused, as omp's.
A gated process starts with `--trust`: without it, `session/new` fails in a folder that
Cursor has not trusted. `--trust` writes a lasting trust marker in Cursor's data folder
(`$CURSOR_DATA_DIR`, else `~/.cursor`); `--force` trusts the folder for its process only. `--model` is set on argv too; a live model or effort change is ACP's
`set_config_option`, which writes the config folder of this process (hage's own,
`adapter.config_dir`), never the user's `~/.cursor`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

from hage.agent_api import (
    AcpClient,
    Capabilities,
    OperationUnavailable,
    PermissionGate,
    SpawnedProcess,
    TextContentBlock,
    UpdateSink,
)

log = logging.getLogger(__name__)

PLAN = "plan"
# hage mode -> (ACP session mode, the gate is on). `plan` is a session mode; the gate stays.
MODES: dict[str, tuple[str, bool]] = {
    "default": ("agent", True),
    PLAN: ("plan", True),
    "auto": ("agent", False),
    "bypassPermissions": ("agent", False),
}
# The permissive default, as claude, codex, omp and pi (`auto`, which is `--force` here).
DEFAULT_MODE = "auto"
# Options the ACP gate offers: Cursor's `allow-always` writes its allowlist, so hage drops it.
GATE_KINDS = {"allow_once": "Allow", "reject_once": "Deny"}
# The plan approval as a Question (concern 20): its one question, and the two answers.
PLAN_QUESTION = "Approve this plan?"
PLAN_APPROVE, PLAN_REJECT = "Approve", "Reject"
PLAN_REJECTED = "The human did not approve this plan in hage."
PLAN_DECLINED = "The human declined to answer about this plan in hage."
CANCELLED = {"outcome": {"outcome": "cancelled"}}
ENDED = ("completed", "failed")
STOPPED = "stopped"
# Cursor's refusals, sent as the reply text with `end_turn` (measured 2026-12-06): the plan
# refusal is the whole reply; the usage limit is its sentence, then a date.
PLAN_REFUSAL = "Upgrade your plan to continue"
USAGE_LIMIT = "Your team has reached its usage limit"
# The usage limit's whole reply: its sentence, then at most a "return on <date>" tail.
USAGE_LIMIT_REPLY = re.compile(
    rf"{re.escape(USAGE_LIMIT)}(?:[^\n]{{0,80}}?return on [^\n]{{1,20}})?\.?"
)
# Longer than this, a reply that starts with the usage limit is not a refusal: it streams.
USAGE_LIMIT_MAX = 160
# The SDK answers a method without a `_` prefix it does not route (-32601), so the plan request
# is taken out of the stream before the SDK reads it (`CursorClient.intercept`).
CREATE_PLAN = "cursor/create_plan"
STOP_WAIT = 10.0
STDERR_LINES = 20
STDERR_CHUNK = 4096
STDERR_SETTLE = 2.0
STDERR_SHOWN = 600


def resolve_mode(mode: str | None, default: str = DEFAULT_MODE) -> tuple[str, bool]:
    name = mode or default
    try:
        return MODES[name]
    except KeyError:
        raise OperationUnavailable(
            f"cursor-agent has no mode {name!r}; it offers: {', '.join(MODES)}"
        ) from None


@dataclass(frozen=True)
class Launch:
    """What a process starts with: its folder, its mode (and so its gate), the model and effort
    (`model`, `effort`), and hage's session id."""

    cwd: str
    mode: str
    gate_on: bool
    config: Mapping[str, str]
    hage_session_id: str | None = None


def launch(
    cwd: str,
    mode: str | None,
    config: Mapping[str, str] | None,
    hage_session_id: str | None = None,
) -> Launch:
    name = mode or DEFAULT_MODE
    _, gate_on = resolve_mode(name)
    kept = {k: v for k, v in (config or {}).items() if k in ("model", "effort")}
    return Launch(cwd, name, gate_on, kept, hage_session_id)


@dataclass
class Link:
    """A spawned `cursor-agent acp` process: its ACP connection, the process, and the stack that
    stops both."""

    conn: Any
    proc: Any
    stack: AsyncExitStack


def argv(command: str, gate_on: bool, model: str | None) -> tuple[str, ...]:
    """The root flags go before `acp`, which is where cursor-agent reads them."""
    return (
        command,
        "--trust" if gate_on else "--force",
        *(("--model", model) if model else ()),
        "acp",
    )


def effort_option_id(options: Any) -> str | None:
    """The id of the thought-level option (hage's effort), from a `configOptions` list."""
    for option in options or ():
        data = _dumped(option)
        if data.get("category") == "thought_level" and data.get("type", "select") == "select":
            return str(data.get("id"))
    return None


def _dumped(option: Any) -> dict[str, Any]:
    if isinstance(option, dict):
        return option
    return option.model_dump(by_alias=True, exclude_none=True, mode="json")


def plan_tool_call(params: dict[str, Any]) -> dict[str, Any]:
    """The plan as an ask; the page shows its markdown verbatim."""
    name = str(params.get("name") or "plan")
    return {
        "toolCallId": params.get("toolCallId"),
        "title": f"Plan: {name}",
        "kind": "other",
        "rawInput": {"plan": str(params.get("plan") or ""), "overview": params.get("overview")},
    }


def plan_options(params: dict[str, Any]) -> list[dict[str, Any]]:
    header = str(params.get("name") or "plan")
    return [
        {
            "optionId": "answer",
            "name": "Answer",
            "kind": "answer",
            "questions": [
                {
                    "question": PLAN_QUESTION,
                    "header": header,
                    "choices": [PLAN_APPROVE, PLAN_REJECT],
                    "multiSelect": False,
                }
            ],
        },
        {"optionId": "decline", "name": "Decline to answer", "kind": "reject_once"},
    ]


def plan_reply(choice: Any) -> dict[str, Any]:
    """Approve is accepted; a reject or a decline is rejected (the model reads the reason); no
    decision is cancelled. A bare option id, with no answer, is never an approval."""
    if choice is None:
        return CANCELLED
    if choice == "decline":
        return {"outcome": {"outcome": "rejected", "reason": PLAN_DECLINED}}
    said = (getattr(choice, "answers", None) or {}).get(PLAN_QUESTION)
    if said == PLAN_APPROVE:
        return {"outcome": {"outcome": "accepted"}}
    return {"outcome": {"outcome": "rejected", "reason": PLAN_REJECTED}}


class CursorClient(AcpClient):
    """The ACP client of a Cursor process. The gate offers Allow and Deny only. A plan is a
    Question ask (`create_plan`), taken from the stream by `intercept`."""

    def __init__(self, on_update: UpdateSink, on_permission: PermissionGate | None = None) -> None:
        super().__init__(on_update, on_permission)
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._stderr_ended = asyncio.Event()

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> Any:
        kept = [
            option.model_copy(update={"name": GATE_KINDS[option.kind]})
            for option in options
            if option.kind in GATE_KINDS
        ]
        return await super().request_permission(session_id, tool_call, kept, **kwargs)

    def intercept(self, message: dict[str, Any]) -> Awaitable[dict[str, Any]] | None:
        if message.get("method") != CREATE_PLAN:
            return None
        return self.create_plan(message.get("params") or {})

    async def create_plan(self, params: dict[str, Any]) -> dict[str, Any]:
        if self._on_permission is None:
            log.warning("a plan was asked with no gate wired: cancelled")
            return CANCELLED
        try:
            choice = await self._on_permission(plan_tool_call(params), plan_options(params))
        except asyncio.CancelledError:
            return CANCELLED
        return plan_reply(choice)

    async def watch_stderr(self, proc: Any) -> None:
        """The agent's stderr, kept for the error of a refused spawn or session."""
        try:
            if proc.stderr is None:
                return
            while chunk := await proc.stderr.read(STDERR_CHUNK):
                for line in chunk.decode(errors="replace").splitlines():
                    if line.strip():
                        self._stderr.append(line.strip())
        finally:
            self._stderr_ended.set()

    async def stderr_said(self) -> str:
        """The stderr lines so far: once it has ended, or after `STDERR_SETTLE` if it has not."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stderr_ended.wait(), STDERR_SETTLE)
        said = " | ".join(self._stderr)
        return said if len(said) <= STDERR_SHOWN else said[:STDERR_SHOWN] + "..."


def refusal_of(said: str) -> str | None:
    text = said.strip()
    return text if text == PLAN_REFUSAL or USAGE_LIMIT_REPLY.fullmatch(text) else None


def may_be_refusal(said: str) -> bool:
    """Whether reply text could still turn out to be a refusal: a prefix of one, or a short
    reply that starts with the usage limit."""
    text = said.strip()
    if PLAN_REFUSAL.startswith(text) or USAGE_LIMIT.startswith(text):
        return True
    return text.startswith(USAGE_LIMIT) and len(text) <= USAGE_LIMIT_MAX and "\n" not in text


def _reply_text(frame: dict[str, Any]) -> str | None:
    update = frame.get("update") or {}
    content = update.get("content") or {}
    if update.get("sessionUpdate") != "agent_message_chunk" or content.get("type") != "text":
        return None
    return str(content.get("text") or "")


def _carries_content(update: dict[str, Any]) -> bool:
    """Whether an update is more than a status (a tool call, a plan, a reply, a thought)."""
    return any(key in update for key in ("content", "toolCallId", "entries"))


class Frames:
    """A session's frames, with a load's replayed history dropped unless asked for: the
    replay of a resume is history the record already holds. It also keeps the live tool calls
    not yet ended, so a cancelled turn can end them (`stop_open`). Reply text that could still
    be a refusal is held until the turn ends (`end_turn`)."""

    def __init__(self, on_update: UpdateSink, keep_replay: bool) -> None:
        self._on_update = on_update
        self.keep_replay = keep_replay
        self._open: dict[str, str | None] = {}
        self._held: list[dict[str, Any]] = []

    def sink(self, frame: dict[str, Any]) -> None:
        if frame.get("replay") and not self.keep_replay:
            return
        if not frame.get("replay"):
            self._track(frame)
            if self._holds(frame):
                return
        self.flush()
        self._on_update(frame)

    def _holds(self, frame: dict[str, Any]) -> bool:
        """Holds reply text that could be a refusal, and a status frame that comes while such
        text is held, so the frames keep their order when the text is shown."""
        text = _reply_text(frame)
        if text is None:
            holds = bool(self._held) and not _carries_content(frame.get("update") or {})
        else:
            holds = may_be_refusal(self._held_text() + text)
        if holds:
            self._held.append(frame)
        return holds

    def _held_text(self) -> str:
        return "".join(_reply_text(f) or "" for f in self._held)

    def flush(self) -> None:
        held, self._held = self._held, []
        for frame in held:
            self._on_update(frame)

    def end_turn(self, stop_reason: str) -> str | None:
        """The refusal text when the turn's held reply is one; it is then not shown, and the
        status frames held with it are. Else the held frames are shown."""
        if stop_reason == "end_turn":
            if (refusal := refusal_of(self._held_text())) is not None:
                self._held = [f for f in self._held if _reply_text(f) is None]
                self.flush()
                return refusal
        self.flush()
        return None

    def _track(self, frame: dict[str, Any]) -> None:
        update = frame.get("update") or {}
        call_id = update.get("toolCallId")
        if not call_id:
            return
        if update.get("status") in ENDED:
            self._open.pop(call_id, None)
        elif update.get("sessionUpdate") == "tool_call":
            self._open[call_id] = frame.get("sessionId")

    def stop_open(self) -> None:
        """Ends each live call still open as `stopped`: Cursor sends no final frame for a call
        its cancelled turn left."""
        for call_id, session_id in self._open.items():
            self._on_update(
                {
                    "sessionId": session_id,
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "status": STOPPED,
                    },
                }
            )
        self._open.clear()


@dataclass
class _Waiting:
    text: str
    done: asyncio.Future[str]


class CursorSession(SpawnedProcess):
    def __init__(
        self,
        link: Link,
        agent_session_id: str,
        caps: Capabilities,
        launch: Launch,
        report: Callable[[Any], None],
        standing: str | None = None,
        frames: Frames | None = None,
    ) -> None:
        self._conn = link.conn
        self._proc = link.proc
        self._stack = link.stack
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._gate_on = launch.gate_on
        self._report = report
        self.mode: str | None = launch.mode
        self.config: dict[str, str] = dict(launch.config)
        self._effort_id: str | None = None
        self._queue: deque[_Waiting] = deque()
        self._current: _Waiting | None = None
        self._running: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._dead: str | None = None
        self._standing = standing
        self._frames = frames

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    @property
    def pid(self) -> int | None:
        return getattr(self._proc, "pid", None)

    @property
    def in_turn(self) -> bool:
        return self._current is not None

    def learn(self, reply: Any) -> None:
        """Keeps what a reply says: hage's effort option's id, and the catalog it reports."""
        options = getattr(reply, "config_options", None)
        self._effort_id = effort_option_id(options) or self._effort_id
        self._report(reply)

    async def prompt(self, text: str) -> str:
        """Prompts run one at a time, in order: Cursor cancels a running turn on a second
        prompt, so hage holds the later one behind the turn (#789)."""
        self._caps.require("prompt")
        if self._dead:
            raise OperationUnavailable(self._dead)
        waiting = _Waiting(text, asyncio.get_running_loop().create_future())
        self._queue.append(waiting)
        self._start_next()
        return await waiting.done

    def _start_next(self) -> None:
        if self._current is not None or self._dead:
            return
        while self._queue:
            waiting = self._queue.popleft()
            if not waiting.done.done():
                self._current = waiting
                task = asyncio.ensure_future(self._run(waiting))
                self._running = task
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                return

    def _with_standing(self, text: str) -> str:
        """The standing text goes with the first prompt that runs."""
        if self._standing is None:
            return text
        standing, self._standing = self._standing, None
        return f"{standing}\n\n{text}"

    async def _run(self, waiting: _Waiting) -> None:
        # A caller that was cancelled left its future done: nobody is left to tell.
        try:
            reply = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=self._with_standing(waiting.text))],
            )
        except Exception as exc:
            if self._frames is not None:
                self._frames.flush()
            if not waiting.done.done():
                waiting.done.set_exception(exc)
        else:
            stop_reason = str(reply.stop_reason)
            refusal = self._frames.end_turn(stop_reason) if self._frames is not None else None
            if stop_reason == "cancelled" and self._frames is not None:
                self._frames.stop_open()
            if not waiting.done.done():
                if refusal is None:
                    waiting.done.set_result(stop_reason)
                else:
                    waiting.done.set_exception(OperationUnavailable(refusal))
        finally:
            if not waiting.done.done():
                waiting.done.cancel()
            self._current = None
            self._start_next()

    async def cancel(self) -> list[str]:
        """Stops the running turn. The prompts queued behind it never ran: they end
        `cancelled`, and their texts come back (as codex's `notSent`)."""
        self._caps.require("cancel")
        not_sent = self._drop_queue()
        if self._current is not None:
            await self._conn.cancel(session_id=self._agent_session_id)
        return not_sent

    def _drop_queue(self) -> list[str]:
        not_sent = []
        while self._queue:
            waiting = self._queue.popleft()
            if not waiting.done.done():
                not_sent.append(waiting.text)
                waiting.done.set_result("cancelled")
        return not_sent

    async def set_mode(self, mode: str) -> None:
        self._caps.require("set_mode")
        acp_mode, gate_on = resolve_mode(mode)
        if gate_on != self._gate_on:
            how = (
                "start the session in plan mode"
                if mode == PLAN
                else "resume it in that mode instead"
            )
            raise OperationUnavailable(
                f"cursor-agent's gate is fixed when the process starts, so this session cannot"
                f" move to mode {mode!r}; {how}"
            )
        try:
            await self._conn.set_session_mode(session_id=self._agent_session_id, mode_id=acp_mode)
        except Exception as exc:
            raise OperationUnavailable(f"agent refused session mode {acp_mode!r}: {exc}") from exc
        self.mode = mode

    async def set_config_option(self, key: str, value: str | None) -> None:
        self._caps.require("set_config")
        if value is None:
            # ACP has no unset: the agent keeps its value until a resume, which leaves it out.
            self.config.pop(key, None)
            return
        config_id = "model" if key == "model" else self._effort_id
        if config_id is None:
            raise OperationUnavailable("this model has no effort to set")
        try:
            reply = await self._conn.set_config_option(
                config_id=config_id, session_id=self._agent_session_id, value=value
            )
        except Exception as exc:
            raise OperationUnavailable(f"agent refused config {key}={value!r}: {exc}") from exc
        self.config[key] = value
        self.learn(reply)

    async def stop(self) -> None:
        self._dead = "the session was stopped"
        self._drop_queue()
        running = self._running
        try:
            if self._current is not None and running is not None:
                try:
                    await self._conn.cancel(session_id=self._agent_session_id)
                    await asyncio.wait({running}, timeout=STOP_WAIT)
                except Exception as exc:
                    log.warning(
                        "cursor: the running turn was not cancelled before the stop: %s", exc
                    )
        finally:
            await self._stack.aclose()
