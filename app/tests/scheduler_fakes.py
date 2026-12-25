"""The fakes of the scheduler's tests: a fake hage whose sessions, agent messages and settings
are what the runners and the verbs use. The fake `send` answers as agent-messages does: `to` is
the id of the session the handle names, and an unknown handle is refused."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler.command import KILL_AFTER
from hage.extensions.scheduler.runners import Runners
from hage.extensions.scheduler.store import Store
from hage.extensions.scheduler.timer import Timer
from hage.extensions.scheduler.verbs import Verbs

# A command run that ends after its test closed the store raises in its watch thread.
THREAD_ERRORS_FAIL = pytest.mark.filterwarnings(
    "error::pytest.PytestUnhandledThreadExceptionWarning"
)

ID = "scheduler"
NOW = 1_800_000_000.0
ALL_ON = {"read": True, "talk": True, "organise": True, "drive": True}


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class FakeSessions:
    def __init__(self, live: dict[str, dict] | None = None) -> None:
        self.live: dict[str, dict] = dict(live or {})
        self.turns: dict[str, dict] = {}
        self.prompts: list[dict] = []
        self.creates: list[dict] = []
        self.cancels: list[tuple[str, str]] = []
        self.stops: list[str] = []
        self.forgets: list[str] = []
        self.archives: list[str] = []
        self.refuse: str | None = None
        self.refuse_stop: str | None = None
        self.stored: dict[str, list[dict]] = {}

    def get(self, sid: str) -> dict | None:
        return self.live.get(sid)

    def list(self) -> list[dict]:
        return list(self.live.values())

    def resolve(self, handle: str) -> dict:
        for s in self.live.values():
            if handle in (s["id"], s.get("name")):
                return s
        raise LookupError(f"no session {handle!r}")

    def turn(self, sid: str) -> dict | None:
        return self.turns.get(sid)

    def storedTurns(self, sid: str) -> list[dict]:
        return self.stored.get(sid, [])

    def prompt(self, sid: str, text: str, **kw: Any) -> dict:
        self.prompts.append({"sessionId": sid, "text": text, **kw})
        if self.refuse:
            return {"sent": None, "refused": self.refuse, "woke": False, "requestId": None}
        req = f"req-{len(self.prompts)}"
        self.turns[sid] = {"requestId": req}
        return {"sent": True, "refused": None, "woke": False, "requestId": req}

    def cancel(self, sid: str, *, requestId: str) -> dict:
        self.cancels.append((sid, requestId))
        self.turns.pop(sid, None)
        return {"cancelled": True, "refused": None, "asks": []}

    def stop(self, sid: str, *, ifIdle: bool = False) -> dict:
        self.stops.append(sid)
        if self.refuse_stop:
            return {"stopped": False, "refused": self.refuse_stop, "liveness": "exited"}
        if sid in self.live:
            self.live[sid]["live"] = False
        self.turns.pop(sid, None)
        return {"stopped": True, "refused": None, "liveness": "exited"}

    def forget(self, sid: str) -> dict:
        if self.live.get(sid, {}).get("live"):
            raise ValueError(f"session {sid} is live in this daemon; stop it first")
        self.forgets.append(sid)
        self.live.pop(sid, None)
        return {"sessionId": sid, "entombed": True}

    def archive(self, sid: str, archived: bool = True) -> None:
        self.archives.append(sid)


class FakeSession:
    """`hage.session`, the namespace that holds `create` on the real extension API (`sessions`
    has no `create`). Its sessions are the fake `FakeSessions`' rows."""

    def __init__(self, sessions: FakeSessions) -> None:
        self._sessions = sessions

    def create(self, agent: str, **kw: Any) -> dict:
        s = self._sessions
        s.creates.append({"agent": agent, **kw})
        sid = f"s-new{len(s.creates)}"
        s.live[sid] = {"id": sid, "live": True, "startedBy": {"extension": ID}}
        req = f"req-c{len(s.creates)}"
        s.turns[sid] = {"requestId": req}
        return {"sessionId": sid, "requestId": req}


class FakeMessages:
    """agent-messages' `send`, `state` and `discard`, with its `Message` fields the runners read."""

    def __init__(self, sessions: FakeSessions, delivery: str = "delivered") -> None:
        self.sessions = sessions
        self.sent: list[dict] = []
        self.items: dict[str, dict] = {}
        self.discarded: list[str] = []
        self.next_delivery = delivery

    def send(self, p: dict) -> dict:
        self.sent.append(p)
        to = self.sessions.resolve(p["to"])["id"]
        m = {
            "id": f"m-{len(self.sent)}",
            "to": to,
            "body": p["text"],
            "delivery": self.next_delivery,
            "why": None,
        }
        self.items[m["id"]] = m
        return m

    def state(self, p: dict) -> dict:
        m = self.items[p["id"]]
        return {"id": m["id"], "to": m["to"], "delivery": m["delivery"], "why": m["why"]}

    def discard(self, p: dict) -> dict:
        self.discarded.append(p["id"])
        self.items[p["id"]]["delivery"] = "discarded"
        return {"text": "discarded"}


