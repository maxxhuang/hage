"""The `omp` adapter: drives oh-my-pi over its native `omp acp` surface.

The second agent through the seam, and the one that tests it. Everything `omp`
does differently from `claude` is held here:

- **Its gate is not an ACP mode.** `session/set_session_mode` offers `default` and
  `plan` — planning modes, carrying no permission semantics at all. The gate is set on
  **argv**, fixed when the process spawns. So one `hage` mode string drives two knobs,
  and only this file knows that.
- **The gate is binary on the ACP path.** Measured in `pi-coding-agent` 17.4.0: the
  bypass test is `approvalMode` *explicitly configured* to `yolo`; the tiering that
  `always-ask | write | yolo` implies belongs to the TUI. Over ACP, `yolo` is off and
  anything else is on.
- **It gates only `bash`, `delete` and `move`.** `edit` is routed only when the patch
  is itself a delete or a move, so creating or rewriting a file asks nobody. `eval`
  (which can start any process), `task`, `browser` and MCP tools ask nobody either,
  and a subagent runs with no client bridge in `yolo`, so none of its calls ask
  (#67, measured on 17.4.0).
- **Its standing grant is per tool, not per call.** The cache key is the tool's name,
  so allowing one `bash` call always allows every later one.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hage.agent_api import (
    ACP_PROTOCOL_VERSION,
    CLIENT_CAPABILITIES,
    CLIENT_INFO,
    FORMAT_FIX,
    FORMAT_LOSS,
    HAGE_QUESTION_TOOL,
    LIVE_DELIVERY_LOSS,
    QUESTION_LOSS,
    STANDING_LOSS,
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
    Gate,
    ModelCatalog,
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
    TextContentBlock,
    UpdateSink,
    acp_error_text,
    agent_skill,
    binary,
    channel,
    config_flags,
    conversation_on_disk,
    created_env,
    extension_loaded,
    flag_value,
    folder,
    levels,
    names_below,
    needs,
    not_found,
    omp_identity,
    omp_updates,
    pi_family_records,
    pi_family_reported_model,
    pi_family_skill_uses,
    read_only,
    spawn,
    subagent_jobs,
    terminal_standing,
    with_subagents,
)
from hage.agent_api import hook as hook_check

from . import format_check as omp_format
from . import hook as omp_hook
from . import jobs as omp_jobs
from . import models as omp_models
from . import plan as omp_plan
from .fork import omp_fork_copy, omp_parent
from .own_turns import OwnTurns
from .subagents import subagents as omp_subagents
from .subagents import transcripts as omp_subagent_transcripts

log = logging.getLogger(__name__)


def _remove_copy(path: str) -> None:
    """A fork hage wrote that never started: no other process knows it."""
    with contextlib.suppress(OSError):
        os.remove(path)
    shutil.rmtree(os.path.splitext(path)[0], ignore_errors=True)


# hage mode -> (the ACP session mode, whether the gate is on).
# `auto` is the permissive default, named to match `claude`'s: the app states a mode
# on every session, and the two agents' permissive modes answer to the same word.
MODES: dict[str, tuple[str, bool]] = {
    "auto": ("default", False),
    "default": ("default", True),
    "plan": ("plan", True),
}
DEFAULT_MODE = "auto"
# omp refuses `effort`: its ACP option for hage's effort is `thinking`.
EFFORT_KEY = "thinking"
# hage's `effort` is omp's thinking level (#551).
CLI_CONFIG = {"model": ("--model", ""), "effort": ("--thinking", "")}


def _cli_config(config: Mapping[str, str] | None) -> dict[str, str]:
    """A row may hold omp's own `thinking` key (`--set thinking=high`): it is `effort`."""
    config = dict(config or {})
    if EFFORT_KEY in config:
        config.setdefault("effort", config.pop(EFFORT_KEY))
    return config


# hage mode -> `--approval-mode`. `plan` is an ACP session mode with no flag.
CLI_APPROVAL = {"auto": "yolo", "default": "always-ask"}

