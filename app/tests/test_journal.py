"""The session journal: what hage saw of a session it drives, kept on disk (#181, decided in #179).

Every entry has a `seq`; a view holds its own cursor. At a turn end the turn's chunks are merged,
and above the limit the oldest whole turns are dropped.
"""

from __future__ import annotations

import threading
from pathlib import Path

from hage.journal import Journal


def chunk(text: str, kind: str = "agent_message_chunk") -> dict:
    return {
        "sessionId": "agent-1",
        "update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}},
    }


def started(request_id: str, prompt: str = "hi") -> dict:
    return {
        "sessionId": "s1",
        "update": {
            "sessionUpdate": "turn_started",
            "requestId": request_id,
            "from": "cli",
            "prompt": prompt,
        },
    }


def ended(request_id: str, reason: str = "end_turn") -> dict:
    return {
        "sessionId": "s1",
        "update": {"sessionUpdate": "turn_ended", "requestId": request_id, "stopReason": reason},
    }


def kinds(entries: list[dict]) -> list[str]:
    return [e["update"]["sessionUpdate"] for e in entries]


def texts(entries: list[dict]) -> list[str]:
    return [e["update"]["content"]["text"] for e in entries if "content" in e["update"]]


def test_a_later_journal_replays_from_the_cursor_a_view_holds(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.begin("s1", transcript_size=None)
    seqs = [journal.append("s1", chunk(t))["seq"] for t in ("a", "b", "c")]
    assert seqs == sorted(seqs) and len(set(seqs)) == 3

    after_restart = Journal(tmp_path)
    replay = after_restart.read("s1", since=seqs[0])
    assert texts(replay.entries) == ["b", "c"]
    assert after_restart.append("s1", chunk("d"))["seq"] > seqs[-1]


def test_a_turn_the_daemon_left_open_ends_with_an_unknown_outcome_once(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.begin("s1", transcript_size=None)
    journal.append("s1", started("r1"))
    journal.append("s1", chunk("half"))

    after_crash = Journal(tmp_path)
    after_crash.end_open_turns()
    after_crash.end_open_turns()

    last = after_crash.read("s1").entries[-1]["update"]
    assert last == {"sessionUpdate": "turn_ended", "requestId": "r1", "outcome": "unknown"}
    assert kinds(after_crash.read("s1").entries).count("turn_ended") == 1


def test_a_turn_ends_once_even_when_the_exit_ended_it_first(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.begin("s1", transcript_size=None)
    journal.append("s1", started("r1"))
    journal.end_open_turns("s1")
    journal.append("s1", ended("r1"))

    assert kinds(journal.read("s1").entries) == ["turn_started", "turn_ended"]


def test_a_turn_end_merges_the_turns_consecutive_chunks_of_one_kind(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.begin("s1", transcript_size=None)
    journal.append("s1", chunk("before"))
    journal.append("s1", started("r1"))
    for update in (
        chunk("Hel"),
        chunk("lo"),
        chunk("think", "agent_thought_chunk"),
        chunk("ing", "agent_thought_chunk"),
        chunk("!"),
    ):
        journal.append("s1", update)
    last_chunk = journal.read("s1").entries[-1]["seq"]
    journal.append("s1", ended("r1"))

    entries = Journal(tmp_path).read("s1").entries
    assert kinds(entries) == [
        "agent_message_chunk",
        "turn_started",
        "agent_message_chunk",
        "agent_thought_chunk",
        "agent_message_chunk",
        "turn_ended",
    ]
    assert texts(entries) == ["before", "Hello", "thinking", "!"]
    assert entries[4]["seq"] == last_chunk


def test_above_the_limit_the_oldest_whole_turns_go_and_the_transcript_covers_them(
    tmp_path: Path,
) -> None:
    journal = Journal(tmp_path, limit_bytes=lambda: 900)
    journal.begin("s1", transcript_size=None)
    for n, size in enumerate((100, 2000, 5000)):
        journal.append("s1", started(f"r{n}"), transcript_size=size)
        journal.append("s1", chunk("x" * 200))
        journal.append("s1", ended(f"r{n}"))

    replay = Journal(tmp_path).read("s1")
    requests = [
        e["update"]["requestId"]
        for e in replay.entries
        if e["update"]["sessionUpdate"] == "turn_started"
    ]
    assert requests == ["r2"]
    assert replay.transcript_size == 5000


def test_a_turn_bigger_than_the_limit_stays_and_no_limit_keeps_all(tmp_path: Path) -> None:
    tight = Journal(tmp_path / "tight", limit_bytes=lambda: 10)
    unlimited = Journal(tmp_path / "all", limit_bytes=lambda: 0)
    for journal in (tight, unlimited):
        journal.begin("s1", transcript_size=None)
        for n in range(3):
            journal.append("s1", started(f"r{n}"), transcript_size=None)
            journal.append("s1", ended(f"r{n}"))
    assert kinds(tight.read("s1").entries) == ["turn_started", "turn_ended"]
    assert len(unlimited.read("s1").entries) == 6


def test_a_forgotten_session_has_no_journal_and_a_new_one_starts_at_one(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.begin("s1", transcript_size=None)
    journal.append("s1", started("r1"))
    journal.forget("s1")

    assert not journal.exists("s1")
    assert journal.read("s1").entries == []
    journal.begin("s1", transcript_size=None)
    assert journal.append("s1", chunk("a"))["seq"] == 1
    journal.append("s1", ended("r1"))
    assert kinds(journal.read("s1").entries) == ["agent_message_chunk"]


def test_a_turn_started_while_another_thread_reads_the_open_turns_stays_open(
    tmp_path: Path,
) -> None:
    Journal(tmp_path).begin("s1", transcript_size=None)
    journal = Journal(tmp_path)
    real_load = journal._load
    loaded, appended = threading.Event(), threading.Event()

    def load(session_id: str):
        found = real_load(session_id)
        if threading.current_thread() is not threading.main_thread():
            loaded.set()
            appended.wait(5)
        return found

    journal._load = load
    reader = threading.Thread(target=journal.open_turns, args=("s1",))
    reader.start()
    loaded.wait(5)
    journal.append("s1", started("r1"))
    appended.set()
    reader.join(5)

    assert journal.open_turns("s1") == ["r1"]
