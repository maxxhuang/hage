"""Every combination of the schedule create options, with no agent (#848).

AXES is the option table: one row per option, one `Frag` per value. The generator takes the
product of the rows, skips a combination a row's `needs` rules out, and runs each survivor through
`Verbs.add` as the human. The stored schedule and its next fire are checked, the schedule fires,
the run ends, and the schedule session ends as ADR 0015 says. A recurring schedule fires again.
`REFUSED` and `REFUSED_EDITS` list the combinations the verbs refuse, with their text.

A new option is a new row, or a new `Frag` in a row. The generator and the checks do not change.
"""

from __future__ import annotations

import itertools
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from scheduler_fakes import (
    FAKE_AGENT,
    ID,
    NOW,
    THREAD_ERRORS_FAIL,
    FakeAgents,
    FakeSessions,
    build_world,
    wait_until_ended,
)

from hage.extension_api import TurnEnded
from hage.extensions.scheduler.verbs import Refused

pytestmark = THREAD_ERRORS_FAIL

NAME = "nightly"
TEXT = "build it"
ALPHA = "s-alpha"
CLOSED = "s-closed"
TASK = "t-1"
DAY = 86_400
EVERY = 3600
CRON = "0 9 * * *"
# NOW is 08:00 UTC on 2027-01-15. The cron's 09:00 is 1 h later in UTC, 6 h later in New York.
CRON_NEXT = {"UTC": NOW + 3600, "America/New_York": NOW + 6 * 3600}
END_SLACK = 60
SCHEDULE_TARGETS = ("prompt-new", "prompt-kept")
# The session fate of each end, as (forgotten, archived, stopped, live) after the run settles.
FATE = {
    "forget": (True, False, True, False),
    "archive": (False, True, True, False),
    "leave": (False, False, False, True),
    "keep": (False, False, True, False),
    "open": (False, False, False, True),
}

Fill = Callable[["Ctx"], dict[str, Any]]


@dataclass(frozen=True)
class Ctx:
    folder: Path
    choice: dict[str, str]


def _nothing(_: Ctx) -> dict[str, Any]:
    return {}


def _always(_: dict[str, str]) -> bool:
    return True


def is_session(choice: dict[str, str]) -> bool:
    return choice["action"] in SCHEDULE_TARGETS


@dataclass(frozen=True)
class Frag:
    """One value of one option. `spec` is merged into the `Verbs.add` spec; `stored`, `call`,
    `run` and `after` are subsets checked on the schedule row, the run's first call, the run and
    the schedule after the first run. `needs` says which other values it can go with."""

    label: str
    spec: Fill = _nothing
    stored: Fill = _nothing
    fires_at: Callable[[Ctx], float] | None = None
    after: Fill = _nothing
    needs: Callable[[dict[str, str]], bool] = _always
    kind: str | None = None
    call: Fill = _nothing
    run: Fill = _nothing


WHEN = (
    Frag(
        "once",
        spec=lambda c: {"when": {"kind": "once", "at": NOW + EVERY}},
        stored=lambda c: {"when": {"kind": "once", "at": NOW + EVERY}},
        fires_at=lambda c: NOW + EVERY,
        after=lambda c: {"done": {"reason": "fired"}, "runCount": 1},
    ),
    Frag(
        "every",
        spec=lambda c: {"when": {"kind": "interval", "every": EVERY}},
        stored=lambda c: {"when": {"kind": "interval", "every": EVERY}},
        fires_at=lambda c: NOW + EVERY,
        after=lambda c: {"done": None, "runCount": 1},
    ),
    Frag(
        "cron",
        spec=lambda c: {"when": {"kind": "cron", "cron": CRON}},
        stored=lambda c: {"when": {"kind": "cron", "cron": CRON}},
        fires_at=lambda c: CRON_NEXT[c.choice["zone"]],
        after=lambda c: {"done": None, "runCount": 1},
    ),
)


