"""An app-created agy session: one long-lived `agy -p` stream-json process (#100).

agy has no ACP and no per-turn cancel (docs/research/agy-stream-json.md). One process holds
one conversation and runs one turn per stdin line; turns queue, so `result`s come back in
the order the prompts went in. A signal ends the whole process, so cancel is a restart
with `--conversation <id>` that the daemon never sees.

agy can hold steps back on stdout: agy 1.4.3 holds every step after a running `schedule` until
its cron ends (#264), and agy 1.5.5 holds a cron's steps between turns until the next prompt
(#545). Its transcript has each step when it is done, so the session also reads it for the life
of the process, and shows each step from whichever source has it first.

The model and effort are flags, fixed for the life of the process. A change is kept and the
process restarts with the new flags before the next turn, so both keys of one change cost one
restart and agy never sees a model with the old effort.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from hage.agent_api import Capabilities, OperationUnavailable, SpawnedProcess, UpdateSink

from .transcripts import agy_stream_updates, agy_updates

# Measured: agy exits about 0.7 s after a signal.
EXIT_WAIT = 5.0
# A tool's output arrives on one line.
LINE_LIMIT = 16 * 1024 * 1024
# Measured: `agy -p /skills` takes about 3 s.
SKILLS_WAIT = 30.0
# How often the transcript is read for steps that stdout holds back.
TAIL_EVERY = 2.0
# agy's project folders, read from the cwd up to the repository root.
PROJECT_DIRS = frozenset({".agents", ".agent", "_agents", "_agent"})
CONFIG_FLAGS = {"model": "--model", "effort": "--effort"}
# agy's errors for a model or effort it refuses (docs/research/agy-models.md §2, agy 1.5.8).
REFUSED_CONFIG = re.compile(
    r'is not recognized as a known model|has no "[^"]*" effort|invalid --effort'
    r"|conflicts with --effort"
)

log = logging.getLogger(__name__)


class AgySession(SpawnedProcess):
    def __init__(
        self,
        argv: list[str],
        cwd: str,
        on_update: UpdateSink,
        caps: Capabilities,
        mode: str,
        config: dict[str, str],
        skills_argv: Sequence[str] = (),
        home: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._argv = argv
        self._home = home
        # Each process of the session, a restart's too, gets it.
        self._env = {**os.environ, **env} if env else None
        self._skills_argv = list(skills_argv)
        self._skills: asyncio.Task[None] | None = None
        self._cwd = cwd
        self._on_update = on_update
        self._caps = caps
        self.mode = mode
        self.config = dict(config)
        # A config change not yet in the running process's argv.
        self._restate = False
        self._id = ""
        self._proc: asyncio.subprocess.Process | None = None
        # agy's schedules die with its process (#798): a view ends the ones made before this.
        self.process_started_at = None
        self._reader: asyncio.Task[None] | None = None
        self._revive: asyncio.Task[None] | None = None
        self._turns: deque[asyncio.Future[str]] = deque()
        # Each turn's prompt, to give back the ones a cancel ends before they ran.
        self._texts: dict[asyncio.Future[str], str] = {}
        self._started: set[int] = set()
        self._tail: asyncio.Task[None] | None = None
        # How far this process's transcript is read; set at each spawn.
        self._read_to = 0
        # The source that showed each step first; the other one's copy is dropped.
        self._shown_by: dict[int, Literal["stdout", "transcript"]] = {}
        self._stderr: deque[str] = deque(maxlen=20)
        self._error: str | None = None
        # The first stderr line of this process that names a refused model or effort.
        self._refusal: str | None = None
        # hage itself ends the process: its results are `cancelled` and its exit no crash.
        self._ending = False
        self._dead: str | None = None
        self._up = asyncio.Event()
        self._lock = asyncio.Lock()

    @classmethod
    async def start(
        cls,
        argv: list[str],
        cwd: str,
        on_update: UpdateSink,
        caps: Capabilities,
        mode: str,
        config: dict[str, str],
        conversation_id: str | None = None,
        skills_argv: Sequence[str] = (),
        home: str | None = None,
        env: dict[str, str] | None = None,
    ) -> AgySession:
        session = cls(argv, cwd, on_update, caps, mode, config, skills_argv, home, env)
        await session._spawn(conversation_id)
        return session

    @property
    def agent_session_id(self) -> str:
        return self._id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        await self._up.wait()
        if self._restate and not self._turns:
            await self._respawn()
        if self._dead or self._proc is None or self._proc.stdin is None:
            raise OperationUnavailable(self._dead or "the agy process is gone")
        turn: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._turns.append(turn)
        self._texts[turn] = text
        turn.add_done_callback(lambda t: self._texts.pop(t, None))
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self._send(text)
            await self._proc.stdin.drain()
        return await turn

    def _send(self, text: str) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        line = json.dumps({"event": "user", "message": {"content": text}}) + "\n"
        self._proc.stdin.write(line.encode())

    async def set_config_option(self, key: str, value: str | None) -> None:
        """Takes effect at the next turn. The daemon calls it only between turns. None: agy's
        own default."""
        self._caps.require("set_config")
        if key not in CONFIG_FLAGS:
            raise OperationUnavailable(
                f"agy takes no config {key}; it takes: {', '.join(CONFIG_FLAGS)}"
            )
        if self.config.get(key) != value:
            if value is None:
                self.config.pop(key)
            else:
                self.config[key] = value
            self._restate = True

    async def _respawn(self) -> None:
        async with self._lock:
            if not self._restate or self._turns or self._dead:
                return
            self._up.clear()
            await self._end(None)
            self._restate = False
            try:
                await self._spawn(self._id)
            except OperationUnavailable as exc:
                self._die(exc.reason)

    async def _go_on(self) -> None:
        """agy ends its process after some failed turns (a spent quota). The conversation goes
        on in a new process, and the prompts sent since the failure, which never ran, go to it."""
        async with self._lock:
            if self._dead or self._ending:
                return
            self._up.clear()
            self._restate = False
            try:
                await self._spawn(self._id)
            except OperationUnavailable as exc:
                self._die(exc.reason)
                return
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                for turn in self._turns:
                    self._send(self._texts[turn])
                await self._proc.stdin.drain()

    async def cancel(self) -> list[str]:
        """Restarts agy. The prompts queued behind the running turn never ran: they end
        `not_sent`, and their text comes back."""
        self._caps.require("cancel")
        async with self._lock:
            if not self._turns or self._dead:
                return []
            self._up.clear()
            not_sent = await self._end(signal.SIGINT)
            try:
                await self._spawn(self._id)
            except OperationUnavailable as exc:
                self._die(exc.reason)
                raise
            return not_sent

    async def stop(self) -> None:
        async with self._lock:
            if self._dead:
                return
            await self._stop_listing()
            # EOF lets agy finish its queue, so a running turn gets a signal instead.
            await self._end(signal.SIGTERM if self._turns else None)
            self._dead = "the session was stopped"
            self._up.set()

    async def _spawn(self, conversation_id: str | None) -> None:
        await self._stop_listing()
        if self._skills_argv:
            self._skills = asyncio.create_task(self._list_skills())
        resume = ["--conversation", conversation_id] if conversation_id else []
        argv = [*self._argv, *config_argv(self.config), *resume, "-p="]
        started = time.time()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=self._cwd,
                env=self._env,
                limit=LINE_LIMIT,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise OperationUnavailable(f"could not start {argv[0]}: {exc}") from exc
        ready: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._proc, self._ending, self._error = proc, False, None
        self.process_started_at = started
        self._refusal = None
        self._reader = asyncio.create_task(self._read(proc, ready))
        try:
            self._id = await ready
        except BaseException:
            if proc.returncode is None:
                proc.kill()
            await self._reader
            await self._stop_listing()
            raise
        if self._home:
            # A resumed conversation's old steps were shown: read from the end at spawn.
            try:
                self._read_to = self._transcript_path().stat().st_size
            except OSError:
                self._read_to = 0
            self._tail = asyncio.create_task(self._tail_transcript())
            self._tail.add_done_callback(_log_failure)
        self._up.set()

    async def _list_skills(self) -> None:
        """Sends agy's skills as the session's slash commands. agy reads them once per process,
        so each spawn reads them again (docs/research/agy-slash-commands.md)."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._skills_argv,
                cwd=self._cwd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exc:
            log.warning("agy skills not listed: %s", exc)
            return
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), SKILLS_WAIT)
        except BaseException as exc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            if isinstance(exc, TimeoutError):
                log.warning("agy skills not listed: no answer in %.0f s", SKILLS_WAIT)
                return
            raise
        try:
            skills = json.loads(out)["command"]["data"]["skills"]
        except ValueError, KeyError, TypeError:
            log.warning(
                "agy skills not listed: %s exited %s with no list",
                " ".join(self._skills_argv),
                proc.returncode,
            )
            return
        await self._up.wait()
        if self._dead:
            return
        self._on_update(
            {
                "sessionId": self._id,
                "update": {
                    "sessionUpdate": "available_commands_update",
                    "availableCommands": skill_commands(skills, self._cwd),
                },
            }
        )

    async def _stop_listing(self) -> None:
        task, self._skills = self._skills, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _end(self, sig: signal.Signals | None) -> list[str]:
        proc, reader = self._proc, self._reader
        if proc is None or reader is None:
            return []
        running = self._turns[0] if self._turns else None
        self._ending = True
        self._stop_tail()
        with contextlib.suppress(ProcessLookupError):
            if sig is None:
                if proc.stdin is not None:
                    proc.stdin.close()
            else:
                proc.send_signal(sig)
        try:
            await asyncio.wait_for(asyncio.shield(reader), EXIT_WAIT)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await reader
        not_sent: list[str] = []
        for turn in self._turns:
            if turn.done():
                continue
            if turn is running:
                turn.set_result("cancelled")
            else:
                not_sent.append(self._texts.get(turn, ""))
                turn.set_result("not_sent")
        self._turns.clear()
        return not_sent

    async def _read(self, proc: asyncio.subprocess.Process, ready: asyncio.Future[str]) -> None:
        assert proc.stdout is not None and proc.stderr is not None
        errors = asyncio.create_task(self._drain_stderr(proc.stderr))
        last = None
        async for raw in proc.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            event = last = message.get("event")
            if event == "init":
                if not ready.done():
                    ready.set_result(str(message.get("conversation_id") or ""))
            elif event == "step_update":
                step = message.get("step_update") or {}
                index = step.get("step_index")
                if isinstance(index, int):
                    if self._shown_by.get(index) == "transcript":
                        continue
                    self._shown_by[index] = "stdout"
                for update in agy_stream_updates(step, self._started):
                    self._on_update({"sessionId": self._id, "update": update})
            elif event == "result":
                self._settle(message.get("result") or {}, ready)
        self._stop_tail()
        code = await proc.wait()
        await errors
        if not ready.done():
            ready.set_exception(OperationUnavailable(self._why(code)))
        elif proc is self._proc and not self._ending:
            if last == "result" and self._error is not None:
                self._revive = asyncio.create_task(self._go_on())
                self._revive.add_done_callback(_log_failure)
            else:
                self._die(self._why(code))

    def _stop_tail(self) -> None:
        task, self._tail = self._tail, None
        if task is not None:
            task.cancel()

    def _transcript_path(self) -> Path:
        assert self._home is not None
        return Path(self._home, "brain", self._id, ".system_generated", "logs", "transcript.jsonl")

    async def _tail_transcript(self) -> None:
        while True:
            self.catch_up()
            await asyncio.sleep(TAIL_EVERY)

    def catch_up(self) -> None:
        """Shows the transcript's new steps now. The daemon calls it before it starts a turn,
        so a step written since the last read does not come inside the turn (#545)."""
        if not self._home or not self._up.is_set() or self._dead:
            return
        path = self._transcript_path()
        try:
            with path.open("rb") as fh:
                if fh.seek(0, 2) < self._read_to:
                    log.warning("agy transcript shrank; read again from its start: %s", path)
                    self._read_to = 0
                fh.seek(self._read_to)
                chunk = fh.read()
        except OSError:
            return
        whole = chunk.rfind(b"\n") + 1
        self._read_to += whole
        for raw in chunk[:whole].splitlines():
            self._send_tailed(raw)

    def _send_tailed(self, raw: bytes) -> None:
        try:
            record = json.loads(raw)
        except ValueError:
            return
        index = record.get("step_index")
        # User input is not echoed, as on stdout. A RUNNING tool gets no second record:
        # stdout's `DONE` closes it.
        if (
            not isinstance(index, int)
            or index in self._shown_by
            or record.get("type") == "USER_INPUT"
            or record.get("status") == "RUNNING"
        ):
            return
        self._shown_by[index] = "transcript"
        for update in agy_updates(record):
            # agy's `result` ends the turn, not a reply in the transcript.
            if update["sessionUpdate"] == "turn_end":
                continue
            if update["sessionUpdate"] == "tool_call":
                self._started.add(int(update["toolCallId"]))
            self._on_update({"sessionId": self._id, "update": update})

    def _settle(self, result: dict[str, Any], ready: asyncio.Future[str]) -> None:
        ok = result.get("status") == "SUCCESS"
        error = str(result.get("error") or "agy reported an error")
        if not ready.done():
            ready.set_exception(OperationUnavailable(error))
            return
        self._error = None if ok else error
        if not self._turns:
            return
        turn = self._turns.popleft()
        if turn.done():
            return
        if self._ending:
            turn.set_result("cancelled")
        elif ok:
            turn.set_result("end_turn")
        else:
            turn.set_exception(OperationUnavailable(error))

    async def _drain_stderr(self, stream: asyncio.StreamReader) -> None:
        async for raw in stream:
            if line := raw.decode(errors="replace").strip():
                self._stderr.append(line)
                if self._refusal is None and REFUSED_CONFIG.search(line):
                    self._refusal = line

    def _why(self, code: int) -> str:
        return (
            self._error
            or self._refusal
            or (self._stderr[-1] if self._stderr else f"agy exited with code {code}")
        )

    def _die(self, reason: str) -> None:
        """An exit hage did not ask for. The daemon reads `session_exit` and lets the
        next prompt resume the conversation."""
        self._dead = reason
        for turn in self._turns:
            if not turn.done():
                turn.set_exception(OperationUnavailable(reason))
                # Only the first is awaited at once; the rest must not log as unretrieved.
                turn.exception()
        self._turns.clear()
        self._up.set()
        self._on_update(
            {
                "sessionId": self._id,
                "update": {"sessionUpdate": "session_exit", "kind": "fatal", "reason": reason},
            }
        )


def config_argv(config: dict[str, str]) -> list[str]:
    return [arg for key, value in config.items() for arg in (CONFIG_FLAGS[key], value)]


def _log_failure(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.warning("agy transcript not read: %r", exc)


def skill_commands(skills: list[dict[str, Any]], cwd: str) -> list[dict[str, str]]:
    """ACP commands with the scope after the description, as claude-agent-acp adds "(user)"."""
    roots = {Path(cwd), *Path(cwd).parents, Path(cwd).resolve(), *Path(cwd).resolve().parents}
    commands = []
    for skill in skills:
        name = skill.get("name")
        if isinstance(name, str) and name:
            description = str(skill.get("description") or "")
            scope = f"({_scope(skill, roots)})"
            commands.append(
                {"name": name, "description": f"{description} {scope}" if description else scope}
            )
    return commands


def _scope(skill: dict[str, Any], roots: set[Path]) -> str:
    if skill.get("builtin"):
        return "built-in"
    if skill.get("plugin"):
        return "plugin"
    for folder in Path(str(skill.get("path") or "")).parents:
        if folder.name in PROJECT_DIRS and folder.parent in roots:
            return "project"
    return "user"
