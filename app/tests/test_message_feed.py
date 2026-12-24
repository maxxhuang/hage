"""Seam: the message feed through a running daemon, to extractors of test extensions."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext
from test_turn_index import FileAdapter

from hage import extension_host, feed
from hage.adapters import transcripts
from hage.adapters.base import Discovered, ProcessHandle
from hage.cli import _main
from hage.daemon import _FeedCore
from hage.paths import Paths
from hage.web import FORWARDED, PAGE_CORE


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch):
    monkeypatch.setattr(feed, "RETRY_DELAYS", (0.01, 0.01, 0.01))


# An extractor that keeps each batch in its state, fails on a message saying "boom" while
# the file `fail` is there, and finds each word after "found:" as a url.
EXTRACTOR = """
import os, time

FOLDER = os.path.dirname(__file__)


def register(hage):
    def seen(batch, store):
        if any("boom" in (m.get("text") or "") for m in batch.messages) and \\
                os.path.exists(os.path.join(FOLDER, "fail")):
            raise RuntimeError("boom")
        if any("slow" in (m.get("text") or "") for m in batch.messages):
            time.sleep(1)
        for m in batch.messages:
            for word in (m.get("text") or "").split():
                if word.startswith("found:"):
                    store.put([{"value": word[6:], "kind": "url", "ref": m["ref"]}])
        if os.path.exists(os.path.join(FOLDER, "hold")):
            open(os.path.join(FOLDER, "held"), "w").close()
            while os.path.exists(os.path.join(FOLDER, "hold")):
                time.sleep(0.01)
        hage.state.put(f"{time.monotonic_ns():020d}", {
            "session": batch.session_id, "lookBack": batch.look_back,
            "messages": batch.messages})

    def other(batch, store):
        if any(m.get("text") == "other" for m in batch.messages):
            store.put([{"value": "x", "kind": "url", "extractor": "probe.seen"}])

    hage.messages.extractor("seen", seen)
    hage.messages.extractor("other", other)
    hage.on("artifacts.changed", lambda p: hage.state.put("changed", p.model_dump()))
    hage.on("messages.lookedBack", lambda p: hage.state.put("lookedBack", p.model_dump()))