def RECURRING(choice: dict[str, str]) -> bool:
    return choice["when"] != "once"


def _first_fire(c: Ctx) -> float:
    return CRON_NEXT[c.choice["zone"]] if c.choice["when"] == "cron" else NOW + EVERY


ENDS = (
    Frag("none"),
    # The end falls just after the first fire, so the schedule is done after one run.
    Frag(
        "date",
        needs=RECURRING,
        spec=lambda c: {"when": {"ends": _first_fire(c) + END_SLACK}},
        stored=lambda c: {"when": {"ends": _first_fire(c) + END_SLACK}},
        after=lambda c: {"done": {"reason": "ended"}},
    ),
    Frag(
        "runs",
        needs=RECURRING,
        spec=lambda c: {"when": {"maxRuns": 1}},
        stored=lambda c: {"when": {"maxRuns": 1}},
        after=lambda c: {"done": {"reason": "max runs"}},
    ),
)


def _zone(name: str) -> Frag:
    return Frag(
        name, spec=lambda c: {"when": {"zone": name}}, stored=lambda c: {"when": {"zone": name}}
    )


ZONE = (_zone("UTC"), _zone("America/New_York"))


def _missed(policy: str) -> Frag:
    return Frag(
        policy,
        spec=lambda c: {"missed": {"policy": policy}},
        stored=lambda c: {"missed": {"policy": policy}},
    )


MISSED = (_missed("catchUp"), _missed("skip"))
GRACE = (
    Frag("nograce", stored=lambda c: {"missed": {"grace": None}}),
    Frag(
        "grace",
        spec=lambda c: {"missed": {"grace": 600}},
        stored=lambda c: {"missed": {"grace": 600}},
    ),
)
TIMEOUT = (
    Frag("notimeout", stored=lambda c: {"timeout": None}),
    Frag(
        "timeout",
        needs=lambda ch: ch["action"] != "message",
        spec=lambda c: {"timeout": 600},
        stored=lambda c: {"timeout": 600},
    ),
)
OWNER = (
    Frag(
        "global",
        spec=lambda c: {"owner": {"kind": "global"}},
        stored=lambda c: {"owner": {"kind": "global"}},
    ),
    Frag(
        "task",
        spec=lambda c: {"owner": {"kind": "task", "id": TASK}},
        stored=lambda c: {"owner": {"kind": "task", "id": TASK}},
    ),
    Frag(
        "session",
        spec=lambda c: {"owner": {"kind": "session", "id": "alpha"}},
        stored=lambda c: {"owner": {"kind": "session", "id": ALPHA}},
    ),
)


def _schedule_session(c: Ctx, target: str) -> dict[str, Any]:
    return {
        "kind": "prompt",
        "target": target,
        "agent": "codex",
        "cwd": str(c.folder),
        "text": TEXT,
    }


def _started(label: str, target: str, name: str, indexed: bool) -> Frag:
    """A prompt to a schedule session: the first run makes it."""
    who = f"schedule {NAME}"
    return Frag(
        label,
        kind="start",
        spec=lambda c: {"action": _schedule_session(c, target)},
        stored=lambda c: {"action": _schedule_session(c, target)},
        call=lambda c: {
            "agent": "codex",
            "cwd": str(c.folder),
            "name": name,
            "prompt": TEXT,
            "sender": who,
            "startedBy": who,
            "indexed": indexed,
        },
        run=lambda c: {"state": "succeeded", "sessionId": "s-new1", "excerpt": "done"},
    )


def _command(label: str, command: str, env: dict[str, str], output: str) -> Frag:
    def action(c: Ctx) -> dict[str, Any]:
        return {"kind": "command", "command": command, "cwd": str(c.folder), "env": env}

    return Frag(
        label,
        kind="command",
        spec=lambda c: {"action": action(c)},
        stored=lambda c: {"action": action(c)},
        run=lambda c: {"state": "succeeded", "exitCode": 0, "output": output},
    )


