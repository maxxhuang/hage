"""The `cursor` (Cursor's `cursor-agent`) adapter: the read path (#787), the control path (#789).

Measured on cursor-agent 2026.11.22-e9042b2 (`docs/research/cursor-column.md`,
`docs/research/cursor-acp.md`). What differs from the other agents:

- **Two files per chat.** The full chat is `chats/<md5(cwd)>/<chat-id>/store.db`, read in place
  (`store.py`). The transcript `projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl` is
  the fallback when the store fails its guard (`transcripts.py`), and it is what rows point at.
- **ACP sessions are a third store.** A session hage creates is `acp-sessions/<id>/store.db` in
  hage's Cursor config folder. It has no CLI chat: `cursor-agent --resume <id>` would start an
  empty one, so such a session has no terminal command.
- **The process holds the store.** A live chat is the `store.db` a `cursor-agent` process holds;
  the chat id comes from that file's path, never from argv (`/fork` moves the process).
- **No fork.** `session/fork` is not there (`-32601`).
- **Its own config folder.** hage starts `cursor-agent acp` with `CURSOR_CONFIG_DIR` set to
  `<hage home>/cursor/config`: `--model` writes that folder's `cli-config.json` (measured), never
  the user's `~/.cursor`.
- **The hook** (`hook.py`, #788) reports tool events and the standing text, and never decides.
"""

from __future__ import annotations

import asyncio
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from hage.agent_api import (
    ACP_PROTOCOL_VERSION,
    CLIENT_CAPABILITIES,
    CLIENT_INFO,
    FORMAT_LOSS,
    STARTED_ENV,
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
    PaneStart,
    PermissionGate,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    SessionModels,
    UpdateSink,
    agent_skill,
    binary,
    conversation_on_disk,
    dead_hooks,
    default_home,
    flag_value,
    folder,
    format_marker,
    levels,
    needs,
    not_found,
    read_only,
    spawn,
    subagent_jobs,
    terminal_standing,
    with_subagents,
)
from hage.agent_api import (
    hook as hook_check,
)

from . import branch as cursor_branch
from . import hook as cursor_hook
from . import jobs as cursor_jobs
from . import models as cursor_models
from . import plan as cursor_plan
from . import processes as cursor_processes
from . import session as cursor_session
from . import skills as cursor_skills
from . import store as cursor_store
from . import subagents as cursor_subagents
from .hook import CursorHook
from .processes import VERSIONS_INDEX
from .store import StoreFormatError
from .transcripts import (
    RECORD_UPDATES,
    TESTED_SHAPE,
    cursor_records,
    cursor_updates,
    first_shape,
    store_record,
)

# The end of a transcript: the last record is its `turn_ended`, read from this many bytes.
TRANSCRIPT_TAIL = 4096
# A spawn whose `initialize` is not answered in this long is refused, with cursor's stderr.
SPAWN_WAIT = 20.0
# The model list a spawn is checked against is kept this long (one `--list-models` run).
MODEL_LIST_TTL = 300.0
# The flags of a pane start for each hage mode (`--force` is the gate off, as `--yolo`).
PANE_MODE_FLAGS = {
    "default": (),
    cursor_session.PLAN: ("--plan",),
    "auto": ("--force",),
    "bypassPermissions": ("--force",),
}
PANE_FORCE_FLAGS = ("--force", "-f", "--yolo")
HERDR_INTEGRATION = "herdr-cursor-integration"

log = logging.getLogger(__name__)

HOME = "~/.cursor"
STORE_FILES = "*/chats/*/*/store.db"
HEADLESS = ("-p", "--print")
PERSIST = "--cursor-persist-restore"
CONFIG_IN_HOME = ("cursor", "config")
ACP_PROBE_TIMEOUT = 15.0
HERDR_STATUS_TIMEOUT = 10.0
# `herdr integration status` names an installed hook older than this Herdr's: `outdated (vN < vM)`.
OUTDATED_HOOK = re.compile(r"outdated \(v(\d+) < v(\d+)\)")
UNGATED_NOTE = "cursor-agent runs every tool call with no ask (its --force)"
GATED_NOTE = (
    "cursor-agent asks only for what its allowlist does not cover: a shell command, a write"
    " outside the folder, a web fetch, an MCP call or a delete. A write inside the folder runs"
    " with no ask"
)


def chats_root() -> str:
    """Where chats live: `$CURSOR_CONFIG_DIR`, else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`."""
    config = os.environ.get("CURSOR_CONFIG_DIR")
    if not config and os.environ.get("XDG_CONFIG_HOME"):
        config = os.path.join(os.environ["XDG_CONFIG_HOME"], "cursor")
    return os.path.join(os.path.expanduser(config or HOME), "chats")


def projects_root() -> str:
    """Where transcripts live: `$CURSOR_DATA_DIR`, else `~/.cursor`."""
    data = os.environ.get("CURSOR_DATA_DIR")
    return os.path.join(os.path.expanduser(data or HOME), "projects")


@dataclass(frozen=True)
class CursorSignature(ProcessSignature):
    """Any node that runs cursor-agent's `index.js`: the TUI, a headless run, a persist agent.
    The worker server runs the same script and holds no chat, so it is left out."""

    def matches(self, handle: ProcessHandle) -> bool:
        return "worker-server" not in handle.argv and any(
            fnmatch(word, VERSIONS_INDEX) for word in handle.argv[:6]
        )


def process_files_found(platform: str) -> Found:
    """cursor-agent's process files: on Linux its exe, cwd and fds are unreadable even for root,
    so `lsof` lists them as NOFD and a held store.db is never seen."""
    looked_for = "cursor-agent's process files (/proc or lsof on the held store.db)"
    if platform == "linux":
        return Found(
            "broken",
            looked_for,
            reason="NOFD: cursor-agent's files are unreadable, so a running chat is not matched",
        )
    return Found("ok", looked_for, "readable")


