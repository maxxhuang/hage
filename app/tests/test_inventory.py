"""Read-only, all-date disk inventory and bounded, verbatim labels."""

from __future__ import annotations

import builtins
import json
import os
import sqlite3
from pathlib import Path

import pytest

from hage.adapters.base import Discovered
from hage.adapters.files import FileSource
from hage.adapters.pi_family import omp_identity
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import adapter as claude
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp import adapter as omp
from hage.extensions.pi import adapter as pi

AGENTS = ("claude", "omp", "pi", "agy", "codex")
PROMPT = "Fix the failing test"
PARENT = "00000000-0000-4000-8000-000000000001"


def write(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    return path


def adapter_for(agent, home, monkeypatch):
    if agent == "agy":
        return AgyAdapter(home=str(home))
    if agent == "codex":
        return CodexAdapter(home=str(home))
    module = {"claude": claude, "omp": omp, "pi": pi}[agent]
    monkeypatch.setattr(module, "SESSIONS_ROOT", str(home / "sessions"))
    return {"claude": claude.ClaudeAdapter, "omp": omp.OmpAdapter, "pi": pi.PiAdapter}[agent]()


def session(agent, home, session_id, *, child=False, prompt=PROMPT, parent_id=PARENT):
    if agent == "agy":
        path = home / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
        records = [
            {
                "type": "SYSTEM_MESSAGE" if child else "USER_INPUT",
                "source": "SYSTEM" if child else "USER_EXPLICIT",
                "content": (
                    f"[Message] timestamp=2026-01-01T00:00:00Z sender={parent_id} content=Work"
                    if child
                    else f"<USER_REQUEST>{prompt}</USER_REQUEST>"
                ),
                "created_at": "2050-01-01T00:00:00Z",
            }
        ]
    elif agent == "codex":
        path = home / "sessions" / "2001" / "01" / "01" / f"rollout-{session_id}.jsonl"
        records = [
            {
                "type": "session_meta",
                "payload": {
                    "id": session_id,
                    "cwd": "/work/example",
                    "source": {"subagent": {"thread_spawn": {"parent_thread_id": parent_id}}}
                    if child
                    else "cli",
                },
            },
            {
                "type": "response_item",
                "timestamp": "2050-01-01T00:00:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": prompt}],
                },
            },
        ]
    elif agent == "claude":
        path = home / "sessions" / "project" / f"{session_id}.jsonl"
        if child:
            path = home / "sessions" / "project" / PARENT / "subagents" / "agent-child.jsonl"
        records = [
            {
                "type": "user",
                "sessionId": session_id,
                "cwd": "/work/example",
                "timestamp": "2050-01-01T00:00:00Z",
                "message": {"role": "user", "content": prompt},
                "origin": {"kind": "human"},
            }
        ]
    else:
        path = home / "sessions" / "project" / f"{session_id}.jsonl"
        if child:
            path = home / "sessions" / "project" / "subagents" / f"{session_id}.jsonl"
        records = [
            {"type": "session", "id": session_id, "cwd": "/work/example"},
            {
                "type": "message",
                "timestamp": "2050-01-01T00:00:00Z",
                "message": {"role": "user", "content": prompt, "attribution": "user"},
            },
        ]
    return write(path, records)


def found(path: Path, session_id="session"):
    return Discovered(session_id, str(path), "/work/example", path.stat().st_mtime)


@pytest.mark.parametrize("agent", AGENTS)
def test_inventory_finds_every_old_session_without_changing_the_sweep(agent, tmp_path, monkeypatch):
    adapter = adapter_for(agent, tmp_path, monkeypatch)
    expected = {f"session-{index:04}" for index in range(2003)}
    for session_id in expected:
        path = session(agent, tmp_path, session_id)
        os.utime(path, (1000, 1000))
    child = session(agent, tmp_path, "child", child=True)
    os.utime(child, (1, 1))

    inventory = list(adapter.inventory_sessions())
    assert {item.agent_session_id for item in inventory} == expected
    assert all(item.pid is None and item.last_activity_at == 1000 for item in inventory)
    assert list(adapter.enumerate_sessions(5000)) == []
    sweep = list(adapter.enumerate_sessions(None))
    assert len(sweep) == 2000
    assert all(item.agent_session_id in expected for item in sweep)