ACTION = (
    Frag(
        "prompt-existing",
        kind="prompt",
        spec=lambda c: {"action": {"kind": "prompt", "session": "alpha", "text": TEXT}},
        stored=lambda c: {
            "action": {"kind": "prompt", "target": "existing", "sessionId": ALPHA, "text": TEXT}
        },
        call=lambda c: {"sessionId": ALPHA, "text": TEXT, "sender": f"schedule {NAME}"},
        run=lambda c: {"state": "succeeded", "sessionId": ALPHA, "excerpt": "done"},
    ),
    _started("prompt-new", "new", f"{NAME}-1", indexed=False),
    _started("prompt-kept", "kept", NAME, indexed=True),
    Frag(
        "message",
        kind="message",
        spec=lambda c: {"action": {"kind": "message", "to": "alpha", "text": "hi"}},
        stored=lambda c: {"action": {"kind": "message", "to": ALPHA, "text": "hi"}},
        call=lambda c: {"to": ALPHA, "text": "hi", "name": f"schedule {NAME}"},
        run=lambda c: {"state": "succeeded", "sessionId": ALPHA},
    ),
    _command("command", "echo hi", {}, "hi\n"),
    _command("command-env", 'echo "$FOO"', {"FOO": "bar"}, "bar\n"),
)


def _option(
    label: str, spec: dict[str, Any], call: dict[str, Any], stored: dict[str, Any] | None = None
) -> Frag:
    return Frag(
        label,
        needs=is_session,
        spec=lambda c: {"action": spec},
        stored=lambda c: {"action": stored or spec},
        call=lambda c: call,
    )


# The options only a schedule session takes (ADR 0015): an existing session keeps its own.
OPTIONS = (
    Frag("none"),
    _option("mode", {"mode": "default"}, {"mode": "default"}),
    _option("model", {"model": "gpt-test"}, {"model": "gpt-test"}),
    _option("effort", {"effort": "low"}, {"effort": "low"}),
    _option("fork", {"forkOf": "alpha"}, {"forkOf": ALPHA}, stored={"forkOf": ALPHA}),
)


def _end(value: str) -> Frag:
    return Frag(
        value,
        needs=is_session,
        spec=lambda c: {"action": {"end": value}},
        stored=lambda c: {"action": {"end": value}},
    )


# What becomes of a schedule session when its run succeeds (ADR 0015); none for other actions.
END = (
    Frag("none", needs=lambda ch: not is_session(ch)),
    _end("forget"),
    _end("archive"),
    _end("leave"),
)

AXES: tuple[tuple[str, tuple[Frag, ...]], ...] = (
    ("when", WHEN),
    ("ends", ENDS),
    ("zone", ZONE),
    ("missed", MISSED),
    ("grace", GRACE),
    ("timeout", TIMEOUT),
    ("owner", OWNER),
    ("action", ACTION),
    ("options", OPTIONS),
    ("end", END),
)


def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for key, value in b.items():
        both = isinstance(value, dict) and isinstance(out.get(key), dict)
        out[key] = _merge(out[key], value) if both else value
    return out


@dataclass(frozen=True)
class Case:
    choice: dict[str, str]
    frags: tuple[Frag, ...]

    @property
    def id(self) -> str:
        return "-".join(self.choice.values())

    def part(self, name: str, c: Ctx) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in self.frags:
            out = _merge(out, getattr(f, name)(c))
        return out

    @property
    def kind(self) -> str:
        return next(f.kind for f in self.frags if f.kind)

    def fires_at(self, c: Ctx) -> float:
        return next(f.fires_at(c) for f in self.frags if f.fires_at)


def cases() -> list[Case]:
    out = []
    for combo in itertools.product(*(frags for _, frags in AXES)):
        choice = {name: f.label for (name, _), f in zip(AXES, combo, strict=True)}
        if all(f.needs(choice) for f in combo):
            out.append(Case(choice, combo))
    return out


