"""The agent adapter seam.

Each agent type gets one adapter, which declares its own capabilities at two
levels: static (what this agent type can ever do) and per-session (derived from
origin, so "foreign is read-only" is one line inside the adapter rather than a
branch in the daemon).
"""

from __future__ import annotations

import fnmatch
import inspect
import json
import os
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from ..agent_skill import AgentSkill
from .hook_files import copy_shim

if TYPE_CHECKING:
    from .models import ModelCatalog, ReportedModel

Origin = Literal["created", "foreign"]
# A steer's answer: `injected` joined the running turn; `refused`, a turn runs and the agent
# would not take the steer; `idle`, no agent turn runs.
SteerResult = Literal["injected", "refused", "idle"]


def steer_result_of(reply: Mapping[str, Any] | None) -> SteerResult:
    """A `_session/steering` reply as a steer result: `idle` and `promptRequired` are idle."""
    outcome = (reply or {}).get("outcome")
    if outcome == "injected":
        return "injected"
    return "idle" if outcome in ("idle", "promptRequired") else "refused"


UpdateSink = Callable[[dict[str, Any]], None]
StandingRoute = Literal["system-prompt", "before_agent_start", "first-prompt"] | None
SESSION_ID_ENV = "HAGE_SESSION_ID"
HOME_ENV = "HAGE_HOME"


def own_session_env(hage_session_id: str | None, hage_home: Path | None) -> dict[str, str]:
    """The hage session id and its daemon's home, for an agent's environment (#583). They go
    together: an id given to another daemon's `hage` would name nothing, or the wrong session."""
    if not hage_session_id:
        return {}
    return {SESSION_ID_ENV: hage_session_id, **({HOME_ENV: str(hage_home)} if hage_home else {})}


# Given the verbatim `toolCall` and the options the agent offered, return the chosen
# `optionId` — or None, which is **cancellation**, not denial. The adapter carries the
# ask out and the answer back; deciding is the daemon's, and ultimately a human's.
PermissionGate = Callable[[dict[str, Any], list[dict[str, Any]]], Awaitable[str | None]]


class Choice(str):
    """The chosen `optionId`, with a Question's answers (question text to answer): a gate
    that is not ACP (codex's app-server) sends the answers back itself."""

    answers: dict[str, str] | None

    def __new__(cls, option_id: str, answers: dict[str, str] | None = None) -> Choice:
        choice = super().__new__(cls, option_id)
        choice.answers = answers
        return choice


@dataclass(frozen=True)
class ProcessHandle:
    """What discovery hands an adapter instead of a bare pid.

    Getting from a process to a handle is uniform across agents and belongs to
    discovery — including the expensive part: `open_files` is gathered once for the
    whole sweep rather than per process. Getting from a handle to session material is
    irreducibly per-agent and belongs to the adapter.
    """

    pid: int
    argv: tuple[str, ...]
    open_files: tuple[str, ...] = ()
    # From the same `lsof` call, so only for processes whose agent declares live files.
    cwd: str | None = None
    ppid: int | None = None
    # Epoch seconds, from `ps` `etime`: whole seconds, so at most this, never later.
    started_at: float | None = None

    def runs(self, name: str, interpreters: Iterable[str] = ()) -> bool:
        """Is this process running that program, directly or under one of `interpreters`?

        Only the executable counts, not any argument that happens to look like one: a
        `ps` line is split on whitespace, so a python `-c` snippet containing the word
        `pi` would otherwise be counted as a live agent. A wrong count here is not
        cosmetic — "N live agents I cannot name" is a claim about the fleet.
        """
        for token in self.argv[:2]:
            if token == name or token.endswith("/" + name):
                return True
            # An interpreter's own name never identifies the agent; look one further.
            if os.path.basename(token) not in interpreters:
                break
        return False


@dataclass(frozen=True)
class ProcessSignature:
    """How an agent's live process looks from outside, declared by its adapter.

    Discovery builds its one `lsof` call from the union of these, and `runs()` looks past
    only these interpreters, so a new agent cannot be forgotten in either place.
    """

    names: tuple[str, ...]
    interpreters: tuple[str, ...] = ()
    # Patterns (fnmatch, on the full path) of files a live process holds open for its
    # session. Empty when the route from pid to session is something else (a heartbeat).
    live_files: tuple[str, ...] = ()

    def matches(self, handle: ProcessHandle) -> bool:
        return any(handle.runs(name, self.interpreters) for name in self.names)

    def holds(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, pattern) for pattern in self.live_files)


@dataclass(frozen=True)
class Discovered:
    """A session found on disk or in the process table, before the app adopts it.

    `cwd` comes from the file's head, never from its directory slug: the slug encoding
    is lossy for both agents. `pid` is set only where a live process was actually
    matched to this session — never inferred from recency or from a shared directory.
    """

    agent_session_id: str
    path: str | None
    cwd: str
    last_activity_at: float
    pid: int | None = None
    # `own`: the pid writes the session in its own terminal. `none`: it writes it with no
    # terminal of its own (codex's shared daemon): live with no known terminal, and hage
    # never ends it. `view`: a terminal that shows the session but does not write it.
    terminal: Literal["own", "none", "view"] = "own"


