"""The four actions of a schedule (#713): how each run starts, ends and is cancelled, behind the
timer's `Runner` port.

A prompt run ends at the event that says so, or at its timeout; a message run has no
timeout, since its delivery is held by agent-messages. The time an ask waits does not count. A
command run ends at its process exit. `stop` ends the
running commands when the daemon stops (ADR 0010).
"""

from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hage.extension_api import AskClosed, AskOpened, Hage, SessionEnded, TurnEnded, TurnStarted

from .command import CommandRun
from .model import RunFailure, started_by_schedule, target_of
from .store import Store
from .timer import Timer

log = logging.getLogger("hage.ext.scheduler")
AGENT_TIMEOUT = 3600
COMMAND_TIMEOUT = 600
# A schedule session hage cannot end is tried again after a wait that doubles; the problem comes at this try.
SETTLE_TRIES = 12
# A held message whose delivery state cannot be read for this long ends failed.
MESSAGE_STATE_LIMIT = 600
EXCERPT_BYTES = 2048
MESSAGES = "agent-messages"
# agent-messages' end states of a held message that will not be delivered.
UNDELIVERABLE = frozenset({"failed", "expired", "discarded"})
KEPT_GONE = "kept-session-gone"
KEPT_GONE_TEXT = "the kept session is gone (closed or forgotten): hage starts no replacement"
# The end a settled session gets when the run that started it failed: stop it and keep it.
KEEP = "keep"
# Why hage cannot stop a session, by the refusal of `session.stop`.
NOT_STOPPED = {"not-driven": "it runs in a terminal or pane that hage does not drive"}


def clip(text: str | None) -> str | None:
    if text is None:
        return None
    return text.encode()[:EXCERPT_BYTES].decode(errors="ignore")


def _duration(seconds: float) -> str:
    return f"{seconds // 60:g} min" if seconds % 60 == 0 else f"{seconds:g} s"


def _label(schedule: dict[str, Any]) -> str:
    return f"schedule {schedule['name']}"


def _starts_session(action: dict[str, Any]) -> bool:
    """A run that makes its session: a new one, or a kept one not started yet."""
    target = target_of(action)
    return target == "new" or (target == "kept" and not action.get("sessionId"))


def _gone_target(action: dict[str, Any]) -> str | None:
    """The session a schedule needs to exist: a prompt's, or a fork's source. A kept session is
    not one: a run that finds it gone fails with its own reason (ADR 0015)."""
    if action["kind"] != "prompt":
        return None
    if target_of(action) == "existing":
        return action["sessionId"]
    return None if target_of(action) == "kept" else action.get("forkOf")


def _is_turn_of(run: dict[str, Any], e: TurnEnded) -> bool:
    """A turn ended is the run's when its sender is the run's, or its turn id is the run's."""
    return e.sender == _label(run) or (run["turnId"] is not None and e.turnId == run["turnId"])


def _is_request_id(turn_id: str) -> bool:
    """A turn id hage made from a request id: `<session>:r_<hex>` (`new_request_id`)."""
    return turn_id.rsplit(":", 1)[-1].startswith("r_")


