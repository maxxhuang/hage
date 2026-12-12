"""The schedule and run model (#169, #649, #651): what a schedule is, checked at save."""

from __future__ import annotations

from itertools import islice, pairwise
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from hage.agent_api import (
    DAY,
    MINUTE,
    cron_fire_times,
    parse_cron,
    zone_name,
)

MAX_TIMEOUT = DAY
RESERVED_ENV = ("HAGE_SCHEDULE_ID", "HAGE_RUN_ID")


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Zoned(_Shape):
    zone: str

    @field_validator("zone")
    @classmethod
    def _known(cls, v: str) -> str:
        return zone_name(v)


class Once(_Zoned):
    kind: Literal["once"]
    at: float


class Interval(_Zoned):
    kind: Literal["interval"]
    every: int = Field(ge=MINUTE)
    ends: float | None = None
    maxRuns: int | None = Field(default=None, ge=1)


class Cron(_Zoned):
    kind: Literal["cron"]
    cron: str
    ends: float | None = None
    maxRuns: int | None = Field(default=None, ge=1)

    @field_validator("cron")
    @classmethod
    def _parses(cls, v: str) -> str:
        parse_cron(v)
        return v.strip()


When = Annotated[Once | Interval | Cron, Field(discriminator="kind")]


# Where a prompt goes: a session the human picked, a new schedule session for each run, or one
# kept session that the first run starts (ADR 0015).
Target = Literal["existing", "new", "kept"]
# What becomes of a schedule session when its run succeeds, or when the schedule is deleted or
# done. A failed run always stops its session and keeps it (`keep`).
End = Literal["forget", "archive", "leave"]


# What a spawn (ADR 0015's old action, and the `--spawn` alias) keeps as a new session's words.
SPAWN_KEPT = ("agent", "cwd", "model", "effort", "mode", "sessionName", "forkOf")


def as_prompt(action: dict[str, Any]) -> dict[str, Any]:
    """A spawn as a prompt to a new session, forgotten after its run. Any other action is kept."""
    if action["kind"] != "spawn":
        return action
    kept = {k: action.get(k) for k in SPAWN_KEPT}
    return {"kind": "prompt", "target": "new", "text": action["prompt"], "end": "forget", **kept}


def target_of(action: dict[str, Any]) -> str:
    """Where a prompt goes: existing, new or kept. A message or a command has no target."""
    return action.get("target", "existing") if action["kind"] == "prompt" else ""


class Prompt(_Shape):
    kind: Literal["prompt"]
    text: str = Field(min_length=1)
    target: Target = "existing"
    # The session of an existing target; a kept target's, once its first run has started it.
    sessionId: str | None = None
    # A schedule session (target new or kept): its agent and folder, and what the schedule sets.
    agent: str | None = None
    cwd: str | None = None
    model: str | None = None
    effort: str | None = None
    mode: str | None = None
    sessionName: str | None = None
    # A fork reads this session's conversation; None is a blank session.
    forkOf: str | None = None
    end: End = "forget"

    @model_validator(mode="after")
    def _target(self) -> Prompt:
        if self.target == "existing":
            if not self.sessionId:
                raise ValueError("an existing session is named by its session id")
        elif not (self.agent and self.cwd):
            raise ValueError("a schedule session needs an agent and a folder")
        elif self.target == "new" and self.sessionId:
            raise ValueError("a new session for each run has no session id of its own")
        return self


class Message(_Shape):
    kind: Literal["message"]
    to: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Command(_Shape):
    kind: Literal["command"]
    command: str = Field(min_length=1)
    cwd: str = Field(min_length=1)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("env")
    @classmethod
    def _not_reserved(cls, v: dict[str, str]) -> dict[str, str]:
        taken = sorted(k for k in v if k in RESERVED_ENV)
        if taken:
            raise ValueError(f"{', '.join(taken)}: hage sets it for each run")
        return v


Action = Annotated[Prompt | Message | Command, Field(discriminator="kind")]


class Owner(_Shape):
    kind: Literal["global", "task", "session"]
    id: str | None = None

    @model_validator(mode="after")
    def _id(self) -> Owner:
        if (self.kind == "global") != (self.id is None):
            raise ValueError("a task or session owner has an id; the global owner has none")
        return self


class MadeBy(_Shape):
    kind: Literal["human", "session"]
    id: str | None = None


class Missed(_Shape):
    policy: Literal["catchUp", "skip"] = "catchUp"
    # Seconds; None is the default window (`default_grace`).
    grace: int | None = Field(default=None, ge=MINUTE)