# Measured: `omp acp` is a single process and a re-attach 0.3 s after the previous
# one closed recalled the conversation correctly. There is no second process still
# flushing a transcript, which is the `claude` fact this number exists for.
RESUME_LINGER = 0.0

SESSIONS_ROOT = "~/.omp/agent/sessions"
# omp's daemon broker keeps each `hub op:"start"` process's state here (17.4.0).
DAEMONS_ROOT = "~/.omp/run/daemons"

OMP = binary("omp", Fix("install omp", ("npm install -g @oh-my-pi/pi-coding-agent",), "HAGE_OMP"))
CREATE = Feature(
    "omp-create",
    "Create and resume omp sessions, and the omp pane",
    "required",
    "omp",
    "you cannot create or resume omp sessions",
    (needs("omp"),),
)

GATE_OVERLAY = Path(__file__).with_name("omp_gate.yml")
ASK_OFF_OVERLAY = Path(__file__).with_name("omp_ask_off.yml")

GATED_TOOLS = ("bash", "delete", "move")
UNGATED_NOTE = (
    "omp asks only for bash, delete and move (and an edit that deletes or moves);"
    " eval, task, browser, MCP and file writes run with no ask,"
    " and a subagent runs every tool with no ask"
)


class ToolStatus:
    """omp sends `tool_call` as `pending` once the tool has started and `in_progress`
    only with output, so a silent tool would read as not started. Its ask comes from
    inside the tool, and its frame can reach hage before or after the ask: the call
    waits only while the ask is open."""

    def __init__(self, on_update: UpdateSink) -> None:
        self._on_update = on_update
        # Started tool call id -> its ACP session id.
        self._started: dict[str, str] = {}
        self._asking: set[str] = set()

    def sink(self, update: dict[str, Any]) -> None:
        body = update.get("update") or {}
        call_id = body.get("toolCallId")
        if body.get("sessionUpdate") == "tool_call" and body.get("status") == "pending":
            self._started[call_id] = update.get("sessionId")
            if call_id not in self._asking:
                update = {**update, "update": {**body, "status": "in_progress"}}
        elif body.get("status") in ("completed", "failed"):
            self._started.pop(call_id, None)
        self._on_update(update)

    def gate(self, on_permission: PermissionGate | None) -> PermissionGate | None:
        if on_permission is None:
            return None

        async def ask(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str | None:
            call_id = tool_call.get("toolCallId")
            self._asking.add(call_id)
            self._announce(call_id, "pending")
            try:
                option_id = await on_permission(tool_call, options)
            finally:
                self._asking.discard(call_id)
            kind = next((o.get("kind") for o in options if o.get("optionId") == option_id), "")
            if str(kind).startswith("allow"):
                self._announce(call_id, "in_progress")
            return option_id

        return ask

    def _announce(self, call_id: Any, status: str) -> None:
        if call_id in self._started:
            self._on_update(
                {
                    "sessionId": self._started[call_id],
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "status": status,
                    },
                }
            )


def _levels(path: str) -> Iterator[tuple[dict[str, Any], str]]:
    """Each level's subagents, with its own file: the children of `X.jsonl` are in `X/`."""
    return levels(
        read=omp_subagents,
        start=path,
        key_of=lambda sub, file: str(Path(file).with_suffix("") / f"{sub['id']}.jsonl"),
    )


def _resolve(mode: str | None) -> tuple[str, bool]:
    name = mode or DEFAULT_MODE
    try:
        return MODES[name]
    except KeyError:
        raise OperationUnavailable(
            f"omp has no mode {name!r}; it offers: {', '.join(sorted(MODES))}"
        ) from None


_UNRESTORABLE_MODEL = "Could not restore model "


def _unrestorable_model(exc: BaseException) -> str | None:
    text = acp_error_text(exc)
    if text.startswith(_UNRESTORABLE_MODEL):
        return text[len(_UNRESTORABLE_MODEL) :].strip() or None
    return None