CASES = cases()


def known_bug(choice: dict[str, str]) -> str | None:
    """A product bug the matrix finds: its cases xfail with this reason, and an xpass fails the
    test, so the entry goes when the bug is fixed."""
    return None


def world_for(home: Path) -> SimpleNamespace:
    sessions = FakeSessions(
        {
            ALPHA: {"id": ALPHA, "name": "alpha", "line": "alpha", "live": True, "resumable": True},
            CLOSED: {
                "id": CLOSED,
                "name": "closed",
                "line": "closed",
                "live": False,
                "resumable": False,
                "notResumableReason": "its transcript is gone",
            },
        }
    )
    return build_world(
        home,
        sessions=sessions,
        delivery="delivered",
        agents=FakeAgents({"codex": FAKE_AGENT}),
        tasks=SimpleNamespace(get=lambda h: {"taskId": h} if h == TASK else None),
    )


def assert_subset(expected: dict[str, Any], actual: Any, where: str = "") -> None:
    for key, value in expected.items():
        assert isinstance(actual, dict) and key in actual, f"{where}{key} is missing"
        if isinstance(value, dict):
            assert_subset(value, actual[key], f"{where}{key}.")
        else:
            assert actual[key] == value, f"{where}{key}: {actual[key]!r} != {value!r}"


def fire(w: SimpleNamespace, schedule_id: str, at: float) -> dict[str, Any]:
    """The clock moves to `at` and the timer ticks: the one run that fires then."""
    before = len(w.store.runs(schedule_id))
    w.clock.now = at
    w.timer.tick()
    fired = w.store.runs(schedule_id)[before:]
    assert len(fired) == 1, fired
    assert (fired[0]["trigger"], fired[0]["fireTime"]) == ("clock", at)
    return fired[0]


def end_run(w: SimpleNamespace, run: dict[str, Any], outcome: str) -> None:
    """The run's agent turn ends (completed, or error), or its command process exits."""
    kind = run["action"]["kind"]
    if kind == "prompt":
        sid = run["sessionId"]
        ended = "completed" if outcome == "succeeds" else "error"
        w.runners.turn_ended(
            TurnEnded(
                sessionId=sid,
                source="extension",
                extension=ID,
                sender=f"schedule {run['name']}",
                ended=ended,
                finalText="done",
            )
        )
        w.hage.sessions.turns.pop(sid, None)
        w.runners.sweep()
    elif kind == "command":
        wait_until_ended(w, run["id"])


def last_call(w: SimpleNamespace, kind: str) -> dict[str, Any]:
    if kind == "prompt":
        return w.sessions.prompts[-1]
    if kind == "start":
        return w.sessions.creates[-1]
    if kind == "message":
        return w.hage.messages.sent[-1]
    return {}


def fate_of(case: Case, done: bool, outcome: str) -> str | None:
    """How the run's schedule session ends (ADR 0015). A kept session is stopped and then ends
    as its end says when its schedule is done (`leave` keeps it stopped), and is open while the
    schedule still uses it. A per-run session is ended by its end after a run that succeeds, and
    stopped and kept after a run that fails."""
    if case.kind != "start":
        return None
    if case.choice["action"] == "prompt-kept":
        if not done:
            return "open"
        return "keep" if case.choice["end"] == "leave" else case.choice["end"]
    return case.choice["end"] if outcome == "succeeds" else "keep"


def assert_fate(w: SimpleNamespace, sid: str, fate: str) -> None:
    s = w.sessions
    actual = (
        sid in s.forgets,
        sid in s.archives,
        sid in s.stops,
        bool(s.live.get(sid, {}).get("live")),
    )
    assert actual == FATE[fate], f"session {sid}: expected {fate} {FATE[fate]}, got {actual}"


