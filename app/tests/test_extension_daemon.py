"""Seam 1: hage extensions through the daemon's socket, with a real daemon."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage import extension_api, extension_host
from hage.adapters.base import Discovered
from hage.cli import RemoteError
from hage.paths import Paths


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    """These tests are about the host; each built-in extension has its own tests."""
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


CORE_EVENTS = (
    "session.found",
    "session.ended",
    "session.forgotten",
    "session.archived",
    "turn.started",
    "turn.ended",
    "ask.opened",
    "ask.closed",
    "sweep.done",
    "channel.receipt",
)

PROBE = """
import time
from pydantic import BaseModel, RootModel

from hage.extension_api import Hage


class Echo(BaseModel):
    text: str
    times: int = 1


class Echoed(BaseModel):
    said: str


class Task(BaseModel):
    task: str


class Changed(BaseModel):
    what: str


class Anything(RootModel):
    root: object = None


EVENTS = %r


def register(hage: Hage) -> None:
    def seen(name):
        def handler(payload):
            hage.state.put(f"{time.monotonic_ns():020d}", [name, payload.model_dump()])
        return handler

    for name in EVENTS:
        hage.on(name, seen(name))

    def file_task(payload):
        hage.session.set(payload.sessionId, "task", {"task": "t-" + payload.agent})

    def loose(name, fn):
        hage.rpc(name, lambda p, call: fn(p.root), params=Anything, result=Anything)

    hage.on("session.found", file_task)
    hage.session.field("task", Task)
    hage.event("changed", Changed, public=True)

    hage.rpc("echo", lambda p, call: {"said": p.text * p.times + "/" + call.via},
             params=Echo, result=Echoed, web=True, public=True)
    hage.rpc("private", lambda p, call: None)
    hage.rpc("bad", lambda p, call: {"nope": 1}, result=Echoed)
    hage.rpc("boom", lambda p, call: 1 / 0)
    hage.rpc("slow", lambda p, call: time.sleep(1))
    hage.rpc("emit", lambda p, call: hage.emit("changed", {"what": "tree"}))
    loose("seen", lambda p: {"events": [v for _, v in hage.state.items()]})
    loose("session", lambda p: hage.sessions.get(p["id"]))

    def resolve(handle):
        try:
            return hage.sessions.resolve(handle)
        except LookupError as no:
            return {"refused": str(no)}

    loose("resolve", lambda p: resolve(p["handle"]))
    loose("tasks", lambda p: hage.tasks.list())
    loose("foldName", lambda p: {"name": hage.sessions.foldName(p["text"], p.get("id"))})
    loose("tail", lambda p: hage.transcripts.tail(p["id"]))
    loose("records", lambda p: hage.transcripts.records(p["id"]))
    loose("setting", lambda p: {"value": hage.settings.get("depth")})
    loose("model", lambda p: {"off": hage.model is None})
    loose("artifacts", lambda p: hage.artifacts.list(session_id=p.get("id"),
                                                     status=p.get("status")))
    loose("artifact", lambda p: hage.artifacts.get(p["id"]))
    loose("describe", lambda p: hage.artifacts.describe(p["id"], p["text"]))
    hage.on("artifacts.changed", seen("artifacts.changed"))
    loose("prompt", lambda p: hage.sessions.prompt(
        p["id"], p.get("text", "hello"), sender=p.get("sender", "s_from"), hop=p.get("hop", 1),
        ifIdle=p.get("ifIdle", True), wake=p.get("wake", False), wakeNote=p.get("wakeNote"),
        **({"queue": True} if p.get("queue") else {}),
        **({"channel": p["channel"]} if "channel" in p else {}),
        **({"origin": p["origin"], "rule": p.get("rule")} if p.get("origin") else {})))
    loose("stop", lambda p: hage.sessions.stop(p["id"], ifIdle=p.get("ifIdle", False)))
    loose("cancel", lambda p: hage.sessions.cancel(p["id"], requestId=p["requestId"]))
    loose("turn", lambda p: hage.sessions.turn(p["id"]))
    loose("jobs", lambda p: hage.sessions.backgroundJobs(p["id"]))
    loose("turns", lambda p: hage.sessions.turns())
    loose("stored", lambda p: {"turns": hage.sessions.storedTurns(p["id"])})
    loose("brief", lambda p: hage.sessions.brief(p.get("activeSince"), p.get("ids", [])))
    loose("listBrief", lambda p: [
        {"id": s["id"], "agent": s["agent"], "cwd": s["cwd"], "archived": s["archived"],
         "live": s["live"], "liveness": s["liveness"], "lastActivityAt": s["lastActivityAt"]}
        for s in hage.sessions.list()])
    loose("listTurns", lambda p: [
        {"id": s["id"], "agent": s["agent"], "turn": t}
        for s in hage.sessions.list()
        if s["live"] and not s["archived"] and (t := hage.sessions.turn(s["id"])) is not None])
    loose("attention", lambda p: hage.session.attention(p["id"], p.get("value")))
    loose("pendingAsks", lambda p: {"asks": hage.asks.pending()})