class PausedBy(_Shape):
    kind: Literal["human", "session", "hage"]
    id: str | None = None

    @model_validator(mode="after")
    def _id(self) -> PausedBy:
        if (self.kind == "session") != (self.id is not None):
            raise ValueError("a session pause has an id; a human or hage pause has none")
        return self


class Pause(_Shape):
    by: PausedBy
    reason: str
    at: float


class Done(_Shape):
    at: float
    reason: str


class Schedule(_Shape):
    id: str
    name: str = Field(min_length=1)
    when: When
    action: Action
    owner: Owner = Field(default_factory=lambda: Owner(kind="global"))
    missed: Missed = Field(default_factory=Missed)
    timeout: int | None = Field(default=None, ge=MINUTE, le=MAX_TIMEOUT)
    madeBy: MadeBy = Field(default_factory=lambda: MadeBy(kind="human"))
    paused: Pause | None = None
    done: Done | None = None
    createdAt: float
    updatedAt: float
    # The interval grid starts here: at create, and again at each resume.
    anchor: float
    # The newest fire time that fired or was recorded; never fired again after a clock goes back.
    lastFireTime: float | None = None
    # Clock and catch-up runs, toward maxRuns.
    runCount: int = 0
    failedInRow: int = 0
    # The runs that started a schedule session: the number of the next session's name.
    sessionRuns: int = 0

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("a name has a word in it")
        return v

    @model_validator(mode="after")
    def _grace_fits(self) -> Schedule:
        if self.timeout is not None and isinstance(self.action, Message):
            raise ValueError("a message has no timeout: agent-messages holds its delivery")
        w, g = self.when, self.missed.grace
        if g is not None and isinstance(w, Interval) and g > w.every:
            raise ValueError("the grace window is at most the period")
        if g is not None and isinstance(w, Cron):
            period = cron_period(w, self.anchor)
            if period is not None and g > period:
                raise ValueError(f"the grace window is at most the period, {period:.0f} s")
        return self


class RunFailure(Exception):
    """A run that fails for its target: `problem` is its code (the Needs you problem), `text` the
    reason the run's error shows."""

    def __init__(self, problem: str, text: str) -> None:
        super().__init__(text)
        self.problem = problem


def started_by_schedule(form: dict[str, Any] | None, extension: str) -> bool:
    """Whether a session form says a schedule of `extension` started it (`startedBy`)."""
    return bool(form and (form.get("startedBy") or {}).get("extension") == extension)


def cron_period(when: Cron, after: float, sample: int = 16) -> float | None:
    """The shortest time between the cron's next fire times; None when it fires once or never."""
    times = list(islice(cron_fire_times(parse_cron(when.cron), when.zone, after), sample))
    gaps = [b - a for a, b in pairwise(times)]
    return min(gaps) if gaps else None


def default_grace(when: Once | Interval | Cron, period: float | None = None) -> float | None:
    """The grace window when the schedule sets none: half the period, 2 min to 2 h; a once
    schedule has no limit. A cron's period comes from the timer, which knows its fire times."""
    if isinstance(when, Once):
        return None
    if isinstance(when, Interval):
        period = when.every
    if period is None:
        return None
    return min(max(period / 2, 2 * MINUTE), 2 * 3600)


# Why a run or a schedule needs the person: the Needs you problem's code (ADR 0015).
Problem = Literal[
    "target-gone",
    "target-unpromptable",
    "kept-session-gone",
    "session-not-stopped",
    "paused-after-failures",
]
RunState = Literal[
    "waiting", "running", "succeeded", "failed", "cancelled", "interrupted", "skipped", "missed"
]
ENDED = frozenset({"succeeded", "failed", "cancelled", "interrupted", "skipped", "missed"})
MERGED = frozenset({"skipped", "missed"})


class Run(_Shape):
    id: str
    scheduleId: str
    # The schedule's name when it ran; a rename does not change it.
    name: str
    action: dict
    trigger: Literal["clock", "catchUp", "runNow"]
    state: RunState
    reason: str | None = None
    fireTime: float | None = None
    # A merged skipped or missed record: its first and last fire time and how many.
    firstFireTime: float | None = None
    lastFireTime: float | None = None
    count: int = 1
    waitingOnYou: bool = False
    startedAt: float | None = None
    endedAt: float | None = None
    sessionId: str | None = None
    turnId: str | None = None
    excerpt: str | None = None
    exitCode: int | None = None
    outputPath: str | None = None
    # The bytes the command wrote, once it ended (#738): past the cap, the file is not appended.
    outputBytes: int | None = None
    error: str | None = None
    # Why the run failed for its target, for the Needs you problem (ADR 0015); None otherwise.
    problem: Problem | None = None
