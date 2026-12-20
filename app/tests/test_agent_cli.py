"""The parts of the CLI an agent session uses (#581): whoami, --json, its own read cursor
and its read budget."""

from __future__ import annotations

import json

from conftest import call
from test_cli import HEREDOC, _ask

from hage.cli import _main
from hage.daemon import Daemon
from hage.paths import Paths


async def run(paths: Paths, *argv: str) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def _agent_session(paths: Paths, monkeypatch) -> dict:
    """A session whose agent runs this command: its session variable is set."""
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    monkeypatch.setenv("FAKE_SESSION_ID", made["agentSessionId"])
    return made


async def test_whoami_json_names_the_calling_session_and_its_access(
    daemon: Daemon, paths: Paths, capsys, monkeypatch
):
    await call(paths, "task.new", {"description": "ship the parser", "name": "parser"})
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "parser"})
    await call(paths, "session.name", {"sessionId": made["sessionId"], "name": "lexer"})
    monkeypatch.setenv("FAKE_SESSION_ID", made["agentSessionId"])
    assert await run(paths, "whoami", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "known": True,
        "sessionId": made["sessionId"],
        "name": "lexer",
        "task": "parser",
        "access": ["read", "talk", "organise"],
    }


async def test_whoami_text_says_what_is_empty(daemon: Daemon, paths: Paths, capsys, monkeypatch):
    made = await _agent_session(paths, monkeypatch)
    assert await run(paths, "whoami") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"session  {made['sessionId']}",
        "name     (no name)",
        "task     (no task)",
        "access   read, talk, organise",
    ]


async def test_whoami_for_a_caller_hage_cannot_identify_says_so_and_the_fix(
    daemon: Daemon, paths: Paths, capsys, monkeypatch
):
    monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    assert await run(paths, "whoami") == 1
    assert "hage cannot tell which session runs this command" in capsys.readouterr().out
    assert await run(paths, "whoami", "--json") == 1
    got = json.loads(capsys.readouterr().out)
    assert got["known"] is False and "hage discover" in got["fix"]


