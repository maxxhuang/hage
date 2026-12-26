"""The Assistant's queue alone (#494, decided in #258): enter, rank, leave, seen, record."""

from __future__ import annotations

import json
import threading

import pytest

from hage.extensions.assistant.queue import ITEM, LooseEnd, Queue


class Memory:
    """The `hage.state` calls the queue uses. Values are JSON copies, as in the store."""

    def __init__(self) -> None:
        self.data: dict = {}

    def get(self, key, default=None):
        return json.loads(self.data[key]) if key in self.data else default

    def put(self, key, value):
        self.data[key] = json.dumps(value)

    def delete(self, key):
        self.data.pop(key, None)

    def items(self, prefix=""):
        return [(k, json.loads(v)) for k, v in sorted(self.data.items()) if k.startswith(prefix)]


class SpyMemory(Memory):
    """Also records the prefix of each `items` scan."""

    def __init__(self) -> None:
        super().__init__()
        self.scans: list[str] = []

    def items(self, prefix=""):
        self.scans.append(prefix)
        return super().items(prefix)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def q(clock):
    return Queue(Memory(), now=clock)


def end(sid="s_1", turn="t_1", at=100.0, kinds=("offer",), late=False, **more) -> LooseEnd:
    parts = [{"kind": k, "quote": f"the agent said {k}"} for k in kinds]
    return LooseEnd(sessionId=sid, turnId=turn, at=at, late=late, items=parts, **more)


def ask(ask_id="a_1", sid="s_1", at=100.0) -> dict:
    return {
        "askId": ask_id,
        "sessionId": sid,
        "toolCall": {"title": "Run tests?"},
        "options": [{"optionId": "allow_once", "name": "Yes", "kind": "allow_once"}],
        "createdAt": at,
        "state": "pending",
    }


def ids(q, **kw) -> list[str]:
    return [i["id"] for i in q.ranked(**kw)]


def full_scan(store, session_id=None) -> list[dict]:
    """The open items as `_open` read them before the index: every key, then the filter."""
    return [
        item
        for _, item in store.items(ITEM)
        if item["left"] is None and (session_id is None or item["sessionId"] == session_id)
    ]


def test_a_loose_end_takes_the_kind_of_its_most_blocking_item(q):
    q.add(end(kinds=("offer", "error", "action")))
    (item,) = q.ranked()
    assert (item["kind"], item["tier"], item["id"]) == ("error", 3, "t_1")
    assert [p["kind"] for p in item["items"]] == ["offer", "error", "action"]


def test_rank_is_tier_then_oldest_first(q):
    q.add(end(turn="offer-old", at=10, kinds=("offer",)))
    q.add(end(turn="action", at=50, kinds=("action",)))
    q.add(end(turn="approval-new", at=40, sid="s_2", kinds=("approval",)))
    q.add(end(turn="decision-old", at=30, sid="s_3", kinds=("decision",)))
    q.add_ask(ask(at=90))
    assert ids(q) == ["ask/a_1", "decision-old", "approval-new", "action", "offer-old"]


def test_the_top_loose_end_is_the_most_blocking_part_oldest_first_asks_aside(q):
    assert q.top_loose_end("s_1") is None
    q.add_ask(ask(at=10))
    assert q.top_loose_end("s_1") is None
    q.add(end(turn="result", at=5, kinds=("result",)))
    assert q.top_loose_end("s_1") == {
        "kind": "result",
        "quote": "the agent said result",
        "red": False,
        "tier": 6,
    }
    q.add(end(turn="new", at=60, kinds=("offer", "action")))
    q.add(end(turn="old", at=50, kinds=("action",)))
    q.add(end(turn="other", at=1, sid="s_2", kinds=("decision",)))
    assert q.top_loose_end("s_1") == {
        "kind": "action",
        "quote": "the agent said action",
        "red": True,
        "tier": 4,
    }
    q.add(end(turn="worse", at=70, kinds=("offer", "error")))
    assert q.top_loose_end("s_1") == {
        "kind": "error",
        "quote": "the agent said error",
        "red": True,
        "tier": 3,
    }


def test_the_open_kinds_are_every_kind_of_the_open_loose_ends_by_tier_asks_aside(q):
    assert q.open_kinds("s_1") == []
    q.add_ask(ask(at=10))
    q.add(end(turn="old", at=50, kinds=("offer", "result")))
    q.add(end(turn="new", at=60, kinds=("offer", "decision")))
    q.add(end(turn="other", at=1, sid="s_2", kinds=("error",)))
    assert q.open_kinds("s_1") == ["decision", "offer", "result"]
    q.dismiss_session("s_1")
    assert q.open_kinds("s_1") == []


