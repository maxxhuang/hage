"""Durable state the agents do not own.

Holds session identity, the app-id to agent-id binding, and liveness. It never
holds transcript content: the agents already own those bytes, and the fleet
measured ~113 MB. The one exception is a cached derivation — an inferred line over
bytes that cannot change.
"""

from __future__ import annotations

import itertools
import json
import re
import sqlite3
import time
from collections import namedtuple
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import tasks
from .handoff_text import fallback_request, points_only_to_handoff

if TYPE_CHECKING:
    from .inference import Measured

BACKUPS_KEPT = 3


class StoreTooNew(RuntimeError):
    def __init__(self, found: int, backups: Path | None) -> None:
        where = f" or restore a backup from {backups}" if backups is not None else ""
        super().__init__(
            f"hage.db is schema version {found}, but this hage reads version {SCHEMA_VERSION}."
            f" Install a newer hage{where}."
        )


def stored_version(path: Path) -> int | None:
    """The schema version of the store file, read without changing it; None when there is none."""
    if not path.exists():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


@dataclass(frozen=True)
class Migration:
    from_version: int
    to_version: int
    backup: Path | None


_MIGRATIONS = [
    """
    CREATE TABLE session (
        session_id        TEXT PRIMARY KEY,
        agent_type        TEXT NOT NULL,
        origin            TEXT NOT NULL,
        cwd               TEXT NOT NULL,
        mode              TEXT,
        agent_session_id  TEXT,
        liveness          TEXT NOT NULL,
        created_at        REAL NOT NULL
    );
    CREATE INDEX session_agent_session_id ON session(agent_session_id);
    """,
    """
    ALTER TABLE session ADD COLUMN config TEXT NOT NULL DEFAULT '{}';
    ALTER TABLE session ADD COLUMN exited_at REAL;
    ALTER TABLE session ADD COLUMN liveness_reason TEXT;
    """,
    """
    CREATE TABLE ask (
        ask_id           TEXT PRIMARY KEY,
        session_id       TEXT NOT NULL REFERENCES session(session_id),
        tool_call_id     TEXT,
        tool_call        TEXT NOT NULL,
        options          TEXT NOT NULL,
        state            TEXT NOT NULL,
        chosen_option_id TEXT,
        chosen_kind      TEXT,
        answered_by      TEXT,
        answered_at      REAL,
        note             TEXT,
        outcome          TEXT,
        created_at       REAL NOT NULL
    );
    CREATE INDEX ask_session ON ask(session_id);
    CREATE INDEX ask_state ON ask(state);
    CREATE INDEX ask_tool_call_id ON ask(tool_call_id);
    """,
    """
    ALTER TABLE session ADD COLUMN transcript_path TEXT;
    ALTER TABLE session ADD COLUMN cursor TEXT;
    ALTER TABLE session ADD COLUMN last_activity_at REAL;
    ALTER TABLE session ADD COLUMN discovered_at REAL;
    CREATE INDEX session_binding ON session(agent_type, agent_session_id);
    """,
    """
    CREATE TABLE task (
        task_id      TEXT PRIMARY KEY,
        name         TEXT NOT NULL UNIQUE,
        description  TEXT NOT NULL,
        roots        TEXT NOT NULL DEFAULT '[]',
        launch_cwd   TEXT,
        created_at   REAL NOT NULL,
        archived_at  REAL
    );
    CREATE TABLE task_event (
        event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id     TEXT,
        session_id  TEXT,
        kind        TEXT NOT NULL,
        detail      TEXT,
        at          REAL NOT NULL
    );
    CREATE INDEX task_event_task ON task_event(task_id);
    CREATE TABLE tombstone (
        agent_type       TEXT NOT NULL,
        agent_session_id TEXT NOT NULL,
        session_id       TEXT NOT NULL,
        cwd              TEXT,
        forgotten_at     REAL NOT NULL,
        PRIMARY KEY (agent_type, agent_session_id)
    );
    ALTER TABLE session ADD COLUMN task_id TEXT REFERENCES task(task_id);
    ALTER TABLE session ADD COLUMN task_assigned_by TEXT;
    ALTER TABLE session ADD COLUMN task_assigned_at REAL;
    ALTER TABLE session ADD COLUMN archived_at REAL;
    CREATE INDEX session_task ON session(task_id);
    """,
    """
    CREATE TABLE inferred (
        session_id TEXT NOT NULL,
        kind       TEXT NOT NULL,
        state      TEXT NOT NULL,
        PRIMARY KEY (session_id, kind)
    );
    """,
    """
    ALTER TABLE session ADD COLUMN description TEXT;
    """,
    """
    ALTER TABLE ask ADD COLUMN answers TEXT;
    """,
    """
    ALTER TABLE ask ADD COLUMN ended_by TEXT;
    ALTER TABLE ask ADD COLUMN result TEXT;
    """,
    """
    CREATE TABLE activity_turn (
        session_id   TEXT    NOT NULL,
        inode        INTEGER NOT NULL,
        start_offset INTEGER NOT NULL,
        end_offset   INTEGER,
        started_at   REAL,
        ended_at     REAL,
        end_reason   TEXT,
        source       TEXT    NOT NULL,
        request      TEXT,
        request_key  TEXT,
        line         TEXT,
        line_key     TEXT,
        ran_at       REAL,
        PRIMARY KEY (session_id, start_offset)
    );
    CREATE TABLE activity_scan (
        session_id TEXT PRIMARY KEY,
        state      TEXT NOT NULL
    );
    """,
    """
    ALTER TABLE ask ADD COLUMN feedback TEXT;
    """,
    # Turns scanned before prompt keys existed cannot group: scan them again.
    """
    ALTER TABLE activity_turn ADD COLUMN prompt_key TEXT;
    DELETE FROM activity_turn;
    DELETE FROM activity_scan;
    """,
    """
    ALTER TABLE ask ADD COLUMN handed_back_at REAL;
    """,
    """
    ALTER TABLE ask ADD COLUMN deadline_at REAL;
    """,
    """
    ALTER TABLE session ADD COLUMN parent_id TEXT;
    ALTER TABLE session ADD COLUMN forked INTEGER NOT NULL DEFAULT 0;
    CREATE INDEX session_parent ON session(parent_id);
    """,
    """
    ALTER TABLE session ADD COLUMN runs_in TEXT NOT NULL DEFAULT 'hage';
    """,
    """
    ALTER TABLE session ADD COLUMN seeded INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE session ADD COLUMN seed TEXT;
    """,
    """
    ALTER TABLE session ADD COLUMN unsent_prompt TEXT;
    """,
    # The measured History calls a Whole-session read estimate is counted from.
    """
    CREATE TABLE history_call (
        kind        TEXT NOT NULL,
        cost_usd    REAL NOT NULL,
        duration_ms REAL NOT NULL,
        at          REAL NOT NULL
    );
    CREATE INDEX history_call_kind ON history_call(kind, at);
    """,
    """
    ALTER TABLE session ADD COLUMN interrupted TEXT;
    """,
    # Activity and Subject moved to the built-in extension `inferred` (#281); its cache is
    # copied into that extension's state, which `extension_host.StateStore` also creates.
    """
    CREATE TABLE IF NOT EXISTS extension_state (ext TEXT NOT NULL, key TEXT NOT NULL,
        value TEXT NOT NULL, PRIMARY KEY (ext, key));
    INSERT OR IGNORE INTO extension_state
        SELECT 'inferred', session_id || ':' || kind, state FROM inferred;
    """,
    """
    DROP TABLE IF EXISTS inferred;
    """,
    # No foreign key to `session`: a kept artifact outlives a forgotten session.
    """
    CREATE TABLE artifact (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        session     TEXT NOT NULL,
        extractor   TEXT NOT NULL,
        value       TEXT NOT NULL,
        body        TEXT,
        kind        TEXT NOT NULL,
        media_type  TEXT,
        how         TEXT,
        title       TEXT,
        status      TEXT NOT NULL DEFAULT 'found',
        first_at    REAL NOT NULL,
        last_at     REAL NOT NULL,
        count       INTEGER NOT NULL DEFAULT 1,
        ref         TEXT,
        UNIQUE (session, extractor, value)
    );
    CREATE INDEX artifact_status ON artifact(status);
    CREATE TABLE artifact_session (
        session      TEXT PRIMARY KEY,
        name         TEXT,
        agent        TEXT NOT NULL,
        cwd          TEXT,
        task_id      TEXT,
        task         TEXT,
        forgotten_at REAL NOT NULL
    );
    CREATE TABLE artifact_gap (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        extractor   TEXT NOT NULL,
        session     TEXT NOT NULL,
        turn_from   INTEGER,
        turn_to     INTEGER,
        error       TEXT NOT NULL,
        at          REAL NOT NULL
    );
    CREATE INDEX artifact_gap_session ON artifact_gap(session, extractor);
    """,
    # The message feed: when each extractor was switched on, and a transcript cursor per
    # (extractor, session). A cursor of '{}' reads from the start.
    """
    CREATE TABLE message_extractor (
        extractor TEXT PRIMARY KEY,
        on_at     REAL NOT NULL
    );
    CREATE TABLE message_cursor (
        extractor TEXT NOT NULL,
        session   TEXT NOT NULL,
        cursor    TEXT NOT NULL,
        PRIMARY KEY (extractor, session)
    );
    """,
    # An artifact's context: the words around it where it was first found.
    """
    ALTER TABLE artifact ADD COLUMN context TEXT;
    """,
    # A model's one sentence about an artifact, written by the built-in `artifact-notes` (#335).
    """
    ALTER TABLE artifact ADD COLUMN description TEXT;
    """,
    # Who started a turn hage drives, when an extension did: the transcript does not say. The
    # turn is the first one that starts at or after `transcript_offset` (#356).
    """
    CREATE TABLE turn_origin (
        session_id        TEXT    NOT NULL,
        transcript_offset INTEGER NOT NULL,
        at                REAL    NOT NULL,
        extension         TEXT    NOT NULL,
        sender            TEXT,
        hop               INTEGER NOT NULL
    );
    CREATE INDEX turn_origin_session ON turn_origin(session_id);
    """,
    # The turn's key, and the transcript's size at its end: the turn started between the two
    # offsets. A row from before has neither.
    """
    ALTER TABLE turn_origin ADD COLUMN request_id TEXT;
    ALTER TABLE turn_origin ADD COLUMN end_offset INTEGER;
    """,
    # Session names (#367): `session.name` is the current one; `session_name` has every name
    # a session holds, current and former, so that no two sessions hold one name.
    """
    ALTER TABLE session ADD COLUMN name TEXT;
    CREATE TABLE session_name (
        name       TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        at         REAL NOT NULL
    );
    CREATE INDEX session_name_session ON session_name(session_id);
    """,
    # A History call's cost may be unknown (#365): the CLI did not price its model at list.
    """
    CREATE TABLE history_call_new (
        kind        TEXT NOT NULL,
        cost_usd    REAL,
        duration_ms REAL NOT NULL,
        at          REAL NOT NULL
    );
    INSERT INTO history_call_new SELECT kind, cost_usd, duration_ms, at FROM history_call;
    DROP TABLE history_call;
    ALTER TABLE history_call_new RENAME TO history_call;
    CREATE INDEX history_call_kind ON history_call(kind, at);
    """,
    # A session an extension creates (#411): a name that never changes, and its own
    # standing text, given at each create and resume.
    """
    ALTER TABLE session ADD COLUMN name_fixed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE session ADD COLUMN standing TEXT;
    """,
    # A turn's origin: "prepared reply" or "acting rule" (with the rule's id).
    """
    ALTER TABLE turn_origin ADD COLUMN origin TEXT;
    ALTER TABLE turn_origin ADD COLUMN rule TEXT;
    """,
    # Retained metadata outlives Restore too, for saved labels and missing relatives.
    # An unbound created session has no native id, but must still be recoverable.
    """
    ALTER TABLE session ADD COLUMN name_source TEXT;
    CREATE TABLE tombstone_new (
        session_id       TEXT PRIMARY KEY,
        agent_type       TEXT NOT NULL,
        agent_session_id TEXT,
        cwd              TEXT,
        forgotten_at     REAL NOT NULL
    );
    INSERT OR REPLACE INTO tombstone_new
        SELECT session_id, agent_type, agent_session_id, cwd, forgotten_at
        FROM tombstone ORDER BY forgotten_at;
    DROP TABLE tombstone;
    ALTER TABLE tombstone_new RENAME TO tombstone;
    CREATE UNIQUE INDEX tombstone_binding ON tombstone(agent_type, agent_session_id)
        WHERE agent_session_id IS NOT NULL;
    CREATE TABLE retained_session (
        session_id TEXT PRIMARY KEY,
        state      TEXT NOT NULL
    );
    """,
    # `hage read` by an agent session: a transcript cursor per (reader, target) (#581).
    """
    CREATE TABLE read_cursor (
        reader TEXT NOT NULL,
        target TEXT NOT NULL,
        cursor TEXT NOT NULL,
        PRIMARY KEY (reader, target)
    );
    """,
    # The Session ask after each turn, from the Request call (ADR 0008). No backfill.
    """
    ALTER TABLE activity_turn ADD COLUMN session_ask TEXT;
    """,
    # The model catalog of each agent (#589): the last good one, and the last failed refresh.
    """
    CREATE TABLE model_catalog (
        agent           TEXT PRIMARY KEY,
        catalog         TEXT,
        refreshed_at    REAL,
        last_error      TEXT,
        last_attempt_at REAL
    );
    """,
    # The reported model of a session (#598): {model, effort, at}; and when hage last changed
    # its config, so a shown value can say a change is still applying.
    """
    ALTER TABLE session ADD COLUMN reported TEXT;
    ALTER TABLE session ADD COLUMN config_at REAL;
    """,
    # Drop `/context` (`STREAM_START`) skill turns and reset their scan state so they re-scan
    # as `injected` without re-creating those turns.
    """
    DELETE FROM activity_scan
    WHERE session_id IN (
        SELECT DISTINCT session_id FROM activity_turn
        WHERE source = 'skill'
          AND request IN ('/context', 'run /context', 'run the /context command')
    );
    DELETE FROM activity_turn
    WHERE source = 'skill'
      AND request IN ('/context', 'run /context', 'run the /context command');
    """,
    """
    CREATE INDEX session_last_activity ON session(last_activity_at);
    CREATE INDEX session_liveness ON session(liveness);
    """,
    # The prompts an update drain held, sent after the restart (#687): {session, text, origin}.
    """
    CREATE TABLE held_prompt (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id  TEXT NOT NULL,
        text        TEXT NOT NULL,
        origin      TEXT NOT NULL,
        held_at     REAL NOT NULL
    );
    """,
    # Who started a session an extension created, as it says it (#710): "schedule nightly".
    """
    ALTER TABLE session ADD COLUMN started_by TEXT;
    ALTER TABLE session ADD COLUMN started_by_ext TEXT;
    """,
    # The agent record a turn starts from (#736), so a scheduled fire links to its turn. A session
    # with a scheduled turn scans again to fill it.
    """
    ALTER TABLE activity_turn ADD COLUMN record_id TEXT;
    DELETE FROM activity_scan
    WHERE session_id IN (SELECT DISTINCT session_id FROM activity_turn WHERE source = 'scheduled');
    """,
    # An agy fire starts a scheduled turn with its step as the record id (#761). An agy session
    # scans again, so its past fires get their turns.
    """
    DELETE FROM activity_scan
    WHERE session_id IN (SELECT session_id FROM session WHERE agent_type = 'agy');
    """,
    # A turn an agent session started has no extension (#806): its origin row keeps NULL, not "".
    """
    CREATE TABLE turn_origin_new (
        session_id        TEXT    NOT NULL,
        transcript_offset INTEGER NOT NULL,
        at                REAL    NOT NULL,
        extension         TEXT,
        sender            TEXT,
        hop               INTEGER NOT NULL,
        request_id        TEXT,
        end_offset        INTEGER,
        origin            TEXT,
        rule              TEXT
    );
    INSERT INTO turn_origin_new SELECT session_id, transcript_offset, at, NULLIF(extension, ''),
        sender, hop, request_id, end_offset, origin, rule FROM turn_origin;
    DROP TABLE turn_origin;
    ALTER TABLE turn_origin_new RENAME TO turn_origin;
    CREATE INDEX turn_origin_session ON turn_origin(session_id);
    """,
    # A session a schedule starts per run is left out of the search index.
    """
    ALTER TABLE session ADD COLUMN unindexed INTEGER NOT NULL DEFAULT 0;
    """,
    # Whether the Request call read a turn as a control message, not work (#838). No backfill.
    """
    ALTER TABLE activity_turn ADD COLUMN request_control INTEGER;
    """,
]

