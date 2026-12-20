"""The subagent readers' caches (#218, #225): a main transcript is read again only from where
the last read stopped, and `session.list` gives each session's subagents only when asked."""

from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.adapters import subagent_steps
from hage.adapters.subagent_steps import Folded, by_stat
from hage.extensions.claude import subagents as claude_subagents


def lines(*records: dict) -> str:
    return "".join(json.dumps(r) + "\n" for r in records)


def fold_counting() -> tuple[Folded, list[dict]]:
    seen: list[dict] = []

    def take(record: dict, into: list) -> None:
        seen.append(record)
        into.append(record["n"])

    return Folded(list, take), seen


def test_a_fold_reads_only_the_records_written_since_its_last_read(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}, {"n": 2}))
    fold, seen = fold_counting()
    assert fold.read(main) == [1, 2]
    with main.open("a") as f:
        f.write(lines({"n": 3}))
    assert fold.read(main) == [1, 2, 3]
    assert [r["n"] for r in seen] == [1, 2, 3]


def test_an_unchanged_file_is_not_read_again(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}))
    fold, seen = fold_counting()
    fold.read(main)
    fold.read(main)
    assert len(seen) == 1


def test_a_line_still_being_written_waits_for_its_end(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}) + '{"n": ')
    fold, _ = fold_counting()
    assert fold.read(main) == [1]
    with main.open("a") as f:
        f.write("2}\n")
    assert fold.read(main) == [1, 2]


def test_a_file_that_shrank_or_changed_before_the_offset_is_read_from_the_start(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}, {"n": 2}, {"n": 3}))
    fold, _ = fold_counting()
    fold.read(main)
    main.write_text(lines({"n": 1}, {"n": 3}))
    assert fold.read(main) == [1, 3]
    # A rewrite that keeps the size growing (omp rewrites its whole file during a turn).
    main.write_text(lines({"n": 7}, {"n": 8}, {"n": 9}))
    assert fold.read(main) == [7, 8, 9]


def test_a_new_fold_reads_the_whole_file_as_after_a_daemon_restart(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}, {"n": 2}))
    fold_counting()[0].read(main)
    fold, seen = fold_counting()
    assert fold.read(main) == [1, 2] and len(seen) == 2


def test_a_missing_file_folds_to_the_start_value(tmp_path):
    fold, _ = fold_counting()
    assert fold.read(tmp_path / "gone.jsonl") == []


def test_two_transcripts_fold_at_the_same_time(tmp_path):
    first, second = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    first.write_text(lines({"n": 1}))
    second.write_text(lines({"n": 2}))
    both_inside = threading.Barrier(2, timeout=5)

    def take(record: dict, into: list) -> None:
        both_inside.wait()
        into.append(record["n"])

    fold = Folded(list, take)
    with ThreadPoolExecutor(2) as pool:
        reads = [pool.submit(fold.read, path) for path in (first, second)]
        assert [r.result() for r in reads] == [[1], [2]]