""" % (CORE_EVENTS,)  # noqa: UP031 - the probe is code full of braces
SETTINGS = [
    {
        "key": "depth",
        "label": "Depth",
        "says": "how deep",
        "kind": "number",
        "min": 1,
        "max": 9,
        "default": 3,
    },
    {
        "key": "mode",
        "label": "Mode",
        "says": "which",
        "kind": "choice",
        "options": [["fast", "Fast", "quick"], ["slow", "Slow", "careful"]],
    },
]


def probe(paths: Paths, id_: str = "probe", **manifest) -> Path:
    return write_ext(paths.home / "extensions", id_, daemon=PROBE, settings=SETTINGS, **manifest)


async def seen(paths: Paths, daemon) -> list[list]:
    await daemon.extensions.drain()
    return (await call(paths, "ext.probe.seen", {}))["events"]


async def test_a_method_takes_checked_params_and_names_its_caller(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        assert await call(paths, "ext.probe.echo", {"text": "hi", "times": 2}) == {
            "said": "hihi/cli"
        }
        with pytest.raises(RemoteError) as bad:
            await call(paths, "ext.probe.echo", {"times": "many"})
        assert bad.value.code == -32602
        assert "text: Field required" in str(bad.value) and "times:" in str(bad.value)


async def test_failures_name_the_extension_and_are_counted(paths, adapter, monkeypatch):
    monkeypatch.setattr(extension_host, "RPC_TIMEOUT", 0.2)
    probe(paths)
    async with running_daemon(paths, adapter):
        for method, words in (
            ("bad", "returned a bad result"),
            ("boom", "ZeroDivisionError"),
            ("slow", "did not answer in 0.2 s"),
        ):
            with pytest.raises(RemoteError) as exc:
                await call(paths, f"ext.probe.{method}")
            assert str(exc.value).startswith("extension probe: ") and words in str(exc.value)
        row = (await call(paths, "extensions.list"))["extensions"][0]
        assert row["handlerFailures"]["failures"] == 2
        assert row["handlerFailures"]["timeouts"] == 1


async def test_only_web_methods_go_through_hage_web(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        assert await call(
            paths, "extensions.fromWeb", {"method": "ext.probe.echo", "params": {"text": "a"}}
        ) == {"said": "a/web"}
        with pytest.raises(RemoteError, match="not forwarded by hage web"):
            await call(paths, "extensions.fromWeb", {"method": "ext.probe.private"})


async def test_the_session_form_gives_its_binding_and_its_session_ask(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "pay"})
        form = await call(paths, "ext.probe.session", {"id": made["sessionId"]})
        agent_session_id = daemon.store.get(made["sessionId"]).agent_session_id
    assert form["agentSessionId"] == agent_session_id
    assert form["sessionAsk"] is None


async def test_an_extension_lists_every_task(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        made = await call(paths, "task.new", {"description": "Billing cleanup"})
        listed = await call(paths, "ext.probe.tasks", {})
    assert [t["taskId"] for t in listed] == [made["taskId"]]


async def test_core_events_reach_handlers_after_the_change(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        sid = made["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "go"})
        daemon.store.create_ask(
            ask_id="a_1",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=[],
            created_at=time.time(),
        )
        daemon.store.cancel_ask("a_1", answered_at=time.time(), reason="test")
        await call(paths, "session.stop", {"sessionId": sid})
        await daemon.sweep()
        await call(paths, "session.forget", {"sessionId": sid})
        names = [name for name, _ in await seen(paths, daemon)]
    assert names[:5] == ["session.found", "turn.started", "turn.ended", "ask.opened", "ask.closed"]
    assert {"session.ended", "sweep.done", "session.forgotten"} <= set(names[5:])


async def test_handlers_run_in_order_then_load_order(paths, adapter):
    root = paths.home / "extensions"
    for id_, order in (("late", 5), ("early", -1), ("same", 0)):
        write_ext(
            root,
            id_,
            daemon=(
                "def register(hage):\n"
                f"    hage.on('sweep.done', lambda p: hage.state.put('at', __import__('time')"
                f".monotonic_ns()), order={order})\n"
                "    hage.rpc('at', lambda p, c: None)\n"
            ),
        )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.extensions.drain()
        stores = daemon.extensions.state_store()
        at = {i: stores.get(i, "at", None) for i in ("late", "early", "same")}
    assert at["early"] < at["same"] < at["late"]


async def test_a_pushed_row_field_shows_under_row_ext(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        await daemon.extensions.drain()
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        row = next(r for r in rows if r["sessionId"] == made["sessionId"])
    assert row["ext"] == {"probe": {"task": {"task": "t-fake"}}}


async def test_a_daemon_half_reads_jobs_as_session_background_jobs_gives_them(paths, adapter):
    probe(paths)
    adapter.job_list = [
        {"id": "bq1", "state": "running", "endedAt": None},
        {"id": "bq2", "state": "done", "endedAt": 9.0},
    ]
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        alive = await call(paths, "ext.probe.jobs", {"id": sid})
        await call(paths, "session.stop", {"sessionId": sid})
        gone = await call(paths, "ext.probe.jobs", {"id": sid})
        core = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [j["state"] for j in alive["backgroundJobs"]] == ["running", "done"]
    assert gone == core
    assert [j["state"] for j in gone["backgroundJobs"]] == ["ended", "done"]


async def test_a_daemon_half_reads_sessions_and_transcripts(paths, adapter):
    probe(paths)
    adapter.on_disk.append(
        Discovered(
            agent_session_id="x-1", path="/t/x-1.jsonl", cwd="/w", last_activity_at=time.time()
        )
    )
    adapter.records["/t/x-1.jsonl"] = [
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hello"}}
    ]
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        sid = daemon.store.find_binding("fake", "x-1").session_id
        form = await call(paths, "ext.probe.session", {"id": sid})
        tail = await call(paths, "ext.probe.tail", {"id": sid})
        assert await call(paths, "ext.probe.session", {"id": "s_none"}) is None
    assert form["id"] == sid and form["cwd"] == "/w" and form["transcript"] == "/t/x-1.jsonl"
    assert form["state"] == "ended" and form["attention"] is None
    assert tail["updates"][0]["content"]["text"] == "hello"
    assert set(tail["cursor"]) == {
        "offset",
        "inode",
        "size",
        "head_hash",
        "mark",
        "seen",
        "summary_digest",
        "more",
        "snapshot",
    }


async def test_a_daemon_half_reads_the_records_with_who_wrote_each(paths, adapter, tmp_path):
    probe(paths)
    file = tmp_path / "x-2.jsonl"
    file.write_text(
        "".join(
            json.dumps(r) + "\n"
            for r in [
                {
                    "type": "user",
                    "promptSource": "sdk",
                    "message": {"role": "user", "content": "Go"},
                },
                {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<x/>"}},
                {
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": "Done"}]},
                },
            ]
        )
        + '{"type": "user", "mess'
    )
    adapter.on_disk.append(
        Discovered(agent_session_id="x-2", path=str(file), cwd="/w", last_activity_at=time.time())
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        sid = daemon.store.find_binding("fake", "x-2").session_id
        read = await call(paths, "ext.probe.records", {"id": sid})
    assert read["agent"] == "fake"
    assert [r["said"] for r in read["records"]] == ["human", "injected", None]
    assert read["records"][2]["record"]["message"]["content"][0]["text"] == "Done"


async def test_state_outlives_the_daemon(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        before = await seen(paths, daemon)
    async with running_daemon(paths, adapter) as daemon:
        assert (await call(paths, "ext.probe.seen"))["events"][: len(before)] == before


async def test_settings_are_declared_checked_and_kept(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        got = await call(paths, "settings.get")
        assert got["extensions"] == {"probe": {"depth": 3, "mode": "fast"}}
        with pytest.raises(RemoteError, match="depth is a number from 1 to 9"):
            await call(paths, "settings.set", {"extensions": {"probe": {"depth": 99}}})
        await call(paths, "settings.set", {"extensions": {"probe": {"depth": 7}}})
        assert await call(paths, "ext.probe.setting") == {"value": 7}
        await call(paths, "extensions.setOn", {"id": "probe", "on": False})
    stored = json.loads(paths.settings.read_text())
    assert stored["extensions"] == {"probe": {"depth": 7}}
    assert stored["disabledExtensions"] == ["probe"]


async def test_a_reload_swaps_code_and_tells_the_page(paths, adapter):
    folder = probe(paths)
    write_ext(paths.home / "extensions", "view", daemon=None, page=True)
    async with running_daemon(paths, adapter):
        hints: asyncio.Queue = asyncio.Queue()
        stream = asyncio.create_task(
            call(paths, "extensions.events", {}, on_notification=lambda m, p: hints.put_nowait(p))
        )
        assert (await hints.get())["event"] == "extensions.ready"
        (folder / "daemon.py").write_text(PROBE.replace('"/" + call.via', '"!"'))
        result = await call(paths, "extensions.reload", {"startedBy": "page-1"})
        assert result["loaded"] == ["probe", "view"] and result["pageChanged"] is False
        assert await call(paths, "ext.probe.echo", {"text": "a"}) == {"said": "a!"}
        assert await hints.get() == {
            "event": "extensions.changed",
            "data": {"pageChanged": False, "startedBy": "page-1"},
        }
        (paths.home / "extensions" / "view" / "page.js").write_text("// changed\n")
        assert (await call(paths, "extensions.reload"))["pageChanged"] is True
        assert (await hints.get())["data"]["pageChanged"] is True
        await call(paths, "ext.probe.emit")
        assert await hints.get() == {"event": "probe.changed", "data": {"what": "tree"}}
        stream.cancel()


async def test_the_page_stream_carries_the_forget_and_archive_of_a_session(paths, adapter):
    adapter.on_disk.append(
        Discovered(
            agent_session_id="x-1", path="/t/x-1.jsonl", cwd="/w", last_activity_at=time.time()
        )
    )
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        hints: asyncio.Queue = asyncio.Queue()
        stream = asyncio.create_task(
            call(paths, "extensions.events", {}, on_notification=lambda m, p: hints.put_nowait(p))
        )
        assert (await hints.get())["event"] == "extensions.ready"
        await call(paths, "session.archive", {"sessionId": sid})
        assert await hints.get() == {
            "event": "session.archived",
            "data": {"sessionId": sid, "archived": True},
        }
        await call(paths, "session.forget", {"sessionId": sid})
        assert await hints.get() == {
            "event": "session.forgotten",
            "data": {"sessionId": sid, "restorable": True},
        }
        stream.cancel()


async def test_switching_off_unloads_it_and_its_dependents_and_its_row_fields(paths, adapter):
    probe(paths)
    write_ext(paths.home / "extensions", "user", needs={"probe": 1})
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        await daemon.extensions.drain()
        result = await call(paths, "extensions.setOn", {"id": "probe", "on": False})
        assert result["off"] == [{"id": "probe", "reason": None}]
        assert result["skipped"] == [{"id": "user", "reason": "needs probe, which is off"}]
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert next(r for r in rows if r["sessionId"] == made["sessionId"])["ext"] == {}
        with pytest.raises(RemoteError, match="unknown method 'ext.probe.echo'"):
            await call(paths, "ext.probe.echo", {"text": "a"})


async def test_extensions_call_public_methods_and_hear_public_events(paths, adapter):
    probe(paths)
    write_ext(
        paths.home / "extensions",
        "friend",
        needs={"probe": 1},
        daemon=(
            "from pydantic import BaseModel\n"
            "class Out(BaseModel):\n    got: object = None\n"
            "def register(hage):\n"
            "    hage.ext('probe').on('changed', lambda e: hage.state.put('heard', e.what))\n"
            "    hage.rpc('ask', lambda p, c: {'got': hage.ext('probe').call('echo', {'text': 'x'})},"
            " result=Out)\n"
            "    hage.rpc('sneak', lambda p, c: {'got': hage.ext('probe').call('private')},"
            " result=Out)\n"
            "    hage.rpc('heard', lambda p, c: {'got': hage.state.get('heard')}, result=Out)\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        assert await call(paths, "ext.friend.ask") == {"got": {"said": "x/daemon"}}
        with pytest.raises(RemoteError, match="ext.probe.private is not public"):
            await call(paths, "ext.friend.sneak")
        await call(paths, "ext.probe.emit")
        await daemon.extensions.drain()
        assert await call(paths, "ext.friend.heard") == {"got": "tree"}


KEYS = """
from pydantic import RootModel