@dataclass(frozen=True)
class Cursor:
    """A resumable position in a transcript, plus what makes it checkable.

    A cached derivation is only valid over immutable input, and a transcript is not
    purely append-only: one agent rewrites a fixed 256-byte title slot in place, and
    compaction rewrites history outright. So the cursor carries enough to prove the
    prefix it read is still the prefix that is there.
    """

    offset: int = 0
    inode: int = 0
    size: int = 0
    head_hash: str = ""
    # A store's resume point: `mark` and `seen` (offset -> digest), `summary_digest`, `more`.
    # `snapshot`: the position is a store's version, not a byte offset.
    mark: int = 0
    seen: dict[str, str] = field(default_factory=dict)
    summary_digest: str = ""
    more: bool = False
    snapshot: bool = False
    # The last journal seq a store read showed: a refused turn is in no store (#890).
    journal: int = 0


@dataclass(frozen=True)
class ReadResult:
    """What a read returned, and how much of the truth it is.

    `read_at` and `activity_at` are both carried because they answer different
    questions: when the app looked, and when the agent last wrote. "The file grew" is
    never reported as "caught up".
    """

    updates: list[dict[str, Any]]
    cursor: Cursor
    read_at: float
    activity_at: float
    # The prefix changed under the cursor — compaction, rotation, or a different file
    # at the same path. What was read before is not what is there now.
    reset: bool = False
    # A byte cap stopped the read short of the end. The fleet measured ~113 MB; a read
    # that quietly swallowed a 22 MB session would be the thing this app exists not to do.
    truncated: bool = False


@dataclass(frozen=True)
class TestedWith:
    """The agent version on which the last `just test-real` passed every real-agent test of the
    agent, and the date of that run. `check`: the doctor check whose version it is. `None`
    version and date: not tested yet."""

    __test__ = False

    check: str
    version: str | None = None
    date: str | None = None


def install_hook(part: HookPart, home: Path, socket_path: Path) -> dict[str, Any]:
    """What `hage hook install` does for one agent: its hook, and the hage skill when the agent
    has one. The daemon's handler and `hage setup` both call it."""
    result = part.install(home, socket_path)
    skill = getattr(part, "skill", None)
    return {**result, "skill": skill.install(home) if skill else None}


@dataclass(frozen=True)
class Presence:
    """What shows that an agent is on this machine. `checks`: the ids of the agent's own binary
    checks; any one found means installed. `data`: files or folders that only the agent writes."""

    checks: tuple[str, ...]
    data: Callable[[], Iterable[Path]]


def tested_file(adapter: object) -> Path:
    return Path(inspect.getfile(type(adapter))).with_name("tested.json")


class UnsupportedOperation(Exception):
    """Static: this agent type can never do this. A caller bug."""