def test_one_transcript_read_by_two_threads_is_folded_once(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(lines({"n": 1}))
    seen: list[dict] = []
    # Without a lock for the path, both reads meet here and the record is folded twice.
    both_inside = threading.Barrier(2, timeout=0.5)

    def take(record: dict, into: list) -> None:
        try:
            both_inside.wait()
        except threading.BrokenBarrierError:
            pass
        seen.append(record)
        into.append(record["n"])

    fold = Folded(list, take)
    with ThreadPoolExecutor(2) as pool:
        reads = [pool.submit(fold.read, main) for _ in range(2)]
        assert [r.result() for r in reads] == [[1], [1]]
    assert len(seen) == 1


def test_by_stat_reads_again_only_after_the_file_changed(tmp_path):
    own = tmp_path / "agent.jsonl"
    own.write_text("a\n")
    reads: list[str] = []
    read = by_stat(lambda p: reads.append(p.read_text()) or len(reads))
    assert read(own) == read(own) == 1
    own.write_text("a\nb\n")
    os.utime(own, ns=(1, 2))
    assert read(own) == 2


def test_by_stat_keeps_a_bounded_number_of_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(subagent_steps, "STAT_CACHE_LIMIT", 2)
    files = [tmp_path / f"agent-{i}.json" for i in range(3)]
    for f in files:
        f.write_text("{}")
    reads: list[str] = []
    read = by_stat(lambda p: reads.append(p.name))
    for f in files:
        read(f)
    read(files[2])
    read(files[0])
    assert reads == ["agent-0.json", "agent-1.json", "agent-2.json", "agent-0.json"]


def test_a_claude_meta_a_caller_changed_is_not_what_the_next_read_gives(tmp_path):
    meta = tmp_path / "agent-a1.meta.json"
    meta.write_text(json.dumps({"description": "scout", "requestShape": {"model": "m"}}))
    first = claude_subagents._meta(meta)
    first["description"] = "changed"
    first["requestShape"]["model"] = "other"
    assert claude_subagents._meta(meta) == {
        "description": "scout",
        "requestShape": {"model": "m"},
    }


# -- session.list ----------------------------------------------------------------------


class Counting(FakeAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def subagents(self, transcript_path, agent_session_id=None):
        self.reads += 1
        return [dict(s) for s in self.subagent_list or []]


async def listed(paths, **params) -> dict:
    (row,) = (await call(paths, "session.list", {"tempCwd": "show", **params}))["sessions"]
    return row


@pytest.fixture
def counting() -> Counting:
    adapter = Counting()
    adapter.subagent_list = [{"id": "a1", "state": "running", "lastAt": 5.0}]
    return adapter


async def test_the_list_gives_subagents_only_when_asked(paths, counting):
    async with running_daemon(paths, counting):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        plain = await listed(paths)
        asked = await listed(paths, subagents=True)
    assert "subagents" not in plain and counting.reads == 1
    assert asked["subagents"] == [{"id": "a1", "state": "running", "lastAt": 5.0}]
    assert "turnStartedAt" in asked


async def test_a_live_session_is_read_on_every_list(paths, counting):
    async with running_daemon(paths, counting):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        await listed(paths, subagents=True)
        await listed(paths, subagents=True)
    assert counting.reads == 2


async def test_a_session_that_is_not_alive_keeps_its_last_result_until_its_transcript_changes(
    paths, counting, tmp_path
):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    async with running_daemon(paths, counting) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        d.store.set_transcript(sid, str(transcript))
        await call(paths, "session.stop", {"sessionId": sid})
        first = await listed(paths, subagents=True)
        await listed(paths, subagents=True)
        assert counting.reads == 1
        with transcript.open("a") as f:
            f.write("{}\n")
        await listed(paths, subagents=True)
        assert counting.reads == 2
    assert first["subagents"] == [{"id": "a1", "state": "ended", "lastAt": 5.0, "endedAt": 5.0}]


async def test_after_a_daemon_restart_the_first_list_reads_again(paths, counting, tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    async with running_daemon(paths, counting) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        d.store.set_transcript(sid, str(transcript))
        await call(paths, "session.stop", {"sessionId": sid})
        await listed(paths, subagents=True)
    async with running_daemon(paths, counting):
        await listed(paths, subagents=True)
    assert counting.reads == 2


async def test_the_turn_start_is_the_newest_turn_hage_runs(paths, counting):
    async with running_daemon(paths, counting) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        d.live[sid].turns[object()] = 1234.5
        row = await listed(paths, subagents=True)
    assert row["turnStartedAt"] == 1234.5


async def test_the_sweep_sees_a_background_subagent_end_but_not_its_steps(paths, counting):
    async with running_daemon(paths, counting) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        world = lambda: d._world_of([d.store.get(sid)])  # noqa: E731
        counting.subagent_list = [{"id": "a1", "state": "running", "background": True}]
        unlisted = world()
        await listed(paths, subagents=True)
        running = world()
        counting.subagent_list = [{**counting.subagent_list[0], "lastStep": "Read(x)"}]
        stepped = world()
        counting.subagent_list = [{"id": "a1", "state": "done", "background": True}]
        done = world()
        after = world()
    assert unlisted == done == after != running == stepped
