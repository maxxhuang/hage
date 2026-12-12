"""Card G's trail (#574): the end lines of a session's last finished turns, on the row."""

from __future__ import annotations

from conftest import call, running_daemon
from test_activity_rpc import ended_session
from test_session_ask import AskModel
from test_whole_session_read import sid, until_done

from hage.inference import Inference
from hage.paths import Paths
from hage.store import Store


def turn(start: int, end: int | None, at: float) -> dict:
    return {
        "start_offset": start,
        "end_offset": end,
        "started_at": at,
        "ended_at": None if end is None else at + 1,
        "end_reason": None if end is None else "completed",
        "source": "human",
    }


def test_the_trail_is_the_newest_end_lines_oldest_first_and_says_when_a_turn_is_open():
    store = Store.in_memory()
    store.save_turns("a", 1, {}, [turn(o, o + 5, float(o)) for o in (0, 10, 20, 30)], reset=False)
    for o in (0, 10, 30):
        store.put_turn_text("a", o, o + 5, {"line": f"line {o}"})
    store.save_turns("b", 1, {}, [turn(0, 5, 1.0), turn(10, None, 2.0)], reset=False)
    store.put_turn_text("b", 0, 5, {"line": "did b"})
    store.save_turns("c", 1, {}, [turn(0, 5, 1.0)], reset=False)
    assert store.trails(2) == {
        "a": {
            "steps": [{"text": "line 10", "at": 11.0}, {"text": "line 30", "at": 31.0}],
            "open": False,
        },
        "b": {"steps": [{"text": "did b", "at": 2.0}], "open": True},
    }


async def test_the_session_row_has_the_trail(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter, inference=Inference(AskModel())) as d:
        session_id = await sid(paths, d)
        listed = await call(paths, "session.list")
        assert next(r for r in listed["sessions"] if r["sessionId"] == session_id)["trail"] is None
        await call(paths, "session.activity.read", {"sessionId": session_id})
        await until_done(d, session_id)
        listed = await call(paths, "session.list")
        trail = next(r for r in listed["sessions"] if r["sessionId"] == session_id)["trail"]
        assert [s["text"] for s in trail["steps"]] == ["did it", "did it"]
        assert trail["open"] is False
