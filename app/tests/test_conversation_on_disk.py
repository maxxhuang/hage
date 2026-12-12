"""Each agent tells if a session has a conversation on disk to resume (#407)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import adapter as claude
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp import adapter as omp
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi import adapter as pi
from hage.extensions.pi.adapter import PiAdapter

ID = "7ea5dda6-0000-4000-8000-000000000001"


def _write(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    return str(path)


@pytest.fixture
def roots(tmp_path, monkeypatch):
    for module in (claude, omp, pi):
        monkeypatch.setattr(module, "SESSIONS_ROOT", str(tmp_path / module.__name__))
    return tmp_path


def _cases(root: Path):
    return [
        (ClaudeAdapter(), root / "hage.extensions.claude.adapter" / "-work" / f"{ID}.jsonl"),
        (
            OmpAdapter(),
            root / "hage.extensions.omp.adapter" / "--work--" / f"2026-10-31_{ID}.jsonl",
        ),
        (PiAdapter(), root / "hage.extensions.pi.adapter" / "--work--" / f"2026-10-31_{ID}.jsonl"),
        (
            CodexAdapter(home=str(root / "codex")),
            root
            / "codex"
            / "sessions"
            / "2026"
            / "10"
            / "31"
            / f"rollout-2026-10-31T10-00-00-{ID}.jsonl",
        ),
    ]


def test_a_session_with_no_file_on_disk_has_no_conversation(roots):
    for adapter, _ in _cases(roots):
        assert adapter.has_conversation(ID, None) is False, adapter.agent_type


def test_a_bound_transcript_that_is_not_a_file_is_no_conversation(roots):
    for adapter, _ in _cases(roots):
        assert adapter.has_conversation(ID, str(roots / "gone.jsonl")) is False, adapter.agent_type


def test_the_file_is_found_by_the_id_before_the_row_binds_it(roots):
    """A created session's transcript path is bound only at the next sweep."""
    for adapter, path in _cases(roots):
        _write(path)
        assert adapter.has_conversation(ID, None) is True, adapter.agent_type


def test_a_bound_transcript_on_disk_is_a_conversation(roots):
    for adapter, _ in _cases(roots):
        bound = _write(roots / "bound" / adapter.agent_type / "t.jsonl")
        assert adapter.has_conversation(ID, bound) is True, adapter.agent_type


def test_agy_has_a_conversation_from_init_as_its_resume_before_a_prompt_works(tmp_path):
    """Measured agy 1.4.11, 2026-10-31: `--conversation <id>` resumes a never-prompted session."""
    assert AgyAdapter(home=str(tmp_path)).has_conversation(ID, None) is True


def test_omp_and_pi_reopen_in_a_pane_exactly_when_there_is_a_conversation(roots):
    """`resume_argv` asks `has_conversation`, so the pane reopen and `resumable` agree."""
    for adapter, path in _cases(roots)[1:3]:
        row = {"agentSessionId": ID, "transcript": None}
        assert adapter.resume_argv(row) is None, adapter.agent_type
        _write(path)
        assert adapter.resume_argv(row) is not None, adapter.agent_type


def test_one_walk_finds_what_the_lookup_by_id_finds(roots):
    """`conversation_ids` answers `has_conversation` for a list call (#543): the same file
    rule, also for an id that is only a tail of the file name."""
    asked = (ID, ID.split("-", 1)[1], ID[:8], "7ea5dda6")
    for adapter, path in _cases(roots):
        _write(path.parent / "notes.txt")
        for written in (False, True):
            if written:
                _write(path)
            found = adapter.conversation_ids()
            for wanted in asked:
                assert (wanted in found) is adapter.has_conversation(wanted, None), (
                    adapter.agent_type,
                    written,
                    wanted,
                )


async def test_session_list_says_the_same_resumable_with_or_without_a_transcript(
    roots, paths, monkeypatch
):
    projects = roots / "hage.extensions.claude.adapter" / "-work"
    bound, late, gone = (str(uuid.UUID(int=n)) for n in (1, 2, 3))
    adapter = ClaudeAdapter()
    monkeypatch.setattr(adapter, "probe", lambda: None)
    async with running_daemon(paths, None, adapters={"claude": adapter}) as d:
        for agent_session_id in (bound, late, gone):
            path = projects / f"{agent_session_id}.jsonl"
            d.store.adopt(
                session_id=f"s-{agent_session_id}",
                agent_type="claude",
                agent_session_id=agent_session_id,
                cwd="/work/billing-api",
                transcript_path=_write(path) if agent_session_id == bound else None,
                last_activity_at=1.0,
                discovered_at=1.0,
            )
        await call(paths, "session.list")
        _write(projects / f"{late}.jsonl")
        listed = (await call(paths, "session.list"))["sessions"]
    verdicts = {r["agentSessionId"]: (r["resumable"], r["notResumableReason"]) for r in listed}
    assert verdicts == {
        bound: (True, None),
        late: (True, None),
        gone: (False, "has nothing to resume: claude saved no conversation"),
    }


async def test_extension_sessions_walks_conversations_once_per_call(roots, paths, monkeypatch):
    projects = roots / "hage.extensions.claude.adapter" / "-work"
    present, late, gone = (str(uuid.UUID(int=n)) for n in (11, 12, 13))
    adapter = ClaudeAdapter()
    monkeypatch.setattr(adapter, "probe", lambda: None)
    walks = []
    lookup, index = adapter.transcript_for, adapter.conversation_ids

    def counted_lookup(session_id):
        walks.append("lookup")
        return lookup(session_id)

    def counted_index():
        walks.append("index")
        return index()

    monkeypatch.setattr(adapter, "transcript_for", counted_lookup)
    monkeypatch.setattr(adapter, "conversation_ids", counted_index)
    async with running_daemon(paths, None, adapters={"claude": adapter}) as d:
        for agent_session_id in (present, late, gone):
            d.store.adopt(
                session_id=f"s-{agent_session_id}",
                agent_type="claude",
                agent_session_id=agent_session_id,
                cwd=str(roots),
                transcript_path=None,
                last_activity_at=1.0,
                discovered_at=1.0,
            )
        _write(projects / f"{present}.jsonl")
        first = {r["id"]: r["resumable"] for r in d.extension_sessions(None)}
        assert first == {f"s-{present}": True, f"s-{late}": False, f"s-{gone}": False}
        assert walks == ["index"]
        (projects / f"{present}.jsonl").unlink()
        _write(projects / f"{late}.jsonl")
        second = {r["id"]: r["resumable"] for r in d.extension_sessions(None)}
        assert second == {f"s-{present}": False, f"s-{late}": True, f"s-{gone}": False}
        assert walks == ["index", "index"]
