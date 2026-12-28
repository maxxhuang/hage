"""The `codex` (OpenAI Codex CLI) adapter: the read path (#381) and, for a session hage
starts, the control path over `codex app-server` (`CodexSession`, #383).

Measured on codex-cli 0.164.0 (`docs/research/codex-column.md`,
`docs/research/codex-daemon-facts.md`). What differs from the other agents:

- **A shared daemon is the writer.** A plain `codex` TUI runs its threads in a shared
  app-server daemon, which holds every thread's lock and rollout, also up to 30 min after
  the TUI quit. Such a thread is **live with no known terminal**; hage never ends the daemon.
- **One process, many sessions.** The daemon holds a lock per loaded thread, so
  `recognize_processes` gives a list.
- **The title is not in the rollout**: `session_index.jsonl`, else `state_5.sqlite` (#380).
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import shutil
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from hage.agent_api import (
    FORMAT_FIX,
    FORMAT_LOSS,
    STANDING_LOSS,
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
    ModelCatalog,
    OperationUnavailable,
    Origin,
    PaneStart,
    Paths,
    PermissionGate,
    Presence,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    UnsupportedOperation,
    UpdateSink,
    binary,
    config_flags,
    conversation_on_disk,
    diagnose_feature,
    folder,
    hook_fix,
    hook_off,
    in_folder,
    is_default_home,
    levels,
    names_below,
    needs,
    not_found,
    processes,
    read_only,
    read_records,
    subagent_jobs,
    with_subagents,
)

from . import doctor as codex_doctor
from . import hook as codex_hook
from . import jobs as codex_jobs
from . import models as codex_models
from . import plan as codex_plan
from . import skills as codex_skills
from . import subagents as codex_subagents
from . import titles as codex_titles
from .hook import CodexHook
from .session import CONFIG_KEYS, CodexSession, pages
from .transcripts import (
    codex_branch,
    codex_head,
    codex_identity,
    codex_records,
    codex_updates,
    turn_model,
)

HOME = codex_hook.codex_home()


LOCK_DIR = "thread-writer-locks"
LOCK = f"*/{LOCK_DIR}/*.lock"
ROLLOUT = "*/sessions/*/*/*/rollout-*.jsonl"
# `codex resume` options that take a value (`codex resume --help`, 0.164.0).
RESUME_VALUE_FLAGS = frozenset(
    {
        "-c",
        "--config",
        "--enable",
        "--disable",
        "--remote",
        "--remote-auth-token-env",
        "-i",
        "--image",
        "-m",
        "--model",
        "--local-provider",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-a",
        "--ask-for-approval",
        "-C",
        "--cd",
        "--add-dir",
    }
)


@dataclass(frozen=True)
class CodexSignature(ProcessSignature):
    """The daemon's updater (`codex app-server daemon …`) and `codex sandbox …`, which runs
    one command for a session, are codex but no session's process."""

    def matches(self, handle: ProcessHandle) -> bool:
        return (
            super().matches(handle)
            and tuple(handle.argv[1:3]) != ("app-server", "daemon")
            and handle.argv[1:2] != ("sandbox",)
            and (
                handle.argv[1:2] != ("app-server",)
                or "--managed-daemon" not in handle.argv
                or any(fnmatch(path, ROLLOUT) for path in handle.open_files)
            )
        )