def run_case(case: Case, home: Path, monkeypatch, outcome: str = "succeeds") -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    threads_before = set(threading.enumerate())
    w = world_for(home)
    try:
        ctx = Ctx(home, case.choice)
        shown = w.verbs.add(None, {"name": NAME, **case.part("spec", ctx)})
        sid = shown["id"]
        assert_subset(case.part("stored", ctx), w.store.get(sid))
        assert shown["next"] == case.fires_at(ctx)

        run = fire(w, sid, shown["next"])
        assert run["state"] != "failed", run["error"]
        assert_subset(case.part("call", ctx), last_call(w, case.kind))
        end_run(w, run, outcome)

        ended = w.verbs.run(None, run["id"])
        assert_subset(
            case.part("run", ctx) if outcome == "succeeds" else {"state": "failed"}, ended
        )
        session = ended.get("sessionId")
        done = w.store.get(sid)["done"] is not None
        assert_subset(case.part("after", ctx), w.store.get(sid))
        if fate := fate_of(case, done, outcome):
            assert_fate(w, session, fate)

        if outcome == "succeeds" and not done and case.kind != "command":
            second = fire(w, sid, w.verbs.show(None, sid)["next"])
            assert second["state"] != "failed", second["error"]
            if case.choice["action"] == "prompt-new":
                assert [c["name"] for c in w.sessions.creates] == [f"{NAME}-1", f"{NAME}-2"]
            if case.choice["action"] == "prompt-kept":
                assert len(w.sessions.creates) == 1
                assert w.sessions.prompts[-1]["sessionId"] == session
            end_run(w, second, outcome)
            again = w.verbs.run(None, second["id"])
            assert again["state"] == "succeeded", again["error"]
            if fate := fate_of(case, False, outcome):
                assert_fate(w, again["sessionId"], fate)
    finally:
        w.runners.stop()
        for thread in set(threading.enumerate()) - threads_before:
            if thread is not threading.current_thread():
                thread.join(timeout=20)
        w.close()


def _groups() -> dict[str, list[Case]]:
    """The cases of one schedule shape (when, ends, zone, missed, grace, timeout, owner). Each test
    item costs fixture setup, so the actions, options and ends of a shape share one item."""
    out: dict[str, list[Case]] = {}
    for case in CASES:
        shape = "-".join(v for k, v in case.choice.items() if k not in ("action", "options", "end"))
        out.setdefault(shape, []).append(case)
    return out


GROUPS = _groups()


@pytest.mark.parametrize("group", [pytest.param(g, id=k) for k, g in GROUPS.items()])
def test_create_option_combinations_store_fire_and_end(group: list[Case], monkeypatch):
    # Not tmp_path: pytest scans its numbered dirs per item, which is quadratic over this many.
    failed: list[str] = []
    known: list[str] = []
    with tempfile.TemporaryDirectory(prefix="hage-848-") as root:
        for n, case in enumerate(group):
            home = Path(root) / str(n)
            home.mkdir()
            reason = known_bug(case.choice)
            try:
                run_case(case, home, monkeypatch)
            except AssertionError as e:
                if reason and str(e).startswith("session "):
                    known.append(f"{case.id}: {reason}")
                else:
                    failed.append(f"{case.id}: AssertionError: {e}")
            except Exception as e:
                failed.append(f"{case.id}: {type(e).__name__}: {e}")
            else:
                if reason:
                    failed.append(
                        f"{case.id}: passes; the known bug is fixed, drop it from known_bug"
                    )
    if failed:
        pytest.fail("\n".join(failed))
    if known:
        pytest.xfail("\n".join(known))


PLAIN = {
    "ends": "none",
    "zone": "UTC",
    "missed": "catchUp",
    "grace": "nograce",
    "timeout": "notimeout",
    "owner": "global",
    "options": "none",
}
# A run that fails keeps its per-run session stopped (ADR 0015); a kept one stays open.
FAILING = [
    c
    for c in CASES
    if all(c.choice[k] == v for k, v in PLAIN.items())
    and (
        c.choice["action"] == "prompt-new" or (is_session(c.choice) and c.choice["when"] == "every")
    )
]


