"""The one public API of a hage extension's daemon half.

`register(hage: Hage) -> None` gets one `Hage` object and nothing else. A built-in extension
imports only this module; a local one may also import the standard library and what hage
depends on (pydantic). Everything else in `hage` is internal and can change.

`register` only records: RPC methods, events, handlers, row fields, doctor checks. The work
runs later, in the handlers it recorded. A plain handler runs in a thread; an `async def`
handler runs on the daemon's event loop.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import unquote, urlparse

from pydantic import BaseModel

from .inference import ModelUnavailable
from .preflight import Found
from .store import ARTIFACT_KINDS, FIND_STATUSES

if TYPE_CHECKING:
    from .extension_host import Backend

__all__ = [
    "API_LEVEL",
    "OLDEST_API_LEVEL",
    "AGENTS_LEVEL",
    "CORE_EVENTS",
    "TONES",
    "Hage",
    "Call",
    "Found",
    "ModelUnavailable",
    "Origin",
    "NotInRegister",
    "OnlyInRegister",
    "SessionFound",
    "SessionEnded",
    "SessionForgotten",
    "SessionArchived",
    "SessionChanged",
    "TaskArchived",
    "TaskRemoved",
    "TurnStarted",
    "TurnEnded",
    "AskOpened",
    "AskClosed",
    "SweepDone",
    "ArtifactsChanged",
    "LookedBack",
    "ChannelReceipt",
    "Batch",
    "Finds",
    "local_path",
    "store_file",
    "stat_with_wal",
    "change_key",
    "wal_stat",
    "Caller",
    "CommandCall",
    "CommandResult",
    "StandingFor",
    "StandingText",
    "StatePeek",
]

# Each addition raises API_LEVEL; a break raises OLDEST_API_LEVEL. `"api": N` in
# extension.json loads when OLDEST_API_LEVEL <= N <= API_LEVEL.
API_LEVEL = 146
OLDEST_API_LEVEL = 1
# From this level an extension can register a coding agent (`hage.agents`), read one, and
# declare doctor checks under their own ids (`hage.doctor.declare`).
AGENTS_LEVEL = 30
# From this level `hage.sessions.prompt(ifIdle=True)` reaches a live session hage does not
# drive through its channel; below it, that session stays `not-driven`.
CHANNEL_LEVEL = 22
# From this level `hage.sessions.prompt(queue=True)` can queue behind a channel's running turn.
QUEUE_LEVEL = 23
# From this level a session of an agent whose channel only queues (`queue_only_channel`)
# gets a queued prompt, and the `channel.receipt` event says what the agent did with it.
QUEUE_ONLY_LEVEL = 24
# From this level extension.json may declare `access`: the access level of each command verb
# and RPC method for an agent caller (#463). Undeclared is refused for an agent caller.
ACCESS_LEVEL = 58
# From this level extension.json may declare `"sessionData": ["skills"]`: `session.list` carries the
# named data while the extension is loaded, with or without the setting that shows it (#1217).
SESSION_DATA_LEVEL = 143
SESSION_DATA = ("skills",)
# From this level extension.json may declare `help`: the file of each command's help, which the
# CLI prints for `-h`, `--help` and `help` without a daemon (#1261).
HELP_LEVEL = 144
# From this level `AgentAdapter.unprompted_turn_end` takes `prompted`; below it, the host calls a
# registered adapter's hook with the update only (#1301).
PROMPTED_TURN_END_LEVEL = 146
# From this level `hage.on_stop` and `hage.daemon_status` exist, and `hage.agent_api`
# exports the schedule time helpers (`cron_fire_times`, `parse_cron`, `local_zone`, `span`).
STOP_LEVEL = 101
# From this level a command may stream: `CommandResult.cursor` (and `CommandCall.cursor`).
STREAM_LEVEL = 107
# From this level `AgentAdapter.journal_position` exists (a store's turn offsets).
JOURNAL_POSITION_LEVEL = 122
# From this level `AgentAdapter.cancel_schedule_prompt` exists: the prompt that makes an agent
# cancel one of its schedules with its own tool (#767).
# From this level `hage.panel.open` takes `{turn}`: the panel opens on Activity at that turn (#762).
# From this level `hage.agent_api` exports `agent_schedule_view`: an agent's schedules with the
# state that `session.list {schedules: true}` gives them (#767).
# From this level `hage.sessions.forget` exists, and `hage.session.create(indexed=False)` leaves
# the session out of the search index.
FORGET_LEVEL = 121
# From this level a session's facts carry `processStartedAt`: when the agent's current process
# started, else None (#798, exposed by #768); `hage.agent_api` has its sources,
# `AgentSession.process_started_at` and `ProcessHandle.started_at`.
PROCESS_STARTED_LEVEL = 124
# From this level a session's facts carry `ownTerminal`: hage does not drive the session, and it
# was started outside hage or runs in a pane, so its own terminal runs it.
OWN_TERMINAL_LEVEL = 128
# From this level `store_file` gives the file to stat for a read path.
STORE_FILE_LEVEL = 130
# From this level `stat_with_wal` and `change_key` give a read path's stat and the key of its
# change.
CHANGE_KEY_LEVEL = 131
# From this level `hage.agent_api` exports the process helpers: `Proc`, `ProcessKey`,
# `process_table`, `descendants_of`, `end_processes` and the process record readers (concern 43).
PROCESS_HELPERS_LEVEL = 132
# From this level `hage.transcripts.written` gives a read path's last write and whether a turn
# runs in it now: the writer check of a session in a store the other sessions share (concern 34).
WRITTEN_LEVEL = 137
# A prompt that counts as the human's (`hage.sessions.prompt(origin=)`, API level 41): a
# prepared reply is the human's own turn; an act under an acting rule is sent for the human.
Origin = Literal["prepared reply", "acting rule"]
ORIGIN_PREPARED_REPLY: Origin = "prepared reply"
ORIGIN_ACTING_RULE: Origin = "acting rule"
SENDER_HUMAN, SENDER_FOR_HUMAN = "human", "the Assistant, for the human"
REFUSED_ACTING_OFF = "acting-off"
# A channel's answer to a live delivery: its `sent` is "started" or "queued", else `refused`.
CHANNEL_SENT, CHANNEL_QUEUED = "sent", "queued"
REFUSED_BUSY, REFUSED_TYPING = "busy", "typing"
REFUSED_NO_CHANNEL, REFUSED_NO_ANSWER = "no-channel", "no-answer"


def store_file(path: str) -> str:
    """The file to stat for a read path. A session of an agent that keeps every session in one
    store file is read at `<store file>/<key>`: the store file when the path's parent is a
    regular file (no real file can be under one), else the path itself."""
    parent = os.path.dirname(path)
    return parent if parent and os.path.isfile(parent) else path


def wal_stat(path: str) -> os.stat_result | None:
    """A SQLite store's write-ahead log, which SQLite writes before the checkpoint: its stat, or
    None when there is none. A cache of the store keys on it with the store's own stat."""
    try:
        return os.stat(path + "-wal")
    except OSError:
        return None


