"""`session.activity` and `session.range` over a real transcript, with a fake model (#125)."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_turn_index import FileAdapter, calls, ends, said, write

from hage import jsonrpc
from hage.adapters.base import Discovered
from hage.client import RemoteError
from hage.inference import REQUEST_SYSTEM, TURN_LINE_SYSTEM, Inference
from hage.paths import Paths


class Model:
    """Answers each prompt kind with a numbered phrase, and counts the calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        if system not in (REQUEST_SYSTEM, TURN_LINE_SYSTEM):
            return "{}"  # another reader's call, such as the Assistant's loose-end check
        self.calls.append((system, user))
        n = len(self.calls)
        if system == REQUEST_SYSTEM:
            return json.dumps({"request": f"request {n}"})
        assert system == TURN_LINE_SYSTEM
        return json.dumps({"line": f"line {n}"})


def says(text):
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def ended_session(tmp_path: Path, turns: int):
    path = tmp_path / "a.jsonl"
    for i in range(turns):
        write(path, said(f"ask {i}"), calls(), says(f"did {i}"), ends())
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time()
    )
    adapter = FileAdapter()
    adapter.on_disk = [found]
    return adapter, path


async def history(paths: Paths, d, **params) -> dict:
    await call(paths, "session.discover")
    [row] = d.store.list()
    await call(paths, "session.activity", {"sessionId": row.session_id, **params})
    await d.history.drain()
    return await call(paths, "session.activity", {"sessionId": row.session_id, **params})


async def test_the_newest_entries_are_inferred_on_read_and_the_older_ones_are_not(
    paths: Paths,
    tmp_path,
):
    adapter, _ = ended_session(tmp_path, turns=5)
    model = Model()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        got = await history(paths, d)
        assert got["olderUnread"] == 2
        assert [e["endReason"] for e in got["entries"]] == ["completed"] * 3
        assert all(e["request"] and e["line"] for e in got["entries"])
        assert len(model.calls) == 6
        asked = [user for system, user in model.calls if system == REQUEST_SYSTEM]
        assert sorted(asked) == ["user: ask 2", "user: ask 3", "user: ask 4"]

        older = await history(paths, d, before=got["entries"][0]["startOffset"])
        assert older["olderUnread"] == 0 and len(older["entries"]) == 2
        assert len(model.calls) == 10


async def test_the_default_count_is_the_daemon_s_history_count(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=5)
    async with running_daemon(paths, adapter) as d:
        assert (await call(paths, "settings.get"))["history"] == {"count": 3, "read": 48}
        changed = await call(paths, "settings.set", {"history": {"count": 1}})
        assert changed["history"] == {"count": 1, "read": 48}
        await call(paths, "session.discover")
        [row] = d.store.list()
        got = await call(paths, "session.activity", {"sessionId": row.session_id})
        assert len(got["entries"]) == 1 and got["olderUnread"] == 4
        assert got["entries"][0]["request"] is None