@pytest.mark.parametrize("case", [pytest.param(c, id=c.id) for c in FAILING])
def test_failed_run_keeps_its_schedule_session(case: Case, tmp_path, monkeypatch):
    run_case(case, tmp_path, monkeypatch, outcome="fails")


def _sched(when: dict[str, Any] | None = None, action: dict[str, Any] | None = None, **extra: Any):
    base_when = {"kind": "interval", "every": EVERY, "zone": "UTC"}
    base_action = {"kind": "prompt", "session": "alpha", "text": "go"}
    return {"name": NAME, "when": when or base_when, "action": action or base_action, **extra}


def _new(f: Path, **extra: Any) -> dict[str, Any]:
    return {
        "kind": "prompt",
        "target": "new",
        "agent": "codex",
        "cwd": str(f),
        "text": "go",
        **extra,
    }


REFUSED: tuple[tuple[str, Callable[[Path], dict[str, Any]], str], ...] = (
    (
        "message-with-timeout",
        lambda f: _sched(action={"kind": "message", "to": "alpha", "text": "hi"}, timeout=600),
        "a message has no timeout",
    ),
    (
        "grace-over-interval-period",
        lambda f: _sched(missed={"policy": "catchUp", "grace": 7200}),
        "the grace window is at most the period",
    ),
    (
        "grace-over-cron-period",
        lambda f: _sched(
            when={"kind": "cron", "cron": "0 * * * *", "zone": "UTC"},
            missed={"policy": "catchUp", "grace": 7200},
        ),
        "the grace window is at most the period, 3600 s",
    ),
    (
        "interval-under-a-minute",
        lambda f: _sched(when={"kind": "interval", "every": 30, "zone": "UTC"}),
        "greater than or equal to 60",
    ),
    (
        "timeout-under-a-minute",
        lambda f: _sched(timeout=30),
        "greater than or equal to 60",
    ),
    (
        "timeout-over-a-day",
        lambda f: _sched(timeout=86_401),
        "less than or equal to 86400",
    ),
    (
        "grace-under-a-minute",
        lambda f: _sched(missed={"policy": "catchUp", "grace": 30}),
        "greater than or equal to 60",
    ),
    (
        "max-runs-zero",
        lambda f: _sched(when={"kind": "interval", "every": EVERY, "zone": "UTC", "maxRuns": 0}),
        "greater than or equal to 1",
    ),
    (
        "once-with-ends",
        lambda f: _sched(
            when={"kind": "once", "at": NOW + EVERY, "zone": "UTC", "ends": NOW + DAY}
        ),
        "Extra inputs are not permitted",
    ),
    (
        "unknown-zone",
        lambda f: _sched(when={"kind": "interval", "every": EVERY, "zone": "Mars/Olympus"}),
        "unknown timezone 'Mars/Olympus'",
    ),
    (
        "cron-minute-out-of-range",
        lambda f: _sched(when={"kind": "cron", "cron": "99 * * * *", "zone": "UTC"}),
        "is outside 0-59",
    ),
    (
        "cron-four-fields",
        lambda f: _sched(when={"kind": "cron", "cron": "0 9 * *", "zone": "UTC"}),
        "a cron expression has 5 fields, not 4",
    ),
    (
        "prompt-to-unknown-session",
        lambda f: _sched(action={"kind": "prompt", "session": "nobody", "text": "go"}),
        "no session 'nobody'",
    ),
    (
        "prompt-to-closed-session",
        lambda f: _sched(action={"kind": "prompt", "session": "closed", "text": "go"}),
        "cannot take a prompt: its transcript is gone",
    ),
    (
        "message-to-unknown-session",
        lambda f: _sched(action={"kind": "message", "to": "nobody", "text": "hi"}),
        "no session 'nobody'",
    ),
    (
        "command-in-missing-folder",
        lambda f: _sched(action={"kind": "command", "command": "echo hi", "cwd": str(f / "nope")}),
        "does not exist",
    ),
    (
        "new-session-in-missing-folder",
        lambda f: _sched(action=_new(f / "nope")),
        "does not exist",
    ),
    (
        "new-session-without-agent",
        lambda f: _sched(action={"kind": "prompt", "target": "new", "cwd": str(f), "text": "go"}),
        "needs an agent and a folder",
    ),
    (
        "new-session-unknown-mode",
        lambda f: _sched(action=_new(f, mode="warp")),
        "codex has no mode 'warp'; it offers: ",
    ),
    (
        "new-session-fork-of-unknown-session",
        lambda f: _sched(action=_new(f, forkOf="nobody")),
        "no session 'nobody'",
    ),
    (
        "new-session-empty-prompt",
        lambda f: _sched(action=_new(f, text="")),
        "at least 1 character",
    ),
    (
        "unknown-task-owner",
        lambda f: _sched(owner={"kind": "task", "id": "t-nope"}),
        "no task 't-nope'",
    ),
    (
        "unknown-session-owner",
        lambda f: _sched(owner={"kind": "session", "id": "nobody"}),
        "no session 'nobody'",
    ),
    (
        "command-sets-run-id-env",
        lambda f: _sched(
            action={
                "kind": "command",
                "command": "echo hi",
                "cwd": str(f),
                "env": {"HAGE_RUN_ID": "x"},
            }
        ),
        "HAGE_RUN_ID: hage sets it for each run",
    ),
    (
        "empty-prompt-text",
        lambda f: _sched(action={"kind": "prompt", "session": "alpha", "text": ""}),
        "at least 1 character",
    ),
)