def stat_with_wal(path: str) -> tuple[os.stat_result, os.stat_result | None]:
    """The stat of the file behind a read path (`store_file`) and of its WAL. Raises OSError when
    the file is not there."""
    file = store_file(path)
    return os.stat(file), wal_stat(file)


def change_key(
    path: str,
    activity_at: float | None,
    plain: Callable[[os.stat_result, os.stat_result | None], list[float]],
) -> list[float] | None:
    """What changes when the session at a read path changes: None when its file is not there.
    A member path shares its store file with other sessions, so a write to any of them changes
    the store's stat: its key is the store's inode and the session's own `activity_at`. Any other
    path is keyed by `plain(stat, wal stat)`."""
    file = store_file(path)
    try:
        st = os.stat(file)
    except OSError:
        return None
    if file != path:
        return [st.st_ino, activity_at or 0.0]
    return plain(st, wal_stat(file))


class NotInRegister(RuntimeError):
    """A service was used inside `register`, which only records."""


class OnlyInRegister(RuntimeError):
    """A registration was made after `register` returned."""


@dataclass(frozen=True)
class Call:
    """Who called an RPC method: `via` is "web", "cli" or "daemon" (another extension,
    named by `extension`)."""

    via: Literal["web", "cli", "daemon"]
    extension: str | None = None


# -- a top-level command (`"commands"` in extension.json): `hage <name> <argv…>` --


class Caller(BaseModel):
    """The agent session that ran the command, as core found it; never what it said."""

    sessionId: str
    agent: str


class CommandCall(BaseModel):
    """The params of a command's method. `caller` is None for a human shell. `stdin` is None
    until the method asks for it (API level 14): then `""` for a terminal or no input. `cursor`
    is the value the method returned last in `CommandResult.cursor` (API level 107), else None."""

    argv: list[str]
    caller: Caller | None = None
    stdin: str | None = None
    cursor: Any = None


class CommandResult(BaseModel):
    """`text` goes to stdout at exit 0, else to stderr; `hage` exits with `exit`. With
    `stdin` (API level 14), `hage` reads its stdin and calls the method again with it. With
    `cursor` not None (API level 107), `hage` writes `text` as it comes, waits half a second and
    calls the method again with `CommandCall.cursor` set to it; a result with `cursor` None ends
    the stream. A JSON value."""

    text: str = ""
    exit: int = 0
    stdin: bool = False
    cursor: Any = None


# -- core events (version 1): notify only; small payloads, full data from `hage.sessions` --


class SessionFound(BaseModel):
    sessionId: str
    agent: str
    origin: str


class SessionEnded(BaseModel):
    sessionId: str
    liveness: str
    reason: str | None = None
    # Level 112: `session.stop` ended it, to end the work; not an idle stop or a hand-over.
    stopped: bool = False
    # Level 142: when it ended, by the daemon's clock; None when nobody saw it end.
    exitedAt: float | None = None


class SessionForgotten(BaseModel):
    """The session left the store. `restorable` (level 87): a forget kept a tombstone, so
    `session.unforget` brings it back; a plain remove (a merged duplicate, a failed spawn) did not."""

    sessionId: str
    restorable: bool = False


class SessionArchived(BaseModel):
    """The human archived the session, or took it out of the archive (level 44)."""

    sessionId: str
    archived: bool


class SessionChanged(BaseModel):
    """A session's row changed in the store: a name, a config, a standing rule, and the like
    (level 99). Each write sends one event. From level 103 every row write sends it (liveness,
    activity time, folder, transcript, pane, reported model, bound id, who started it), except
    the ones on `store.NO_HINT`."""

    sessionId: str


class TaskArchived(BaseModel):
    """The human archived a task, or took it out of the archive (level 51)."""

    taskId: str
    archived: bool


class TaskRemoved(BaseModel):
    """The human deleted a task; its sessions are unassigned (level 51)."""

    taskId: str


TurnSource = Literal["hage", "extension", "agent", "scheduled", "transcript", "session"]