def _said(text: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


async def _target(daemon: Daemon, paths: Paths, adapter, *texts: str) -> str:
    """A session with a transcript on disk that says `texts`."""
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    daemon.store.set_transcript(made["sessionId"], "/t/target.jsonl")
    adapter.records["/t/target.jsonl"] = [_said(t) for t in texts]
    return made["sessionId"]


async def _read_as(paths: Paths, capsys, monkeypatch, reader: dict | None, *argv: str) -> str:
    if reader is None:
        monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("FAKE_SESSION_ID", reader["agentSessionId"])
    capsys.readouterr()
    assert await run(paths, "read", *argv) == 0
    return capsys.readouterr().out


async def test_each_agent_reader_has_its_own_cursor_and_the_human_keeps_the_shared_one(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    target = await _target(daemon, paths, adapter, "first")
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    b = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    assert "first" in await _read_as(paths, capsys, monkeypatch, a, target)
    adapter.records["/t/target.jsonl"].append(_said("second"))
    again = await _read_as(paths, capsys, monkeypatch, a, target)
    assert "second" in again and "first" not in again
    other = await _read_as(paths, capsys, monkeypatch, b, target)
    assert "first" in other and "second" in other
    human = await _read_as(paths, capsys, monkeypatch, None, target)
    assert "first" in human and "second" in human
    assert "first" not in await _read_as(paths, capsys, monkeypatch, None, target)


async def test_an_agent_reader_can_still_peek_and_rewind(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    target = await _target(daemon, paths, adapter, "first")
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    assert "first" in await _read_as(paths, capsys, monkeypatch, a, target, "--peek")
    assert "first" in await _read_as(paths, capsys, monkeypatch, a, target)
    assert "first" not in await _read_as(paths, capsys, monkeypatch, a, target)
    assert "first" in await _read_as(paths, capsys, monkeypatch, a, target, "--rewind")


async def test_an_agent_read_stops_at_16_kib_and_says_on_stdout_how_to_get_the_rest(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    texts = [c * 10_000 for c in "xyz"]
    target = await _target(daemon, paths, adapter, *texts)
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    first = await _read_as(paths, capsys, monkeypatch, a, target)
    assert texts[1] in first and texts[2] not in first
    assert first.rstrip().endswith(
        f"[more remains: run `hage read {target}` again for the next part,"
        f" or `hage read {target} --rewind` to start over]"
    )
    rest = await _read_as(paths, capsys, monkeypatch, a, target)
    assert texts[2] in rest and texts[1] not in rest and "more remains" not in rest


async def test_budget_overrides_the_agent_read_budget_and_the_human_has_none_of_it(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    texts = [c * 10_000 for c in "xyz"]
    target = await _target(daemon, paths, adapter, *texts)
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    wide = await _read_as(paths, capsys, monkeypatch, a, target, "--budget", "100000")
    assert texts[2] in wide and "more remains" not in wide
    narrow = await _read_as(paths, capsys, monkeypatch, a, target, "--rewind", "--budget", "1")
    assert texts[0] in narrow and texts[1] not in narrow and "more remains" in narrow
    human = await _read_as(paths, capsys, monkeypatch, None, target)
    assert texts[2] in human and "more remains" not in human


async def test_a_journal_read_stops_at_the_read_budget_too(
    daemon: Daemon, paths: Paths, capsys, monkeypatch
):
    texts = [c * 10_000 for c in "xyz"]
    target = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    daemon.journal.begin(target, transcript_size=None)
    for t in texts:
        daemon.journal.append(target, {"sessionId": target, "update": _said(t)})
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    first = await _read_as(paths, capsys, monkeypatch, a, target, "--budget", "1")
    assert texts[0] in first and texts[1] not in first
    assert first.rstrip().endswith(
        f"[more remains: run `hage read {target}` again for the next part,"
        f" or `hage read {target} --rewind` to start over]"
    )
    rest = await _read_as(paths, capsys, monkeypatch, a, target)
    assert texts[2] in rest and texts[0] not in rest and "more remains" not in rest


async def _json(paths: Paths, capsys, *argv: str):
    capsys.readouterr()
    assert await run(paths, *argv, "--json") == 0
    return json.loads(capsys.readouterr().out)


async def test_ls_json_lists_the_sessions_it_would_print(
    daemon: Daemon, paths: Paths, capsys, monkeypatch
):
    await call(paths, "task.new", {"description": "ship the parser", "name": "parser"})
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "parser"})
    hidden = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    await call(paths, "session.archive", {"sessionId": hidden["sessionId"]})
    got = await _json(paths, capsys, "ls")
    assert [(s["sessionId"], s["task"]) for s in got["sessions"]] == [(made["sessionId"], "parser")]


async def test_task_ls_and_task_show_json(daemon: Daemon, paths: Paths, capsys, monkeypatch):
    await call(paths, "task.new", {"description": "ship the parser", "name": "parser"})
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "parser"})
    listed = await _json(paths, capsys, "task", "ls")
    assert [(t["name"], t["description"]) for t in listed["tasks"]] == [
        ("parser", "ship the parser")
    ]
    shown = await _json(paths, capsys, "task", "show", "parser")
    assert shown["name"] == "parser" and shown["sessions"] == [made["sessionId"]]


async def test_pending_and_show_json(daemon: Daemon, paths: Paths, adapter, capsys):
    ask_id = await _ask(daemon, paths, adapter, HEREDOC)
    pending = await _json(paths, capsys, "pending")
    assert [a["askId"] for a in pending["asks"]] == [ask_id]
    shown = await _json(paths, capsys, "show", ask_id)
    assert shown["askId"] == ask_id and shown["toolCall"]["rawInput"]["command"] == HEREDOC


async def test_subagents_json(daemon: Daemon, paths: Paths, capsys):
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    got = await _json(paths, capsys, "subagents", made["sessionId"])
    assert got["subagents"] == []
