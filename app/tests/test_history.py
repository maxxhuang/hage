"""Activity history entries: one per turn, quiet loops grouped, newest N oldest-first (#125)."""

from __future__ import annotations

from hage.history import entries, with_origins


def turn(start, source="human", prompt="p", end=None, line=None, request=None):
    return {
        "start_offset": start,
        "end_offset": end if end is not None else start + 50,
        "started_at": 1000.0 + start,
        "ended_at": 1000.0 + start + 50,
        "end_reason": "completed",
        "source": source,
        "prompt_key": prompt,
        "request": request,
        "line": line,
    }


def kinds(page):
    return [(e["kind"], e["startOffset"]) for e in page]


def test_the_newest_entries_come_oldest_first_with_a_count_of_older_ones():
    page, older = entries([turn(0), turn(100), turn(200), turn(300)], limit=3)
    assert kinds(page) == [("turn", 100), ("turn", 200), ("turn", 300)]
    assert older == 1


def test_before_pages_to_older_entries():
    page, older = entries([turn(0), turn(100), turn(200), turn(300)], limit=3, before=200)
    assert kinds(page) == [("turn", 0), ("turn", 100)]
    assert older == 0


def test_a_before_that_is_no_entry_start_keeps_the_turns_placed_before_it():
    refused = {**turn(-3, end=-4), "error": "boom", "journal": True}
    page, older = entries([turn(0), turn(100), turn(200), turn(300), refused], limit=9, before=150)
    assert kinds(page) == [("turn", 0), ("turn", 100)]
    assert older == 0


def test_consecutive_scheduled_turns_with_one_prompt_are_one_group_and_one_entry():
    rows = [
        turn(0),
        turn(100, "scheduled", "loop", line="checked CI"),
        turn(200, "scheduled", "loop", line="CI still red"),
        turn(300),
    ]
    page, older = entries(rows, limit=2)
    assert kinds(page) == [("group", 100), ("turn", 300)]
    group = page[0]
    assert group["count"] == 2 and group["members"] == [100, 200]
    assert group["from"] == 1100.0 and group["to"] == 1250.0
    assert group["line"] == "CI still red"
    assert older == 1


def test_a_different_prompt_or_a_turn_between_breaks_the_group():
    rows = [
        turn(0, "scheduled", "a"),
        turn(100, "scheduled", "b"),
        turn(200, "human"),
        turn(300, "scheduled", "b"),
    ]
    page, _ = entries(rows, limit=10)
    assert kinds(page) == [("turn", 0), ("turn", 100), ("turn", 200), ("turn", 300)]


def test_a_turn_entry_carries_its_text_its_end_and_whether_it_is_open():
    open_turn = {
        **turn(0, request="fix the cache"),
        "end_offset": None,
        "ended_at": None,
        "end_reason": None,
    }
    [entry], _ = entries([open_turn], limit=3)
    assert entry == {
        "kind": "turn",
        "startOffset": 0,
        "endOffset": None,
        "startedAt": 1000.0,
        "endedAt": None,
        "endReason": None,
        "source": "human",
        "ext": None,
        "sender": None,
        "hop": 0,
        "requestId": None,
        "origin": None,
        "rule": None,
        "open": True,
        "request": "fix the cache",
        "sessionAsk": None,
        "line": None,
    }


def test_a_start_an_extension_made_names_the_turn_between_its_start_and_end_offsets():
    """A prompt that never made a turn (its end is at its start) names no turn."""
    origin = {"extension": "agent-messages", "sender": "s_a", "hop": 1}
    rows = with_origins(
        [turn(0), turn(100), turn(200)],
        [
            {
                "transcript_offset": 60,
                "end_offset": 150,
                "at": 1100.0,
                "request_id": "r1",
                **origin,
            },
            {
                "transcript_offset": 160,
                "end_offset": 160,
                "at": 1160.0,
                "request_id": "r2",
                **origin,
            },
        ],
    )
    page, _ = entries(rows, limit=3)
    assert [(e["source"], e["sender"], e["requestId"]) for e in page] == [
        ("human", None, None),
        ("extension", "s_a", "r1"),
        ("human", None, None),
    ]


def test_a_start_with_no_end_offset_names_only_a_turn_near_it_in_time():
    """The daemon stopped before the turn ended: only the time is left to go by."""
    origin = {"extension": "agent-messages", "sender": "s_a", "hop": 1, "end_offset": None}
    rows = with_origins(
        [turn(0), turn(100), turn(200)],
        [
            {"transcript_offset": 60, "at": 1100.0, "request_id": "r1", **origin},
            {"transcript_offset": 150, "at": 1200.0 - 3600, "request_id": "r2", **origin},
        ],
    )
    page, _ = entries(rows, limit=3)
    assert [(e["source"], e["requestId"]) for e in page] == [
        ("human", None),
        ("extension", "r1"),
        ("human", None),
    ]


def test_hage_activity_says_who_sent_the_prompt_of_a_turn_an_extension_started(capsys):
    from hage.cli import _print_activity

    rows = with_origins(
        [turn(0)],
        [
            {
                "transcript_offset": 0,
                "end_offset": 50,
                "at": 1000.0,
                "request_id": "r1",
                "extension": "agent-messages",
                "sender": "s_a",
                "hop": 1,
            }
        ],
    )
    page, _ = entries(rows, limit=3)
    _print_activity({"entries": page, "olderUnread": 0, "inferring": False, "sessionId": "s_b"})
    assert "  (from s_a)" in capsys.readouterr().out.splitlines()[0]


def test_a_prompt_from_an_agent_session_is_a_session_turn_named_by_its_label(capsys):
    from hage.cli import _print_activity

    rows = with_origins(
        [turn(0)],
        [
            {
                "transcript_offset": 0,
                "end_offset": 50,
                "at": 1000.0,
                "request_id": "r1",
                "extension": "",
                "sender": "s_a",
                "hop": 2,
            }
        ],
    )
    page, _ = entries(rows, limit=3, label=lambda sid: f'session "{sid}-name"')
    assert (page[0]["source"], page[0]["sender"], page[0]["hop"]) == ("session", "s_a", 2)
    assert page[0]["senderLabel"] == 'session "s_a-name"'
    _print_activity({"entries": page, "olderUnread": 0, "inferring": False, "sessionId": "s_b"})
    assert '  (from session "s_a-name")' in capsys.readouterr().out.splitlines()[0]


def test_hage_activity_shows_the_session_ask_after_a_turn(capsys):
    from hage.cli import _print_activity

    page, _ = entries(
        [{**turn(0, request="add tests"), "session_ask": "fix the cache, add tests"}], limit=3
    )
    _print_activity({"entries": page, "olderUnread": 0, "inferring": False, "sessionId": "s_b"})
    lines = capsys.readouterr().out.splitlines()
    assert "  asked (inferred): add tests" in lines
    assert "  session ask (inferred): fix the cache, add tests" in lines