"""


def stamp(at: float | None = None) -> str:
    return datetime.fromtimestamp(at or time.time(), UTC).isoformat()


def said(text, at=None):
    return {
        "sessionUpdate": "user_message_chunk",
        "provenance": "human",
        "timestamp": stamp(at),
        "content": {"type": "text", "text": text},
    }


def answer(text):
    return {
        "sessionUpdate": "agent_message_chunk",
        "timestamp": stamp(),
        "content": {"type": "text", "text": text},
    }


def ends():
    return {"sessionUpdate": "turn_end", "reason": "completed", "timestamp": stamp()}


def write(path: Path, *updates) -> None:
    with path.open("a") as fh:
        for u in updates:
            fh.write(json.dumps(u) + "\n")


class FeedAdapter(FileAdapter):
    def read_tail(self, path, budget=None):
        return transcripts.read_tail(path, lambda r: [r], budget)


def extractor(paths: Paths) -> Path:
    return write_ext(paths.home / "extensions", "probe", daemon=EXTRACTOR, api=5)


class World:
    """One foreign session, live, whose transcript the test writes."""

    def __init__(self, tmp_path: Path, *first) -> None:
        self.path = tmp_path / "a.jsonl"
        write(self.path, *first)
        found = Discovered(
            agent_session_id="a-1",
            path=str(self.path),
            cwd="/work",
            last_activity_at=time.time(),
            pid=7,
        )
        self.adapter = FeedAdapter()
        self.adapter.on_disk = [found]
        self.adapter.processes = {7: found}
        self.handles = [ProcessHandle(pid=7, argv=("fake",))]


async def settle(d) -> None:
    await d.sweep()
    await d.turns.drain()
    await d.feed.drain()
    await d.extensions.drain()


def batches(d) -> list[dict]:
    return [
        v
        for k, v in d.extensions.state_store().items("probe", "")
        if k not in ("changed", "lookedBack")
    ]


def texts(d) -> list[list[str]]:
    return [[m["text"] for m in b["messages"]] for b in batches(d)]


async def test_a_session_that_starts_while_on_comes_from_its_first_message_once(paths, tmp_path):
    extractor(paths)
    async with running_daemon(paths, FileAdapter()) as d:
        await settle(d)
    w = World(tmp_path, said("found:https://a.io please"), answer("on it"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, ends(), said("and the docs"))
        await settle(d)
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        got = batches(d)
        listed = await call(paths, "artifacts.list", {"sessionId": sid})
    assert texts(d) == [["found:https://a.io please", "on it"], ["and the docs"]]
    first = got[0]["messages"][0]
    assert first == {
        "type": "text",
        "role": "user",
        "text": "found:https://a.io please",
        "said": "human",
        "cwd": "/work",
        "ref": {"turn": 0, "offset": 0},
        "at": first["at"],
    }
    assert got[1]["messages"][0]["ref"]["turn"] == got[1]["messages"][0]["ref"]["offset"]
    assert got[0]["session"] == sid and got[0]["lookBack"] is False
    assert d.extensions.state_store().get("probe", "changed", None) == {
        "sessionId": sid,
        "extractor": "probe.seen",
        "new": 1,
        "kept": [],
    }
    [a] = listed["artifacts"]
    assert (a["value"], a["extractor"], a["kind"], a["ref"]) == (
        "https://a.io",
        "probe.seen",
        "url",
        {"turn": 0, "offset": 0},
    )


async def test_an_extractor_sees_only_what_comes_after_it_is_switched_on(paths, tmp_path):
    w = World(tmp_path, said("before", at=time.time() - 3600))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        extractor(paths)
        await call(paths, "extensions.reload")
        await settle(d)
        write(w.path, said("after"))
        await settle(d)
    assert texts(d) == [["after"]]


async def test_a_session_adopted_later_but_older_than_the_switch_starts_at_its_end(paths, tmp_path):
    extractor(paths)
    async with running_daemon(paths, FileAdapter()) as d:
        await settle(d)
    w = World(tmp_path, said("long ago", at=time.time() - 3600))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("now"))
        await settle(d)
    assert texts(d) == [["now"]]


async def test_a_failing_batch_is_tried_again_then_skipped_as_a_gap(paths, tmp_path):
    (extractor(paths) / "fail").touch()
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("boom"))
        await settle(d)
        write(w.path, said("next"))
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        [gap] = d.store.gaps(session_id=sid)
        row = (await call(paths, "extensions.list"))["extensions"][0]
    assert texts(d) == [["next"]]
    assert (gap.extractor, gap.turn_from, gap.turn_to) == ("probe.seen", 0, 0)
    assert "RuntimeError: boom" in gap.error
    seen = next(x for x in row["extractors"] if x["key"] == "seen")
    assert (seen["id"], seen["failures"], seen["timeouts"], seen["gaps"]) == ("probe.seen", 4, 0, 1)
    assert "boom" in seen["last"]


async def test_a_gap_before_the_first_turn_is_kept_by_its_messages_offsets(paths, tmp_path):
    (extractor(paths) / "fail").touch()
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, answer("boom"), answer("boom again"))
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        [gap] = d.store.gaps(session_id=sid)
    second = len(w.path.read_text().splitlines()[0]) + 1
    assert (gap.turn_from, gap.turn_to) == (0, second)


async def test_extensions_and_doctor_show_an_extractors_failures_and_gaps(paths, tmp_path, capsys):
    (extractor(paths) / "fail").touch()
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("boom"))
        await settle(d)
        await _main(["--home", str(paths.home), "extensions"])
        listed = capsys.readouterr().out
        await _main(["--home", str(paths.home), "doctor"])
        doctor = capsys.readouterr().out.split("\nextensions\n")[1]
    said_ = "extractor probe.seen: 4 failed batches, 1 gap"
    assert said_ in listed
    assert "warn  probe" in doctor and said_ in doctor and "RuntimeError: boom" in doctor


async def test_a_batch_past_the_timeout_is_a_timeout(paths, tmp_path, monkeypatch):
    monkeypatch.setattr(feed, "BATCH_TIMEOUT", 0.2)
    extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("slow"))
        await settle(d)
        row = (await call(paths, "extensions.list"))["extensions"][0]
    seen = next(x for x in row["extractors"] if x["key"] == "seen")
    assert (seen["timeouts"], seen["gaps"]) == (4, 1)


# Two extractors that note each call in `calls` and hang while the file `hold` is there.
STUCK = """
import os, time

