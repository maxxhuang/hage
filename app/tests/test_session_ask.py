"""The Session ask (#576, ADR 0008): one more key in the Request call, kept on each turn, and
the newest one (or its fallback) on the session row."""

from __future__ import annotations

import json

from conftest import call, running_daemon
from test_activity_rpc import ended_session
from test_whole_session_read import sid, until_done

from hage.inference import REQUEST_SYSTEM, TURN_LINE_SYSTEM, Inference
from hage.paths import Paths
from hage.store import Store


class AskModel:
    """The session ask grows by one turn at each Request call, so each call shows what it read."""

    def __init__(self, session_ask: bool = True) -> None:
        self.session_ask = session_ask
        self.asked: list[str] = []

    def complete(self, system: str, user: str) -> str:
        if system == TURN_LINE_SYSTEM:
            return json.dumps({"line": "did it"})
        if system != REQUEST_SYSTEM:
            return "{}"
        self.asked.append(user)
        n = len(self.asked)
        reply = {"request": f"request {n}"}
        if self.session_ask:
            reply["session_ask"] = f"ask through turn {n}"
        return json.dumps(reply)


def _turns(store: Store, session_id: str, *offsets: int) -> None:
    """Human turns of 5 bytes, each at a start offset."""
    store.save_turns(
        session_id,
        1,
        {},
        [
            {
                "start_offset": o,
                "end_offset": o + 5,
                "started_at": 1.0,
                "ended_at": 2.0,
                "end_reason": "completed",
                "source": "human",
            }
            for o in offsets
        ],
        reset=False,
    )


async def row(paths: Paths, session_id: str) -> dict:
    listed = await call(paths, "session.list")
    return next(r for r in listed["sessions"] if r["sessionId"] == session_id)


async def test_each_request_call_reads_the_session_ask_of_the_turn_before(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=3)
    model = AskModel()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        assert model.asked == [
            "user: ask 0",
            "Session ask so far: ask through turn 1\n\nuser: ask 1",
            "Session ask so far: ask through turn 2\n\nuser: ask 2",
        ]
        assert [t["session_ask"] for t in d.store.turns(session_id)] == [
            "ask through turn 1",
            "ask through turn 2",
            "ask through turn 3",
        ]
        assert (await row(paths, session_id))["sessionAsk"] == {
            "text": "ask through turn 3",
            "from": "sessionAsk",
        }


async def test_with_no_session_ask_the_row_has_the_first_turn_s_request(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter, inference=Inference(AskModel(False))) as d:
        session_id = await sid(paths, d)
        assert (await row(paths, session_id))["sessionAsk"] is None
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        assert (await row(paths, session_id))["sessionAsk"] == {
            "text": "request 1",
            "from": "request",
        }


def test_the_newest_session_ask_wins_over_a_later_turn_with_none(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0, 10, 20)
    store.put_turn_text("s", 0, 5, {"request": "first", "session_ask": "a"})
    store.put_turn_text("s", 10, 15, {"request": "second", "session_ask": "b"})
    store.put_turn_text("s", 20, 25, {"request": None})
    assert store.session_asks() == {"s": {"text": "b", "from": "sessionAsk"}}


class ScriptedAskModel:
    """Each Request call gets the next reply: a handoff turn can answer "no request"."""

    def __init__(self, replies: list[dict[str, str]]) -> None:
        self.replies = replies
        self.asked: list[str] = []

    def complete(self, system: str, user: str) -> str:
        if system == TURN_LINE_SYSTEM:
            return json.dumps({"line": "did it"})
        if system != REQUEST_SYSTEM:
            return "{}"
        reply = self.replies[len(self.asked)]
        self.asked.append(user)
        return json.dumps(reply)