class OperationUnavailable(Exception):
    """Environmental: possible in principle, not right now. A visible condition on the session.
    `code` is the agent's own error code, when it sends one (codex's `codexErrorInfo`)."""

    def __init__(self, reason: str, code: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


@dataclass(frozen=True)
class Gate:
    """What an agent's permission gate actually covers, in a given mode.

    Separate from `Capabilities`, which says what the *app* may do. This says what
    the *agent* will stop and ask about — a fact the app can only report, never
    change. Measured per agent: `claude` routes every tool through its gate, while
    `omp` routes only `bash`, `delete` and `move`: file writes, `eval`, `task` and
    every call a subagent makes run untouched.
    """

    # `unobserved` is not a weaker `none`: `none` says the gate is off, `unobserved`
    # says the app never drives this agent, so the question does not arise.
    coverage: Literal["none", "partial", "full", "unobserved"]
    note: str | None = None
    # `per-tool` is measured: omp caches a standing grant under the tool's name, so
    # allowing one `bash` call always allows every later one. `agent-defined` means
    # the app has not measured the scope and does not model it.
    standing_grant: Literal["agent-defined", "per-tool"] = "agent-defined"


SurfaceId = Literal["H", "A", "O", "N", "P", "G"]


@dataclass(frozen=True)
class AskSurface:
    """Where this agent's question meets hage, and what tells hage the question ended.

    The ids are the surfaces of `docs/testing/ask-lifecycle-scenarios.md`: **H** a hook
    that races the agent's own dialog, **A** an ACP gate, **O** observe only, **N** no
    gate, **P** a hook that decides first, **G** an app-server gate. Each declared surface
    needs a driver in the ask-lifecycle suite (`tests/ask_lifecycle.py`).
    """

    surface: SurfaceId
    origin: Origin
    ended: str
    # When this surface applies, if not always for this origin (a mode, an installed hook).
    when: str = ""


@dataclass(frozen=True)
class Ending:
    """How the agent's own record says one call ended."""

    call_key: str
    result: Literal["ran", "not-run", "unknown"]
    # `hage` when the agent's record only reads back hage's own answer.
    ended_by: Literal["hage", "dialog", "policy", "nobody"]
    note: str
    # A Question's answers as the agent used them.
    answers: dict[str, Any] | None = None


@dataclass(frozen=True)
class HookCall:
    """One hook event, as the agent's adapter reads it.

    `ask` waits for a human. `observe` records that the agent waits in its own terminal,
    and gets no reply. `end` closes asks: each of `endings` when the agent says how its
    calls ended, else observed waits — the one keyed `call_key`, or all of the session's
    when it is `None`. `bind` gives an ask the agent's `call_key` for it, found by
    `match_key`, when the ask itself names none. `hold` gets no reply while the agent
    process lives; its connection dropping ends the session's observed waits. `pass` is
    "no decision", at once. An `ask` with `hand_back` is recorded and handed back at once;
    one with `foreign_pass` is "no decision" at once with no ask row on a foreign session,
    the reason being why the agent's own dialog asks.
    """

    action: Literal["ask", "observe", "end", "bind", "hold", "pass"]
    agent_session_id: str | None = None
    cwd: str = ""
    transcript_path: str = ""
    tool_name: str | None = None
    # The agent's own key for the call, if it writes one (agy's `stepIdx`).
    call_key: str | None = None
    tool_call: dict[str, Any] = field(default_factory=dict)
    options: list[dict[str, Any]] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    match_key: str | None = None
    endings: tuple[Ending, ...] = ()
    # How a keyless `end` closes the session's observed waits.
    end_result: Literal["ran", "not-run", "unknown"] = "unknown"
    end_note: str | None = None
    hand_back: bool = False
    foreign_pass: str | None = None
    # Known when the agent starts its hook itself: the hook's parent.
    agent_pid: int | None = None
    # The ask reaches hage only through the hook, also in a session hage drives: the
    # control channel does not carry it (hage's question tool in omp and pi, #425).
    hook_only: bool = False
    # The ask comes from the hook inside a process hage drives. Its control channel carries
    # asks only while a hage prompt is open, so the daemon takes this one only when none is
    # (an OpenCode fire, #1183).
    driven: bool = False
    # The agent ended a turn: the daemon reads the session's transcript now, not at the
    # next sweep.
    turn_end: bool = False
    # The model the agent says the session runs (agy's `modelName`): its reported model.
    model: ReportedModel | None = None


class HookPart(ABC):
    """An agent's hook, as hage reads it: payloads in, `HookCall` and facts out.

    Pure: no store and no daemon. It never decides: `HookCall.action` is the plan, and a
    decision stays with a human. Each optional member has the default of an agent that
    lacks it.
    """

    # The tools hage asks about until the human changes the list; `None`: every tool.
    ask_tools: tuple[str, ...] | None = None
    # Seconds before an ask nobody answers lets the agent's policy decide; `None` when the
    # hook does not decide first.
    ask_deadline: float | None = None
    # A session hage drives is asked on its control channel (ACP, codex's app-server),
    # never on the hook.
    gated_in_band = True
    # The agent shows its own dialog after the hook ends with no decision.
    hands_back_to_dialog = False
    # The held connection's process runs many sessions: hage never ends it.
    held_process_writes_many = False
    # A call's end can reach hage before its ask opens: the ask then ends when it opens.
    end_may_precede_ask = False
    # Seconds to look in the agent's record for a dialog decision the hook did not see;
    # `None`: the agent records none.
    drop_wait: float | None = None
    # The hage skill in the agent's own skill root (#532); `None`: the agent gets none.
    skill: AgentSkill | None = None
    # The payload key of the agent's own session id on its standing route (#531).
    standing_session_key: str | None = None

    @abstractmethod
    def read(
        self,
        event: str | None,
        payload: dict[str, Any],
        parent_pid: int | None,
    ) -> HookCall:
        """The final call: the daemon only routes it."""

    @abstractmethod
    def install(self, home: Path, socket_path: Path) -> dict[str, Any]: ...

    @abstractmethod
    def uninstall(self, home: Path) -> dict[str, Any]: ...

    @abstractmethod
    def state(self, home: Path) -> dict[str, Any]: ...

    def dead_homes(self) -> list[Path]:
        """The homes whose hage entry is in the agent's hook file while its shim is gone."""
        return []

    def prune(self) -> dict[str, Any]:
        """Removes exactly the entries of `dead_homes`, after a backup."""
        return {"removed": 0, "homes": [], "settings": None, "backup": None}

    def refresh(self, home: Path, socket_path: Path) -> None:
        """A stale install made current: the agent's entry names the shim, not its version."""
        copy_shim(Path(self.state(home)["shim"]))

    def standing_session(self, payload: dict[str, Any]) -> str | None:
        """The agent's own session id in its standing-route payload (#531)."""
        value = payload.get(self.standing_session_key) if self.standing_session_key else None
        return value if isinstance(value, str) and value else None

    def standing_reply(self, text: str) -> dict[str, Any] | None:
        """What the agent's standing route prints to give `text` to the model in a session
        hage did not start (#531). `None`: this agent has no such route."""
        return None

    def decision(
        self,
        option: dict[str, Any],
        call: HookCall,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        raise UnsupportedOperation("this agent's hook only observes; nothing answers it")

    def answered_result(self, option: dict[str, Any]) -> str | None:
        """The result a hage answer fixes by the agent's own rule, when the agent records
        none (codex: a hook deny always stops the call)."""
        return None

    def closed(self, reason: str) -> dict[str, Any] | None:
        """The reply when hage ends the session under an ask; `None` is no decision."""
        return None

    def watch_dialog(self, agent_pid: int) -> Any:
        """A log of the agent's own dialog, for one that opens with no hook event."""
        return None

    def gone(self, home: Path, age: float, agent_alive: bool | None) -> tuple[str, str]:
        """How a call ended, and why, when the hook stopped listening."""
        return "unknown", "the agent's hook is no longer listening"

    def dropped(self, transcript_path: str, call_id: str | None) -> Ending | None:
        return None


@dataclass(frozen=True)
class Capabilities:
    create: bool = False
    prompt: bool = False
    cancel: bool = False
    set_mode: bool = False
    load: bool = False
    resume: bool = False
    set_config: bool = False
    # Start a new session from a copy of another one's conversation, of this agent type.
    fork: bool = False

    def require(self, name: str) -> None:
        if not getattr(self, name):
            raise UnsupportedOperation(name)


@dataclass(frozen=True)
class ForkSource:
    """The parent a fork copies. A fork runs in the parent's `cwd`: both agents that fork
    look the parent up by it (measured, #142)."""

    agent_session_id: str
    cwd: str
    path: str
    # The parent's turn is open now. The adapter cuts at the last complete turn where
    # the agent can, else refuses: a copy would carry the open turn into the child.
    busy: bool = False


@dataclass(frozen=True)
class PaneStart:
    """The agent's own CLI, started in a Herdr pane that is then the session's one writer."""

    argv: list[str]
    # Known before the start (claude chooses it, or a resumed fork); else hage learns it
    # at the first hook or sweep, by agent and directory.
    agent_session_id: str | None
    # The mode the argv states, recorded on the row.
    mode: str | None
    # Variables the pane's shell gets, over `terminal_env`'s: the agent's own data home, say.
    env: Mapping[str, str] | None = None


@runtime_checkable
class AgentSession(Protocol):
    """A live session the adapter is driving."""

    @property
    def agent_session_id(self) -> str: ...

    @property
    def pid(self) -> int | None:
        """The agent process hage started; `hage <command>` walks up to it."""
        ...

    @property
    def capabilities(self) -> Capabilities: ...

    @property
    def config(self) -> dict[str, str]: ...

    # When the agent's current process started (epoch seconds), for an agent whose schedules die
    # with it (#798); None: not known.
    process_started_at: float | None

    async def prompt(self, text: str) -> str: ...
    async def cancel(self) -> None: ...
    async def stop(self) -> None: ...


class AdapterContract(Protocol):
    """The required members of an adapter: `AgentAdapter` has no default for them, so an
    adapter that lacks one fails where it is used (`test_agent_guards.py` names the doc step).
    """

    # What a prompt sent during a turn does when the agent cannot steer: "queue" or
    # "interrupt".
    send_during_turn: str

    @property
    def agent_type(self) -> str: ...

    @property
    def static_capabilities(self) -> Capabilities: ...

    @property
    def process_signature(self) -> ProcessSignature: ...

    @property
    def herdr_join_field(self) -> str | None:
        """The row field that Herdr's `agent_session.value` holds for this agent. `None`
        is an explicit "not measured": Focus then finds no pane."""
        ...

    @property
    def session_env(self) -> str | None:
        """The environment variable that names the session (its agent session id) in the
        agent's shell tool, so `hage <command>` finds its caller. `None`: hage walks up the
        parent processes to the agent."""
        ...

    @property
    def standing_route(self) -> StandingRoute:
        """How the extensions' standing text reaches a session hage drives (#349):
        `system-prompt` (an ACP system-prompt append, or codex's `developerInstructions`),
        `before_agent_start` (hage's own agent extension reads it from the process
        environment), `first-prompt` (the adapter sends it with the first prompt of a session
        it creates), or `None`: no route, and the extensions are not asked."""
        ...

    def resume_argv(self, row: dict[str, Any]) -> list[str] | None:
        """The command that reopens this session by id in a terminal. `None` is an
        explicit "cannot"."""
        ...

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        """Whether the agent has a conversation on disk that a resume can load. A session
        never prompted may have none: then it is not resumable (#407). `transcript_path` is
        the row's, which a created session gets only at the next sweep."""
        ...

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart | None:
        """The argv that starts this agent's CLI in a Herdr pane: a new session, or
        `resume` (a fork hage made, or a session moved there) continued there. `config` goes
        on the argv as the agent's own flags (`config_flags`); hage passes it only when it
        has one. `None` is an explicit "cannot"."""
        ...

    def terminal_mode(self, argv: Sequence[str]) -> str | None:
        """The hage mode a terminal's argv states, so a hand-over keeps it (#156). `None`
        when the argv states none that hage can state again."""
        ...

    def session_capabilities(self, origin: Origin) -> Capabilities: ...

    def gate(self, mode: str | None) -> Gate:
        """What the gate covers in this mode. Declared, never inferred by the daemon."""
        ...

    @property
    def modes(self) -> tuple[str, ...]:
        """The hage modes a view may state on a live session (`session.setMode`)."""
        ...

    @property
    def ask_surfaces(self) -> tuple[AskSurface, ...]:
        """Every surface this agent can ask on. An agent that never asks declares `N`."""
        ...

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        """Is this process one of mine, and which session is it?

        `None` is a real answer, not a failure: an agent this adapter does not own, or
        one whose session genuinely cannot be resolved from the outside. Callers must
        distinguish "not mine" from "mine, but unattributable".
        """
        ...

    def enumerate_sessions(self, since: float | None) -> Iterable[Discovered]:
        """Sessions this agent has left on disk, newest activity first.

        Identity comes from each file's head and activity from its stat — no content is
        read here, because the point of a sweep is that it stays cheap.
        """
        ...

    def read_session(
        self, path: str, cursor: Cursor | None, budget: int | None = None
    ) -> ReadResult:
        """Content since the cursor, normalized into ACP's `session/update` vocabulary.

        The same vocabulary the live stream uses, so "stream for the present, file for
        the past" is one model with two producers rather than two models.
        """
        ...

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        """The last `budget` bytes, in the same vocabulary. Always a peek: a forward read
        stops at its budget, so it cannot serve the agent's last words."""
        ...

    def read_records(self, path: str) -> list[dict[str, Any]]:
        """Every whole record as the agent wrote it, as `{record, said}`: `said` is the
        provenance of a person's words in it (as on a `user_message_chunk`), else None."""
        ...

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
    ) -> AgentSession: ...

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
    ) -> AgentSession:
        """Bring a conversation back in a **new process**. Never a reconnection: the
        old process is gone, and `replay` chooses whether its history is re-emitted."""
        ...

    async def fork_session(
        self,
        *,
        parent: ForkSource,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission: PermissionGate | None = None,
        standing: str | None = None,
    ) -> AgentSession:
        """A new session that starts from the parent's conversation, driven by hage. The
        parent is never written. Only where `static_capabilities.fork`."""
        ...


