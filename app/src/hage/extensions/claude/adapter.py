"""The `claude` adapter: drives Claude Code over ACP via `claude-agent-acp`."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from hage.agent_api import (
    ACP_PROTOCOL_VERSION,
    CLIENT_CAPABILITIES,
    CLIENT_INFO,
    FORMAT_LOSS,
    LIVE_DELIVERY_LOSS,
    NO_SESSION_PERSISTENCE,
    QUESTION_LOSS,
    STANDING_LOSS,
    STARTED_ENV,
    AcpClient,
    AgentAdapter,
    AskSurface,
    Capabilities,
    Check,
    Cursor,
    Discovered,
    Feature,
    FileSource,
    Fix,
    ForkSource,
    Found,
    Gate,
    ModelsSeen,
    OperationUnavailable,
    Origin,
    PaneStart,
    PermissionGate,
    Presence,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    SessionModels,
    SpawnedProcess,
    SteerResult,
    TextContentBlock,
    UpdateSink,
    acp_error_text,
    agent_skill,
    binary,
    config_flags,
    conversation_on_disk,
    dead_hooks,
    flag_value,
    folder,
    hook_fix,
    hook_off,
    names_below,
    needs,
    not_found,
    npm_fix,
    read_only,
    spawn,
    steer_result_of,
    terminal_standing,
)
from hage.agent_api import hook as hook_check

from . import channel as claude_channel
from . import format as claude_format
from . import hook as claude_hook
from . import jobs as claude_jobs
from . import plan as claude_plan
from . import schedules as claude_schedules
from . import skills as claude_skills
from . import subagents as claude_subagents
from .transcripts import (
    claude_branch,
    claude_identity,
    claude_records,
    claude_reported_model,
    claude_scheduled_prompt,
    claude_updates,
    driven_by_opencode,
)

log = logging.getLogger(__name__)


async def _wait_until(deadline: float | None) -> None:
    """`claude-agent-acp` is two processes, and its inner `claude` lingers after the
    outer one goes, writing the transcript. Re-attaching into that window races it."""
    if deadline is None:
        return
    remaining = deadline - time.time()
    if remaining > 0:
        log.debug("waiting %.1fs for the previous process to finish writing", remaining)
        await asyncio.sleep(remaining)


def _mode_refusal(mode: str, exc: Exception) -> str:
    return f"agent refused permission mode {mode!r}: {acp_error_text(exc)}"


# The mode the app states when the caller names none. `auto` is the permissive
# default Max chose, and it is reachable *by statement* — which `bypassPermissions`
# is not: the agent lists it as available but refuses it from every state and through
# both channels, so it can only ever be inherited, which is what the app must never do.
# Measured: under `auto` a shell command and a file write both ran with zero asks.
QUESTION_TOOL = "AskUserQuestion"
DEFAULT_MODE = "auto"
# The model and effort a pane or a resume command starts with (#593).
CLI_CONFIG = {"model": ("--model", ""), "effort": ("--effort", "")}

# `claude-agent-acp` is two processes, and the inner `claude` lingers 2.1-4.8 s writing
# the transcript after the outer one exits. Re-attaching into that window races it.
RESUME_LINGER = 5.0

# Measured: every tool call goes through the gate in a gating mode, and none does in a
# permissive one. Unlike `omp`, there is no tool the gate cannot see.
UNGATED_MODES = ("auto", "bypassPermissions")

# `_session/steering`; the SDK's `ext_method` adds the leading underscore.
STEER_METHOD = "session/steering"

# Starts claude-agent-acp's stream after a resume with no model turn (#547).
STREAM_START = "/context"
STREAM_START_ANSWER = "## Context Usage"

SESSIONS_ROOT = "~/.claude/projects"
# A heartbeat file per live process, keyed by pid. Rewritten on status *transition*, so
# its `status` is routinely hours stale — but its `sessionId` is a fact, and that is all
# this is read for.
HEARTBEAT_ROOT = claude_channel.REGISTRY

CLAUDE = binary("claude", Fix("install Claude Code", ("npm install -g @anthropic-ai/claude-code",)))
ACP = binary(
    "claude-agent-acp",
    Fix(
        "install claude-agent-acp",
        ("npm install -g @agentclientprotocol/claude-agent-acp",),
        "HAGE_CLAUDE_ACP",
        auto=npm_fix(
            "claude-agent-acp",
            "@agentclientprotocol/claude-agent-acp",
            "the Claude adapter (claude-agent-acp)",
        ),
    ),
)
CREATE = Feature(
    "claude-create",
    "Create and resume claude sessions",
    "required",
    "claude",
    "you cannot create or resume claude sessions",
    (needs("claude-agent-acp"),),
)


def dialog_check() -> Check:
    """An install from before a hook event hage observes leaves the hook PARTIAL."""
    fix = Fix(
        "install hage's claude hook again",
        ("hage hook install --agent claude",),
        auto=hook_fix("claude"),
    )
    return Check("claude-dialog", "file", fix, _dialog)


def _dialog(paths: Any) -> Found:
    state = claude_hook.state(paths.home)
    looked_for = f"every event hage observes in {state['settings']}"
    if not state["installed"]:
        return Found("not applicable", looked_for, reason="hage's claude hook is not installed")
    if state["partial"]:
        return Found(
            "too old",
            looked_for,
            state["settings"],
            reason="PARTIAL: prompts reach hage, but it cannot see answers given at claude's own"
            " dialog",
        )
    return Found("ok", looked_for, state["settings"])


def _heartbeat(pid: int) -> dict[str, Any] | None:
    return claude_channel.entry(Path(os.path.expanduser(HEARTBEAT_ROOT)), pid)


def _opencode_process(pid: int) -> bool:
    beat = _heartbeat(pid)
    return beat is not None and driven_by_opencode(beat)


class ClaudeSignature(ProcessSignature):
    """hage's own model calls run `claude` with `NO_SESSION_PERSISTENCE`: no session's process."""

    def matches(self, handle: ProcessHandle) -> bool:
        return (
            super().matches(handle)
            and NO_SESSION_PERSISTENCE not in handle.argv
            and not _opencode_process(handle.pid)
        )


def fork_point(path: str) -> str | None:
    """The `message.id` of the parent's last complete reply. A fork cut there leaves out
    a turn in progress: its open tool call or its unanswered prompt (#142)."""
    point = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"end_turn"' not in line:
                continue
            try:
                message = json.loads(line).get("message") or {}
            except ValueError:
                continue
            if message.get("stop_reason") == "end_turn" and message.get("id"):
                point = message["id"]
    return point


def drop_session_crons(path: str) -> int:
    """Make a fork forget its parent's `/loop` (#197). On resume claude rebuilds each
    session-only `CronCreate` from the record-level `toolUseResult` of its result, and
    from a `session_cron_carry` attachment; the model reads only `message`, so dropping
    them keeps the conversation (#199). Returns the number of records changed."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.readlines()
    records: list[dict[str, Any] | None] = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        records.append(record if isinstance(record, dict) else None)
    crons = {
        block.get("id")
        for record in records
        if record and record.get("type") == "assistant"
        for block in _blocks(record)
        if block.get("type") == "tool_use" and block.get("name") == "CronCreate"
    }
    changed = 0
    for i, record in enumerate(records):
        if record and _drop_cron(record, crons):
            lines[i] = json.dumps(record, ensure_ascii=False) + "\n"
            changed += 1
    if changed:
        temp = f"{path}.hage-tmp"
        with open(temp, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        os.replace(temp, path)
    return changed


def _blocks(record: dict[str, Any]) -> list[dict[str, Any]]:
    content = (record.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def _drop_cron(record: dict[str, Any], crons: set[Any]) -> bool:
    attachment = record.get("attachment")
    if isinstance(attachment, dict) and attachment.get("type") == "session_cron_carry":
        if not attachment.get("tasks"):
            return False
        attachment["tasks"] = []
        return True
    result = record.get("toolUseResult")
    if (
        record.get("type") != "user"
        or not isinstance(result, dict)
        or result.get("durable") is True
    ):
        return False
    if any(
        block.get("type") == "tool_result" and block.get("tool_use_id") in crons
        for block in _blocks(record)
    ):
        del record["toolUseResult"]
        return True
    return False


# claude-agent-acp's names for the call that starts a subagent.
SUBAGENT_TOOLS = frozenset({"Agent", "Task"})


def view_facts(update: dict[str, Any]) -> dict[str, Any]:
    """claude-agent-acp's `_meta.claudeCode` as the facts a view reads in `_meta.hage`: the
    subagent a call starts, a call in the background, the call a subagent's call is under."""
    meta = update.get("_meta")
    claude = meta.get("claudeCode") if isinstance(meta, dict) else None
    if not isinstance(claude, dict):
        return update
    facts: dict[str, Any] = {}
    description = (update.get("rawInput") or {}).get("description")
    if claude.get("toolName") in SUBAGENT_TOOLS and isinstance(description, str) and description:
        facts["subagent"] = description
    response = claude.get("toolResponse")
    if isinstance(response, dict) and response.get("isAsync"):
        facts["background"] = True
    if parent := claude.get("parentToolUseId"):
        facts["parentCall"] = parent
    return {**update, "_meta": {**meta, "hage": facts}} if facts else update


def _system_prompt(standing: str | None) -> dict[str, Any]:
    """claude-agent-acp reads `_meta.systemPrompt.append` at each session start: new, resume
    and load (0.89.1)."""
    return {"systemPrompt": {"append": standing}} if standing else {}


def offers_steering(initialized: Any) -> bool:
    """claude-agent-acp offers `_session/steering` in the top-level `_meta` of its reply."""
    meta = getattr(initialized, "field_meta", None) or {}
    steering = meta.get("steering") if isinstance(meta, dict) else None
    return isinstance(steering, dict) and steering.get("supported") is True


# claude-agent-acp passes on the SDK messages a session start asks for (0.120.1).
SDK_MESSAGE = "claude/sdkMessage"
RUN_ENDED = {
    "sessionUpdate": "session_info_update",
    "_meta": {"claudeCode": {"runEnded": True}},
}


def ended_with_no_reply(message: dict[str, Any]) -> bool:
    """An SDK `result` of a run that got no model reply: claude-agent-acp may send no cost
    update for it. `num_turns: 0` with no error is a placeholder that comes before the run."""
    usage = message.get("usage") or {}
    return (
        message.get("type") == "result"
        and (message.get("num_turns") != 0 or message.get("is_error") is True)
        and not any(v for k, v in usage.items() if k.endswith("_tokens"))
    )


class ClaudeClient(AcpClient):
    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == SDK_MESSAGE and ended_with_no_reply(params.get("message") or {}):
            self._on_update(
                {"sessionId": params.get("sessionId"), "replay": False, "update": {**RUN_ENDED}}
            )


class StreamStartAnswer:
    """Hides the answer to `STREAM_START`: its text, and the human usage update that ends it
    when a held run settled the request first."""

    def __init__(self) -> None:
        self._armed = False
        self._seen = False
        self._message_id: str | None = None

    def expect(self) -> None:
        self._armed = True

    def drop(self) -> None:
        self._armed = False

    def replied(self, stop_reason: str) -> None:
        if self._seen or stop_reason != "end_turn":
            self.drop()

    def hides(self, update: dict[str, Any]) -> bool:
        if not self._armed:
            return False
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            text = (update.get("content") or {}).get("text")
            message_id = update.get("messageId")
            if isinstance(text, str) and text.startswith(STREAM_START_ANSWER):
                self._seen, self._message_id = True, message_id
                return True
            return message_id is not None and message_id == self._message_id
        origin = (update.get("_meta") or {}).get("_claude/origin") or {}
        if kind == "usage_update" and origin.get("kind") == "human":
            self.drop()
            return True
        return False


class ClaudeSession(SpawnedProcess):
    def __init__(
        self,
        conn: Any,
        proc: Any,
        agent_session_id: str,
        caps: Capabilities,
        stack: AsyncExitStack,
        mode: str | None = None,
        config: dict[str, str] | None = None,
        can_steer: bool = False,
        models: SessionModels | None = None,
        on_update: UpdateSink | None = None,
        started: float | None = None,
    ) -> None:
        self._conn = conn
        # A wakeup dies with claude's process (#873): a view ends the ones made before this.
        self.process_started_at = started
        self._models = models
        self._on_update = on_update
        # `_session/steering`, as the agent's `initialize` reply offers it.
        self.can_steer = can_steer
        self._proc = proc
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._stack = stack
        self.mode = mode
        self.config: dict[str, str] = dict(config or {})
        self._stream_start: asyncio.Task | None = None
        self._stream_start_answer: StreamStartAnswer | None = None

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        try:
            response = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=text)],
            )
        finally:
            # The agent answers prompts in order, so a hidden answer still due came before.
            if self._stream_start_answer is not None:
                self._stream_start_answer.drop()
        return str(response.stop_reason)

    async def cancel(self) -> None:
        self._caps.require("cancel")
        await self._conn.cancel(session_id=self._agent_session_id)

    async def steer(self, text: str) -> SteerResult:
        """Into the running turn. A plain `session/prompt` during a turn would queue or fold
        into it (#145)."""
        self._caps.require("prompt")
        reply = await self._conn.ext_method(
            STEER_METHOD,
            {
                "sessionId": self._agent_session_id,
                "prompt": [{"type": "text", "text": text}],
                "_meta": {"steering": {"idleBehavior": "promptRequired"}},
            },
        )
        return steer_result_of(reply)

    async def set_mode(self, mode: str) -> None:
        """State the mode. A refusal is surfaced, never swallowed: a session whose
        mode the app could not state is a session whose gate it does not know."""
        self._caps.require("set_mode")
        try:
            await self._conn.set_session_mode(session_id=self._agent_session_id, mode_id=mode)
        except Exception as exc:
            raise OperationUnavailable(_mode_refusal(mode, exc)) from exc
        self.mode = mode

    async def set_config_option(self, key: str, value: str | None) -> None:
        """`model`, `effort` and `fast` are session config options, and so is `mode`.
        All of them re-seed from the host on re-attach, so the app re-states the ones
        it chose."""
        self._caps.require("set_config")
        if value is None:
            # ACP has no unset: the agent keeps its value until a resume, which leaves it out.
            self.config.pop(key, None)
            return
        try:
            reply = await self._conn.set_config_option(
                config_id=key, session_id=self._agent_session_id, value=value
            )
        except Exception as exc:
            raise OperationUnavailable(
                f"agent refused config {key}={value!r}: {acp_error_text(exc)}"
            ) from exc
        self.config[key] = value
        # claude-agent-acp sends no `config_option_update` for a change hage asks for.
        if self._models is not None:
            self._models.reply(reply, on_update=self._on_update)

    def start_stream(self, answer: StreamStartAnswer) -> None:
        """Not awaited: a resume does not wait for a run that claude has started. Started
        eagerly, so it is sent before any prompt."""
        answer.expect()
        self._stream_start_answer = answer
        self._stream_start = asyncio.create_task(self._start_stream(answer), eager_start=True)

    async def _start_stream(self, answer: StreamStartAnswer) -> None:
        try:
            response = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=STREAM_START)],
            )
        except Exception as exc:  # noqa: BLE001 - the session works on; its runs wait for a prompt
            answer.drop()
            log.warning("claude %s: %s failed: %s", self._agent_session_id, STREAM_START, exc)
            return
        answer.replied(str(response.stop_reason))

    async def stop(self) -> None:
        if self._stream_start is not None:
            self._stream_start.cancel()
        # Closing the client is enough: the agent exits 0 on stdin EOF after
        # flushing the interrupted turn.
        await self._stack.aclose()