def test_an_offer_or_a_result_is_not_red(q):
    q.add(end(turn="result", at=5, kinds=("result",)))
    q.add(end(turn="offer", at=9, kinds=("offer",)))
    assert q.top_loose_end("s_1") == {
        "kind": "offer",
        "quote": "the agent said offer",
        "red": False,
        "tier": 5,
    }


def test_a_late_item_ranks_at_its_real_turn_end_time(q):
    q.add(end(turn="now", at=500, kinds=("action",)))
    q.add(end(turn="while-down", at=200, kinds=("action",), late=True, sid="s_2"))
    assert ids(q) == ["while-down", "now"]


def test_an_item_enters_once_for_its_turn(q):
    assert q.add(end())
    assert q.add(end(kinds=("error",))) == []
    assert q.ranked()[0]["kind"] == "offer"


def test_a_turn_told_again_with_more_text_replaces_its_open_item(q):
    q.add(end(tail="Want me"))
    changes = q.add(end(kinds=("decision",), tail="Want me to file it, or A or B?"))
    assert [(c["itemId"], c["change"]) for c in changes] == [("t_1", "came")]
    (item,) = q.ranked()
    assert (item["kind"], item["tail"]) == ("decision", "Want me to file it, or A or B?")


def test_a_replaced_item_comes_once_in_the_record_and_is_unseen_again(q):
    q.add(end(tail="Want me"))
    q.seen(item_id="t_1")
    q.add(end(kinds=("decision",), tail="Want me to file it, or A or B?"))
    assert [r["event"] for r in q.record()] == ["came", "seen", "replaced"]
    (item,) = q.ranked()
    assert item["seenAt"] is None
    assert q.unseen_sessions() == {"s_1"}


def test_a_turn_that_finds_nothing_takes_out_only_an_item_with_other_text(q):
    q.add(end(tail="Want me to file it?"))
    assert q.found_nothing("t_1", "Want me to file it?") == []
    changes = q.found_nothing("t_1", "Done.")
    assert [(c["change"], c["why"]) for c in changes] == [("left", "superseded")]
    assert ids(q) == []


def test_a_turn_told_again_does_not_bring_back_an_item_that_left(q):
    q.add(end(tail="Want me"))
    q.dismiss("t_1")
    assert q.add(end(tail="Want me to file it?")) == []
    assert ids(q) == []


def test_a_new_turn_supersedes_the_loose_ends_of_its_session_only(q):
    q.add(end(turn="t_1", sid="s_1"))
    q.add(end(turn="t_2", sid="s_2"))
    q.add_ask(ask(sid="s_1"))
    changes = q.supersede("s_1", at=300)
    assert [(c["itemId"], c["change"], c["why"]) for c in changes] == [
        ("t_1", "left", "superseded")
    ]
    assert ids(q) == ["ask/a_1", "t_2"]
    assert q.get("t_1")["left"] == {"why": "superseded", "at": 1000.0, "how": None}


def test_a_loose_end_found_after_its_session_started_a_new_turn_never_enters(q):
    q.supersede("s_1", at=300)
    assert q.add(end(at=200)) == []
    assert ids(q) == [] and q.get("t_1")["left"]["why"] == "superseded"
    q.add(end(turn="t_2", at=400))
    assert ids(q) == ["t_2"]


def test_a_stop_heard_after_the_next_turn_started_takes_only_the_turn_it_cut(q, clock):
    q.supersede("s_1", at=100)
    clock.t = 300.0
    q.gone("s_1", "stopped", at=150.0)
    assert q.add(end(turn="t_cut", at=140)) == []
    assert q.get("t_cut")["left"]["how"] == "stopped"
    q.supersede("s_1", at=200)
    q.add(end(turn="t_next", at=250))
    assert ids(q) == ["t_next"]


def test_a_dismissed_item_does_not_come_back_for_that_turn(q):
    q.add(end())
    q.dismiss("t_1")
    q.add(end())
    assert ids(q) == [] and q.get("t_1")["left"]["why"] == "dismissed"