from hage.extension_api import Hage, change_key, stat_with_wal


class Anything(RootModel):
    root: object = None


def size_only(st, wal):
    return [st.st_size]


def key(params, call):
    return {"key": change_key(params.root["path"], params.root["at"], size_only)}


def stat(params, call):
    try:
        st, wal = stat_with_wal(params.root["path"])
    except OSError:
        return {"missing": True}
    return {"size": st.st_size, "wal": None if wal is None else wal.st_size}


def register(hage: Hage) -> None:
    hage.rpc("key", key, params=Anything, result=Anything)
    hage.rpc("stat", stat, params=Anything, result=Anything)
"""


async def test_an_extension_keys_a_read_path_by_its_own_session_at_level_131(
    paths, adapter, tmp_path
):
    write_ext(paths.home / "extensions", "keys", daemon=KEYS, api=131)
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    plain = tmp_path / "chat.jsonl"
    plain.write_bytes(b"12345678")
    member = f"{store}/ses_a"
    async with running_daemon(paths, adapter):
        listed = await call(paths, "extensions.list")
        assert listed["apiLevel"] >= 131
        assert [r["status"] for r in listed["extensions"] if r["id"] == "keys"] == ["loaded"]

        async def key(path, at):
            return (await call(paths, "ext.keys.key", {"path": str(path), "at": at}))["key"]

        before = await key(member, 5.0)
        assert before == [store.stat().st_ino, 5.0]
        store.write_bytes(b"store, and a write by another session")
        assert await key(member, 5.0) == before
        assert await key(member, 6.0) != before
        assert await key(plain, 5.0) == [8]
        assert await key(tmp_path / "gone.db/ses_a", 5.0) is None

        async def stat(path):
            return await call(paths, "ext.keys.stat", {"path": str(path)})

        (tmp_path / "store.db-wal").write_bytes(b"wal")
        assert await stat(member) == {"size": store.stat().st_size, "wal": 3}
        assert await stat(plain) == {"size": 8, "wal": None}
        assert await stat(tmp_path / "gone.db/ses_a") == {"missing": True}


async def test_list_contract_and_page_failures(paths, adapter):
    probe(paths, version=2)
    async with running_daemon(paths, adapter):
        listed = await call(paths, "extensions.list")
        assert listed["apiLevel"] == extension_api.API_LEVEL
        row = listed["extensions"][0]
        assert (row["id"], row["status"], row["version"], row["halves"]) == (
            "probe",
            "loaded",
            2,
            ["daemon"],
        )
        contract = await call(paths, "extensions.contract", {"id": "probe"})
        echo = contract["methods"]["ext.probe.echo"]
        assert echo["web"] and echo["public"] and "text" in echo["params"]["properties"]
        assert contract["events"]["probe.changed"]["public"] is True
        await call(paths, "extensions.pageFailed", {"id": "probe", "error": "SyntaxError"})
        row = (await call(paths, "extensions.list"))["extensions"][0]
        assert row["pageFailure"]["error"] == "SyntaxError"
        await call(paths, "extensions.reload")
        assert (await call(paths, "extensions.list"))["extensions"][0]["pageFailure"] is None


async def test_the_model_is_none_when_summaries_are_off(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        assert await call(paths, "ext.probe.model") == {"off": True}


async def test_a_failing_or_slow_handler_is_counted_and_the_next_still_runs(
    paths, adapter, monkeypatch
):
    monkeypatch.setattr(extension_host, "EVENT_TIMEOUT", 2.0)
    release = paths.home / "release-slow-handler"
    write_ext(
        paths.home / "extensions",
        "flaky",
        daemon=(
            "import os, time\n"
            "def register(hage):\n"
            "    def slow(p):\n"
            "        for _ in range(1000):\n"
            f"            if os.path.exists({str(release)!r}):\n"
            "                return\n"
            "            time.sleep(0.01)\n"
            "    hage.on('sweep.done', lambda p: 1 / 0, order=1)\n"
            "    hage.on('sweep.done', slow, order=2)\n"
            "    hage.on('sweep.done', lambda p: hage.state.put('ran', True), order=3)\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        try:
            await daemon.sweep()
            await daemon.extensions.drain()
        finally:
            release.touch()
        row = (await call(paths, "extensions.list"))["extensions"][0]
        assert daemon.extensions.state_store().get("flaky", "ran", False) is True
    counts = row["handlerFailures"]
    assert (counts["failures"], counts["timeouts"]) == (1, 1)
    assert counts["last"] == "sweep.done handler did not end in 2 s"


async def test_turns_read_from_a_transcript_are_events_but_old_turns_are_not(paths, tmp_path):
    from test_turn_index import ends, said, setup, write

    from hage.adapters.base import ProcessHandle

    adapter, path = setup(tmp_path, live=True)
    probe(paths)
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles) as daemon:
        await daemon.sweep()
        await daemon.turns.drain()
        write(path, said("and test it"))
        await daemon.sweep()
        await daemon.turns.drain()
        write(path, ends())
        await daemon.sweep()
        await daemon.turns.drain()
        turns = [(n, p["source"]) for n, p in await seen(paths, daemon) if n.startswith("turn.")]
    assert turns == [("turn.started", "transcript"), ("turn.ended", "transcript")]


async def test_a_foreign_process_that_ends_is_a_session_ended(paths, adapter):
    from hage.adapters.base import ProcessHandle

    probe(paths)
    found = Discovered(
        agent_session_id="f-1", path="/t/f-1.jsonl", cwd="/w", last_activity_at=time.time(), pid=7
    )
    adapter.on_disk.append(found)
    adapter.processes = {7: found}
    handles = [ProcessHandle(pid=7, argv=("fake",))]
    async with running_daemon(paths, adapter, scan=lambda: handles) as daemon:
        await daemon.sweep()
        sid = daemon.store.find_binding("fake", "f-1").session_id
        handles.clear()
        await daemon.sweep()
        await daemon.sweep()
        ended = [p for n, p in await seen(paths, daemon) if n == "session.ended"]
    assert [p["sessionId"] for p in ended] == [sid]


async def test_sessions_left_live_by_the_last_daemon_end_at_the_next_start(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store._conn.execute("UPDATE session SET liveness = 'alive'")
        daemon.live.clear()
    async with running_daemon(paths, adapter) as daemon:
        ended = [p for n, p in await seen(paths, daemon) if n == "session.ended"]
    assert ended[-1]["sessionId"] == sid and ended[-1]["liveness"] == "unknown"


async def test_a_removed_row_is_forgotten_and_loses_its_row_fields(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await daemon.extensions.drain()
        daemon.store.remove(sid)
        names = [(n, p["sessionId"]) for n, p in await seen(paths, daemon)]
        assert daemon.extensions.row_ext(sid) == {}
    assert ("session.forgotten", sid) in names


async def test_events_queued_before_an_extension_is_switched_off_do_not_run_it(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "slowpoke",
        daemon=(
            "import time\n"
            "def register(hage):\n"
            "    hage.on('sweep.done', lambda p: (time.sleep(0.3), hage.state.put('n', "
            "hage.state.get('n', 0) + 1)))\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.sweep()
        await asyncio.sleep(0.05)
        await call(paths, "extensions.setOn", {"id": "slowpoke", "on": False})
        await daemon.extensions.drain()
        assert daemon.extensions.state_store().get("slowpoke", "n", 0) == 1


async def test_plain_handlers_run_in_the_extensions_own_threads(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "where",
        daemon=(
            "import threading\n"
            "def register(hage):\n"
            "    hage.on('sweep.done', lambda p: hage.state.put('t', "
            "threading.current_thread().name))\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.extensions.drain()
        assert daemon.extensions.state_store().get("where", "t", "").startswith("hage-ext")


async def test_a_timeout_error_the_handler_raises_is_a_failure(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "raiser",
        daemon=(
            "def register(hage):\n"
            "    def fn(p):\n        raise TimeoutError('socket')\n"
            "    hage.on('sweep.done', fn)\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.extensions.drain()
        counts = (await call(paths, "extensions.list"))["extensions"][0]["handlerFailures"]
    assert (counts["failures"], counts["timeouts"]) == (1, 0)


async def test_a_move_to_a_pane_is_one_session_ended(paths, adapter):
    """The daemon rewrites the row after the stop; that rewrite is not a second end."""
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store.mark_exited(sid, liveness="exited-clean", reason="r", exited_at=1.0)
        daemon.store.mark_exited(
            sid, liveness="unknown", reason="moved", exited_at=None, tell=False
        )
        ended = [p for n, p in await seen(paths, daemon) if n == "session.ended"]
    assert len(ended) == 1


TICKER = (
    "import threading, time\n"
    "running = threading.Lock()\n"
    "def register(hage):\n"
    "    def tick():\n"
    "        if not running.acquire(blocking=False):\n"
    "            hage.state.put('overlap', True)\n"
    "            return\n"
    "        try:\n"
    "            hage.state.put('ticks', hage.state.get('ticks', 0) + 1)\n"
    "            time.sleep(0.05)\n"
    "        finally:\n"
    "            running.release()\n"
    "    hage.every(0.01, tick)\n"
)


async def _ticks(daemon) -> int:
    await asyncio.sleep(0.3)
    return daemon.extensions.state_store().get("ticker", "ticks", 0)


async def test_a_timer_ticks_while_loaded_and_never_overlaps_itself(paths, adapter):
    write_ext(paths.home / "extensions", "ticker", daemon=TICKER)
    async with running_daemon(paths, adapter) as daemon:
        assert await _ticks(daemon) >= 2
        assert daemon.extensions.state_store().get("ticker", "overlap", False) is False


async def test_a_timer_stops_when_switched_off_or_reloaded(paths, adapter):
    folder = write_ext(paths.home / "extensions", "ticker", daemon=TICKER)
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "extensions.setOn", {"id": "ticker", "on": False})
        await asyncio.sleep(0.1)
        before = await _ticks(daemon)
        assert await _ticks(daemon) == before
        await call(paths, "extensions.setOn", {"id": "ticker", "on": True})
        assert await _ticks(daemon) > before
        (folder / "daemon.py").write_text(TICKER.replace("'ticks'", "'new'"))
        await call(paths, "extensions.reload")
        await asyncio.sleep(0.1)
        before = await _ticks(daemon)
        assert await _ticks(daemon) == before
        assert daemon.extensions.state_store().get("ticker", "new", 0) >= 2


async def test_a_failing_tick_is_counted_and_the_timer_goes_on(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "ticker",
        daemon=(
            "def register(hage):\n"
            "    def tick():\n"
            "        hage.state.put('ticks', hage.state.get('ticks', 0) + 1)\n"
            "        1 / 0\n"
            "    hage.every(0.01, tick)\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        assert await _ticks(daemon) >= 2
        counts = (await call(paths, "extensions.list"))["extensions"][0]["handlerFailures"]
    assert counts["failures"] >= 2 and counts["last"].startswith("timer: ZeroDivisionError")


async def test_a_timer_is_recorded_only_in_register(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "late",
        daemon=("def register(hage):\n    hage.every(0, lambda: None)\n"),
    )
    write_ext(
        paths.home / "extensions",
        "later",
        daemon=(
            "def register(hage):\n"
            "    hage.on('sweep.done', lambda p: hage.every(1, lambda: None))\n"
        ),
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.extensions.drain()
        rows = {r["id"]: r for r in (await call(paths, "extensions.list"))["extensions"]}
    assert rows["late"]["status"] == "failed" and "more than 0" in rows["late"]["reason"]
    assert "OnlyInRegister" in rows["later"]["handlerFailures"]["last"]


async def test_the_session_form_carries_the_agents_own_title(paths, adapter):
    """agy keeps its title outside the transcript, where only its adapter reads it."""
    probe(paths)
    adapter.on_disk.append(
        Discovered(
            agent_session_id="x-1", path="/t/x-1.jsonl", cwd="/w", last_activity_at=time.time()
        )
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        sid = daemon.store.find_binding("fake", "x-1").session_id
        assert (await call(paths, "ext.probe.session", {"id": sid}))["agentTitle"] is None
        adapter.reported_title = lambda agent_session_id: f"title of {agent_session_id}"
        assert (await call(paths, "ext.probe.session", {"id": sid}))["agentTitle"] == (
            "title of x-1"
        )


async def test_the_session_forms_name_is_the_session_name_and_line_is_the_derived_line(
    paths, adapter
):
    probe(paths, api=20)
    async with running_daemon(paths, adapter):
        sid = (
            await call(
                paths,
                "session.new",
                {"agent": "fake", "cwd": "/tmp", "description": "Refresh the docs"},
            )
        )["sessionId"]
        before = await call(paths, "ext.probe.session", {"id": sid})
        await call(paths, "session.name", {"sessionId": sid, "name": "docs"})
        await call(paths, "session.name", {"sessionId": sid, "name": "readme"})
        after = await call(paths, "ext.probe.session", {"id": sid})
        by_old = await call(paths, "ext.probe.resolve", {"handle": "DOCS"})
        by_line = await call(paths, "ext.probe.resolve", {"handle": "Refresh the docs"})
    assert (before["name"], before["line"]) == (None, "Refresh the docs")
    assert (after["name"], after["line"]) == ("readme", "Refresh the docs")
    assert by_old["id"] == sid
    assert by_line == {"refused": "no session matches 'Refresh the docs'"}


async def test_an_extension_folds_a_name_as_the_advice_does_and_skips_taken_ones(paths, adapter):
    probe(paths, api=33)
    async with running_daemon(paths, adapter):
        new = {"agent": "fake", "cwd": "/tmp"}
        holder = await call(paths, "session.new", {**new, "name": "retry-payments"})
        other = (await call(paths, "session.new", new))["sessionId"]

        async def fold(text, sid=None):
            return (await call(paths, "ext.probe.foldName", {"text": text, "id": sid}))["name"]

        assert await fold("Retry the payments!") == "retry-payments-2"
        assert await fold("Retry payments", holder["sessionId"]) == "retry-payments"
        assert await fold("Fix the bug", other) == "fix-bug"
        assert await fold("the of ???") is None


async def test_an_extension_of_level_19_sees_the_line_as_name(paths, adapter):
    probe(paths, api=19)
    async with running_daemon(paths, adapter):
        sid = (
            await call(
                paths,
                "session.new",
                {"agent": "fake", "cwd": "/tmp", "description": "Refresh the docs", "name": "docs"},
            )
        )["sessionId"]
        got = await call(paths, "ext.probe.session", {"id": sid})
        listed = (await call(paths, "extensions.list"))["extensions"]
    assert got["name"] == "Refresh the docs"
    assert "line" not in got
    # The page host reads the level here, to give a page half the same old form.
    assert [r["api"] for r in listed if r["id"] == "probe"] == [19]


async def test_a_daemon_half_reads_artifacts_and_writes_only_their_description(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store.put_artifacts(
            "artifacts.url",
            sid,
            [
                {"value": "https://e.com/a", "kind": "url", "context": "the docs"},
                {"value": "https://e.com/b", "kind": "url"},
            ],
            at=1.0,
        )
        a, b = sorted(daemon.store.list_artifacts(session_id=sid), key=lambda r: r.value)
        daemon.store.set_artifact_status(a.id, "kept")
        kept = await call(paths, "ext.probe.artifacts", {"id": sid, "status": "kept"})
        everything = await call(paths, "ext.probe.artifacts", {"id": sid})
        written = await call(paths, "ext.probe.describe", {"id": a.id, "text": "The API docs."})
        got = await call(paths, "ext.probe.artifact", {"id": a.id})
        assert await call(paths, "ext.probe.artifact", {"id": 999}) is None
        events = [e for e in await seen(paths, daemon) if e[0] == "artifacts.changed"]
    assert [(r["value"], r["status"], r["context"]) for r in kept] == [
        ("https://e.com/a", "kept", "the docs")
    ]
    assert {r["value"] for r in everything} == {"https://e.com/a", "https://e.com/b"}
    assert (written["id"], written["description"]) == (a.id, "The API docs.")
    assert (got["description"], got["status"], got["context"]) == (
        "The API docs.",
        "kept",
        "the docs",
    )
    assert events == [
        ["artifacts.changed", {"sessionId": sid, "extractor": None, "new": 0, "kept": []}]
    ]


async def test_artifacts_changed_names_the_rows_that_changed_to_kept(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store.put_artifacts(
            "artifacts.url",
            sid,
            [{"value": f"https://e.com/{n}", "kind": "url"} for n in "abcd"],
            at=1.0,
        )
        a, b, c, d = sorted(daemon.store.list_artifacts(session_id=sid), key=lambda r: r.value)
        await call(paths, "artifacts.status", {"id": a.id, "status": "kept"})
        await call(paths, "artifacts.status", {"id": a.id, "status": "kept"})
        await call(paths, "artifacts.status", {"ids": [a.id, b.id], "status": "kept"})
        await call(paths, "artifacts.status", {"id": c.id, "status": "dismissed"})
        await call(paths, "artifacts.status", {"sessionId": sid, "status": "kept"})
        events = [e[1]["kept"] for e in await seen(paths, daemon) if e[0] == "artifacts.changed"]
    assert events == [[a.id], [], [b.id], [], [d.id]]


def test_the_api_level_names_the_artifact_reader():
    assert extension_api.API_LEVEL >= 7


# -- D1: session actions for an extension (#347) --------------------------------------


async def _driven(paths, daemon) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


async def test_turns_without_a_transcript_have_distinct_ids(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        for _ in range(2):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "same", "wait": True})
        events = [e[1] for e in await seen(paths, daemon) if e[0] == "turn.started"]
        starts = _turn_starts(daemon, sid)
    assert [e["turnId"] for e in events] == [f"{sid}:{s['requestId']}" for s in starts]
    assert events[0]["turnId"] != events[1]["turnId"]


async def test_an_extension_prompts_an_idle_session_and_the_turn_names_it(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        sent = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", "hop": 2})
        await asyncio.sleep(0.05)
        events = [e for e in await seen(paths, daemon) if e[0].startswith("turn.")]
        start = next(
            e["update"]
            for e in daemon.journal.read(sid).entries
            if e["update"]["sessionUpdate"] == "turn_started"
        )
    assert sent == {
        "sent": "started",
        "refused": None,
        "woke": False,
        "requestId": start["requestId"],
    }
    assert adapter.created[0].prompts == ["hi"]
    started = events[0][1]
    assert (started["source"], started["extension"], started["sender"], started["hop"]) == (
        "extension",
        "probe",
        "s_from",
        2,
    )
    assert events[1][0] == "turn.ended" and events[1][1]["source"] == "extension"
    assert (start["from"], start["extension"], start["sender"], start["hop"]) == (
        "extension",
        "probe",
        "s_from",
        2,
    )


async def test_a_session_in_a_turn_or_an_ask_refuses_and_gets_no_steer_or_queue(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        agent = adapter.created[0]
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        busy = await call(paths, "ext.probe.prompt", {"id": sid})
        behind = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "next", "wait": False})
        queued = await call(paths, "ext.probe.prompt", {"id": sid})
        daemon.store.create_ask(
            ask_id="a_1",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=[],
            created_at=time.time(),
        )
        ask = await call(paths, "ext.probe.prompt", {"id": sid})
        prompts = list(agent.prompts)
        held.set_result("end_turn")
        behind.set_result("end_turn")
    assert [r["refused"] for r in (busy, queued, ask)] == ["busy", "queued", "ask"]
    assert {r["sent"] for r in (busy, queued, ask)} == {None}
    assert prompts == ["work", "next"]


async def test_without_if_idle_a_running_turn_gets_it_as_a_send_would(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        held = adapter.created[0].hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        sent = await call(paths, "ext.probe.prompt", {"id": sid, "ifIdle": False})
        held.set_result("end_turn")
    assert sent == {"sent": "queued", "refused": None, "woke": False, "requestId": None}


async def test_an_exited_session_is_not_driven_unless_the_extension_wakes_it(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        asleep = await call(paths, "ext.probe.prompt", {"id": sid})
        woken = await call(paths, "ext.probe.prompt", {"id": sid, "text": "up", "wake": True})
        await asyncio.sleep(0.05)
    assert asleep == {"sent": None, "refused": "not-driven", "woke": False, "requestId": None}
    assert woken["sent"] == "started" and woken["woke"] and woken["requestId"]
    assert adapter.resumed[0].prompts == ["up"]


def _turn_starts(daemon, sid) -> list[dict]:
    return [
        e["update"]
        for e in daemon.journal.read(sid).entries
        if e["update"]["sessionUpdate"] == "turn_started"
    ]


async def test_the_turn_a_wake_starts_records_the_wake_note(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(
            paths,
            "ext.probe.prompt",
            {"id": sid, "wake": True, "wakeNote": "woken by a note from s_a"},
        )
        await asyncio.sleep(0.05)
        awake = await call(
            paths, "ext.probe.prompt", {"id": sid, "wake": True, "wakeNote": "not used"}
        )
        await asyncio.sleep(0.05)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "ext.probe.prompt", {"id": sid, "wake": True})
        await asyncio.sleep(0.05)
        starts = _turn_starts(daemon, sid)
    assert awake["woke"] is False
    assert [s.get("woken") for s in starts] == [
        "woken by a note from s_a",
        None,
        "woken by the extension probe",
    ]


async def test_stop_if_idle_refuses_a_session_in_a_turn_or_an_ask(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        held = adapter.created[0].hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        busy = await call(paths, "ext.probe.stop", {"id": sid, "ifIdle": True})
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        daemon.store.create_ask(
            ask_id="a_1",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=[],
            created_at=time.time(),
        )
        asked = await call(paths, "ext.probe.stop", {"id": sid, "ifIdle": True})
        daemon.store.cancel_ask("a_1", answered_at=time.time(), reason="test")
        idle = await call(paths, "ext.probe.stop", {"id": sid, "ifIdle": True})
    assert busy == {"stopped": False, "refused": "busy", "liveness": "alive"}
    assert asked == {"stopped": False, "refused": "ask", "liveness": "alive"}
    assert idle == {"stopped": True, "refused": None, "liveness": "exited-clean"}


async def test_a_second_idle_prompt_is_refused_while_the_first_turn_runs(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        held = adapter.created[0].hold_turn()
        first = await call(paths, "ext.probe.prompt", {"id": sid, "text": "one"})
        second = await call(paths, "ext.probe.prompt", {"id": sid, "text": "two"})
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        third = await call(paths, "ext.probe.prompt", {"id": sid, "text": "three"})
        await asyncio.sleep(0.05)
    assert first["sent"] == "started"
    assert second == {"sent": None, "refused": "busy", "woke": False, "requestId": None}
    assert third["sent"] == "started"
    assert adapter.created[0].prompts == ["one", "three"]


async def test_a_wake_keeps_the_one_writer_rule(paths, adapter):
    """A process outside hage runs the conversation now: no second writer."""
    from hage.adapters.base import ProcessHandle

    probe(paths)
    outside = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    handles: list = []
    try:
        async with running_daemon(paths, adapter, scan=lambda: handles) as daemon:
            sid = await _driven(paths, daemon)
            await call(paths, "session.stop", {"sessionId": sid})
            adapter.processes[outside.pid] = Discovered(
                agent_session_id="agent-1",
                path="/t/a.jsonl",
                cwd="/tmp",
                last_activity_at=time.time(),
            )
            handles.append(ProcessHandle(pid=outside.pid, argv=("fake",)))
            woken = await call(paths, "ext.probe.prompt", {"id": sid, "wake": True})
    finally:
        outside.kill()
        outside.wait()
    assert woken == {"sent": None, "refused": "not-driven", "woke": False, "requestId": None}
    assert adapter.resumed == []


async def test_turn_gives_the_hop_of_the_running_turn_and_stop_ends_the_process(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        agent = adapter.created[0]
        idle = await call(paths, "ext.probe.turn", {"id": sid})
        held = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        human = await call(paths, "ext.probe.turn", {"id": sid})
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        agent.hold_turn()
        await call(paths, "ext.probe.prompt", {"id": sid, "hop": 3, "sender": "s_x"})
        theirs = await call(paths, "ext.probe.turn", {"id": sid})
        stopped = await call(paths, "ext.probe.stop", {"id": sid})
        again = await call(paths, "ext.probe.stop", {"id": sid})
        gone = await call(paths, "ext.probe.turn", {"id": sid})
        reason = daemon.store.get(sid).liveness_reason
    assert idle is None and gone is None
    assert (human["source"], human["hop"], human["extension"]) == ("hage", 0, None)
    assert (theirs["source"], theirs["hop"], theirs["extension"], theirs["sender"]) == (
        "extension",
        3,
        "probe",
        "s_x",
    )
    assert stopped == {"stopped": True, "refused": None, "liveness": "exited-clean"}
    assert again == {"stopped": False, "refused": "not-driven", "liveness": "exited-clean"}
    assert reason == "stopped by the extension probe"


async def test_turns_gives_what_list_and_turn_give_without_a_form_for_each_session(
    paths, adapter, monkeypatch
):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        idle = await _driven(paths, daemon)
        human, theirs, hidden, stopped = [await _driven(paths, daemon) for _ in range(4)]
        for agent in adapter.created[1:]:
            agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": human, "text": "w", "wait": False})
        await call(paths, "ext.probe.prompt", {"id": theirs, "hop": 2})
        await call(paths, "session.prompt", {"sessionId": hidden, "text": "w", "wait": False})
        await call(paths, "session.archive", {"sessionId": hidden})
        await call(paths, "session.prompt", {"sessionId": stopped, "text": "w", "wait": False})
        await call(paths, "session.stop", {"sessionId": stopped})
        expected = await call(paths, "ext.probe.listTurns", {})
        forms = []
        built = daemon.extension_sessions
        monkeypatch.setattr(daemon, "extension_sessions", lambda s: forms.append(s) or built(s))
        turns = await call(paths, "ext.probe.turns", {})
    assert [t["id"] for t in turns] == [human, theirs]
    assert idle not in (human, theirs)
    assert turns == expected
    assert forms == []


async def test_an_extension_cancels_its_own_turn_and_the_ask_that_waits_in_it(paths, adapter):
    from test_acp_ask_ends import ask, bounded, pending

    probe(paths, api=91)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        agent = adapter.created[0]
        held = agent.hold_turn()
        sent = await call(paths, "ext.probe.prompt", {"id": sid})
        asking = ask(agent)
        ask_id = (await pending(daemon))[0].ask_id
        cancelled = await call(
            paths, "ext.probe.cancel", {"id": sid, "requestId": sent["requestId"]}
        )
        answer = await bounded(asking)
        held.set_result("cancelled")
        record = daemon.store.get_ask(ask_id)
    assert cancelled == {"cancelled": True, "refused": None, "asks": [ask_id]}
    assert agent.cancelled
    assert answer == {"outcome": "cancelled"}
    assert (record.state, record.ended_by) == ("cancelled", "hage")


async def test_cancel_refuses_a_turn_that_is_not_its_own_or_does_not_run(paths, adapter):
    probe(paths, api=91)
    probe(paths, "other", api=91)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        agent = adapter.created[0]
        held = agent.hold_turn()
        sent = await call(paths, "ext.probe.prompt", {"id": sid})
        theirs = await call(paths, "ext.other.cancel", {"id": sid, "requestId": sent["requestId"]})
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        human = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        ended = await call(paths, "ext.probe.cancel", {"id": sid, "requestId": sent["requestId"]})
        human.set_result("end_turn")
        await asyncio.sleep(0.05)
        await call(paths, "session.stop", {"sessionId": sid})
        stopped = await call(paths, "ext.probe.cancel", {"id": sid, "requestId": sent["requestId"]})
    assert theirs == {"cancelled": False, "refused": "not-yours", "asks": []}
    assert ended == {"cancelled": False, "refused": "not-running", "asks": []}
    assert stopped == {"cancelled": False, "refused": "not-driven", "asks": []}
    assert not agent.cancelled


async def test_brief_gives_what_list_gives_in_its_fields_without_a_form_for_each_session(
    paths, adapter, monkeypatch
):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        kept, archived, stopped = [await _driven(paths, daemon) for _ in range(3)]
        await call(paths, "session.archive", {"sessionId": archived})
        await call(paths, "session.stop", {"sessionId": stopped})
        expected = await call(paths, "ext.probe.listBrief", {})
        forms = []
        built = daemon.extension_sessions
        monkeypatch.setattr(daemon, "extension_sessions", lambda s: forms.append(s) or built(s))
        brief = await call(paths, "ext.probe.brief", {})
    assert {b["id"] for b in brief} == {kept, archived, stopped}
    assert [b["archived"] for b in brief if b["id"] == archived] == [True]
    assert brief == expected
    assert forms == []


async def test_brief_with_a_cutoff_keeps_the_live_the_recent_and_the_named(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        live = await _driven(paths, daemon)
        old, recent, named = [await _driven(paths, daemon) for _ in range(3)]
        for sid in (old, named):
            await call(paths, "session.stop", {"sessionId": sid})
        daemon.store._conn.execute("UPDATE session SET last_activity_at = 1.0")
        daemon.store._conn.execute(
            "UPDATE session SET last_activity_at = ? WHERE session_id = ?", (time.time(), recent)
        )
        everything = await call(paths, "ext.probe.brief", {})
        found = await call(paths, "ext.probe.brief", {"activeSince": time.time() - 60})
        with_named = await call(
            paths, "ext.probe.brief", {"activeSince": time.time() - 60, "ids": [named]}
        )
    assert {b["id"] for b in everything} == {live, old, recent, named}
    assert {b["id"] for b in found} == {live, recent}
    assert {b["id"] for b in with_named} == {live, recent, named}


async def test_a_bad_hop_or_an_async_caller_is_an_error(paths, adapter):
    write_ext(
        paths.home / "extensions",
        "eager",
        daemon=(
            "def register(hage):\n"
            "    async def inline(p, call):\n"
            "        hage.sessions.prompt('s_x', 'hi', sender=None, hop=0)\n"
            "    hage.rpc('inline', inline)\n"
            "    hage.rpc('bad', lambda p, c: hage.sessions.prompt('s_x', 'hi', sender=None,"
            " hop=-1))\n"
        ),
    )
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError, match="plain handler"):
            await call(paths, "ext.eager.inline")
        with pytest.raises(RemoteError, match="hop"):
            await call(paths, "ext.eager.bad")


async def test_a_turn_an_extension_started_names_it_in_the_activity_history(paths, tmp_path):
    """The transcript does not say who sent a prompt: hage keeps it from the turn's start."""
    from test_turn_index import FileAdapter, ends, said, write

    probe(paths)
    adapter = FileAdapter()
    path = tmp_path / "t.jsonl"
    write(path, said("by hand"), ends())
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        daemon.store.set_transcript(sid, str(path))
        held = adapter.created[0].hold_turn()
        sent = await call(paths, "ext.probe.prompt", {"id": sid, "text": "hi", "hop": 2})
        running = await call(paths, "ext.probe.turn", {"id": sid})
        write(path, said("hi"), ends())
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        write(path, said("later by hand"), ends())
        reply = await call(paths, "session.activity", {"sessionId": sid, "limit": 5})
    got = [(e["source"], e.get("ext"), e.get("sender"), e.get("hop")) for e in reply["entries"]]
    assert got == [
        ("human", None, None, 0),
        ("extension", "probe", "s_from", 2),
        ("human", None, None, 0),
    ]
    # One key names the turn in the prompt's result, in `sessions.turn` and in the history.
    assert sent["requestId"] and running["requestId"] == sent["requestId"]
    assert [e["requestId"] for e in reply["entries"]] == [None, sent["requestId"], None]