def test_inventory_activity_uses_companion_stats_without_reading_conversation_prose(tmp_path):
    parent = write(tmp_path / "parent.jsonl", [{"type": "session", "id": "parent"}])
    companion = write(tmp_path / "child" / "child.jsonl", [{"timestamp": "2050-01-01"}])
    os.utime(parent, (1000, 1000))
    os.utime(companion, (2000, 2000))

    def no_content(record):
        raise AssertionError("inventory must not derive activity from conversation records")

    source = FileSource(
        root=str(tmp_path),
        depth=0,
        identity=omp_identity,
        normalize=no_content,
        companions=lambda path: (str(companion), str(tmp_path / "missing.jsonl")),
    )
    [item] = source.inventory()
    assert (item.agent_session_id, item.last_activity_at) == ("parent", 2000)


@pytest.mark.parametrize("agent", AGENTS)
def test_inventory_label_falls_back_to_the_normalized_first_prompt(agent, tmp_path, monkeypatch):
    adapter = adapter_for(agent, tmp_path, monkeypatch)
    path = session(
        agent,
        tmp_path,
        "session",
        prompt=f"<system-reminder>Harness</system-reminder>\n{PROMPT}",
    )
    assert adapter.inventory_label(found(path)) == {"agentTitle": None, "firstPrompt": PROMPT}


@pytest.mark.parametrize("agent", AGENTS)
def test_inventory_native_title_suppresses_the_prompt_fallback(agent, tmp_path, monkeypatch):
    adapter = adapter_for(agent, tmp_path, monkeypatch)
    path = session(agent, tmp_path, "session")
    if agent == "agy":
        with sqlite3.connect(tmp_path / "conversation_summaries.db") as db:
            db.execute(
                "CREATE TABLE conversation_summaries (conversation_id, title, workspace_uris)"
            )
            db.execute(
                "INSERT INTO conversation_summaries VALUES ('session', 'Native title', '[]')"
            )
    elif agent == "codex":
        write(tmp_path / "session_index.jsonl", [{"id": "session", "thread_name": "Native title"}])
    else:
        title = (
            {"type": "ai-title", "aiTitle": "Native title"}
            if agent == "claude"
            else {"type": "title", "title": "Native title"}
        )
        with path.open("a") as stream:
            stream.write(json.dumps(title) + "\n")
    assert adapter.inventory_label(found(path)) == {
        "agentTitle": "Native title",
        "firstPrompt": None,
    }


def test_inventory_prefers_the_latest_normalized_title_over_the_reported_title(
    tmp_path, monkeypatch
):
    adapter = adapter_for("claude", tmp_path, monkeypatch)
    path = session("claude", tmp_path, "session")
    with path.open("a") as stream:
        stream.write(json.dumps({"type": "ai-title", "aiTitle": "Early title"}) + "\n")
        for _ in range(20):
            stream.write(json.dumps({"type": "bookkeeping", "padding": "x" * 16000}) + "\n")
        stream.write(json.dumps({"type": "ai-title", "aiTitle": "Latest title"}) + "\n")
    monkeypatch.setattr(adapter, "reported_title", lambda session_id: "Outside title")
    assert adapter.inventory_label(found(path)) == {
        "agentTitle": "Latest title",
        "firstPrompt": None,
    }


def test_inventory_never_scans_to_a_late_prompt_or_uses_a_follow_up(tmp_path, monkeypatch):
    adapter = adapter_for("omp", tmp_path, monkeypatch)
    path = write(
        tmp_path / "session.jsonl",
        [
            {"type": "session", "id": "session", "cwd": "/work/example"},
            {"type": "message", "message": {"role": "developer", "content": "Harness"}},
            {"type": "custom_message", "customType": "async-result", "content": "Follow-up"},
            *[{"type": "noise", "padding": "x" * 16000} for _ in range(20)],
            {"type": "message", "message": {"role": "user", "content": "Too late"}},
        ],
    )
    assert adapter.inventory_label(found(path)) == {"agentTitle": None, "firstPrompt": None}