CURSOR = binary(
    "cursor-agent",
    Fix(
        "install cursor-agent (its `agent` command is the same binary)",
        ("curl https://cursor.com/install -fsS | bash",),
        override="HAGE_CURSOR",
    ),
)
READ = Feature(
    "cursor-read",
    "See cursor-agent sessions",
    "optional",
    "cursor",
    "hage cannot see the chats cursor-agent keeps in its projects folder",
    (needs("cursor-projects"),),
)
# The store states, best first: the doctor shows the worst of the stores it examines.
STORE_STATES = ("ok", "unknown", "broken")
STORE_FEATURE = Feature(
    "cursor-store",
    "Read full cursor-agent chats",
    "optional",
    "cursor",
    "tool results, call ids and times are missing: hage shows the lossy transcript",
    (needs("cursor-store"),),
)
RESUME = Feature(
    "cursor-resume",
    "Reopen cursor-agent sessions",
    "optional",
    "cursor",
    "Open shows no command to reopen a cursor-agent session",
    (needs("cursor-agent"),),
)
CREATE = Feature(
    "cursor-create",
    "Create, prompt and resume cursor-agent sessions",
    "required",
    "cursor",
    "you cannot create or resume cursor-agent sessions",
    (needs("cursor-agent"), needs("cursor-acp"), needs("cursor-login")),
)
STANDING = Feature(
    "cursor-standing",
    "Standing text from extensions in cursor-agent sessions hage starts",
    "optional",
    "cursor",
    "a cursor-agent session hage resumes gets no standing text from extensions; a new one's first"
    " prompt carries it",
    (needs("cursor-acp"),),
)
HERDR_JOIN = Feature(
    "cursor-herdr-join",
    "Focus in Herdr finds a cursor-agent chat that starts in a Herdr pane",
    "optional",
    "herdr",
    "Focus in Herdr cannot find a cursor-agent chat that starts in a Herdr pane",
    (needs("herdr"), needs(HERDR_INTEGRATION)),
)
PROCESS_FILES = "cursor-process-files"


def _newest(paths: list[str]) -> str | None:
    return max(paths, key=cursor_store.mtime, default=None)


def _first_record(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            record = json.loads(fh.readline())
    except OSError, ValueError:
        return {}
    return record if isinstance(record, dict) else {}


LIVE = Feature(
    "cursor-live",
    "See which cursor-agent sessions are running",
    "optional",
    "cursor",
    "a running cursor-agent session shows as not live, since hage cannot match it to its process",
    (needs(PROCESS_FILES),),
)
FOLDER_READER = "cursor-process-folder"
PROCESS_CLEANUP = Feature(
    "cursor-process-cleanup",
    "End the processes a stopped or dead cursor-agent session left",
    "optional",
    "cursor",
    "a cursor worker that its chat left stays running until you end it by hand",
    (needs("ps"), needs(FOLDER_READER)),
)
STORE_KEY = cursor_store.STORE_KEY


def _subagent_transcripts(path: str) -> list[str]:
    """A parent transcript's subagents' transcripts: they show activity of the session (#791)."""
    return glob.glob(os.path.join(glob.escape(os.path.dirname(path)), "subagents", "*.jsonl"))


def _turn_end(transcript: str | None) -> dict[str, Any] | None:
    """The transcript's last record when it is a `turn_ended`: the transcript keeps that line for
    the last turn only, so it ends the store's last turn (#807). None while a turn runs."""
    if transcript is None:
        return None
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - TRANSCRIPT_TAIL))
            lines = fh.read().splitlines()
    except OSError:
        return None
    try:
        record = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    return record if isinstance(record, dict) and record.get("type") == "turn_ended" else None