# How Claude Code 2.1.355 words a failed `/compact` command; an automatic compaction's failure is
# the bare error (measured, #1301).
COMPACT_COMMAND_ERROR = "Error during compaction: "


class ClaudeAdapter(AgentAdapter):
    agent_type = "claude"
    # Without `_session/steering`, a Send during a turn: a plain prompt could fold into it.
    send_during_turn = "interrupt"

    def __init__(
        self,
        command: str | None = None,
        args: tuple[str, ...] = (),
        seen: ModelsSeen | None = None,
        setting_sources: Sequence[str] | None = None,
    ) -> None:
        self._command = command or os.environ.get("HAGE_CLAUDE_ACP") or "claude-agent-acp"
        self._args = args
        self._setting_sources = setting_sources
        self._models = SessionModels(self.agent_type, seen, self.effort_key)
        self._channel: claude_channel.ClaudeChannel | None = None

    async def queue_prompt(
        self,
        agent_session_id: str,
        text: str,
        hage_home: Path,
        *,
        pid: int,
        receipt: Callable[[str], None],
    ) -> str | None:
        """Into the live process's socket, by pid; `receipt` gets each status claude sends."""
        if self._channel is None:
            self._channel = claude_channel.ClaudeChannel(hage_home, lambda to, status: to(status))
        return await self._channel.send(pid, text, receipt)

    async def close(self) -> None:
        if self._channel is not None:
            await self._channel.close()

    @property
    def presence(self) -> Presence:
        return Presence(
            ("claude", "claude-agent-acp"), lambda: [Path(os.path.expanduser(self.files.root))]
        )

    @property
    def static_capabilities(self) -> Capabilities:
        return Capabilities(
            create=True,
            prompt=True,
            cancel=True,
            set_mode=True,
            load=True,
            resume=True,
            set_config=True,
            fork=True,
        )

    @staticmethod
    def unprompted_turn_end(update: dict[str, Any], *, prompted: bool = False) -> str | None:
        """A turn hage did not prompt sends no user message and no prompt reply; only the
        `usage_update` of the SDK `result` has a cost (claude-agent-acp 0.89.1, #300). The
        adapter's own idle `/compact` is a whole turn with no cost: it ends at the compaction's
        report with `trigger: "idle"` (0.120.1, #1289), or at its failure, which has no
        trigger (#1295). Only a failure of the `/compact` command has the error prefix
        `Error during compaction: `; an automatic compaction's run goes on after its failure
        (#1301). A failure ends nothing while a hage prompt is in flight. A run that
        fails before any model reply may have no cost either: it ends at `RUN_ENDED`."""
        kind = update.get("sessionUpdate")
        raw = update.get("rawOutput") if isinstance(update.get("rawOutput"), dict) else {}
        tool = ((update.get("_meta") or {}).get("claudeCode") or {}).get("toolName")
        compaction = kind in ("tool_call", "tool_call_update") and tool == "compact"
        ended = (
            (kind == "usage_update" and "cost" in update)
            or update == RUN_ENDED
            or (compaction and raw.get("trigger") == "idle")
            or (
                compaction
                and update.get("status") == "failed"
                and str(raw.get("error") or "").startswith(COMPACT_COMMAND_ERROR)
                and not prompted
            )
        )
        return "end_turn" if ended else None

    scheduled_prompt = staticmethod(claude_scheduled_prompt)
    records_reader = staticmethod(claude_records)
    reported_model = staticmethod(claude_reported_model)

    # No live file: the route from pid to session is the heartbeat, so `lsof` is not asked.
    process_signature = ClaudeSignature(names=("claude",), interpreters=("node",))
    herdr_join_field = "agentSessionId"
    session_env = "CLAUDE_CODE_SESSION_ID"
    driven_session_env = True
    terminal_session_env = True
    # Live delivery through claude's socket, into claude's own queue only (ADR 0003).
    queue_only_channel = True
    channel_record = staticmethod(claude_channel.from_this_daemon)
    standing_route = "system-prompt"
    default_mode = DEFAULT_MODE
    # What a view may state on a live session; `bypassPermissions` can only be inherited.
    modes = ("auto", "default", "acceptEdits", "plan")
    glyph, brand, icon = "✳", "#D97757", "icon.svg"
    pane_asks = "Its asks show here and in the pane: the first answer wins."

    def question_tool(self, origin: Origin) -> str | None:
        # Over ACP, claude-agent-acp sends it as a form elicitation (0.89.1); in a terminal
        # the hook already reaches the human, and the text is not sent there (#263).
        return QUESTION_TOOL if origin == "created" else None

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """claude lands on its own default when no mode is passed, so the command always
        states one."""
        return [
            "claude",
            "--resume",
            row["agentSessionId"],
            "--permission-mode",
            row.get("mode") or "default",
            *config_flags(self.agent_type, row.get("config"), CLI_CONFIG, refuse=False),
        ]

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """claude writes the transcript at the first prompt. Before it, claude-agent-acp's
        resume fails "Resource not found" (measured 2026-10-31, #407)."""
        return conversation_on_disk(transcript_path, self.transcript_for, agent_session_id)

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart:
        """claude takes an id we choose, so the row is bound before the pane starts."""
        mode = mode or DEFAULT_MODE
        agent_session_id = resume or str(uuid.uuid4())
        session = ["--resume", resume] if resume else ["--session-id", agent_session_id]
        added = [arg for d in read_dirs for arg in ("--add-dir", d)]
        return PaneStart(
            argv=[
                "claude",
                *session,
                "--permission-mode",
                mode,
                *added,
                *config_flags(self.agent_type, config, CLI_CONFIG),
                *([prompt] if prompt else []),
            ],
            agent_session_id=agent_session_id,
            mode=mode,
        )

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        """`bypassPermissions` cannot be stated over ACP: `auto`, also ungated, is kept."""
        if "--dangerously-skip-permissions" in argv:
            return "auto"
        mode = flag_value(argv, "--permission-mode")
        return "auto" if mode == "bypassPermissions" else mode

    @property
    def resume_linger(self) -> float:
        return RESUME_LINGER

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    ask_surfaces = (
        AskSurface(
            "H",
            "foreign",
            "PreToolUse binds the tool_use_id; PostToolUse, PostToolUseFailure,"
            " PostToolBatch or PermissionDenied ends the call; the shim exits",
            when="hage hook installed",
        ),
        AskSurface(
            "A",
            "created",
            "the permission reply, `$/cancel_request`, the turn's end or the"
            " process exit (`acp_client.spawn`)",
        ),
    )

    def gate(self, mode: str | None) -> Gate:
        if (mode or DEFAULT_MODE) in UNGATED_MODES:
            return Gate(coverage="none")
        return Gate(coverage="full")

    # Foreign sessions are unpromptable but not unanswerable: the hook offers their asks in-app.
    hook = claude_hook.ClaudeHook()

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        route, terminal = terminal_standing("claude", claude_hook.state, needs("python3"))
        skill_file, skill = agent_skill(claude_hook.SKILL)
        dead, no_dead = dead_hooks("claude", claude_hook.dead_homes)
        return (
            (
                CLAUDE,
                ACP,
                hook_check("claude-hook", "claude", claude_hook.state),
                dialog_check(),
                dead,
                route,
                skill_file,
                folder(
                    "claude-sessions",
                    self.files.root,
                    Fix("nothing to do if you do not use claude"),
                ),
                claude_channel.doctor_check(),
                claude_format.doctor_check(SESSIONS_ROOT),
            ),
            (
                CREATE,
                Feature(
                    "claude-reopen",
                    "Reopen a claude session in a pane",
                    "optional",
                    "claude",
                    "you cannot reopen claude sessions in a pane",
                    (needs("claude"),),
                ),
                Feature(
                    "claude-asks",
                    "Answer asks from claude sessions hage did not start",
                    "optional",
                    "claude",
                    "asks in claude sessions hage did not start stay in their own terminal",
                    (needs("claude-hook"), needs("python3")),
                    hook_off(claude_hook.state),
                ),
                Feature(
                    "claude-dialog-answers",
                    "Answers given at claude's own dialog reach hage",
                    "optional",
                    "claude",
                    "hage does not see the answers you give at claude's own dialog in a session"
                    " hage did not start",
                    (needs("claude-dialog"),),
                    hook_off(claude_hook.state),
                ),
                Feature(
                    "claude-discover",
                    "Discover claude sessions",
                    "optional",
                    "claude",
                    "hage finds no claude sessions",
                    (needs("claude-sessions"),),
                ),
                Feature(
                    "claude-standing",
                    "Standing text from extensions in claude sessions",
                    "optional",
                    "claude",
                    STANDING_LOSS,
                    (needs("claude-agent-acp"),),
                ),
                terminal,
                skill,
                no_dead,
                Feature(
                    "claude-question",
                    "AskUserQuestion reaches you in claude sessions hage starts",
                    "optional",
                    "claude",
                    QUESTION_LOSS,
                    (needs("claude-agent-acp"),),
                ),
                Feature(
                    "claude-live-delivery",
                    "Agent messages into a live claude session",
                    "optional",
                    "claude",
                    LIVE_DELIVERY_LOSS.format(agent="claude"),
                    (
                        needs(
                            "claude",
                            at_least=claude_channel.VERSIONS[0],
                            at_most=claude_channel.VERSIONS[1],
                        ),
                        needs(claude_channel.CHECK),
                    ),
                ),
                Feature(
                    "claude-format",
                    "Read claude transcripts in a tested format",
                    "optional",
                    "claude",
                    FORMAT_LOSS,
                    (needs(claude_format.CHECK),),
                    show_found=True,
                ),
            ),
        )

    # -- discovery -------------------------------------------------------

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=SESSIONS_ROOT,
            depth=1,
            identity=claude_identity,
            normalize=claude_updates,
            companions=claude_subagents.transcripts,
            compaction_markers=(b'"subtype":"compact_boundary"', b'"isCompactSummary":true'),
        )

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        """`claude` publishes `~/.claude/sessions/<pid>.json`, so the pid is the key.

        The file's own `status` is ignored entirely — measured, four of five live pids
        reported a status 18 to 57 hours stale, one of them `busy`. Only `sessionId` and
        `cwd` are taken from it, and liveness comes from the process itself. Before its
        first turn there is no transcript yet, and the pid file is not one. A process
        run with `--no-session-persistence` (hage's own model calls) never gets one.
        """
        if NO_SESSION_PERSISTENCE in handle.argv:
            return None
        beat = _heartbeat(handle.pid)
        if beat is None or driven_by_opencode(beat):
            return None
        session_id = beat.get("sessionId")
        if not session_id:
            return None
        transcript = self.transcript_for(session_id)
        return Discovered(
            agent_session_id=session_id,
            path=transcript,
            cwd=beat.get("cwd") or "",
            last_activity_at=self.files.wrote(transcript) if transcript else 0.0,
            pid=handle.pid,
        )

    def transcript_for(self, session_id: str) -> str | None:
        """Glob on the session id rather than rebuilding the directory from a cwd: the
        slug encoding replaces `.` and `_` as well as `/`, so it does not round-trip."""
        root = Path(os.path.expanduser(SESSIONS_ROOT))
        for candidate in root.glob(f"*/{session_id}.jsonl"):
            return str(candidate)
        return None

    def conversation_ids(self) -> set[str]:
        root = os.path.expanduser(SESSIONS_ROOT)
        return {
            name.removesuffix(".jsonl")
            for name in names_below(root, 1, hidden=True)
            if name.endswith(".jsonl")
        }

    def _name_subagent(self, session_id: str, tool_call: dict[str, Any]) -> None:
        parent = claude_hook.acp_parent(tool_call)
        if parent:
            tool_call["subagent"] = claude_hook.acp_subagent(
                self.transcript_for(session_id), parent
            )

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet. A created session's path is bound only at the next sweep."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return claude_subagents.subagents(path) if path else None

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return claude_jobs.background_jobs(path) if path else None

    def branch(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> str | None:
        return claude_branch(transcript_path)

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return claude_skills.skill_uses(path) if path else None

    def schedules(
        self,
        transcript_path: str | None,
        agent_session_id: str | None = None,
        cwd: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return claude_schedules.schedules(path, agent_session_id, cwd) if path else None

    def cancel_schedule_prompt(self, schedule: dict[str, Any]) -> str | None:
        """A session cron is cancelled by `CronDelete` (measured 2.1.293 over ACP, #738). A
        durable cron and a wakeup are not offered: their cancel is not measured (#767)."""
        if schedule.get("source") != "session-cron":
            return None
        return f'Call the CronDelete tool once with id "{schedule["id"]}", then reply OK.'

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        """None: no plan, or no transcript yet."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return claude_plan.plan(path) if path else None

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        return self.files.enumerate(since)

    def inventory_sessions(self) -> Iterable[Discovered]:
        return self.files.inventory()

    def inventory_label(self, found: Discovered) -> dict[str, str | None]:
        return self.files.inventory_label(found, self.reported_title)

    def read_session(
        self, path: str, cursor: Cursor | None, budget: int | None = None
    ) -> ReadResult:
        return self.files.read(path, cursor, budget)

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        return self.files.read_tail(path, budget)

    def latest_compaction(self, path: str) -> Cursor | None:
        return self.files.latest_compaction(path)

    def read_records(self, path: str) -> list[dict[str, Any]]:
        return self.files.records(path)

    def probe(self) -> None:
        missing = (
            not os.path.exists(self._command)
            if os.path.sep in self._command
            else shutil.which(self._command) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, ACP, self._command))

    async def create_session(
        self,
        *,
        cwd: str,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission: PermissionGate | None = None,
        read_dirs: Sequence[str] = (),
        standing: str | None = None,
        hage_session_id: str | None = None,
    ) -> ClaudeSession:
        self.probe()
        stack = AsyncExitStack()
        started = time.time()
        try:
            conn, proc, client = await self._connect(
                stack, cwd, on_update, on_permission, env=self.session_id_env(hage_session_id)
            )
            created = await conn.new_session(
                cwd=cwd,
                additional_directories=list(read_dirs) or None,
                **self._start_meta(standing),
            )
            self._models.reply(created, new=True, on_update=on_update)
            inherited = getattr(getattr(created, "modes", None), "current_mode_id", None)
            session = ClaudeSession(
                conn,
                proc,
                created.session_id,
                self.session_capabilities("created"),
                stack,
                mode=inherited,
                can_steer=client.can_steer,
                models=self._models,
                on_update=on_update,
                started=started,
            )
            await self._state_the_settings(session, mode, config)
            return session
        except BaseException:
            await stack.aclose()
            raise

    async def resume_session(
        self,
        *,
        agent_session_id: str,
        cwd: str,
        mode: str | None,
        config: dict[str, str] | None,
        on_update: UpdateSink,
        replay: bool = False,
        not_before: float | None = None,
        on_permission: PermissionGate | None = None,
        read_dirs: Sequence[str] = (),
        standing: str | None = None,
        hage_session_id: str | None = None,
    ) -> ClaudeSession:
        """A new process continuing the same conversation — never a reconnection.

        `session/resume` and `session/load` differ only in the replay: measured at
        0 frames against one per message, at the same cost and with the same context.
        """
        self.probe()
        stack = AsyncExitStack()
        try:
            # Spawn first, then wait out whatever is left of the linger. Measured:
            # a cold start costs ~3.5 s, which already covers most of the window,
            # so overlapping the guard with it makes the guard nearly free.
            answer = StreamStartAnswer()
            started = time.time()
            conn, proc, client = await self._connect(
                stack,
                cwd,
                on_update,
                on_permission,
                hidden=answer,
                env=self.session_id_env(hage_session_id),
            )
            await _wait_until(not_before)
            try:
                if replay:
                    client.replaying = True
                    try:
                        attached = await conn.load_session(
                            cwd=cwd,
                            session_id=agent_session_id,
                            additional_directories=list(read_dirs) or None,
                            **self._start_meta(standing),
                        )
                    finally:
                        client.replaying = False
                else:
                    attached = await conn.resume_session(
                        session_id=agent_session_id,
                        cwd=cwd,
                        additional_directories=list(read_dirs) or None,
                        **self._start_meta(standing),
                    )
            except Exception as exc:
                raise OperationUnavailable(
                    f"agent could not resume session {agent_session_id}: {acp_error_text(exc)}"
                ) from exc
            self._models.reply(attached, on_update=on_update)
            inherited = getattr(getattr(attached, "modes", None), "current_mode_id", None)
            session = ClaudeSession(
                conn,
                proc,
                agent_session_id,
                self.session_capabilities("created"),
                stack,
                mode=inherited,
                can_steer=client.can_steer,
                models=self._models,
                on_update=on_update,
                started=started,
            )
            # Measured: a re-attached session comes back in the host's mode, model,
            # effort and fast, whatever the previous process was set to. Stating them
            # again is the whole point of the re-attach path.
            await self._state_the_settings(session, mode, config)
            session.start_stream(answer)
            return session
        except BaseException:
            await stack.aclose()
            raise

    async def fork_session(
        self,
        *,
        parent: ForkSource,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission: PermissionGate | None = None,
        standing: str | None = None,
        hage_session_id: str | None = None,
    ) -> ClaudeSession:
        """ACP `session/fork`: a file copy, with no model turn, that names the parent in
        `forkedFrom`, less the parent's session crons. The fork is not open on the
        connection until `session/resume`."""
        self.probe()
        meta: dict[str, Any] = {}
        if parent.busy:
            point = fork_point(parent.path)
            if point is None:
                raise OperationUnavailable("nothing to fork yet: the parent has no complete turn")
            # JetBrains AIR's key, not the ACP spec's: it can change without notice.
            meta = {"jetbrains": {"air": {"fork": {"version": 1, "messageId": point}}}}
        stack = AsyncExitStack()
        started = time.time()
        try:
            conn, proc, client = await self._connect(
                stack,
                parent.cwd,
                on_update,
                on_permission,
                env=self.session_id_env(hage_session_id),
            )
            try:
                forked = await conn.fork_session(
                    session_id=parent.agent_session_id, cwd=parent.cwd, **meta
                )
                copy = self.transcript_for(forked.session_id)
                if copy:
                    drop_session_crons(copy)
                attached = await conn.resume_session(
                    session_id=forked.session_id, cwd=parent.cwd, **self._start_meta(standing)
                )
            except Exception as exc:
                raise OperationUnavailable(
                    f"agent could not fork session {parent.agent_session_id}: {acp_error_text(exc)}"
                ) from exc
            self._models.reply(attached, on_update=on_update)
            inherited = getattr(getattr(attached, "modes", None), "current_mode_id", None)
            session = ClaudeSession(
                conn,
                proc,
                forked.session_id,
                self.session_capabilities("created"),
                stack,
                mode=inherited,
                can_steer=client.can_steer,
                models=self._models,
                on_update=on_update,
                started=started,
            )
            await self._state_the_settings(session, mode, config)
            return session
        except BaseException:
            await stack.aclose()
            raise

    def _start_meta(self, standing: str | None) -> dict[str, Any]:
        """The `_meta` of a session start. claude-agent-acp merges `claudeCode.options` over its
        own options, whose `settingSources` default is `user`, `project`, `local` (0.89.1)."""
        meta = _system_prompt(standing)
        claude: dict[str, Any] = {"emitRawSDKMessages": [{"type": "result"}]}
        if self._setting_sources is not None:
            claude["options"] = {"settingSources": list(self._setting_sources)}
        return {**meta, "claudeCode": claude}

    async def _connect(
        self,
        stack: AsyncExitStack,
        cwd: str,
        on_update: UpdateSink,
        on_permission: PermissionGate | None = None,
        hidden: StreamStartAnswer | None = None,
        env: dict[str, str] | None = None,
    ) -> tuple[Any, Any, AcpClient]:
        on_update = self._models.watch(on_update)

        def sink(e: dict[str, Any]) -> None:
            if hidden is None or not hidden.hides(e["update"]):
                on_update({**e, "update": view_facts(e["update"])})

        client = ClaudeClient(
            sink,
            on_permission,
            annotate=self._name_subagent,
        )
        conn, proc = await spawn(
            stack,
            client,
            self._command,
            *self._args,
            cwd=cwd,
            env={STARTED_ENV: "1", **(env or {})},
        )
        initialized = await conn.initialize(
            protocol_version=ACP_PROTOCOL_VERSION,
            client_capabilities=CLIENT_CAPABILITIES,
            client_info=CLIENT_INFO,
        )
        client.can_steer = offers_steering(initialized)
        return conn, proc, client

    async def _state_the_settings(
        self, session: ClaudeSession, mode: str | None, config: dict[str, str] | None
    ) -> None:
        """Non-negotiable: state the mode rather than inherit the host's — here it
        defaults to bypassPermissions, which shadows the approval callback entirely.
        Config the app never chose it never states: inheriting an effort is not
        inheriting a gate."""
        await session.set_mode(mode or DEFAULT_MODE)
        for key, value in (config or {}).items():
            await session.set_config_option(key, value)
