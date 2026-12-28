"""The `pi` adapter: drives pi over ACP through the third-party `pi-acp` adapter.

pi has no ACP of its own, and upstream refuses to add it. `pi-acp` (the one pi entry in the
ACP registry) runs `pi --mode rpc` per session, under the session id pi gives it, in pi's own
store, so the file half below reads what it writes with no mapping. What differs from omp:

- **No gate of its own.** pi asks nobody. hage passes `pi_gate.ts` with `-e`, through a
  `PI_ACP_PI_COMMAND` script: its `tool_call` handler calls `ctx.ui.confirm`, which pi-acp
  turns into `session/request_permission`. The ask names a `pi-ui-<id>` call; the gate puts
  the real call in its message, and `name_the_call` puts it back.
- **No `session/resume`.** A resume is `session/load`, which replays the history.
- **pi-acp writes into the agent's text stream**: its startup notes and "Queued message".
- **A failed turn ends `end_turn`**, with no text. The transcript has the error.
- **Config is `set_config_option`.** pi-acp offers `model` and `thought_level` (hage's
  `effort`); each changes the session only, as an entry in its file, and never pi's
  `settings.json` (#552). pi-acp's `set_mode` is the thinking level too; hage's mode is the gate.

`pi` (`@earendil-works/pi-coding-agent`) is a different package from `omp`
(`@oh-my-pi/pi-coding-agent`) despite the shared lineage, but its transcripts are laid
out identically, so the file half is the same reader under a different root.
"""

from __future__ import annotations

import asyncio
import glob
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack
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
    PROBE_TIMEOUT,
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
    Found,
    Gate,
    ModelCatalog,
    ModelsSeen,
    OperationUnavailable,
    Origin,
    Paths,
    PermissionGate,
    Presence,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    SessionModels,
    SpawnedProcess,
    TextContentBlock,
    UnsupportedOperation,
    UpdateSink,
    acp_error_text,
    agent_skill,
    binary,
    channel,
    config_flags,
    conversation_on_disk,
    created_env,
    extension_loaded,
    folder,
    last_wrote,
    names_below,
    needs,
    not_found,
    npm_fix,
    omp_identity,
    omp_updates,
    pi_family_records,
    pi_family_reported_model,
    pi_family_skill_uses,
    read_only,
    spawn,
    terminal_standing,
)
from hage.agent_api import hook as hook_check

from . import format_check as pi_format
from . import hook as pi_hook
from . import models as pi_models

log = logging.getLogger(__name__)

SESSIONS_ROOT = "~/.pi/agent/sessions"

PI_ACP_VERSION = "0.0.34"
PI_ACP_PIN = tuple(map(int, PI_ACP_VERSION.split(".")))
NPM_LIMIT = 900.0
# pi-acp calls `get_available_thinking_levels`, which came in pi 0.81.0.
PI_MIN_VERSION = (0, 81, 0)

GATE_EXTENSION = Path(__file__).with_name("pi_gate.ts")


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _npm_version(package: str) -> Callable[[str], str | None]:
    """The version in the nearest package.json above a binary's real path, if it names the
    package: `npm i -g` links the binary into the package, and the binary prints none."""

    def read(path: str) -> str | None:
        folder = Path(os.path.realpath(path)).parent
        for candidate in (folder, *folder.parents[:3]):
            manifest = candidate / "package.json"
            if manifest.is_file():
                try:
                    data = json.loads(manifest.read_text())
                except OSError, ValueError:
                    return None
                return data.get("version") if data.get("name") == package else None
        return None

    return read


PI_ACP = binary(
    "pi-acp",
    Fix(
        "install pi-acp",
        (f"npm install -g pi-acp@{PI_ACP_VERSION}",),
        "HAGE_PI_ACP",
        auto=npm_fix("pi-acp", f"pi-acp@{PI_ACP_VERSION}"),
    ),
    version_of=_npm_version("pi-acp"),
)
PI = binary("pi", Fix("install pi", ("npm install -g @earendil-works/pi-coding-agent",), "HAGE_PI"))
_NPM = binary(
    "npm", Fix("install npm, so that `hage update` can upgrade pi-acp", ("brew install node",))
)