class TurnStarted(BaseModel):
    sessionId: str
    # "hage": a turn a person started through hage; "extension": one an extension started
    # (`extension`, `sender`, `hop`); "agent": a turn the agent started itself while hage
    # drives it; "scheduled": a scheduled prompt's turn while hage drives it; "transcript": a
    # turn read from the transcript of a session hage does not drive; "session" (API level 113):
    # a prompt an agent session sent, with `sender` and `hop`.
    source: TurnSource
    at: float | None = None
    extension: str | None = None
    sender: str | None = None
    hop: int = 0
    # API level 41: a prompt that counts as the human's.
    origin: Origin | None = None
    rule: str | None = None
    # The session id and the turn's start offset (level 43); `turn.ended` names it too.
    turnId: str | None = None


class TurnEnded(BaseModel):
    """One for each `turnId` (level 43). From level 55, a second one with a new `finalText`
    when the end message was read in two parts."""

    sessionId: str
    source: TurnSource
    at: float | None = None
    extension: str | None = None
    sender: str | None = None
    hop: int = 0
    # API level 41: a prompt that counts as the human's.
    origin: Origin | None = None
    rule: str | None = None
    turnId: str | None = None
    # The last 8000 characters of the turn's final agent message, as it was at the end.
    finalText: str | None = None
    # API level 76: the last 8000 characters of the agent message before the final one, when a
    # tool call came between them.
    priorText: str | None = None
    ended: Literal["completed", "error", "interrupted", "unknown"] = "unknown"
    # The agent's own value, for logs.
    stopReason: str | None = None
    # Ended while the daemon was down; a scan found it after the restart.
    late: bool = False


class AskOpened(BaseModel):
    sessionId: str
    askId: str


class AskClosed(BaseModel):
    sessionId: str
    askId: str
    # answered, cancelled, unreachable, ended-elsewhere, handed-back
    how: str


class SweepDone(BaseModel):
    adopted: list[str]
    live: int
    sweptAt: float


class ArtifactsChanged(BaseModel):
    """An extractor wrote artifacts (`extractor` names it), or the human changed a status
    or deleted some, or a description was written (`extractor` is None). `kept`: the ids
    that changed to kept in this change. Read the store with `hage.artifacts.list`."""

    sessionId: str
    extractor: str | None = None
    new: int = 0
    kept: list[int] = []


class LookedBack(BaseModel):
    """A look-back of one session for one extractor is done; `new` artifacts it added."""

    sessionId: str
    extractor: str
    new: int = 0


class ChannelReceipt(BaseModel):
    """What the agent did with a prompt queued through a channel that only queues (level 24),
    by the `requestId` that `hage.sessions.prompt` gave: `held` (in the agent's dialog), then
    `delivered`, or `expired`, `denied`, `refused` or `dropped` (not in the agent). A plain
    delivery sends none."""

    sessionId: str
    requestId: str
    status: Literal["held", "delivered", "expired", "denied", "refused", "dropped"]


class StandingFor(BaseModel):
    """The params of a public `standing` method (level 13): the session as
    `hage.sessions.get` gives it, and its agent type. For a terminal session that hage does
    not know yet (its hook asks at session start, #531), the session has only `agent`, and
    `id`, `name` and `line` are None."""

    session: dict[str, Any]
    agent: str


class StandingText(BaseModel):
    """What a `standing` method returns; None or empty: nothing from this extension."""

    text: str | None = None


CORE_EVENTS: dict[str, type[BaseModel]] = {
    "session.found": SessionFound,
    "session.ended": SessionEnded,
    "session.forgotten": SessionForgotten,
    "session.archived": SessionArchived,
    "session.changed": SessionChanged,
    "task.archived": TaskArchived,
    "task.removed": TaskRemoved,
    "turn.started": TurnStarted,
    "turn.ended": TurnEnded,
    "ask.opened": AskOpened,
    "ask.closed": AskClosed,
    "sweep.done": SweepDone,
    "artifacts.changed": ArtifactsChanged,
    "messages.lookedBack": LookedBack,
    "channel.receipt": ChannelReceipt,
}

Handler = Callable[..., Any]
# No crimson: it means "a human is required".
Tone = Literal["quiet", "ok", "caution", "info"]
TONES: tuple[str, ...] = ("quiet", "ok", "caution", "info")


class Hage:
    """The API object. Its attributes are the whole contract."""

    def __init__(self, backend: Backend) -> None:
        self._b = backend
        self.id: str = backend.id
        self.log: logging.Logger = logging.getLogger(f"hage.ext.{backend.id}")
        self.session = _Session(backend)
        self.doctor = _Doctor(backend)
        self.sessions = _Sessions(backend)
        self.transcripts = _Transcripts(backend)
        self.state = _State(backend)
        self.settings = _Settings(backend)
        self.extensions = _Extensions(backend)
        self.messages = _Messages(backend)
        self.artifacts = _Artifacts(backend)
        self.agents = _Agents(backend)
        self.models = _Models(backend)
        self.asks = _Asks(backend)
        self.tasks = _Tasks(backend)

    def rpc(
        self,
        name: str,
        fn: Handler,
        *,
        params: type[BaseModel] | None = None,
        result: type[BaseModel] | None = None,
        web: bool = False,
        public: bool = False,
    ) -> None:
        """`fn(params, call)`; its wire name is `ext.<id>.<name>`. A model of None: no data."""
        self._b.rpc(name, fn, params, result, web, public)

    def event(self, name: str, model: type[BaseModel] | None, *, public: bool = False) -> None:
        """Declare an event this extension emits; its wire name is `<id>.<name>`."""
        self._b.event(name, model, public)

    def emit(self, name: str, data: Any = None) -> None:
        """A hint to the page and to other extensions, never state: no replay, no cursor."""
        self._b.emit(name, data)

    def on(self, event: str, fn: Handler, *, order: int = 0) -> None:
        """A core event. `fn(payload)`; a lower `order` runs first. Unknown names are kept:
        a later hage may send them."""
        self._b.on(None, event, fn, order)

    def on_stop(self, fn: Callable[[], Any]) -> None:
        """`fn()` once, when this copy stops: a reload, the off switch or a daemon stop (API level
        101). Long work that runs outside a timer ends here, as `hage.model` ends for a model."""
        self._b.on_stop(fn)

    def daemon_status(self) -> dict[str, Any] | None:
        """The running daemon's `update.status` (`pid`, `version`, `busy`, `supervisor`), read over
        its socket; None when no daemon listens (API level 101). Not from `register`."""
        return self._b.daemon_status()

    def every(self, seconds: float, fn: Callable[[], Any]) -> None:
        """`fn()` every `seconds` while this copy is loaded; a reload, the off switch and a
        daemon stop end it. A tick starts `seconds` after the one before ends."""
        self._b.every(seconds, fn)

    def ext(self, id_: str) -> _Ext:
        """Another extension's public methods and events."""
        return _Ext(self._b, id_)

    def status(
        self,
        key: str,
        text: str | None,
        *,
        tone: Tone = "quiet",
        icon: str | None = None,
        title: str | None = None,
    ) -> None:
        """A status in the page's header, drawn by hage; None removes it. `icon` is a file
        in this extension's folder."""
        self._b.ui("status", None, key, text, tone=tone, icon=icon, title=title)

    def notice(self, text: str, *, tone: Tone = "info") -> None:
        """A toast in each open page, once: not kept, so a page that opens later never sees it."""
        self._b.notice(text, tone)

    @property
    def home(self) -> str:
        """The hage home folder (level 46), for an extension's own files."""
        return self._b.home()

    @property
    def model(self) -> _Model | None:
        """None when model summaries are off, or when this copy is no longer loaded (a
        reload or the off switch): long work checks it and stops."""
        return self._b.model()