SCHEMA_VERSION = len(_MIGRATIONS)

ARTIFACT_KINDS = ("file", "url", "inline")
ARTIFACT_STATUSES = ("found", "kept", "dismissed", "hidden")
# What an extractor may write at a first find: `hidden` is its own call, with the reason in `how`.
FIND_STATUSES = ("found", "hidden")
# What a view shows unless asked: a dismissed or hidden artifact is not.
SHOWN_STATUSES = ("kept", "found")
# Who placed a session in its task: `task_assigned_by`. AGENT: the session itself, as it
# joins the task it made.
HUMAN, RULE, EXTENSION, AGENT = "human", "rule", "extension", "agent"


# KeyError's own str() is the repr of its key, which is all a user saw: "hage: 'x'".
class _Unmatched(KeyError):
    noun = "item"

    def __init__(self, handle: str, reason: str | None = None) -> None:
        super().__init__(handle)
        self.reason = reason

    def __str__(self) -> str:
        return self.reason or f"no {self.noun} matches {self.args[0]!r}"


class _Ambiguous(KeyError):
    noun = "item"
    SHOWN = 5

    def __init__(self, handle: str, matches: list[str] = ()) -> None:
        super().__init__(handle)
        self.matches = list(matches)

    def __str__(self) -> str:
        more = len(self.matches) - self.SHOWN
        return (
            f"{self.args[0]!r} matches {len(self.matches)} {self.noun}s; type more of it: "
            + ", ".join(self.matches[: self.SHOWN])
            + (f", and {more} more" if more > 0 else "")
        )


class UnknownSession(_Unmatched):
    noun = "session"


class ForgottenSession(UnknownSession):
    """A known address that requires Restore before it can be used."""

    def __init__(self, handle: str, session_id: str) -> None:
        self.session_id = session_id
        super().__init__(handle, reason=f"session {session_id} is forgotten; restore it first")


class AmbiguousSessionPrefix(_Ambiguous):
    noun = "session"


class SessionNameRefused(ValueError):
    """A session name that is not well formed, is reserved, or is not this session's."""


class SessionNameFixed(SessionNameRefused):
    def __init__(self, row: SessionRow) -> None:
        super().__init__(
            f"the name {row.name!r} of session {row.session_id} is fixed: the"
            " extension that created it keeps it"
        )


class SessionNameTaken(SessionNameRefused):
    def __init__(self, name: str, holder: str) -> None:
        super().__init__(f"the name {name!r} is taken by session {holder}")
        self.name = name
        self.holder = holder


SESSION_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESERVED_NAMES = ("assistant",)


def check_session_name(text: str) -> str:
    """A session name as typed, lowercased; refused when it is not one."""
    name = text.strip().lower()
    if not SESSION_NAME_RE.fullmatch(name):
        raise SessionNameRefused(
            f"{text!r} is not a session name: 1-64 letters, digits, - and _, starting with a"
            " letter or a digit"
        )
    if name in RESERVED_NAMES:
        raise SessionNameRefused(f"{name!r} is reserved")
    return name


NAME_MAX = 64
NAME_ADVICE_WORDS = 12
FILLER_WORDS = frozenset(
    "a an the and or but of to for in on at by with from into about as is are was were be"
    " been it its this that these those i me my we our you your please can could would should"
    " will shall let lets just do does some any".split()
)


def _join_to(words: list[str], limit: int) -> str:
    name = ""
    for word in words:
        longer = f"{name}-{word}" if name else word
        if len(longer) > limit:
            return name or word[:limit]
        name = longer
    return name


def fold_session_name(text: str) -> str | None:
    """`text` folded into a session name (#406): the `tasks.slug` fold, filler words removed,
    at most `NAME_ADVICE_WORDS` words, cut at a word boundary to `NAME_MAX` characters. None
    when nothing is left."""
    words = [w for w in tasks.words(text) if w not in FILLER_WORDS][:NAME_ADVICE_WORDS]
    return _join_to(words, NAME_MAX) or None


class UnknownAsk(_Unmatched):
    noun = "ask"


class AmbiguousAskPrefix(_Ambiguous):
    noun = "ask"


class UnknownTask(_Unmatched):
    noun = "task"


class AmbiguousTaskPrefix(_Ambiguous):
    noun = "task"


class UnknownArtifact(_Unmatched):
    noun = "artifact"


class TaskNameTaken(ValueError):
    """Names are typed at a CLI, so `--task foo` has to mean exactly one thing."""


class AskAlreadyResolved(Exception):
    """Answering the wrong thing is worse than answering nothing: a resolved ask is
    never re-answered, and the attempt is an error rather than a no-op.

    An expired ask says *why* and what to do instead. It is the one resolution a human
    can walk into without having done anything, and "already expired-to-terminal" told
    them nothing about an agent they can see still waiting.
    """

    _LOST_ROUTE = (
        "this app can no longer answer it — the agent may well still be sitting at that"
        " dialog, so answer it there"
    )
    GUIDANCE = {"unreachable": _LOST_ROUTE, "expired-to-terminal": _LOST_ROUTE}
    # hage started the agent, so it has no dialog of its own, and it stops with the daemon.
    NO_DIALOG = (
        "hage started this agent, so it has no dialog of its own to answer at;"
        " if the session stopped, `hage resume {session}` continues it"
    )
    WHERE = {
        "dialog": "at {agent}'s own dialog",
        "policy": "by {agent}'s own policy",
        "nobody": "in {agent} with no decision",
    }
    RESULT = {"ran": " (the tool ran)", "not-run": " (the tool did not run)"}

    def __init__(
        self,
        ask_id: str,
        state: str,
        note: str | None = None,
        *,
        agent: str = "the agent",
        ended_by: str | None = None,
        result: str | None = None,
        ended_at: float | None = None,
        origin: str | None = None,
        session_id: str | None = None,
    ) -> None:
        if state == "ended-elsewhere":
            where = self.WHERE.get(ended_by or "", "elsewhere").format(agent=agent)
            when = time.strftime(" at %H:%M:%S", time.localtime(ended_at)) if ended_at else ""
            message = (
                f"ask {ask_id} ended {where}{when}{self.RESULT.get(result or '', '')}."
                " This answer was not sent"
            )
        else:
            guidance = self.GUIDANCE.get(state)
            if guidance and origin == "created":
                guidance = self.NO_DIALOG.format(session=session_id)
            detail = ". ".join(p for p in (note, guidance) if p)
            message = f"ask {ask_id} is already {state}" + (f": {detail}" if detail else "")
        super().__init__(message)
        self.ask_id = ask_id
        self.state = state


SessionBrief = namedtuple(
    "SessionBrief",
    "session_id agent_type origin cwd agent_session_id liveness exited_at liveness_reason"
    " transcript_path last_activity_at archived_at runs_in",
)


@dataclass(frozen=True)
class SessionRow:
    session_id: str
    agent_type: str
    origin: str
    cwd: str
    mode: str | None
    agent_session_id: str | None
    liveness: str
    created_at: float
    config: dict[str, str]
    exited_at: float | None
    liveness_reason: str | None
    transcript_path: str | None = None
    cursor: dict | None = None
    last_activity_at: float | None = None
    discovered_at: float | None = None
    task_id: str | None = None
    # `human`, `rule` or `extension`. A placement someone made and a placement a declared rule made
    # are both real, and telling them apart is the difference between "this is where it
    # belongs" and "this is where nothing contradicted".
    task_assigned_by: str | None = None
    task_assigned_at: float | None = None
    archived_at: float | None = None
    # A human's own words, verbatim; `None` until one is written. Never written by the app.
    description: str | None = None
    # A missing parent remains a saved relationship; Forget never makes children roots.
    parent_id: str | None = None
    forked: bool = False
    # Started with a text handoff of the parent's context (#176), not a fork.
    seeded: bool = False
    # The handoff's preamble, waiting for the first prompt; `None` once it is sent.
    seed: str | None = None
    # `hage` (hage runs the agent) or `pane` (the agent's own CLI in a Herdr pane is the
    # one writer). A Take over or a hand-over changes it; origin never changes.
    runs_in: str = "hage"
    # A pane's first prompt the bridge could not send: {text, reason, at}, until dismissed.
    unsent_prompt: dict | None = None
    # A daemon stop ended its process: {at, turnCut}, until a resume or a dismiss.
    interrupted: dict | None = None
    # The session name (#367), lowercase; its former names are in `former_names`.
    name: str | None = None
    # Set by the extension that created it (#411): no rename and no clear.
    name_fixed: bool = False
    standing: str | None = None
    name_source: str | None = None
    # The **reported model**: {model, effort, at}, the agent's last report. None until one.
    reported: dict | None = None
    # When `session.setConfig` last changed `config`; None for a config stated at the spawn.
    config_at: float | None = None
    # The label the extension that created it (`started_by_ext`) gave it: "schedule nightly".
    started_by: str | None = None
    started_by_ext: str | None = None
    # Left out of the search index: a per-run schedule session.
    unindexed: bool = False


@dataclass(frozen=True)
class AskRow:
    """One permission ask and the decision made about it. Written once, resolved once,
    and rewritten only when the agent's own record shows it did not act on hage's answer
    (`overrule_answer`)."""

    ask_id: str
    session_id: str
    tool_call_id: str | None
    tool_call: dict
    options: list[dict]
    state: str
    chosen_option_id: str | None
    chosen_kind: str | None
    answered_by: str | None
    answered_at: float | None
    note: str | None
    outcome: dict | None
    created_at: float
    answers: dict | None = None
    # `hage` / `dialog` / `policy` / `nobody`: who ended the question.
    ended_by: str | None = None
    # `ran` / `not-run` / `unknown`: what the agent's own record showed, never intent.
    result: str | None = None
    # What the human told the agent with a deny, sent as the deny's message.
    feedback: str | None = None
    # Set while pending: hage let go, and the agent's own dialog decides.
    handed_back_at: float | None = None
    # Set at open for a hook that decides first; past it the agent's own policy decides.
    deadline_at: float | None = None


@dataclass(frozen=True)
class TaskRow:
    """A unit of work a human declared.

    `task_id` is the identity and never changes; `name` is the handle typed at the CLI
    and may be renamed. `description` is the human's words, stored verbatim — the app
    reads it out and never rewrites it.
    """

    task_id: str
    name: str
    description: str
    roots: list[str]
    launch_cwd: str | None
    created_at: float
    archived_at: float | None


@dataclass(frozen=True)
class TombstoneRow:
    agent_type: str
    agent_session_id: str | None
    session_id: str
    cwd: str | None
    forgotten_at: float
    label: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class TaskEventRow:
    event_id: int
    task_id: str | None
    session_id: str | None
    kind: str
    detail: str | None
    at: float


@dataclass(frozen=True)
class ArtifactRow:
    id: int
    session_id: str
    extractor: str
    value: str
    body: str | None
    kind: str
    media_type: str | None
    how: str | None
    title: str | None
    status: str
    first_at: float
    last_at: float
    count: int
    ref: Any
    context: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class GapRow:
    id: int
    extractor: str
    session_id: str
    turn_from: int | None
    turn_to: int | None
    error: str
    at: float


_CATALOG_SELECT = "SELECT catalog, refreshed_at, last_error, last_attempt_at FROM model_catalog"


def _stored_catalog(row: tuple[Any, ...]) -> dict[str, Any]:
    catalog, refreshed_at, last_error, last_attempt_at = row
    return {
        "catalog": json.loads(catalog) if catalog else None,
        "refreshedAt": refreshed_at,
        "lastError": last_error,
        "lastAttemptAt": last_attempt_at,
    }


def read_model_catalogs(path: Path) -> dict[str, dict[str, Any]]:
    """`Store.model_catalog` for each agent with a row, read without the daemon: read-only,
    no migration. A store that is not there yet, or older than the table, has none."""
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute("SELECT agent, " + _CATALOG_SELECT[len("SELECT ") :]).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {agent: _stored_catalog(tuple(rest)) for agent, *rest in rows}


# The Store methods that write a session row and tell no session event (#733), with why. Any
# other row write tells one, so the fleet page reads the row by a hint.
NO_HINT = {
    "take_seed": "the seed is in no reply; `seeded` keeps its value",
    "set_cursor": "the cursor is in no reply; its one caller sets the activity time with it",
}


