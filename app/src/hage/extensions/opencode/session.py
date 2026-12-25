"""An `opencode acp` process that hage drives: one process per session.

The gate is a policy in `OPENCODE_CONFIG_CONTENT`, fixed when the process starts. OpenCode refuses
a second `session/prompt` while one runs, so hage steers into the running turn when it can and
queues any other prompt behind it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import string
import time
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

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

ID_TIME_BITS = 48
BASE62 = string.digits + string.ascii_letters
_counter = 0


def new_session_id(now_ms: int | None = None) -> str:
    """OpenCode's own form, `ses_` + 12 hex + 14 base62. The hex is the inverted
    `ms * 0x1000 + counter`, so a later id sorts first, as OpenCode lists sessions."""
    global _counter
    _counter = (_counter + 1) % 0x1000
    ms = int(time.time() * 1000) if now_ms is None else now_ms
    stamp = ~(ms * 0x1000 + _counter) & (1 << ID_TIME_BITS) - 1
    return f"ses_{stamp:012x}" + "".join(secrets.choice(BASE62) for _ in range(14))


PLAN = "plan"
MODES: dict[str, tuple[str, bool]] = {
    "auto": ("build", False),
    "default": ("build", True),
    PLAN: ("plan", True),
}
DEFAULT_MODE = "auto"
# OpenCode's "always" writes a `permission` row to the store.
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
# The prompt of a cancelled turn got its reply in 13 to 26 ms, and in 12 to 23 ms with an ask open
# (docs/research/opencode-acp.md §3, §4).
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
    config: dict[str, Any] = {}
    if gate_on:
        config["policies"] = [dict(p) for p in GATE_POLICIES]
    if standing_file is not None:
        config["instructions"] = [str(standing_file)]
    return config


def offers_steering(initialized: Any) -> bool:
    """OpenCode offers `_session/steering` in the top-level `_meta` of `initialize`."""
    meta = getattr(initialized, "field_meta", None) or {}
    steering = meta.get("steering") if isinstance(meta, dict) else None
    return isinstance(steering, dict) and steering.get("supported") is True


def effort_option_id(options: Any) -> str | None:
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
    """OpenCode fails a provider call as a prompt error with `data.errorName`."""
    data = getattr(exc, "data", None)
    name = data.get("errorName") if isinstance(data, dict) else None
    if isinstance(name, str) and name:
        return OperationUnavailable(f"{acp_error_text(exc)} ({name})")
    return exc


class OpencodeClient(AcpClient):
    def __init__(self, on_update: UpdateSink, on_permission: PermissionGate | None = None) -> None:
        super().__init__(on_update, on_permission)
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._stderr_ended = asyncio.Event()

    async def watch_stderr(self, proc: Any) -> None:
        """Drains stderr so that a full pipe never blocks the process."""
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
        """`new` marks the reply of a `session/new`, whose model is the agent's own default."""
        options = getattr(reply, "config_options", None)
        if options:
            self._effort_id = effort_option_id(options)
        self._report(reply, new)

    async def prompt(self, text: str) -> str:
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
                self._running = asyncio.ensure_future(self._run(waiting))
                return

    async def _run(self, waiting: _Waiting) -> None:
        # A caller that was cancelled left its future done: nobody is left to tell.
        try:
            reply = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=waiting.text)],
            )
        except Exception as exc:
            if not waiting.done.done():
                waiting.done.set_exception(prompt_error(exc))
        else:
            if not waiting.done.done():
                waiting.done.set_result(str(reply.stop_reason))
        finally:
            if not waiting.done.done():
                waiting.done.cancel()
            self._current = None
            self._start_next()

    async def steer(self, text: str) -> Literal["injected", "refused", "idle"]:
        self._caps.require("prompt")
        if self._current is None:
            return "idle"
        try:
            reply = await self._conn.ext_method(
                STEER_METHOD,
                {
                    "sessionId": self._agent_session_id,
                    "prompt": [{"type": "text", "text": text}],
                    "_meta": {"steering": {"idleBehavior": "promptRequired"}},
                },
            )
        except Exception as exc:
            log.warning("opencode: the steer was refused, the prompt waits its turn: %s", exc)
            return "refused"
        outcome = (reply or {}).get("outcome")
        if outcome == "injected":
            return "injected"
        return "idle" if outcome in ("idle", "promptRequired") else "refused"

    async def cancel(self) -> list[str]:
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
            # Nothing is sent: hage drops the key, and the next resume does not state it.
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
        """Cancels a running turn first: stdin EOF or a kill during a turn leaves the store row
        busy, and a service on that store takes it up later. No `session/close`: it deletes a
        session with no message."""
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
                        "opencode: the running turn was not cancelled before the stop: %s", exc
                    )
        finally:
            await self._stack.aclose()