@pytest.mark.parametrize(
    "make, text",
    [pytest.param(make, text, id=name) for name, make, text in REFUSED],
)
def test_refused_combination_says_why_and_stores_nothing(make, text, tmp_path):
    w = world_for(tmp_path)
    try:
        with pytest.raises(Refused) as refused:
            w.verbs.add(None, make(tmp_path))
        assert text in refused.value.text
        assert w.store.list() == []
    finally:
        w.close()


# An edit the rules refuse. The schedule is made first, and fired first when the edit needs a
# started kept session. The refused edit changes nothing.
REFUSED_EDITS: tuple[tuple[str, str | None, dict[str, Any], str, bool], ...] = (
    (
        "session-of-new-session",
        "new",
        {"session": "alpha"},
        "a new or kept session keeps its own agent and folder",
        False,
    ),
    (
        "session-of-kept-session",
        "kept",
        {"session": "alpha"},
        "a new or kept session keeps its own agent and folder",
        False,
    ),
    (
        "agent-of-existing-prompt",
        None,
        {"agent": "codex"},
        "only a prompt to a schedule session has --agent",
        False,
    ),
    (
        "model-of-started-kept-session",
        "kept",
        {"model": "gpt-other"},
        "the kept session is started",
        True,
    ),
)


@pytest.mark.parametrize(
    "target, changes, text, started",
    [pytest.param(t, c, x, s, id=name) for name, t, c, x, s in REFUSED_EDITS],
)
def test_refused_edit_says_why_and_changes_nothing(target, changes, text, started, tmp_path):
    w = world_for(tmp_path)
    try:
        spec = _sched() if target is None else _sched(action=_new(tmp_path, target=target))
        sid = w.verbs.add(None, spec)["id"]
        if started:
            fire(w, sid, w.verbs.show(None, sid)["next"])
        before = w.store.get(sid)
        with pytest.raises(Refused) as refused:
            w.verbs.edit(None, sid, changes)
        assert text in refused.value.text
        assert w.store.get(sid) == before
    finally:
        w.close()