class Store:
    def __init__(self, conn: sqlite3.Connection, *, backups: Path | None = None) -> None:
        self._conn = conn
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._backups = backups
        # The last `migrate` call's result; None when it found the store current.
        self.migration: Migration | None = None
        # Told each core event (`session.found`, `ask.closed`, …) after its change is written.
        self.observe: Callable[[str, dict[str, Any]], None] | None = None

    def _tell(self, event: str, payload: dict[str, Any]) -> None:
        if self.observe is not None:
            self.observe(event, payload)

    def _changed(self, session_id: str) -> None:
        self._tell("session.changed", {"sessionId": session_id})

    @classmethod
    def open(cls, path: Path | str, *, migrate: bool = True) -> Store:
        path = Path(path)
        store = cls(
            sqlite3.connect(str(path), isolation_level=None), backups=path.parent / "backups"
        )
        if migrate:
            store.migrate()
        return store

    @classmethod
    def in_memory(cls) -> Store:
        store = cls(sqlite3.connect(":memory:", isolation_level=None))
        store.migrate()
        return store

    def close(self) -> None:
        self._conn.close()

    def migrate(self) -> Migration | None:
        """Bring the store to `SCHEMA_VERSION`. A store from a newer hage is refused."""
        current = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise StoreTooNew(current, self._backups)
        if current == SCHEMA_VERSION:
            self.migration = None
            return None
        backup = self._backup(current) if current > 0 and self._backups is not None else None
        for version in range(current, SCHEMA_VERSION):
            self._apply(version)
        self.migration = Migration(current, SCHEMA_VERSION, backup)
        return self.migration

    def _apply(self, version: int) -> None:
        script = _MIGRATIONS[version]
        try:
            self._conn.executescript(
                f"BEGIN;\n{script}\nPRAGMA user_version = {version + 1};\nCOMMIT;"
            )
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    def _backup(self, version: int) -> Path:
        assert self._backups is not None
        self._backups.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        dest = self._backups / f"hage.db.v{version}.{stamp}"
        target = sqlite3.connect(dest)
        try:
            self._conn.backup(target)
        except BaseException:
            target.close()
            dest.unlink(missing_ok=True)
            raise
        target.close()
        kept = sorted(self._backups.glob("hage.db.v*.*"), key=lambda p: p.name.rsplit(".", 1)[-1])
        for old in kept[:-BACKUPS_KEPT]:
            old.unlink(missing_ok=True)
        return dest

    def create_session(
        self,
        *,
        session_id: str,
        agent_type: str,
        origin: str,
        cwd: str,
        mode: str | None,
        created_at: float,
        liveness: str = "alive",
        parent_id: str | None = None,
        forked: bool = False,
        runs_in: str = "hage",
        seeded: bool = False,
        seed: str | None = None,
    ) -> SessionRow:
        self._conn.execute(
            "INSERT INTO session (session_id, agent_type, origin, cwd, mode,"
            " agent_session_id, liveness, created_at, parent_id, forked, runs_in, seeded, seed)"
            " VALUES (?,?,?,?,?,NULL,?,?,?,?,?,?,?)",
            (
                session_id,
                agent_type,
                origin,
                cwd,
                mode,
                liveness,
                created_at,
                parent_id,
                int(forked),
                runs_in,
                int(seeded or seed is not None),
                seed,
            ),
        )
        self._tell(
            "session.found", {"sessionId": session_id, "agent": agent_type, "origin": origin}
        )
        return self.get(session_id)

    def adopt(
        self,
        *,
        session_id: str,
        agent_type: str,
        agent_session_id: str,
        cwd: str,
        transcript_path: str | None,
        last_activity_at: float,
        discovered_at: float,
    ) -> SessionRow:
        """Take on a session the app never started, read-only.

        Liveness is **`unknown`** on adoption and stays stored that way. Whether the
        process is up is re-derived every sweep; a stored answer would be a claim about
        the present, and those rot. What is known about how it ended — if anything ever
        is — goes in `liveness_reason`.
        """
        self._conn.execute(
            "INSERT INTO session (session_id, agent_type, origin, cwd, mode,"
            " agent_session_id, liveness, created_at, transcript_path,"
            " last_activity_at, discovered_at)"
            " VALUES (?,?,'foreign',?,NULL,?,'unknown',?,?,?,?)",
            (
                session_id,
                agent_type,
                cwd,
                agent_session_id,
                discovered_at,
                transcript_path,
                last_activity_at,
                discovered_at,
            ),
        )
        self._tell(
            "session.found", {"sessionId": session_id, "agent": agent_type, "origin": "foreign"}
        )
        return self.get(session_id)

    def find_binding(self, agent_type: str, agent_session_id: str) -> SessionRow | None:
        """Has this agent session already been adopted, or created by the app?

        Keyed on the pair, not on the id alone: the agents mint their own ids and
        nothing stops two of them colliding.
        """
        row = self._conn.execute(
            "SELECT session_id FROM session WHERE agent_type = ? AND agent_session_id = ?",
            (agent_type, agent_session_id),
        ).fetchone()
        return self.get(row["session_id"]) if row else None

    def set_activity(self, session_id: str, last_activity_at: float) -> None:
        """A timestamp, never an adjective. *Stale*, *working* and *stalled* are computed
        from this at the moment of reading; a stored one drifts from what it describes.
        Told only when the time moved: each read of the transcript sets it."""
        cur = self._conn.execute(
            "UPDATE session SET last_activity_at = ?"
            " WHERE session_id = ? AND last_activity_at IS NOT ?",
            (last_activity_at, session_id, last_activity_at),
        )
        if cur.rowcount:
            self._changed(session_id)

    def set_cwd(self, session_id: str, cwd: str) -> None:
        self._conn.execute("UPDATE session SET cwd = ? WHERE session_id = ?", (cwd, session_id))
        self._changed(session_id)

    def set_transcript(self, session_id: str, transcript_path: str) -> None:
        self._conn.execute(
            "UPDATE session SET transcript_path = ? WHERE session_id = ?",
            (transcript_path, session_id),
        )
        self._changed(session_id)

    def set_cursor(self, session_id: str, cursor: dict) -> None:
        """A position plus what makes it checkable. Cursors, never transcript content."""
        self._conn.execute(
            "UPDATE session SET cursor = ? WHERE session_id = ?",
            (json.dumps(cursor, sort_keys=True), session_id),
        )

    def read_cursor(self, reader: str, target: str) -> dict | None:
        r = self._conn.execute(
            "SELECT cursor FROM read_cursor WHERE reader = ? AND target = ?", (reader, target)
        ).fetchone()
        return json.loads(r["cursor"]) if r else None

    def set_read_cursor(self, reader: str, target: str, cursor: dict) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO read_cursor VALUES (?, ?, ?)",
            (reader, target, json.dumps(cursor, sort_keys=True)),
        )

    def forget(self, session_id: str, at: float, *, label: dict | None = None) -> str:
        """Retain identity, display and resume metadata, never conversation content.

        The saved copy, name reservations and removal commit together, before observers
        discard extension caches. The agent's own files are untouched.
        """
        with self._transaction():
            row = self.get(session_id)
            state = self._retained_state(row)
            saved = asdict(row)
            # A failed pane launch can leave its first prompt here. It is not a label.
            saved.pop("unsent_prompt", None)
            state.update(
                session=saved,
                names=[
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT name, at FROM session_name WHERE session_id = ? ORDER BY at, name",
                        (session_id,),
                    )
                ],
                label=self._bounded_label(
                    {**state.get("label", {}), "nameSource": row.name_source, **(label or {})}
                ),
                warnings=state.get("warnings", []),
                nameConflicts=[],
                releasedNames=state.get("releasedNames", []),
                missingFields=state.get("missingFields", []),
            )
            if state["label"].get("subject") and "subjectAt" not in state["label"]:
                if "subjectAt" not in state["missingFields"]:
                    state["missingFields"].append("subjectAt")
            elif "subjectAt" in state["label"]:
                state["missingFields"] = [f for f in state["missingFields"] if f != "subjectAt"]
            if ask := self.session_asks(session_id).get(session_id):
                state["sessionAsk"] = ask
            self._save_retained(session_id, state)
            # Save the parent's label while it still exists, regardless of forget order.
            for child in self._conn.execute(
                "SELECT * FROM session WHERE parent_id = ?", (session_id,)
            ).fetchall():
                child_state = self._retained_state(_row(child))
                child_state["parent"] = self._relative_label(row)
                self._save_retained(child["session_id"], child_state)
            self._conn.execute(
                "INSERT OR REPLACE INTO tombstone"
                " (session_id, agent_type, agent_session_id, cwd, forgotten_at) VALUES (?,?,?,?,?)",
                (session_id, row.agent_type, row.agent_session_id, row.cwd, at),
            )
            self._keep_artifact_label(row, at)
            self._remove(session_id, keep_kept=True, retained=True)
        self._tell("session.forgotten", {"sessionId": session_id, "restorable": True})
        return row.session_id

    def remove(self, session_id: str, *, into: str | None = None) -> None:
        """The row and everything hung on it, with no tombstone. Its children become
        roots, with no link to the grandparent: that is continuity nobody declared.

        The human kept its kept artifacts: they go `into` the session this row was a copy
        of, else they stay with a copy of the label, as after a forget."""
        if into is not None:
            self._move_artifacts(session_id, into)
        else:
            try:
                self._keep_artifact_label(self.get(session_id), time.time())
            except UnknownSession:
                pass
        self._remove(session_id, keep_kept=True)

    def _move_artifacts(self, old: str, new: str) -> None:
        """A value both sessions found: one row, with both counts, the wider times, and
        `kept` if either is."""
        with self._transaction():
            self._conn.execute(
                "UPDATE artifact AS n SET count = n.count + o.count,"
                " first_at = MIN(n.first_at, o.first_at), last_at = MAX(n.last_at, o.last_at),"
                " status = CASE WHEN o.status = 'kept' THEN 'kept' ELSE n.status END"
                " FROM artifact AS o WHERE o.session = ? AND n.session = ?"
                " AND n.extractor = o.extractor AND n.value = o.value",
                (old, new),
            )
            self._conn.execute(
                "UPDATE OR IGNORE artifact SET session = ? WHERE session = ?", (new, old)
            )
            self._conn.execute("DELETE FROM artifact WHERE session = ?", (old,))
            self._conn.execute("UPDATE artifact_gap SET session = ? WHERE session = ?", (new, old))

    def _remove(self, session_id: str, *, keep_kept: bool, retained: bool = False) -> None:
        self._conn.execute(
            "DELETE FROM artifact WHERE session = ?"
            + (" AND status != 'kept'" if keep_kept else ""),
            (session_id,),
        )
        self._conn.execute("DELETE FROM artifact_gap WHERE session = ?", (session_id,))
        self._conn.execute("DELETE FROM message_cursor WHERE session = ?", (session_id,))
        self._conn.execute(
            "DELETE FROM read_cursor WHERE reader = ? OR target = ?", (session_id, session_id)
        )
        if not retained:
            self._conn.execute(
                "UPDATE session SET parent_id = NULL WHERE parent_id = ?", (session_id,)
            )
        self._conn.execute("DELETE FROM ask WHERE session_id = ?", (session_id,))
        self._conn.execute("DELETE FROM activity_turn WHERE session_id = ?", (session_id,))
        self._conn.execute("DELETE FROM activity_scan WHERE session_id = ?", (session_id,))
        self._conn.execute("DELETE FROM turn_origin WHERE session_id = ?", (session_id,))
        if not retained:
            self._conn.execute("DELETE FROM session_name WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM retained_session WHERE session_id = ?", (session_id,))
        self._conn.execute("DELETE FROM session WHERE session_id = ?", (session_id,))
        if not retained:
            self._tell("session.forgotten", {"sessionId": session_id})

    def turn_scan(self, session_id: str) -> dict[str, Any] | None:
        r = self._conn.execute(
            "SELECT state FROM activity_scan WHERE session_id = ?", (session_id,)
        ).fetchone()
        return json.loads(r["state"]) if r else None

    def save_turns(
        self,
        session_id: str,
        inode: int,
        state: dict[str, Any],
        changed: list[dict[str, Any]],
        *,
        reset: bool,
    ) -> None:
        """One scan slice, all or nothing. A reopened turn loses its end line."""
        with self._transaction():
            if reset:
                self._conn.execute("DELETE FROM activity_turn WHERE session_id = ?", (session_id,))
                self._conn.execute("DELETE FROM turn_origin WHERE session_id = ?", (session_id,))
            self._conn.executemany(
                """INSERT INTO activity_turn (session_id, inode, start_offset, end_offset,
                       started_at, ended_at, end_reason, source, prompt_key, record_id)
                   VALUES (:session_id, :inode, :start_offset, :end_offset,
                       :started_at, :ended_at, :end_reason, :source, :prompt_key, :record_id)
                   ON CONFLICT (session_id, start_offset) DO UPDATE SET
                       inode = excluded.inode, end_offset = excluded.end_offset,
                       started_at = excluded.started_at, ended_at = excluded.ended_at,
                       end_reason = excluded.end_reason, source = excluded.source,
                       prompt_key = excluded.prompt_key, record_id = excluded.record_id,
                       line = CASE WHEN excluded.end_offset IS NULL THEN NULL ELSE line END,
                       line_key = CASE WHEN excluded.end_offset IS NULL THEN NULL
                                       ELSE line_key END""",
                [
                    {
                        "prompt_key": None,
                        "record_id": None,
                        **t,
                        "session_id": session_id,
                        "inode": inode,
                    }
                    for t in changed
                ],
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO activity_scan (session_id, state) VALUES (?, ?)",
                (session_id, json.dumps(state)),
            )

    def put_turn_text(
        self, session_id: str, start_offset: int, end_offset: int | None, text: dict[str, Any]
    ) -> None:
        """Kept only if the turn still ends where it ended when its text was read."""
        fields = (
            "request",
            "request_key",
            "request_control",
            "session_ask",
            "line",
            "line_key",
            "ran_at",
        )
        sets = ", ".join(f"{f} = :{f}" for f in fields if f in text)
        self._conn.execute(
            f"UPDATE activity_turn SET {sets} WHERE session_id = :session_id"
            " AND start_offset = :start_offset AND end_offset IS :end_offset",
            {
                **{f: text[f] for f in fields if f in text},
                "session_id": session_id,
                "start_offset": start_offset,
                "end_offset": end_offset,
            },
        )

    def add_history_call(
        self, kind: str, cost_usd: float | None, duration_ms: float, at: float, *, keep: int
    ) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO history_call (kind, cost_usd, duration_ms, at) VALUES (?, ?, ?, ?)",
                (kind, cost_usd, duration_ms, at),
            )
            self._conn.execute(
                """DELETE FROM history_call WHERE kind = ? AND rowid NOT IN (
                       SELECT rowid FROM history_call WHERE kind = ?
                       ORDER BY at DESC, rowid DESC LIMIT ?)""",
                (kind, kind, keep),
            )

    def history_call_means(self) -> dict[str, Measured]:
        """Per call kind: the mean cost in USD and the mean time in ms. The mean cost is
        unknown while the newest call's cost is: the model may have changed to one the CLI
        does not price at list."""
        rows = self._conn.execute(
            """SELECT kind,
                      CASE WHEN (SELECT n.cost_usd FROM history_call n WHERE n.kind = c.kind
                                 ORDER BY n.at DESC, n.rowid DESC LIMIT 1) IS NOT NULL
                           THEN AVG(cost_usd) END,
                      AVG(duration_ms)
               FROM history_call c GROUP BY kind"""
        )
        return {kind: (cost, ms) for kind, cost, ms in rows}

    def turns(self, session_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM activity_turn WHERE session_id = ? ORDER BY start_offset", (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def add_turn_origin(
        self,
        session_id: str,
        transcript_offset: int,
        at: float,
        *,
        request_id: str,
        extension: str | None,
        sender: str | None,
        hop: int,
        origin: str | None = None,
        rule: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO turn_origin (session_id, transcript_offset, at, request_id, extension,"
            " sender, hop, origin, rule) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, transcript_offset, at, request_id, extension, sender, hop, origin, rule),
        )

    def end_turn_origin(self, session_id: str, request_id: str, end_offset: int) -> None:
        self._conn.execute(
            "UPDATE turn_origin SET end_offset = ? WHERE session_id = ? AND request_id = ?",
            (end_offset, session_id, request_id),
        )

    def turn_origins(self, session_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT transcript_offset, end_offset, at, request_id, extension, sender, hop,"
            " origin, rule FROM turn_origin WHERE session_id = ? ORDER BY transcript_offset, at",
            (session_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def session_ask_before(self, session_id: str, start_offset: int) -> str | None:
        """The Session ask of the nearest earlier turn that has one."""
        r = self._conn.execute(
            "SELECT session_ask FROM activity_turn WHERE session_id = ? AND start_offset < ?"
            " AND session_ask IS NOT NULL ORDER BY start_offset DESC LIMIT 1",
            (session_id, start_offset),
        ).fetchone()
        return r["session_ask"] if r else None

    def session_asks(self, session_id: str | None = None) -> dict[str, dict[str, str]]:
        """Per session, the newest turn's Session ask (`from` "sessionAsk"); else, for a live
        session restored from Forgotten, the Session ask saved with it; else its first Request
        (`from` "request"). A session with none is left out."""
        only = "" if session_id is None else " AND session_id = ?"
        args = () if session_id is None else (session_id,)
        out: dict[str, dict[str, str]] = {}
        for asks in (  # lowest precedence first
            self._first_request(only, args),
            self._restored_asks(only, args),
            self._first_turn_value("session_ask", "sessionAsk", "DESC", only, args),
        ):
            out.update(asks)
        return out

    def _first_request(self, only: str, args: tuple[str, ...]) -> dict[str, dict[str, str]]:
        """Per session, the fallback of `fallback_request`. A Request without "hand" is no
        pointer, so the first one per session that is no control message is read in SQL; the
        Requests with "hand" are read in Python."""
        turns: dict[str, list[tuple[int, str | None, bool]]] = {}
        plain = self._conn.execute(
            "SELECT session_id, start_offset, request FROM (SELECT session_id, start_offset,"
            " request, ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY start_offset) AS n"
            " FROM activity_turn WHERE request IS NOT NULL AND request NOT LIKE '%hand%'"
            f" AND request_control IS NOT 1{only}) WHERE n = 1",
            args,
        )
        for r in plain:
            turns.setdefault(r["session_id"], []).append((r["start_offset"], r["request"], False))
        handed = self._conn.execute(
            "SELECT session_id, start_offset, request, request_control FROM activity_turn"
            f" WHERE request LIKE '%hand%'{only}",
            args,
        )
        for r in handed:
            turns.setdefault(r["session_id"], []).append(
                (r["start_offset"], r["request"], r["request_control"] == 1)
            )
        out: dict[str, dict[str, str]] = {}
        for session_id, rows in turns.items():
            rows.sort(key=lambda t: t[0])
            if text := fallback_request((request, control) for _, request, control in rows):
                out[session_id] = {"text": text, "from": "request"}
        return out

    def handoff_before(self, session_id: str, start_offset: int) -> str | None:
        """The session's first Request that only points to a handoff, before a turn: the source
        of the work that turn names."""
        rows = self._conn.execute(
            "SELECT request FROM activity_turn WHERE session_id = ? AND start_offset < ?"
            " AND request LIKE '%hand%' ORDER BY start_offset",
            (session_id, start_offset),
        )
        return next((r["request"] for r in rows if points_only_to_handoff(r["request"])), None)

    def _first_turn_value(
        self, column: str, source: str, order: str, only: str, args: tuple[str, ...]
    ) -> dict[str, dict[str, str]]:
        rows = self._conn.execute(
            f"""SELECT session_id, {column} AS text FROM (
                    SELECT session_id, {column}, ROW_NUMBER() OVER (
                        PARTITION BY session_id ORDER BY start_offset {order}) AS n
                    FROM activity_turn WHERE {column} IS NOT NULL{only})
                WHERE n = 1""",
            args,
        )
        return {r["session_id"]: {"text": r["text"], "from": source} for r in rows}

    def _restored_asks(self, only: str, args: tuple[str, ...]) -> dict[str, dict[str, str]]:
        """A saved ask that only points to a handoff is no ask: sessions forgotten before the
        fallback skipped such a Request still show the work they name, if any."""
        rows = self._conn.execute(
            "SELECT session_id, r.state FROM retained_session r JOIN session USING (session_id)"
            f" WHERE r.state LIKE '%\"sessionAsk\"%'{only}",
            args,
        )
        out: dict[str, dict[str, str]] = {}
        for r in rows:
            ask = json.loads(r["state"]).get("sessionAsk")
            if not ask:
                continue
            if ask.get("from") == "request" and points_only_to_handoff(ask.get("text")):
                continue
            out[r["session_id"]] = ask
        return out

    def trails(self, limit: int) -> dict[str, dict[str, Any]]:
        """Per session, the end lines of its newest `limit` finished turns that have one,
        oldest first, and `open`: its newest indexed turn has not ended. A session with no
        end line is left out."""
        rows = self._conn.execute(
            """SELECT session_id, line, ended_at FROM (
                   SELECT session_id, line, ended_at, ROW_NUMBER() OVER (
                       PARTITION BY session_id ORDER BY start_offset DESC) AS n
                   FROM activity_turn WHERE line IS NOT NULL AND end_offset IS NOT NULL)
               WHERE n <= ? ORDER BY session_id, n DESC""",
            (limit,),
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out.setdefault(r["session_id"], {"steps": [], "open": False})["steps"].append(
                {"text": r["line"], "at": r["ended_at"]}
            )
        opened = self._conn.execute(
            """SELECT session_id FROM (
                   SELECT session_id, end_offset, ROW_NUMBER() OVER (
                       PARTITION BY session_id ORDER BY start_offset DESC) AS n
                   FROM activity_turn)
               WHERE n = 1 AND end_offset IS NULL"""
        ).fetchall()
        for r in opened:
            if r["session_id"] in out:
                out[r["session_id"]]["open"] = True
        return out

    def latest_turn_starts(self) -> dict[str, float]:
        """When each session's newest indexed turn started."""
        rows = self._conn.execute(
            "SELECT session_id, MAX(started_at) AS at FROM activity_turn"
            " WHERE started_at IS NOT NULL GROUP BY session_id"
        ).fetchall()
        return {r["session_id"]: r["at"] for r in rows}

    def last_written(self, origin_window: float) -> dict[str, float]:
        """When the human last started a turn in each session, typed or by a slash command.
        A turn an extension started is not theirs: the rule of `history.with_origins`."""
        rows = self._conn.execute(
            """SELECT t.session_id, MAX(t.started_at) AS at FROM activity_turn t
               WHERE t.source IN ('human', 'skill') AND t.started_at IS NOT NULL
               AND NOT EXISTS (
                   SELECT 1 FROM turn_origin o
                   WHERE o.session_id = t.session_id AND o.transcript_offset <= t.start_offset
                   AND (o.end_offset IS NULL OR t.start_offset < o.end_offset)
                   AND (o.end_offset IS NOT NULL OR ABS(t.started_at - o.at) <= ?)
                   AND NOT EXISTS (
                       SELECT 1 FROM activity_turn p
                       WHERE p.session_id = t.session_id
                       AND p.start_offset >= o.transcript_offset
                       AND p.start_offset < t.start_offset))
               GROUP BY t.session_id""",
            (origin_window,),
        ).fetchall()
        return {r["session_id"]: r["at"] for r in rows}

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def bind_agent_session(self, session_id: str, agent_session_id: str) -> SessionRow:
        """Record the id the agent generated. The app's id was minted first and never changes."""
        cur = self._conn.execute(
            "UPDATE session SET agent_session_id = ? WHERE session_id = ?",
            (agent_session_id, session_id),
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def set_liveness(self, session_id: str, liveness: str) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET liveness = ? WHERE session_id = ?", (liveness, session_id)
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def set_runs_in(self, session_id: str, runs_in: str) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET runs_in = ? WHERE session_id = ?", (runs_in, session_id)
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def take_seed(self, session_id: str) -> str | None:
        """The waiting handoff preamble, once: the first prompt carries it."""
        seed = self.get(session_id).seed
        if seed is not None:
            self._conn.execute("UPDATE session SET seed = NULL WHERE session_id = ?", (session_id,))
        return seed

    def set_mode(self, session_id: str, mode: str) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET mode = ? WHERE session_id = ?", (mode, session_id)
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def set_config(
        self, session_id: str, config: dict[str, str], *, changed_at: float | None = None
    ) -> SessionRow:
        """Record only what the app actually stated. What it never stated, it never re-states.
        `changed_at`: a change to a session's config, not the config of its spawn."""
        cur = self._conn.execute(
            "UPDATE session SET config = ?, config_at = COALESCE(?, config_at)"
            " WHERE session_id = ?",
            (json.dumps(config, sort_keys=True), changed_at, session_id),
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def set_reported(self, session_id: str, model: str, effort: str | None, at: float) -> None:
        """The agent's report, also when it is the same value again: `at` is the newest."""
        self._conn.execute(
            "UPDATE session SET reported = ? WHERE session_id = ?",
            (json.dumps({"model": model, "effort": effort, "at": at}), session_id),
        )
        self._changed(session_id)

    def mark_exited(
        self,
        session_id: str,
        *,
        liveness: str,
        reason: str,
        exited_at: float | None,
        tell: bool = True,
        stopped: bool = False,
    ) -> SessionRow:
        """An exit the daemon watched. The reason is why `$?` alone is not enough:
        both agents exit 0 on client disconnect, so only the app's own record
        distinguishes dismissed from abandoned."""
        cur = self._conn.execute(
            "UPDATE session SET liveness = ?, liveness_reason = ?, exited_at = ?"
            " WHERE session_id = ?",
            (liveness, reason, exited_at, session_id),
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        if tell:
            self._tell(
                "session.ended",
                {
                    "sessionId": session_id,
                    "liveness": liveness,
                    "reason": reason,
                    "stopped": stopped,
                },
            )
        return self.get(session_id)

    def reconcile_orphans(
        self,
        reason: str = "the daemon exited while this session was live",
        last_event_at: Callable[[str], float | None] = lambda _: None,
    ) -> list[SessionRow]:
        """Called once at daemon start. A row still claiming `alive` outlived the daemon
        that was driving it, and the agent died with it (measured: both agents exit on
        stdin EOF). Nobody watched that exit, so it is `unknown`, never `exited-crashed` —
        the reason carries what is actually known."""
        ids = [
            r["session_id"]
            for r in self._conn.execute(
                "SELECT session_id FROM session WHERE liveness = 'alive'"
            ).fetchall()
        ]
        # A clean stop marked its sessions already, and knew which turns it cut.
        now = time.time()
        for session_id in ids:
            # No stop time was recorded: the crash is dated at the session's last event.
            at = last_event_at(session_id)
            found = json.dumps({"at": now if at is None else at, "turnCut": False})
            self._conn.execute(
                "UPDATE session SET liveness = 'unknown', liveness_reason = ?,"
                " interrupted = coalesce(interrupted, ?) WHERE session_id = ?",
                (reason, found, session_id),
            )
            self._tell(
                "session.ended", {"sessionId": session_id, "liveness": "unknown", "reason": reason}
            )
        # The stop time was never recorded, so the time is when this daemon found the ask.
        self.end_open_asks(
            answered_at=time.time(),
            note="the daemon stopped while this ask was open; found at the next start",
        )
        return [self.get(i) for i in ids]

    def end_open_asks(self, *, answered_at: float, note: str) -> list[str]:
        """The daemon went away with these asks open: hage lost its route to each one.

        Never auto-answered: a default is an answer, and the app's whole claim is that a
        human made every decision it holds. Older `lost` rows stay as written.
        """
        rows = self._conn.execute(
            "SELECT ask_id, session_id FROM ask WHERE state = 'pending'"
        ).fetchall()
        self._conn.execute(
            "UPDATE ask SET state = 'unreachable', answered_at = ?, note = ?,"
            " ended_by = 'nobody', result = 'unknown' WHERE state = 'pending'",
            (answered_at, note),
        )
        for r in rows:
            self._closed(r["session_id"], r["ask_id"], "unreachable")
        return [r["ask_id"] for r in rows]

    def _closed(self, session_id: str, ask_id: str, how: str) -> None:
        self._tell("ask.closed", {"sessionId": session_id, "askId": ask_id, "how": how})

    def get(self, session_id: str) -> SessionRow:
        row = self._conn.execute(
            "SELECT * FROM session WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            stone = self._conn.execute(
                "SELECT session_id FROM tombstone WHERE session_id = ?", (session_id,)
            ).fetchone()
            if stone is not None:
                raise ForgottenSession(session_id, stone["session_id"])
            raise UnknownSession(session_id)
        return _row(row)

    def resolve(self, handle: str) -> SessionRow:
        """Accept an app session id or the agent's own in full, a session name (current or
        former, in any case), or a prefix of an id matching exactly one session, in that
        order. App id beats native id."""
        rows = self._conn.execute(
            "SELECT session_id, agent_session_id FROM session"
            " WHERE substr(session_id, 1, ?) = ? OR substr(agent_session_id, 1, ?) = ?"
            " UNION ALL SELECT session_id, agent_session_id FROM tombstone"
            " WHERE substr(session_id, 1, ?) = ? OR substr(agent_session_id, 1, ?) = ?",
            (len(handle), handle, len(handle), handle) * 2,
        ).fetchall()
        for column in ("session_id", "agent_session_id"):
            exact = [r for r in rows if r[column] == handle]
            if len(exact) > 1:
                raise AmbiguousSessionPrefix(handle, _matches(exact))
            if exact:
                return self.get(exact[0]["session_id"])
        holder = self.name_holder(handle)
        if holder is not None:
            return self.get(holder)
        if not rows:
            raise UnknownSession(handle)
        if len(rows) > 1:
            raise AmbiguousSessionPrefix(handle, _matches(rows))
        return self.get(rows[0]["session_id"])

    # -- asks -------------------------------------------------------------

    def create_ask(
        self,
        *,
        ask_id: str,
        session_id: str,
        tool_call_id: str | None,
        tool_call: dict,
        options: list[dict],
        created_at: float,
        deadline_at: float | None = None,
    ) -> AskRow:
        """The payload is stored verbatim. Never summarized, never reformatted: what the
        human answers must be what the agent asked."""
        self._conn.execute(
            "INSERT INTO ask (ask_id, session_id, tool_call_id, tool_call, options,"
            " state, created_at, deadline_at) VALUES (?,?,?,?,?,'pending',?,?)",
            (
                ask_id,
                session_id,
                tool_call_id,
                json.dumps(tool_call),
                json.dumps(options),
                created_at,
                deadline_at,
            ),
        )
        self._tell("ask.opened", {"sessionId": session_id, "askId": ask_id})
        return self.get_ask(ask_id)

    def answer_ask(
        self,
        ask_id: str,
        *,
        option_id: str,
        kind: str,
        answered_by: str,
        answered_at: float,
        answers: dict[str, str] | None = None,
        feedback: str | None = None,
    ) -> AskRow:
        cur = self._conn.execute(
            "UPDATE ask SET state = 'answered', chosen_option_id = ?, chosen_kind = ?,"
            " answered_by = ?, answered_at = ?, answers = ?, feedback = ?, ended_by = 'hage'"
            " WHERE ask_id = ? AND state = 'pending'",
            (
                option_id,
                kind,
                answered_by,
                answered_at,
                json.dumps(answers) if answers is not None else None,
                feedback,
                ask_id,
            ),
        )
        if cur.rowcount == 0:
            raise self.why_not_pending(ask_id)
        ask = self.get_ask(ask_id)
        self._closed(ask.session_id, ask_id, "answered")
        return ask

    def cancel_ask(
        self, ask_id: str, *, answered_at: float, reason: str, ended_by: str = "hage"
    ) -> AskRow:
        """Cancellation is not a decision about the tool. It is the app saying it is not
        answering, which is why it never becomes a rejection."""
        cur = self._conn.execute(
            "UPDATE ask SET state = 'cancelled', answered_at = ?, note = ?, ended_by = ?"
            " WHERE ask_id = ? AND state = 'pending'",
            (answered_at, reason, ended_by, ask_id),
        )
        if cur.rowcount == 0:
            raise self.why_not_pending(ask_id)
        ask = self.get_ask(ask_id)
        self._closed(ask.session_id, ask_id, "cancelled")
        return ask

    def mark_unreachable(
        self,
        ask_id: str,
        *,
        answered_at: float,
        reason: str,
        ended_by: str | None = None,
        result: str | None = None,
    ) -> AskRow:
        """This app can no longer answer the question. It says nothing about the agent.

        A state of its own rather than `cancelled`: cancellation is this app declining
        to answer, while this is the app losing its route to the question. The agent may
        still be sitting at its dialog, and the record has to leave room for that rather
        than imply anyone decided anything.

        Older rows read `expired-to-terminal`, from when this app kept a clock. They are
        left as written — they *were* expirations under that design, and rewriting them
        would be inventing a history.
        """
        cur = self._conn.execute(
            "UPDATE ask SET state = 'unreachable', answered_at = ?, note = ?, ended_by = ?,"
            " result = ? WHERE ask_id = ? AND state = 'pending'",
            (answered_at, reason, ended_by, result, ask_id),
        )
        if cur.rowcount == 0:
            raise self.why_not_pending(ask_id)
        ask = self.get_ask(ask_id)
        self._closed(ask.session_id, ask_id, "unreachable")
        return ask

    def end_elsewhere(
        self, ask_id: str, *, answered_at: float, ended_by: str, result: str, note: str
    ) -> AskRow:
        """The agent's own record shows the question ended, and hage did not decide it."""
        cur = self._conn.execute(
            "UPDATE ask SET state = 'ended-elsewhere', answered_at = ?, ended_by = ?,"
            " result = ?, note = ? WHERE ask_id = ? AND state = 'pending'",
            (answered_at, ended_by, result, note, ask_id),
        )
        if cur.rowcount == 0:
            raise self.why_not_pending(ask_id)
        ask = self.get_ask(ask_id)
        self._closed(ask.session_id, ask_id, "ended-elsewhere")
        return ask

    def overrule_answer(
        self, ask_id: str, *, answered_at: float, ended_by: str, result: str, note: str
    ) -> AskRow:
        """The agent's own record contradicts a hage answer: the agent took a decision
        made elsewhere and dropped hage's. hage's try stays only in the note."""
        self._conn.execute(
            "UPDATE ask SET state = 'ended-elsewhere', chosen_option_id = NULL,"
            " chosen_kind = NULL, answered_by = NULL, answers = NULL, feedback = NULL,"
            " answered_at = ?,"
            " ended_by = ?, result = ?, note = ? WHERE ask_id = ? AND state = 'answered'",
            (answered_at, ended_by, result, note, ask_id),
        )
        return self.get_ask(ask_id)

    def hand_back(self, ask_id: str, at: float) -> AskRow:
        """hage stops holding the ask; it stays pending until the agent's record ends it."""
        cur = self._conn.execute(
            "UPDATE ask SET handed_back_at = ? WHERE ask_id = ? AND state = 'pending'"
            " AND handed_back_at IS NULL",
            (at, ask_id),
        )
        if cur.rowcount == 0:
            ask = self.get_ask(ask_id)
            if ask.state == "pending":
                raise AskAlreadyResolved(ask_id, "handed back")
            raise self.why_not_pending(ask_id)
        ask = self.get_ask(ask_id)
        self._closed(ask.session_id, ask_id, "handed-back")
        return ask

    def learn_result(self, ask_id: str, result: str) -> None:
        self._conn.execute(
            "UPDATE ask SET result = ? WHERE ask_id = ? AND result IS NULL", (result, ask_id)
        )

    def bind_ask_call(self, ask_id: str, tool_call_id: str) -> None:
        self._conn.execute(
            "UPDATE ask SET tool_call_id = ? WHERE ask_id = ? AND tool_call_id IS NULL",
            (tool_call_id, ask_id),
        )

    def ask_for_call(self, session_id: str, tool_call_id: str) -> AskRow | None:
        row = self._conn.execute(
            "SELECT * FROM ask WHERE session_id = ? AND tool_call_id = ?"
            " ORDER BY created_at DESC LIMIT 1",
            (session_id, tool_call_id),
        ).fetchone()
        return _ask_row(row) if row is not None else None

    def record_ask_outcome(self, ask_id: str, outcome: dict) -> AskRow:
        self._conn.execute(
            "UPDATE ask SET outcome = ? WHERE ask_id = ? AND outcome IS NULL",
            (json.dumps(outcome), ask_id),
        )
        return self.get_ask(ask_id)

    def get_ask(self, ask_id: str) -> AskRow:
        row = self._conn.execute("SELECT * FROM ask WHERE ask_id = ?", (ask_id,)).fetchone()
        if row is None:
            raise UnknownAsk(ask_id)
        return _ask_row(row)

    def resolve_ask(self, handle: str) -> AskRow:
        rows = self._conn.execute(
            "SELECT * FROM ask WHERE ask_id = ? OR ask_id LIKE ? ORDER BY ask_id",
            (handle, handle + "%"),
        ).fetchall()
        exact = [r for r in rows if r["ask_id"] == handle]
        if exact:
            return _ask_row(exact[0])
        if not rows:
            raise UnknownAsk(handle)
        if len(rows) > 1:
            raise AmbiguousAskPrefix(handle, [r["ask_id"] for r in rows])
        return _ask_row(rows[0])

    def pending_asks(self, session_id: str | None = None) -> list[AskRow]:
        sql = "SELECT * FROM ask WHERE state = 'pending'"
        args: tuple = ()
        if session_id is not None:
            sql += " AND session_id = ?"
            args = (session_id,)
        return [_ask_row(r) for r in self._conn.execute(sql + " ORDER BY created_at", args)]

    def recently_resolved(self, since: float) -> list[AskRow]:
        """Asks that stopped being answerable in the last little while.

        So that "nothing waiting on you" is never the whole story while an agent is
        visibly still sitting at a dialog.
        """
        return [
            _ask_row(r)
            for r in self._conn.execute(
                "SELECT * FROM ask WHERE state != 'pending' AND answered_at >= ?"
                " ORDER BY answered_at",
                (since,),
            )
        ]

    def standing_grants(self) -> set[str]:
        """The sessions given an `allow_always`. The agent remembers the grant; the app stores
        no rule, only that one was given, so later un-asked tool calls are explicable."""
        return {
            r[0]
            for r in self._conn.execute(
                "SELECT DISTINCT session_id FROM ask WHERE chosen_kind = 'allow_always'"
            )
        }

    def asks_for_session(self, session_id: str) -> list[AskRow]:
        return [
            _ask_row(r)
            for r in self._conn.execute(
                "SELECT * FROM ask WHERE session_id = ? ORDER BY created_at", (session_id,)
            )
        ]

    def why_not_pending(self, ask_id: str) -> Exception:
        row = self._conn.execute(
            "SELECT a.state, a.note, a.ended_by, a.result, a.answered_at, s.agent_type,"
            " s.origin, a.session_id"
            " FROM ask a LEFT JOIN session s USING (session_id) WHERE a.ask_id = ?",
            (ask_id,),
        ).fetchone()
        if row is None:
            return UnknownAsk(ask_id)
        return AskAlreadyResolved(
            ask_id,
            row["state"],
            row["note"],
            agent=row["agent_type"] or "the agent",
            ended_by=row["ended_by"],
            result=row["result"],
            ended_at=row["answered_at"],
            origin=row["origin"],
            session_id=row["session_id"],
        )

    # -- tasks -------------------------------------------------------------

    def create_task(
        self,
        *,
        task_id: str,
        name: str,
        description: str,
        roots: list[str],
        launch_cwd: str | None,
        created_at: float,
    ) -> TaskRow:
        try:
            self._conn.execute(
                "INSERT INTO task (task_id, name, description, roots, launch_cwd,"
                " created_at) VALUES (?,?,?,?,?,?)",
                (task_id, name, description, json.dumps(roots), launch_cwd, created_at),
            )
        except sqlite3.IntegrityError as exc:
            raise TaskNameTaken(name) from exc
        self.record_task_event(task_id=task_id, kind="created", detail=name, at=created_at)
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> TaskRow:
        row = self._conn.execute("SELECT * FROM task WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise UnknownTask(task_id)
        return _task_row(row)

    def resolve_task(self, handle: str) -> TaskRow:
        """By name first, then by id or an unambiguous prefix of either. The name is
        what a human types, so it wins outright."""
        exact = self._conn.execute(
            "SELECT * FROM task WHERE name = ? OR task_id = ?", (handle, handle)
        ).fetchone()
        if exact is not None:
            return _task_row(exact)
        rows = self._conn.execute(
            "SELECT * FROM task WHERE name LIKE ? OR task_id LIKE ?",
            (handle + "%", handle + "%"),
        ).fetchall()
        if not rows:
            raise UnknownTask(handle)
        if len(rows) > 1:
            raise AmbiguousTaskPrefix(handle, sorted(r["name"] for r in rows))
        return _task_row(rows[0])

    def task_names(self) -> set[str]:
        return {r["name"] for r in self._conn.execute("SELECT name FROM task")}

    def list_tasks(self) -> list[TaskRow]:
        return [_task_row(r) for r in self._conn.execute("SELECT * FROM task ORDER BY created_at")]

    def rename_task(self, task_id: str, name: str, at: float) -> TaskRow:
        """Explicit and recorded. The id underneath does not move, so nothing that
        pointed at this task stops pointing at it."""
        before = self.get_task(task_id)
        try:
            self._conn.execute("UPDATE task SET name = ? WHERE task_id = ?", (name, task_id))
        except sqlite3.IntegrityError as exc:
            raise TaskNameTaken(name) from exc
        self.record_task_event(
            task_id=task_id, kind="renamed", detail=f"{before.name} -> {name}", at=at
        )
        return self.get_task(task_id)

    def describe_task(self, task_id: str, description: str, at: float) -> TaskRow:
        """Editing the description **never re-keys the task**: the handle was frozen at
        creation, and re-deriving it would reshuffle grouping under whoever is reading."""
        self._conn.execute(
            "UPDATE task SET description = ? WHERE task_id = ?", (description, task_id)
        )
        self.record_task_event(task_id=task_id, kind="described", detail=description, at=at)
        return self.get_task(task_id)

    def set_task_roots(self, task_id: str, roots: list[str], at: float) -> TaskRow:
        self._conn.execute(
            "UPDATE task SET roots = ? WHERE task_id = ?", (json.dumps(roots), task_id)
        )
        self.record_task_event(task_id=task_id, kind="roots", detail=json.dumps(roots), at=at)
        return self.get_task(task_id)

    def set_task_launch_cwd(self, task_id: str, cwd: str | None, at: float) -> TaskRow:
        self._conn.execute("UPDATE task SET launch_cwd = ? WHERE task_id = ?", (cwd, task_id))
        self.record_task_event(task_id=task_id, kind="launchCwd", detail=cwd, at=at)
        return self.get_task(task_id)

    def set_task_archived(self, task_id: str, at: float | None) -> TaskRow:
        self._conn.execute("UPDATE task SET archived_at = ? WHERE task_id = ?", (at, task_id))
        self.record_task_event(
            task_id=task_id, kind="archived" if at else "unarchived", at=at or 0.0
        )
        self._tell("task.archived", {"taskId": task_id, "archived": at is not None})
        return self.get_task(task_id)

    def remove_task(self, task_id: str, at: float) -> list[str]:
        """**Deleting a task never deletes sessions.** They become unassigned, which is
        a view rather than another place to put them."""
        task = self.get_task(task_id)
        orphaned = [r.session_id for r in self.sessions_for_task(task_id)]
        for session_id in orphaned:
            state = self._retained_state(self.get(session_id))
            state["task"] = self._task_label(task)
            self.assign_session(session_id, None, by=None, at=at)
            self._save_retained(session_id, state)
        self._conn.execute("DELETE FROM task WHERE task_id = ?", (task_id,))
        self.record_task_event(
            task_id=None, kind="deleted", detail=f"{task.name} ({task_id})", at=at
        )
        self._tell("task.removed", {"taskId": task_id})
        return orphaned

    def sessions_for_task(self, task_id: str) -> list[SessionRow]:
        return [
            _row(r)
            for r in self._conn.execute(
                "SELECT * FROM session WHERE task_id = ? ORDER BY created_at", (task_id,)
            )
        ]

    def assign_session(
        self, session_id: str, task_id: str | None, *, by: str | None, at: float
    ) -> SessionRow:
        """Membership is an app-owned assignment and may change at any time — it is
        just an edit, and it is recorded.

        `task_id=None, by="human"` is *kept out by hand*: a placement, so no rule files
        the session again. `by=None` with no task is plain Unassigned.

        A spawned session follows its root's task, so the placement covers the session's
        whole lineage tree below it.
        """
        row = self.get(session_id)
        if (
            by == HUMAN
            and row.parent_id is not None
            and self._conn.execute(
                "SELECT 1 FROM session WHERE session_id = ?", (row.parent_id,)
            ).fetchone()
            is None
        ):
            state = self._retained_state(row)
            state["parentDetached"] = True
            state.setdefault("warnings", []).append(
                "The saved parent relationship was not reconnected after a later human placement."
            )
            self._conn.execute(
                "UPDATE session SET parent_id = NULL WHERE session_id = ?", (session_id,)
            )
            self._save_retained(session_id, state)
        for member in (session_id, *self.descendants(session_id)):
            self._conn.execute(
                "UPDATE session SET task_id = ?, task_assigned_by = ?, task_assigned_at = ?"
                " WHERE session_id = ?",
                (task_id, by, at if by else None, member),
            )
            self.record_task_event(
                task_id=task_id,
                session_id=member,
                kind="assigned" if task_id else "unassigned",
                detail=by or "released",
                at=at,
            )
            self._changed(member)
            state = self.retained_metadata(member)
            if state:
                state["task"] = (
                    self._task_label(self.get_task(task_id)) if task_id is not None else None
                )
                self._save_retained(member, state)
        return self.get(session_id)

    def descendants(self, session_id: str) -> list[str]:
        rows = self._conn.execute(
            "WITH RECURSIVE tree(id) AS ("
            " SELECT session_id FROM session WHERE parent_id = ?"
            " UNION SELECT s.session_id FROM session s JOIN tree ON s.parent_id = tree.id)"
            " SELECT id FROM tree",
            (session_id,),
        ).fetchall()
        return [r[0] for r in rows]

    def root_of(self, session_id: str) -> SessionRow:
        row = self.get(session_id)
        while row.parent_id is not None:
            try:
                row = self.get(row.parent_id)
            except UnknownSession:
                break
        return row

    def set_session_archived(self, session_id: str, at: float | None) -> SessionRow:
        """Hidden from the default view; it keeps updating and stays queryable. Never
        a retirement — the app does not assert that work is done."""
        cur = self._conn.execute(
            "UPDATE session SET archived_at = ? WHERE session_id = ?", (at, session_id)
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._tell("session.archived", {"sessionId": session_id, "archived": at is not None})
        return self.get(session_id)

    def set_unsent_prompt(self, session_id: str, unsent: dict | None) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET unsent_prompt = ? WHERE session_id = ?",
            (json.dumps(unsent) if unsent else None, session_id),
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def set_interrupted(self, session_id: str, interrupted: dict | None) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET interrupted = ? WHERE session_id = ?",
            (json.dumps(interrupted) if interrupted else None, session_id),
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def interrupted(self) -> list[SessionRow]:
        rows = self._conn.execute(
            "SELECT * FROM session WHERE interrupted IS NOT NULL ORDER BY created_at"
        ).fetchall()
        return [_row(r) for r in rows]

    def hold_prompt(self, session_id: str, text: str, origin: dict[str, str]) -> None:
        self._conn.execute(
            "INSERT INTO held_prompt (session_id, text, origin, held_at) VALUES (?, ?, ?, ?)",
            (session_id, text, json.dumps(origin), time.time()),
        )

    def held_prompts(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM held_prompt ORDER BY id").fetchall()
        return [
            {
                "id": r["id"],
                "sessionId": r["session_id"],
                "text": r["text"],
                "origin": json.loads(r["origin"]),
            }
            for r in rows
        ]

    def release_held_prompt(self, held_id: int) -> None:
        self._conn.execute("DELETE FROM held_prompt WHERE id = ?", (held_id,))

    # -- session names (#367) ----------------------------------------------

    def name_holder(self, name: str) -> str | None:
        """The session that holds `name`, as its current or a former name."""
        r = self._conn.execute(
            "SELECT session_id FROM session_name WHERE name = ?", (name.strip().lower(),)
        ).fetchone()
        return r["session_id"] if r else None

    def former_names(self, session_id: str) -> list[str]:
        """Oldest first."""
        return [
            r["name"]
            for r in self._conn.execute(
                "SELECT n.name FROM session_name n JOIN session s USING (session_id)"
                " WHERE n.session_id = ? AND n.name IS NOT s.name ORDER BY n.at, n.name",
                (session_id,),
            )
        ]

    def free_name(self, text: str, session_id: str | None = None) -> str:
        """`text` as a session name; refused when a session other than `session_id` holds
        it."""
        name = check_session_name(text)
        holder = self.name_holder(name)
        if holder is not None and holder != session_id:
            raise SessionNameTaken(name, holder)
        return name

    def untaken_name(self, name: str, session_id: str | None = None) -> str:
        """`name`, or `name-2`, `name-3`, … : the first that no session other than
        `session_id` holds, as a current or a former name, and that is not reserved."""
        return self._free_suffix(name, "-{}", first=2, bare=True, holder=session_id, by_words=True)

    def folded_name(self, text: str, session_id: str | None = None) -> str | None:
        """`fold_session_name(text)` made untaken for `session_id`; None when it folds to
        nothing."""
        folded = fold_session_name(text)
        return self.untaken_name(folded, session_id) if folded else None

    def name_session(
        self, session_id: str, name: str | None, *, at: float, source: str = "human"
    ) -> SessionRow:
        """Set the session's name, or clear it with None. The name before stays a former
        name of this session, held for it until `release_name`."""
        row = self.get(session_id)
        if row.name_fixed and name != row.name:
            raise SessionNameFixed(row)
        if name is not None:
            name = self.free_name(name, session_id)
        with self._transaction():
            if name is not None:
                self._conn.execute(
                    "INSERT INTO session_name (name, session_id, at) VALUES (?,?,?)"
                    " ON CONFLICT (name) DO UPDATE SET at = excluded.at",
                    (name, session_id, at),
                )
            self._conn.execute(
                "UPDATE session SET name = ?, name_source = ? WHERE session_id = ?",
                (name, source if name is not None else None, session_id),
            )
        self._changed(session_id)
        return self.get(session_id)

    def release_name(self, session_id: str, name: str) -> SessionRow:
        """Free a former name of the session; the current one is not released."""
        row = self.get(session_id)
        name = name.strip().lower()
        if name == row.name:
            raise SessionNameRefused(
                f"{name!r} is the current name of {session_id}: give it a new name or clear"
                " it first"
            )
        if name not in self.former_names(session_id):
            raise SessionNameRefused(f"{name!r} is not a former name of {session_id}")
        self._conn.execute("DELETE FROM session_name WHERE name = ?", (name,))
        return row

    def advised_name(self, text: str) -> str:
        """`text` as a session name, else with the lowest free `-2`, `-3`, …; the base is cut
        to fit the name's length."""
        return self._free_suffix(check_session_name(text), "-{}", first=2, bare=True)

    def fix_name(self, session_id: str) -> SessionRow:
        self._conn.execute("UPDATE session SET name_fixed = 1 WHERE session_id = ?", (session_id,))
        self._changed(session_id)
        return self.get(session_id)

    def set_started_by(self, session_id: str, *, extension: str, label: str) -> SessionRow:
        self._conn.execute(
            "UPDATE session SET started_by = ?, started_by_ext = ? WHERE session_id = ?",
            (label, extension, session_id),
        )
        self._changed(session_id)
        return self.get(session_id)

    def set_unindexed(self, session_id: str) -> SessionRow:
        self._conn.execute("UPDATE session SET unindexed = 1 WHERE session_id = ?", (session_id,))
        self._changed(session_id)
        return self.get(session_id)

    def set_standing(self, session_id: str, standing: str | None) -> SessionRow:
        self._conn.execute(
            "UPDATE session SET standing = ? WHERE session_id = ?", (standing, session_id)
        )
        self._changed(session_id)
        return self.get(session_id)

    def child_name(self, parent: SessionRow) -> str:
        """`<parent name>-child-<n>`, else `<parent id>-child-<n>`, with the lowest free
        `n`; the parent part is cut to fit the name's length."""
        return self._free_suffix(parent.name or parent.session_id.lower(), "-child-{}", first=1)

    def _free_suffix(
        self,
        base: str,
        suffix: str,
        *,
        first: int,
        bare: bool = False,
        holder: str | None = None,
        by_words: bool = False,
    ) -> str:
        """`base` + `suffix` with the lowest free number from `first` (`base` alone first,
        when `bare`). Free: not reserved, and held by no session other than `holder`. `base`
        is cut to fit `NAME_MAX`, at a `-` boundary when `by_words`."""
        words = base.split("-")
        numbered = (suffix.format(n) for n in itertools.count(first))
        for end in itertools.chain([""] if bare else [], numbered):
            limit = NAME_MAX - len(end)
            name = (_join_to(words, limit) if by_words else base[:limit]) + end
            if name not in RESERVED_NAMES and self.name_holder(name) in (None, holder):
                return name
        raise AssertionError("unreachable")

    def describe_session(self, session_id: str, description: str | None) -> SessionRow:
        cur = self._conn.execute(
            "UPDATE session SET description = ? WHERE session_id = ?", (description, session_id)
        )
        if cur.rowcount == 0:
            raise UnknownSession(session_id)
        self._changed(session_id)
        return self.get(session_id)

    def record_task_event(
        self,
        *,
        kind: str,
        at: float,
        task_id: str | None = None,
        session_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO task_event (task_id, session_id, kind, detail, at) VALUES (?,?,?,?,?)",
            (task_id, session_id, kind, detail, at),
        )

    def task_events(self, task_id: str) -> list[TaskEventRow]:
        return [
            TaskEventRow(**dict(r))
            for r in self._conn.execute(
                "SELECT * FROM task_event WHERE task_id = ? ORDER BY event_id", (task_id,)
            )
        ]

    # -- tombstones ---------------------------------------------------------

    def entomb(self, row: SessionRow, at: float) -> bool:
        """Write a binding-only suppression record (legacy/import data).

        Use Forget to retain a session's complete metadata and remove its fleet row.
        """
        if row.agent_session_id is None:
            return False
        self._conn.execute(
            "INSERT OR REPLACE INTO tombstone (agent_type, agent_session_id, session_id,"
            " cwd, forgotten_at) VALUES (?,?,?,?,?)",
            (row.agent_type, row.agent_session_id, row.session_id, row.cwd, at),
        )
        return True

    def is_entombed(self, agent_type: str, agent_session_id: str) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM tombstone WHERE agent_type = ? AND agent_session_id = ?",
                (agent_type, agent_session_id),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _bounded_label(label: dict | None) -> dict:
        label = label or {}
        saved = {
            key: value[:1024]
            for key in ("subject", "agentTitle", "firstMessage", "nameSource")
            if isinstance(value := label.get(key), str)
        }
        at = label.get("subjectAt")
        if isinstance(at, (int, float)):
            saved["subjectAt"] = at
        return saved

    # -- model catalogs ------------------------------------------------------

    def model_catalog(self, agent: str) -> dict[str, Any]:
        """`{catalog, refreshedAt, lastError, lastAttemptAt}`; each is None before the first
        refresh."""
        row = self._conn.execute(_CATALOG_SELECT + " WHERE agent = ?", (agent,)).fetchone()
        return _stored_catalog(tuple(row) if row else (None, None, None, None))

    def save_model_catalog(self, agent: str, catalog: dict[str, Any], at: float) -> None:
        """A good refresh: it clears the last error."""
        self._conn.execute(
            "INSERT INTO model_catalog (agent, catalog, refreshed_at, last_error,"
            " last_attempt_at) VALUES (?,?,?,NULL,?) ON CONFLICT(agent) DO UPDATE SET"
            " catalog = excluded.catalog, refreshed_at = excluded.refreshed_at,"
            " last_error = NULL, last_attempt_at = excluded.last_attempt_at",
            (agent, json.dumps(catalog), at, at),
        )

    def model_catalog_failed(self, agent: str, error: str, at: float) -> None:
        """A failed refresh keeps the last good catalog."""
        self._conn.execute(
            "INSERT INTO model_catalog (agent, last_error, last_attempt_at) VALUES (?,?,?)"
            " ON CONFLICT(agent) DO UPDATE SET last_error = excluded.last_error,"
            " last_attempt_at = excluded.last_attempt_at",
            (agent, error, at),
        )

    def retained_metadata(self, session_id: str) -> dict:
        """Saved display/restore information, including after a successful Restore."""
        row = self._conn.execute(
            "SELECT state FROM retained_session WHERE session_id = ?", (session_id,)
        ).fetchone()
        return json.loads(row["state"]) if row else {}

    def _save_retained(self, session_id: str, state: dict) -> None:
        self._conn.execute(
            "INSERT INTO retained_session (session_id, state) VALUES (?,?)"
            " ON CONFLICT (session_id) DO UPDATE SET state = excluded.state",
            (session_id, json.dumps(state)),
        )

    @staticmethod
    def _task_label(task: TaskRow) -> dict:
        return {"taskId": task.task_id, "name": task.name, "description": task.description}

    def _relative_label(self, row: SessionRow) -> dict:
        return {
            **self.retained_metadata(row.session_id).get("label", {}),
            "sessionId": row.session_id,
            "name": row.name,
            "description": row.description,
            "agent": row.agent_type,
            "cwd": row.cwd,
        }

    def _retained_state(self, row: SessionRow) -> dict:
        state = self.retained_metadata(row.session_id)
        if row.parent_id is not None:
            try:
                state["parent"] = self._relative_label(self.get(row.parent_id))
            except UnknownSession:
                parent = self.retained_metadata(row.parent_id)
                saved = parent.get("session", {})
                state["parent"] = state.get("parent") or {
                    **parent.get("label", {}),
                    "sessionId": row.parent_id,
                    "name": saved.get("name"),
                    "description": saved.get("description"),
                    "agent": saved.get("agent_type"),
                    "cwd": saved.get("cwd"),
                }
        if row.task_id is not None:
            state["task"] = self._task_label(self.get_task(row.task_id))
        return state

    def missing_references(self, session_id: str) -> dict:
        """Unavailable relatives, without recreating them or changing placement."""
        row = self.get(session_id)
        state = self.retained_metadata(session_id)
        parent_kept = row.parent_id is not None and bool(
            self._conn.execute(
                "SELECT 1 FROM session WHERE session_id = ?", (row.parent_id,)
            ).fetchone()
        )
        task = state.get("task")
        task_kept = task is not None and bool(
            self._conn.execute("SELECT 1 FROM task WHERE task_id = ?", (task["taskId"],)).fetchone()
        )
        return _missing(row, state, parent_kept=parent_kept, task_kept=task_kept)

    def missing_references_of(self, rows: list[SessionRow]) -> dict[str, dict]:
        """`missing_references` of each row, in three reads for all of them (#681)."""
        states = {
            r["session_id"]: json.loads(r["state"])
            for r in self._conn.execute("SELECT session_id, state FROM retained_session")
        }
        sessions = {r[0] for r in self._conn.execute("SELECT session_id FROM session")}
        tasks = {r[0] for r in self._conn.execute("SELECT task_id FROM task")}
        out = {}
        for row in rows:
            state = states.get(row.session_id, {})
            task = state.get("task")
            out[row.session_id] = _missing(
                row,
                state,
                parent_kept=row.parent_id in sessions,
                task_kept=task is not None and task["taskId"] in tasks,
            )
        return out

    def _tombstone(self, row: sqlite3.Row) -> TombstoneRow:
        state = self.retained_metadata(row["session_id"]) or self._legacy_state(row)
        return TombstoneRow(**dict(row), label=state.get("label", {}), metadata=state)

    def _legacy_state(self, stone: sqlite3.Row) -> dict:
        saved = {
            "session_id": stone["session_id"],
            "agent_type": stone["agent_type"],
            "agent_session_id": stone["agent_session_id"],
            "cwd": stone["cwd"] or "",
            "origin": "foreign",
            "created_at": stone["forgotten_at"],
            "liveness": "unknown",
        }
        missing = [
            "origin",
            "created_at",
            "names",
            "nameSource",
            "description",
            "subject",
            "subjectAt",
            "parent",
            "task",
            "last_activity_at",
            "agentTitle",
            "mode",
            "config",
            "resumeSettings",
        ]
        state = {
            "session": saved,
            "names": [],
            "label": {},
            "missingFields": missing,
            "warnings": [
                "Legacy tombstone: original metadata was not retained; creation time and "
                "origin are unavailable. Available saved label data is recovered."
            ],
            "nameConflicts": [],
            "releasedNames": [],
        }
        label = self._conn.execute(
            "SELECT * FROM artifact_session WHERE session = ?", (stone["session_id"],)
        ).fetchone()
        if label is not None:
            saved["description"] = label["name"]
            missing.remove("description")
            if label["task_id"] is not None:
                saved["task_id"] = label["task_id"]
                state["task"] = {
                    "taskId": label["task_id"],
                    "name": label["task"],
                    "description": None,
                }
                missing.remove("task")
        return state

    def tombstones(self) -> list[TombstoneRow]:
        return [
            self._tombstone(r)
            for r in self._conn.execute(
                "SELECT * FROM tombstone ORDER BY forgotten_at, session_id"
            ).fetchall()
        ]

    def forgotten(self, handle: str) -> TombstoneRow:
        """Resolve a forgotten address without changing the suppression record."""
        rows = self._conn.execute(
            "SELECT * FROM tombstone WHERE substr(session_id, 1, ?) = ?"
            " OR substr(agent_session_id, 1, ?) = ? ORDER BY forgotten_at, session_id",
            (len(handle), handle, len(handle), handle),
        ).fetchall()
        for column in ("session_id", "agent_session_id"):
            exact = [r for r in rows if r[column] == handle]
            if len(exact) > 1:
                raise AmbiguousSessionPrefix(handle, _matches(exact))
            if exact:
                return self._tombstone(exact[0])
        holder = self.name_holder(handle)
        if holder is not None:
            named = self._conn.execute(
                "SELECT * FROM tombstone WHERE session_id = ?", (holder,)
            ).fetchone()
            if named is not None:
                return self._tombstone(named)
            raise UnknownSession(handle)
        if len(rows) > 1:
            raise AmbiguousSessionPrefix(handle, _matches(rows))
        if not rows:
            raise UnknownSession(handle)
        return self._tombstone(rows[0])

    def release_forgotten_name(self, handle: str, name: str) -> TombstoneRow:
        """Explicit human release of a forgotten session's current or former name."""
        with self._transaction():
            stone = self.forgotten(handle)
            name = name.strip().lower()
            state = stone.metadata
            names = state.get("names", [])
            if not any(n["name"] == name for n in names):
                raise SessionNameRefused(f"{name!r} is not a retained name of {stone.session_id}")
            state["names"] = [n for n in names if n["name"] != name]
            state.setdefault("releasedNames", []).append(name)
            if state.get("session", {}).get("name") == name:
                state["session"]["name"] = None
                state["session"]["name_fixed"] = False
                state["session"]["name_source"] = None
            self._conn.execute(
                "DELETE FROM session_name WHERE name = ? AND session_id = ?",
                (name, stone.session_id),
            )
            self._save_retained(stone.session_id, state)
        return self.forgotten(stone.session_id)

    def restore(self, handle: str) -> SessionRow:
        """Atomically return the original identity; no disk reads or process starts.

        Repeating Restore through any still-held address returns the current row, never
        reapplies old placement or metadata over subsequent human edits.
        """
        with self._transaction():
            try:
                stone = self.forgotten(handle)
            except UnknownSession:
                return self.resolve(handle)
            existing = self._conn.execute(
                "SELECT * FROM session WHERE session_id = ?", (stone.session_id,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    "DELETE FROM tombstone WHERE session_id = ?", (stone.session_id,)
                )
                return _row(existing)
            if stone.agent_session_id is not None:
                holder = self.find_binding(stone.agent_type, stone.agent_session_id)
                if holder is not None:
                    raise ValueError(
                        f"cannot restore {stone.session_id}: native binding "
                        f"{stone.agent_type}/{stone.agent_session_id} already belongs to "
                        f"{holder.session_id}"
                    )
            state = stone.metadata
            saved = dict(state["session"])
            # A retained row is not a running process, and Restore opens an active record.
            saved.update(liveness="unknown", archived_at=None)
            conflicts = []
            for name in state.get("names", []):
                holder = self.name_holder(name["name"])
                if holder not in (None, stone.session_id):
                    conflicts.append({"name": name["name"], "holder": holder})
                    if saved.get("name") == name["name"]:
                        saved.update(name=None, name_fixed=False, name_source=None)
                else:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO session_name (name, session_id, at) VALUES (?,?,?)",
                        (name["name"], stone.session_id, name["at"]),
                    )
            state["nameConflicts"] = conflicts
            if conflicts:
                state.setdefault("warnings", []).append(
                    "Some saved names belong to another session; their current holders were kept."
                )
            task_id = saved.get("task_id")
            if (
                task_id is not None
                and self._conn.execute(
                    "SELECT 1 FROM task WHERE task_id = ?", (task_id,)
                ).fetchone()
                is None
            ):
                saved["task_id"] = None
                state.setdefault("warnings", []).append("The saved task no longer exists.")
            # A root moved while this child was absent. Its newer placement wins, but
            # an independently newer human placement on the child must never be lost.
            parent_id = saved.get("parent_id")
            if parent_id is not None:
                parent = self._conn.execute(
                    "SELECT * FROM session WHERE session_id = ?", (parent_id,)
                ).fetchone()
                if parent is not None and (parent["task_assigned_at"] or 0) > (
                    saved.get("task_assigned_at") or 0
                ):
                    for key in ("task_id", "task_assigned_by", "task_assigned_at"):
                        saved[key] = parent[key]
                    state["task"] = (
                        self._task_label(self.get_task(parent["task_id"]))
                        if parent["task_id"] is not None
                        else None
                    )
            for key in ("config", "cursor", "interrupted", "reported"):
                if key in saved:
                    saved[key] = json.dumps(saved[key]) if saved[key] is not None else None
            columns = ", ".join(saved)
            values = ", ".join("?" for _ in saved)
            self._conn.execute(
                f"INSERT INTO session ({columns}) VALUES ({values})", tuple(saved.values())
            )
            self._save_retained(stone.session_id, state)
            self._conn.execute("DELETE FROM tombstone WHERE session_id = ?", (stone.session_id,))
        row = self.get(stone.session_id)
        self._tell(
            "session.found",
            {"sessionId": row.session_id, "agent": row.agent_type, "origin": row.origin},
        )
        return row

    def waiting_in_pane(self, agent_type: str | None = None) -> list[SessionRow]:
        """Pane sessions whose agent has not named its id yet, oldest first. One whose pane
        did not start is exited, and never takes a later agent's id."""
        rows = self._conn.execute(
            "SELECT * FROM session WHERE runs_in = 'pane' AND agent_session_id IS NULL"
            " AND exited_at IS NULL AND (? IS NULL OR agent_type = ?) ORDER BY created_at",
            (agent_type, agent_type),
        ).fetchall()
        return [_row(r) for r in rows]

    def list(self) -> list[SessionRow]:
        rows = self._conn.execute("SELECT * FROM session ORDER BY created_at").fetchall()
        return [_row(r) for r in rows]

    def list_brief(self, active_since: float | None, ids: Iterable[str]) -> list[SessionBrief]:
        """The narrow session columns; with `active_since`, only alive, recent or named rows."""
        cursor = self._conn.cursor()
        cursor.row_factory = lambda _cursor, values: SessionBrief(*values)
        select = f"SELECT {', '.join(SessionBrief._fields)} FROM session"
        if active_since is None:
            return cursor.execute(f"{select} ORDER BY created_at").fetchall()
        named = list(dict.fromkeys(ids))
        marks = ",".join("?" * len(named))
        return cursor.execute(
            f"{select} WHERE last_activity_at >= ? OR liveness = 'alive'"
            + (f" OR session_id IN ({marks})" if named else "")
            + " ORDER BY created_at",
            [active_since, *named],
        ).fetchall()

    # -- artifacts ----------------------------------------------------------

    def put_artifacts(
        self,
        extractor: str,
        session_id: str,
        found: list[dict[str, Any]],
        at: float,
        *,
        look_back: bool = False,
    ) -> int:
        """Write what one extractor found in one session; return how many are new. A value
        found again moves its times and `count`; its `context` stays that of its first find,
        and so does its status, unless the row is `hidden` and the new find is `found`: then
        the row is `found` with the new `how`, and counts as new. A row's own
        `at` (its message's time) wins over `at`. A look-back reads what was counted
        before: it does not count again. A new row is `found`, or `hidden` when the extractor
        says so; a hidden row is not counted as new."""
        rows = []
        for f in found:
            if f.get("extractor", extractor) != extractor:
                raise ValueError(f"{extractor} cannot write artifacts of {f['extractor']}")
            if f.get("kind") not in ARTIFACT_KINDS:
                raise ValueError(
                    f"an artifact's kind is one of {ARTIFACT_KINDS}, not {f.get('kind')!r}"
                )
            if not f.get("value"):
                raise ValueError("an artifact needs a value")
            if f.get("status", "found") not in FIND_STATUSES:
                raise ValueError(f"a find's status is one of {FIND_STATUSES}, not {f['status']!r}")
            rows.append(
                {
                    "status": f.get("status", "found"),
                    "session": session_id,
                    "extractor": extractor,
                    "value": f["value"],
                    "body": f.get("body"),
                    "kind": f["kind"],
                    "media_type": f.get("mediaType"),
                    "how": f.get("how"),
                    "title": f.get("title"),
                    "context": f.get("context"),
                    "at": f["at"] if f.get("at") is not None else at,
                    "ref": json.dumps(f["ref"]) if f.get("ref") is not None else None,
                }
            )
        new = 0
        with self._transaction():
            for r in rows:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO artifact (session, extractor, value, body, kind,"
                    " media_type, how, title, context, status, first_at, last_at, ref) VALUES"
                    " (:session, :extractor, :value, :body, :kind, :media_type, :how, :title,"
                    " :context, :status, :at, :at, :ref)",
                    r,
                )
                if cur.rowcount:
                    new += r["status"] != "hidden"
                    continue
                shown = (
                    r["status"] == "found"
                    and self._conn.execute(
                        "UPDATE artifact SET status = 'found', how = :how WHERE session = :session"
                        " AND extractor = :extractor AND value = :value AND status = 'hidden'",
                        r,
                    ).rowcount
                )
                new += bool(shown) and not look_back
                self._conn.execute(
                    "UPDATE artifact SET first_at = MIN(first_at, :at),"
                    " last_at = MAX(last_at, :at), count = count + :more"
                    " WHERE session = :session AND extractor = :extractor AND value = :value",
                    {**r, "more": 0 if look_back else 1},
                )
        return new

    def list_artifacts(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        kind: str | None = None,
        media_type: str | None = None,
        text: str | None = None,
        status: str | list[str] | tuple[str, ...] | None = SHOWN_STATUSES,
        forgotten: bool = True,
    ) -> list[ArtifactRow]:
        """Newest first. `status=None` is every status; `forgotten=False` leaves out the
        artifacts of forgotten sessions."""
        where: list[str] = []
        args: list[Any] = []
        if session_id is not None:
            where.append("session = ?")
            args.append(session_id)
        if task_id is not None:
            where.append(
                "(session IN (SELECT session_id FROM session WHERE task_id = ?)"
                " OR session IN (SELECT session FROM artifact_session WHERE task_id = ?))"
            )
            args += [task_id, task_id]
        if not forgotten:
            where.append("session IN (SELECT session_id FROM session)")
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if media_type:
            where.append("media_type = ?")
            args.append(media_type)
        if text:
            where.append(
                "(instr(lower(value), ?) OR instr(lower(coalesce(title, '')), ?)"
                " OR instr(lower(coalesce(body, '')), ?)"
                " OR instr(lower(coalesce(context, '')), ?)"
                " OR instr(lower(coalesce(description, '')), ?))"
            )
            args += [text.lower()] * 5
        if status is not None:
            statuses = [status] if isinstance(status, str) else list(status)
            where.append(f"status IN ({','.join('?' * len(statuses))})")
            args += statuses
        sql = "SELECT * FROM artifact" + (" WHERE " + " AND ".join(where) if where else "")
        rows = self._conn.execute(sql + " ORDER BY last_at DESC, id DESC", args).fetchall()
        return [_artifact_row(r) for r in rows]

    def get_artifact(self, artifact_id: int) -> ArtifactRow:
        row = self._conn.execute("SELECT * FROM artifact WHERE id = ?", (artifact_id,)).fetchone()
        if row is None:
            raise UnknownArtifact(str(artifact_id))
        return _artifact_row(row)

    def set_artifact_status(self, artifact_id: int, status: str) -> ArtifactRow:
        """Only the human sets a status, and any status may become any other."""
        if status not in ARTIFACT_STATUSES:
            raise ValueError(f"an artifact's status is one of {ARTIFACT_STATUSES}, not {status!r}")
        self.get_artifact(artifact_id)
        self._conn.execute("UPDATE artifact SET status = ? WHERE id = ?", (status, artifact_id))
        return self.get_artifact(artifact_id)

    def set_artifact_description(self, artifact_id: int, text: str | None) -> ArtifactRow:
        """The only write of the `description` column; it replaces the one before."""
        self.get_artifact(artifact_id)
        self._conn.execute("UPDATE artifact SET description = ? WHERE id = ?", (text, artifact_id))
        return self.get_artifact(artifact_id)

    def set_artifacts_status(self, ids: list[int], status: str) -> dict[str, list[int]]:
        """All or none: an unknown id changes nothing. The changed ids by session."""
        if status not in ARTIFACT_STATUSES:
            raise ValueError(f"an artifact's status is one of {ARTIFACT_STATUSES}, not {status!r}")
        by_session = self._artifacts_by_session(ids)
        with self._transaction():
            self._conn.executemany(
                "UPDATE artifact SET status = ? WHERE id = ?",
                [(status, i) for i in dict.fromkeys(ids)],
            )
        return by_session

    def keep_found(self, session_id: str) -> list[int]:
        """Keep all: every `found` artifact of one session becomes `kept`."""
        ids = [
            r["id"]
            for r in self._conn.execute(
                "SELECT id FROM artifact WHERE session = ? AND status = 'found' ORDER BY id",
                (session_id,),
            )
        ]
        self._conn.execute(
            "UPDATE artifact SET status = 'kept' WHERE session = ? AND status = 'found'",
            (session_id,),
        )
        return ids

    def delete_artifact(self, artifact_id: int) -> int:
        row = self.get_artifact(artifact_id)
        self._conn.execute("DELETE FROM artifact WHERE id = ?", (artifact_id,))
        self._drop_unused_label(row.session_id)
        return 1

    def delete_artifacts(self, ids: list[int]) -> dict[str, list[int]]:
        """All or none: an unknown id deletes nothing. The deleted ids by session."""
        by_session = self._artifacts_by_session(ids)
        with self._transaction():
            self._conn.executemany(
                "DELETE FROM artifact WHERE id = ?", [(i,) for i in dict.fromkeys(ids)]
            )
            for session_id in by_session:
                self._drop_unused_label(session_id)
        return by_session

    def _artifacts_by_session(self, ids: list[int]) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {}
        for i in dict.fromkeys(ids):
            out.setdefault(self.get_artifact(i).session_id, []).append(i)
        return out

    def delete_session_artifacts(self, session_id: str) -> int:
        """All artifacts of a forgotten session. A session hage still holds keeps them: its
        artifacts go with its forget."""
        if self._conn.execute(
            "SELECT 1 FROM session WHERE session_id = ?", (session_id,)
        ).fetchone():
            raise ValueError(
                f"session {session_id} is not forgotten; forget it first, or"
                " delete its artifacts one by one"
            )
        count = self._conn.execute("DELETE FROM artifact WHERE session = ?", (session_id,)).rowcount
        self._drop_unused_label(session_id)
        return count

    def artifact_label(self, session_id: str) -> dict[str, Any] | None:
        """Who an artifact belongs to: the session's own label while hage holds it, the copy
        made at its forget after."""
        r = (
            self._conn.execute(
                "SELECT s.description AS name, s.agent_type AS agent, s.cwd, s.task_id,"
                " t.name AS task, NULL AS forgotten_at FROM session s"
                " LEFT JOIN task t ON t.task_id = s.task_id WHERE s.session_id = ?",
                (session_id,),
            ).fetchone()
            or self._conn.execute(
                "SELECT * FROM artifact_session WHERE session = ?", (session_id,)
            ).fetchone()
        )
        if r is None:
            return None
        return {
            "name": r["name"],
            "agent": r["agent"],
            "cwd": r["cwd"],
            "taskId": r["task_id"],
            "task": r["task"],
            "forgottenAt": r["forgotten_at"],
        }

    def forgotten_artifact_sessions(self, handle: str) -> list[str]:
        """Forgotten sessions with kept artifacts, by id or id prefix."""
        return [
            r["session"]
            for r in self._conn.execute(
                "SELECT session FROM artifact_session WHERE session = ? OR session LIKE ?"
                " ORDER BY session",
                (handle, handle + "%"),
            )
        ]

    def _keep_artifact_label(self, row: SessionRow, at: float) -> None:
        if not self._conn.execute(
            "SELECT 1 FROM artifact WHERE session = ? AND status = 'kept'", (row.session_id,)
        ).fetchone():
            return
        label = self.artifact_label(row.session_id)
        self._conn.execute(
            "INSERT OR REPLACE INTO artifact_session (session, name, agent, cwd, task_id, task,"
            " forgotten_at) VALUES (?,?,?,?,?,?,?)",
            (
                row.session_id,
                label["name"],
                label["agent"],
                label["cwd"],
                label["taskId"],
                label["task"],
                at,
            ),
        )

    def _drop_unused_label(self, session_id: str) -> None:
        self._conn.execute(
            "DELETE FROM artifact_session WHERE session = ? AND NOT EXISTS"
            " (SELECT 1 FROM artifact WHERE session = ?)",
            (session_id, session_id),
        )

    # -- gaps: batches an extractor failed on and skipped ----------------------

    def add_gap(
        self,
        extractor: str,
        session_id: str,
        *,
        turn_from: int | None,
        turn_to: int | None,
        error: str,
        at: float,
    ) -> GapRow:
        cur = self._conn.execute(
            "INSERT INTO artifact_gap (extractor, session, turn_from, turn_to, error, at)"
            " VALUES (?,?,?,?,?,?)",
            (extractor, session_id, turn_from, turn_to, error, at),
        )
        return self._gaps("id = ?", [cur.lastrowid])[0]

    def gaps(self, *, session_id: str | None = None, extractor: str | None = None) -> list[GapRow]:
        where = ["(? IS NULL OR session = ?)", "(? IS NULL OR extractor = ?)"]
        return self._gaps(" AND ".join(where), [session_id, session_id, extractor, extractor])

    def clear_gaps(self, extractor: str, session_id: str) -> None:
        """A look-back read the session again: its gaps are tried again."""
        self._conn.execute(
            "DELETE FROM artifact_gap WHERE extractor = ? AND session = ?", (extractor, session_id)
        )

    # -- the message feed ---------------------------------------------------------

    def feed_extractors(self) -> dict[str, float]:
        """Each extractor the feed knows, with when it was switched on."""
        return {
            r["extractor"]: r["on_at"]
            for r in self._conn.execute("SELECT * FROM message_extractor")
        }

    def switch_extractor(self, extractor: str, on_at: float | None) -> None:
        """None: switched off; its cursors go, and a later switch-on starts at that time."""
        with self._transaction():
            if on_at is None:
                self._conn.execute(
                    "DELETE FROM message_extractor WHERE extractor = ?", (extractor,)
                )
                self._conn.execute("DELETE FROM message_cursor WHERE extractor = ?", (extractor,))
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO message_extractor VALUES (?, ?)", (extractor, on_at)
                )

    def feed_cursor(self, extractor: str, session_id: str) -> dict[str, Any] | None:
        """None: the feed has not seen this pair yet; {}: read from the start."""
        r = self._conn.execute(
            "SELECT cursor FROM message_cursor WHERE extractor = ? AND session = ?",
            (extractor, session_id),
        ).fetchone()
        return json.loads(r["cursor"]) if r else None

    def set_feed_cursor(self, extractor: str, session_id: str, cursor: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO message_cursor VALUES (?, ?, ?)",
            (extractor, session_id, json.dumps(cursor)),
        )

    def _gaps(self, where: str, args: list[Any]) -> list[GapRow]:
        return [
            GapRow(
                id=r["id"],
                extractor=r["extractor"],
                session_id=r["session"],
                turn_from=r["turn_from"],
                turn_to=r["turn_to"],
                error=r["error"],
                at=r["at"],
            )
            for r in self._conn.execute(
                f"SELECT * FROM artifact_gap WHERE {where} ORDER BY at, id", args
            )
        ]


def _matches(rows: list[sqlite3.Row]) -> list[str]:
    return [f"{r['session_id']} ({r['agent_session_id'] or '-'})" for r in rows]


def _ask_row(r: sqlite3.Row) -> AskRow:
    return AskRow(
        ask_id=r["ask_id"],
        session_id=r["session_id"],
        tool_call_id=r["tool_call_id"],
        tool_call=json.loads(r["tool_call"]),
        options=json.loads(r["options"]),
        state=r["state"],
        chosen_option_id=r["chosen_option_id"],
        chosen_kind=r["chosen_kind"],
        answered_by=r["answered_by"],
        answered_at=r["answered_at"],
        note=r["note"],
        outcome=json.loads(r["outcome"]) if r["outcome"] else None,
        created_at=r["created_at"],
        answers=json.loads(r["answers"]) if r["answers"] else None,
        ended_by=r["ended_by"],
        result=r["result"],
        feedback=r["feedback"],
        handed_back_at=r["handed_back_at"],
        deadline_at=r["deadline_at"],
    )


def _artifact_row(r: sqlite3.Row) -> ArtifactRow:
    return ArtifactRow(
        id=r["id"],
        session_id=r["session"],
        extractor=r["extractor"],
        value=r["value"],
        body=r["body"],
        kind=r["kind"],
        media_type=r["media_type"],
        how=r["how"],
        title=r["title"],
        status=r["status"],
        first_at=r["first_at"],
        last_at=r["last_at"],
        count=r["count"],
        ref=json.loads(r["ref"]) if r["ref"] else None,
        context=r["context"],
        description=r["description"],
    )


def _task_row(r: sqlite3.Row) -> TaskRow:
    return TaskRow(
        task_id=r["task_id"],
        name=r["name"],
        description=r["description"],
        roots=json.loads(r["roots"] or "[]"),
        launch_cwd=r["launch_cwd"],
        created_at=r["created_at"],
        archived_at=r["archived_at"],
    )


def _missing(row: SessionRow, state: dict, *, parent_kept: bool, task_kept: bool) -> dict:
    parent = state.get("parent")
    if not state.get("parentDetached"):
        if row.parent_id is None or parent_kept:
            parent = None
        elif parent is None:
            parent = {"sessionId": row.parent_id}
    return {"parent": parent, "task": None if task_kept else state.get("task")}


def _row(r: sqlite3.Row) -> SessionRow:
    return SessionRow(
        session_id=r["session_id"],
        agent_type=r["agent_type"],
        origin=r["origin"],
        cwd=r["cwd"],
        mode=r["mode"],
        agent_session_id=r["agent_session_id"],
        liveness=r["liveness"],
        created_at=r["created_at"],
        config=json.loads(r["config"] or "{}"),
        exited_at=r["exited_at"],
        liveness_reason=r["liveness_reason"],
        transcript_path=r["transcript_path"],
        cursor=json.loads(r["cursor"]) if r["cursor"] else None,
        last_activity_at=r["last_activity_at"],
        discovered_at=r["discovered_at"],
        task_id=r["task_id"],
        task_assigned_by=r["task_assigned_by"],
        task_assigned_at=r["task_assigned_at"],
        archived_at=r["archived_at"],
        description=r["description"],
        parent_id=r["parent_id"],
        forked=bool(r["forked"]),
        seeded=bool(r["seeded"]),
        seed=r["seed"],
        runs_in=r["runs_in"],
        unsent_prompt=json.loads(r["unsent_prompt"]) if r["unsent_prompt"] else None,
        interrupted=json.loads(r["interrupted"]) if r["interrupted"] else None,
        name=r["name"],
        name_fixed=bool(r["name_fixed"]),
        standing=r["standing"],
        name_source=r["name_source"],
        reported=json.loads(r["reported"]) if r["reported"] else None,
        config_at=r["config_at"],
        started_by=r["started_by"],
        started_by_ext=r["started_by_ext"],
        unindexed=bool(r["unindexed"]),
    )