# hage mode -> codex's approval policy, sandbox and reviewer (#379). The reviewer is always
# stated, so codex's own config never decides it; under `never` no call reaches it.
_MODES = {
    "auto": ("on-request", "workspace-write", "auto_review"),
    "default": ("on-request", "workspace-write", "user"),
    "bypassPermissions": ("never", "danger-full-access", "user"),
}
# The CLI flags of each mode.
MODES: dict[str, tuple[str, ...]] = {
    mode: ("-a", policy, "-s", sandbox, "-c", f'approvals_reviewer="{reviewer}"')
    for mode, (policy, sandbox, reviewer) in _MODES.items()
}
DEFAULT_MODE = "auto"
# codex has no effort flag: the effort goes through `-c` (#550).
CLI_CONFIG = {"model": ("-m", ""), "effort": ("-c", "model_reasoning_effort=")}
# codex's `codexErrorInfo` for a model it does not have, and the texts of its refusals of an
# effort: a model that does not take it (400, `reasoning.effort`), a workspace without it (403),
# and the one in the binary (#720, measured in #749).
MODEL_NOT_FOUND = "modelNotFound"
EFFORT_REFUSALS = (
    "reasoning.effort",
    "reasoning level isn't available",
    "is not supported for model",
)
# The params of each mode for `thread/start`, `thread/resume` and `thread/fork`.
APP_MODES: dict[str, dict[str, str]] = {
    mode: {"approvalPolicy": policy, "sandbox": sandbox, "approvalsReviewer": reviewer}
    for mode, (policy, sandbox, reviewer) in _MODES.items()
}
# The "Update available" dialog holds a new pane until Esc (measured, #375).
NO_UPDATE_CHECK = ("-c", "check_for_update_on_startup=false")
# A fork of a fork of …: the parents read before a fork's own records.
FORK_DEPTH = 8

CODEX = binary(
    "codex",
    Fix(
        "install the Codex CLI so that `codex` is on PATH",
        ("brew install --cask codex", "npm install -g @openai/codex"),
        override="HAGE_CODEX",
    ),
)
CREATE = Feature(
    "codex-create",
    "Create, resume and fork codex sessions",
    "required",
    "codex",
    "you cannot create, resume or fork codex sessions",
    (needs("codex"),),
)
DAEMON_ADVICE = (
    "Its threads are live with no known terminal: hage cannot focus, take over or move them."
    " Start codex with `codex --no-daemon`; `[features] daemon_auto_start = false` in"
    " ~/.codex/config.toml stops new daemons but not one that runs. hage does not change"
    " codex's config"
)