def _append_model_change(path: str, model: str) -> None:
    """Append a `model_change` leaf so `omp acp` restores the user's chosen model instead of a
    retired one."""
    file = Path(path)
    raw = file.read_bytes()
    parent_id: str | None = None
    for line in reversed(raw.splitlines()):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            parent_id = record["id"]
            break
    entry = {
        "type": "model_change",
        "id": uuid.uuid4().hex[:8],
        "parentId": parent_id,
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "model": model,
        "role": "default",
        "resolvedModelIsFallback": False,
    }
    prefix = b"\n" if raw and not raw.endswith(b"\n") else b""
    with file.open("ab") as fh:
        fh.write(prefix + json.dumps(entry).encode() + b"\n")


class OmpSession(SpawnedProcess):
    def __init__(
        self,
        conn: Any,
        proc: Any,
        agent_session_id: str,
        caps: Capabilities,
        stack: AsyncExitStack,
        mode: str | None = None,
        config: dict[str, str] | None = None,
        gate_on: bool = True,
    ) -> None:
        self._conn = conn
        self._proc = proc
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._stack = stack
        self.mode = mode
        self.config: dict[str, str] = dict(config or {})
        self._gate_on = gate_on

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        response = await self._conn.prompt(
            session_id=self._agent_session_id,
            prompt=[TextContentBlock(type="text", text=text)],
        )
        return str(response.stop_reason)

    async def cancel(self) -> None:
        self._caps.require("cancel")
        await self._conn.cancel(session_id=self._agent_session_id)

    async def set_mode(self, mode: str) -> None:
        """Half of this is settable and half is not.

        The planning half goes over ACP. The gate was decided on argv when the process
        spawned, so a mode that would move it is refused rather than half-applied —
        silently leaving the gate where it was is the failure this app exists to avoid.
        """
        self._caps.require("set_mode")
        acp_mode, gate_on = _resolve(mode)
        if gate_on != self._gate_on:
            raise OperationUnavailable(
                f"omp's gate is fixed when the process spawns, so this session cannot"
                f" move to mode {mode!r}; resume it in that mode instead"
            )
        try:
            await self._conn.set_session_mode(session_id=self._agent_session_id, mode_id=acp_mode)
        except Exception as exc:
            raise OperationUnavailable(
                f"agent refused session mode {acp_mode!r}: {acp_error_text(exc)}"
            ) from exc
        self.mode = mode

    async def set_config_option(self, key: str, value: str | None) -> None:
        self._caps.require("set_config")
        if value is None:
            # ACP has no unset: the agent keeps its value until a resume, which leaves it out.
            self.config.pop(key, None)
            return
        try:
            await self._conn.set_config_option(
                config_id=OmpAdapter.effort_key if key == "effort" else key,
                session_id=self._agent_session_id,
                value=value,
            )
        except Exception as exc:
            raise OperationUnavailable(
                f"agent refused config {key}={value!r}: {acp_error_text(exc)}"
            ) from exc
        self.config[key] = value

    async def stop(self) -> None:
        await self._stack.aclose()


