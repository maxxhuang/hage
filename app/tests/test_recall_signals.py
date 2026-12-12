"""Two cheap recall signals on each session row (#575): when the human last wrote to the session
(`youWroteAt`) and its git branch (`branch`).

Shapes measured 2026-11-16: claude 2.1.311 writes `gitBranch` on each record, and the value
follows a checkout in the session (`main`, then `build/566-569`); a detached HEAD is `"HEAD"`.
codex 0.167.1 writes `git: {commit_hash, branch}` in `session_meta`, once, at the start.
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import FakeAdapter, call, running_daemon

from hage.extensions.claude.transcripts import claude_branch
from hage.extensions.codex.transcripts import codex_branch
from hage.paths import Paths
from hage.store import Store


def turn(start: int, at: float | None, source: str = "human") -> dict:
    return {
        "start_offset": start,
        "end_offset": start + 10,
        "started_at": at,
        "ended_at": None if at is None else at + 1,
        "end_reason": "completed",
        "source": source,
    }


def test_you_wrote_is_the_newest_turn_the_human_started_typed_or_by_a_slash_command():
    store = Store.in_memory()
    store.save_turns("a", 1, {}, [turn(0, 10.0), turn(20, 30.0, "skill")], reset=False)
    store.save_turns(
        "b",
        1,
        {},
        [turn(0, 5.0), turn(20, 50.0, "scheduled"), turn(40, 60.0, "unknown")],
        reset=False,
    )
    store.save_turns("c", 1, {}, [turn(0, 70.0, "scheduled"), turn(20, None)], reset=False)
    assert store.last_written(120.0) == {"a": 30.0, "b": 5.0}


def test_a_turn_an_extension_started_is_not_the_human_writing():
    store = Store.in_memory()
    store.save_turns("a", 1, {}, [turn(0, 10.0), turn(20, 40.0)], reset=False)
    store.add_turn_origin("a", 15, 39.0, request_id="r1", extension="assistant", sender=None, hop=1)
    assert store.last_written(120.0) == {"a": 10.0}


def test_an_origin_claims_only_the_first_turn_after_it():
    store = Store.in_memory()
    store.save_turns("a", 1, {}, [turn(0, 10.0), turn(20, 40.0), turn(40, 90.0)], reset=False)
    store.add_turn_origin("a", 15, 39.0, request_id="r1", extension="assistant", sender=None, hop=1)
    store.end_turn_origin("a", "r1", 35)
    assert store.last_written(120.0) == {"a": 90.0}


def test_an_open_origin_far_from_the_turn_in_time_does_not_claim_it():
    store = Store.in_memory()
    store.save_turns("a", 1, {}, [turn(0, 10.0), turn(20, 900.0)], reset=False)
    store.add_turn_origin("a", 15, 39.0, request_id="r1", extension="assistant", sender=None, hop=1)
    assert store.last_written(120.0) == {"a": 900.0}


def claude_record(branch: str | None, kind: str = "assistant") -> dict:
    record = {"type": kind, "timestamp": "2026-11-16T01:00:00.000Z", "message": {"content": "x"}}
    if branch is not None:
        record["gitBranch"] = branch
    return record


def write_jsonl(path: Path, records: list[dict]) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def test_claude_branch_is_the_newest_record_s_and_follows_a_checkout(tmp_path):
    path = write_jsonl(
        tmp_path / "t.jsonl",
        [claude_record("main"), claude_record("build/566-569"), claude_record(None, "last-prompt")],
    )
    assert claude_branch(path, "a1") == "build/566-569"


def test_claude_detached_head_or_no_branch_is_none(tmp_path):
    assert (
        claude_branch(
            write_jsonl(tmp_path / "d.jsonl", [claude_record("main"), claude_record("HEAD")]), "a"
        )
        is None
    )
    assert claude_branch(write_jsonl(tmp_path / "n.jsonl", [claude_record("")]), "a") is None
    assert claude_branch(write_jsonl(tmp_path / "o.jsonl", [claude_record(None)]), "a") is None
    assert claude_branch(None, "a") is None
    assert claude_branch(str(tmp_path / "gone.jsonl"), "a") is None


def test_codex_branch_is_in_session_meta(tmp_path):
    meta = {
        "type": "session_meta",
        "payload": {"id": "c1", "git": {"commit_hash": "c4d1", "branch": "fx"}},
    }
    assert codex_branch(write_jsonl(tmp_path / "r.jsonl", [meta]), "c1") == "fx"
    bare = {"type": "session_meta", "payload": {"id": "c1"}}
    assert codex_branch(write_jsonl(tmp_path / "b.jsonl", [bare]), "c1") is None
    assert codex_branch(None, "c1") is None


class BranchAdapter(FakeAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def branch(self, transcript_path: str | None, agent_session_id: str | None) -> str | None:
        self.reads += 1
        return f"feat/{Path(transcript_path).name}" if transcript_path else None


async def test_each_row_has_its_branch_and_when_you_last_wrote(paths: Paths, tmp_path) -> None:
    adapter = BranchAdapter()
    transcript = tmp_path / "x.jsonl"
    transcript.write_text("{}\n")
    async with running_daemon(paths, adapter) as d:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        d.store.set_transcript(sid, str(transcript))
        d.store.save_turns(sid, 1, {}, [turn(0, 1700000000.0)], reset=False)
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        assert (row["branch"], row["youWroteAt"]) == ("feat/x.jsonl", 1700000000.0)
        reads = adapter.reads
        await call(paths, "session.list", {"tempCwd": "show"})
        assert adapter.reads == reads, "an unchanged transcript is not read again"
        transcript.write_text("{}\n{}\n")
        await call(paths, "session.list", {"tempCwd": "show"})
        assert adapter.reads == reads + 1


async def test_a_row_with_no_transcript_reader_or_turn_has_none(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
    assert (row["branch"], row["youWroteAt"]) == (None, None)
