"""Ask a session's agent to cancel one of its own schedules (#767), at the `Verbs` seam over the
fake world of test_scheduler_verbs. The agent's adapter reads its schedules and names the cancel
prompt. A prompt goes only to a session hage drives that is live and idle (ADR 0002, ADR 0010)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from scheduler_fakes import ID, THREAD_ERRORS_FAIL, build_world

from hage.extension_api import Call
from hage.extensions.scheduler.verbs import METHODS, Refused

pytestmark = THREAD_ERRORS_FAIL

CANCEL_SENDER = "hage: cancel a schedule"
INTERNAL = Call("daemon", ID)


class FakeAgent:
    """An adapter with a reader of its schedules and the cancel prompt of each."""

    def __init__(self, rows: list[dict], prompt: bool = True) -> None:
        self.rows = rows
        self.with_prompt = prompt

    def schedules(self, transcript, agent_session_id=None, cwd=None):
        return [dict(r) for r in self.rows]

    def cancel_schedule_prompt(self, row: dict) -> str | None:
        if not self.with_prompt or row["source"] != "session-cron":
            return None
        return f'Call the CronDelete tool once with id "{row["id"]}", then reply OK.'


def cron(cid: str = "c1", **over) -> dict:
    now = time.time()
    row = {
        "id": cid,
        "source": "session-cron",
        "cron": "*/5 * * * *",
        "prompt": "ping",
        "recurring": True,
        "createdAt": now - 60,
        "nextFireAt": now + 240,
        "endState": None,
        "endedAt": None,
        "fires": [],
        "createdBySessionId": None,
    }
    return {**row, **over}


def agent_session(sid: str = "s-cron", **over) -> dict:
    return {
        "id": sid,
        "name": sid,
        "line": sid,
        "live": True,
        "agent": "claude",
        "transcript": f"/tmp/{sid}.jsonl",
        "agentSessionId": f"{sid}-agent",
        "cwd": "/tmp",
        **over,
    }


@pytest.fixture
def w(tmp_path):
    world = build_world(tmp_path, delivery="held")
    world.hage.sessions.live["s-cron"] = agent_session("s-cron")
    world.agent = FakeAgent([cron("c1")])
    world.hage.agents = SimpleNamespace(get=lambda name: world.agent)
    yield world
    world.close()


def ask(w, schedule: str = "c1", session: str = "s-cron", caller: str | None = None):
    params = {"session": session, "schedule": schedule, "caller": caller}
    return w.verbs.call("ask-cancel", params, INTERNAL)


def test_the_cancel_prompt_goes_to_a_live_idle_driven_session_as_a_turn(w) -> None:
    ask(w)
    [sent] = w.hage.sessions.prompts
    assert sent["sessionId"] == "s-cron"
    assert sent["text"] == 'Call the CronDelete tool once with id "c1", then reply OK.'
    assert sent["ifIdle"] is True
    assert sent["wake"] is False
    assert sent["channel"] is False
    assert sent["sender"] == CANCEL_SENDER


def test_the_ask_is_marked_until_its_turn_ends(w) -> None:
    ask(w)
    [mark] = w.verbs.asks()
    assert (mark["sessionId"], mark["scheduleId"], mark["answered"]) == ("s-cron", "c1", False)

    w.verbs.turn_ended(SimpleNamespace(sessionId="s-cron", sender=CANCEL_SENDER))
    [mark] = w.verbs.asks()
    assert mark["answered"] is True


def test_a_turn_with_another_sender_does_not_answer_the_mark(w) -> None:
    ask(w)
    w.verbs.turn_ended(SimpleNamespace(sessionId="s-cron", sender="someone else"))
    [mark] = w.verbs.asks()
    assert mark["answered"] is False


def test_a_session_that_is_not_live_is_refused_and_nothing_is_sent(w) -> None:
    w.hage.sessions.live["s-cron"] = agent_session("s-cron", live=False)
    with pytest.raises(Refused, match="not live"):
        ask(w)
    assert w.hage.sessions.prompts == []


def test_an_agent_with_no_cancel_prompt_is_refused(w) -> None:
    w.agent = FakeAgent([cron("c1")], prompt=False)
    with pytest.raises(Refused, match="cannot cancel"):
        ask(w)
    assert w.hage.sessions.prompts == []


def test_a_schedule_that_has_ended_or_is_unknown_is_refused_and_lists_the_open_ones(w) -> None:
    w.agent = FakeAgent([cron("c1", endState="cancelled", endedAt=time.time()), cron("c2")])
    with pytest.raises(Refused, match="no open agent schedule c1.*c2"):
        ask(w, schedule="c1")
    with pytest.raises(Refused, match="no open agent schedule nope"):
        ask(w, schedule="nope")
    assert w.hage.sessions.prompts == []


def test_an_expired_durable_cron_is_not_open_as_core_states_it(w) -> None:
    w.agent = FakeAgent([cron("c1", source="durable-cron", createdAt=time.time() - 8 * 24 * 3600)])
    with pytest.raises(Refused, match="no open agent schedule c1"):
        ask(w)
    assert w.hage.sessions.prompts == []


def test_an_expired_session_cron_is_refused(w) -> None:
    w.agent = FakeAgent([cron("c1", createdAt=time.time() - 8 * 24 * 3600)])
    with pytest.raises(Refused, match="no open agent schedule c1"):
        ask(w)
    assert w.hage.sessions.prompts == []


def test_an_agy_cron_from_an_earlier_process_is_not_open(w) -> None:
    """agy keeps a cron in its process (#798): a cron made before the session's process started
    is gone, so it is not asked about (#768)."""
    w.agent = FakeAgent([cron("c1", source="agy-cron")])
    w.hage.sessions.live["s-cron"] = agent_session("s-cron", processStartedAt=time.time() - 10)
    with pytest.raises(Refused, match="no open agent schedule c1"):
        ask(w)
    assert w.hage.sessions.prompts == []


def test_a_busy_session_refuses_and_leaves_no_mark(w) -> None:
    w.hage.sessions.refuse = "busy"
    with pytest.raises(Refused, match="busy"):
        ask(w)
    assert w.verbs.asks() == []


def test_a_session_hage_does_not_drive_refuses(w) -> None:
    w.hage.sessions.refuse = "not-driven"
    with pytest.raises(Refused, match="does not drive"):
        ask(w)
    assert w.verbs.asks() == []


def test_an_agent_caller_needs_drive(tmp_path) -> None:
    world = build_world(tmp_path, delivery="held", access={"drive": False})
    try:
        world.hage.sessions.live["s-cron"] = agent_session("s-cron")
        world.hage.agents = SimpleNamespace(get=lambda name: FakeAgent([cron("c1")]))
        with pytest.raises(Refused, match="Drive"):
            ask(world, caller="s-other")
        assert world.hage.sessions.prompts == []
    finally:
        world.close()


def test_an_ask_is_dropped_once_its_schedule_ends(w) -> None:
    ask(w)
    w.agent = FakeAgent([cron("c1", endState="cancelled", endedAt=time.time())])
    assert w.verbs.asks() == []


def test_an_agent_may_not_ask_its_own_session(w) -> None:
    with pytest.raises(Refused, match="own session"):
        ask(w, caller="s-cron")
    assert w.hage.sessions.prompts == []


def test_the_verb_is_a_method() -> None:
    assert "ask-cancel" in METHODS
