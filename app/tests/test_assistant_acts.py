"""Acting as the human (#502): each limit of #262, with a fake clock and fake core."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from conftest import call, running_daemon
from test_assistant import item, new, only_this_builtin, web  # noqa: F401
from test_assistant_queue import Clock, Memory
from test_assistant_send import drafter, settled  # noqa: F401

from hage.cli import RemoteError
from hage.extension_api import ORIGIN_ACTING_RULE, CommandCall
from hage.extensions.assistant.acts import Actor
from hage.extensions.assistant.notify import Banner, words
from hage.extensions.assistant.queue import LooseEnd, Queue

SID = "s_1"
RULE = {"id": "r_push", "kind": "approval", "condition": "it asks to push", "answer": "Yes, push."}
ACT = {"state": "act", "rule": "r_push", "answer": "Yes, push."}


class Core:
    """The parts of `hage` the Actor uses, with what each call did."""

    def __init__(self) -> None:
        self.state = Memory()
        self.state.put("acting", [RULE])
        self.own = {"assistantActingMaxInRow": 3, "assistantActingDelaySeconds": 15}
        self.switch = True
        self.running: set[str] = set()
        self.refusing: set[str] = set()
        self.answered: list[tuple] = []
        self.answer_result = {"answered": True, "refused": None, "reason": None}
        self.events: list[tuple] = []
        self.settings = SimpleNamespace(get=self.own.__getitem__, core=self._core)
        self.sessions = SimpleNamespace(turn=lambda sid: {} if sid in self.running else None)
        self.asks = SimpleNamespace(answer=self._answer)

    def _core(self, key):
        assert key == "assistantActing"
        return self.switch

    def _answer(self, ask_id, answers, *, rule):
        self.answered.append((ask_id, answers, rule))
        return self.answer_result

    def ext(self, ext_id):
        assert ext_id == "agent-messages"
        return SimpleNamespace(call=lambda m, p: {"accept": p["sessionId"] not in self.refusing})

    def emit(self, name, payload):
        self.events.append((name, payload))


class World:
    def __init__(self) -> None:
        self.clock = Clock()
        self.core = Core()
        self.queue = Queue(self.core.state, self.clock)
        self.prompts: list[tuple] = []
        self.result = {"sent": "started", "refused": None, "woke": False}
        self.banners: list[Banner] = []
        self.actor = Actor(
            self.core,
            self.queue,
            self.tell,
            self.prompt,
            self.banners.append,
            now=self.clock,
            run=lambda job: job(),
        )

    def tell(self, changes):
        self.actor.changes(changes)
        return changes

    def prompt(self, item, text, *, origin=None, rule=None):
        self.prompts.append((item["sessionId"], text, origin, rule))
        return self.result

    def end(self, turn="t_1", acting=ACT, late=False, sid=SID, kinds=("approval",)):
        end = LooseEnd(
            sessionId=sid,
            turnId=turn,
            at=self.clock.t,
            late=late,
            items=[{"kind": k, "quote": "Shall I push?"} for k in kinds],
            acting=acting,
        )
        self.tell(self.queue.add(end))
        return turn

    def ask(self, answers=None, ask_id="a_1"):
        ask = {
            "askId": ask_id,
            "sessionId": SID,
            "toolCall": {"title": "Push?"},
            "options": [{"kind": "answer", "questions": [{"question": "Push?"}]}],
        }
        self.tell(self.queue.add_ask(ask))
        match = {"state": "act", "rule": "r_push", "answers": answers or {"Push?": "Yes"}}
        self.tell(self.queue.matched("ask/" + ask_id, match))
        return "ask/" + ask_id

    def wait(self, seconds):
        self.clock.t += seconds
        self.actor.tick()

    def act(self, item_id):
        return self.queue.get(item_id).get("act") or {}

    def human_turn(self, source="hage", origin=None):
        self.actor.turn_started(SimpleNamespace(sessionId=SID, source=source, origin=origin))


@pytest.fixture
def w():
    return World()


# -- the grace delay and Stop ----------------------------------------------------------------


def test_an_act_waits_the_grace_delay_then_sends_the_rules_answer(w):
    item = w.end()
    assert w.act(item) == {"state": "waiting", "rule": "r_push", "due": 1015.0}
    w.wait(14.9)
    assert w.prompts == []
    w.wait(0.1)
    assert w.prompts == [(SID, "Yes, push.", ORIGIN_ACTING_RULE, "r_push")]
    got = w.queue.get(item)
    assert got["act"]["state"] == "done"
    assert (got["sent"]["text"], got["sent"]["rule"]) == ("Yes, push.", "r_push")


def test_the_delay_is_a_setting(w):
    w.core.own["assistantActingDelaySeconds"] = 60
    item = w.end()
    w.wait(59)
    assert w.prompts == []
    w.wait(1)
    assert w.act(item)["state"] == "done"


def test_a_waiting_act_fires_one_banner_alone_with_stop(w):
    item = w.end()
    assert [(b.kind, b.itemIds, b.actions) for b in w.banners] == [("acting", (item,), ("stop",))]
    title, _, body = words(w.banners[0], [w.queue.get(item)], "web-ui")
    assert body.startswith("Acting as you in ") and "Yes, push." in body and "Stop" in body


def test_stop_in_the_delay_leaves_a_normal_item_and_sends_nothing(w):
    item = w.end()
    w.clock.t += 5
    assert w.actor.stop(item) is True
    w.wait(30)
    assert w.prompts == []
    assert w.act(item)["state"] == "stopped"
    assert w.queue.get(item)["left"] is None


def test_stop_after_the_act_does_nothing(w):
    item = w.end()
    w.wait(15)
    assert w.actor.stop(item) is False
    assert w.act(item)["state"] == "done"


def test_an_item_that_leaves_in_the_delay_is_not_acted_on(w):
    item = w.end()
    w.tell(w.queue.supersede(SID, w.clock.t + 1))
    w.wait(15)
    assert w.prompts == [] and w.act(item)["state"] == "waiting"


def test_after_a_restart_a_waiting_act_waits_its_delay_again(w):
    item = w.end()
    w.clock.t += 10
    again = Actor(
        w.core, w.queue, w.tell, w.prompt, w.banners.append, now=w.clock, run=lambda job: job()
    )
    w.actor = again
    again.resume()
    w.wait(14)
    assert w.prompts == []
    w.wait(1)
    assert w.act(item)["state"] == "done"


# -- the cap in a row ------------------------------------------------------------------------


def test_the_cap_stops_the_fourth_act_in_a_row_and_notifies_alone(w):
    for n in range(1, 4):
        w.end(turn=f"t_{n}")
        w.wait(15)
    assert len(w.prompts) == 3
    w.banners.clear()
    item = w.end(turn="t_4")
    w.wait(15)
    assert len(w.prompts) == 3
    assert w.act(item) == {"state": "capped", "rule": "r_push", "count": 3}
    assert [(b.kind, b.itemIds) for b in w.banners] == [("capped", (item,))]
    assert "the next turn is yours" in words(w.banners[0], [w.queue.get(item)], None)[2]


def test_a_human_turn_sets_the_count_to_zero(w):
    for n in range(1, 4):
        w.end(turn=f"t_{n}")
        w.wait(15)
    w.human_turn()
    w.end(turn="t_4")
    w.wait(15)
    assert len(w.prompts) == 4


@pytest.mark.parametrize(
    ("source", "origin", "resets"),
    [
        ("hage", None, True),
        ("transcript", None, True),
        ("extension", "prepared reply", True),
        ("extension", ORIGIN_ACTING_RULE, False),
        ("extension", None, False),
        ("agent", None, False),
    ],
)
def test_only_the_humans_own_turn_resets_the_count(w, source, origin, resets):
    w.core.state.put(f"row/{SID}", 2)
    w.human_turn(source, origin)
    assert w.actor.in_row(SID) == (0 if resets else 2)


def test_the_cap_is_a_setting_and_counts_per_session(w):
    w.core.own["assistantActingMaxInRow"] = 1
    w.end(turn="t_1")
    w.wait(15)
    capped = w.end(turn="t_2")
    other = w.end(turn="t_3", sid="s_2")
    w.wait(15)
    assert w.act(capped)["state"] == "capped" and w.act(other)["state"] == "done"


# -- the never-list --------------------------------------------------------------------------


def test_a_slash_command_answer_is_never_sent(w):
    item = w.end(acting={**ACT, "answer": "/compact"})
    w.wait(15)
    assert w.prompts == [] and w.act(item) == {"state": "never", "why": "slash", "rule": "r_push"}


def test_a_late_item_is_never_acted_on(w):
    item = w.end(late=True)
    w.wait(15)
    assert w.prompts == [] and w.act(item)["why"] == "late"


def test_a_session_that_does_not_accept_agent_messages_is_never_acted_in(w):
    w.core.refusing.add(SID)
    item = w.end()
    w.wait(15)
    assert w.prompts == [] and w.act(item)["why"] == "messages-off"


def test_a_session_in_a_turn_is_not_acted_in_and_the_item_says_why(w):
    item = w.end()
    w.core.running.add(SID)
    w.wait(15)
    assert w.prompts == []
    assert (w.act(item)["state"], w.act(item)["why"]) == ("refused", "busy")


def test_a_refusal_is_shown_never_tried_again_and_notifies(w):
    w.result = {"sent": None, "refused": "typing", "woke": False}
    item = w.end()
    w.banners.clear()
    w.wait(15)
    w.wait(60)
    assert len(w.prompts) == 1
    assert (w.act(item)["state"], w.act(item)["why"]) == ("refused", "typing")
    assert w.queue.get(item)["refused"]["why"] == "typing"
    assert [b.kind for b in w.banners] == ["approval"]


def test_core_refusing_acting_off_is_shown_not_retried(w):
    w.result = {"sent": None, "refused": "acting-off", "woke": False}
    item = w.end()
    w.wait(15)
    w.wait(15)
    assert len(w.prompts) == 1 and w.act(item)["why"] == "acting-off"


# -- the switch, deny, partial matches -------------------------------------------------------


def test_with_the_switch_off_a_rule_would_act_and_nothing_is_sent(w):
    w.core.switch = False
    item = w.end()
    w.wait(15)
    assert w.prompts == [] and w.act(item) == {"state": "off", "rule": "r_push"}
    assert all(b.kind != "acting" for b in w.banners)


def test_the_switch_turned_off_in_the_delay_stops_the_act(w):
    item = w.end()
    w.core.switch = False
    w.wait(15)
    assert w.prompts == [] and w.act(item)["state"] == "off"


@pytest.mark.parametrize(
    "match",
    [
        {"state": "blocked", "why": "deny", "rule": "r_push", "never": ["r_no"]},
        {"state": "blocked", "why": "model"},
        {"state": "blocked", "why": "late", "rule": "r_push"},
        {"state": "partial", "rules": ["r_push"]},
        None,
    ],
)
def test_deny_wins_and_no_act_without_a_whole_match(w, match):
    item = w.end(acting=match)
    w.wait(15)
    assert w.prompts == [] and w.act(item) == {}


# -- asks ------------------------------------------------------------------------------------


def test_a_question_ask_is_answered_by_label_after_the_delay(w):
    item = w.ask({"Push?": "Yes"})
    w.wait(15)
    assert w.core.answered == [("a_1", {"Push?": "Yes"}, "r_push")]
    assert w.prompts == [] and w.act(item)["state"] == "done"


def test_an_ask_core_refuses_shows_why(w):
    w.core.answer_result = {"answered": False, "refused": "not-a-question", "reason": "x"}
    item = w.ask()
    w.wait(15)
    assert (w.act(item)["state"], w.act(item)["why"]) == ("refused", "not-a-question")


# -- no wake ---------------------------------------------------------------------------------


def test_an_act_never_wakes_a_session(w):
    sent = []

    class Sessions:
        def prompt(self, sid, text, **kw):
            sent.append(kw)
            return {"sent": "started", "refused": None, "woke": False}

    from hage.extensions.assistant.send import Sender

    hage = SimpleNamespace(sessions=Sessions())
    Sender(hage, w.queue, w.tell).prompt(
        {"sessionId": SID}, "Yes.", origin=ORIGIN_ACTING_RULE, rule="r_push"
    )
    assert (sent[0]["wake"], sent[0]["hop"], sent[0]["origin"], sent[0]["rule"]) == (
        False,
        1,
        ORIGIN_ACTING_RULE,
        "r_push",
    )


# -- Done as you -----------------------------------------------------------------------------


def test_each_act_is_in_done_as_you_with_quote_text_rule_and_session(w):
    w.end()
    w.wait(15)
    (did,) = w.actor.acts()
    assert (did["quote"], did["text"], did["rule"], did["condition"], did["sessionId"]) == (
        "Shall I push?",
        "Yes, push.",
        "r_push",
        "it asks to push",
        SID,
    )
    assert did["at"] == 1015.0 and did["dismissed"] is False


def test_an_act_card_takes_a_follow_up_reply_and_a_dismiss(w):
    w.end()
    w.wait(15)
    (did,) = w.actor.acts()
    w.actor.follow_up(did["id"], "And tag it.")
    w.actor.dismiss(did["id"])
    (did,) = w.actor.acts()
    assert w.prompts[-1] == (SID, "And tag it.", None, None)
    assert did["reply"]["text"] == "And tag it." and did["dismissed"] is True


def test_the_cli_lists_acts_and_only_the_human_stops_one(w):
    item = w.end()
    agent = CommandCall(argv=[], caller={"sessionId": "s_9", "agent": "fake"})
    refused = w.actor.cli(["stop", item], agent)
    assert refused.exit == 1 and w.act(item)["state"] == "waiting"
    human = CommandCall(argv=[])
    assert w.actor.cli(["stop", item], human).exit == 0
    assert w.act(item)["state"] == "stopped"
    assert w.actor.cli([], human).text == "(no acts)"


async def test_the_switch_is_turned_only_by_the_human(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        assert await call(paths, "settings.acting", {}) == {"assistantActing": False}
        on = await call(paths, "settings.acting", {"on": True})
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        env = {"FAKE_SESSION_ID": daemon.store.get(sid).agent_session_id}
        with pytest.raises(RemoteError, match="never allowed for agent sessions"):
            await call(paths, "settings.acting", {"on": False, "env": env})
        still = await call(paths, "settings.acting", {})
    assert on == still == {"assistantActing": True}


@pytest.mark.parametrize(
    "change",
    [
        {"assistantActing": True},
        {"extensions": {"assistant": {"assistantActingMaxInRow": 20}}},
        {"extensions": {"assistant": {"assistantActingDelaySeconds": 5}}},
    ],
)
async def test_settings_set_refuses_an_agent_on_the_acting_settings(paths, adapter, change):
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        env = {"FAKE_SESSION_ID": daemon.store.get(sid).agent_session_id}
        with pytest.raises(RemoteError, match="never allowed for agent sessions"):
            await call(paths, "settings.set", {**change, "env": env})
        after = await call(paths, "settings.get", {})
        human = await call(paths, "settings.set", change)
    assert after["assistantActing"] is False
    assert after["extensions"]["assistant"]["assistantActingMaxInRow"] == 3
    assert after["extensions"]["assistant"]["assistantActingDelaySeconds"] == 15
    assert human != after


# -- end to end in a daemon ------------------------------------------------------------------


def _assistant(daemon):
    timers = daemon.extensions.current.loaded["assistant"].timers
    return next(fn.__self__ for _, fn in timers if fn.__name__ == "tick")


async def done(paths, item_id):
    """The item once its act is done: the sent reply is told first."""
    for _ in range(200):
        got = await item(paths, item_id)
        if (got.get("act") or {}).get("state") == "done":
            return got
        await asyncio.sleep(0.01)
    raise AssertionError(f"no done act on {item_id}")


async def test_an_act_is_a_turn_from_the_assistant_for_the_human(paths, adapter, drafter):
    paths.settings.write_text('{"assistantActing": true}')
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        end = {
            "sessionId": sid,
            "turnId": "t_1",
            "at": time.time() - 5,
            "items": [{"kind": "approval", "quote": "Shall I push?"}],
            "acting": ACT,
        }
        await call(paths, "ext.drafter.feed", end)
        await daemon.extensions.drain()
        adapter.created[0].hold_turn()
        actor = _assistant(daemon).actor
        actor.now = lambda: time.time() + 100
        actor.tick()
        await settled(paths, "t_1", "sent")
        got = await done(paths, "t_1")
        running = daemon.extension_turn(sid)
        acts = (await web(paths, "acts", {}))["acts"]
    assert adapter.created[0].prompts == ["Yes, push."]
    assert (running["sender"], running["hop"], running["origin"], running["rule"]) == (
        "the Assistant, for the human",
        1,
        ORIGIN_ACTING_RULE,
        "r_push",
    )
    assert got["act"]["state"] == "done"
    assert [(a["text"], a["rule"]) for a in acts] == [("Yes, push.", "r_push")]