class AgentAdapter:
    """The adapter contract, as a base class: each optional member has the default of an agent
    that lacks it, so core reads every member directly. The required members are in
    `AdapterContract`. An adapter extension subclasses this through `hage.agent_api`.
    """

    # The hage mode a session starts in when none is named; `None`: the agent's own.
    default_mode: str | None = None
    # Set by the daemon to its home, for an adapter that keeps files there.
    hage_home: Path | None = None
    # The agent's hook; `None` when it has none.
    hook: HookPart | None = None
    # `create_session`, `resume_session` and `fork_session` take `hage_session_id=` and put
    # `session_id_env` in the agent process's environment (#583). Only an agent whose
    # process runs that one session: a shared process would give every session one id.
    driven_session_env: bool = False
    # The agent takes a model or effort at its next prompt, not while it resumes: a value that
    # `session.resume` states is held until that prompt, and kept only if the prompt runs (#705).
    config_at_next_prompt: bool = False
    # The agent in a terminal hage opens for one session (a Herdr pane) may get
    # `terminal_env`: its commands run under that process, not under a shared daemon.
    terminal_session_env: bool = False
    # Herdr can call a pane's agent ready while its start dialog is open, and the agent names
    # its session only after the dialog: a first prompt hage types waits for that name.
    pane_prompt_waits_for_session: bool = False
    # The agent's CLI takes a first prompt on argv, as the pane's one writer. False: the bridge
    # types it once the pane is ready.
    pane_prompt_on_argv: bool = True
    # A pane's agent only views a session that a shared writer runs: a move to a pane ends no
    # process and leaves that writer in place. False: such a move is refused.
    pane_views_shared_writer: bool = False
    # A process that is the session's own terminal beats a shared writer that holds the session
    # too: that shared process is the terminal's private server. False: the session keeps no
    # known terminal while a shared writer holds it.
    own_terminal_beats_shared: bool = False
    # The agent has no steering mark: a message after a tool result, before the turn's end,
    # is a steer (`turns.TurnScan`).
    steers_by_position: bool = False
    # A steer goes through hage's extension in the agent process.
    steers_through_extension: bool = False
    # A live session not driven by hage takes a prompt only into its queue (`queue_prompt`).
    queue_only_channel: bool = False
    # The agent shows a `queue_prompt` prompt as the human's own, so a prompt that counts as
    # the human's (a prepared reply, an act) may go there whatever `queueInTurn` is.
    queue_prompt_is_human: bool = False
    # A channel's turn is matched to the prompt that started it.
    channel_match_prompt: bool = False
    # Seconds a dead process may still be writing. A per-agent fact: an agent of two
    # processes can have an inner one that lingers.
    resume_linger: float = 0.0
    # `records_reader(entries)`: the agent's records (`[(record, said)]`, as
    # `hage.transcripts.records` gives them) as handoff items `(kind, text)`. `None`: the
    # handoff cannot read this agent.
    records_reader: (
        Callable[[list[tuple[dict[str, Any], str | None]]], Iterable[tuple[str, str]]] | None
    ) = None
    # `unprompted_turn_end(update)`: the stop reason of a turn the agent started itself.
    unprompted_turn_end: Callable[[dict[str, Any]], str | None] | None = None
    # `scheduled_prompt(record)`: the text of a prompt the agent's scheduler sent.
    scheduled_prompt: Callable[[dict[str, Any]], str | None] | None = None
    # `channel_record(record)`: is this record a message this daemon sent through a channel?
    channel_record: Callable[[dict[str, Any]], bool] | None = None
    # `own_turns()`: a reader of the turns the agent starts by itself.
    own_turns: Callable[[], Any] | None = None
    # `transcript_for(agent_session_id)`: the transcript of a session with no row path yet.
    transcript_for: Callable[[str], str | None] | None = None
    # `read_path_for(agent_session_id)`: the file `session.read` reads when the row has no
    # transcript path (cursor's ACP store). It has no byte offsets, so no turn scan or replay reads it.
    read_path_for: Callable[[str], str | None] | None = None
    # `member_written_at(path)`: when the session at a member path (`<store file>/<key>`) last
    # wrote, in seconds; None when the store has no record of it. A write to any session of the
    # store moves the store's mtime, so the check for a conversation written after a daemon stop
    # asks for the session's own time. `None` here: the mtime of the file and its WAL.
    member_written_at: Callable[[str], float | None] | None = None
    # `member_busy(path)`: whether the session at a member path is in a turn now, which a
    # tool call of minutes keeps while its activity does not move. `None`: never busy.
    member_busy: Callable[[str], bool] | None = None
    # `conversation_ids()`: every agent session id with a conversation file, in one walk of
    # the agent's records: `has_conversation` for many rows (#543). Only for an agent whose
    # `has_conversation` is `conversation_on_disk`, with the same file-name rule.
    conversation_ids: Callable[[], set[str]] | None = None
    # `await queue_prompt(agent_session_id, text, hage_home, pid=, receipt=)`: the agent's
    # own queue for a prompt into a live session hage does not drive (`queue_only_channel`).
    # Returns why not, or None. `receipt(status)` may say later what the agent did with it.
    queue_prompt: Callable[..., Awaitable[str | None]] | None = None
    # `await model_catalog()`: the agent's model catalog from its own list (a CLI or an
    # app-server call), with a short timeout of the daemon's around it; it raises when the
    # call fails. `None`: hage cannot ask the agent for one (claude fills its catalog only
    # from the sessions hage drives).
    model_catalog: Callable[[], Awaitable[ModelCatalog | None]] | None = None
    # `upgrade_companion()`: upgrades the companion that hage pins for this agent, when it is
    # installed the way the companion's package manager installs it. Returns a line for the
    # report, or None. `None`: the agent has no companion.
    upgrade_companion: Callable[[], str | None] | None = None
    # `companion_plan()`: the line `upgrade_companion` would print, when it would upgrade, with no
    # install (`hage update --check`, the skip of `hage update`). `None`: no companion to read.
    companion_plan: Callable[[], str | None] | None = None
    # hage's config key `effort`, as the agent names it.
    effort_key: str = "effort"
    # `reported_model(record)`: the model and effort one parsed record names, else None. The
    # daemon walks a pane or foreign session's records from the end with it (`newest_reported`)
    # at the turn end and at the sweep. `None`: hage reads no model from this agent's records.
    reported_model: Callable[[dict[str, Any]], ReportedModel | None] | None = None
    # `records_backwards(path)` (level 134): the records `reported_model` reads, newest first, for an agent
    # whose read path is not a JSONL file (a member path of a store). It runs off the loop and
    # never raises on a store it cannot read. `None`: the path's JSONL lines, from the end.
    records_backwards: Callable[[str], Iterable[dict[str, Any]]] | None = None
    # The keys of a shell call's `rawInput` that hold its command line and its folder, first
    # found first: what a view shows on the card and the artifacts finder reads.
    command_keys: tuple[str, ...] = ("command",)
    cwd_keys: tuple[str, ...] = ("cwd",)
    # `reported_title(agent_session_id)`: a title the agent keeps outside its transcript.
    reported_title: Callable[[str], str | None] | None = None
    # `refuse_prompt(text)`: why the agent cannot take this prompt, else None.
    refuse_prompt: Callable[[str], str | None] | None = None
    # `refuse_resume(agent_session_id, transcript_path, origin)`: why hage cannot resume this one
    # session of an agent it resumes, else None. The daemon asks on its loop: no store is opened.
    refuse_resume: Callable[[str, str | None, Origin], str | None] | None = None
    # `subagents(transcript_path, agent_session_id)`, `background_jobs(...)` and `skills(...)`:
    # a list, or None when there is no transcript yet. `None` here: the agent has no reader.
    subagents: Callable[[str | None, str | None], list[dict[str, Any]] | None] | None = None
    background_jobs: Callable[[str | None, str | None], list[dict[str, Any]] | None] | None = None
    skills: Callable[[str | None, str | None], list[dict[str, Any]] | None] | None = None
    # `schedules(transcript_path, agent_session_id, cwd)`: the schedules the agent keeps itself
    # with their fires, as its record gives them; None when there is no transcript yet. `cwd`
    # finds a durable one kept in the folder. `None` here: the agent has no schedule to read.
    schedules: (
        Callable[[str | None, str | None, str | None], list[dict[str, Any]] | None] | None
    ) = None
    # `cancel_schedule_prompt(schedule)`: the prompt that makes the agent cancel one of its
    # schedules (a row of `schedules`) with its own tool, or None when it cannot be asked (#767).
    cancel_schedule_prompt: Callable[[dict[str, Any]], str | None] | None = None
    # `branch(transcript_path, agent_session_id)`: the git branch the transcript records last,
    # else None (none recorded, a detached HEAD, or no transcript). Called again only when the
    # transcript changed.
    branch: Callable[[str | None, str | None], str | None] | None = None
    # `fidelity(transcript_path, agent_session_id)`: "reduced" when hage reads a lossy copy of the
    # session in place of its full record, else None. Read at each session list: the adapter
    # keeps its own cache of the files it reads. `None` here: every session is read in full.
    fidelity: Callable[[str | None, str | None], str | None] | None = None
    # `plan(transcript_path, agent_session_id)`: the root session's plan as `plan_progress`
    # gives it, or None when there is none (or no transcript yet). `None` here: no plan tool.
    plan: Callable[[str | None, str | None], dict[str, Any] | None] | None = None
    # `latest_compaction(path)`: a cursor where a forward read of the transcript finds its
    # latest compaction, searched from the end; None when there is none. `None` here: a replay
    # from the latest compaction reads the transcript from its start (#653).
    latest_compaction: Callable[[str], Cursor | None] | None = None
    # `journal_position(path)`: where a journal's turn starts stand in the records `read_session`
    # reads from `path`, when those are not bytes (a store's offsets). None: the file's size.
    journal_position: Callable[[str], int | None] | None = None
    # `journal_legacy(size)`: whether a journal size is bytes an older hage wrote, not a
    # `journal_position`. None: every size is a position.
    journal_legacy: Callable[[int], bool] | None = None
    # `journal_turn_end(start)`: where a turn that starts at the position `start` ends, when the
    # positions are a store's (the next turn's start). None: a turn's end is read as it ends.
    journal_turn_end: Callable[[int], int] | None = None
    # `recognize_processes(handle)`: every session one process holds (a shared daemon).
    recognize_processes: Callable[[ProcessHandle], Iterable[Discovered]] | None = None

    # The agent form (`agent.list`, `ctx.agent`): the glyph the agent prints in its own
    # terminal title, on its brand colour, stands in when the icon fails. `icon` is a file
    # in the adapter extension's folder. `pane_asks`: what a session in a Herdr pane can do
    # with its asks. `hook_note`: `(note, why)` beside an exited session when the agent's
    # hook is not installed. `interrupt_title`: what Interrupt does to a running turn.
    # `None`: the page's default.
    glyph: str | None = None
    brand: str | None = None
    icon: str | None = None
    pane_asks: str | None = None
    hook_note: tuple[str, str] | None = None
    interrupt_title: str | None = None

    # `None`: the agent is always present, so `hage doctor` never calls it not installed.
    presence: Presence | None = None

    @property
    def tested_with(self) -> TestedWith | None:
        """Read from the extension's `tested.json`, which `just test-real` writes."""
        path = tested_file(self)
        return TestedWith(**json.loads(path.read_text())) if path.is_file() else None

    def herdr_names_sessions(self) -> bool:
        """Whether Herdr names this agent's session in a pane, so a first prompt that waits for
        the name (`pane_prompt_waits_for_session`) can go in. Blocking: hage asks off the loop."""
        return True

    def inventory_sessions(self) -> Iterable[Discovered]:
        """All dates, without a sweep cap, for a read-only, on-request disk inventory.

        Unsupported adapters return no candidates. Enumeration never adopts a session;
        activity is disk/companion stat evidence, not a label or inferred prose.
        """
        return ()

    def inventory_label(self, found: Discovered) -> dict[str, str | None]:
        """Bounded verbatim title or first-prompt excerpt; neither for unsupported agents."""
        return {"agentTitle": None, "firstPrompt": None}

    def question_tool(self, origin: Origin) -> str | None:
        """The agent's question tool that reaches the human in a session of this origin,
        by name (#425): a created claude's `AskUserQuestion` (a form elicitation), hage's own
        tool in a created omp or pi. `None`: the agent asks in prose, or in its own terminal."""
        return None

    def config_refusal(self, error: str, code: str | None = None) -> bool:
        """Whether a prompt's error says the agent refused the model or effort that a resume
        held for it (`config_at_next_prompt`). Any other error keeps the held value (#720)."""
        return False

    def session_id_env(self, hage_session_id: str | None) -> dict[str, str]:
        """`own_session_env` for the agent process hage starts for one session."""
        return own_session_env(hage_session_id, self.hage_home)

    def pane_views_writer(self, handle: ProcessHandle) -> bool:
        """With `pane_views_shared_writer`: whether a pane's agent only views what this process
        writes. A process the pane's agent would not join returns False."""
        return True

    def terminal_env(self, hage_session_id: str, hage_home: Path) -> dict[str, str] | None:
        """`own_session_env` for a terminal hage opens for one session; `None` for an agent
        that takes none there (`terminal_session_env`)."""
        return own_session_env(hage_session_id, hage_home) if self.terminal_session_env else None

    def probe(self) -> None:
        """Raise `OperationUnavailable` when the agent cannot be started now."""

    async def check_create(self, config: Mapping[str, str] | None) -> None:
        """Raise `OperationUnavailable` for a create the agent refuses before it starts a process,
        such as a model it does not list. The daemon makes no session row for such a create."""

    async def close(self) -> None:
        """At the daemon's stop: end what the adapter holds open (a listener)."""

    def checks(self) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
        """The agent's doctor checks and features; its extension declares them with
        `hage.doctor.declare`."""
        return (), ()


