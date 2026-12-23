"""An `opencode acp` process that hage drives: one process per session (#1013).

OpenCode's gate is its config, fixed when the process starts: `OPENCODE_CONFIG_CONTENT` carries a
policy that makes every tool ask, so a live change of it is refused, as omp's. OpenCode refuses a
second `session/prompt` while one runs, so hage steers into the running turn when it can and holds
any other prompt behind it, in order.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hage.agent_api import (
    AcpClient,
    Capabilities,
    OperationUnavailable,
    PermissionGate,
    SpawnedProcess,
    TextContentBlock,
    UpdateSink,
    acp_error_text,
)

log = logging.getLogger(__name__)

PLAN = "plan"
# hage mode -> (OpenCode agent, the gate is on). `plan` is an agent; the gate stays.
MODES: dict[str, tuple[str, bool]] = {
    "auto": ("build", False),
    "default": ("build", True),
    PLAN: ("plan", True),
}
# The permissive default, as cursor, omp and the rest (`auto` sets no policy).
DEFAULT_MODE = "auto"
# Allow and Deny only: OpenCode's "always" writes a `permission` row to the store.
GATE_KINDS = {"allow_once": "Allow", "reject_once": "Deny"}
# `experimental.tool.auto` deny makes every tool ask over user rules and saved rows. The
# `question` tool then asks only through its form: the statement after the deny wins (measured).
POLICY_ACTION = "experimental.tool.auto"
GATE_POLICIES = (
    {"action": POLICY_ACTION, "resource": "*", "effect": "deny"},
    {"action": POLICY_ACTION, "resource": "question:*", "effect": "allow"},
)
# `_session/steering`; the SDK's `ext_method` adds the leading underscore.
STEER_METHOD = "session/steering"
# How long a stop waits for the prompt reply of a cancelled turn: OpenCode replies in 12 to 26 ms.
STOP_WAIT = 10.0
SPAWN_WAIT = 30.0
STDERR_LINES = 20
STDERR_CHUNK = 4096
STDERR_SETTLE = 1.0
STDERR_SHOWN = 600


def resolve_mode(mode: str | None, default: str = DEFAULT_MODE) -> tuple[str, bool]:
    name = mode or default
    try:
        return MODES[name]
    except KeyError:
        raise OperationUnavailable(
            f"opencode has no mode {name!r}; it offers: {', '.join(MODES)}"
        ) from None


@dataclass(frozen=True)
class Launch:
    """What a process starts with: its folder, its mode (and so its gate), the model and effort
    (`model`, `effort`), hage's session id and the file of the standing text."""

    cwd: str
    mode: str
    gate_on: bool
    config: Mapping[str, str]
    hage_session_id: str | None = None
    standing_file: Path | None = None


def launch(
    cwd: str,
    mode: str | None,
    config: Mapping[str, str] | None,
    hage_session_id: str | None = None,
    standing_file: Path | None = None,
) -> Launch:
    name = mode or DEFAULT_MODE
    _, gate_on = resolve_mode(name)
    kept = {k: v for k, v in (config or {}).items() if k in ("model", "effort")}
    return Launch(cwd, name, gate_on, kept, hage_session_id, standing_file)


def content_config(gate_on: bool, standing_file: Path | None) -> dict[str, Any]:
    """The `OPENCODE_CONFIG_CONTENT` JSON: the gate's policies, and the standing text's file."""
    config: dict[str, Any] = {}
    if gate_on:
        config["policies"] = [dict(p) for p in GATE_POLICIES]
    if standing_file is not None:
        config["instructions"] = [str(standing_file)]
    return config


def offers_steering(initialized: Any) -> bool:
    """`initialize` offers `_session/steering` in its top-level `_meta`."""
    meta = getattr(initialized, "field_meta", None) or {}
    steering = meta.get("steering") if isinstance(meta, dict) else None
    return isinstance(steering, dict) and steering.get("supported") is True


def effort_option_id(options: Any) -> str | None:
    """The id of the thought-level option (hage's effort), from a `configOptions` list."""
    for option in options or ():
        data = option if isinstance(option, dict) else _dumped(option)
        if data.get("category") == "thought_level" and data.get("type", "select") == "select":
            return str(data.get("id"))
    return None


def current_value(options: Any, config_id: str) -> str | None:
    for option in options or ():
        data = option if isinstance(option, dict) else _dumped(option)
        if data.get("id") == config_id and data.get("currentValue") is not None:
            return str(data["currentValue"])
    return None


def _dumped(option: Any) -> dict[str, Any]:
    return option.model_dump(by_alias=True, exclude_none=True, mode="json")


