"""The `opencode` adapter: hage reads OpenCode's store (#1010, #1011) and drives a session over
`opencode acp` (#1013).

Measured on OpenCode 2.6.6 (`docs/research/opencode-column.md`, `docs/research/opencode-acp.md`).
A session hage creates is in hage's own store, `<hage home>/opencode/data/opencode/opencode.db`; the
user's sessions are in the user's store. Both are read, and only a session in hage's store is
driven. The gate is in `session.py`, and the process tree of a session is in `tree.py`. hage's
plugin for the sessions hage did not start is in `hook.py` (#1014).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from hage.agent_api import (
    ACP_PROTOCOL_VERSION,
    CLIENT_CAPABILITIES,
    CLIENT_INFO,
    QUESTION_LOSS,
    STANDING_LOSS,
    STARTED_ENV,
    AgentAdapter,
    AskSurface,
    Capabilities,
    Check,
    Cursor,
    Discovered,
    Feature,
    Fix,
    ForkSource,
    Found,
    Gate,
    ModelsSeen,
    OperationUnavailable,
    Origin,
    PaneStart,
    Paths,
    PermissionGate,
    Presence,
    ProcessHandle,
    ReadResult,
    SessionModels,
    UpdateSink,
    acp_error_text,
    binary,
    needs,
    not_found,
    read_only,
    spawn,
)
from hage.agent_api import hook as hook_check

from . import hook as opencode_hook
from . import readers as opencode_readers
from . import schedules as opencode_schedules
from . import session as opencode_session
from . import subagents as opencode_subagents
from .home import OpencodeHome, process_env
from .processes import NAMES, SERVICE_FLAG, STORE_FILES, OpencodeSignature, invocation
from .store import (
    PLACES,
    SESSION_LIMIT,
    STORE_KEY,
    TESTED_MARKER,
    TURN_SHIFT,
    TURN_SPAN,
    SignIn,
    Store,
    StoreFormatError,
    holds_session,
    member_path,
    next_turn_offset,
    session_updates,
    sign_in_of,
    snapshot,
    split_member,
    store_path,
    turn_of,
)
from .transcripts import (
    LABEL_CHARS,
    RECORD_UPDATES,
    opencode_records,
    store_record,
)
from .tree import Records, Tree

log = logging.getLogger(__name__)

TAIL_TURNS = 2

OPENCODE = binary(
    "opencode",
    Fix(
        "install opencode",
        ("curl -fsSL https://opencode.ai/install | bash",),
        override="HAGE_OPENCODE",
    ),
)
READ = Feature(
    "opencode-read",
    "See OpenCode sessions",
    "optional",
    "opencode",
    "hage cannot see the sessions OpenCode keeps in its store",
    (needs("opencode-db"),),
)
STORE_FEATURE = Feature(
    "opencode-store",
    "Read OpenCode sessions from a store format hage knows",
    "optional",
    "opencode",
    "a session of a store hage does not read shows no turns, or turns that are wrong",
    (needs("opencode-store"),),
)
PLUGIN = Feature(
    "opencode-plugin",
    "See OpenCode sessions hage did not start live, answer their asks and give them standing text",
    "optional",
    "opencode",
    "an OpenCode session started outside hage is seen live only from the process table, its asks"
    " stay at OpenCode's own dialog, and it gets no standing text",
    (needs("opencode-plugin"),),
)
HERDR_INTEGRATION = "herdr-opencode-integration"
HERDR_JOIN = Feature(
    "opencode-herdr-join",
    "Focus in Herdr finds an OpenCode pane after hage web restarts, or one hage did not open",
    "optional",
    "herdr",
    "after hage web restarts, Focus in Herdr cannot find an OpenCode pane, or one hage did not"
    " open (a pane hage opened is found by its pane id until then)",
    (needs("herdr"), needs(HERDR_INTEGRATION)),
)
VERSION = Feature(
    "opencode-version",
    "Check the installed OpenCode against the version hage was tested with",
    "optional",
    "opencode",
    "hage does not know which OpenCode is installed, so it cannot compare it with the tested one",
    (needs("opencode"),),
)


CREATE = Feature(
    "opencode-create",
    "Create, prompt and resume OpenCode sessions",
    "required",
    "opencode",
    "you cannot create or resume OpenCode sessions",
    (needs("opencode"),),
)
LOGIN = Feature(
    "opencode-login",
    "A model sign-in for the OpenCode sessions hage starts",
    "optional",
    "opencode",
    "an OpenCode session hage starts may have no model to call: hage's OpenCode folders keep their"
    " own sign-in",
    (needs("opencode-login"),),
)
STANDING = Feature(
    "opencode-standing",
    "Standing text from extensions in OpenCode sessions hage starts",
    "optional",
    "opencode",
    STANDING_LOSS,
    (needs("opencode"),),
)
QUESTION = Feature(
    "opencode-question",
    "OpenCode's question tool reaches you in sessions hage starts",
    "optional",
    "opencode",
    QUESTION_LOSS,
    (needs("opencode"),),
)
PROCESS_CLEANUP = Feature(
    "opencode-process-cleanup",
    "End the processes a stopped or dead OpenCode session left",
    "optional",
    "opencode",
    "a process that an OpenCode session left stays running until you end it by hand",
    (needs("ps"),),
)
QUESTION_TOOL = "question"
HERDR_STATUS_TIMEOUT = 10.0
# `herdr integration status` names an installed plugin older than this Herdr's: `outdated (vN < vM)`.
OUTDATED_PLUGIN = re.compile(r"outdated \(v(\d+) < v(\d+)\)")
SHELL_MARK = "<hage-xdg>"
# Set in the login shell hage reads, so the rc files can skip slow work.
SHELL_PROBE = "HAGE_SHELL_PROBE"
SHELL_TIMEOUT = 5.0
_shell_config_home: str | None = None
_shell_reads = 0
_shell_lock = threading.Lock()
AUTO_FLAGS = ("--auto", "--yolo", "--dangerously-skip-permissions")
PANE_AUTO_MODES = ("auto", "bypassPermissions")
NOT_OURS = "this OpenCode session is not in hage's store, so hage cannot {} it"
# Hidden from discovery: the row exists from `session/new`, before the daemon binds the session.
CREATE_GRACE = 30.0
SAFE_NAME = re.compile(r"[A-Za-z0-9_-]+")
GATED_NOTE = (
    "OpenCode asks before every tool except its question tool. Deny ends the whole turn, not just"
    " the call; Allow and Deny are the only answers, and hage never saves an always"
)
UNGATED_NOTE = (
    "hage sets no policy: OpenCode's own rules decide, and a call it does not ask about runs"
)
SIGN_IN = "{env} {command} auth login --standalone"
NO_SIGN_IN = {
    SignIn.NO_STORE: "hage's OpenCode store does not exist yet",
    SignIn.NONE: "hage's OpenCode store has no active sign-in",
    SignIn.UNREADABLE: "hage could not read the sign-ins of its OpenCode store",
}
LOGIN_NOTE = (
    "warn: {why}. Sign in with `{login}`; a provider that a config file or an environment"
    " variable sets is not seen here"
)


class OpencodeAdapter(AgentAdapter):
    agent_type = "opencode"
    records_reader = staticmethod(opencode_records)
    send_during_turn = "queue"
    session_env = "OPENCODE_SESSION_ID"
    driven_session_env = True
    standing_route = "system-prompt"
    herdr_join_field = "agentSessionId"
    pane_prompt_on_argv = False
    pane_views_shared_writer = True
    own_terminal_beats_shared = True
    # A standalone TUI's private server exits 0.07 to 0.17 s after it (measured, #1021).
    resume_linger = 0.5
    default_mode = opencode_session.DEFAULT_MODE
    modes = tuple(opencode_session.MODES)
    static_capabilities = Capabilities(
        create=True,
        prompt=True,
        cancel=True,
        set_mode=True,
        load=True,
        resume=True,
        set_config=True,
        fork=True,
    )
    ask_surfaces = (
        AskSurface(
            "A",
            "created",
            "the ACP gate's reply; a cancel or a turn's end withdraws it, and a late answer is"
            " refused; a Deny ends the whole turn",
            when="modes with the gate: default, plan",
        ),
        AskSurface(
            "N",
            "created",
            "none: hage sets no policy, and OpenCode's own rules decide",
            when="mode auto",
        ),
        AskSurface(
            "H",
            "foreign",
            "the plugin's `permission.replied` (OpenCode's own dialog answered first) or the end of"
            " the tool call, by request id; its held connection drops when the server exits",
            when="the hage plugin installed",
        ),
        AskSurface(
            "N",
            "foreign",
            "none: without the plugin hage never asks for a session it does not drive",
            when="the hage plugin not installed",
        ),
    )
    hook = opencode_hook.OpencodeHook()
    glyph, brand, icon = "▣", "#131010", "icon.svg"

    def __init__(
        self,
        store: str | None = None,
        *,
        command: str | None = None,
        seen: ModelsSeen | None = None,
    ) -> None:
        self._store = store
        self._command = command
        self._titles: dict[str, str | None] = {}
        self._where: dict[str, str] = {}
        self._fresh: dict[str, float] = {}
        self._warned: set[str] = set()
        self._models = SessionModels(self.agent_type, seen)
        self._records = Records(lambda: self.home.processes)

    @property
    def presence(self) -> Presence:
        return Presence(("opencode",), lambda: [Path(self.store)] if self.store else [])

    @property
    def store(self) -> str | None:
        """The user's store, which hage reads and never writes."""
        return self._store or store_path()

    @property
    def home(self) -> OpencodeHome:
        return OpencodeHome.under(self.hage_home)

    @property
    def command(self) -> str:
        return self._command or os.environ.get("HAGE_OPENCODE") or "opencode"

    @property
    def process_signature(self) -> OpencodeSignature:
        return OpencodeSignature(names=NAMES, live_files=(STORE_FILES,), store=self.store)

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    def gate(self, mode: str | None) -> Gate:
        if mode is None:
            return Gate(
                coverage="unobserved",
                note="hage does not drive this OpenCode session; its own permissions decide",
            )
        _, gate_on = opencode_session.resolve_mode(mode)
        if not gate_on:
            return Gate(coverage="none", note=UNGATED_NOTE)
        return Gate(coverage="partial", note=GATED_NOTE)

    def question_tool(self, origin: Origin) -> str | None:
        return QUESTION_TOOL if origin == "created" else None

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """Every session is on disk in some store, which `opencode -s` loads. Whether hage may
        resume it is `refuse_resume`'s question."""
        return True

    def refuse_resume(
        self, agent_session_id: str, transcript_path: str | None, origin: Origin
    ) -> str | None:
        store = self._known_store(agent_session_id, transcript_path)
        if store == "hage" or (store is None and origin == "created"):
            return None
        return "is not in hage's OpenCode store, so hage cannot resume it"

    def _known_store(
        self, agent_session_id: str, transcript_path: str | None
    ) -> Literal["hage", "user"] | None:
        """The daemon asks on its loop, so no store is opened here."""
        path = self._where.get(agent_session_id)
        if transcript_path:
            path = split_member(transcript_path)[0]
        if path is None:
            return None
        return "hage" if path == str(self.home.store) else "user"

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """`opencode -s` finds only a session of the user's store. Without `--standalone`, `-s`
        opens the session in the shared background service. The row's path names the store that
        holds the session, so no store is opened here: hage web asks for every row on its loop."""
        path = row.get("transcript")
        if path and split_member(path)[0] == str(self.home.store):
            return None
        if not path and row.get("origin") == "created":
            return None
        return ["opencode", "-s", row["agentSessionId"]]

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart:
        """A new session in the user's folders, in default mode (the shared service runs it).
        hage chooses the id: `-s` makes the row with it at the first prompt. The first prompt is
        typed later (`pane_prompt_on_argv`).

        A resume is `-s <id>`: a second view of the service's session, or for a session of
        hage's store `--standalone` with hage's data home (default mode would make a second
        session with that id in the user's store). A row's model is not put on argv: which model
        a resumed TUI uses is not measured."""
        name = mode or "default"
        if name == opencode_session.PLAN:
            raise OperationUnavailable(
                "an OpenCode pane has no plan mode: no way to set it in a default-mode pane is measured"
            )
        if name not in (*PANE_AUTO_MODES, "default"):
            raise OperationUnavailable(
                f"opencode has no mode {name!r} in a pane; it offers: default, auto"
            )
        auto = name in PANE_AUTO_MODES
        flags = ["--auto"] if auto else []
        recorded = "auto" if auto else "default"
        if resume is not None:
            if not self._owns(resume):
                return PaneStart(["opencode", *flags, "-s", resume], resume, recorded)
            return PaneStart(
                ["opencode", *flags, "--standalone", "-s", resume],
                resume,
                recorded,
                {"XDG_DATA_HOME": str(self.home.data)},
            )
        if any((config or {}).values()):
            raise OperationUnavailable(
                "an OpenCode pane takes no model or effort: the shared service ignores them"
            )
        session_id = opencode_session.new_session_id()
        return PaneStart(
            argv=["opencode", *flags, "-s", session_id],
            agent_session_id=session_id,
            mode=recorded,
        )

    def pane_views_writer(self, handle: ProcessHandle) -> bool:
        """Only the shared service: a private `--stdio` server or a server of another kind is
        not the service a default-mode pane joins."""
        found = invocation(handle.argv)
        return found is not None and found.kind == "server" and SERVICE_FLAG in handle.argv

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        """`plan` and the model come from config, not argv."""
        return "auto" if any(word in AUTO_FLAGS for word in argv) else "default"

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return next(iter(self.recognize_processes(handle)), None)

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        """The store names no writer, so a server that holds it writes every busy top-level
        session in it: one whose own row or any descendant's row is busy. Only the user's store is
        read: hage holds the `opencode acp` of each session in hage's store, and a pane runs one in a
        standalone TUI with hage's data home."""
        found = invocation(handle.argv)
        if found is None:
            return []
        if found.standalone and found.kind == "tui" and found.session and self._owns(found.session):
            own = str(self.home.store)
            return [Discovered(found.session, member_path(own, found.session), "", 0.0, handle.pid)]
        signature = self.process_signature
        path = signature.store
        if path is None or not os.path.isfile(path):
            return []
        server = found.kind == "server" and signature.holds_store(handle)
        client = found.session is not None
        if not (server or client):
            return []
        try:
            with Store(path) as store:
                if server:
                    rows = store.busy_sessions()
                else:
                    row = store.top_level_session(found.session)
                    rows = [row] if row else []
        except StoreFormatError as exc:
            self._warn(path, exc)
            return []
        terminal = (
            "none" if server else "own" if found.standalone and found.kind == "tui" else "view"
        )
        return [
            Discovered(
                r.id,
                member_path(path, r.id),
                r.directory,
                r.activity_ms / 1000,
                handle.pid,
                terminal,
            )
            for r in rows
        ]

    def probe(self) -> None:
        command = self.command
        missing = (
            not os.path.exists(command) if os.path.sep in command else shutil.which(command) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, OPENCODE, command))

    async def sweep_processes(self) -> None:
        await self._records.sweep()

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
    ) -> opencode_session.OpencodeSession:
        async def attach(conn: Any, client: opencode_session.OpencodeClient) -> tuple[str, Any]:
            created = await _answered(client, conn.new_session(cwd=cwd), "session/new")
            return created.session_id, created

        return await self._open(
            cwd, mode, config, hage_session_id, on_update, on_permission, attach, standing, "create"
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
    ) -> opencode_session.OpencodeSession:
        """`session/load` replays the history before it replies; `session/resume` does not."""
        if not await asyncio.to_thread(self._owns, agent_session_id):
            raise OperationUnavailable(NOT_OURS.format("resume"))

        async def attach(conn: Any, client: opencode_session.OpencodeClient) -> tuple[str, Any]:
            if not replay:
                reply = await _answered(
                    client,
                    conn.resume_session(cwd=cwd, session_id=agent_session_id),
                    "session/resume",
                )
                return agent_session_id, reply
            client.replaying = True
            try:
                reply = await _answered(
                    client,
                    conn.load_session(cwd=cwd, session_id=agent_session_id),
                    "session/load",
                )
            finally:
                client.replaying = False
            return agent_session_id, reply

        return await self._open(
            cwd, mode, config, hage_session_id, on_update, on_permission, attach, standing, "resume"
        )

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
    ) -> opencode_session.OpencodeSession:
        """A busy parent is refused: a fork of a running turn is not measured. `busy` holds while
        the session's own turn or one of its subagents works."""
        if parent.busy:
            raise OperationUnavailable(
                "the session or one of its subagents works now; fork it when that work has ended"
            )
        if not await asyncio.to_thread(self._owns, parent.agent_session_id):
            raise OperationUnavailable(NOT_OURS.format("fork"))

        async def attach(conn: Any, client: opencode_session.OpencodeClient) -> tuple[str, Any]:
            forked = await _answered(
                client,
                conn.fork_session(cwd=parent.cwd, session_id=parent.agent_session_id),
                "session/fork",
            )
            return forked.session_id, forked

        return await self._open(
            parent.cwd,
            mode,
            config,
            hage_session_id,
            on_update,
            on_permission,
            attach,
            standing,
            "fork",
        )

    async def _open(
        self,
        cwd: str,
        mode: str | None,
        config: Mapping[str, str] | None,
        hage_session_id: str | None,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
        attach: Callable[[Any, opencode_session.OpencodeClient], Awaitable[tuple[str, Any]]],
        standing: str | None,
        how: Literal["create", "resume", "fork"],
    ) -> opencode_session.OpencodeSession:
        await asyncio.to_thread(self.probe)
        launch = opencode_session.launch(cwd, mode, config, hage_session_id)
        stack = AsyncExitStack()
        try:
            standing_file = await asyncio.to_thread(self._prepare, standing, launch.hage_session_id)
            if standing_file is not None:
                stack.callback(standing_file.unlink, missing_ok=True)
            launch = replace(launch, standing_file=standing_file)
            link, client = await self._connect(stack, launch, on_update, on_permission)
            agent_session_id, reply = await attach(link.conn, client)
            if how != "resume":
                self._fresh[agent_session_id] = time.monotonic() + CREATE_GRACE
                self._where[agent_session_id] = str(self.home.store)
            session = opencode_session.OpencodeSession(
                link,
                agent_session_id,
                self.session_capabilities("created"),
                launch,
                lambda r, first: self._models.reply(r, new=first, on_update=on_update),
                can_steer=client.can_steer,
            )
            session.learn(reply, new=how == "create")
            await self._state_the_settings(session, launch, reply)
            return session
        except BaseException:
            await stack.aclose()
            raise

    def _prepare(self, standing: str | None, hage_session_id: str | None) -> Path | None:
        self.home.make()
        _write_plugin(self.home.plugin, self.hage_home)
        return _write_standing(self.home, standing, hage_session_id)

    async def _connect(
        self,
        stack: AsyncExitStack,
        launch: opencode_session.Launch,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
    ) -> tuple[opencode_session.Link, opencode_session.OpencodeClient]:
        client = opencode_session.OpencodeClient(self._models.watch(on_update), on_permission)
        content = json.dumps(opencode_session.content_config(launch.gate_on, launch.standing_file))
        env = {
            **process_env(os.environ, self.home, content),
            **self.session_id_env(launch.hage_session_id),
            STARTED_ENV: "1",
        }
        tree = Tree(self._records, stack)
        conn, proc = await spawn(
            stack,
            client,
            self.command,
            "acp",
            cwd=launch.cwd,
            env=env,
            intercept=_no_intercept,
        )
        await tree.spawned(proc)
        stderr = asyncio.create_task(client.watch_stderr(proc))
        stack.callback(stderr.cancel)
        initialized = await _answered(
            client,
            conn.initialize(
                protocol_version=ACP_PROTOCOL_VERSION,
                client_capabilities=CLIENT_CAPABILITIES,
                client_info=CLIENT_INFO,
            ),
            "initialize",
        )
        client.can_steer = opencode_session.offers_steering(initialized)
        return opencode_session.Link(conn, proc, stack), client

    async def _state_the_settings(
        self,
        session: opencode_session.OpencodeSession,
        launch: opencode_session.Launch,
        reply: Any,
    ) -> None:
        """The model is pinned even when none was asked for: the catalog can grow after the start
        and change the default. The effort comes after it, as each model has its own."""
        options = getattr(reply, "config_options", None)
        model = launch.config.get("model") or opencode_session.current_value(options, "model")
        if model:
            await session.set_config_option("model", model)
        if effort := launch.config.get("effort"):
            await session.set_config_option("effort", effort)
        await session.set_mode(launch.mode)

    def _owns(self, agent_session_id: str) -> bool:
        own = str(self.home.store)
        if self._where.get(agent_session_id) == own:
            return True
        if holds_session(own, agent_session_id):
            self._where[agent_session_id] = own
            return True
        return False

    def _store_of(self, agent_session_id: str) -> str | None:
        known = self._where.get(agent_session_id)
        if known is not None and os.path.isfile(known):
            return known
        own = str(self.home.store)
        if holds_session(own, agent_session_id):
            self._where[agent_session_id] = own
            return own
        user = self.store
        if user and os.path.isfile(user) and holds_session(user, agent_session_id):
            self._where[agent_session_id] = user
            return user
        return None

    def read_path_for(self, agent_session_id: str) -> str | None:
        path = self._store_of(agent_session_id)
        return member_path(path, agent_session_id) if path else None

    reported_model = staticmethod(opencode_readers.reported_model)

    def records_backwards(self, path: str) -> Iterable[dict[str, Any]]:
        record = self._quietly(path, lambda store, sid, _: store.model_record(sid))
        return () if record is None else (record,)

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        return self._member_read(transcript_path, agent_session_id, opencode_readers.plan)

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        return self._member_read(
            transcript_path, agent_session_id, opencode_subagents.skills_with_subagents
        )

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        return self._member_read(transcript_path, agent_session_id, opencode_subagents.subagents)

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        return self._member_read(
            transcript_path, agent_session_id, opencode_subagents.background_jobs
        )

    def schedules(
        self,
        transcript_path: str | None,
        agent_session_id: str | None = None,
        cwd: str | None = None,
    ) -> list[dict[str, Any]] | None:
        return self._member_read(transcript_path, agent_session_id, opencode_schedules.schedules)

    def cancel_schedule_prompt(self, schedule: dict[str, Any]) -> str | None:
        """The model reaches the automation tools through Code Mode's `execute` (v2.6.6, #1089)."""
        if schedule.get("source") != opencode_schedules.SOURCE:
            return None
        code = f"return await tools.automation.delete({{id: {json.dumps(schedule['id'])}}})"
        return f"Call the execute tool once with the code `{code}`, then reply OK."

    def _member_read(
        self,
        transcript_path: str | None,
        agent_session_id: str | None,
        read: Callable[[Store, str], Any],
    ) -> Any:
        """`read` of a session's rows; None when there is no store, or its format is not read."""
        path = transcript_path or (
            self.read_path_for(agent_session_id) if agent_session_id else None
        )
        if path is None:
            return None
        return self._quietly(path, lambda store, sid, _: read(store, sid))

    def member_written_at(self, path: str) -> float | None:
        row = self._quietly(path, lambda store, session_id, _: store.session(session_id))
        return None if row is None else row.activity_ms / 1000

    def member_busy(self, path: str) -> bool:
        def busy(store: Store, session_id: str, _: Any) -> bool:
            top = store.top_level_session(session_id)
            return top is not None and any(r.id == top.id for r in store.busy_sessions())

        return bool(self._quietly(path, busy))

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        return self._listed(None if since is None else int(since * 1000), SESSION_LIMIT)

    def inventory_sessions(self) -> Iterable[Discovered]:
        return self._listed(None, None)

    def _stores(self) -> list[str]:
        paths: list[str] = []
        for path in (self.store, str(self.home.store)):
            if path and path not in paths and os.path.isfile(path):
                paths.append(path)
        return paths

    def _listed(self, since_ms: int | None, limit: int | None) -> list[Discovered]:
        now = time.monotonic()
        self._fresh = {i: t for i, t in self._fresh.items() if t > now}
        titles: dict[str, str | None] = {}
        listed: list[tuple[Any, str]] = []
        for path in self._stores():
            try:
                with Store(path) as store:
                    rows = store.sessions(since_ms, limit)
                    every = (
                        rows if since_ms is None and limit is None else store.sessions(None, limit)
                    )
            except StoreFormatError as exc:
                self._warn(path, exc)
                continue
            titles.update({row.id: row.title for row in every})
            listed += [(row, path) for row in rows if row.id not in self._fresh]
        listed.sort(key=lambda item: (item[0].activity_ms, item[0].id), reverse=True)
        if limit is not None:
            listed = listed[:limit]
        self._titles = titles
        self._where.update({row.id: path for row, path in listed})
        return [Discovered(r.id, None, r.directory, r.activity_ms / 1000) for r, _ in listed]

    def inventory_label(self, found: Discovered) -> dict[str, str | None]:
        title = _excerpt(self._titles.get(found.agent_session_id))
        if title or not (path := self._store_of(found.agent_session_id)):
            return {"agentTitle": title, "firstPrompt": None}
        try:
            with Store(path) as store:
                prompt = store.first_prompt(found.agent_session_id)
        except StoreFormatError as exc:
            self._warn(path, exc)
            prompt = None
        return {"agentTitle": None, "firstPrompt": _excerpt(prompt)}

    def reported_title(self, agent_session_id: str) -> str | None:
        # Called on the daemon's loop: the cache `_listed` fills, never a store open.
        return self._titles.get(agent_session_id)

    def read_session(
        self, path: str, cursor: Cursor | None, budget: int | None = None
    ) -> ReadResult:
        return self._on_session(path, lambda s, sid, db: self._read(s, sid, db, cursor, budget))

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        return self._on_session(path, lambda s, sid, db: self._tail(s, sid, db, budget))

    def read_records(
        self, path: str, upto: int | None = None, depth: int = 0
    ) -> list[dict[str, Any]]:
        updates = self._on_session(path, lambda s, sid, db: session_updates(s, sid))
        return [store_record(u) for u in updates if u.get("sessionUpdate") in RECORD_UPDATES]

    def _on_session(self, path: str, read: Callable[[Store, str, str], Any]) -> Any:
        db, session_id = split_member(path)
        try:
            with Store(db) as store:
                return read(store, session_id, db)
        except StoreFormatError as exc:
            self._warn(db, exc)
            raise OperationUnavailable(
                f"opencode session {session_id}: its store cannot be read ({exc})"
            ) from exc

    def _read(
        self, store: Store, session_id: str, db: str, cursor: Cursor | None, budget: int | None
    ) -> ReadResult:
        """OpenCode rewrites a tool part in place when its call ends, so the open turn is read
        again."""
        key, activity = snapshot(store, session_id, db)
        if cursor is not None and cursor.head_hash == key.head_hash and not cursor.more:
            return ReadResult(updates=[], cursor=cursor, read_at=time.time(), activity_at=activity)
        mark, seen = (cursor.mark, cursor.seen) if cursor else (0, {})
        every = session_updates(store, session_id, max(turn_of(mark), 0))
        news = [u for u in every if _is_new(u, mark, seen)]
        taken, size = [], 0
        for u in news:
            if budget is not None:
                if taken and size >= budget:
                    break
                size += len(json.dumps(u))
            taken.append(u)
        truncated = len(taken) < len(news)
        pending = {_key(u) for u in news[len(taken) :]}
        next_mark = mark if truncated else _turn_base(every, mark)
        resume = replace(
            key,
            mark=next_mark,
            seen={
                _key(u): _digest(u)
                for u in every
                if _offset(u) >= next_mark or _is_title(u)
                if _key(u) not in pending
            },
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

    def _tail(self, store: Store, session_id: str, db: str, budget: int | None) -> ReadResult:
        key, activity = snapshot(store, session_id, db)
        last = max(store.turn_count(session_id) - TAIL_TURNS, 0)
        updates = session_updates(store, session_id, last)
        if budget is not None:
            kept, size = [], 0
            for u in reversed(updates):
                size += len(json.dumps(u))
                if kept and size > budget:
                    break
                kept.append(u)
            updates = kept[::-1]
        return ReadResult(
            updates=updates,
            cursor=replace(key, more=True),
            read_at=time.time(),
            activity_at=activity,
        )

    def latest_compaction(self, path: str) -> Cursor | None:
        def latest(store: Store, session_id: str, db: str) -> Cursor | None:
            found = store.newest_compaction(session_id)
            if found is None:
                return None
            updates = session_updates(store, session_id, found[1])
            offset = next(
                (_offset(u) for u in reversed(updates) if u.get("sessionUpdate") == "compaction"),
                None,
            )
            return None if offset is None else Cursor(offset=offset)

        return self._quietly(path, latest)

    def journal_position(self, path: str) -> int | None:
        return self._quietly(path, lambda s, sid, db: next_turn_offset(s, sid))

    def _quietly(self, path: str, read: Callable[[Store, str, str], Any]) -> Any:
        db, session_id = split_member(path)
        try:
            with Store(db) as store:
                return read(store, session_id, db)
        except StoreFormatError as exc:
            self._warn(db, exc)
            return None

    def journal_turn_end(self, start: int) -> int:
        return ((start >> TURN_SHIFT) + 1) << TURN_SHIFT

    def journal_legacy(self, size: int) -> bool:
        """A position is a turn's span number and its message place, from the first span on."""
        return size < TURN_SPAN or size % PLACES != 0

    def _warn(self, store: str, exc: Exception) -> None:
        if store not in self._warned:
            self._warned.add(store)
            log.warning("opencode store %s: not read (%s)", store, exc)

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        unused = Fix("nothing to do if you do not use opencode")
        checks = (
            OPENCODE,
            Check("opencode-db", "file", unused, self._db_found),
            Check(
                "opencode-store",
                "file",
                Fix(
                    "hage shows no turn of a session until a hage that reads this store is installed"
                ),
                self._store_found,
            ),
            Check(
                "opencode-login",
                "file",
                Fix("sign in to OpenCode in hage's folders: the check shows the command"),
                self._login_found,
            ),
            hook_check("opencode-plugin", "opencode", self.hook.state),
            Check(
                HERDR_INTEGRATION,
                "file",
                Fix(
                    "run `herdr integration install opencode`",
                    ("herdr integration install opencode",),
                ),
                self._herdr_integration_found,
            ),
        )
        features = (
            READ,
            STORE_FEATURE,
            PLUGIN,
            VERSION,
            CREATE,
            LOGIN,
            STANDING,
            QUESTION,
            PROCESS_CLEANUP,
            HERDR_JOIN,
        )
        return checks, features

    def herdr_names_sessions(self) -> bool:
        return self._herdr_integration_found(None).state == "ok"

    def _herdr_integration_found(self, _: Any) -> Found:
        """`herdr integration status` lists opencode as `current` once Herdr's plugin is
        installed. Herdr installs into `$HOME/.config/opencode`, and OpenCode reads
        `$XDG_CONFIG_HOME/opencode`: with another config home the plugin is never loaded."""
        looked_for = "Herdr's opencode integration (`herdr integration status`)"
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
        line = next((x for x in done.stdout.splitlines() if x.startswith("opencode:")), None)
        if line is None:
            return Found("unknown", looked_for, reason="it lists no opencode row")
        config_home, where = login_shell_config_home(), "as a login shell sees it"
        if config_home is None:
            config_home = os.environ.get("XDG_CONFIG_HOME")
            where = "in hage's own environment (not your terminal's)"
        custom = bool(config_home) and not _same_folder(config_home, "~/.config")
        own = f"warn: XDG_CONFIG_HOME is {config_home} {where}"
        up_to_date = line.startswith("opencode: current")
        missing, stale = "not installed" in line, OUTDATED_PLUGIN.search(line)
        if custom and (missing or stale):
            return Found(
                "unknown",
                looked_for,
                reason=(
                    f"{own}. Herdr installs into ~/.config/opencode, which OpenCode does not"
                    f" read with that value: place Herdr's plugin file in"
                    f" {config_home}/opencode/plugins, or run OpenCode with XDG_CONFIG_HOME unset"
                ),
            )
        if missing:
            return Found("missing", looked_for, reason="not installed")
        if stale:
            installed, current = stale.groups()
            return Found(
                "broken",
                looked_for,
                reason=f"the installed plugin is v{installed}, this Herdr needs v{current}",
            )
        if not up_to_date:
            return Found("broken", looked_for, reason=line.removeprefix("opencode: "))
        if custom:
            return Found(
                "unknown",
                looked_for,
                reason=(
                    f"{own}, so an OpenCode that runs with it does not read the plugin Herdr"
                    " installed in ~/.config/opencode"
                ),
            )
        return Found("ok", looked_for, "installed")

    def _db_found(self, _: Any) -> Found:
        looked_for = "OpenCode's opencode.db"
        path = self.store
        if path is None:
            return Found(
                "missing",
                looked_for,
                reason="OPENCODE_DB is :memory:, which no other process reads",
            )
        if not os.path.isfile(path):
            return Found("missing", looked_for)
        return Found("ok", looked_for, path)

    def _store_found(self, _: Any) -> Found:
        looked_for = "the tables hage reads and the newest migration of opencode.db"
        newest = None
        for path in self._stores():
            try:
                with Store(path) as store:
                    marker = store.marker()
            except StoreFormatError as exc:
                return Found(
                    "broken",
                    looked_for,
                    path,
                    reason=f"its format is not one hage reads ({exc}); hage shows no turn of it",
                )
            if marker is not None and marker > TESTED_MARKER:
                return Found(
                    "unknown",
                    looked_for,
                    marker,
                    reason=(
                        f"warn: the newest migration of {path} is newer than {TESTED_MARKER}, the"
                        " one hage was tested with; hage reads on"
                    ),
                )
            newest = max(filter(None, (newest, marker)), default=None)
        if newest is None:
            return Found("ok", looked_for, "none yet")
        return Found("ok", looked_for, f"readable, newest migration {newest}")

    def _login_found(self, paths: Any) -> Found:
        looked_for = "a sign-in in hage's OpenCode store"
        home = OpencodeHome.under(getattr(paths, "home", None) or self.hage_home)
        signed = sign_in_of(str(home.store))
        if signed is SignIn.SIGNED_IN:
            return Found("ok", looked_for, "signed in")
        login = SIGN_IN.format(
            env=" ".join(f"{k}={shlex.quote(v)}" for k, v in home.env().items()),
            command=shlex.quote(self.command),
        )
        return Found(
            "unknown", looked_for, reason=LOGIN_NOTE.format(why=NO_SIGN_IN[signed], login=login)
        )


def login_shell_config_home() -> str | None:
    """`XDG_CONFIG_HOME` as a login shell sees it ("" when unset), which a pane's OpenCode reads,
    not hage's own. None: the shell did not answer, and the next call asks again; a found value
    is kept for the life of the process. One shell runs at a time, and a caller that waited for
    it takes its answer, a failed one too."""
    global _shell_config_home, _shell_reads
    before = _shell_reads
    with _shell_lock:
        if _shell_config_home is None and _shell_reads == before:
            _shell_config_home = _ask_login_shell()
            _shell_reads += 1
        return _shell_config_home


def _ask_login_shell() -> str | None:
    shell = os.environ.get("SHELL")
    if not shell:
        return None
    try:
        fd, answer = tempfile.mkstemp(prefix="hage-xdg-")
    except OSError:
        return None
    os.close(fd)
    # The value goes to a file: a daemon that the rc files start can keep stdout open for good.
    write = f'printf "{SHELL_MARK}%s{SHELL_MARK}" "${{XDG_CONFIG_HOME-}}" >| {shlex.quote(answer)}'
    try:
        with subprocess.Popen(
            [shell, "-lic", write],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={**os.environ, SHELL_PROBE: "1"},
        ) as proc:
            try:
                proc.wait(timeout=SHELL_TIMEOUT)
            except subprocess.TimeoutExpired:
                # The rc files may have started children; they share the shell's new session.
                os.killpg(proc.pid, signal.SIGKILL)
                return None
        parts = Path(answer).read_text(errors="replace").split(SHELL_MARK)
    except OSError:
        return None
    finally:
        Path(answer).unlink(missing_ok=True)
    return parts[1] if len(parts) == 3 else None


def _same_folder(path: str, other: str) -> bool:
    return os.path.realpath(os.path.expanduser(path)) == os.path.realpath(os.path.expanduser(other))


async def _answered(
    client: opencode_session.OpencodeClient, awaiting: Awaitable[Any], method: str
) -> Any:
    wait = opencode_session.SPAWN_WAIT
    try:
        return await asyncio.wait_for(awaiting, wait)
    except TimeoutError as exc:
        raise await _refusal(client, f"opencode did not answer {method} in {wait:g} s") from exc
    except Exception as exc:
        raise await _refusal(client, f"opencode refused {method}: {acp_error_text(exc)}") from exc


async def _refusal(client: opencode_session.OpencodeClient, reason: str) -> OperationUnavailable:
    said = await client.stderr_said()
    return OperationUnavailable(f"{reason}: {said}" if said else reason)


def _no_intercept(_: dict[str, Any]) -> None:
    """An intercept makes `spawn` read with a large line limit: a replayed tool output can exceed
    the SDK's default."""


def _write_plugin(target: Path, hage_home: Path | None) -> None:
    """The driven server loads hage's plugin from hage's own config home: it forwards the asks of
    an automation fire, which ACP does not carry (#1183)."""
    try:
        socket = Paths.resolve(hage_home).socket
    except ValueError as exc:
        log.warning("opencode plugin not written: %s", exc)
        return
    text = opencode_hook.HOOK.render(socket)
    with contextlib.suppress(FileNotFoundError):
        if target.read_text() == text:
            return
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A process that starts now must never read half a file, nor load the temp file as a plugin.
    fd, temp = tempfile.mkstemp(dir=target.parent.parent, prefix=".hage-plugin.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(temp, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
        raise


def _write_standing(
    home: OpencodeHome, text: str | None, hage_session_id: str | None
) -> Path | None:
    """OpenCode reads the file at each prompt, and adds a message to the conversation when its
    path changes: the name is the hage session's, so a resume names the same path. One hage
    session never runs two processes at once."""
    if not text:
        return None
    home.standing.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = hage_session_id if hage_session_id and SAFE_NAME.fullmatch(hage_session_id) else None
    path = home.standing / f"{name or uuid.uuid4().hex}.md"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text)
    return path


def _excerpt(text: str | None) -> str | None:
    if not text or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= LABEL_CHARS else text[: LABEL_CHARS - 1] + "…"


def _offset(update: dict[str, Any]) -> int:
    return update["_meta"]["offset"]


def _is_title(update: dict[str, Any]) -> bool:
    return update.get("sessionUpdate") == "session_info_update"


def _key(update: dict[str, Any]) -> str:
    return "title" if _is_title(update) else str(_offset(update))


def _digest(update: dict[str, Any]) -> str:
    meta = {k: v for k, v in (update.get("_meta") or {}).items() if k != "offset"}
    body = json.dumps({**update, "_meta": meta}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:24]


def _is_new(update: dict[str, Any], mark: int, seen: dict[str, str]) -> bool:
    if _is_title(update):
        return seen.get("title") != _digest(update)
    return _offset(update) >= mark and seen.get(str(_offset(update))) != _digest(update)


def _turn_base(updates: list[dict[str, Any]], mark: int) -> int:
    last = max((_offset(u) for u in updates if not _is_title(u)), default=mark)
    return max(last - last % TURN_SPAN, mark)