def sessions_held(adapter: Any, handle: ProcessHandle) -> list[Discovered]:
    """Every session the process holds: an adapter whose one process can hold many (a shared
    daemon) gives `recognize_processes`."""
    many = adapter.recognize_processes
    if many is not None:
        return list(many(handle))
    found = adapter.recognize_process(handle)
    return [found] if found is not None else []


def in_folder(path: str, folder: str) -> bool:
    """Is `path` directly in `folder`? Both are resolved: `lsof` gives real paths, and a
    home may be reached through a link (`/tmp` is `/private/tmp`)."""
    return os.path.dirname(os.path.realpath(path)) == os.path.realpath(os.path.expanduser(folder))


def conversation_on_disk(
    transcript_path: str | None, find: Callable[[str], str | None], agent_session_id: str
) -> bool:
    """`has_conversation` for an agent that keeps the conversation in one file: the row's
    transcript, or the file `find` looks up by the id when the row has none bound yet."""
    if transcript_path and os.path.isfile(transcript_path):
        return True
    return find(agent_session_id) is not None


def names_below(root: str, depth: int, *, hidden: bool) -> Iterator[str]:
    """The entry names `depth` folders below `root`, as a glob `*/.../*` sees them: folder
    links are followed, and a dot name counts only with `hidden` (a `pathlib` glob shows
    them, `glob.glob` does not)."""
    try:
        with os.scandir(root) as listing:
            entries = [e for e in listing if hidden or not e.name.startswith(".")]
    except OSError:
        return
    for entry in entries:
        if depth == 0:
            yield entry.name
        elif entry.is_dir():
            yield from names_below(entry.path, depth - 1, hidden=hidden)