def test_an_ask_cannot_be_dismissed_and_leaves_only_when_it_closes(q):
    q.add_ask(ask())
    with pytest.raises(ValueError, match="ask"):
        q.dismiss("ask/a_1")
    q.supersede("s_1", at=999)
    assert ids(q) == ["ask/a_1"]
    q.close_ask("a_1", "answered")
    assert ids(q) == [] and q.get("ask/a_1")["left"]["how"] == "answered"


@pytest.mark.parametrize("why", ["forgotten", "archived"])
def test_a_session_gone_takes_its_items_asks_too(q, why):
    q.add(end())
    q.add_ask(ask())
    q.add(end(turn="t_9", sid="s_9"))
    q.gone("s_1", why)
    assert ids(q) == ["t_9"]
    assert q.get("t_1")["left"]["why"] == q.get("ask/a_1")["left"]["why"] == "gone"
    assert q.get("t_1")["left"]["how"] == why


def test_an_unknown_item_is_an_error(q):
    with pytest.raises(LookupError):
        q.dismiss("t_nothing")
    with pytest.raises(LookupError):
        q.seen(item_id="t_nothing")


def test_seen_items_stay_dimmed_and_the_session_is_unseen_until_then(q):
    q.add(end(turn="t_1", kinds=("offer",)))
    q.add(end(turn="t_2", sid="s_2"))
    q.add_ask(ask(sid="s_3"))
    assert q.unseen_sessions() == {"s_1", "s_2"}
    q.seen(item_id="t_1")
    assert q.unseen_sessions() == {"s_2"}
    assert ids(q) == ["ask/a_1", "t_1", "t_2"] and q.get("t_1")["seenAt"] == 1000.0


def test_opening_a_session_sees_what_ended_before_it(q, clock):
    q.add(end(turn="t_1", at=900))
    q.add(end(turn="t_2", at=1500))
    q.seen(session_id="s_1")
    assert q.get("t_1")["seenAt"] == 1000.0 and q.get("t_2")["seenAt"] is None
    assert q.unseen_sessions() == {"s_1"}


def test_marks_follow_open_items_and_keep_only_the_read_result_until_the_next_turn(q):
    q.add_ask(ask())
    q.add(end(turn="offer", kinds=("offer", "decision")))
    q.add(end(turn="result", kinds=("result",)))
    assert q.marks("s_1") == [
        {
            "turnId": "offer",
            "parts": [
                {"kind": "offer", "quote": "the agent said offer"},
                {"kind": "decision", "quote": "the agent said decision"},
            ],
        },
        {"turnId": "result", "parts": [{"kind": "result", "quote": "the agent said result"}]},
    ]
    q.seen(session_id="s_1")
    q.dismiss("offer")
    assert [m["turnId"] for m in q.marks("s_1")] == ["result"]
    assert q.marks("s_2") == []
    q.supersede("s_1", at=200)
    assert q.marks("s_1") == []


def test_the_record_says_what_came_and_why_each_item_left(q, clock):
    q.add(end(turn="t_1"))
    q.add(end(turn="t_2", sid="s_2"))
    q.add_ask(ask())
    clock.t += 1
    q.seen(item_id="t_1")
    q.dismiss("t_1")
    q.supersede("s_2", at=500)
    q.close_ask("a_1", "cancelled")
    events = [(r["event"], r["itemId"]) for r in q.record()]
    assert events == [
        ("came", "t_1"),
        ("came", "t_2"),
        ("came", "ask/a_1"),
        ("seen", "t_1"),
        ("dismissed", "t_1"),
        ("superseded", "t_2"),
        ("closed", "ask/a_1"),
    ]
    assert [r["event"] for r in q.record(since=1000.5)] == [
        "seen",
        "dismissed",
        "superseded",
        "closed",
    ]


def test_the_record_and_the_left_items_are_kept_for_the_record_days(q, clock):
    q.add(end(turn="t_old"))
    q.dismiss("t_old")
    q.add(end(turn="t_open", sid="s_2"))
    clock.t += 3 * 86400
    q.add(end(turn="t_new", sid="s_3", at=200))
    q.prune(days=2)
    assert [r["itemId"] for r in q.record()] == ["t_new"]
    assert q.get("t_old") is None
    assert ids(q) == ["t_open", "t_new"]


def test_the_queue_survives_a_new_queue_over_the_same_store(clock):
    store = Memory()
    first = Queue(store, now=clock)
    first.add(end())
    first.seen(item_id="t_1")
    first.supersede("s_2", at=700)
    again = Queue(store, now=clock)
    assert ids(again) == ["t_1"] and again.get("t_1")["seenAt"] == 1000.0
    assert again.add(end(sid="s_2", turn="t_2", at=600)) == []


