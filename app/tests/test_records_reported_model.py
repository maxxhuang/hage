"""The reported model of a pane or foreign session (#599, decided in #579): each adapter's
`reported_model(record)` reads one record, and `newest_reported` walks a file from its end."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_turn_ended_event import HookedAdapter, chunk, ends
from test_turn_index import said, write

from hage.adapters.base import Discovered, ProcessHandle
from hage.agent_api import ReportedModel, json_records_backwards, newest_reported
from hage.cli import _main
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter


def claude_reply(model: str, effort: str | None = "high", **extra) -> dict:
    record = {"type": "assistant", "isSidechain": False, "message": {"model": model}, **extra}
    if effort:
        record["effort"] = effort
    return record


def pi_reply(provider: str, model: str, level: str | None = None) -> dict:
    message = {"role": "assistant", "provider": provider, "model": model}
    if level:
        message["thinkingLevel"] = level
    return {"type": "message", "message": message}


@pytest.mark.parametrize(
    ("record", "reported"),
    [
        (claude_reply("claude-opus-5-5", "medium"), ReportedModel("claude-opus-5-5", "medium")),
        (claude_reply("claude-opus-5-5", None), ReportedModel("claude-opus-5-5", None)),
        (claude_reply("<synthetic>", None), None),
        (claude_reply("claude-haiku-5", "low", isSidechain=True), None),
        ({"type": "user", "message": {"role": "user", "content": "hi"}}, None),
    ],
)
def test_claude_reads_the_model_of_its_own_replies(record, reported) -> None:
    assert ClaudeAdapter().reported_model(record) == reported


@pytest.mark.parametrize(
    ("record", "reported"),
    [
        (
            {"type": "model_change", "model": "openai-codex/gpt-6.1-terra"},
            ReportedModel("openai-codex/gpt-6.1-terra"),
        ),
        (
            {"type": "thinking_level_change", "thinkingLevel": "high", "configured": None},
            ReportedModel(None, "high"),
        ),
        (
            {"type": "thinking_level_change", "thinkingLevel": "high", "configured": "auto"},
            ReportedModel(None, "auto"),
        ),
        (pi_reply("openai-codex", "gpt-6.1-terra"), ReportedModel("openai-codex/gpt-6.1-terra")),
        ({"type": "message", "message": {"role": "user", "content": "hi"}}, None),
    ],
)
def test_omp_reads_model_changes_and_replies(record, reported) -> None:
    assert OmpAdapter().reported_model(record) == reported


@pytest.mark.parametrize(
    ("record", "reported"),
    [
        (
            {"type": "model_change", "provider": "openai-codex", "modelId": "gpt-6-luna"},
            ReportedModel("openai-codex/gpt-6-luna"),
        ),
        ({"type": "thinking_level_change", "thinkingLevel": "low"}, ReportedModel(None, "low")),
        (
            pi_reply("openai-codex", "gpt-6-luna", "medium"),
            ReportedModel("openai-codex/gpt-6-luna", "medium"),
        ),
        ({"type": "session", "id": "x"}, None),
    ],
)
def test_pi_reads_model_changes_and_replies(record, reported) -> None:
    assert PiAdapter().reported_model(record) == reported


def test_codex_reads_its_turn_context() -> None:
    record = {"type": "turn_context", "payload": {"model": "gpt-6.1-sol", "effort": "medium"}}
    assert CodexAdapter().reported_model(record) == ReportedModel("gpt-6.1-sol", "medium")
    assert CodexAdapter().reported_model({"type": "event_msg", "payload": {}}) is None


def lines(path: Path, *records: dict) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in records) + "not json\n")
    return str(path)


def test_the_newest_record_names_the_model_and_an_older_one_the_effort(tmp_path) -> None:
    path = lines(
        tmp_path / "s.jsonl",
        {"type": "model_change", "model": "a/old"},
        {"type": "thinking_level_change", "thinkingLevel": "high", "configured": None},
        pi_reply("a", "old"),
        {"type": "model_change", "model": "a/new"},
        pi_reply("a", "new"),
    )
    assert newest_reported(
        json_records_backwards(path), OmpAdapter().reported_model
    ) == ReportedModel("a/new", "high")


def test_a_file_with_no_model_reports_nothing(tmp_path) -> None:
    path = lines(tmp_path / "s.jsonl", {"type": "user", "message": {"content": "hi"}})
    assert newest_reported(json_records_backwards(path), ClaudeAdapter().reported_model) is None
    assert (
        newest_reported(
            json_records_backwards(str(tmp_path / "gone.jsonl")), ClaudeAdapter().reported_model
        )
        is None
    )


# The daemon: a foreign session's records give its reported model, with no mark.


def model_record(model: str, effort: str | None = None) -> dict:
    return {"sessionUpdate": "fake_model", "model": model, "effort": effort}


def fake_reported(record: dict) -> ReportedModel | None:
    if record.get("sessionUpdate") != "fake_model":
        return None
    return ReportedModel(record["model"], record.get("effort"))


class ModelAdapter(HookedAdapter):
    reported_model = staticmethod(fake_reported)


def foreign(tmp_path: Path, *records: dict) -> tuple[ModelAdapter, Path]:
    path = tmp_path / "a.jsonl"
    write(path, said("fix it"), *records)
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter = ModelAdapter()
    adapter.on_disk = [found]
    adapter.processes = {7: found}
    return adapter, path


async def listed(paths) -> dict:
    [row] = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return row


async def swept(daemon) -> None:
    await daemon.sweep()
    await daemon.turns.drain()
    await daemon.drain_reported()


def scan():
    return [ProcessHandle(7, ("fake",))]


async def test_a_foreign_session_shows_its_records_model_with_no_mark(
    paths, tmp_path, capsys
) -> None:
    adapter, _ = foreign(tmp_path, chunk("done"), model_record("big-model", "high"), ends())
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        row = await listed(paths)
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "ls"]) == 0
        out = capsys.readouterr().out
        assert await _main(["--home", str(paths.home), "config", row["sessionId"]]) == 0
        config = capsys.readouterr().out.splitlines()
    assert (row["origin"], row["reported"]["model"], row["reported"]["effort"]) == (
        "foreign",
        "big-model",
        "high",
    )
    line = next(x for x in out.splitlines() if x.startswith(row["sessionId"]))
    assert " big-model/high " in line
    assert config == [row["sessionId"], "  reported: big-model/high (just now)"]


async def test_a_foreign_session_with_no_model_record_shows_nothing(paths, tmp_path) -> None:
    adapter, _ = foreign(tmp_path)
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        assert (await listed(paths))["reported"] is None


async def test_a_turn_end_reads_the_new_model_before_the_next_sweep(paths, tmp_path) -> None:
    adapter, path = foreign(tmp_path, chunk("one"), model_record("old-model"), ends())
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        write(path, said("again"), chunk("two"), model_record("new-model", "low"), ends())
        await call(
            paths,
            "hook.permission",
            {"agent": "fake", "event": "agent_end", "payload": {"sessionId": "a-1"}},
        )
        for _ in range(200):
            reported = (await listed(paths))["reported"]
            if reported["model"] == "new-model":
                break
            await asyncio.sleep(0.02)
    assert (reported["model"], reported["effort"]) == ("new-model", "low")


async def test_the_sweep_reads_a_file_again_only_when_it_changed(paths, tmp_path) -> None:
    adapter, path = foreign(tmp_path, model_record("one-model"))
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        first = (await listed(paths))["reported"]
        await swept(d)
        assert (await listed(paths))["reported"] == first
        await asyncio.sleep(0.01)
        write(path, model_record("two-model"))
        await swept(d)
        assert (await listed(paths))["reported"]["model"] == "two-model"


async def test_a_forgotten_session_leaves_no_read_mark(paths, tmp_path) -> None:
    """The daemon keeps no per-session read mark of a forgotten session (it would only grow)."""
    adapter, _ = foreign(tmp_path, model_record("one-model"))
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        sid = (await listed(paths))["sessionId"]
        assert sid in d._records_read_at
        await call(paths, "session.forget", {"sessionId": sid})
        assert sid not in d._records_read_at


# A member path (`<store file>/<key>`): one store file holds many sessions.


class MemberAdapter(ModelAdapter):
    def __init__(self, store: Path, models: dict[str, str], written: dict[str, float]) -> None:
        super().__init__()
        self.store, self.models, self.written = store, models, written

    def read_path_for(self, agent_session_id):
        return f"{self.store}/{agent_session_id}"

    def member_written_at(self, path):
        return self.written.get(path.rsplit("/", 1)[1])

    def records_backwards(self, path):
        yield model_record(self.models[path.rsplit("/", 1)[1]])


async def test_a_write_to_another_session_of_the_store_reads_no_model_again(
    paths, tmp_path
) -> None:
    store = tmp_path / "store.db"
    store.write_text("")
    models = {"a-1": "one-model", "b-2": "other-model"}
    written = {"a-1": 100.0, "b-2": 100.0}
    adapter = MemberAdapter(store, models, written)
    found = Discovered(
        agent_session_id="a-1", path=None, cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter.on_disk = [found]
    adapter.processes = {7: found}
    async with running_daemon(paths, adapter, scan=scan) as d:
        await swept(d)
        assert (await listed(paths))["reported"]["model"] == "one-model"
        models["a-1"] = "two-model"
        written["b-2"] = 200.0
        store.write_text("another session wrote")
        await swept(d)
        assert (await listed(paths))["reported"]["model"] == "one-model"
        written["a-1"] = 300.0
        await swept(d)
        assert (await listed(paths))["reported"]["model"] == "two-model"