class CodexAdapter(AgentAdapter):
    command_keys, cwd_keys = ("cmd", "command"), ("workdir", "cwd")
    # It marks no steer: a message after a tool result, before the end, is one.
    steers_by_position = True
    records_reader = staticmethod(codex_records)
    reported_model = staticmethod(turn_model)
    glyph, brand, icon = "◎", "#000000", "icon.svg"
    agent_type = "codex"
    process_signature = CodexSignature(names=("codex",), live_files=(LOCK, ROLLOUT))
    # Herdr's codex hook reports the thread id, only from a TUI with no daemon (#375 §13).
    herdr_join_field = "agentSessionId"
    session_env = "CODEX_THREAD_ID"
    # hage's own `codex app-server` runs one session; a TUI's commands run in the shared daemon.
    driven_session_env = True
    config_at_next_prompt = True
    queue_only_channel = True
    queue_prompt_is_human = True
    channel_match_prompt = True
    default_mode = DEFAULT_MODE
    modes = tuple(MODES)

    # Foreign sessions only: on a thread hage drives over the app-server it steps aside
    # (`gated_in_band`, #378).
    hook = CodexHook()
    # `developerInstructions` at `thread/start` (#379), kept on resume and fork (measured).
    standing_route = "system-prompt"
    # `request_user_input` exists only in Plan mode (0.166.0); hage starts threads in default.
    question_tool = staticmethod(lambda origin: None)
    # hage's own FIFO queue: a `turn/start` during a turn would join it (#376). A Send during
    # a turn steers (`CodexSession.can_steer`).
    send_during_turn = "queue"
    ask_surfaces = (
        AskSurface(
            "P",
            "foreign",
            "the hook decides first: hage's reply; PostToolUse (ran) or Interrupt"
            " (not-run) for the call bound by PreToolUse; the shim's end (Esc, codex's"
            " exit, its hook timeout)",
            when="hage hook installed and trusted, approval policy on-request,"
            " approvals_reviewer user",
        ),
        AskSurface(
            "N",
            "foreign",
            "none: codex's own dialog or reviewer answers in its terminal",
            when="no hage hook, approvals_reviewer auto_review, approval policy never,"
            " or codex exec",
        ),
        AskSurface(
            "G",
            "created",
            "`serverRequest/resolved` (hage's answer, or codex's: an"
            " interrupt, the turn's end), or the app-server's exit; hage refuses a late"
            " answer",
            when="mode default (reviewer `user`)",
        ),
    )

    def __init__(self, home: str = HOME, command: Sequence[str] | None = None) -> None:
        self._home = os.path.expanduser(home)
        self._command = list(command or [os.environ.get("HAGE_CODEX") or "codex"])
        self._child_paths: dict[str, str] = {}
        self._queue_diagnosis: Any = None
        self._queue_diagnosis_lock = asyncio.Lock()

    async def queue_prompt(
        self, thread_id: str, text: str, hage_home: Path, **_: Any
    ) -> str | None:
        home = Path(self._home).expanduser()
        test_home = os.environ.get("HAGE_CODEX_QUEUE_HOME")
        if not is_default_home(hage_home) and (
            not test_home or home.resolve() != Path(test_home).expanduser().resolve()
        ):
            return "a custom hage home needs HAGE_CODEX_QUEUE_HOME set to CODEX_HOME"
        if (home / "app-server-control" / "app-server-control.sock").exists():
            return "codex's shared daemon socket exists"
        try:
            async with self._queue_diagnosis_lock:
                if self._queue_diagnosis is None:
                    checks, features = self.checks()
                    feature = next(f for f in features if f.id == "codex-queue")
                    self._queue_diagnosis = await asyncio.to_thread(
                        diagnose_feature, Paths(hage_home), checks, feature
                    )
            if self._queue_diagnosis.state != "available":
                return "codex queue is unavailable according to hage doctor"
            if (home / "app-server-control" / "app-server-control.sock").exists():
                return "codex's shared daemon socket exists"
            process = await asyncio.create_subprocess_exec(
                *self._command,
                "queue",
                "--thread",
                thread_id,
                "--message",
                text,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env={**os.environ, "CODEX_HOME": str(home)},
            )
            try:
                async with asyncio.timeout(10):
                    code = await process.wait()
            except TimeoutError:
                process.kill()
                await process.wait()
                return "codex queue timed out"
            return None if code == 0 else f"codex queue exited {code}"
        except OSError as exc:
            return str(exc)

    @property
    def presence(self) -> Presence:
        return Presence(("codex",), lambda: [Path(self.files.root)])

    @property
    def static_capabilities(self) -> Capabilities:
        return Capabilities(
            create=True, prompt=True, cancel=True, resume=True, fork=True, set_config=True
        )

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    @property
    def resume_linger(self) -> float:
        """One process; a resume right after a SIGKILL works (measured 0.164.0, #383)."""
        return 0.0

    def gate(self, mode: str | None) -> Gate:
        if (mode or DEFAULT_MODE) == "default":
            return Gate(
                coverage="partial",
                note="only what codex escalates out of its workspace-write sandbox"
                " asks; a command inside the sandbox runs with no ask",
            )
        if mode == "bypassPermissions":
            return Gate(coverage="none", note="no sandbox and no ask")
        return Gate(
            coverage="none",
            note="codex's own reviewer (auto_review) decides escalations; hage asks nothing",
        )

    # -- the control path: codex app-server -------------------------------------------

    def probe(self) -> None:
        program = self._command[0]
        missing = (
            not os.path.exists(program) if os.path.sep in program else shutil.which(program) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, CODEX, program))

    def _thread(
        self, mode: str | None, config: dict[str, str] | None
    ) -> tuple[str, dict[str, Any]]:
        mode = mode or DEFAULT_MODE
        if mode not in APP_MODES:
            raise OperationUnavailable(
                f"codex has no mode {mode!r}; it offers: {', '.join(APP_MODES)}"
            )
        unknown = sorted(set(config or {}) - set(CONFIG_KEYS))
        if unknown:
            raise OperationUnavailable(
                f"codex takes no config {', '.join(unknown)}; it takes: {', '.join(CONFIG_KEYS)}"
            )
        model = (config or {}).get("model")
        return mode, {**APP_MODES[mode], **({"model": model} if model else {})}

    async def _open(
        self,
        *,
        cwd: str,
        mode: str | None,
        config: dict[str, str] | None,
        on_update: UpdateSink,
        on_permission: PermissionGate | None,
        method: str,
        params: dict[str, Any],
        hage_session_id: str | None,
    ) -> CodexSession:
        mode, thread = self._thread(mode, config)
        self.probe()
        session = await CodexSession.open(
            [*self._command, "app-server"],
            cwd,
            on_update,
            self.session_capabilities("created"),
            mode,
            config or {},
            on_permission,
            method,
            {**params, **thread},
            env=self.session_id_env(hage_session_id),
        )
        session.rollout_of = self._rollout_of
        return session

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
    ) -> CodexSession:
        """`read_dirs` needs nothing: codex's sandbox limits writes, not reads."""
        params: dict[str, Any] = {"cwd": cwd}
        if standing:
            params["developerInstructions"] = standing
        return await self._open(
            cwd=cwd,
            mode=mode,
            config=config,
            on_update=on_update,
            on_permission=on_permission,
            method="thread/start",
            params=params,
            hage_session_id=hage_session_id,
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
    ) -> CodexSession:
        """The thread keeps its developer instructions, so `standing` is not sent again."""
        if replay:
            raise UnsupportedOperation("codex sends only new turns; its history is in the rollout")
        return await self._open(
            cwd=cwd,
            mode=mode,
            config=config,
            on_update=on_update,
            on_permission=on_permission,
            method="thread/resume",
            params={"threadId": agent_session_id, "cwd": cwd, "excludeTurns": True},
            hage_session_id=hage_session_id,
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
    ) -> CodexSession:
        """A busy parent is cut after its last complete turn (`lastTurnId` is inclusive). The
        child keeps the parent's developer instructions, so `standing` is not sent again."""
        params: dict[str, Any] = {"threadId": parent.agent_session_id, "cwd": parent.cwd}
        if parent.busy:
            last = last_complete_turn(parent.path)
            if last is None:
                raise OperationUnavailable(
                    "the parent has no complete turn yet: start the child blank"
                )
            params["lastTurnId"] = last
        return await self._open(
            cwd=parent.cwd,
            mode=mode,
            config=config,
            on_update=on_update,
            on_permission=on_permission,
            method="thread/fork",
            params=params,
            hage_session_id=hage_session_id,
        )

    async def model_catalog(self) -> ModelCatalog:
        """The picker's list (`includeHidden` false), from an app-server of its own."""
        listed = await pages(
            [*self._command, "app-server"], os.path.expanduser("~"), "model/list", {}
        )
        return codex_models.catalog(listed, codex_models.configured_model())

    def config_refusal(self, error: str, code: str | None = None) -> bool:
        """A model codex does not have, or an effort its model does not take. Any other error
        (a usage limit, a full model) keeps the held value."""
        return code == MODEL_NOT_FOUND or any(text in error for text in EFFORT_REFUSALS)

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        """For `hage.doctor.declare`."""
        unused = Fix("nothing to do if you do not use codex")
        index = os.path.join(self._home, codex_titles.INDEX)
        checks = (
            CODEX,
            Check(
                "codex-hook",
                "file",
                Fix(
                    "install hage's codex hook",
                    ("hage hook install --agent codex",),
                    auto=hook_fix("codex"),
                ),
                lambda paths: codex_doctor.hook_found(paths.home, self._command, self._home),
            ),
            folder("codex-sessions", self.files.root, unused),
            Check(
                "codex-session-index",
                "file",
                unused,
                lambda paths: codex_doctor.index_found(index),
            ),
            Check(
                "codex-state-db", "file", unused, lambda paths: codex_titles.db_found(self._home)
            ),
            Check(
                "codex-format",
                "file",
                FORMAT_FIX,
                lambda paths: codex_doctor.rollout_found(self._home),
            ),
            Check(
                "codex-daemon",
                "server",
                Fix(DAEMON_ADVICE),
                lambda paths: codex_daemon_found(self._home, processes()),
            ),
        )
        features = (
            CREATE,
            Feature(
                "codex-format",
                "Read codex rollouts in a tested format",
                "optional",
                "codex",
                FORMAT_LOSS,
                (needs("codex-format"),),
                show_found=True,
            ),
            Feature(
                "codex-queue",
                "Queue agent messages in live codex sessions",
                "optional",
                "codex",
                "live codex sessions have no agent message channel",
                (needs("codex", at_least=(0, 164, 0)),),
                gap="Only without a shared codex daemon socket; codex queue is experimental",
            ),
            Feature(
                "codex-standing",
                "Standing text from extensions in codex sessions",
                "optional",
                "codex",
                STANDING_LOSS,
                (needs("codex"),),
            ),
            Feature(
                "codex-reopen",
                "Open codex sessions in a terminal",
                "optional",
                "codex",
                "Open and Open in Herdr give no command that runs",
                (needs("codex"),),
            ),
            Feature(
                "codex-discover",
                "Discover codex sessions",
                "optional",
                "codex",
                "hage finds no codex sessions",
                (needs("codex-sessions"),),
            ),
            Feature(
                "codex-titles",
                "codex's own session names",
                "optional",
                "codex",
                "codex sessions show no name of codex's own",
                (needs("codex-session-index"),),
            ),
            Feature(
                "codex-older-titles",
                "codex's names for threads its index lacks",
                "optional",
                "codex",
                "older codex threads show no name of codex's own",
                (needs("codex-state-db"),),
            ),
            Feature(
                "codex-terminals",
                "Find the terminal of a codex session",
                "optional",
                "codex",
                "a codex session on codex's shared daemon is live with no known terminal:"
                " no Focus, Take over or Move to Herdr",
                (needs("codex-daemon"),),
            ),
            Feature(
                "codex-asks",
                "Answer asks from codex sessions hage did not start",
                "optional",
                "codex",
                "asks in codex sessions hage did not start stay in codex's own dialog",
                (needs("codex-hook"), needs("python3")),
                hook_off(codex_hook.state),
            ),
        )
        return checks, features

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """With no daemon, so the terminal is the thread's writer and Herdr can name it.
        `codex resume [OPTIONS] [SESSION_ID]`: the flags go before the id, as in a pane."""
        flags = config_flags(self.agent_type, row.get("config"), CLI_CONFIG, refuse=False)
        return ["codex", "resume", "--no-daemon", *flags, row["agentSessionId"]]

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """codex writes the rollout at the first prompt. Before it, `thread/resume` fails "no
        rollout found for thread id" (measured 0.164.0, 2026-10-31, #407)."""
        return conversation_on_disk(transcript_path, self._rollout_of, agent_session_id)

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart:
        """codex makes its id itself: hage learns it from Herdr or the sweep."""
        mode = mode or DEFAULT_MODE
        if mode not in MODES:
            raise OperationUnavailable(f"codex has no mode {mode!r}; it offers: {', '.join(MODES)}")
        head = ["codex", "resume", "--no-daemon"] if resume else ["codex", "--no-daemon"]
        tail = [resume] if resume else []
        flags = config_flags(self.agent_type, config, CLI_CONFIG)
        return PaneStart(
            argv=[
                *head,
                *NO_UPDATE_CHECK,
                *MODES[mode],
                *flags,
                *tail,
                *([prompt] if prompt else []),
            ],
            agent_session_id=resume,
            mode=mode,
        )

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        words = list(argv)
        if "--dangerously-bypass-approvals-and-sandbox" in words:
            return "bypassPermissions"
        if "--approve-for-me" in words:
            return "auto"
        pairs = set(zip(words, words[1:], strict=False))
        for mode, (policy, sandbox, reviewer) in _MODES.items():
            stated = {("-a", policy), ("-s", sandbox)}
            if policy != "never":
                stated.add(("-c", f'approvals_reviewer="{reviewer}"'))
            if stated <= pairs:
                return mode
        return None

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return next(iter(self.recognize_processes(handle)), None)

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        """A writer holds `thread-writer-locks/<id>.lock` and, from the first prompt, the
        rollout: a thread is a session once both are held (the auto-review prewarm thread
        never gets a rollout), unless it is a subagent's or an auto-review's thread. A rollout
        is created seconds before its head is written; until then it is not known which.
        The shared daemon writes threads with no terminal of its own. A TUI on the daemon
        holds neither; `codex resume <id>` on its argv names its thread."""
        if not self.process_signature.matches(handle):
            return []
        lock_folder = os.path.join(self._home, LOCK_DIR)
        locks = {
            _stem(p)[: -len(".lock")]
            for p in handle.open_files
            if fnmatch(p, LOCK) and in_folder(p, lock_folder)
        }
        # Check `codex_head` first: `owns` caches `is_child`, and an unwritten head would cache False.
        rollouts = {
            _stem(p)[-36:]: p
            for p in handle.open_files
            if fnmatch(p, ROLLOUT) and codex_head(p) and self.files.owns(p)
        }
        terminal = "none" if "--managed-daemon" in handle.argv else "own"
        found = [
            self._found(handle, thread_id, rollouts[thread_id], terminal)
            for thread_id in sorted(locks)
            if thread_id in rollouts
        ]
        if found:
            return found
        resumed = resumed_thread(handle.argv)
        path = self._rollout_of(resumed) if resumed else None
        return [self._found(handle, resumed, path, "view")] if resumed and path else []

    def _found(self, handle: ProcessHandle, thread_id: str, path: str, terminal: str) -> Discovered:
        _, cwd = codex_identity(path)
        return Discovered(
            agent_session_id=thread_id,
            path=path,
            cwd=cwd or "",
            last_activity_at=self.files.wrote(path),
            pid=handle.pid,
            terminal=terminal,
        )

    def transcript_for(self, agent_session_id: str) -> str | None:
        return self._rollout_of(agent_session_id)

    def _rollout_of(self, thread_id: str) -> str | None:
        found = glob.glob(
            os.path.join(
                self.files.root, "*", "*", "*", f"rollout-*-{glob.escape(thread_id)}.jsonl"
            )
        )
        return found[0] if found else None

    def conversation_ids(self) -> set[str]:
        """Each id that `rollout-*-<id>.jsonl` can match: the id and the time hold `-`."""
        head = len("rollout-")
        stems = (
            n[:-6]
            for n in names_below(self.files.root, 3, hidden=False)
            if n.startswith("rollout-") and n.endswith(".jsonl")
        )
        return {s[i + 1 :] for s in stems for i in range(head, len(s)) if s[i] == "-"}

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet. A child's own children are in its rollout."""
        path = transcript_path or (agent_session_id and self._rollout_of(agent_session_id))
        if not path:
            return None
        return [sub for sub, _ in self._levels(path)]

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's jobs are in its own rollout,
        and its parent lists them (#410): a child stored as a session lists none."""
        path = transcript_path or (agent_session_id and self._rollout_of(agent_session_id))
        if not path:
            return None
        if is_child(path):
            return []
        return codex_jobs.background_jobs(path) + subagent_jobs(
            self._levels(path), lambda sub, rollout: codex_jobs.background_jobs(rollout)
        )

    def branch(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> str | None:
        return codex_branch(transcript_path)

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's uses are in its own rollout,
        and its parent lists them: a child stored as a session lists none."""
        path = transcript_path or (agent_session_id and self._rollout_of(agent_session_id))
        if not path:
            return None
        if is_child(path):
            return []
        return with_subagents(
            codex_skills.skill_uses(path),
            self._levels(path),
            lambda sub, rollout: codex_skills.skill_uses(rollout),
        )

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        """None: no plan, or no rollout yet. A child stored as a session shows none: only the
        root session's plan is its progress."""
        path = transcript_path or (agent_session_id and self._rollout_of(agent_session_id))
        if not path or is_child(path):
            return None
        return codex_plan.plan(path)

    def _levels(self, path: str) -> Iterator[tuple[dict[str, Any], str | None]]:
        """Each level's subagents, with its own rollout."""
        return levels(
            read=lambda rollout: codex_subagents.subagents(rollout, self._child_rollout),
            start=path,
            key_of=lambda sub, near: self._child_rollout(sub["id"], near),
        )

    def _child_rollout(self, thread_id: str, near: str) -> str | None:
        """A child's rollout is most often in its parent's day folder; a found one stays."""
        if thread_id not in self._child_paths:
            found = glob.glob(
                os.path.join(
                    glob.escape(os.path.dirname(near)), f"rollout-*-{glob.escape(thread_id)}.jsonl"
                )
            )
            path = found[0] if found else self._rollout_of(thread_id)
            if not path:
                return None
            self._child_paths[thread_id] = path
        return self._child_paths[thread_id]

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=os.path.join(self._home, "sessions"),
            depth=3,
            identity=codex_identity,
            normalize=codex_updates,
            pattern="rollout-*.jsonl",
            subagent=is_child,
            companions=self._subagent_rollouts,
            compaction_markers=(b'"type":"compacted"',),
        )

    def _subagent_rollouts(self, path: str) -> list[str]:
        return codex_subagents.transcripts(path, self._child_rollout)

    def reported_title(self, agent_session_id: str) -> str | None:
        return codex_titles.title(self._home, agent_session_id)

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        return self.files.enumerate(since)

    def inventory_sessions(self) -> Iterable[Discovered]:
        return self.files.inventory(
            companions=codex_subagents.inventory_companions(self.files.root)
        )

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

    def read_records(
        self, path: str, upto: int | None = None, depth: int = 0
    ) -> list[dict[str, Any]]:
        """A fork's history starts in its parent's file (`history_base`), so the parent's
        records up to the fork come first (#380)."""
        base = codex_head(path).get("history_base") or {}
        parent = self._rollout_of(base["thread_id"]) if base.get("thread_id") else None
        before = (
            self.read_records(parent, base.get("end_byte_offset"), depth + 1)
            if parent and depth < FORK_DEPTH
            else []
        )
        return before + read_records(path, codex_updates, upto)


def codex_daemon_found(
    home: str, processes: dict[int, tuple[int, tuple[str, ...]]] | None
) -> Found:
    """Whether codex's shared daemon of this home runs. hage only suggests; it never writes
    codex's config (#385)."""
    looked_for = "no codex shared daemon running"
    if processes is None:
        return Found("unknown", looked_for, reason="`ps` did not answer")
    homes = {home, os.path.realpath(home)}
    pids = sorted(
        pid
        for pid, (_, argv) in processes.items()
        if argv
        and any(argv[0].startswith(h + os.sep) for h in homes)
        and "--managed-daemon" in argv
    )
    if not pids:
        return Found("ok", looked_for, "none runs")
    return Found(
        "broken",
        looked_for,
        f"pid {', '.join(map(str, pids))}",
        reason=f"codex's shared daemon runs (pid {', '.join(map(str, pids))})",
    )


def last_complete_turn(path: str) -> str | None:
    """The id of the rollout's last `task_complete` turn."""
    last = None
    with open(path, "rb") as fh:
        for raw in fh:
            if b'"task_complete"' not in raw:
                continue
            try:
                payload = json.loads(raw).get("payload") or {}
            except ValueError:
                continue
            if payload.get("type") == "task_complete" and payload.get("turn_id"):
                last = str(payload["turn_id"])
    return last


def resumed_thread(argv: Sequence[str]) -> str | None:
    """The id in `codex [flags] resume [flags] <id> [prompt]`, else None."""
    words = list(argv[1:])
    if "resume" not in words:
        return None
    rest = words[words.index("resume") + 1 :]
    skip = False
    for word in rest:
        if skip:
            skip = False
        elif word in RESUME_VALUE_FLAGS:
            skip = True
        elif not word.startswith("-"):
            return word
    return None


def _stem(path: str) -> str:
    name = os.path.basename(path)
    return name[: -len(".jsonl")] if name.endswith(".jsonl") else name


_child_or_not: dict[str, bool] = {}


def is_child(path: str) -> bool:
    """A subagent's rollout (also the auto-review "guardian") names its source in the head,
    which never changes."""
    if path not in _child_or_not:
        try:
            source = codex_head(path).get("source")
        except OSError:
            return False
        _child_or_not[path] = isinstance(source, dict) and "subagent" in source
    return _child_or_not[path]