class CursorAdapter(AgentAdapter):
    agent_type = "cursor"
    command_keys, cwd_keys = ("command",), ("working_directory", "cwd")
    records_reader = staticmethod(cursor_records)
    # A message after a tool result is a steer by position: cursor marks none (#787).
    steers_by_position = True
    # A prompt into a running turn waits behind it (`session.py`), as codex's queue.
    send_during_turn = "queue"
    process_signature = CursorSignature(
        names=("cursor-agent", "agent"),
        interpreters=("node",),
        live_files=(STORE_FILES,),
    )
    session_env = "CURSOR_CONVERSATION_ID"
    driven_session_env = True
    terminal_session_env = True
    # `session/new` takes no text and `sessionStart` does not fire under ACP (#782): the text
    # goes with the first prompt of a created session (#808). agy has no route at all.
    standing_route = "first-prompt"
    herdr_join_field = "agentSessionId"
    pane_prompt_waits_for_session = True
    default_mode = cursor_session.DEFAULT_MODE
    modes = tuple(cursor_session.MODES)
    # The acp exits 2.15 to 2.23 s after its stop and may write its store until then
    # (measured, #1048).
    resume_linger = 2.5
    glyph, brand, icon = "▲", "#000000", "icon.svg"
    ask_surfaces = (
        AskSurface(
            "A",
            "created",
            "the ACP gate's reply; a cancel or a turn's end closes it, a late answer is refused;"
            " a plan approval is a Question on the same channel",
            when="modes with the gate: default, plan",
        ),
        AskSurface(
            "N",
            "created",
            "none: cursor-agent runs every call with no ask",
            when="modes auto and bypassPermissions (--force)",
        ),
        AskSurface(
            "N",
            "foreign",
            "none: hage's hook never asks (a Cursor hook cannot approve); its own dialog"
            " answers in its terminal",
            when="always",
        ),
    )
    hook = CursorHook()

    def __init__(
        self,
        chats: str | None = None,
        projects: str | None = None,
        *,
        command: str | None = None,
        config: str | None = None,
        acp: str | None = None,
        seen: ModelsSeen | None = None,
    ) -> None:
        self._chats = chats
        self._projects = projects
        self._command = command
        self._config = config
        self._acp = acp
        self._titles: dict[str, tuple[tuple[Any, ...], str | None]] = {}
        self._guards: dict[str, tuple[str, str | None]] = {}
        self._positions: dict[str, tuple[tuple[str, str], int | None]] = {}
        self._warned: set[str] = set()
        self._models = SessionModels(self.agent_type, seen)
        self._listed: tuple[float, frozenset[str]] | None = None
        self._processes = cursor_processes.Reaper(self._process_file)

    # -- roots and files ---------------------------------------------------------------

    @property
    def chats(self) -> str:
        return self._chats or chats_root()

    @property
    def projects(self) -> str:
        return self._projects or projects_root()

    @property
    def command(self) -> str:
        return self._command or os.environ.get("HAGE_CURSOR") or "cursor-agent"

    @property
    def config_dir(self) -> str:
        """hage's own Cursor config folder: its `cli-config.json` and its ACP sessions."""
        if self._config:
            return self._config
        return os.path.join(str(self.hage_home or default_home()), *CONFIG_IN_HOME)

    def _process_file(self) -> Path:
        return Path(self.config_dir) / "processes.json"

    @property
    def acp_sessions(self) -> str:
        return self._acp or os.path.join(self.config_dir, "acp-sessions")

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=self.projects,
            depth=3,
            identity=self._identity,
            normalize=cursor_updates,
            pattern="*.jsonl",
            subagent=lambda path: "subagents" in Path(path).parts,
            companions=_subagent_transcripts,
        )

    def _identity(self, path: str) -> tuple[str | None, str | None]:
        chat = os.path.basename(os.path.dirname(path))
        return chat, cursor_store.chat_cwd(self.chats, chat)

    def _store(self, chat: str) -> str | None:
        return cursor_store.store_path(self.chats, chat) or self._acp_store(chat)

    def _acp_store(self, chat: str) -> str | None:
        path = os.path.join(self.acp_sessions, chat, cursor_store.STORE)
        return path if os.path.isfile(path) else None

    def transcript_for(self, agent_session_id: str) -> str | None:
        found = glob.glob(
            os.path.join(
                glob.escape(self.projects),
                "*",
                "agent-transcripts",
                glob.escape(agent_session_id),
                f"{glob.escape(agent_session_id)}.jsonl",
            )
        )
        return found[0] if found else None

    # -- the agent's own commands and contract -----------------------------------------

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
        )

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    def gate(self, mode: str | None) -> Gate:
        """A foreign session has no mode and no gate hage can see; a driven one has its mode."""
        if mode is None:
            return Gate(
                coverage="unobserved",
                note="hage does not drive this cursor-agent session; its own dialog decides",
            )
        _, gate_on = cursor_session.resolve_mode(mode)
        if not gate_on:
            return Gate(coverage="none", note=UNGATED_NOTE)
        return Gate(coverage="partial", note=GATED_NOTE)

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
    ) -> cursor_session.CursorSession:
        async def attach(conn: Any, client: cursor_session.CursorClient) -> tuple[str, Any]:
            created = await _answered(client, conn.new_session(cwd=cwd), "session/new")
            return created.session_id, created

        return await self._open(
            cwd,
            mode,
            config,
            hage_session_id,
            on_update,
            on_permission,
            attach,
            keep_replay=True,
            new=True,
            standing=standing,
        )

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
    ) -> cursor_session.CursorSession:
        """A new process that loads the chat. `session/load` replays the history before it
        replies; the replay is kept only when asked."""

        async def attach(conn: Any, client: cursor_session.CursorClient) -> tuple[str, Any]:
            attached = await _answered(
                client, conn.load_session(cwd=cwd, session_id=agent_session_id), "session/load"
            )
            return agent_session_id, attached

        return await self._open(
            cwd,
            mode,
            config,
            hage_session_id,
            on_update,
            on_permission,
            attach,
            keep_replay=replay,
            new=False,
            standing=None,
        )

    async def _open(
        self,
        cwd: str,
        mode: str | None,
        config: Mapping[str, str] | None,
        hage_session_id: str | None,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
        attach: Callable[[Any, cursor_session.CursorClient], Awaitable[tuple[str, Any]]],
        *,
        keep_replay: bool,
        new: bool,
        standing: str | None,
    ) -> cursor_session.CursorSession:
        """Starts the process, attaches the chat with `attach`, and sets the settings it starts
        with. A failure ends the process."""
        self.probe()
        launch = cursor_session.launch(cwd, mode, config, hage_session_id)
        if new:  # a resume sends its model as typed; cursor refuses an unknown one at session/load
            await self._check_model(launch.config)
        stack = AsyncExitStack()
        try:
            tree = cursor_processes.Tree(self._processes, stack, launch.cwd)
            link, client, frames = await self._connect(
                stack, tree, launch, on_update, on_permission, keep_replay
            )
            agent_session_id, reply = await attach(link.conn, client)
            await tree.record()
            session = self._session(
                link, launch, agent_session_id, on_update, frames, new=new, standing=standing
            )
            session.learn(reply)
            await self._state_the_settings(session, launch)
            return session
        except BaseException:
            await stack.aclose()
            raise

    def _session(
        self,
        link: cursor_session.Link,
        launch: cursor_session.Launch,
        agent_session_id: str,
        on_update: UpdateSink,
        frames: cursor_session.Frames,
        new: bool = False,
        standing: str | None = None,
    ) -> cursor_session.CursorSession:
        def report(reply: Any) -> None:
            self._models.reply(reply, new=new, on_update=on_update)

        return cursor_session.CursorSession(
            link,
            agent_session_id,
            self.session_capabilities("created"),
            launch,
            report,
            standing=standing,
            frames=frames,
        )

    async def model_catalog(self) -> ModelCatalog:
        return await cursor_models.catalog(self.command, self.config_dir)

    async def check_create(self, config: Mapping[str, str] | None) -> None:
        await self._check_model(config)

    async def _check_model(self, config: Mapping[str, str] | None) -> None:
        """Refuses a model the list does not name, before the spawn. A parameterised id is checked
        by its base id; a parameter cursor refuses comes back as the spawn's error."""
        model = (config or {}).get("model")
        if not model:
            return
        ids = await self._model_ids()
        if ids is not None and model.split("[", 1)[0] not in ids:
            raise OperationUnavailable(
                f"cursor-agent has no model {model!r}; `cursor-agent --list-models` lists them"
            )

    async def _model_ids(self) -> frozenset[str] | None:
        """The listed ids, for `MODEL_LIST_TTL`. None when the list cannot be read: the spawn
        then runs unchecked, and its deadline reports a model cursor refuses."""
        now = time.monotonic()
        if self._listed is not None and now - self._listed[0] < MODEL_LIST_TTL:
            return self._listed[1]
        try:
            catalog = await self.model_catalog()
        except OperationUnavailable as exc:
            log.warning("cursor-agent's model list is not read: %s", exc.reason)
            return None
        ids = frozenset(model.id for model in catalog.models)
        if not ids:
            return None
        self._listed = (now, ids)
        return ids

    async def _connect(
        self,
        stack: AsyncExitStack,
        tree: cursor_processes.Tree,
        launch: cursor_session.Launch,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
        keep_replay: bool,
    ) -> tuple[cursor_session.Link, cursor_session.CursorClient, cursor_session.Frames]:
        frames = cursor_session.Frames(self._models.watch(on_update), keep_replay)
        client = cursor_session.CursorClient(frames.sink, on_permission)
        command = cursor_session.argv(self.command, launch.gate_on, launch.config.get("model"))
        env = {
            **os.environ,
            **self.session_id_env(launch.hage_session_id),
            STARTED_ENV: "1",
            "CURSOR_CONFIG_DIR": self.config_dir,
        }
        conn, proc = await spawn(
            stack, client, *command, cwd=launch.cwd, env=env, intercept=client.intercept
        )
        await tree.spawned(proc)
        stderr = asyncio.create_task(client.watch_stderr(proc))
        stack.callback(stderr.cancel)
        await _answered(
            client,
            conn.initialize(
                protocol_version=ACP_PROTOCOL_VERSION,
                client_capabilities=CLIENT_CAPABILITIES.model_copy(
                    update={"field_meta": {"parameterizedModelPicker": True}}
                ),
                client_info=CLIENT_INFO,
            ),
            "initialize",
        )
        return cursor_session.Link(conn, proc, stack), client, frames

    async def _state_the_settings(
        self, session: cursor_session.CursorSession, launch: cursor_session.Launch
    ) -> None:
        """The model went on argv; the effort is ACP's thought-level option, set live. The
        plan mode is a session mode, set after the start."""
        if launch.mode == "plan":
            await session.set_mode(launch.mode)
        effort = launch.config.get("effort")
        if effort:
            await session.set_config_option("effort", effort)

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        return conversation_on_disk(transcript_path, self._conversation, agent_session_id)

    def _conversation(self, agent_session_id: str) -> str | None:
        return self._store(agent_session_id) or self.transcript_for(agent_session_id)

    def read_path_for(self, agent_session_id: str) -> str | None:
        """The chat's store: a created chat has no transcript, and its store is its whole record."""
        return self._store(agent_session_id)

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """`cursor-agent --resume` finds only CLI chats: for an ACP session it starts an empty
        one (measured, #782), so an ACP session has no terminal command."""
        chat = row["agentSessionId"]
        if self._acp_store(chat) is not None:
            return None
        if not self.has_conversation(chat, row.get("transcript")):
            return None
        return ["cursor-agent", f"--resume={chat}"]

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart:
        """A new chat takes its id from Herdr's cursor integration at start. A model or effort is
        refused for a new chat: cursor-agent's `--model` also sets the user's default model. A
        resumed chat keeps its own. `read_dirs` is not passed: `--add-dir` changed no outcome."""
        if resume is None and any((config or {}).values()):
            raise OperationUnavailable(
                "a cursor-agent pane takes no model or effort: its --model changes the default"
                " model of the user's Cursor"
            )
        name = mode or cursor_session.DEFAULT_MODE
        if name not in PANE_MODE_FLAGS:
            raise OperationUnavailable(
                f"cursor-agent has no mode {name!r} in a pane; it offers: {', '.join(PANE_MODE_FLAGS)}"
            )
        session = [f"--resume={resume}"] if resume else []
        return PaneStart(
            argv=[
                "cursor-agent",
                *session,
                *PANE_MODE_FLAGS[name],
                *([prompt] if prompt else []),
            ],
            agent_session_id=resume,
            mode=name,
        )

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        """No flag is the default mode, the gate on: the mode a pane with no flag runs in."""
        if "--plan" in argv or flag_value(argv, "--mode") == cursor_session.PLAN:
            return cursor_session.PLAN
        if any(word in PANE_FORCE_FLAGS for word in argv):
            return "auto"
        return "default"

    def probe(self) -> None:
        command = self.command
        missing = (
            not os.path.exists(command) if os.path.sep in command else shutil.which(command) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, CURSOR, command))

    async def sweep_processes(self) -> None:
        """The daemon's timer: records the workers of live driven sessions, and ends each
        worker that no cursor-agent in its folder uses (#888)."""
        await self._processes.sweep()

    # -- discovery and processes -------------------------------------------------------

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        """One row per chat id: a copy in another folder keeps the id (#787 fact 5), so the
        newest transcript wins."""
        newest: dict[str, Discovered] = {}
        for found in self.files.enumerate(since):
            kept = newest.get(found.agent_session_id)
            if kept is None or found.last_activity_at > kept.last_activity_at:
                newest[found.agent_session_id] = found
        return list(newest.values())

    def inventory_sessions(self) -> Iterable[Discovered]:
        return self.files.inventory()

    def inventory_label(self, found: Discovered) -> dict[str, str | None]:
        return self.files.inventory_label(found, self.reported_title)

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return next(iter(self.recognize_processes(handle)), None)

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        """A process holds the `store.db` of each chat it runs: a chat folder with a
        `meta.json`. A store with no `meta.json` is a subagent's, run in its parent's process."""
        if not self.process_signature.matches(handle):
            return []
        headless = any(word in HEADLESS for word in handle.argv[:8])
        persist = PERSIST in handle.argv
        terminal = "none" if persist or headless else "own"
        found = []
        chats = os.path.realpath(self.chats)
        for path in handle.open_files:
            if not fnmatch(path, STORE_FILES) or os.path.basename(path) != cursor_store.STORE:
                continue
            chat_dir = os.path.dirname(path)
            if os.path.realpath(os.path.dirname(os.path.dirname(chat_dir))) != chats:
                continue
            if not os.path.isfile(os.path.join(chat_dir, "meta.json")):
                continue
            chat = os.path.basename(chat_dir)
            transcript = self.transcript_for(chat)
            found.append(
                Discovered(
                    agent_session_id=chat,
                    path=transcript,
                    cwd=cursor_store.chat_cwd(self.chats, chat) or "",
                    last_activity_at=self._activity(transcript, path),
                    pid=handle.pid,
                    terminal=terminal,
                )
            )
        return found

    def _activity(self, transcript: str | None, store: str) -> float:
        stamp = max(os.stat(store).st_mtime, 0.0)
        if transcript and os.path.exists(transcript):
            stamp = max(stamp, self.files.wrote(transcript))
        return stamp

    def reported_title(self, agent_session_id: str) -> str | None:
        """`meta.json` `title`, read again only when that file changes (the fleet polls it)."""
        meta_files = glob.glob(
            os.path.join(glob.escape(self.chats), "*", glob.escape(agent_session_id), "meta.json")
        )
        key = tuple(
            (path, st.st_mtime_ns, st.st_size)
            for path in sorted(meta_files)
            if (st := _stat(path)) is not None
        )
        cached = self._titles.get(agent_session_id)
        if cached and cached[0] == key:
            return cached[1]
        meta = cursor_store.chat_meta(self.chats, agent_session_id)
        title = meta.get("title") if meta else None
        title = title.strip() if isinstance(title, str) and title.strip() else None
        self._titles[agent_session_id] = (key, title)
        return title

    # -- reading -----------------------------------------------------------------------

    def read_session(
        self, path: str, cursor: Cursor | None, budget: int | None = None
    ) -> ReadResult:
        chat = os.path.basename(os.path.dirname(path))
        store = self._store(chat)
        if store is not None:
            try:
                return self._read_store(store, chat, path, cursor, budget)
            except StoreFormatError as exc:
                self._store_failed(path, chat, exc)
        if cursor is not None and cursor.head_hash.startswith(STORE_KEY):
            return replace(self.files.read(path, None, budget), reset=True)
        return self.files.read(path, cursor, budget)

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        chat = os.path.basename(os.path.dirname(path))
        store = self._store(chat)
        if store is not None:
            try:
                return self._read_store(store, chat, path, None)
            except StoreFormatError as exc:
                self._store_failed(path, chat, exc)
        return self.files.read_tail(path, budget)

    def _store_failed(self, path: str, chat: str, exc: StoreFormatError) -> None:
        """The store fails its guard: a transcript is read in its place. A store-only path
        (`read_path_for`) has no transcript, so it is refused."""
        if os.path.basename(path) == cursor_store.STORE:
            raise OperationUnavailable(f"cursor chat {chat}: its store cannot be read ({exc})")
        self._warn(chat, exc)

    def _read_store(
        self,
        store: str,
        chat: str,
        path: str,
        cursor: Cursor | None,
        budget: int | None = None,
    ) -> ReadResult:
        """The updates changed since `cursor`, within `budget` bytes: the open turn is read again,
        and `seen` holds what was sent, so an unchanged update is not sent twice."""
        store_only = os.path.basename(path) == cursor_store.STORE
        transcript = None if store_only or not os.path.exists(path) else path
        key = cursor_store.store_cursor(store, transcript)
        activity = self._activity(transcript, store)
        if cursor is not None and cursor.head_hash == key.head_hash and not cursor.more:
            return ReadResult(updates=[], cursor=cursor, read_at=time.time(), activity_at=activity)
        mark, seen, summary = (
            (cursor.mark, cursor.seen, cursor.summary_digest) if cursor else (0, {}, "")
        )
        every = cursor_store.chat_updates(store, chat, _turn_end(transcript))
        news = [u for u in every if _is_new(u, mark, seen, summary)]
        taken, size = [], 0
        for u in news:
            if budget is not None:
                if taken and size >= budget:
                    break
                size += len(json.dumps(u))
            taken.append(u)
        truncated = len(taken) < len(news)
        pending = {_offset(u) for u in news[len(taken) :] if not _is_compaction(u)}
        sent = [u for u in taken if _is_compaction(u)]
        next_mark = mark if truncated else _turn_base(every)
        resume = replace(
            key,
            mark=next_mark,
            seen={
                str(_offset(u)): _digest(u)
                for u in every
                if not _is_compaction(u) and _offset(u) >= next_mark and _offset(u) not in pending
            },
            summary_digest=_summary_digest(sent[-1]) if sent else summary,
            more=truncated,
        )
        return ReadResult(
            updates=taken,
            cursor=resume,
            read_at=time.time(),
            activity_at=activity,
            reset=cursor is not None and not cursor.head_hash.startswith(STORE_KEY),
            truncated=truncated,
        )

    def _warn(self, chat: str, exc: Exception) -> None:
        """One line per daemon run and chat: the store moved past what the reader knows."""
        if chat not in self._warned:
            self._warned.add(chat)
            log.warning("cursor chat %s: reading its transcript instead (%s)", chat, exc)

    def latest_compaction(self, path: str) -> Cursor | None:
        """The summary's update offset. A store keeps one summary, after the turn it archives.
        A JSONL chat has no compaction record, so None."""

        def latest(store: str, chat: str) -> Cursor | None:
            updates = cursor_store.chat_updates(store, chat)
            offset = next(
                (_offset(u) for u in reversed(updates) if _is_compaction(u)),
                None,
            )
            return None if offset is None else Cursor(offset=offset)

        return self._on_store(path, latest)

    def journal_position(self, path: str) -> int | None:
        """The next turn's offset in the store that `read_session` reads for `path`, or None
        when that read is of the transcript (no store, or a store that fails its guard). Read
        again only when the store changed: a turn start and end ask on the daemon's loop."""
        chat = os.path.basename(os.path.dirname(path))
        store = self._store(chat)
        if store is None:
            return None
        key = (store, cursor_store.store_cursor(store).head_hash)
        held = self._positions.get(chat)
        if held and held[0] == key:
            return held[1]
        value = self._on_store(path, cursor_store.next_turn_offset)
        self._positions[chat] = (key, value)
        return value

    def _on_store(self, path: str, read: Callable[[str, str], Any]) -> Any:
        """`read(store, chat)` for the store of the chat at `path`; None when there is no store,
        and None with a warning when the store fails its guard."""
        chat = os.path.basename(os.path.dirname(path))
        store = self._store(chat)
        if store is None:
            return None
        try:
            return read(store, chat)
        except StoreFormatError as exc:
            self._warn(chat, exc)
            return None

    def journal_turn_end(self, start: int) -> int:
        """A turn's end is the next turn's start: a store's turns are TURN_SPAN apart."""
        return start + cursor_store.TURN_SPAN

    def journal_legacy(self, size: int) -> bool:
        """A store's positions are whole turn spans; any other size is a byte count (#868)."""
        return size % cursor_store.TURN_SPAN != 0

    def fidelity(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> str | None:
        """`reduced` when hage reads the transcript in place of the chat: no store (the transcript
        only), or a store that fails its guard (#807). The guard reads the whole chat, so it runs
        again only when the store changed."""
        chat = self._chat(transcript_path, agent_session_id)
        store = self._store(chat) if chat else None
        if store is None:
            transcript = transcript_path or (self.transcript_for(chat) if chat else None)
            return "reduced" if transcript and os.path.isfile(transcript) else None
        key = cursor_store.store_cursor(store).head_hash
        kept = self._guards.get(chat)
        if kept and kept[0] == key:
            return kept[1]
        try:
            cursor_store.chat_updates(store, chat)
            value = None
        except StoreFormatError as exc:
            self._warn(chat, exc)
            value = "reduced"
        self._guards[chat] = (key, value)
        return value

    # -- the optional readers of a chat's store (#791) ----------------------------------

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: the chat's store is not read. A subagent's own subagents are listed under it."""
        chat = self._chat(transcript_path, agent_session_id)
        if chat is None or self._subagents_of(chat) is None:
            return None
        return [sub for sub, _ in self._levels(chat)]

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        chat = self._chat(transcript_path, agent_session_id)
        if chat is None:
            return None
        own = self._read_chat(chat, lambda store: cursor_jobs.background_jobs(store, self.projects))
        if own is None:
            return None
        return own + subagent_jobs(
            self._levels(chat),
            lambda _, cid: (
                self._read_chat(
                    cid,
                    lambda store: cursor_jobs.background_jobs(store, self.projects),
                    child=True,
                )
                or []
            ),
        )

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        chat = self._chat(transcript_path, agent_session_id)
        if chat is None:
            return None
        own = self._read_chat(chat, cursor_skills.skill_uses)
        if own is None:
            return None
        return with_subagents(
            own,
            self._levels(chat),
            lambda _, cid: self._read_chat(cid, cursor_skills.skill_uses, child=True) or [],
        )

    def branch(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> str | None:
        chat = self._chat(transcript_path, agent_session_id)
        if chat is None:
            return None
        cwd = cursor_store.chat_cwd(self.chats, chat)
        return self._read_chat(chat, lambda store: cursor_branch.branch(store, cwd))

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        chat = self._chat(transcript_path, agent_session_id)
        if chat is None:
            return None
        return self._read_chat(chat, cursor_plan.plan)

    @staticmethod
    def _chat(transcript_path: str | None, agent_session_id: str | None) -> str | None:
        if agent_session_id:
            return agent_session_id
        return os.path.basename(os.path.dirname(transcript_path)) if transcript_path else None

    def _child_store(self, chat: str) -> str | None:
        # ACP writes the children's stores as ordinary chats under its own config root.
        return self._store(chat) or cursor_store.store_path(
            os.path.join(self.config_dir, "chats"), chat
        )

    def _read_chat(
        self, chat: str, read: Callable[[cursor_store.Store], Any], *, child: bool = False
    ) -> Any:
        """`read` of a chat's store; None when there is no store or its format is not read."""
        path = self._child_store(chat) if child else self._store(chat)
        if path is None:
            return None
        try:
            with cursor_store.Store(path) as store:
                return read(store)
        except StoreFormatError as exc:
            self._warn(chat, exc)
            return None

    def _subagents_of(self, chat: str, *, child: bool = False) -> list[dict[str, Any]] | None:
        return self._read_chat(
            chat,
            lambda store: cursor_subagents.subagent_rows(store, self._child_store),
            child=child,
        )

    def _levels(self, chat: str) -> Iterable[tuple[dict[str, Any], str]]:
        """Each level's subagents, with its own chat id (#791)."""
        return levels(
            read=lambda cid: self._subagents_of(cid, child=cid != chat) or [],
            start=chat,
            key_of=lambda sub, _: sub["id"],
        )

    def read_records(
        self, path: str, upto: int | None = None, depth: int = 0
    ) -> list[dict[str, Any]]:
        if os.path.basename(path) != cursor_store.STORE:
            return self.files.records(path)
        chat = os.path.basename(os.path.dirname(path))
        updates = self._read_store(path, chat, path, None).updates
        return [store_record(u) for u in updates if u.get("sessionUpdate") in RECORD_UPDATES]

    # -- doctor ------------------------------------------------------------------------

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        """For `hage.doctor.declare`."""
        unused = Fix("nothing to do if you do not use cursor-agent")
        sign_in = Fix("sign in to cursor-agent: run `cursor-agent login`")
        route, terminal = terminal_standing("cursor", cursor_hook.state, needs("python3"))
        skill_file, skill = agent_skill(cursor_hook.SKILL)
        dead, no_dead = dead_hooks("cursor", cursor_hook.dead_homes)
        checks = (
            CURSOR,
            folder("cursor-projects", self.projects, unused),
            Check(
                "cursor-store",
                "file",
                Fix(
                    "hage shows the transcripts until a hage that reads this store format is installed"
                ),
                self._store_found,
            ),
            Check(
                "cursor-format",
                "file",
                Fix("nothing to do: hage reads on, and a newer hage may know this format"),
                self._format_found,
            ),
            Check("cursor-acp", "binary", unused, self._acp_found),
            Check("cursor-login", "process", sign_in, self._login_found),
            Check(
                PROCESS_FILES,
                "os",
                Fix("nothing to install: cursor-agent's process files are not readable on this OS"),
                self._process_files_found,
            ),
            hook_check("cursor-hook", "cursor", cursor_hook.state),
            route,
            skill_file,
            dead,
            Check(
                HERDR_INTEGRATION,
                "file",
                Fix(
                    "run `herdr integration install cursor`", ("herdr integration install cursor",)
                ),
                self._herdr_integration_found,
            ),
            Check(
                FOLDER_READER,
                "os",
                Fix(
                    "install lsof (macOS) or mount /proc: a worker's folder must be known to end it"
                ),
                self._folder_reader_found,
            ),
        )
        features = (
            READ,
            STORE_FEATURE,
            Feature(
                "cursor-format",
                "Read cursor-agent transcripts in a tested format",
                "optional",
                "cursor",
                FORMAT_LOSS,
                (needs("cursor-format"),),
                show_found=True,
            ),
            RESUME,
            CREATE,
            STANDING,
            terminal,
            skill,
            no_dead,
            HERDR_JOIN,
            LIVE,
            PROCESS_CLEANUP,
        )
        return checks, features

    def _folder_reader_found(self, _: Any) -> Found:
        """The working folder of a cursor-agent process, from /proc or `lsof`: a worker in a
        folder that cannot be read is kept, never ended."""
        looked_for = "a process's working folder (/proc, or lsof)"
        if os.path.isdir("/proc/self") or shutil.which("lsof"):
            return Found("ok", looked_for, "readable")
        return Found("missing", looked_for, reason="neither /proc nor lsof is available")

    def herdr_names_sessions(self) -> bool:
        return self._herdr_integration_found(None).state == "ok"

    def _herdr_integration_found(self, _: Any) -> Found:
        """`herdr integration status` lists cursor as `current` once Herdr's hook is installed."""
        looked_for = "Herdr's cursor integration (`herdr integration status`)"
        herdr = shutil.which("herdr")
        if herdr is None:
            return Found("missing", looked_for, reason="herdr is not on PATH")
        try:
            done = subprocess.run(
                [herdr, "integration", "status"],
                capture_output=True,
                text=True,
                timeout=HERDR_STATUS_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Found("unknown", looked_for, reason=f"it did not answer ({exc})")
        line = next((x for x in done.stdout.splitlines() if x.startswith("cursor:")), None)
        if line is None:
            return Found("unknown", looked_for, reason="it lists no cursor row")
        if "not installed" in line:
            return Found("missing", looked_for, reason="not installed")
        if line.startswith("cursor: current"):
            return Found("ok", looked_for, "installed")
        if stale := OUTDATED_HOOK.search(line):
            installed, current = stale.groups()
            return Found(
                "broken",
                looked_for,
                reason=f"the installed hook is v{installed}, this Herdr needs v{current}",
            )
        return Found("broken", looked_for, reason=line.removeprefix("cursor: "))

    def _store_found(self, _: Any) -> Found:
        """The newest CLI store and the newest ACP store must pass the guard, else every chat
        reads as its transcript. A user_version or a meta.json schemaVersion other than the
        tested one is a warning; the store is read all the same."""
        cli = _newest(
            glob.glob(os.path.join(glob.escape(self.chats), "*", "*", cursor_store.STORE))
        )
        acp = _newest(
            glob.glob(os.path.join(glob.escape(self.acp_sessions), "*", cursor_store.STORE))
        )
        found = [
            f
            for f in (
                self._store_state(cli, "the newest cursor-agent store.db", meta=True),
                self._store_state(acp, "the newest ACP store.db", meta=False),
            )
            if f is not None
        ]
        if not found:
            return Found("ok", "the newest cursor-agent store.db", "none yet")
        return max(found, key=lambda f: STORE_STATES.index(f.state))

    def _store_state(self, path: str | None, looked_for: str, *, meta: bool) -> Found | None:
        if path is None:
            return None
        chat = os.path.basename(os.path.dirname(path))
        try:
            cursor_store.chat_updates(path, chat)
            with cursor_store.Store(path) as store:
                version = store.user_version()
        except StoreFormatError as exc:
            return Found(
                "broken",
                looked_for,
                path,
                reason=f"its format is not one hage reads ({exc}); hage shows transcripts",
            )
        marks = [
            (
                "user_version",
                format_marker(
                    looked_for,
                    str(version),
                    str(cursor_store.USER_VERSION),
                    version == cursor_store.USER_VERSION,
                ),
            )
        ]
        schema = cursor_store.chat_meta(self.chats, chat) if meta else None
        if schema is not None:
            value = cursor_store.schema_version(schema)
            marks.append(
                (
                    "schemaVersion",
                    format_marker(
                        looked_for,
                        None if value is None else str(value),
                        str(cursor_store.SCHEMA_VERSION),
                        value == cursor_store.SCHEMA_VERSION,
                    ),
                )
            )
        warnings = [f"{name} {mark.reason}" for name, mark in marks if mark.state != "ok"]
        if not warnings:
            return Found("ok", looked_for, path, reason=marks[0][1].reason)
        return Found("unknown", looked_for, path, reason="; ".join(warnings))

    def _format_found(self, _: Any) -> Found:
        """The first record of the newest transcript, which is the fallback read of a chat."""
        looked_for = "the first record of the newest transcript"
        newest = _newest(
            glob.glob(
                os.path.join(glob.escape(self.projects), "*", "agent-transcripts", "*", "*.jsonl")
            )
        )
        if newest is None:
            return Found("ok", looked_for, "no file yet")
        record = _first_record(newest)
        ok, keys = first_shape(record)
        return format_marker(
            f"{looked_for} in {newest}", keys if record else None, TESTED_SHAPE, ok
        )

    def _acp_found(self, _: Any) -> Found:
        """`acp` is a hidden command: `--help` must exit 0 with its help text."""
        looked_for = "`cursor-agent acp`, the ACP server hage drives"
        try:
            done = subprocess.run(
                [self.command, "acp", "--help"],
                capture_output=True,
                text=True,
                timeout=ACP_PROBE_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Found("missing", looked_for, reason=f"it did not answer ({exc})")
        if done.returncode != 0:
            return Found("broken", looked_for, reason=f"`acp --help` exits {done.returncode}")
        return Found("ok", looked_for, "present")

    def _login_found(self, _: Any) -> Found:
        """`cursor-agent status --format json` says `isAuthenticated` when this user is signed in;
        its exit code is 0 when signed out too."""
        looked_for = "a cursor-agent sign-in (`cursor-agent status`)"
        try:
            done = subprocess.run(
                [self.command, "status", "--format", "json"],
                capture_output=True,
                text=True,
                timeout=ACP_PROBE_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Found("missing", looked_for, reason=f"it did not answer ({exc})")
        try:
            status = json.loads(done.stdout)
        except json.JSONDecodeError:
            status = None
        if not isinstance(status, dict):
            return Found(
                "unknown",
                looked_for,
                reason="cannot tell: no JSON status (an older cursor-agent?)",
            )
        if done.returncode != 0 or status.get("isAuthenticated") is not True:
            return Found("broken", looked_for, reason="not signed in")
        return Found("ok", looked_for, "signed in")

    def _process_files_found(self, _: Any) -> Found:
        return process_files_found(sys.platform)


async def _answered(
    client: cursor_session.CursorClient, awaiting: Awaitable[Any], method: str
) -> Any:
    """The reply to `method`, within `SPAWN_WAIT`. A refusal, or no answer in time, is an error
    that carries cursor-agent's stderr."""
    try:
        return await asyncio.wait_for(awaiting, SPAWN_WAIT)
    except TimeoutError as exc:
        reason = f"cursor-agent did not answer {method} in {SPAWN_WAIT:g} s"
        raise await _refusal(client, reason) from exc
    except Exception as exc:
        raise await _refusal(client, f"cursor-agent refused {method}: {exc}") from exc


async def _refusal(client: cursor_session.CursorClient, reason: str) -> OperationUnavailable:
    """A refused spawn or session, with cursor-agent's stderr, which names a refused model."""
    said = await client.stderr_said()
    return OperationUnavailable(f"{reason}: {said}" if said else reason)


def _stat(path: str) -> os.stat_result | None:
    try:
        return os.stat(path)
    except OSError:
        return None


def _offset(update: dict[str, Any]) -> int:
    return update["_meta"]["offset"]


def _is_compaction(update: dict[str, Any]) -> bool:
    return update.get("sessionUpdate") == "compaction"


def _digest(update: dict[str, Any]) -> str:
    """What an update says, not where it stands: its offset is left out."""
    meta = {k: v for k, v in (update.get("_meta") or {}).items() if k != "offset"}
    body = json.dumps({**update, "_meta": meta}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:24]


def _summary_digest(update: dict[str, Any]) -> str:
    """A compaction's summary text: it moves with the turn it follows, and its stamp moves too."""
    return hashlib.sha256(json.dumps(update.get("content"), sort_keys=True).encode()).hexdigest()


def _turn_base(updates: list[dict[str, Any]]) -> int:
    """Where the last turn's offsets start: every offset of a turn is below the next base."""
    last = max((_offset(u) for u in updates), default=0)
    return last - last % cursor_store.TURN_SPAN


def _is_new(update: dict[str, Any], mark: int, seen: dict[str, str], summary: str) -> bool:
    if _is_compaction(update):
        return _summary_digest(update) != summary
    offset = _offset(update)
    return offset >= mark and seen.get(str(offset)) != _digest(update)