async def test_text_once_inferred_is_not_inferred_again(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    model = Model()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        await history(paths, d)
        await history(paths, d)
        assert len(model.calls) == 4


async def test_a_range_returns_the_turn_s_records_as_updates(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter) as d:
        got = await history(paths, d)
        first = got["entries"][0]
        evidence = await call(
            paths,
            "session.range",
            {
                "sessionId": d.store.list()[0].session_id,
                "start": first["startOffset"],
                "end": first["endOffset"],
            },
        )
        kinds = [u["sessionUpdate"] for u in evidence["updates"]]
        assert kinds == ["user_message_chunk", "tool_call", "agent_message_chunk", "turn_end"]
        assert evidence["updates"][0]["content"]["text"] == "ask 0"
        assert evidence["truncated"] is False


async def test_a_range_with_no_end_reads_to_the_transcript_s_end(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter) as d:
        last = (await history(paths, d))["entries"][-1]
        evidence = await call(
            paths,
            "session.range",
            {"sessionId": d.store.list()[0].session_id, "start": last["startOffset"], "end": None},
        )
        assert evidence["end"] is None
        assert evidence["updates"][0]["content"]["text"] == "ask 1"
        assert evidence["updates"][-1]["sessionUpdate"] == "turn_end"


async def test_a_bad_limit_is_refused(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=1)
    async with running_daemon(paths, adapter) as d:
        await call(paths, "session.discover")
        with pytest.raises(RemoteError, match="limit"):
            await call(
                paths, "session.activity", {"sessionId": d.store.list()[0].session_id, "limit": 0}
            )


@pytest.mark.parametrize(
    ("method", "params"),
    [("session.activity", {}), ("session.read", {}), ("session.range", {"start": 0})],
)
async def test_a_session_whose_transcript_is_gone_is_refused(
    paths: Paths, tmp_path, method, params
):
    adapter, path = ended_session(tmp_path, turns=1)
    loop_thread = threading.get_ident()
    checked: list[int] = []
    async with running_daemon(paths, adapter) as d:
        refuse_missing = d._refuse_missing

        def recording(row, file):
            checked.append(threading.get_ident())
            return refuse_missing(row, file)

        d._refuse_missing = recording
        await call(paths, "session.discover")
        sid = d.store.list()[0].session_id
        path.unlink()
        with pytest.raises(RemoteError) as refused:
            await call(paths, method, {"sessionId": sid, **params})
    assert refused.value.code == jsonrpc.UNAVAILABLE
    assert f"session {sid}: its transcript is gone or not written yet ({path})" in str(
        refused.value
    )
    assert checked and loop_thread not in checked


async def test_the_sweep_infers_a_live_turn_s_request_at_open_and_its_line_at_close(
    paths: Paths,
    tmp_path,
):
    from hage.adapters.base import ProcessHandle

    path = tmp_path / "a.jsonl"
    write(path, said("fix it"), calls())
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter = FileAdapter()
    adapter.on_disk, adapter.processes = [found], {7: found}
    model = Model()
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(
        paths, adapter, scan=lambda: handles, inference=Inference(model)
    ) as d:
        d.history.min_interval = 0

        async def swept():
            await call(paths, "session.discover")
            await d.turns.drain()
            await d.history.drain()
            return d.store.turns(d.store.list()[0].session_id)

        [turn] = await swept()
        assert (turn["request"], turn["line"]) == ("request 1", None)

        write(path, said("and keep the tests", "steering"), says("done"), ends())
        [turn] = await swept()
        assert (turn["request"], turn["line"]) == ("request 2", "line 3")

        await swept()
        assert len(model.calls) == 3


async def test_with_no_steering_the_request_is_not_read_again_at_close(paths: Paths, tmp_path):
    from hage.adapters.base import ProcessHandle

    path = tmp_path / "a.jsonl"
    write(path, said("fix it"), calls())
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter = FileAdapter()
    adapter.on_disk, adapter.processes = [found], {7: found}
    model = Model()
    async with running_daemon(
        paths, adapter, scan=lambda: [ProcessHandle(pid=7, argv=("f",))], inference=Inference(model)
    ) as d:
        d.history.min_interval = 0
        for _ in range(2):
            await call(paths, "session.discover")
            await d.turns.drain()
            await d.history.drain()
            write(path, says("done"), ends())
        [turn] = d.store.turns(d.store.list()[0].session_id)
        assert (turn["request"], turn["line"]) == ("request 1", "line 2")


async def test_sweep_jobs_wait_the_minimum_per_session_but_a_read_does_not(
    paths: Paths,
    tmp_path,
):
    from hage.adapters.base import ProcessHandle

    path = tmp_path / "a.jsonl"
    write(path, said("one"), calls(), ends(), said("two"), calls(), ends())
    found = Discovered(
        agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time(), pid=7
    )
    adapter = FileAdapter()
    adapter.on_disk, adapter.processes = [found], {7: found}
    async with running_daemon(
        paths,
        adapter,
        scan=lambda: [ProcessHandle(pid=7, argv=("f",))],
        inference=Inference(Model()),
    ) as d:
        d.history.min_interval = 0.4
        began = time.monotonic()
        await call(paths, "session.discover")
        await d.turns.drain()
        await d.history.drain()
        assert time.monotonic() - began >= 0.4

        write(path, said("three"), calls(), ends())
        began = time.monotonic()
        await call(paths, "session.discover")
        await d.turns.drain()
        got = await call(paths, "session.activity", {"sessionId": d.store.list()[0].session_id})
        assert len(got["entries"]) == 3
        await d.history.drain()
        assert time.monotonic() - began < 0.4
        assert d.store.turns(d.store.list()[0].session_id)[-1]["line"]


async def test_hage_activity_prints_the_same_entries(paths: Paths, tmp_path, capsys):
    from hage.cli import _main

    adapter, _ = ended_session(tmp_path, turns=3)
    async with running_daemon(paths, adapter, inference=Inference(Model())) as d:
        got = await history(paths, d, limit=2)
        sid = d.store.list()[0].session_id
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "activity", sid, "--limit", "2"]) == 0
        out = capsys.readouterr().out
        for e in got["entries"]:
            assert f"asked (inferred): {e['request']}" in out
            assert f"line (inferred): {e['line']}" in out
        assert out.count("completed") == 2
        assert (
            f"1 older entry: hage activity {sid} --before {got['entries'][0]['startOffset']}" in out
        )


async def test_a_history_setting_outside_its_options_is_refused(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=1)
    async with running_daemon(paths, adapter):
        for bad in ({"count": 4}, {"count": "3"}, {"count": True}, {"read": 64}, {"size": 3}, {}):
            with pytest.raises(RemoteError):
                await call(paths, "settings.set", {"history": bad})
        assert (await call(paths, "settings.get"))["history"] == {"count": 3, "read": 48}


class _NoWebStack:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("uvicorn", "fastapi", "starlette") or name.startswith("hage.web"):
            raise ImportError(f"blocked: {name}")


async def test_the_activity_history_needs_no_web_stack(paths: Paths, tmp_path, monkeypatch):
    """#201: a daemon whose environment lacks uvicorn and fastapi still reads its History."""
    for name in [n for n in sys.modules if n.startswith("hage.web")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [_NoWebStack(), *sys.meta_path])
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter) as d:
        got = await history(paths, d)
    assert len(got["entries"]) == 2