def _npm_for_pi_acp(paths: Any) -> Found:
    """npm matters only when npm installed pi-acp: `hage update` upgrades it with npm."""
    command = shutil.which("pi-acp")
    if command is None or _npm_version("pi-acp")(command) is None:
        return Found("not applicable", "npm on PATH", reason="pi-acp is not installed by npm")
    return _NPM.probe(paths)


NPM = Check("npm", "binary", _NPM.fix, _npm_for_pi_acp)
PI_ACP_UPGRADE = Feature(
    "pi-acp-upgrade",
    "`hage update` upgrades pi-acp",
    "optional",
    "pi",
    "`hage update` leaves pi-acp at the version it has",
    (needs("npm"),),
)
CREATE = Feature(
    "pi-create",
    "Create and resume pi sessions",
    "required",
    "pi",
    "you cannot create or resume pi sessions",
    (needs("pi-acp"), needs("pi", at_least=PI_MIN_VERSION)),
)

# hage mode -> whether hage's gate extension is loaded. There is no other knob.
MODES: dict[str, bool] = {"auto": False, "default": True}
DEFAULT_MODE = "auto"
# pi-acp's ACP option for hage's effort.
EFFORT_KEY = "thought_level"
# hage's `effort` is pi's thinking level (#552).
CLI_CONFIG = {"model": ("--model", ""), "effort": ("--thinking", "")}

ASK_PREFIX = "pi-ui-"
KINDS = {"bash": "execute", "edit": "edit", "write": "edit"}
# pi-acp's own words in the agent's text stream (measured, 0.0.34).
QUEUE_NOTE = re.compile(
    r"^(Queued message \(position \d+\)\.|"
    r"Starting queued message\. \(\d+ remaining\))$"
)


def _resolve(mode: str | None) -> bool:
    name = mode or DEFAULT_MODE
    try:
        return MODES[name]
    except KeyError:
        raise OperationUnavailable(
            f"pi has no mode {name!r}; it offers: {', '.join(sorted(MODES))}"
        ) from None


def name_the_call(payload: dict[str, Any]) -> None:
    """The gate's confirm names its own `pi-ui-<id>`; its message holds the call it asks
    about. Any other extension's confirm is left as pi-acp sent it."""
    raw = payload.get("rawInput") or {}
    if (
        not str(payload.get("toolCallId", "")).startswith(ASK_PREFIX)
        or raw.get("method") != "confirm"
    ):
        return
    try:
        call = json.loads(raw.get("message") or "")
        tool_call_id, tool = call["toolCallId"], call["toolName"]
    except ValueError, TypeError, KeyError:
        return
    payload.update(
        toolCallId=tool_call_id,
        title=tool,
        kind=KINDS.get(tool, "other"),
        rawInput=call.get("input") or {},
    )


def turn_error(path: str | None) -> str | None:
    """pi-acp ends a failed turn `end_turn`; pi's last assistant record says it failed."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - (256 << 10)))
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get("message") if record.get("type") == "message" else None
        if isinstance(message, dict) and message.get("role") == "assistant":
            if message.get("stopReason") != "error":
                return None
            return str(message.get("errorMessage") or "pi reported an error")
    return None


def transcript_of(agent_session_id: str) -> str | None:
    """pi names the file `<timestamp>_<id>.jsonl`; it exists after the first reply."""
    found = glob.glob(
        os.path.join(
            os.path.expanduser(SESSIONS_ROOT), "*", f"*_{glob.escape(agent_session_id)}.jsonl"
        )
    )
    return found[0] if found else None


class PiUpdates:
    """What pi-acp sends that pi did not say is dropped here: text outside a turn (its
    startup notes), its queue notes, and a load's replay when nobody asked for it."""

    def __init__(self, sink: UpdateSink) -> None:
        self._sink = sink
        self.turns = 0
        self.keep_replay = True
        self.startup = ""

    def __call__(self, frame: dict[str, Any]) -> None:
        if frame.get("replay"):
            if self.keep_replay:
                self._sink(frame)
            return
        update = frame.get("update") or {}
        if update.get("sessionUpdate") == "agent_message_chunk":
            text = (update.get("content") or {}).get("text") or ""
            if (
                not self.turns
                or QUEUE_NOTE.match(text.strip())
                or (self.startup and text == self.startup)
            ):
                return
        self._sink(frame)


