"""The `agy` (Antigravity CLI) adapter.

agy has no ACP. A foreign session is read-only; an app-created one is driven over
`agy -p` stream-json by an `AgySession` (#100). It differs from the other agents in three
measured ways (`docs/research/agy-column.md`): it is a native binary; a live process holds
`presence/<id>.lock` and never its transcript; and no record carries the conversation id or
the cwd.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import partial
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
    Gate,
    ModelCatalog,
    OperationUnavailable,
    Origin,
    PaneStart,
    PermissionGate,
    Presence,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    UnsupportedOperation,
    UpdateSink,
    agent_skill,
    binary,
    config_flags,
    dead_hooks,
    flag_value,
    folder,
    in_folder,
    last_wrote,
    levels,
    needs,
    not_found,
    read_only,
    subagent_jobs,
    terminal_standing,
    with_subagents,
)
from hage.agent_api import hook as hook_check

from . import hook as agy_hook
from . import jobs as agy_jobs
from . import models as agy_models
from . import plan as agy_plan
from . import policy as agy_policy
from . import schedules as agy_schedules
from . import skills as agy_skills
from . import subagents as agy_subagents
from . import summaries as agy_summaries
from .session import CONFIG_FLAGS, REFUSED_CONFIG, AgySession
from .transcripts import (
    agy_cwd,
    agy_identity,
    agy_records,
    agy_updates,
    first_record_format,
)

HOME = "~/.gemini/antigravity-cli"

AGY = binary(
    "agy", Fix("install the Antigravity CLI so that `agy` is on PATH", override="HAGE_AGY")
)
CREATE = Feature(
    "agy-create",
    "Create, resume and reopen agy sessions",
    "required",
    "agy",
    "you cannot create, resume or reopen agy sessions",
    (needs("agy"),),
)

# agy's own mode names. No mode changes agy's policy, so none changes the gate.
MODES = ("accept-edits", "plan")
DEFAULT_MODE = "accept-edits"
PANE_CONFIG = {key: (flag, "") for key, flag in CONFIG_FLAGS.items()}
# agy 1.4.0 refuses these as the first word of a stream-json prompt, any case, with or
# without arguments, and then exits 2 (measured, #229). `/help` lists the first twelve
# and their aliases; the rest are TUI-only. An unknown `/name` goes to the model.
CLI_COMMANDS = frozenset(
    {
        "agents",
        "changelog",
        "config",
        "settings",
        "credits",
        "effort",
        "help",
        "hooks",
        "model",
        "permissions",
        "plugin",
        "skills",
        "usage",
        "quota",
        "add-dir",
        "artifact",
        "btw",
        "clear",
        "codesearch",
        "context",
        "conversation",
        "copy",
        "diff",
        "exit",
        "feedback",
        "fork",
        "keybindings",
        "logout",
        "mcp",
        "open",
        "quit",
        "remote-control",
        "resume",
        "rewind",
        "search",
        "statusline",
        "tasks",
        "voice",
    }
)


class AgyAdapter(AgentAdapter):
    command_keys, cwd_keys = ("CommandLine", "command"), ("Cwd", "cwd")
    # It marks no steer: a message after a tool result, before the end, is one.
    steers_by_position = True
    records_reader = staticmethod(agy_records)
    glyph, brand, icon = "◆", "#3186FF", "icon.svg"
    pane_asks = (
        "Its asks reach hage only for the tools in Settings → agy → Tools:"
        " answer the rest in the pane."
    )
    interrupt_title = "restarts agy; the conversation continues"
    agent_type = "agy"
    process_signature = ProcessSignature(
        names=("agy",), live_files=("*/antigravity-cli/presence/*.lock",)
    )
    # Herdr's antigravity_cli hook reports the conversationId.
    herdr_join_field = "agentSessionId"
    session_env = None
    driven_session_env = True
    terminal_session_env = True
    config_at_next_prompt = True
    # No system-prompt flag or hook (#349).
    standing_route = None
    # `ask_question` is observe only, and `-p` skips it.
    question_tool = staticmethod(lambda origin: None)
    default_mode = DEFAULT_MODE
    modes = MODES
    hook = agy_hook.AgyHook()
    # One process runs one turn per stdin line, so a Send during a turn is the next turn.
    send_during_turn = "queue"

    def __init__(self, home: str = HOME, command: Sequence[str] | None = None) -> None:
        self._home = os.path.expanduser(home)
        self._command = list(command or [os.environ.get("HAGE_AGY") or "agy"])
        # The daemon's home: whether its hook is installed decides the gate of an agy it starts.
        self.hage_home: Path | None = None

    @property
    def presence(self) -> Presence:
        return Presence(("agy",), lambda: [Path(self._home)])

    @property
    def static_capabilities(self) -> Capabilities:
        return Capabilities(create=True, prompt=True, cancel=True, resume=True, set_config=True)

    def refuse_prompt(self, text: str) -> str | None:
        """Why hage does not send this prompt to `agy -p`: one of agy's own commands ends
        the process there. A skill's `/name` is sent."""
        word = text.split(maxsplit=1)[0] if text.strip() else ""
        if word.startswith("/") and word[1:].lower() in CLI_COMMANDS:
            return f"agy runs its own commands only in its TUI: {word}"
        return None

    @property
    def resume_linger(self) -> float:
        return 0.0

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    ask_surfaces = (
        AskSurface(
            "P",
            "foreign",
            "the hook decides first: hage's reply, or the hook's death (Esc, kill,"
            " timeout), which agy reads as a deny",
            when="hage hook installed, the tool on hage's agy list, agy's policy"
            " always-proceed (unknown: Deny or let agy decide)",
        ),
        AskSurface(
            "P",
            "created",
            "the hook is the only gate (`--dangerously-skip-permissions`):"
            " Allow or Deny, no Deadline; agy's hook timeout denies",
            when="hage hook installed, the tool on hage's agy list",
        ),
        AskSurface(
            "O",
            "foreign",
            "`ask_question`: the next PostToolUse, PostInvocation or Stop",
            when="hage hook installed",
        ),
        AskSurface(
            "O",
            "foreign",
            "agy's own dialog, seen only in its debug log: its answer line (Yes, No),"
            " the transcript's ERROR record (No), its Esc line, PostToolUse, the next"
            " PreInvocation, or agy's exit",
            when="hage hook installed, agy's TUI, a call agy's policy gates",
        ),
        AskSurface("N", "foreign", "none", when="no hook, or the tool not on hage's list"),
    )

    def gate(self, mode: str | None) -> Gate:
        return Gate(
            coverage="partial",
            note="hage gates only the tools on its list. An agy that hage starts runs"
            " every other tool with no ask; on a foreign agy under a gating policy"
            " (request-review, strict) hage can only deny",
        )

    def reported_title(self, agent_session_id: str) -> str | None:
        summary = agy_summaries.read(self._home).get(agent_session_id)
        return summary.title or None if summary else None

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        flags = config_flags(self.agent_type, row.get("config"), PANE_CONFIG, refuse=False)
        return ["agy", "--conversation", row["agentSessionId"], *flags]

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """An agy that hage starts makes the conversation at `init`, before any prompt
        (`conversations/<id>.db`, no transcript), and `--conversation <id>` resumes it
        (measured 1.4.11, 2026-10-31, #407)."""
        return True

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart:
        """agy makes its id at the first prompt and ignores one given at start (#185): hage
        learns it when agy runs its first prompt, given here or typed in the pane later."""
        mode = mode or DEFAULT_MODE
        if mode not in MODES:
            raise OperationUnavailable(f"agy has no mode {mode!r}; it offers: {', '.join(MODES)}")
        flags = config_flags(self.agent_type, config, PANE_CONFIG)
        if resume:
            return PaneStart(
                argv=[
                    "agy",
                    "--conversation",
                    resume,
                    "--mode",
                    mode,
                    *flags,
                    *(["-i", prompt] if prompt else []),
                ],
                agent_session_id=resume,
                mode=mode,
            )
        return PaneStart(
            argv=["agy", "--mode", mode, *flags, *(["-i", prompt] if prompt else [])],
            agent_session_id=None,
            mode=mode,
        )

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        mode = flag_value(argv, "--mode")
        return mode if mode in MODES else None

    @property
    def files(self) -> FileSource:
        return FileSource(
            root=_brain(self._home),
            depth=3,
            identity=agy_identity,
            normalize=agy_updates,
            pattern="transcript.jsonl",
            subagent=lambda path: agy_subagents.is_child(self._home, path),
            compaction_markers=(b'"type":"CHECKPOINT"',),
        )

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        """The held lock names the conversation; a resumed one also has it on the argv.
        A new conversation may have no transcript yet, so `path` can be `None`. Only files
        under this home count."""
        if not self.process_signature.matches(handle):
            return None
        locks = [p for p in handle.open_files if self.process_signature.holds(p)]
        own = [p for p in locks if in_folder(p, _presence(self._home))]
        if locks and not own:
            return None
        conversation_id = (
            os.path.basename(own[0])[: -len(".lock")]
            if own
            else self._own_conversation(_argv_conversation(handle.argv))
        )
        if not conversation_id:
            return None
        transcript = _transcript(self._home, conversation_id)
        path = transcript if os.path.exists(transcript) else None
        cwd = handle.cwd or agy_cwd(self._home, conversation_id) or ""
        return Discovered(
            agent_session_id=conversation_id,
            path=path,
            cwd=cwd,
            last_activity_at=last_wrote(path, agy_updates) if path else 0.0,
            pid=handle.pid,
        )

    def _own_conversation(self, conversation_id: str | None) -> str | None:
        """The id, when this home has the conversation: agy writes `conversations/<id>.db`
        at `init` (#407), `brain/<id>` at the first step."""
        if conversation_id and (
            os.path.exists(_conversation_db(self._home, conversation_id))
            or os.path.isdir(os.path.join(_brain(self._home), conversation_id))
        ):
            return conversation_id
        return None

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: neither the conversation id nor its transcript is known yet."""
        conversation_id = agent_session_id or (
            transcript_path and Path(transcript_path).parents[2].name
        )
        if not conversation_id:
            return None
        return [sub for sub, _ in self._levels(conversation_id)]

    def schedules(
        self,
        transcript_path: str | None,
        agent_session_id: str | None = None,
        cwd: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. The schedules die with the process: agy has
        no file to rebuild them from (`extensions/agy/schedules.py`)."""
        conversation_id = agent_session_id or (
            transcript_path and Path(transcript_path).parents[2].name
        )
        return agy_schedules.schedules(self._home, conversation_id) if conversation_id else None

    def cancel_schedule_prompt(self, schedule: dict[str, Any]) -> str | None:
        """A cron is a task, and `manage_task` kills it (measured 1.5.23, #768). A timer, and a cron
        without `IsDaemon`, are not offered: agy holds the turn that made it on its stream (until the
        timer fires, or the cron's last run), so the session is busy."""
        if schedule.get("source") != "agy-cron" or not schedule.get("isDaemon"):
            return None
        return (
            f'Call the manage_task tool once with Action "kill" and TaskId "{schedule["id"]}",'
            " then reply OK."
        )

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's jobs are in its own
        conversation, and its parent lists them (#410): a child stored as a session lists
        none."""
        conversation_id = agent_session_id or (
            transcript_path and Path(transcript_path).parents[2].name
        )
        jobs = agy_jobs.background_jobs(self._home, conversation_id) if conversation_id else None
        if jobs is None:
            return None
        transcript = _transcript(self._home, conversation_id)
        if agy_subagents.is_child(self._home, str(transcript)):
            return []
        return jobs + subagent_jobs(
            self._levels(conversation_id),
            lambda sub, cid: agy_jobs.background_jobs(self._home, cid),
        )

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict[str, Any]] | None:
        """None: no transcript yet, as `subagents`. A subagent's uses are in its own
        conversation, and its parent lists them: a child stored as a session lists none."""
        conversation_id = agent_session_id or (
            transcript_path and Path(transcript_path).parents[2].name
        )
        uses = agy_skills.skill_uses(self._home, conversation_id) if conversation_id else None
        if uses is None:
            return None
        if agy_subagents.is_child(self._home, str(_transcript(self._home, conversation_id))):
            return []
        return with_subagents(
            uses,
            self._levels(conversation_id),
            lambda sub, cid: agy_skills.skill_uses(self._home, cid),
        )

    def plan(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> dict[str, Any] | None:
        """None: no `task.md` (agy writes one only in planning mode). A child conversation
        stored as a session shows none."""
        conversation_id = agent_session_id or (
            transcript_path and Path(transcript_path).parents[2].name
        )
        if not conversation_id or agy_subagents.is_child(
            self._home, str(_transcript(self._home, conversation_id))
        ):
            return None
        return agy_plan.plan(self._home, conversation_id)

    def _levels(self, conversation_id: str) -> Iterator[tuple[dict[str, Any], str]]:
        """Each level's subagents, with its own conversation id."""
        return levels(
            read=lambda cid: agy_subagents.subagents(self._home, cid),
            start=conversation_id,
            key_of=lambda sub, _: sub["id"],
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
        fires = partial(agy_updates, scheduled=agy_schedules.task_ids(path))
        return self.files.read(path, cursor, budget, normalize=fires)

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        return self.files.read_tail(path, budget)

    def latest_compaction(self, path: str) -> Cursor | None:
        return self.files.latest_compaction(path)

    def read_records(self, path: str) -> list[dict[str, Any]]:
        return self.files.records(path)

    def checks(self) -> tuple[tuple[Check, ...], tuple[Feature, ...]]:
        """For `hage.doctor.declare`."""
        unused = Fix("nothing to do if you do not use agy")
        route, terminal = terminal_standing("agy", agy_hook.state, needs("python3"))
        skill_file, skill = agent_skill(agy_hook.SKILL)
        dead, no_dead = dead_hooks("agy", agy_hook.dead_homes)
        return (
            (
                AGY,
                hook_check("agy-hook", "agy", agy_hook.state),
                dead,
                route,
                skill_file,
                Check(
                    "agy-summaries-db", "file", unused, lambda paths: agy_summaries.look(self._home)
                ),
                Check(
                    "agy-format",
                    "file",
                    FORMAT_FIX,
                    lambda paths: first_record_format(self._home),
                ),
                folder("agy-sessions", self.files.root, unused),
            ),
            (
                CREATE,
                Feature(
                    "agy-asks",
                    "Answer asks from agy sessions hage did not start",
                    "optional",
                    "agy",
                    "asks in agy sessions hage did not start stay in their own terminal",
                    (needs("agy-hook"), needs("python3")),
                ),
                Feature(
                    "agy-titles",
                    "agy's own session titles",
                    "optional",
                    "agy",
                    "agy sessions show no title of agy's own",
                    (needs("agy-summaries-db"),),
                ),
                Feature(
                    "agy-format",
                    "Read agy transcripts in a tested format",
                    "optional",
                    "agy",
                    FORMAT_LOSS,
                    (needs("agy-format"),),
                    show_found=True,
                ),
                Feature(
                    "agy-discover",
                    "Discover agy sessions",
                    "optional",
                    "agy",
                    "hage finds no agy sessions",
                    (needs("agy-sessions"),),
                ),
                Feature(
                    "agy-standing",
                    "Standing text from extensions in agy sessions",
                    "optional",
                    "agy",
                    STANDING_LOSS,
                    (),
                    off=lambda paths: (
                        "hage has no route for it yet: agy has no system-prompt flag; the"
                        " SessionStart hook (agy-terminal-standing) gives the text instead"
                    ),
                ),
                terminal,
                skill,
                no_dead,
            ),
        )

    # -- the control path: agy -p stream-json ---------------------------

    async def model_catalog(self) -> ModelCatalog:
        return await agy_models.catalog(self._command, self._home)

    def config_refusal(self, error: str, code: str | None = None) -> bool:
        return REFUSED_CONFIG.search(error) is not None

    def probe(self) -> None:
        program = self._command[0]
        missing = (
            not os.path.exists(program) if os.path.sep in program else shutil.which(program) is None
        )
        if missing:
            raise OperationUnavailable(not_found(CREATE, AGY, program))

    def _argv(self, mode: str | None, config: dict[str, str] | None) -> tuple[str, list[str]]:
        mode = mode or DEFAULT_MODE
        if mode not in MODES:
            raise OperationUnavailable(f"agy has no mode {mode!r}; it offers: {', '.join(MODES)}")
        unknown = sorted(set(config or {}) - set(CONFIG_FLAGS))
        if unknown:
            raise OperationUnavailable(
                f"agy takes no config {', '.join(unknown)}; it takes: {', '.join(CONFIG_FLAGS)}"
            )
        flags = [agy_policy.SKIP_FLAG] if self._hook_gates() else []
        return mode, [
            *self._command,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--mode",
            mode,
            *flags,
        ]

    def _skills_argv(self) -> list[str]:
        return [*self._command, "-p", "/skills", "--output-format", "json"]

    def _hook_gates(self) -> bool:
        """With hage's hook installed, `--dangerously-skip-permissions` makes it the only gate:
        a deny is final, and an allow or no decision runs the call (#172, #174). Without it
        the flag would gate nothing, so agy's own policy stays."""
        return self.hage_home is not None and agy_hook.state(self.hage_home)["available"]

    async def fork_session(self, **kwargs: object) -> object:
        raise UnsupportedOperation("agy forks only inside its own TUI (/fork)")

    async def create_session(
        self,
        *,
        cwd: str,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission: PermissionGate | None = None,
        read_dirs: Sequence[str] = (),
        hage_session_id: str | None = None,
    ) -> AgySession:
        """`on_permission` is not used: agy asks through its hook, never on this path."""
        self.probe()
        mode, argv = self._argv(mode, config)
        return await AgySession.start(
            argv,
            cwd,
            on_update,
            self.session_capabilities("created"),
            mode,
            config or {},
            skills_argv=self._skills_argv(),
            home=self._home,
            env=self.session_id_env(hage_session_id),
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
        hage_session_id: str | None = None,
    ) -> AgySession:
        if replay:
            raise UnsupportedOperation(
                "agy prints only new steps; its history is in the transcript"
            )
        self.probe()
        mode, argv = self._argv(mode, config)
        return await AgySession.start(
            argv,
            cwd,
            on_update,
            self.session_capabilities("created"),
            mode,
            config or {},
            conversation_id=agent_session_id,
            skills_argv=self._skills_argv(),
            home=self._home,
            env=self.session_id_env(hage_session_id),
        )


def _brain(home: str) -> str:
    return os.path.join(home, "brain")


def _presence(home: str) -> str:
    return os.path.join(home, "presence")


def _conversation_db(home: str, conversation_id: str) -> str:
    return os.path.join(home, "conversations", f"{conversation_id}.db")


def _transcript(home: str, conversation_id: str) -> str:
    return os.path.join(
        _brain(home), conversation_id, ".system_generated", "logs", "transcript.jsonl"
    )


def _argv_conversation(argv: tuple[str, ...]) -> str | None:
    for flag, value in zip(argv, argv[1:], strict=False):
        if flag == "--conversation":
            return value
    return None