FOLDER = os.path.dirname(__file__)


def register(hage):
    def hang(key):
        def handler(batch, store):
            with open(os.path.join(FOLDER, "calls"), "a") as fh:
                fh.write(key + "\\n")
            end = time.monotonic() + 10
            while os.path.exists(os.path.join(FOLDER, "hold")) and time.monotonic() < end:
                time.sleep(0.01)
        return handler

    hage.messages.extractor("one", hang("one"))
    hage.messages.extractor("two", hang("two"))
"""


async def test_a_hung_handler_keeps_its_thread_but_is_not_called_again_and_reads_go_on(
    paths, tmp_path, monkeypatch
):
    import asyncio

    monkeypatch.setattr(feed, "FEED_THREADS", 2)
    monkeypatch.setattr(feed, "BATCH_TIMEOUT", 0.1)
    folder = write_ext(paths.home / "extensions", "stuck", daemon=STUCK, api=5)
    calls = folder / "calls"
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        (folder / "hold").touch()
        write(w.path, said("one"))
        await asyncio.wait_for(settle(d), 5)
        write(w.path, said("two"))
        await asyncio.wait_for(settle(d), 5)
        assert len(calls.read_text().splitlines()) == 1
        sid = d.store.find_binding("fake", "a-1").session_id
        assert len(d.store.gaps(session_id=sid)) == 4
        row = (await call(paths, "extensions.list"))["extensions"][0]
        assert all(x["timeouts"] == 8 for x in row["extractors"])
        [hung] = [x for x in row["extractors"] if x["stuck"]]
        [kept_out] = [x for x in row["extractors"] if not x["stuck"]]
        assert calls.read_text().strip() == hung["key"]
        assert "still runs" in hung["last"]
        assert "held by batches past their timeout" in kept_out["last"]
        (folder / "hold").unlink()
        for _ in range(200):
            if not d.feed.health(hung["id"])["stuck"]:
                break
            await asyncio.sleep(0.01)
        write(w.path, said("three"))
        await asyncio.wait_for(settle(d), 5)
    assert sorted(calls.read_text().splitlines()[1:]) == ["one", "two"]


async def test_an_extractor_writes_only_its_own_artifacts(paths, tmp_path):
    extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("other"))
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        [gap] = d.store.gaps(session_id=sid, extractor="probe.other")
    assert "probe.other cannot write artifacts of probe.seen" in gap.error


async def test_nothing_is_written_for_a_session_forgotten_during_its_batch(paths, tmp_path):
    folder = extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        (folder / "hold").touch()
        write(w.path, said("found:https://gone.io"))
        await d.sweep()
        for _ in range(500):
            if (folder / "held").exists():
                break
            await __import__("asyncio").sleep(0.01)
        await call(paths, "session.forget", {"sessionId": sid})
        (folder / "hold").unlink()
        await d.feed.drain()
        assert d.store.list_artifacts(session_id=sid, status=None) == []


async def test_look_back_reads_the_session_again_and_tries_its_gaps(paths, tmp_path):
    folder = extractor(paths)
    (folder / "fail").touch()
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("boom"), ends(), said("then"))
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        assert len(d.store.gaps(session_id=sid)) == 1
        (folder / "fail").unlink()
        started = await call(
            paths, "messages.lookBack", {"sessionId": sid[:6], "extractor": "probe.seen"}
        )
        await d.feed.drain()
        assert d.store.gaps(session_id=sid, extractor="probe.seen") == []
    assert started == {"started": True, "sessionId": sid, "extractors": ["probe.seen"]}
    assert texts(d)[-1] == ["boom", "then"] and batches(d)[-1]["lookBack"] is True


async def test_an_artifact_has_its_messages_time_and_a_look_back_does_not_count_it_again(
    paths, tmp_path
):
    extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("found:https://a.io", at=1_760_000_000), ends())
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        await call(paths, "messages.lookBack", {"sessionId": sid})
        await d.feed.drain()
        [a] = d.store.list_artifacts(session_id=sid)
    assert (a.first_at, a.last_at, a.count) == (1_760_000_000, 1_760_000_000, 1)


async def test_a_look_back_says_when_it_is_done_and_how_many_are_new(paths, tmp_path):
    extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, said("found:https://a.io found:https://b.io"), ends())
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        d.store.delete_artifact(d.store.list_artifacts(session_id=sid)[0].id)
        await call(paths, "messages.lookBack", {"sessionId": sid, "extractor": "probe.seen"})
        await d.feed.drain()
        await d.extensions.drain()
        done = d.extensions.state_store().get("probe", "lookedBack", None)
    assert done == {"sessionId": sid, "extractor": "probe.seen", "new": 1}


async def test_look_back_names_an_extractor_that_is_loaded(paths, tmp_path):
    from hage.cli import RemoteError

    extractor(paths)
    w = World(tmp_path)
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        with pytest.raises(RemoteError, match="no extractor 'probe.none'"):
            await call(paths, "messages.lookBack", {"sessionId": sid, "extractor": "probe.none"})


async def test_the_cli_starts_a_look_back(paths, tmp_path, capsys):
    extractor(paths)
    w = World(tmp_path, said("hello"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        assert await _main(["--home", str(paths.home), "artifacts", sid, "--look-back"]) == 0
        await d.feed.drain()
    assert "look-back started" in capsys.readouterr().out
    assert batches(d)[-1]["lookBack"] is True


def test_page_halves_may_start_a_look_back():
    assert "messages.lookBack" in PAGE_CORE and "messages.lookBack" in FORWARDED


def test_an_extractor_is_registered_only_in_register(paths):
    write_ext(
        paths.home / "extensions",
        "late",
        api=5,
        daemon=("def register(hage):\n    hage.messages.extractor('bad key', lambda b, s: None)\n"),
    )
    host = extension_host.ExtensionHost(paths, builtins=paths.home / "none")
    host.load()
    [row] = host.rows()
    assert row["status"] == "failed" and "key" in row["reason"]


async def test_a_poke_after_the_feed_closes_does_nothing(paths, tmp_path, caplog):
    extractor(paths)
    w = World(tmp_path, said("first"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        await d.feed.close()
        write(w.path, said("after the close"))
        d.feed.poke(sid)
        await d.feed.drain()
    assert ["after the close"] not in texts(d)
    assert "Traceback" not in caplog.text


async def test_a_driven_session_is_read_from_its_adapters_transcript_before_a_sweep(tmp_path):
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text("")

    class Adapter:
        def transcript_for(self, agent_session_id):
            return str(rollout) if agent_session_id == "t-1" else None

    adapter = Adapter()
    row = SimpleNamespace(
        session_id="s_1", agent_type="codex", agent_session_id="t-1", transcript_path=None
    )
    saved: dict[str, str] = {}
    store = SimpleNamespace(
        get=lambda sid: row, set_transcript=lambda sid, path: saved.update({sid: path})
    )
    core = _FeedCore(SimpleNamespace(store=store, adapters={"codex": adapter}))
    assert await core.transcript("s_1") == (adapter, str(rollout))
    assert saved == {"s_1": str(rollout)}