# -- a prompt's origin (#491) ----------------------------------------------------------


async def test_a_prepared_reply_is_the_humans_turn_and_resets_the_hop(paths, tmp_path):
    from test_turn_index import FileAdapter, ends, said, write

    probe(paths)
    adapter = FileAdapter()
    path = tmp_path / "t.jsonl"
    write(path)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        daemon.store.set_transcript(sid, str(path))
        held = adapter.created[0].hold_turn()
        sent = await call(
            paths,
            "ext.probe.prompt",
            {"id": sid, "text": "yes", "hop": 3, "origin": "prepared reply"},
        )
        running = await call(paths, "ext.probe.turn", {"id": sid})
        write(path, said("yes"), ends())
        held.set_result("end_turn")
        await asyncio.sleep(0.05)
        started = next(e[1] for e in await seen(paths, daemon) if e[0] == "turn.started")
        reply = await call(paths, "session.activity", {"sessionId": sid, "limit": 5})
    assert sent["sent"] == "started"
    assert adapter.created[0].prompts == ["yes"]
    want = {"sender": "human", "hop": 0, "origin": "prepared reply", "rule": None}
    assert {k: running[k] for k in want} == want
    assert {k: started[k] for k in want} == want
    [entry] = reply["entries"]
    assert {k: entry.get(k) for k in want} == want