class _Session:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def field(self, key: str, model: type[BaseModel] | None) -> None:
        """Declare a row field: `session.list` rows show it as `ext.<id>.<key>`."""
        self._b.field(key, model)

    def set(self, session_id: str, key: str, value: Any) -> None:
        """Push a row field's value; None removes it. Kept in memory by the daemon."""
        self._b.set_field(session_id, key, value)

    def create(
        self,
        agent: str,
        *,
        cwd: str | None = None,
        name: str,
        model: str | None = None,
        standing: str | None = None,
        task: str | None = None,
        fixedName: bool = False,
        effort: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
        sender: str | None = None,
        forkOf: str | None = None,
        startedBy: str | None = None,
        indexed: bool = True,
    ) -> dict[str, Any]:
        """Create a session hage drives, headless (level 27), as `session.new` answers; see
        the README. `ValueError` with the reason when it is not made. From a plain handler.

        Level 91: `effort` goes in the config beside `model`; `mode` is one of the agent's
        modes (`AgentAdapter.modes`) or None for the agent's default; another is refused. `prompt` starts the first
        turn at once, from this extension with `sender` at hop 0; the answer's `requestId`
        is its key (for `sessions.cancel`), else None. `forkOf` (a session address) makes a
        fork of that session, its lineage child, in its task: `agent` must be its agent,
        and `cwd` its folder or None. `startedBy` is a label the session keeps, shown as
        "started by <label>" (`startedBy` `{extension, label}` on the session forms).
        Level 121: `indexed=False` keeps the session out of the search index (`indexed` False
        on its form); a session is indexed unless it says so."""
        return self._b.create(
            agent,
            cwd=cwd,
            name=name,
            model=model,
            standing=standing,
            task=task,
            fixed_name=fixedName,
            effort=effort,
            mode=mode,
            prompt=prompt,
            sender=sender,
            fork_of=forkOf,
            started_by=startedBy,
            indexed=indexed,
        )

    def attention(self, session_id: str, value: Literal["unseen"] | None) -> None:
        """Mark the session `unseen` (level 44): its last turn left the human something they
        have not seen. Its attention is then `unseen-result` (`unseen` in the page form) until
        no extension marks it; a pending ask still comes first. None clears this extension's
        mark. Kept in memory: push it again at the first `sweep.done`."""
        self._b.attention(session_id, value)

    def badge(
        self,
        session_id: str,
        key: str,
        text: str | None,
        *,
        tone: Tone = "quiet",
        icon: str | None = None,
        title: str | None = None,
    ) -> None:
        """A badge on the session, drawn by hage wherever the session shows; None removes it."""
        self._b.ui("badge", session_id, key, text, tone=tone, icon=icon, title=title)

    def line(self, session_id: str, key: str, text: str | None) -> None:
        """One line of text on the session; None removes it."""
        self._b.ui("line", session_id, key, text)


@dataclass(frozen=True)
class DoctorFeature:
    words: str
    impact: str
    level: Literal["required", "optional"] = "optional"
    group: str | None = None


class _Doctor:
    Feature = DoctorFeature

    def __init__(self, b: Backend) -> None:
        self._b = b

    def check(
        self,
        name: str,
        probe: Callable[[], Found],
        *,
        fix: str,
        commands: tuple[str, ...] = (),
        kind: str = "other",
        feature: DoctorFeature | None = None,
        off: Callable[[], str | None] | None = None,
    ) -> None:
        """A check of one thing outside hage, with id `<ext-id>.<name>`. With `feature`, a
        feature of the same id that needs it. `off` (level 52) gives why the person switched
        it off, else None: the check does not run and each feature that needs it shows `off`."""
        self._b.check(name, probe, fix, commands, kind, feature, off)

    def feature(
        self,
        name: str,
        words: str,
        *,
        impact: str,
        needs: tuple[str, ...],
        level: Literal["required", "optional"] = "optional",
        group: str | None = None,
    ) -> None:
        """A feature that needs checks hage or this extension declared (one of `needs`)."""
        self._b.feature(name, DoctorFeature(words, impact, level, group), needs)

    def declare(self, checks: tuple[Any, ...] = (), features: tuple[Any, ...] = ()) -> None:
        """Checks and features made with `hage.agent_api` (level 30), kept under their own
        ids: an adapter extension's `<agent>`, `<agent>-hook`. An id that core or another
        extension declared fails `hage doctor`."""
        self._b.declare(tuple(checks), tuple(features))