def _session_name(name: str) -> str:
    """A session name from a schedule's name: letters, digits, - and _ (other runs become -), with
    no - or _ at either end, at most 50 characters so a run's -<n> suffix still fits 64."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-_")[:50]
    return cleaned or "schedule"


@dataclass
class _Live:
    """A run in flight: its action, its clock and what it waits on."""

    run_id: str
    kind: str
    started: float
    limit: float
    session_id: str | None = None
    request_id: str | None = None
    message_id: str | None = None
    command: CommandRun | None = None
    schedule_id: str | None = None
    # The end a schedule session gets when this run succeeds (`forget`, `archive`, `leave`).
    retire: str | None = None
    asks: set[str] = field(default_factory=set)
    ask_since: float | None = None
    waited: float = 0.0
    # When the delivery state of a held message first could not be read; None while it can.
    unread_since: float | None = None


class Runners:
    def __init__(
        self,
        hage: Hage,
        store: Store,
        *,
        clock: Callable[[], float] = time.time,
        output_dir: Path | None = None,
        command_timeout: float = COMMAND_TIMEOUT,
        agent_timeout: float = AGENT_TIMEOUT,
    ) -> None:
        self._hage = hage
        self._store = store
        self._clock = clock
        self._output_dir = output_dir
        self._command_timeout = command_timeout
        self._agent_timeout = agent_timeout
        self._timer: Timer | None = None
        self._lock = threading.RLock()
        self._live: dict[str, _Live] = {}
        self._by_session: dict[str, str] = {}
        # Each started command until its end is written; `_live` drops it before that write.
        self._commands: set[CommandRun] = set()
        self._settling = threading.Lock()

    def attach(self, timer: Timer) -> None:
        """The timer that starts and ends these runs; made after this runner."""
        self._timer = timer

    # -- the Runner port ----------------------------------------------------------

    def gone(self, schedule: dict[str, Any]) -> str | None:
        owner, action = schedule["owner"], schedule["action"]
        if owner["kind"] == "session" and self._hage.sessions.get(owner["id"]) is None:
            return "owner gone"
        if owner["kind"] == "task" and self._hage.tasks.get(owner["id"]) is None:
            return "owner gone"
        target = _gone_target(action)
        if target and self._hage.sessions.get(target) is None:
            return "target gone"
        return None

    def held(self, schedule: dict[str, Any]) -> str | None:
        action = schedule["action"]
        if len(self._store.running()) >= self._hage.settings.get("maxRuns"):
            return "cap"
        if _starts_session(action) and self.spawned_live() >= self._hage.settings.get("maxSpawned"):
            return "cap"
        if action["kind"] == "prompt" and not _starts_session(action):
            # Core may not report a turn yet right after a prompt, so a run of ours counts too.
            if self._prompted(action["sessionId"]) or self._hage.sessions.turn(action["sessionId"]):
                return "target busy"
        return None

    def _prompted(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._by_session

    def start(self, schedule: dict[str, Any], run: dict[str, Any]) -> None:
        action = schedule["action"]
        {
            "prompt": self._start_prompt,
            "message": self._start_message,
            "command": self._start_command,
        }[action["kind"]](schedule, run, action)

    # -- starts -------------------------------------------------------------------

    def _agent_started(self, run: dict[str, Any], schedule: dict[str, Any]) -> _Live:
        limit = schedule["timeout"] or self._agent_timeout
        return _Live(
            run["id"], run["action"]["kind"], self._clock(), limit, schedule_id=schedule["id"]
        )

    def _start_prompt(self, schedule, run, action) -> None:
        if _starts_session(action):
            return self._make(schedule, run, action)
        if target_of(action) == "kept" and self._hage.sessions.get(action["sessionId"]) is None:
            raise RunFailure(KEPT_GONE, KEPT_GONE_TEXT)
        self._prompt(schedule, run, action["sessionId"], action["text"])

    def _prompt(self, schedule, run, session_id: str, text: str) -> None:
        live = self._agent_started(run, schedule)
        live.session_id = session_id
        self._add(live)
        self._store.update_run(run["id"], sessionId=session_id)
        try:
            res = self._hage.sessions.prompt(
                session_id,
                text,
                sender=_label(schedule),
                hop=0,
                ifIdle=True,
                wake=True,
                channel=False,
            )
        except Exception:
            self._drop(run["id"])
            raise
        if not res.get("requestId"):
            self._drop(run["id"])
            refused = res.get("refused")
            if refused != "not-driven":
                raise RuntimeError(f"the session did not take the prompt: {refused}")
            self._store.update_run(run["id"], problem="target-unpromptable")
            why = (self._hage.sessions.get(session_id) or {}).get("notResumableReason")
            raise RuntimeError(
                f"the session did not take the prompt: not-driven{f': {why}' if why else ''}"
            )
        live.request_id = res["requestId"]

    def _make(self, schedule, run, action) -> None:
        """A schedule session: a new one for this run, or the kept one, made now (ADR 0015)."""
        live = self._agent_started(run, schedule)
        label = _label(schedule)
        kept = target_of(action) == "kept"
        name = action.get("sessionName") or _session_name(schedule["name"])
        number = schedule["sessionRuns"] + 1
        task = None if action.get("forkOf") else self._task_of(schedule["owner"])
        made = self._hage.session.create(
            action["agent"],
            cwd=action["cwd"],
            name=name if kept else f"{name}-{number}",
            model=action.get("model"),
            effort=action.get("effort"),
            mode=action.get("mode"),
            prompt=action["text"],
            sender=label,
            forkOf=action.get("forkOf"),
            startedBy=label,
            task=task,
            indexed=kept,
        )
        self._store.bookkeep(schedule["id"], sessionRuns=number)
        if not made.get("requestId"):
            if not kept:
                self._store.queue_settle(made["sessionId"], KEEP, schedule_id=schedule["id"])
            raise RuntimeError("the session was made but its first turn did not start")
        if kept:
            self._store.attach_session(schedule["id"], made["sessionId"])
        else:
            live.retire = action["end"]
        live.session_id, live.request_id = made["sessionId"], made["requestId"]
        self._add(live)
        self._store.update_run(run["id"], sessionId=made["sessionId"])

    def _start_message(self, schedule, run, action) -> None:
        sent = self._hage.ext(MESSAGES).call(
            "send", {"name": _label(schedule), "to": action["to"], "text": action["text"]}
        )
        rid = run["id"]
        self._store.update_run(rid, sessionId=sent["to"])
        if sent["delivery"] == "delivered":
            self._timer.ended(rid, "succeeded", sessionId=sent["to"])
        elif sent["delivery"] in UNDELIVERABLE:
            self._timer.ended(rid, "failed", error=sent.get("why") or sent["delivery"])
        else:
            live = _Live(rid, "message", self._clock(), math.inf, message_id=sent["id"])
            self._add(live)

    def _start_command(self, schedule, run, action) -> None:
        rid = run["id"]
        output = self._outputs() / f"{rid}.log"
        env = {
            **os.environ,
            **action.get("env", {}),
            "HAGE_SCHEDULE_ID": schedule["id"],
            "HAGE_RUN_ID": rid,
        }
        command = CommandRun(
            argv=[os.environ.get("SHELL") or "/bin/sh", "-l", "-c", action["command"]],
            cwd=action["cwd"],
            env=env,
            output=output,
            timeout=schedule["timeout"] or self._command_timeout,
            on_end=lambda cmd: self._command_done(rid, cmd),
        )
        live = _Live(rid, "command", self._clock(), command.timeout, command=command)
        self._add(live)
        self._store.update_run(rid, outputPath=str(output))
        with self._lock:
            self._commands.add(command)
        try:
            command.start()
        except Exception:
            self._drop(rid)
            with self._lock:
                self._commands.discard(command)
            raise

    def _outputs(self) -> Path:
        return self._output_dir or Path(self._hage.home) / "scheduler" / "output"

    def _task_of(self, owner: dict[str, Any]) -> str | None:
        return owner["id"] if owner["kind"] == "task" else None

    def retired(self, schedule: dict[str, Any]) -> None:
        """The schedule is deleted or done: its kept session is stopped and its end applied, once
        the run that uses it has ended."""
        action = schedule["action"]
        sid = action.get("sessionId")
        if not (sid and target_of(action) == "kept"):
            return
        with self._lock:
            if self._store.settle_of(sid) is None:
                self._store.queue_settle(
                    sid, action["end"], self._by_session.get(sid), schedule["id"]
                )

    def spawned_live(self) -> int:
        return sum(
            1
            for s in self._hage.sessions.list()
            if s.get("live") and started_by_schedule(s, self._hage.id)
        )

    # -- ends ---------------------------------------------------------------------

    def turn_started(self, e: TurnStarted) -> None:
        if e.source != "extension" or e.extension != self._hage.id:
            return
        for run in self._store.running():
            action = run["action"]
            if (
                run["turnId"] is None
                and action["kind"] == "prompt"
                and _label(run) == e.sender
                and run["sessionId"] in (None, e.sessionId)
            ):
                self._store.update_run(run["id"], turnId=e.turnId)

    def turn_ended(self, e: TurnEnded) -> None:
        if e.source != "extension" or e.extension != self._hage.id:
            return
        with self._lock:
            rid = self._by_session.get(e.sessionId)
        run = self._store.run(rid) if rid else None
        if run is None or not _is_turn_of(run, e):
            return
        turn = self._transcript_turn(rid, e.sessionId)
        if e.ended == "completed":
            self._end(rid, "succeeded", excerpt=clip(e.finalText), **turn)
        else:
            self._end(rid, "failed", error=f"the turn ended with {e.ended}", **turn)

    def _transcript_turn(self, run_id: str, session_id: str) -> dict[str, str]:
        """The transcript's id for the run's turn, when its start gave a request id (a session with
        no transcript then). The first stored turn that began once the run did is its turn."""
        run = self._store.run(run_id)
        if run is None or not (run["turnId"] is None or _is_request_id(run["turnId"])):
            return {}
        began = [
            t
            for t in self._hage.sessions.storedTurns(session_id)
            if t["startedAt"] >= run["startedAt"]
        ]
        return {"turnId": began[0]["id"]} if began else {}

    def session_ended(self, e: SessionEnded) -> None:
        with self._lock:
            rid = self._by_session.get(e.sessionId)
        if rid is not None:
            self._end(rid, "failed", error=f"the session ended: {e.reason or e.liveness}")

    def ask_opened(self, e: AskOpened) -> None:
        with self._lock:
            live = self._live_of_session(e.sessionId)
            if live is None:
                return
            live.asks.add(e.askId)
            if live.ask_since is None:
                live.ask_since = self._clock()
            rid = live.run_id
        self._store.update_run(rid, waitingOnYou=True)

    def ask_closed(self, e: AskClosed) -> None:
        with self._lock:
            live = self._live_of_session(e.sessionId)
            if live is None or e.askId not in live.asks:
                return
            live.asks.discard(e.askId)
            if live.asks:
                return
            live.waited += self._clock() - live.ask_since
            live.ask_since = None
            rid = live.run_id
        self._store.update_run(rid, waitingOnYou=False)

    def sweep(self) -> None:
        """Poll held messages, end the agent runs over their timeout, and settle the sessions
        of ended runs."""
        with self._lock:
            lives = [live for live in self._live.values() if live.kind != "command"]
        for live in lives:
            try:
                if live.kind == "message":
                    self._poll_message(live)
                elif self._active(live) > live.limit:
                    self._time_out(live)
            except Exception:  # noqa: BLE001 - one run's error must not stop the others
                log.exception("schedule run %s: sweep failed", live.run_id)
        self.settle()

    def settle(self) -> None:
        """Stop each schedule session whose end is queued and apply the end. A session whose run
        is still open waits. Any other session that is not ended yet is tried again after a wait
        that doubles (`SETTLE_FIRST_WAIT` to `SETTLE_MAX_WAIT`), and its row counts the tries (the
        problem comes at `SETTLE_TRIES`). The queue is in the store, so it survives a restart."""
        with self._settling:
            with self._lock:
                open_runs = set(self._live)
            now = self._clock()
            for row in self._store.settles():
                if row["runId"] in open_runs or (row.get("retryAt") or 0) > now:
                    continue
                try:
                    why = self._apply_end(row["sessionId"], row["end"])
                except Exception as e:  # noqa: BLE001 - one session's error must not stop the others
                    why = str(e) or type(e).__name__
                if why is None:
                    self._store.settled(row["sessionId"])
                else:
                    self._store.settle_refused(row["sessionId"], why)

    def _apply_end(self, session_id: str, how: str) -> str | None:
        """None when the session is ended as `how` says; else why it is not yet."""
        form = self._hage.sessions.get(session_id)
        if form is None:
            return None
        if form.get("live"):
            refused = self._hage.sessions.stop(session_id).get("refused")
            if refused:
                return NOT_STOPPED.get(refused, refused)
            form = self._hage.sessions.get(session_id)
            if form is None:
                return None
            if form.get("live"):
                return "it is still running"
        if how in (KEEP, "leave"):
            return None
        if how == "archive":
            self._hage.sessions.archive(session_id, True)
            return None
        try:
            self._hage.sessions.forget(session_id)
        except ValueError as e:
            return str(e)
        return None

    def _poll_message(self, live: _Live) -> None:
        try:
            m = self._hage.ext(MESSAGES).call("state", {"id": live.message_id})
        except Exception as e:  # noqa: BLE001 - the poll is tried again until the limit
            now = self._clock()
            if live.unread_since is None:
                live.unread_since = now
            if now - live.unread_since >= MESSAGE_STATE_LIMIT:
                self._end(
                    live.run_id,
                    "failed",
                    error=f"could not read the message's delivery state for"
                    f" {_duration(MESSAGE_STATE_LIMIT)}: {e or type(e).__name__}",
                )
            return
        live.unread_since = None
        if m["delivery"] == "delivered":
            self._end(live.run_id, "succeeded", sessionId=m["to"])
        elif m["delivery"] in UNDELIVERABLE:
            self._end(live.run_id, "failed", error=m.get("why") or m["delivery"])

    def _time_out(self, live: _Live) -> None:
        if live.kind == "prompt" and live.session_id and live.request_id:
            self._hage.sessions.cancel(live.session_id, requestId=live.request_id)
        self._end(live.run_id, "failed", error=f"timed out after {_duration(live.limit)}")

    def _command_done(self, run_id: str, cmd: CommandRun) -> None:
        try:
            self._end_command(run_id, cmd)
        finally:
            with self._lock:
                self._commands.discard(cmd)

    def _end_command(self, run_id: str, cmd: CommandRun) -> None:
        if cmd.cancelled:
            state, error = "cancelled", None
        elif cmd.stopped:
            state, error = "interrupted", "hage stopped"
        elif cmd.timed_out:
            state, error = "failed", f"timed out after {_duration(cmd.timeout)}"
        elif cmd.exit_code == 0:
            state, error = "succeeded", None
        else:
            state, error = "failed", f"exit code {cmd.exit_code}"
        self._end(
            run_id,
            state,
            exitCode=cmd.exit_code,
            error=error,
            outputPath=str(cmd.output_path),
            outputBytes=cmd.written(),
        )

    def _end(self, run_id: str, state: str, **fields: Any) -> dict[str, Any] | None:
        """End a run in flight once: a second end finds nothing and does nothing."""
        with self._lock:
            live = self._live.pop(run_id, None)
            if live is None:
                return None
            if live.session_id and self._by_session.get(live.session_id) == run_id:
                del self._by_session[live.session_id]
            self._settle_after(live, state)
        if self._store.run(run_id) is None:
            # Deleted while it ran: its schedule and its record are gone.
            return None
        return self._timer.ended(run_id, state, **fields)

    # -- cancel and stop ----------------------------------------------------------

    def _settle_after(self, live: _Live, state: str) -> None:
        """Queue the end of a per-run schedule session whose run has ended (under the lock). A
        kept session's end is queued by `retired`, and waits for its run in the store."""
        if live.session_id is None or live.retire is None:
            return
        how = live.retire if state == "succeeded" else KEEP
        if how != "leave":
            self._store.queue_settle(live.session_id, how, schedule_id=live.schedule_id)

    def cancel(self, run_id: str) -> str:
        """Cancel a run; the text says what stays."""
        with self._lock:
            live = self._live.get(run_id)
        if live is None:
            run = self._store.run(run_id)
            if run is not None and run["state"] == "waiting":
                self._timer.ended(run_id, "cancelled")
                return "The waiting run is cancelled; it never starts."
            return "The run has ended; there is nothing to cancel."
        if live.kind == "command":
            live.command.cancel()
            return "The command's process group is killed; its output so far stays."
        if live.kind == "message":
            return (
                "The message stays as it is: a held one is removed with Discard in hage web,"
                " and a delivered one is not taken back. The run keeps going until it ends."
            )
        if live.session_id and live.request_id:
            self._hage.sessions.cancel(live.session_id, requestId=live.request_id)
        self._end(run_id, "cancelled")
        return "The turn stops and its open asks close. The session stays."

    def written(self, run_id: str) -> int | None:
        """The bytes a command run has written so far; None when it is not a live command."""
        with self._lock:
            live = self._live.get(run_id)
        if live is None or live.command is None:
            return None
        return live.command.written()

    def stop(self) -> None:
        """The daemon stops: each running command is killed and its run is interrupted."""
        with self._lock:
            commands = [live.command for live in self._live.values() if live.command]
        for command in commands:
            command.stop()

    def wait_commands(self, timeout: float) -> bool:
        """Until each started command has written its end, or `timeout` seconds; True once all
        have."""
        deadline = time.monotonic() + timeout
        with self._lock:
            commands = list(self._commands)
        return all(c.wait(max(0.0, deadline - time.monotonic())) for c in commands)

    # -- bookkeeping --------------------------------------------------------------

    def _add(self, live: _Live) -> None:
        with self._lock:
            self._live[live.run_id] = live
            if live.session_id and live.kind == "prompt":
                self._by_session[live.session_id] = live.run_id

    def _drop(self, run_id: str) -> None:
        with self._lock:
            live = self._live.pop(run_id, None)
            if live and live.session_id and self._by_session.get(live.session_id) == run_id:
                del self._by_session[live.session_id]

    def _live_of_session(self, session_id: str) -> _Live | None:
        rid = self._by_session.get(session_id)
        return self._live.get(rid) if rid else None

    def _active(self, live: _Live) -> float:
        now = self._clock()
        waiting = now - live.ask_since if live.ask_since is not None else 0.0
        return now - live.started - live.waited - waiting