async def test_an_acting_rule_is_refused_while_assistant_acting_is_off(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        refused = await call(
            paths, "ext.probe.prompt", {"id": sid, "origin": "acting rule", "rule": "r_push"}
        )
        settings = await call(paths, "settings.get", {})
    assert refused == {"sent": None, "refused": "acting-off", "woke": False, "requestId": None}
    assert adapter.created[0].prompts == []
    assert settings["assistantActing"] is False


async def test_an_acting_rule_turn_is_the_assistant_for_the_human_at_hop_1(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        on = await call(paths, "settings.set", {"assistantActing": True})
        adapter.created[0].hold_turn()
        sent = await call(
            paths,
            "ext.probe.prompt",
            {"id": sid, "text": "push", "hop": 4, "origin": "acting rule", "rule": "r_push"},
        )
        running = await call(paths, "ext.probe.turn", {"id": sid})
    assert on["assistantActing"] is True and sent["sent"] == "started"
    assert (running["sender"], running["hop"], running["origin"], running["rule"]) == (
        "the Assistant, for the human",
        1,
        "acting rule",
        "r_push",
    )


@pytest.mark.parametrize(
    ("params", "says"),
    [
        ({"origin": "a whim"}, "origin"),
        ({"origin": "acting rule"}, "rule"),
        ({"origin": "prepared reply", "rule": "r_1"}, "rule"),
        ({"origin": "acting rule", "rule": "r_1", "wake": True}, "wake"),
    ],
)
async def test_a_bad_origin_is_an_error(paths, adapter, params, says):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        await call(paths, "settings.set", {"assistantActing": True})
        with pytest.raises(RemoteError, match=says):
            await call(paths, "ext.probe.prompt", {"id": sid, **params})
    assert adapter.created[0].prompts == []


async def _attention(paths, sid):
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r["attention"] for r in rows if r["sessionId"] == sid)


SESSION_CHANGED = """
import time
from pydantic import BaseModel, RootModel
from hage.extension_api import Hage


class Anything(RootModel):
    root: object


def register(hage: Hage) -> None:
    hage.on("session.changed", lambda p: hage.state.put(f"{time.monotonic_ns():020d}", p.model_dump()))
    hage.rpc("seen", lambda p, call: {"events": [v for _, v in hage.state.items()]}, params=Anything, result=Anything)
"""


async def test_a_changed_row_is_told_to_extensions_as_its_session_id(paths, adapter):
    write_ext(paths.home / "extensions", "changed", daemon=SESSION_CHANGED)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        daemon.store.describe_session(sid, "described")
        await daemon.extensions.drain()
        told = (await call(paths, "ext.changed.seen", {}))["events"]
    assert {"sessionId": sid} in told


async def test_archive_and_unarchive_are_told_to_extensions(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.archive", {"sessionId": sid})
        await call(paths, "session.archive", {"sessionId": sid, "undo": True})
        told = [p for n, p in await seen(paths, daemon) if n == "session.archived"]
    assert told == [
        {"sessionId": sid, "archived": True},
        {"sessionId": sid, "archived": False},
    ]


async def test_an_extension_marks_a_session_unseen_until_it_clears_the_mark(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        before = await _attention(paths, sid)
        await call(paths, "ext.probe.attention", {"id": sid, "value": "unseen"})
        marked = await _attention(paths, sid)
        form = (await call(paths, "ext.probe.session", {"id": sid}))["attention"]
        daemon.store.create_ask(
            ask_id="a_1",
            session_id=sid,
            tool_call_id=None,
            tool_call={},
            options=[],
            created_at=time.time(),
        )
        asked = await _attention(paths, sid)
        daemon.store.cancel_ask("a_1", answered_at=time.time(), reason="test")
        await call(paths, "ext.probe.attention", {"id": sid, "value": None})
        cleared = await _attention(paths, sid)
    assert (before, marked, form, asked, cleared) == (
        "none",
        "unseen-result",
        "unseen",
        "blocked-on-you",
        "none",
    )


async def test_the_unseen_mark_goes_with_the_extension_and_with_the_session(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        a = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        b = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        for sid in (a, b):
            await call(paths, "ext.probe.attention", {"id": sid, "value": "unseen"})
        await call(paths, "session.stop", {"sessionId": a})
        await daemon.sweep()
        await call(paths, "session.forget", {"sessionId": a})
        await daemon.extensions.drain()
        assert daemon.extensions.unseen(a) is False
        await call(paths, "extensions.setOn", {"id": "probe", "on": False})
        assert await _attention(paths, b) == "none"


async def test_a_bad_attention_value_is_an_error(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        with pytest.raises(RemoteError, match="unseen"):
            await call(paths, "ext.probe.attention", {"id": sid, "value": "loud"})


async def test_an_extension_lists_the_pending_asks(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter) as daemon:
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        for ask_id in ("a_1", "a_2"):
            daemon.store.create_ask(
                ask_id=ask_id,
                session_id=sid,
                tool_call_id=None,
                tool_call={"title": ask_id},
                options=[],
                created_at=time.time(),
            )
        daemon.store.cancel_ask("a_1", answered_at=time.time(), reason="test")
        listed = (await call(paths, "ext.probe.pendingAsks", {}))["asks"]
    assert [(a["askId"], a["sessionId"], a["state"]) for a in listed] == [("a_2", sid, "pending")]


async def test_stored_turns_give_each_turns_id_state_source_and_record(paths, tmp_path):
    from test_turn_index import FileAdapter, ends, said, write

    probe(paths)
    adapter = FileAdapter()
    path = tmp_path / "t.jsonl"
    first = {**said("check", "scheduled"), "_meta": {"recordId": "u-1"}}
    write(path, first, ends())
    second = path.stat().st_size
    write(path, said("again"))
    async with running_daemon(paths, adapter) as daemon:
        sid = await _driven(paths, daemon)
        daemon.store.set_transcript(sid, str(path))
        reply = await call(paths, "ext.probe.stored", {"id": sid})
    assert [{k: t[k] for k in ("id", "source", "state", "recordId")} for t in reply["turns"]] == [
        {"id": f"{sid}:0", "source": "scheduled", "state": "completed", "recordId": "u-1"},
        {"id": f"{sid}:{second}", "source": "human", "state": "running", "recordId": None},
    ]