def test_inventory_prompt_excerpt_is_bounded_and_keeps_slash_command_arguments(
    tmp_path, monkeypatch
):
    adapter = adapter_for("claude", tmp_path, monkeypatch)
    path = session(
        "claude",
        tmp_path,
        "session",
        prompt="<command-name>/review</command-name><command-args>"
        + "x" * 2000
        + "</command-args>",
    )
    label = adapter.inventory_label(found(path))
    assert label == {"agentTitle": None, "firstPrompt": "/review " + "x" * 991 + "…"}


def test_inventory_can_label_a_missing_transcript_from_the_reported_title(tmp_path, monkeypatch):
    adapter = adapter_for("codex", tmp_path, monkeypatch)
    write(tmp_path / "session_index.jsonl", [{"id": "session", "thread_name": "Saved title"}])
    missing = Discovered("session", str(tmp_path / "gone.jsonl"), "", 1000)
    assert adapter.inventory_label(missing) == {"agentTitle": "Saved title", "firstPrompt": None}


def test_inventory_reported_title_is_bounded_without_exposing_the_prompt(tmp_path, monkeypatch):
    adapter = adapter_for("codex", tmp_path, monkeypatch)
    path = session("codex", tmp_path, "session")
    write(tmp_path / "session_index.jsonl", [{"id": "session", "thread_name": "T" * 2000}])
    assert adapter.inventory_label(found(path)) == {
        "agentTitle": "T" * 999 + "…",
        "firstPrompt": None,
    }


def bound_transcript_reads(monkeypatch, paths, *, strict_lines):
    """Observe the disk I/O boundary, including readers hidden behind companion helpers."""
    original = builtins.open
    transcripts = {str(path) for path in paths}

    class Bounded:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def read(self, size=-1):
            assert 0 <= size <= 65537, "inventory must not read a whole transcript"
            return self.stream.read(size)

        def readline(self, size=-1):
            if strict_lines:
                assert 0 < size <= 65536, "label reads must not finish an oversized record"
            return self.stream.readline(size)

    def opened(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        return Bounded(stream) if str(path) in transcripts else stream

    monkeypatch.setattr(builtins, "open", opened)


@pytest.mark.parametrize("agent", AGENTS)
def test_inventory_does_not_parse_or_finish_an_oversized_prompt_record(
    agent, tmp_path, monkeypatch
):
    adapter = adapter_for(agent, tmp_path, monkeypatch)
    path = session(agent, tmp_path, "session", prompt="x" * 200000)
    item = found(path)
    bound_transcript_reads(monkeypatch, [path], strict_lines=True)
    assert adapter.inventory_label(item) == {"agentTitle": None, "firstPrompt": None}


def test_codex_inventory_stats_nested_children_from_headers_without_reading_bodies(
    tmp_path, monkeypatch
):
    adapter = adapter_for("codex", tmp_path, monkeypatch)
    parent = session("codex", tmp_path, PARENT)
    child = session("codex", tmp_path, "child", child=True)
    grandchild = session("codex", tmp_path, "grandchild", child=True, parent_id="child")
    fork = session("codex", tmp_path, "fork")
    write(
        fork,
        [
            {
                "type": "session_meta",
                "payload": {
                    "id": "fork",
                    "cwd": "/work/example",
                    "source": "cli",
                    "parent_thread_id": PARENT,
                },
            }
        ],
    )
    for path, at in ((parent, 1000), (child, 2000), (grandchild, 3000), (fork, 4000)):
        os.utime(path, (at, at))
    bound_transcript_reads(monkeypatch, [parent, child, grandchild, fork], strict_lines=False)

    inventory = {
        item.agent_session_id: item.last_activity_at for item in adapter.inventory_sessions()
    }
    assert inventory == {PARENT: 3000, "fork": 4000}