class OmpAdapter(AgentAdapter):
    agent_type = "omp"
    effort_key = EFFORT_KEY
    # Over ACP a prompt during a turn cancels it. hage's extension in the same process can
    # steer instead (#152), when it is installed.
    send_during_turn = "interrupt"
    steers_through_extension = True
    records_reader = staticmethod(pi_family_records)
    reported_model = staticmethod(pi_family_reported_model)
    glyph, brand, icon = "π", "#C45A3A", "icon.svg"
    pane_asks = "Its asks are only observed here: answer them in the pane."

    def __init__(self, command: str | None = None, seen: ModelsSeen | None = None) -> None:
        self._command = command or os.environ.get("HAGE_OMP") or "omp"
        self._models = SessionModels(self.agent_type, seen, self.effort_key)

    @property
    def presence(self) -> Presence:
        return Presence(
            ("omp",),
            lambda: [
                Path(os.path.expanduser(self.files.root)),
                Path(os.path.expanduser(DAEMONS_ROOT)),
            ],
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

    # Every omp process is `bun` running the `omp` script. `recognize_process` checks the
    # transcript is under the sessions root.
    process_signature = ProcessSignature(
        names=("omp",), interpreters=("bun",), live_files=("*.jsonl",)
    )
    herdr_join_field = "transcript"
    session_env = None
    driven_session_env = True
    terminal_session_env = True
    standing_route = "before_agent_start"
    default_mode = DEFAULT_MODE

    def question_tool(self, origin: Origin) -> str | None:
        # hage's own tool, registered by `hage.ts` only in a created session (#425).
        return HAGE_QUESTION_TOOL if origin == "created" else None

    modes = tuple(MODES)

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """omp writes the session file only at the first reply, and `--resume <id>` finds
        the session by that file: before it exists, the id names nothing."""
        if not self.has_conversation(row["agentSessionId"], row.get("transcript")):
            return None
        flags = config_flags(
            self.agent_type, _cli_config(row.get("config")), CLI_CONFIG, refuse=False
        )
        return ["omp", "--resume", row["agentSessionId"], *flags]

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """omp writes the session file at the first reply."""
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
        """omp makes its own id; its extension's hold names it at start."""
        mode = mode or DEFAULT_MODE
        if mode not in CLI_APPROVAL:
            raise OperationUnavailable(
                f"omp's command line has no {mode!r} mode; in a Herdr pane it offers:"
                f" {', '.join(CLI_APPROVAL)}"
            )
        return PaneStart(
            argv=[
                "omp",
                "--approval-mode",
                CLI_APPROVAL[mode],
                *(["--resume", resume] if resume else []),
                *config_flags(self.agent_type, _cli_config(config), CLI_CONFIG),
                *([prompt] if prompt else []),
            ],
            agent_session_id=resume,
            mode=mode,
        )

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        flag = flag_value(argv, "--approval-mode")
        return next((mode for mode, value in CLI_APPROVAL.items() if value == flag), None)

    @property
    def resume_linger(self) -> float:
        return RESUME_LINGER

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    ask_surfaces = (
        AskSurface(
            "A",
            "created",
            "the permission reply, the turn's end (a second prompt cancels it) or"
            " the process exit (`acp_client.spawn`)",
        ),
        AskSurface(
            "O",
            "foreign",
            "the hage extension: `tool_approval_resolved` or the `ask` tool's end,"
            " by toolCallId; its held connection drops when omp exits",
            when="approval mode always-ask, hage extension installed",
        ),
        AskSurface("N", "foreign", "none: no gate", when="approval mode yolo"),
    )

    def gate(self, mode: str | None) -> Gate:
        _, gate_on = _resolve(mode)
        if not gate_on:
            return Gate(coverage="none", standing_grant="per-tool")
        return Gate(coverage="partial", note=UNGATED_NOTE, standing_grant="per-tool")

    # -- discovery -------------------------------------------------------

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=SESSIONS_ROOT,
            depth=1,
            identity=omp_identity,
            normalize=omp_updates,
            companions=omp_subagent_transcripts,
            compaction_markers=(b'"type":"compaction"',),
        )

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        """`omp` publishes no heartbeat, so the link is the transcript it holds open.

        The recorded recipe was argv `--resume=<path>`, which only covers a session that
        was resumed; a freshly started one has a bare argv. Measured today: both live
        `omp` processes held their transcript open, so the open-file table covers the
        case argv cannot. Where neither answers, the honest result is `None` — a live
        process the app can see but cannot attribute.
        """
        if not self.process_signature.matches(handle):
            return None
        for path in handle.open_files:
            if self.files.owns(path):
                return self._discovered(path, handle.pid)
        for arg in handle.argv:
            if arg.startswith("--resume=") and self.files.owns(arg[len("--resume=") :]):
                return self._discovered(arg[len("--resume=") :], handle.pid)
        return None

    def _discovered(self, path: str, pid: int) -> Discovered | None:
        try:
            agent_session_id, cwd = omp_identity(path)
            at = self.files.wrote(path)
        except OSError:
            return None
        if not agent_session_id:
            return None
        return Discovered(
            agent_session_id=agent_session_id,
            path=path,
            cwd=cwd or "",
            last_activity_at=at,
            pid=pid,
        )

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

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet. A created session's path is bound only at the next sweep."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        if not path:
            return None
        return [sub for sub, _ in _levels(path)]

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's jobs are in its own file."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        if not path:
            return None
        daemons = Path(os.path.expanduser(DAEMONS_ROOT))
        return omp_jobs.background_jobs(path, daemons) + subagent_jobs(
            _levels(path), lambda sub, file: omp_jobs.background_jobs(file, daemons)
        )

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's uses are in its own file."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        if not path:
            return None
        return with_subagents(
            pi_family_skill_uses(path), _levels(path), lambda sub, file: pi_family_skill_uses(file)
        )

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        """None: no plan, or no file yet. A subagent's `todo` is in its own file."""
        path = transcript_path or (agent_session_id and self.transcript_for(agent_session_id))
        return omp_plan.plan(path) if path else None

    def transcript_for(self, agent_session_id: str) -> str | None:
        root = Path(os.path.expanduser(SESSIONS_ROOT))
        for candidate in root.glob(f"*/*_{agent_session_id}.jsonl"):
            return str(candidate)
        return None

    def conversation_ids(self) -> set[str]:
        """Each id that `*_<id>.jsonl` can match: a stem may hold more than one `_`."""
        root = os.path.expanduser(SESSIONS_ROOT)
        stems = (n[:-6] for n in names_below(root, 1, hidden=True) if n.endswith(".jsonl"))
        return {stem[i + 1 :] for stem in stems for i, c in enumerate(stem) if c == "_"}

    def own_turns(self) -> OwnTurns:
        return OwnTurns()

    # -- surface O: omp's own dialog, observed through hage's extension --

    hook = omp_hook.OmpHook()

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        """For `hage.doctor.declare`."""
        route, terminal = terminal_standing("omp", omp_hook.state)
        skill_file, skill = agent_skill(omp_hook.SKILL)
        return (
            (
                OMP,
                hook_check("omp-extension", "omp", omp_hook.state),
                extension_loaded(
                    "omp-extension-loaded", "omp", self.process_signature, omp_hook.HOOK.path
                ),
                route,
                skill_file,
                channel("omp-channel", "omp", omp_hook.state),
                folder("omp-sessions", self.files.root, Fix("nothing to do if you do not use omp")),
                Check(
                    "omp-format-session",
                    "file",
                    FORMAT_FIX,
                    lambda paths: omp_format.session_version(os.path.expanduser(SESSIONS_ROOT)),
                ),
                Check(
                    "omp-daemon-record",
                    "file",
                    FORMAT_FIX,
                    lambda paths: omp_format.daemon_state(os.path.expanduser(DAEMONS_ROOT)),
                ),
            ),
            (
                CREATE,
                Feature(
                    "omp-extension",
                    "Steer, asks and liveness of omp sessions",
                    "optional",
                    "omp",
                    "hage interrupts a running omp turn instead of steering it, and asks"
                    " in omp sessions hage did not start stay in their own terminal",
                    (needs("omp-extension"),),
                ),
                Feature(
                    "omp-extension-current",
                    "Old omp processes run the current hage extension",
                    "optional",
                    "omp",
                    "an omp process started before the update keeps the hage extension from before it",
                    (needs("omp-extension-loaded"),),
                ),
                Feature(
                    "omp-discover",
                    "Discover omp sessions",
                    "optional",
                    "omp",
                    "hage finds no omp sessions",
                    (needs("omp-sessions"),),
                ),
                Feature(
                    "omp-standing",
                    "Standing text from extensions in omp sessions",
                    "optional",
                    "omp",
                    STANDING_LOSS,
                    (needs("omp-extension"),),
                ),
                terminal,
                skill,
                Feature(
                    "omp-question",
                    "hage's question tool reaches you in omp sessions hage starts",
                    "optional",
                    "omp",
                    QUESTION_LOSS,
                    (needs("omp-extension"),),
                ),
                Feature(
                    "omp-live-delivery",
                    "Agent messages into a live omp session",
                    "optional",
                    "omp",
                    LIVE_DELIVERY_LOSS.format(agent="omp"),
                    (needs("omp-extension"), needs("omp-channel")),
                ),
                Feature(
                    "omp-format",
                    "Read omp sessions in a tested format",
                    "optional",
                    "omp",
                    FORMAT_LOSS,
                    (needs("omp-format-session"), needs("omp-daemon-record")),
                    show_found=True,
                ),
            ),
        )

    async def model_catalog(self) -> ModelCatalog:
        return await omp_models.catalog(self._command)

    def probe(self) -> None:
        missing = (
            not os.path.exists(self._command)
            if os.path.sep in self._command
            else shutil.which(self._command) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, OMP, self._command))

    def _argv(self, gate_on: bool) -> tuple[str, ...]:
        """The gate goes on argv, so it is stated by the act of spawning, both ways.

        No flag would inherit a `yolo` from omp's global or project config, which turns
        the gate off (#120). `--approval-mode=always-ask|write` is no fix: it also turns on
        omp's tier gate, which denies bash, write and eval over ACP. A `--config` overlay
        ranks above both configs (and above `PI_CONFIG_FILES`), and its `null` keeps the
        ACP gate on while the tier gate reads it as `yolo` and stays quiet. omp deep-merges
        every `--config` overlay, so the one that turns off omp's own `ask` goes beside
        either gate (#932)."""
        ask_off = f"--config={ASK_OFF_OVERLAY}"
        if gate_on:
            return ("acp", ask_off, f"--config={GATE_OVERLAY}")
        return ("acp", ask_off, "--approval-mode=yolo")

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
    ) -> OmpSession:
        self.probe()
        acp_mode, gate_on = _resolve(mode)
        stack = AsyncExitStack()
        try:
            conn, proc, _client = await self._connect(
                stack, cwd, gate_on, on_update, on_permission, standing, hage_session_id
            )
            created = await conn.new_session(cwd=cwd)
            self._models.reply(created, new=True, on_update=on_update)
            session = OmpSession(
                conn,
                proc,
                created.session_id,
                self.session_capabilities("created"),
                stack,
                gate_on=gate_on,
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
    ) -> OmpSession:
        """A new process continuing the same conversation. The gate is re-stated by
        the spawn itself, which is the one thing `omp` makes easy."""
        self.probe()
        _, gate_on = _resolve(mode)
        stack = AsyncExitStack()
        try:
            conn, proc, client = await self._connect(
                stack, cwd, gate_on, on_update, on_permission, standing, hage_session_id
            )

            async def _attach() -> Any:
                if replay:
                    client.replaying = True
                    try:
                        return await conn.load_session(cwd=cwd, session_id=agent_session_id)
                    finally:
                        client.replaying = False
                return await conn.resume_session(session_id=agent_session_id, cwd=cwd)

            try:
                attached = await _attach()
            except Exception as exc:
                missing = _unrestorable_model(exc)
                chosen = (config or {}).get("model")
                if missing and chosen and chosen != missing:
                    path = await asyncio.to_thread(self.transcript_for, agent_session_id)
                    if path:
                        await asyncio.to_thread(_append_model_change, path, chosen)
                        try:
                            attached = await _attach()
                        except Exception as retry_exc:
                            raise OperationUnavailable(
                                f"agent could not resume session {agent_session_id}:"
                                f" {acp_error_text(retry_exc)}"
                            ) from retry_exc
                    else:
                        raise OperationUnavailable(
                            f"agent could not resume session {agent_session_id}:"
                            f" {acp_error_text(exc)}"
                        ) from exc
                else:
                    detail = acp_error_text(exc)
                    if missing:
                        detail = f"{detail} (choose another model and resume again)"
                    raise OperationUnavailable(
                        f"agent could not resume session {agent_session_id}: {detail}"
                    ) from exc
            self._models.reply(attached, on_update=on_update)
            session = OmpSession(
                conn,
                proc,
                agent_session_id,
                self.session_capabilities("created"),
                stack,
                gate_on=gate_on,
            )
            await self._state_the_settings(session, mode, config)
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
    ) -> OmpSession:
        """An idle parent: ACP `session/fork`, open on the connection at once, then
        checked, because with a `cwd` other than the parent header's omp can fork an empty
        session and report success (#142). A busy parent: omp has no fork point, so hage
        writes the fork itself, cut after the last complete turn, and resumes it."""
        self.probe()
        _, gate_on = _resolve(mode)
        cwd = omp_identity(parent.path)[1] or parent.cwd
        started = time.time()
        copied = self._copy_to_last_turn(parent) if parent.busy else None
        stack = AsyncExitStack()
        try:
            conn, proc, _client = await self._connect(
                stack, cwd, gate_on, on_update, on_permission, standing, hage_session_id
            )
            try:
                if copied is not None:
                    attached = await conn.resume_session(session_id=copied[0], cwd=cwd)
                    fork_id = copied[0]
                else:
                    attached = await conn.fork_session(session_id=parent.agent_session_id, cwd=cwd)
                    fork_id = attached.session_id
            except Exception as exc:
                raise OperationUnavailable(
                    f"agent could not fork session {parent.agent_session_id}: {acp_error_text(exc)}"
                ) from exc
            self._models.reply(attached, on_update=on_update)
            if copied is None:
                named = self._parent_named_by(fork_id, started)
                if named != parent.agent_session_id:
                    raise OperationUnavailable(
                        f"omp forked an empty session instead of {parent.agent_session_id}"
                        f" (its header names {named!r}); nothing was started"
                    )
            session = OmpSession(
                conn,
                proc,
                fork_id,
                self.session_capabilities("created"),
                stack,
                gate_on=gate_on,
            )
            await self._state_the_settings(session, mode, config)
            return session
        except BaseException:
            await stack.aclose()
            if copied is not None:
                _remove_copy(copied[1])
            raise

    def _copy_to_last_turn(self, parent: ForkSource) -> tuple[str, str]:
        fork_id = str(uuid.uuid7())
        now = datetime.now(UTC).isoformat(timespec="milliseconds")
        try:
            path = omp_fork_copy(parent.path, fork_id, now.replace("+00:00", "Z"))
        except ValueError:
            raise OperationUnavailable(
                "nothing to fork yet: the parent's first turn is still running"
            ) from None
        return fork_id, path

    def _parent_named_by(self, agent_session_id: str, since: float) -> str | None:
        for found in self.files.enumerate(since - 1):
            if found.agent_session_id == agent_session_id and found.path:
                return omp_parent(found.path)
        return None

    async def _connect(
        self,
        stack: AsyncExitStack,
        cwd: str,
        gate_on: bool,
        on_update: UpdateSink,
        on_permission: PermissionGate | None = None,
        standing: str | None = None,
        hage_session_id: str | None = None,
    ) -> tuple[Any, Any, AcpClient]:
        status = ToolStatus(self._models.watch(on_update))
        client = AcpClient(status.sink, status.gate(on_permission))
        conn, proc = await spawn(
            stack,
            client,
            self._command,
            *self._argv(gate_on),
            cwd=cwd,
            env={**created_env(standing), **self.session_id_env(hage_session_id)},
        )
        await conn.initialize(
            protocol_version=ACP_PROTOCOL_VERSION,
            client_capabilities=CLIENT_CAPABILITIES,
            client_info=CLIENT_INFO,
        )
        return conn, proc, client

    async def _state_the_settings(
        self, session: OmpSession, mode: str | None, config: dict[str, str] | None
    ) -> None:
        await session.set_mode(mode or DEFAULT_MODE)
        # Each model has its own effort list, so the model goes first.
        for key, value in sorted((config or {}).items(), key=lambda kv: kv[0] != "model"):
            await session.set_config_option(key, value)