class PiSession(SpawnedProcess):
    def __init__(
        self,
        conn: Any,
        proc: Any,
        agent_session_id: str,
        caps: Capabilities,
        stack: AsyncExitStack,
        updates: PiUpdates,
        mode: str,
    ) -> None:
        self._conn = conn
        self._proc = proc
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._stack = stack
        self._updates = updates
        self.mode = mode
        self.config: dict[str, str] = {}

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        self._updates.turns += 1
        try:
            response = await self._conn.prompt(
                session_id=self._agent_session_id,
                prompt=[TextContentBlock(type="text", text=text)],
            )
        finally:
            self._updates.turns -= 1
        stop_reason = str(response.stop_reason)
        if stop_reason == "end_turn":
            error = turn_error(transcript_of(self._agent_session_id))
            if error is not None:
                raise OperationUnavailable(f"pi's turn failed: {error}")
        return stop_reason

    async def cancel(self) -> None:
        self._caps.require("cancel")
        await self._conn.cancel(session_id=self._agent_session_id)

    async def set_mode(self, mode: str) -> None:
        self._caps.require("set_mode")

    async def set_config_option(self, key: str, value: str | None) -> None:
        self._caps.require("set_config")
        if value is None:
            # ACP has no unset: the agent keeps its value until a resume, which leaves it out.
            self.config.pop(key, None)
            return
        try:
            await self._conn.set_config_option(
                config_id=PiAdapter.effort_key if key == "effort" else key,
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


class PiAdapter(AgentAdapter):
    agent_type = "pi"
    effort_key = EFFORT_KEY
    # pi-acp queues a prompt sent during a turn as the next turn (measured, #155).
    send_during_turn = "queue"
    # pi marks no steer: a message after a tool result, before the end, is one.
    steers_by_position = True
    records_reader = staticmethod(pi_family_records)
    reported_model = staticmethod(pi_family_reported_model)
    glyph, brand, icon = "π", "#F0C040", "icon.svg"
    hook_note = (
        "no pi extension: a pi terminal is not seen",
        "Without hage's pi extension, hage cannot see a pi process that runs this"
        " session, so it cannot hand it over or guard a resume. Install it: hage hook"
        " install --agent pi",
    )

    def __init__(
        self, command: str | None = None, pi: str | None = None, seen: ModelsSeen | None = None
    ) -> None:
        self._command = command or os.environ.get("HAGE_PI_ACP") or "pi-acp"
        self._models = SessionModels(self.agent_type, seen, self.effort_key)
        self._pi = pi or os.environ.get("HAGE_PI") or "pi"
        self._version_checked = False

    @property
    def presence(self) -> Presence:
        return Presence(("pi", "pi-acp"), lambda: [Path(os.path.expanduser(self.files.root))])

    @property
    def static_capabilities(self) -> Capabilities:
        return Capabilities(
            create=True, prompt=True, cancel=True, load=True, resume=True, set_config=True
        )

    process_signature = ProcessSignature(
        names=("pi",), interpreters=("node",), live_files=("*.jsonl",)
    )
    # Not measured.
    herdr_join_field = None
    session_env = "PI_SESSION_ID"
    driven_session_env = True
    terminal_session_env = True
    standing_route = "before_agent_start"
    default_mode = DEFAULT_MODE

    def question_tool(self, origin: Origin) -> str | None:
        # hage's own tool, registered by `hage.ts` only in a created session (#425).
        return HAGE_QUESTION_TOOL if origin == "created" else None

    modes = tuple(MODES)

    @property
    def resume_linger(self) -> float:
        return 0.0

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """`--resume` is a picker; `--session` reopens by id. Like omp, pi writes the file
        only at the first reply, and before it exists the id names nothing."""
        if not self.has_conversation(row["agentSessionId"], row.get("transcript")):
            return None
        flags = config_flags(self.agent_type, row.get("config"), CLI_CONFIG, refuse=False)
        return ["pi", "--session", row["agentSessionId"], *flags]

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet; pi writes the file at the first reply."""
        path = transcript_path or (agent_session_id and transcript_of(agent_session_id))
        return pi_family_skill_uses(path) if path else None

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """pi writes the session file at the first reply, and `session/load` reads it.
        pi-acp also loads a session with no file, but the file it then writes has a new
        header id, which is not the row's id (#413)."""
        return conversation_on_disk(transcript_path, transcript_of, agent_session_id)

    def conversation_ids(self) -> set[str]:
        """Each id that `*_<id>.jsonl` can match: a stem may hold more than one `_`."""
        root = os.path.expanduser(SESSIONS_ROOT)
        stems = (n[:-6] for n in names_below(root, 1, hidden=False) if n.endswith(".jsonl"))
        return {stem[i + 1 :] for stem in stems for i, c in enumerate(stem) if c == "_"}

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> None:
        """hage starts no pi session in a pane (#186)."""
        return None

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        """pi's command line has no gate, so it states no hage mode."""
        return None

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    ask_surfaces = (
        AskSurface(
            "A",
            "created",
            "the permission reply, the turn's cancel or the process exit (`acp_client.spawn`)",
            when="mode default",
        ),
        AskSurface("N", "created", "none: no gate", when="mode auto"),
        AskSurface("N", "foreign", "none: pi has no gate"),
    )

    def gate(self, mode: str | None) -> Gate:
        if not _resolve(mode):
            return Gate(coverage="none")
        return Gate(
            coverage="full", note="read, grep, find and ls run with no ask; every other tool asks"
        )

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=SESSIONS_ROOT,
            depth=1,
            identity=omp_identity,
            normalize=omp_updates,
            compaction_markers=(b'"type":"compaction"',),
        )

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        if not self.process_signature.matches(handle):
            return None
        for path in handle.open_files:
            if self.files.owns(path):
                agent_session_id, cwd = omp_identity(path)
                if agent_session_id:
                    return Discovered(
                        agent_session_id=agent_session_id,
                        path=path,
                        cwd=cwd or "",
                        last_activity_at=last_wrote(path, omp_updates),
                        pid=handle.pid,
                    )
        return None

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

    # -- liveness: pi's process, linked to its session through hage's extension --

    hook = pi_hook.PiHook()

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        """For `hage.doctor.declare`."""
        route, terminal = terminal_standing("pi", pi_hook.HOOK.state)
        skill_file, skill = agent_skill(pi_hook.SKILL)
        return (
            (
                PI_ACP,
                PI,
                NPM,
                hook_check("pi-extension", "pi", pi_hook.HOOK.state),
                extension_loaded(
                    "pi-extension-loaded", "pi", self.process_signature, pi_hook.HOOK.path
                ),
                route,
                skill_file,
                channel("pi-channel", "pi", pi_hook.HOOK.state),
                folder("pi-sessions", self.files.root, Fix("nothing to do if you do not use pi")),
                Check(
                    "pi-format",
                    "file",
                    FORMAT_FIX,
                    lambda paths: pi_format.session_version(os.path.expanduser(SESSIONS_ROOT)),
                ),
            ),
            (
                CREATE,
                Feature(
                    "pi-liveness",
                    "See pi sessions hage did not start as live",
                    "optional",
                    "pi",
                    "a pi session started outside hage is never seen live",
                    (needs("pi-extension"),),
                ),
                Feature(
                    "pi-extension-current",
                    "Old pi processes run the current hage extension",
                    "optional",
                    "pi",
                    "a pi process started before the update keeps the hage extension from before it",
                    (needs("pi-extension-loaded"),),
                ),
                Feature(
                    "pi-discover",
                    "Discover pi sessions",
                    "optional",
                    "pi",
                    "hage finds no pi sessions",
                    (needs("pi-sessions"),),
                ),
                Feature(
                    "pi-standing",
                    "Standing text from extensions in pi sessions",
                    "optional",
                    "pi",
                    STANDING_LOSS,
                    (needs("pi-extension"),),
                ),
                terminal,
                skill,
                Feature(
                    "pi-question",
                    "hage's question tool reaches you in pi sessions hage starts",
                    "optional",
                    "pi",
                    QUESTION_LOSS,
                    (needs("pi-extension"),),
                ),
                Feature(
                    "pi-live-delivery",
                    "Agent messages into a live pi session",
                    "optional",
                    "pi",
                    LIVE_DELIVERY_LOSS.format(agent="pi"),
                    (needs("pi-extension"), needs("pi-channel")),
                ),
                Feature(
                    "pi-acp-pin",
                    f"pi-acp is the pinned version {PI_ACP_VERSION}",
                    "optional",
                    "pi",
                    "pi sessions run on a pi-acp that hage was not tested with",
                    (needs("pi-acp", at_least=PI_ACP_PIN, at_most=PI_ACP_PIN),),
                ),
                Feature(
                    "pi-format",
                    "Read pi sessions in a tested format",
                    "optional",
                    "pi",
                    FORMAT_LOSS,
                    (needs("pi-format"),),
                    show_found=True,
                ),
                PI_ACP_UPGRADE,
            ),
        )

    # -- control: pi-acp ------------------------------------------------------

    async def model_catalog(self) -> ModelCatalog:
        return await pi_models.catalog(self._pi)

    def companion_plan(self) -> str | None:
        """pi-acp, when npm installed it and its version differs from the pin."""
        command = shutil.which("pi-acp")
        installed = _npm_version("pi-acp")(command) if command else None
        if installed in (None, PI_ACP_VERSION):
            return None
        return f"pi-acp {installed} -> {PI_ACP_VERSION}"

    def upgrade_companion(self) -> str | None:
        plan = self.companion_plan()
        if plan is None:
            return None
        subprocess.run(
            ["npm", "install", "-g", f"pi-acp@{PI_ACP_VERSION}"],
            check=True,
            capture_output=True,
            timeout=NPM_LIMIT,
        )
        return f"upgraded {plan}"

    def probe(self) -> None:
        for check, command in ((PI_ACP, self._command), (PI, self._pi)):
            missing = (
                not os.path.exists(command)
                if os.path.sep in command
                else shutil.which(command) is None
            )
            if missing:
                raise OperationUnavailable(not_found(CREATE, check, command))
        if self._version_checked:
            return
        version = pi_version(self._pi)
        if version is not None and version < PI_MIN_VERSION:
            raise OperationUnavailable(
                f"pi {'.'.join(map(str, version))} is too old for pi-acp, which needs"
                f" {'.'.join(map(str, PI_MIN_VERSION))} or later. Upgrade it with"
                f" `{PI.fix.commands[0]}`"
            )
        self._version_checked = True

    def _pi_command(self, gate_on: bool) -> str:
        """pi-acp runs this with `--mode rpc ...` and no shell, so the gate needs a script.
        Its folder is named by the pi path and the gate, so a pi-acp that runs keeps its
        script when either changes."""
        if not gate_on:
            return self._pi
        body = GATE_EXTENSION.read_bytes()
        key = hashlib.sha256(self._pi.encode() + b"\0" + body).hexdigest()[:16]
        folder = (self.hage_home or Paths.resolve().home) / "pi" / key
        gate, script = folder / GATE_EXTENSION.name, folder / "pi"
        if not (gate.exists() and script.exists()):
            folder.mkdir(parents=True, exist_ok=True)
            _write_atomic(gate, body, 0o600)
            line = f'#!/bin/sh\nexec {shlex.quote(self._pi)} -e {shlex.quote(str(gate))} "$@"\n'
            _write_atomic(script, line.encode(), 0o700)
        return str(script)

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
    ) -> PiSession:
        self.probe()
        gate_on = _resolve(mode)
        stack = AsyncExitStack()
        try:
            conn, proc, _client, updates = await self._connect(
                stack, cwd, gate_on, on_update, on_permission, standing, hage_session_id
            )
            created = await conn.new_session(cwd=cwd)
            self._models.reply(created, new=True, on_update=on_update)
            meta = (getattr(created, "field_meta", None) or {}).get("piAcp") or {}
            updates.startup = meta.get("startupInfo") or ""
            session = PiSession(
                conn,
                proc,
                created.session_id,
                self.session_capabilities("created"),
                stack,
                updates,
                mode or DEFAULT_MODE,
            )
            await _state_the_config(session, config)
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
    ) -> PiSession:
        """`session/load`, in the session header's cwd: pi-acp takes any cwd, and pi's tools
        would then run in it (measured)."""
        self.probe()
        gate_on = _resolve(mode)
        path = transcript_of(agent_session_id)
        cwd = (omp_identity(path)[1] if path else None) or cwd
        stack = AsyncExitStack()
        try:
            conn, proc, client, updates = await self._connect(
                stack, cwd, gate_on, on_update, on_permission, standing, hage_session_id
            )
            updates.keep_replay = replay
            client.replaying = True
            try:
                attached = await conn.load_session(cwd=cwd, session_id=agent_session_id)
            except Exception as exc:
                raise OperationUnavailable(
                    f"agent could not resume session {agent_session_id}: {acp_error_text(exc)}"
                ) from exc
            finally:
                client.replaying = False
            self._models.reply(attached, on_update=on_update)
            session = PiSession(
                conn,
                proc,
                agent_session_id,
                self.session_capabilities("created"),
                stack,
                updates,
                mode or DEFAULT_MODE,
            )
            await _state_the_config(session, config)
            return session
        except BaseException:
            await stack.aclose()
            raise

    async def fork_session(self, **kwargs: object) -> object:
        raise UnsupportedOperation("pi-acp has no fork; a child of a pi session starts blank")

    async def _connect(
        self,
        stack: AsyncExitStack,
        cwd: str,
        gate_on: bool,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
        standing: str | None = None,
        hage_session_id: str | None = None,
    ) -> tuple[Any, Any, AcpClient, PiUpdates]:
        updates = PiUpdates(self._models.watch(on_update))
        client = AcpClient(updates, on_permission, annotate=lambda _sid, p: name_the_call(p))
        env = {
            "PI_ACP_PI_COMMAND": await asyncio.to_thread(self._pi_command, gate_on),
            **created_env(standing),
            **self.session_id_env(hage_session_id),
        }
        if os.environ.get("PI_CODING_AGENT_DIR"):
            env["PI_CODING_AGENT_DIR"] = os.environ["PI_CODING_AGENT_DIR"]
        conn, proc = await spawn(stack, client, self._command, cwd=cwd, env=env)
        response = await conn.initialize(
            protocol_version=ACP_PROTOCOL_VERSION,
            client_capabilities=CLIENT_CAPABILITIES,
            client_info=CLIENT_INFO,
        )
        found = getattr(getattr(response, "agent_info", None), "version", None)
        if found and found != PI_ACP_VERSION:
            log.warning("pi-acp %s is not the measured %s", found, PI_ACP_VERSION)
        return conn, proc, client, updates


async def _state_the_config(session: PiSession, config: dict[str, str] | None) -> None:
    """pi-acp offers the efforts of the current model, so the model goes first."""
    for key, value in sorted((config or {}).items(), key=lambda kv: kv[0] != "model"):
        await session.set_config_option(key, value)


def pi_version(command: str) -> tuple[int, ...] | None:
    try:
        out = subprocess.run(
            [command, "--version"], capture_output=True, text=True, timeout=PROBE_TIMEOUT
        ).stdout
    except OSError, subprocess.SubprocessError:
        return None
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(n) for n in found.groups()) if found else None