def prompt_error(exc: Exception) -> Exception:
    """A failed provider call is a JSON-RPC error on the prompt with `data.errorName`
    (`provider.free-limit`): the usage-limit reply, with its name."""
    data = getattr(exc, "data", None)
    name = data.get("errorName") if isinstance(data, dict) else None
    if isinstance(name, str) and name:
        return OperationUnavailable(f"{acp_error_text(exc)} ({name})")
    return exc


class OpencodeClient(AcpClient):
    """The ACP client of an OpenCode process. The gate offers Allow and Deny only."""

    def __init__(self, on_update: UpdateSink, on_permission: PermissionGate | None = None) -> None:
        super().__init__(on_update, on_permission)
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._stderr_ended = asyncio.Event()

    async def watch_stderr(self, proc: Any) -> None:
        """Reads the process's stderr, so that a full pipe never stops it, and keeps the last lines
        for the error of a refused start."""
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
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stderr_ended.wait(), STDERR_SETTLE)
        said = " | ".join(self._stderr)
        return said if len(said) <= STDERR_SHOWN else said[:STDERR_SHOWN] + "..."

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> Any:
        kept = [
            option.model_copy(update={"name": GATE_KINDS[option.kind]})
            for option in options
            if option.kind in GATE_KINDS
        ]
        return await super().request_permission(session_id, tool_call, kept, **kwargs)


@dataclass
class Link:
    """A spawned `opencode acp` process: its ACP connection, the process, and the stack that
    stops both."""

    conn: Any
    proc: Any
    stack: AsyncExitStack


@dataclass
class _Waiting:
    text: str
    done: asyncio.Future[str]


class OpencodeSession(SpawnedProcess):
    def __init__(
        self,
        link: Link,
        agent_session_id: str,
        caps: Capabilities,
        launch: Launch,
        report: Callable[[Any, bool], None],
        can_steer: bool = False,
    ) -> None:
        self._conn = link.conn
        self._proc = link.proc
        self._stack = link.stack
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._gate_on = launch.gate_on
        self._report = report
        self.can_steer = can_steer
        self.mode: str | None = launch.mode
        self.config: dict[str, str] = dict(launch.config)
        self._effort_id: str | None = None
        self._queue: deque[_Waiting] = deque()
        self._current: _Waiting | None = None
        self._running: asyncio.Task[None] | None = None
        self._dead: str | None = None

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    @property
    def in_turn(self) -> bool:
        return self._current is not None

    def learn(self, reply: Any, new: bool = False) -> None:
        """Keeps what a reply says: hage's effort option's id, and the catalog it reports. `new`
        for the reply of a `session/new`, whose model is the agent's own default."""
        options = getattr(reply, "config_options", None)
        if options:
            self._effort_id = effort_option_id(options)
        self._report(reply, new)

    async def prompt(self, text: str) -> str:
        """Prompts run one at a time, in order: OpenCode refuses a second prompt while one runs,
        so hage holds the later one behind the turn."""
        self._caps.require("prompt")
        if self._dead:
            raise OperationUnavailable(self._dead)
        waiting = _Waiting(text, asyncio.get_running_loop().create_future())
        self._queue.append(waiting)
        self._start_next()
        return await waiting.done

    def _start_next(self) -> None:
        if self._current is not None or not self._queue or self._dead:
            return
        self._current = self._queue.popleft()
        self._running = asyncio.ensure_future(self._run(self._current))

    async def _run(self, waiting: _Waiting) -> None:
        try:
            reply = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=waiting.text)],
            )
        except Exception as exc:
            waiting.done.set_exception(prompt_error(exc))
        else:
            waiting.done.set_result(str(reply.stop_reason))
        finally:
            if not waiting.done.done():
                waiting.done.cancel()
            self._current = None
            self._start_next()

    async def steer(self, text: str) -> bool:
        """Into the running turn; False when no turn runs. A second `session/prompt` during a
        turn is refused, so a steer is the only way into it."""
        self._caps.require("prompt")
        if self._current is None:
            return False
        reply = await self._conn.ext_method(
            STEER_METHOD,
            {
                "sessionId": self._agent_session_id,
                "prompt": [{"type": "text", "text": text}],
                "_meta": {"steering": {"idleBehavior": "promptRequired"}},
            },
        )
        return (reply or {}).get("outcome") == "injected"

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
                f"opencode's gate is fixed when the process starts, so this session cannot"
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
        """Ends a running turn before the process goes: stdin EOF or a kill during a turn leaves
        the store row busy, and a service on that store takes it up later. The wait is bounded,
        and `session/close` is not used: a close of a session with no message deletes it."""
        self._dead = "the session was stopped"
        self._drop_queue()
        running = self._running
        if self._current is not None and running is not None:
            try:
                await self._conn.cancel(session_id=self._agent_session_id)
                await asyncio.wait({running}, timeout=STOP_WAIT)
            except Exception as exc:
                log.warning("opencode: the running turn was not cancelled before the stop: %s", exc)
        await self._stack.aclose()