# agent-messages' methods another extension may call (`public=True`); `discard` is the human's.
PUBLIC_MESSAGES = frozenset({"send", "state"})


class FakeExt:
    def __init__(self, hage: FakeHage, id_: str) -> None:
        self._hage, self._id = hage, id_

    def call(self, method: str, params: Any = None) -> Any:
        assert self._id == "agent-messages"
        assert method in PUBLIC_MESSAGES, f"ext.agent-messages.{method} is not public"
        return getattr(self._hage.messages, method)(params)


class FakeAgents:
    """`hage.agents`: the adapters the scheduler reads for a mode list and a default."""

    def __init__(self, adapters: dict[str, SimpleNamespace]) -> None:
        self._adapters = adapters

    def get(self, name: str) -> SimpleNamespace | None:
        return self._adapters.get(name)

    def list(self) -> list[str]:
        return list(self._adapters)


FAKE_AGENT = SimpleNamespace(
    modes=("auto", "default", "acceptEdits", "bypassPermissions"), default_mode="auto"
)


class FakeSettings:
    def __init__(self, access: dict | None = None, **values: Any) -> None:
        self.values = {"maxRuns": 5, "maxSpawned": 5, **values}
        self.access = {**ALL_ON, **(access or {})}

    def get(self, key: str) -> Any:
        return self.values[key]

    def core(self, key: str) -> dict:
        assert key == "agentAccess"
        return dict(self.access)


class FakeHage:
    id = ID

    def __init__(
        self,
        home: Any,
        *,
        sessions: FakeSessions | None = None,
        access: dict | None = None,
        delivery: str = "delivered",
        **settings: Any,
    ) -> None:
        self.sessions = sessions or FakeSessions()
        self.session = FakeSession(self.sessions)
        self.messages = FakeMessages(self.sessions, delivery)
        self.settings = FakeSettings(access, **settings)
        self.tasks = SimpleNamespace(get=lambda handle: None)
        self.agents = FakeAgents({"fake": FAKE_AGENT})
        self._home = home

    def ext(self, id_: str) -> FakeExt:
        return FakeExt(self, id_)

    @property
    def home(self) -> str:
        return str(self._home)


def seeded_sessions() -> FakeSessions:
    """Three sessions: one hage drives, the caller's own, and one a schedule started."""
    return FakeSessions(
        {
            "s-alpha": {"id": "s-alpha", "name": "alpha", "line": "alpha", "live": True},
            "s-agent": {"id": "s-agent", "name": "me", "line": "me", "live": True},
            "s-spawn": {
                "id": "s-spawn",
                "name": "spawned",
                "line": "spawned",
                "live": True,
                "startedBy": {"extension": ID, "label": "schedule nightly"},
            },
        }
    )


def build_world(
    home: Path,
    *,
    sessions: FakeSessions | None = None,
    access: dict | None = None,
    delivery: str = "delivered",
    agents: Any = None,
    tasks: Any = None,
    **settings: Any,
) -> SimpleNamespace:
    """A real store, timer, runners and verbs over a fake hage, with a fake clock. `home` holds
    the database and the fake hage's home. The caller closes the world."""
    clock = Clock()
    db = StateStore(home / "hage.db")
    store = Store(_StateView(db, ID), clock=clock)
    hage = FakeHage(
        home / "home",
        sessions=sessions if sessions is not None else seeded_sessions(),
        access=access,
        delivery=delivery,
        **settings,
    )
    if agents is not None:
        hage.agents = agents
    if tasks is not None:
        hage.tasks = tasks
    runners = Runners(hage, store, clock=clock, command_timeout=60)
    timer = Timer(store, runners, clock=clock)
    runners.attach(timer)
    verbs = Verbs(hage, store, timer, runners)
    world = SimpleNamespace(
        clock=clock,
        store=store,
        hage=hage,
        sessions=hage.sessions,
        runners=runners,
        timer=timer,
        verbs=verbs,
    )
    world.close = lambda: stop_and_close(runners, db)
    return world


def stop_and_close(runners: Runners, db: StateStore) -> None:
    """Stop the runners and close the store once each command has written its end."""
    runners.stop()
    ended = runners.wait_commands(2 * KILL_AFTER + 5)
    db.close()
    assert ended, "a stopped command did not end"


def wait_until_ended(w: SimpleNamespace, run_id: str) -> None:
    for _ in range(2000):
        if w.verbs.run(None, run_id)["state"] not in ("waiting", "running"):
            return
        time.sleep(0.01)
    raise AssertionError("the run did not end")