class _Agents:
    """The coding agents hage knows (level 30). An adapter extension registers its agent;
    any extension reads one."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def register(self, adapter: Any, *, order: int) -> None:
        """Register a `hage.agent_api.AgentAdapter` for its `agent_type`, which the
        extension.json `agents` list names. A lower `order` comes first in each list of
        agents. A name another extension took fails this extension. It takes effect at the
        next daemon start, as does a reload or the off switch of this extension."""
        self._b.register_agent(adapter, order)

    def get(self, name: str) -> Any | None:
        """The adapter of an agent that is on, else None. Read its members only."""
        return self._b.agent(name)

    def list(self) -> list[str]:
        """The names of the agents that are on, in order."""
        return self._b.agent_names()


class _Models:
    """The model catalogs (level 72)."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def seen(self, agent: str, catalog: Any) -> None:
        """What a session hage drives reported of the models of `agent`, one of this
        extension's agents, as a `hage.agent_api.ModelCatalog`. The daemon merges it into
        the stored catalog: its models replace the list, a model's `efforts` of None keeps
        the stored ones, and a catalog that marks no `default` keeps the stored default."""
        self._b.models_seen(agent, catalog)


class _Sessions:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def list(self) -> list[dict[str, Any]]:
        return self._b.sessions(None)

    def get(self, session_id: str) -> dict[str, Any] | None:
        found = self._b.sessions(session_id)
        return found[0] if found else None

    def resolve(self, handle: str) -> dict[str, Any]:
        """The one session `handle` addresses (API level 20): a full session id, then a
        current session name, then a former one, then a unique id prefix. A name matches in
        any case. `LookupError`, with the text to show, when it is no session or several."""
        return self._b.resolve(handle)

    def forgotten(self) -> list[dict[str, Any]]:
        """Forgotten sessions, with retained metadata and any missing-data warnings
        (API level 56). Does not scan disk or restore a session."""
        return self._b.forgotten()

    def restore(self, handle: str) -> dict[str, Any]:
        """Restore a forgotten session under its original id (API level 56), without
        starting a process. Missing files do not prevent Restore; read `resumable`,
        `notResumableReason`, `missingReferences`, `missingMetadata` and `warnings`."""
        return self._b.restore(handle)

    def inventory(
        self,
        *,
        scan: bool = False,
        inventoryId: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Read an On disk inventory page (API level 56), from a plain handler.
        `scan=True` starts an all-date, non-adopting background scan and invalidates the
        previous inventory. Poll its `inventoryId` until `scanning` is false, then use
        `nextOffset` to page (limit 1..200). No implicit scan. Returns `items`, `total`
        and per-agent `errors` alongside the scan and paging fields."""
        return self._b.inventory(scan, inventoryId, offset, limit)

    def adopt(self, inventoryId: str, agent: str, agentSessionId: str) -> dict[str, Any]:
        """Adopt only this selection from an inventory snapshot (API level 56).
        Returns `{sessionId, agentSessionId, adopted}`; an already stored selection is
        unchanged. A forgotten binding must use Restore instead."""
        return self._b.adopt(inventoryId, agent, agentSessionId)

    def adoptBinding(self, agent: str, agentSessionId: str) -> dict[str, Any]:
        """Adopt an On disk session by its binding (API level 94), after a fresh scan of the
        agent's roots; no snapshot id. Returns `{sessionId, agentSessionId, adopted}`: an
        existing session is returned with `adopted` False. A forgotten binding must use
        Restore; the error says why when there is no such session on disk. From a plain
        handler only."""
        return self._b.adopt_binding(agent, agentSessionId)

    def resume(
        self,
        sessionId: str,
        model: str | None = None,
        effort: str | None = None,
        *,
        caller: Caller | None = None,
    ) -> dict[str, Any]:
        """Resume a session hage holds, as `session.resume` does (API level 94; `model` and
        `effort`, level 95): a new process that continues its conversation. It waits for the
        agent to start; call it from a plain handler on your own thread, not in a method.
        `caller` (API level 97) is the agent session that asked, from `CommandCall.caller`: a
        session never resumes itself, so such a call is refused (`NotGranted`). None for a human."""
        return self._b.resume(sessionId, model, effort, caller.sessionId if caller else None)

    def foldName(self, text: str, sessionId: str | None = None) -> str | None:
        """`text` folded into a session name as core's name advice folds it (API level 33):
        the words of `text`, filler words removed, at most 12, cut at a word boundary at 64
        characters, then `-2`, `-3`, … until no session other than `sessionId` holds it as a
        current or a former name. None when nothing is left of `text`."""
        return self._b.fold_name(text, sessionId)

    def nameSources(self, sessionId: str) -> list[dict[str, str]]:
        """The short sources that core's name advice reads, in its order (API level 34):
        `{source, text}` for each of description, subject, reportedTitle, firstMessage and
        directory that has text. `LookupError` when no session has the id `sessionId`."""
        return self._b.name_sources(sessionId)

    def prompt(
        self,
        session_id: str,
        text: str,
        *,
        sender: str | None,
        hop: int,
        ifIdle: bool = True,
        wake: bool = False,
        wakeNote: str | None = None,
        queue: bool = False,
        origin: Origin | None = None,
        rule: str | None = None,
        channel: bool = True,
    ) -> dict[str, Any]:
        """Start a turn (API level 11): `{sent, refused, woke, requestId}`; `requestId` (API
        level 18) is the started turn's key, else None. With `ifIdle`, core checks in
        one step that the session has no turn, no open ask and no queued prompt, and else
        refuses (`busy`, `ask`, `queued`): it never queues, and it steers only into a prompt
        the agent's bridge holds open after the run's end (`sent`: `steered`, #923). A session hage
        does not drive is `not-driven`; with `wake`, an exited one is resumed headless first,
        unless another process runs it. Without `ifIdle`, a turn that runs gets it as a Send
        would (`sent`: `steered`, `queued` or `interrupted`). From a plain handler.

        A live session hage does not drive (API level 22), with `ifIdle`: core sends it
        through the agent's channel (hage's extension in the agent), which checks in the
        agent process that no turn runs and the editor is empty. `sent` is `started`, else
        `refused` is `busy`, `typing` (the human has a draft), `no-channel` (no channel,
        or an extension from before level 22) or `no-answer` (the agent did not answer in
        time; it may have sent it). Try a `no-answer` again with the same text: the agent
        knows the resend and answers it as before, never sending twice. While an earlier send
        to the session is still waiting for its answer, a second one is refused `busy`. Such a session is never
        woken.

        `queue` (API level 23), with `ifIdle`, for such a live session only: when a turn runs
        and the channel has a native follow-up queue, the agent queues the text
        behind the turn; `sent` is `queued`, with no draft check. The turn has its record and
        is in `turn` only when the agent starts it. A driven session ignores `queue`.

        `wakeNote` (API level 14): what the session's conversation says at a resume this
        prompt made, default "woken by the extension <id>".

        `origin` (API level 41), a prompt that counts as the human's; core sets its `sender`
        and `hop`. `"prepared reply"`: the human's turn, sender "human", hop 0, so the hop
        count starts again. `"acting rule"`, with `rule` (the rule's id): sender "the
        Assistant, for the human", hop 1; refused `acting-off` unless the core setting
        `assistantActing` is on, and never wakes a session. A live session hage does not
        drive gets it only through a channel that reads as the human (a codex queue, whatever
        `queue` is; omp and pi's channel), never claude's cross-session socket
        (`no-channel`).

        `channel=False` (API level 91): never the agent's channel. A session live in a
        terminal or a pane is `not-driven`, also with `wake`, and nothing is written to it
        (ADR 0010: a schedule never writes to a session it does not drive)."""
        return self._b.prompt(
            session_id, text, sender, hop, ifIdle, wake, wakeNote, queue, origin, rule, channel
        )

    def stop(self, session_id: str, *, ifIdle: bool = False) -> dict[str, Any]:
        """Stop the process of a session hage drives: `{stopped, refused, liveness}`.
        `refused` is `not-driven`, or with `ifIdle` (API level 14) `busy`, `ask` or `queued`
        as for `prompt`, checked in the same step as the stop. From a plain handler."""
        return self._b.stop(session_id, ifIdle)

    def cancel(self, session_id: str, *, requestId: str) -> dict[str, Any]:
        """Cancel a turn this extension started (API level 91), as `hage cancel` does:
        `{cancelled, refused, asks}`. `requestId` is the turn's key from `prompt` or
        `session.create`. Core first cancels all open asks of the session (`asks`, their
        ids; an ask has no link to its turn), then the turn. `refused` is `not-driven`, `not-running` (that turn does not
        run now: it ended, or it waits behind another) or `not-yours` (another extension or
        the human started it). The session stays. From a plain handler."""
        return self._b.cancel(session_id, requestId)

    def archive(self, session_id: str, archived: bool = True) -> None:
        """Archive a session, or take it out of the archive (level 51), as the human's
        `hage archive`; `session.archived` follows."""
        self._b.archive(session_id, archived)

    def forget(self, sessionId: str) -> dict[str, Any]:
        """Forget a session the extension stopped (level 121), as the human's `hage forget`:
        `{sessionId, entombed}`. The row goes to a small tombstone (`forgotten`), and the agent's
        own files stay. A live session is refused: stop it first. From a plain handler."""
        return self._b.forget(sessionId)

    def backgroundJobs(self, session_id: str) -> dict[str, Any]:
        """`session.backgroundJobs` (level 77): `{sessionId, readable, backgroundJobs}`, as
        `hage jobs --json` gives it. It reads the agent's files: from a plain handler."""
        return self._b.background_jobs(session_id)

    def turn(self, session_id: str) -> dict[str, Any] | None:
        """The turn that runs now in a session hage drives, else None:
        `{source, extension, sender, hop, startedAt, requestId}`. Any turn an extension did not
        start has hop 0. `requestId` (API level 18) is the key of a turn hage started, else
        None; `session.activity` gives it on a turn an extension started. From API level 22,
        also the turn an extension started through a live session's channel, until the agent
        says it ended."""
        return self._b.turn(session_id)

    def turns(self) -> list[dict[str, Any]]:
        """Each session of `list()` that is live, not archived and has a `turn`, as
        `{id, agent, turn}` (API level 68). It reads only the live sessions, so it is cheap to
        call each second, where `list()` builds a form for every session hage knows."""
        return self._b.turns()

    def storedTurns(self, sessionId: str) -> list[dict[str, Any]]:
        """The turns hage has read from a session's transcript, oldest first (API level 106), as
        `{id, source, startedAt, endedAt, state, recordId}`. `id` is the turn's id, as
        `turn.started` gives it; `state` is `running`, `completed`, `interrupted`, `error` or
        `unknown`; `recordId` is the agent's record the turn started from (claude: the uuid of
        the user record, which a scheduled fire names as its `turnId`), else None. It reads the
        transcript, so a session not read yet is read first. From a plain handler."""
        return self._b.stored_turns(sessionId)

    def brief(
        self, activeSince: float | None = None, ids: Iterable[str] = ()
    ) -> list[dict[str, Any]]:
        """Each session as `{id, agent, cwd, archived, live, liveness, lastActivityAt}` (level 82)."""
        return self._b.brief(activeSince, list(ids))


class _Asks:
    """Asks, for the Assistant's managed acting (API level 42, ADR 0006)."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def get(self, askId: str) -> dict[str, Any] | None:
        """The ask with the full id `askId`, as `hage ask show` gives it, else None: its
        `options`, and on a Question the `questions`, each with its `choices`."""
        return self._b.ask(askId)

    def pending(self) -> list[dict[str, Any]]:
        """Every pending ask, oldest first, as `get` gives each (level 44)."""
        return self._b.pending_asks()

    def answer(self, askId: str, answers: dict[str, Any], *, rule: str) -> dict[str, Any]:
        """Answer a **Question** ask for the human under the acting rule `rule`:
        `{answered, refused, reason, askId}`. `answers` maps each question's text to one
        of its `choices` by label (a list of labels for a multi-select question). The
        record says "the Assistant, for the human (rule <rule>)".

        Core refuses, with `reason` to show: `acting-off` (the `assistantActing` switch is
        off), `not-a-question` (a permission ask or a plan approval: only the human answers
        those), `not-an-option` (a label the agent did not offer: never free text),
        `incomplete` (not every question, or one not asked) and `closed` (no such ask, it
        has ended, or hage no longer holds it). From a plain handler."""
        return self._b.act_on_ask(askId, answers, rule)


class _Tasks:
    """Tasks, read only (API level 46)."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def get(self, handle: str) -> dict[str, Any] | None:
        """The task with the key (name) or id `handle`, else None: `{taskId, name,
        description, roots, launchCwd, createdAt, archived}`, as `hage task ls --json`."""
        return self._b.task(handle)

    def list(self) -> list[dict[str, Any]]:
        """Every task, archived ones too, each as `get` gives it (API level 92)."""
        return self._b.tasks()


class _Transcripts:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def tail(self, session_id: str, budget: int = 64 * 1024) -> dict[str, Any]:
        """The last `budget` bytes as normalized updates:
        `{updates, cursor, offset, reset, truncated}`; `offset` is where the read ended.
        From an `async def` handler only a read path already found answers: a session not
        found yet raises, so try again."""
        return self._b.transcript(session_id, None, budget, tail=True)

    def disk(
        self,
        agent: str,
        agentSessionId: str,
        cursor: dict[str, Any] | None = None,
        budget: int = 1024 * 1024,
    ) -> dict[str, Any]:
        """Read an On disk session by its binding, without adopting it (API level 94): the
        session must be in the last inventory snapshot. Answers `{path, cwd, messages, cursor,
        reset, truncated}`; `messages` are feed messages (`type`, `role`, `text`, `ref`, `at`)
        with no turn number. Read again from `cursor` while `truncated`. Plain handler only."""
        return self._b.disk_read(agent, agentSessionId, cursor, budget)

    def read(
        self, session_id: str, cursor: dict[str, Any] | None = None, budget: int = 1024 * 1024
    ) -> dict[str, Any]:
        """Updates since `cursor` (opaque; from the last read). `reset`: read from the start.
        From an `async def` handler only a read path already found answers: a session not
        found yet raises, so try again."""
        return self._b.transcript(session_id, cursor, budget, tail=False)

    def written(self, agent: str, path: str) -> dict[str, Any]:
        """When the session at a read path last wrote (`writtenAt`, seconds; None when its
        store has no row for it), and whether a turn runs in it now (`busy`). A member path
        gives the session's own time, not the store's (API level 137). Plain handler only."""
        return self._b.written(agent, path)

    def records(self, session_id: str) -> dict[str, Any]:
        """The whole file in the agent's own format: `{agent, records}`, each record as
        `{record, said}`. `said` is the provenance of a person's words in it, as on a
        `user_message_chunk` (`human`, `skill`, `injected`, ...), else None. From an `async def`
        handler only a read path already found answers: a session not found yet raises."""
        return self._b.transcript_records(session_id)


@dataclass(frozen=True)
class Batch:
    """The new messages of one session since this extractor's cursor. `look_back`: a
    reading again from the start, which a person asked for."""

    session_id: str
    messages: list[dict[str, Any]]
    look_back: bool = False


class Finds:
    """The `store` an extractor's handler gets: it writes only rows of this extractor
    (`<ext>.<key>`). They are written when the handler returns; a failed batch writes none."""

    def __init__(self, extractor: str) -> None:
        self.extractor = extractor
        self.found: list[dict[str, Any]] = []

    def put(self, artifacts: list[dict[str, Any]]) -> None:
        """Each: `value`, `kind` (file, url, inline), and optional `mediaType`, `how`,
        `title` (a real title only), `context` (the words around it), `body`, `ref`, and
        `status` (level 28): `found`, or `hidden` for a find the human sees only on request,
        with the reason in `how`. A value found again never changes a `kept` or `dismissed`
        row; a `found` find turns a `hidden` row into `found`, with its new `how`."""
        for a in artifacts:
            if a.get("extractor", self.extractor) != self.extractor:
                raise ValueError(f"{self.extractor} cannot write artifacts of {a['extractor']}")
            if a.get("kind") not in ARTIFACT_KINDS:
                raise ValueError(
                    f"an artifact's kind is one of {ARTIFACT_KINDS}, not {a.get('kind')!r}"
                )
            if not a.get("value"):
                raise ValueError("an artifact needs a value")
            if a.get("status", "found") not in FIND_STATUSES:
                raise ValueError(f"a find's status is one of {FIND_STATUSES}, not {a['status']!r}")
            self.found.append(dict(a))


def local_path(path: str, cwd: str = "/") -> str:
    """A path as an agent wrote it (`file://` URI, `~`, relative to `cwd`), made absolute and
    normal. The feed gives a write's `paths` this way; use it for paths found in text."""
    if path.startswith("file://"):
        path = unquote(urlparse(path).path)
    return os.path.normpath(os.path.join(cwd, os.path.expanduser(path)))


class _Messages:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def extractor(self, key: str, handler: Callable[[Batch, Finds], Any]) -> None:
        """An extractor `<id>.<key>` on the message feed: `handler(batch, store)`, from the
        messages that come after it is switched on. One batch at a time per session."""
        self._b.extractor(key, handler)

    def lookBack(self, session_id: str, key: str) -> None:
        """Read the session again from its start, for this extension's extractor `key` (API
        level 93). The handler gets the messages with `batch.look_back` set; the
        `messages.lookedBack` event says when it is done. `LookupError` when `key` is not one
        of this extension's extractors."""
        self._b.look_back(session_id, key)


class _Artifacts:
    """The artifact store (API level 7): each row as `artifacts.list` gives it."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def list(
        self, *, session_id: str | None = None, status: str | list[str] | None = None
    ) -> list[dict[str, Any]]:
        """Newest first; `status=None` is every status."""
        return self._b.artifacts(session_id, status)

    def get(self, artifact_id: int) -> dict[str, Any] | None:
        return self._b.artifact(artifact_id)

    def describe(self, artifact_id: int, text: str | None) -> dict[str, Any]:
        """Write an artifact's `description`, the only column an extension writes; it
        replaces the one before, and sends `artifacts.changed`."""
        return self._b.describe_artifact(artifact_id, text)


class _Complete(Protocol):
    """A driver's `complete`; one that cannot switch models takes only `system` and `user`."""

    def __call__(self, system: str, user: str, model: str | None = None) -> str: ...


class _Model:
    """The daemon's model driver. `complete` blocks: call it from a plain handler."""

    def __init__(
        self,
        complete: _Complete,
        render: Callable[[list[dict[str, Any]]], str],
        *,
        measured: Callable[[], tuple[float | None, float] | None] | None = None,
        log: Callable[[str, tuple[float | None, float]], None] | None = None,
    ) -> None:
        self._complete = complete
        self._render = render
        self._measured = measured
        self._log = log

    def complete(
        self, system: str, user: str, *, model: str | None = None, kind: str | None = None
    ) -> str:
        """`model` (level 45) names a model for this call, such as `claude-haiku-5-5`; None is
        the daemon's model. `kind` (level 62) logs the call's cost and time in hage's model
        call log as `<extension id>:<kind>`."""
        reply = (
            self._complete(system, user) if model is None else self._complete(system, user, model)
        )
        if kind and self._measured and self._log:
            measured = self._measured()
            if measured:
                self._log(kind, measured)
        return reply

    def render(self, updates: list[dict[str, Any]]) -> str:
        return self._render(updates)


class StatePeek(Protocol):
    """The read-only state of `hage.state.peek()` (API level 104): every read gives the default
    with no hage.db."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def items(self, prefix: str = "") -> list[tuple[str, Any]]: ...


class _State:
    """A JSON key-value store of this extension's own, kept in hage.db."""

    def __init__(self, b: Backend) -> None:
        self._b = b

    def get(self, key: str, default: Any = None) -> Any:
        return self._b.state().get(key, default)

    def put(self, key: str, value: Any) -> None:
        self._b.state().put(key, value)

    def delete(self, key: str) -> None:
        self._b.state().delete(key)

    def items(self, prefix: str = "") -> list[tuple[str, Any]]:
        return self._b.state().items(prefix)

    def peek(self) -> StatePeek:
        """A read-only view of this extension's state (`get`, `items`) that never creates
        hage.db: with no db, every read gives the default. For a check on a fresh home (API
        level 104)."""
        return self._b.state_peek()


class _Settings:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def get(self, key: str) -> Any:
        """This extension's own setting, as declared in extension.json. Read it at each use."""
        return self._b.setting(key)

    def core(self, key: str) -> Any:
        """A read-only core setting: theme, layout, textLength, lineage, subagentsTree,
        subagentNodes, skillsTree, skillNodes, terminalView, historyStyle, historyCount, and
        (API level 49) assistantActing, the switch for acting as the human, and (API level 59)
        agentAccess, `{read, talk, organise, drive}`: which access levels are on."""
        return self._b.core_setting(key)


class _Extensions:
    def __init__(self, b: Backend) -> None:
        self._b = b

    def get(self, id_: str, version: int | None = None) -> dict[str, Any] | None:
        """The meta of a loaded extension that meets `version`, else None."""
        return self._b.meta(id_, version)

    def list(self) -> list[dict[str, Any]]:
        return self._b.metas()


class _Ext:
    def __init__(self, b: Backend, id_: str) -> None:
        self._b = b
        self._id = id_

    def call(self, method: str, params: Any = None) -> Any:
        """From a plain handler. In an `async def` handler, use `await acall(...)`."""
        return self._b.call_other(self._id, method, params)

    async def acall(self, method: str, params: Any = None) -> Any:
        return await self._b.acall_other(self._id, method, params)

    def on(self, event: str, fn: Handler, *, order: int = 0) -> None:
        """A public event of that extension; it arrives while that extension is loaded."""
        self._b.on(self._id, event, fn, order)