def flag_value(argv: Sequence[str], flag: str) -> str | None:
    """The value of `flag` on an argv, as `--flag value` or `--flag=value`."""
    for i, word in enumerate(argv):
        if word == flag and i + 1 < len(argv):
            return argv[i + 1]
        if word.startswith(flag + "="):
            return word[len(flag) + 1 :]
    return None


def config_flags(
    agent_type: str,
    config: Mapping[str, str] | None,
    flags: Mapping[str, tuple[str, str]],
    *,
    refuse: bool = True,
) -> list[str]:
    """A session's config as the agent's own command-line flags, in `flags` order:
    `{key: (flag, value prefix)}`. A key with no flag is refused, or left out with
    `refuse=False` (a resume command must still reopen the conversation)."""
    config = config or {}
    unknown = sorted(set(config) - set(flags))
    if unknown and refuse:
        raise OperationUnavailable(
            f"{agent_type}'s command line takes no config {', '.join(unknown)};"
            f" it takes: {', '.join(flags)}"
        )
    return [
        word
        for key, (flag, prefix) in flags.items()
        if config.get(key)
        for word in (flag, prefix + config[key])
    ]


def read_only(caps: Capabilities) -> Capabilities:
    """Foreign sessions are visible and monitorable, never promptable.

    Resuming spawns a process the app then drives, so it is a write and goes with
    the rest; reading history does not.
    """
    return Capabilities(
        create=False,
        prompt=False,
        cancel=False,
        set_mode=False,
        load=caps.load,
        resume=False,
        set_config=False,
    )


class SpawnedProcess:
    """The `pid` of an `AgentSession` whose agent process is `self._proc`."""

    _proc: Any
    process_started_at: float | None = None

    @property
    def pid(self) -> int | None:
        return getattr(self._proc, "pid", None)