def test_late_items_make_one_summary_once_they_stop_coming(q, clock):
    q.add(end(turn="t_1", late=True))
    q.add(end(turn="t_2", late=True, sid="s_2"))
    q.add(end(turn="t_3"))
    assert q.late_summary(quiet=3) is None
    clock.t += 3
    assert q.late_summary(quiet=3) == {"count": 2, "items": ["t_1", "t_2"]}
    assert q.late_summary(quiet=3) is None
    assert [r["event"] for r in q.record()][-1] == "late"


def test_open_items_match_a_full_scan_across_add_leave_reopen_and_restart(q, clock):
    def same(queue):
        for sid in (None, "s_1", "s_2", "s_9"):
            assert queue._open(sid) == full_scan(queue.state, sid)
        assert queue.open_asks() == [i["askId"] for i in full_scan(queue.state) if i["askId"]]
        assert queue.unseen_sessions() == {
            i["sessionId"]
            for i in full_scan(queue.state)
            if i["askId"] is None and i["seenAt"] is None
        }

    q.add(end(turn="a", at=100))
    q.add(end(turn="b", at=110, sid="s_2", kinds=("error",)))
    q.add_ask(ask(at=120))
    same(q)
    q.add(end(turn="a", at=100, tail="told again with more text"))
    same(q)
    q.add(end(turn="r", at=105, kinds=("result",)))
    q.seen(session_id="s_1")
    same(q)
    q.supersede("s_1", at=102)
    same(q)
    q.dismiss("b")
    q.close_ask("a_1", "cancelled")
    same(q)
    q.add(end(turn="b", at=110, sid="s_2", kinds=("error",)))
    q.add(end(turn="c", at=130, sid="s_3"))
    q.found_nothing("c", "retold with no part")
    same(q)
    restarted = Queue(q.state, now=clock)
    same(restarted)
    restarted.add(end(turn="d", at=140, sid="s_9"))
    restarted.dismiss_session("s_9")
    same(restarted)


def test_open_reads_no_key_range_once_the_index_is_loaded(clock):
    store = SpyMemory()
    q = Queue(store, now=clock)
    q.add(end(turn="a"))
    q.add(end(turn="b", sid="s_2"))
    q._open()
    store.scans.clear()
    for _ in range(3):
        q._open()
        q._open("s_1")
    q.add(end(turn="c", sid="s_1", at=300))
    q.dismiss("a")
    q.seen(session_id="s_2")
    got = q._open("s_2")
    assert ITEM not in store.scans
    assert got == full_scan(store, "s_2")


def test_the_index_loads_from_the_store_once_after_a_restart(clock):
    store = SpyMemory()
    Queue(store, now=clock).add(end(turn="a"))
    store.scans.clear()
    restarted = Queue(store, now=clock)
    assert ids(restarted) == ["a"]
    restarted._open("s_1")
    restarted.ranked()
    assert store.scans.count(ITEM) == 1


def test_open_hands_out_copies_that_a_caller_can_change_and_put_back(q):
    q.add(end(turn="a", kinds=("offer", "error")))
    q.add_ask(ask())
    item = next(i for i in q._open() if i["id"] == "a")
    item["items"][0]["kind"] = "result"
    item["tail"] = "changed by a caller"
    assert q._open() == full_scan(q.state)
    item["left"] = {"why": "dismissed", "at": 0.0, "how": None}
    q._put(item)
    assert q._open() == full_scan(q.state)
    assert ids(q) == ["ask/a_1"]


def test_a_reader_that_sees_the_refused_item_also_sees_its_record_row():
    q = Queue(Memory(), now=lambda: 100.0)
    q.add(end())
    gap, done = threading.Event(), threading.Event()
    index_open = q._index_open

    def held(item):
        index_open(item)
        if item.get("refused"):
            gap.set()
            done.wait(0.5)

    q._index_open = held
    writer = threading.Thread(target=q.replied, args=("t_1", "Take the first.", {"refused": "ask"}))
    writer.start()
    assert gap.wait(2)
    seen = q.get("t_1")["refused"]["why"]
    rows = [r["how"] for r in q.record() if r["event"] == "refused"]
    done.set()
    writer.join()
    assert (seen, rows) == ("ask", ["ask"])