async def test_a_handoff_turn_keeps_no_session_ask_until_a_turn_names_the_work(
    paths: Paths, tmp_path
):
    adapter, _ = ended_session(tmp_path, turns=3)
    model = ScriptedAskModel(
        [
            {"request": "continue work from handoff.md", "session_ask": "no request"},
            {"request": "fix the cache key", "session_ask": "fix the cache key"},
            {"request": "run the tests", "session_ask": "fix the cache key; run tests"},
        ]
    )
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        assert [t["session_ask"] for t in d.store.turns(session_id)] == [
            None,
            "fix the cache key",
            "fix the cache key; run tests",
        ]
        assert (await row(paths, session_id))["sessionAsk"] == {
            "text": "fix the cache key; run tests",
            "from": "sessionAsk",
        }


async def test_a_handoff_only_request_is_no_fallback_for_the_session_ask(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    model = ScriptedAskModel(
        [
            {"request": "continue work from handoff.md", "session_ask": "no request"},
            {"request": "fix the cache key in prose.py", "session_ask": "no request"},
        ]
    )
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        assert (await row(paths, session_id))["sessionAsk"] == {
            "text": "fix the cache key in prose.py",
            "from": "request",
        }


def test_the_fallback_skips_a_first_request_that_only_points_to_a_handoff(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0, 10, 20)
    store.put_turn_text("s", 0, 5, {"request": "read handoff.md and continue"})
    store.put_turn_text("s", 10, 15, {"request": "fix the cache key in prose.py"})
    store.put_turn_text("s", 20, 25, {"request": "run the tests"})
    assert store.session_asks() == {
        "s": {"text": "fix the cache key in prose.py", "from": "request"}
    }


def test_a_session_whose_requests_all_point_to_a_handoff_falls_back_to_the_first_pointer(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0)
    pointer = "read handoff.md from session billing-fix and continue that work"
    store.put_turn_text("s", 0, 5, {"request": pointer})
    assert store.session_asks() == {"s": {"text": pointer, "from": "request"}}


def test_the_fallback_skips_a_request_the_model_marked_as_a_control_message(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0, 10, 20)
    store.put_turn_text("s", 0, 5, {"request": "confirm (yes) to proceed", "request_control": 1})
    store.put_turn_text(
        "s", 10, 15, {"request": "fix the cache key in prose.py", "request_control": 0}
    )
    store.put_turn_text("s", 20, 25, {"request": "run the tests"})
    assert store.session_asks() == {
        "s": {"text": "fix the cache key in prose.py", "from": "request"}
    }


def test_a_session_of_pointers_and_control_messages_falls_back_to_the_first_pointer(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0, 10)
    pointer = "read handoff.md from session billing-fix and continue that work"
    store.put_turn_text("s", 0, 5, {"request": pointer})
    store.put_turn_text("s", 10, 15, {"request": "confirm (yes) to proceed", "request_control": 1})
    assert store.session_asks() == {"s": {"text": pointer, "from": "request"}}


def test_the_handoff_source_is_the_first_pointer_before_a_turn(tmp_path):
    store = Store.open(tmp_path / "hage.db")
    _turns(store, "s", 0, 10, 20)
    pointer = "read handoff.md from session billing-fix and continue that work"
    store.put_turn_text("s", 0, 5, {"request": pointer})
    store.put_turn_text("s", 10, 15, {"request": "read handoff.md and continue"})
    store.put_turn_text("s", 20, 25, {"request": "fix the flaky DB test"})
    assert store.handoff_before("s", 20) == pointer
    assert store.handoff_before("s", 0) is None


async def test_a_handed_off_session_gives_its_pointer_as_the_source_of_its_work(
    paths: Paths, tmp_path
):
    adapter, _ = ended_session(tmp_path, turns=2)
    pointer = "read handoff.md from session billing-fix and continue that work"
    model = ScriptedAskModel(
        [
            {"request": pointer, "session_ask": "no request"},
            {
                "request": "fix the flaky DB test",
                "session_ask": "fix the flaky DB test (from billing-fix's handoff)",
            },
        ]
    )
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        assert model.asked[1].splitlines()[0] == f"Handed-off work: {pointer}"
        assert (await row(paths, session_id))["sessionAsk"] == {
            "text": "fix the flaky DB test (from billing-fix's handoff)",
            "from": "sessionAsk",
        }
