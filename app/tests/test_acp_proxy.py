"""`hage acp-proxy <session>`: any ACP client as a view of a session hage drives (#182, decided
in #179 items 8–13 and #180).

hage stays the one writer. Each view attaches to the session, replays what hage saw, follows it
live, and drives it as the web does; an ask goes to every view and the first answer wins.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeAdapter, LoopingAdapter, call, running_daemon
from test_background_jobs import foreign, found_session, in_terminal
from test_conversation import toads_python
from test_drive import Refusing
from test_question_tool import FakeHook, HookedFake, one_pending, reply
from test_question_tool import ask as ask_a_question
from test_question_tool import daemon as hooked_daemon

from hage import toad
from hage.acp_proxy import OWN_NAME, Proxy, _question_card, latest_first
from hage.adapters.base import Discovered, OperationUnavailable
from hage.client import TURN_FAILED, RemoteError
from hage.open_trace import Marks
from hage.paths import Paths

OPTIONS = [
    {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
    {"optionId": "no", "name": "Deny", "kind": "reject_once"},
]
TOOL_CALL = {"toolCallId": "t1", "title": "rm -rf build", "kind": "execute"}
WAIT = 5.0


class View:
    """An ACP client on the other end of a proxy's stdio."""

    def __init__(self, paths: Paths, session: str | None, name: str, **options: Any) -> None:
        self.stdin = asyncio.StreamReader()
        self.got: list[dict[str, Any]] = []
        self._changed = asyncio.Event()
        self._ids = 0
        self.proxy = Proxy(paths, session, view=name, write=self._out, **options)
        self.task = asyncio.create_task(self.proxy.run(self.stdin))

    def _out(self, message: dict[str, Any]) -> None:
        self.got.append(message)
        self._changed.set()

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.feed_data((json.dumps(message) + "\n").encode())

    async def until(self, test: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        async with asyncio.timeout(WAIT):
            while True:
                found = next((m for m in self.got if test(m)), None)
                if found is not None:
                    return found
                self._changed.clear()
                await self._changed.wait()

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._ids += 1
        id_ = f"c{self._ids}"
        self.send({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
        return await self.until(lambda m: m.get("id") == id_ and "method" not in m)

    async def result(self, method: str, params: dict[str, Any] | None = None) -> Any:
        reply = await self.request(method, params)
        assert "error" not in reply, reply
        return reply["result"]

    def updates(self) -> list[dict[str, Any]]:
        return [m["params"]["update"] for m in self.got if m.get("method") == "session/update"]

    def texts(self, kind: str) -> list[str]:
        return [u["content"]["text"] for u in self.updates() if u["sessionUpdate"] == kind]

    async def attached(self, sid: str) -> None:
        await self.result("initialize", {"protocolVersion": 1})
        assert (await self.result("session/new", {"cwd": "/tmp", "mcpServers": []}))[
            "sessionId"
        ] == sid
        await self.until(lambda m: _note(m, "live from here"))

    async def close(self) -> None:
        self.stdin.feed_eof()
        async with asyncio.timeout(WAIT):
            await self.task


def _note(message: dict[str, Any], text: str) -> bool:
    update = (message.get("params") or {}).get("update") or {}
    content = update.get("content")
    return isinstance(content, dict) and text in (content.get("text") or "")


async def new_session(paths: Paths, **params: Any) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **params}))[
        "sessionId"
    ]


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0.01)


def test_web_toad_reply_metadata_uses_the_turn_start_not_the_quote(paths, monkeypatch):
    monkeypatch.setenv("HAGE_TOAD_DRAFT", "web")
    sent = []
    proxy = Proxy(paths, "session", view="web", write=sent.append)
    proxy.session = proxy.client_id = "session"
    reply = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "same"}}
    proxy._on_update(
        {"update": {"sessionUpdate": "turn_started", "requestId": "a"}, "transcriptSize": 12}
    )
    proxy._on_update({"update": reply})
    proxy._on_update(
        {"update": {"sessionUpdate": "turn_started", "requestId": "b"}, "transcriptSize": 30}
    )
    proxy._on_update({"update": reply})
    ids = [(m["params"].get("_meta") or {}).get("hage", {}).get("turnId") for m in sent]
    assert "session:12" in ids and ids[-1] == "session:30"
    proxy._on_update(
        {
            "update": {
                "sessionUpdate": "user_message_chunk",
                "provenance": "human",
                "_meta": {"offset": 42},
                "content": {"type": "text", "text": "hello"},
            }
        }
    )
    proxy._on_update({"update": reply})
    assert sent[-1]["params"]["_meta"]["hage"]["turnId"] == "session:42"


# -- the daemon's side ------------------------------------------------------------------


async def test_a_prompt_names_the_view_that_sent_it(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "hi", "from": "acp-proxy", "view": "toad-1"},
        )
        got: list[dict] = []
        await call(
            paths,
            "session.watch",
            {"sessionId": sid, "follow": False},
            on_notification=lambda m, p: got.append(p["update"]),
        )
    started = next(u for u in got if u["sessionUpdate"] == "turn_started")
    assert (started["from"], started["view"], started["prompt"]) == ("acp-proxy", "toad-1", "hi")


async def test_a_view_changes_the_mode_of_a_live_session(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        got: list[dict] = []
        watch = asyncio.create_task(
            call(
                paths,
                "session.watch",
                {"sessionId": sid},
                on_notification=lambda m, p: got.append(p["update"]),
            )
        )
        await settle()
        reply = await call(paths, "session.setMode", {"sessionId": sid, "mode": "plan"})
        await settle()
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        watch.cancel()
    assert reply["mode"] == "plan" and adapter.created[-1].mode == "plan"
    assert next(r for r in rows if r["sessionId"] == sid)["mode"] == "plan"
    assert {"sessionUpdate": "current_mode_update", "currentModeId": "plan"} in [
        {k: u[k] for k in ("sessionUpdate", "currentModeId") if k in u} for u in got
    ]


async def test_a_view_changes_a_config_option_of_a_live_session(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.setConfig", {"sessionId": sid, "config": {"model": "opus"}})
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert adapter.created[-1].config == {"model": "opus"}
    assert next(r for r in rows if r["sessionId"] == sid)["config"] == {"model": "opus"}


async def test_attach_says_what_a_view_needs_and_refuses_a_session_hage_does_not_drive(
    paths: Paths,
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        info = await call(paths, "session.attach", {"sessionId": sid})
        await call(paths, "session.stop", {"sessionId": sid})
        with pytest.raises(Exception, match="not live"):
            await call(paths, "session.attach", {"sessionId": sid})
    assert (info["sessionId"], info["agent"], info["cwd"], info["mode"]) == (
        sid,
        "fake",
        "/tmp",
        "bypassPermissions",
    )
    assert "plan" in info["modes"]


# -- the proxy --------------------------------------------------------------------------


async def test_initialize_offers_load_and_list_and_asks_for_no_login(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        reply = await view.result("initialize", {"protocolVersion": 1})
        await view.close()
    caps = reply["agentCapabilities"]
    assert reply["protocolVersion"] == 1 and reply["authMethods"] == []
    assert caps["loadSession"] is True and "list" in caps["sessionCapabilities"]


async def test_a_view_attaches_and_replays_what_hage_saw_in_acp_kinds_only(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "first", "from": "web"})
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    assert view.texts("user_message_chunk") == ["first"]
    assert [t for t in view.texts("agent_message_chunk") if t][0] == "echo:first"
    kinds = {u["sessionUpdate"] for u in view.updates()}
    assert kinds <= {"user_message_chunk", "agent_message_chunk", "current_mode_update"}
    assert all("view" not in u and "from" not in u for u in view.updates())


async def test_a_view_starts_at_the_latest_compaction_and_shows_its_summary(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("x" * 50)
    adapter = FakeAdapter()
    adapter.records[str(transcript)] = [
        {
            "sessionUpdate": "user_message_chunk",
            "content": {"type": "text", "text": "old"},
            "_meta": {"offset": 0},
        },
        {"sessionUpdate": "compaction", "_meta": {"offset": 10}},
        {
            "sessionUpdate": "compaction",
            "content": {"type": "text", "text": "the summary"},
            "_meta": {"offset": 12},
        },
    ]
    adapter.on_disk.append(
        Discovered(
            agent_session_id="old-1", path=str(transcript), cwd="/tmp", last_activity_at=time.time()
        )
    )
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "new", "from": "web"})
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.until(lambda m: _note(m, "latest compaction"))
        await view.close()
        full = View(paths, sid, "full", full_history=True)
        await full.attached(sid)
        await full.close()

    cards = [u for u in view.updates() if u.get("title") == "Context compacted"]
    assert [c["content"][0]["content"]["text"] for c in cards] == ["the summary"]
    assert cards[0]["status"] == "completed"
    assert view.texts("user_message_chunk") == ["new"]
    assert full.texts("user_message_chunk") == ["old", "new"]


async def test_a_replayed_answer_ending_in_a_code_block_starts_as_an_empty_message(
    paths: Paths,
) -> None:
    """Toad 0.6.20 hid the block under hage's note when the answer was the message's first
    chunk (#216)."""
    answer = 'a table\n\n```python\nprint("hi")\n```'
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": answer, "from": "web"})
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    updates = view.updates()
    at = next(
        i for i, u in enumerate(updates) if (u.get("content") or {}).get("text") == f"echo:{answer}"
    )
    assert updates[at - 1] == {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": ""},
    }
    assert "live from here" in updates[at + 1]["content"]["text"]
    starts = [
        i
        for i, u in enumerate(updates)
        if u["sessionUpdate"] == "agent_message_chunk"
        and (i == 0 or updates[i - 1]["sessionUpdate"] != "agent_message_chunk")
    ]
    assert all(updates[i]["content"]["text"] == "" for i in starts)


async def test_a_long_history_replays_its_latest_part_and_full_history_replays_all(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hage.acp_proxy.REPLAY_LIMIT", 6)
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        for i in range(6):
            await call(paths, "session.prompt", {"sessionId": sid, "text": f"p{i}", "from": "web"})
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
        full = View(paths, sid, "full", full_history=True)
        await full.attached(sid)
        await full.close()

    assert view.texts("user_message_chunk") == ["p4", "p5"]
    assert any(_note(m, "the latest history above") for m in view.got)
    assert full.texts("user_message_chunk") == [f"p{i}" for i in range(6)]


async def test_new_session_reports_the_sessions_mode_as_mode_and_config_option(
    paths: Paths,
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.result("initialize", {"protocolVersion": 1})
        reply = await view.result("session/new", {"cwd": "/tmp", "mcpServers": []})
        await view.close()
    assert reply["modes"]["currentModeId"] == "bypassPermissions"
    assert "plan" in [m["id"] for m in reply["modes"]["availableModes"]]
    mode = next(o for o in reply["configOptions"] if o["id"] == "mode")
    assert mode["currentValue"] == "bypassPermissions" and mode["category"] == "mode"


async def test_a_prompt_from_one_view_shows_in_the_other_and_not_twice_in_its_own(
    paths: Paths,
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        a, b = View(paths, sid, "a"), View(paths, sid, "b")
        await a.attached(sid)
        await b.attached(sid)
        reply = await a.result(
            "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]}
        )
        await b.until(lambda m: _note(m, "echo:go"))
        await a.close()
        await b.close()
    assert reply == {"stopReason": "end_turn"}
    assert b.texts("user_message_chunk") == ["go"]
    assert a.texts("user_message_chunk") == []
    assert "echo:go" in a.texts("agent_message_chunk")


def _live(message: dict[str, Any]) -> bool:
    meta = (message.get("params") or {}).get("_meta") or {}
    return message.get("method") == "session/update" and bool((meta.get("hage") or {}).get("live"))


@pytest.mark.parametrize("method", ["session/new", "session/load"])
async def test_one_update_marks_where_the_replay_ends_and_the_view_is_live(
    paths: Paths, method: str
) -> None:
    """Toad waits for this mark before the Conversation tab takes typed input (#560)."""
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "before", "from": "web"})
        view = View(paths, sid, "toad")
        await view.result("initialize", {"protocolVersion": 1})
        await view.result(method, {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        await view.until(_live)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "after", "from": "web"})
        await view.until(lambda m: _note(m, "echo:after"))
        await view.close()
    marks = [i for i, m in enumerate(view.got) if _live(m)]
    assert len(marks) == 1
    texts = [
        (i, m["params"]["update"].get("content", {}).get("text") or "")
        for i, m in enumerate(view.got)
        if m.get("method") == "session/update"
    ]
    assert max(i for i, t in texts if t == "echo:before") < marks[0]
    assert min(i for i, t in texts if t == "echo:after") > marks[0]
    assert "live from here" in view.got[marks[0]]["params"]["update"]["content"]["text"]


def _replayed(message: dict[str, Any]) -> bool:
    meta = (message.get("params") or {}).get("_meta") or {}
    return bool((meta.get("hage") or {}).get("replay"))


@pytest.mark.parametrize("method", ["session/new", "session/load"])
async def test_each_replayed_update_is_marked_and_no_live_one_is(paths: Paths, method: str) -> None:
    """hage's Toad patch draws the marked updates with fewer repaints (#561)."""
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        for text in ("one", "two"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": text, "from": "web"})
        view = View(paths, sid, "toad")
        await view.result("initialize", {"protocolVersion": 1})
        await view.result(method, {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        await view.until(_live)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "after", "from": "web"})
        await view.until(lambda m: _note(m, "echo:after"))
        await view.close()
    updates = [m for m in view.got if m.get("method") == "session/update"]
    mark = next(i for i, m in enumerate(updates) if _live(m))
    assert all(_replayed(m) for m in updates[:mark])
    assert not any(_replayed(m) for m in updates[mark:])
    assert any(_note(m, "echo:two") for m in updates[:mark])


def _msg(body: dict[str, Any]) -> dict[str, Any]:
    return {"method": "session/update", "params": {"sessionId": "s", "update": body}}


def _text(kind: str, text: str) -> dict[str, Any]:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


def test_latest_first_cuts_at_the_latest_user_message_with_enough_after_it() -> None:
    turn = [_text("user_message_chunk", "u"), _text("agent_message_chunk", "a")]
    messages = [_msg(b) for b in turn * 30]
    assert latest_first(messages, tail=40) == 20
    assert latest_first(messages[:20], tail=40) is None
    assert latest_first([_msg(_text("agent_message_chunk", "a"))] * 60) is None


def test_latest_first_skips_a_cut_that_a_tool_call_spans() -> None:
    turn = [_text("user_message_chunk", "u"), _text("agent_message_chunk", "a")]

    def tool(kind: str, call: str) -> dict[str, Any]:
        return {"sessionUpdate": kind, "toolCallId": call, "title": call, "status": "completed"}

    # The call starts at 10 and its update comes at 31: the user message at 11 is inside it.
    bodies = turn * 5 + [tool("tool_call", "span")] + turn * 10 + [tool("tool_call_update", "span")]
    bodies += turn * 10
    messages = [_msg(b) for b in bodies]
    assert len(messages) == 52
    assert latest_first(messages, tail=40) == 8


def test_latest_first_cuts_a_single_long_turn_at_a_widget_boundary() -> None:
    """A turn with no user message after its first one still splits: at a tool card's start, or
    at an agent message after a block that ended. No call's messages are cut apart (#746)."""
    bodies = [_text("user_message_chunk", "u")]
    for n in range(40):
        bodies += [
            _text("agent_message_chunk", f"reading {n}"),
            {"sessionUpdate": "tool_call", "toolCallId": f"scan-{n}", "status": "in_progress"},
            {"sessionUpdate": "tool_call", "toolCallId": f"check-{n}", "status": "in_progress"},
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": f"check-{n}",
                "status": "completed",
            },
            {"sessionUpdate": "tool_call_update", "toolCallId": f"scan-{n}", "status": "completed"},
            _text("agent_message_chunk", f"done {n}"),
        ]
    messages = [_msg(b) for b in bodies]
    cut = latest_first(messages, tail=40)
    assert bodies[cut] == {
        "sessionUpdate": "tool_call",
        "toolCallId": "scan-33",
        "status": "in_progress",
    }


async def test_latest_first_sends_the_tail_first_and_the_older_history_after_it(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The view reads the same history in the same order; only the wire order differs (#746)."""
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        for i in range(30):
            await call(paths, "session.prompt", {"sessionId": sid, "text": f"p{i}", "from": "web"})
        plain = View(paths, sid, "toad")
        await plain.attached(sid)
        await plain.close()
        monkeypatch.setenv("HAGE_TOAD_LATEST", "1")
        latest = View(paths, sid, "toad")
        await latest.attached(sid)
        await latest.until(lambda m: _fill_end(m))
        await latest.close()
    wire = [m for m in latest.got if m.get("method") == "session/update"]
    ends = [i for i, m in enumerate(wire) if _fill_end(m)]
    assert len(ends) == 1
    fill = [i for i, m in enumerate(wire) if _filled(m)]
    tail = [i for i, m in enumerate(wire) if i < ends[0] and not _filled(m)]
    assert fill and tail
    assert max(tail) < min(fill) < ends[0]
    assert [i for i, m in enumerate(wire) if _live(m) and _tailed(m)] == [tail[-1]]
    head = [wire[i] for i in fill]
    rest = [wire[i] for i in tail]
    assert [m["params"]["update"] for m in head + rest] == [
        m["params"]["update"] for m in plain.got if m.get("method") == "session/update"
    ]
    assert not any(_replayed(m) for m in wire[ends[0] :])


@pytest.mark.parametrize("full", [False, True], ids=["limit", "full-history"])
async def test_latest_first_selects_the_events_a_plain_replay_selects(
    paths: Paths, monkeypatch: pytest.MonkeyPatch, full: bool
) -> None:
    """The history limit and Full history pick the same events; only their wire order differs."""
    monkeypatch.setattr("hage.acp_proxy.REPLAY_LIMIT", 60)
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        for i in range(30):
            await call(paths, "session.prompt", {"sessionId": sid, "text": f"p{i}", "from": "web"})
        plain = View(paths, sid, "toad", full_history=full)
        await plain.attached(sid)
        await plain.close()
        monkeypatch.setenv("HAGE_TOAD_LATEST", "1")
        latest = View(paths, sid, "toad", full_history=full)
        await latest.attached(sid)
        await latest.until(lambda m: _fill_end(m))
        await latest.close()
    wire = [m for m in latest.got if m.get("method") == "session/update"]
    end = next(i for i, m in enumerate(wire) if _fill_end(m))
    tail = [m for m in wire[:end] if not _filled(m)]
    head = [m for m in wire[:end] if _filled(m)]
    assert head and tail, "the replay did not split"
    got = [m["params"]["update"] for m in head + tail]
    want = [m["params"]["update"] for m in plain.got if m.get("method") == "session/update"]
    assert got == want
    trimmed = any(_note(m, "the latest history above") for m in plain.got)
    assert trimmed is (not full)


def _fill_end(message: dict[str, Any]) -> bool:
    meta = (message.get("params") or {}).get("_meta") or {}
    return message.get("method") == "session/update" and bool(
        (meta.get("hage") or {}).get("fillEnd")
    )


def _filled(message: dict[str, Any]) -> bool:
    meta = (message.get("params") or {}).get("_meta") or {}
    return bool((meta.get("hage") or {}).get("fill"))


def _tailed(message: dict[str, Any]) -> bool:
    meta = (message.get("params") or {}).get("_meta") or {}
    return bool((meta.get("hage") or {}).get("tail"))


async def test_without_the_toad_patch_the_replay_keeps_its_order(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HAGE_TOAD_LATEST", raising=False)
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        for i in range(30):
            await call(paths, "session.prompt", {"sessionId": sid, "text": f"p{i}", "from": "web"})
        view = View(paths, sid, "acp")
        await view.attached(sid)
        await view.close()
    assert not any(_filled(m) or _fill_end(m) for m in view.got)


async def test_a_resumed_view_replays_nothing_and_marks_no_update(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "before", "from": "web"})
        view = View(paths, sid, "toad")
        await view.result("initialize", {"protocolVersion": 1})
        await view.result("session/resume", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "after", "from": "web"})
        await view.until(lambda m: _note(m, "echo:after"))
        await view.close()
    assert not any(_replayed(m) for m in view.got)


async def test_a_turn_that_fails_after_it_started_is_not_called_unsent_or_a_refusal(
    paths: Paths,
) -> None:
    """agy can answer in full and then report "The stream was interrupted"."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        turn = adapter.created[0].hold_turn()
        prompt = asyncio.ensure_future(
            view.result(
                "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]}
            )
        )
        await view.until(lambda m: _note(m, "echo:go"))
        turn.set_exception(OperationUnavailable("The stream was interrupted."))
        reply = await prompt
        await view.close()
    notes = [t for t in view.texts("agent_message_chunk") if t.startswith("\n_[hage]")]
    assert reply == {"stopReason": "end_turn"}
    assert notes[-1] == "\n_[hage] the turn failed: The stream was interrupted._\n"
    assert not any("not sent" in t for t in notes)


async def test_a_failed_turn_a_view_sent_says_its_error_once(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        turn = adapter.created[0].hold_turn()
        prompt = asyncio.ensure_future(
            view.result(
                "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]}
            )
        )
        await view.until(lambda m: _note(m, "echo:go"))
        turn.set_exception(OperationUnavailable("Upgrade your plan to continue"))
        await prompt
        await settle()
        await view.close()
    failed = [t for t in view.texts("agent_message_chunk") if "the turn failed" in t]
    assert failed == ["\n_[hage] the turn failed: Upgrade your plan to continue_\n"]


async def test_a_failed_turn_this_proxy_sent_is_noted_once_when_its_start_came_first(
    paths: Paths, monkeypatch
) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {"sessionUpdate": "turn_started", "requestId": "r1", "from": "acp-proxy", "view": "toad"},
        {
            "sessionUpdate": "turn_ended",
            "requestId": "r1",
            "outcome": "unknown",
            "error": "Upgrade your plan to continue",
        },
    )

    async def refused(method: str, params: dict[str, Any]) -> None:
        raise RemoteError(TURN_FAILED, "Upgrade your plan to continue")

    monkeypatch.setattr(proxy, "_attached", lambda: "s_1")
    monkeypatch.setattr(proxy, "_call", refused)
    await proxy.session_prompt({"prompt": [{"type": "text", "text": "go"}]})
    failed = [m for m in sent if "the turn failed" in json.dumps(m)]
    assert len(failed) == 1


def _turn_cards(view: View) -> list[dict[str, Any]]:
    return [u for u in view.updates() if str(u.get("toolCallId", "")).startswith("hage-turn-")]


async def test_a_drive_prompt_from_an_agent_session_names_the_session_in_toad(paths: Paths) -> None:
    """A turn an agent session started through Drive is that session's prompt, not an extension's (#806)."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        await call(paths, "settings.set", {"agentAccess": {"drive": True}})
        await new_session(paths, name="build-api")
        caller = adapter.created[-1].agent_session_id
        target = await new_session(paths)
        view = View(paths, target, "toad")
        await view.attached(target)
        turn = adapter.created[-1].hold_turn()
        await call(
            paths,
            "session.prompt",
            {"sessionId": target, "text": "hi", "wait": False, "env": {"FAKE_SESSION_ID": caller}},
        )
        await settle()
        [start] = _turn_cards(view)
        turn.set_result("end_turn")
        await view.close()
    assert start["title"] == 'Turn running (from session "build-api")'
    assert start["content"][0]["content"]["text"] == "hi"
    assert view.texts("user_message_chunk") == []


async def test_a_turn_another_view_started_shows_as_a_running_card_until_it_ends(
    paths: Paths,
) -> None:
    """Toad 0.6.20 shows busy only for its own `session/prompt` (#228)."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        turn = adapter.created[0].hold_turn()
        await call(
            paths, "session.prompt", {"sessionId": sid, "text": "go", "from": "web", "wait": False}
        )
        await view.until(lambda m: _note(m, "echo:go"))
        [start] = _turn_cards(view)
        turn.set_result("end_turn")
        await view.until(
            lambda m: (
                m.get("params", {}).get("update", {}).get("toolCallId") == start["toolCallId"]
                and m["params"]["update"].get("status") == "completed"
            )
        )
        await view.close()
    assert start["sessionUpdate"] == "tool_call" and start["status"] == "in_progress"
    assert start["title"] == "Turn running (from web)"


async def test_a_scheduled_prompt_shows_as_a_turn_card_with_its_prompt_not_as_yours(
    paths: Paths, tmp_path: Path
) -> None:
    from test_scheduled_prompts import cost, scheduled, write

    transcript = tmp_path / "t.jsonl"
    adapter = LoopingAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        write(transcript, scheduled("Say PING."))
        agent = adapter.created[0]
        agent.emit(
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m1",
                "content": {"type": "text", "text": "PING"},
            }
        )
        await view.until(lambda m: _note(m, "PING"))
        [start] = _turn_cards(view)
        agent.emit(cost(9))
        await view.until(
            lambda m: m.get("params", {}).get("update", {}).get("status") == "completed"
        )
        await view.close()
    assert start["title"] == "Turn running (from scheduled)"
    assert start["content"][0]["content"]["text"] == "Say PING."
    assert view.texts("user_message_chunk") == []


async def test_a_turn_an_extension_started_is_a_card_with_its_prompt_not_typed_text(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as daemon:
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        turn = adapter.created[0].hold_turn()
        await daemon.extension_prompt(
            sid,
            "A note from s_a.",
            extension="agent-messages",
            sender="s_a",
            hop=1,
            if_idle=True,
            wake=False,
            channel=False,
            queue=False,
        )
        await view.until(lambda m: _note(m, "echo:A note from s_a."))
        [start] = _turn_cards(view)
        turn.set_result("end_turn")
        await view.close()
    assert start["title"] == "Turn running (from the extension agent-messages)"
    assert start["content"][0]["content"]["text"] == "A note from s_a."
    assert view.texts("user_message_chunk") == []


PREAMBLE = "You continue work that a claude agent session started. Its context is handed over in the file /h/x/handoff.md (9 characters). Read it before you answer. It is background, not a request.\n\n"


def _replay_updates(proxy: Proxy, *updates: dict[str, Any]) -> None:
    proxy._replaying = True
    for update in updates:
        proxy._on_daemon("session/update", {"seq": 1, "update": update})
    proxy._show_turns()
    proxy._replaying = False


def _cards_of(sent: list[dict[str, Any]], request_id: str) -> list[dict[str, Any]]:
    return [
        m["params"]["update"]
        for m in sent
        if m.get("params", {}).get("update", {}).get("toolCallId") == f"hage-turn-{request_id}"
    ]


def test_a_replayed_ended_extension_turn_is_a_completed_card_with_its_prompt(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {
            "sessionUpdate": "turn_started",
            "requestId": "r1",
            "from": "extension",
            "extension": "agent-messages",
            "prompt": "A note from s_a.",
            "handoffLine": PREAMBLE.rstrip(),
        },
        {"sessionUpdate": "turn_ended", "requestId": "r1", "stopReason": "end_turn"},
    )
    [card, done] = _cards_of(sent, "r1")
    assert done["status"] == "completed"
    assert card["title"] == "Turn running (from the extension agent-messages)"
    assert card["content"][0]["content"]["text"] == (PREAMBLE.rstrip() + "\n\nA note from s_a.")
    assert not any(m["params"]["update"]["sessionUpdate"] == "user_message_chunk" for m in sent)


def test_a_replayed_ended_extension_turn_card_comes_before_the_reply(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {
            "sessionUpdate": "turn_started",
            "requestId": "r1",
            "from": "extension",
            "prompt": "A note from s_a.",
        },
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Got it."}},
        {"sessionUpdate": "turn_ended", "requestId": "r1", "stopReason": "end_turn"},
    )
    updates = [m["params"]["update"] for m in sent]
    card = [i for i, u in enumerate(updates) if u.get("toolCallId") == "hage-turn-r1"]
    reply = next(
        i
        for i, u in enumerate(updates)
        if u.get("sessionUpdate") == "agent_message_chunk" and u["content"]["text"] == "Got it."
    )
    assert updates[card[0]]["status"] == "in_progress" and card[0] < reply
    assert updates[card[-1]]["status"] == "completed" and reply < card[-1]


def test_a_seed_with_no_handoff_line_shows_no_handoff(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {
            "sessionUpdate": "turn_started",
            "requestId": "r1",
            "from": "web",
            "prompt": "go on",
            "seed": PREAMBLE + "<handoff>...</handoff>",
        },
        {"sessionUpdate": "turn_ended", "requestId": "r1", "stopReason": "end_turn"},
    )
    texts = [m["params"]["update"].get("content", {}).get("text", "") for m in sent]
    assert not any("You continue work" in t for t in texts)


def test_a_replayed_failed_extension_turn_is_a_failed_card(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {"sessionUpdate": "turn_started", "requestId": "r1", "from": "extension", "prompt": "x"},
        {"sessionUpdate": "turn_ended", "requestId": "r1", "outcome": "unknown"},
    )
    [_, done] = _cards_of(sent, "r1")
    assert done["status"] == "failed"


def test_a_replayed_refused_person_turn_says_its_error_after_its_prompt(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {"sessionUpdate": "turn_started", "requestId": "r1", "from": "cli", "prompt": "Reply OK"},
        {
            "sessionUpdate": "turn_ended",
            "requestId": "r1",
            "outcome": "unknown",
            "error": "Upgrade your plan to continue",
        },
    )
    texts = [
        m["params"]["update"]["content"]["text"]
        for m in sent
        if m["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
    ]
    assert "\n_[hage] the turn failed: Upgrade your plan to continue_\n" in texts


async def test_a_view_attaching_after_a_refused_first_turn_sees_its_prompt_and_error(
    paths: Paths,
) -> None:
    async with running_daemon(paths, Refusing()) as d:
        sid = await new_session(paths)
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "Reply OK", "wait": False, "from": "cli"},
        )
        while d.live[sid].turns:
            await asyncio.sleep(0.01)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    assert view.texts("user_message_chunk") == ["Reply OK"]
    assert "\n_[hage] the turn failed: Upgrade your plan to continue_\n" in view.texts(
        "agent_message_chunk"
    )


def test_a_replayed_open_extension_turn_keeps_the_running_card(paths: Paths) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {"sessionUpdate": "turn_started", "requestId": "r1", "from": "extension", "prompt": "x"},
    )
    [card] = _cards_of(sent, "r1")
    assert card["status"] == "in_progress"


def test_a_replayed_ended_person_turn_shows_no_card_and_its_seed_as_the_handoff_line(
    paths: Paths,
) -> None:
    sent: list[dict[str, Any]] = []
    proxy = Proxy(paths, "s_1", view="toad", write=sent.append)
    _replay_updates(
        proxy,
        {
            "sessionUpdate": "turn_started",
            "requestId": "r1",
            "from": "web",
            "prompt": "go on",
            "handoffLine": PREAMBLE.strip(),
        },
        {"sessionUpdate": "turn_ended", "requestId": "r1", "stopReason": "end_turn"},
    )
    assert _cards_of(sent, "r1") == []
    texts = [
        m["params"]["update"]["content"]["text"]
        for m in sent
        if m["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
    ]
    assert "\n_[hage] " + PREAMBLE.strip() + "_\n" in texts
    typed = [
        m["params"]["update"]["content"]["text"]
        for m in sent
        if m["params"]["update"]["sessionUpdate"] == "user_message_chunk"
    ]
    assert typed == ["go on"]


def test_a_seed_is_not_a_typed_prompt_for_the_history(paths: Paths) -> None:
    proxy = Proxy(paths, "s_1", view="toad", write=lambda m: None)
    proxy._on_daemon(
        "session/update",
        {
            "at": 15.0,
            "update": {
                "sessionUpdate": "turn_started",
                "requestId": "r1",
                "from": "web",
                "prompt": "go on",
                "handoffLine": PREAMBLE.strip(),
            },
        },
    )
    assert proxy._typed == [("go on", 15.0)]


async def test_a_session_an_extension_woke_says_so_before_the_turn_it_woke_for(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as daemon:
        sid = await new_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        await daemon.extension_prompt(
            sid,
            "Wake up.",
            extension="agent-messages",
            sender="s_a",
            hop=1,
            if_idle=True,
            wake=True,
            wake_note="woken by an agent message from s_a",
            channel=False,
            queue=False,
        )
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    notes = view.texts("agent_message_chunk")
    woken = next(i for i, t in enumerate(notes) if "woken by an agent message from s_a" in t)
    assert notes[woken] == "\n_[hage] woken by an agent message from s_a_\n"
    assert woken < next(i for i, t in enumerate(notes) if "echo:Wake up." in t)


async def test_a_view_shows_no_card_for_its_own_turn(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.result(
            "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]}
        )
        await settle()
        await view.close()
    assert _turn_cards(view) == []


async def test_a_view_that_attaches_mid_turn_shows_one_card_and_none_for_ended_turns(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "done", "from": "web"})
        turn = adapter.created[0].hold_turn()
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "busy", "from": "cli", "wait": False},
        )
        view = View(paths, sid, "toad")
        await view.attached(sid)
        [start] = _turn_cards(view)
        turn.set_result("cancelled")
        await view.until(
            lambda m: (
                m.get("params", {}).get("update", {}).get("status") == "completed"
                and _turn_cards(view)[-1] is not start
            )
        )
        await view.close()
    assert start["title"] == "Turn running (from cli)"
    assert [c["status"] for c in _turn_cards(view)] == ["in_progress", "completed"]


async def test_a_resumed_view_shows_the_turn_that_runs(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        turn = adapter.created[0].hold_turn()
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "busy", "from": "web", "wait": False},
        )
        view = View(paths, sid, "toad")
        await view.result("initialize", {"protocolVersion": 1})
        await view.result("session/resume", {"sessionId": sid, "cwd": "/tmp"})
        [start] = _turn_cards(view)
        turn.set_result("end_turn")
        await view.until(lambda m: len(_turn_cards(view)) == 2)
        await view.close()
    assert start["status"] == "in_progress" and start["title"] == "Turn running"
    assert _turn_cards(view)[1]["status"] == "completed"


async def test_a_view_shows_the_turn_that_runs_when_the_replay_cut_its_start(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#473: the replay limit can cut a long turn's `turn_started`."""
    monkeypatch.setattr("hage.acp_proxy.REPLAY_LIMIT", 6)
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        agent = adapter.created[0]
        turn = agent.hold_turn()
        await call(
            paths,
            "session.prompt",
            {"sessionId": sid, "text": "busy", "from": "web", "wait": False},
        )
        for i in range(10):
            agent.emit(
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": f"m{i}",
                    "content": {"type": "text", "text": f"t{i}"},
                }
            )
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        [start] = _turn_cards(view)
        turn.set_result("end_turn")
        await view.until(lambda m: len(_turn_cards(view)) == 2)
        await view.close()
    assert view.texts("user_message_chunk") == []
    assert start["status"] == "in_progress" and start["title"] == "Turn running"
    assert _turn_cards(view)[1]["status"] == "completed"


async def test_web_toad_keeps_the_turn_identity_when_a_long_replay_cuts_its_start(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HAGE_TOAD_DRAFT", "web")
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as daemon:
        sid = await new_session(paths)
        agent = adapter.created[0]
        turn = agent.hold_turn()
        await call(paths, "session.prompt", {"sessionId": sid, "text": "work", "wait": False})
        for i in range(270):
            agent.emit(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": f"call-{i}",
                    "title": "work",
                    "status": "completed",
                }
            )
        agent.emit(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Please approve this."},
            }
        )
        turn.set_result("end_turn")
        await settle()
        start = next(
            e
            for e in daemon.journal.read(sid).entries
            if e["update"]["sessionUpdate"] == "turn_started"
        )
        expected = f"{sid}:{start['transcriptSize'] if start['transcriptSize'] is not None else start['update']['requestId']}"
        view = View(paths, sid, "web")
        try:
            await view.attached(sid)
            reply = next(m for m in view.got if _note(m, "Please approve this."))
            assert reply["params"]["_meta"]["hage"]["turnId"] == expected
            assert len(_turn_cards(view)) == 0
        finally:
            await view.close()


async def test_an_ask_goes_to_every_view_and_the_first_answer_wins(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        a, b = View(paths, sid, "a"), View(paths, sid, "b")
        await a.attached(sid)
        await b.attached(sid)
        asked = asyncio.create_task(adapter.created[-1].request_permission(TOOL_CALL, OPTIONS))
        ask_a = await a.until(lambda m: m.get("method") == "session/request_permission")
        ask_b = await b.until(lambda m: m.get("method") == "session/request_permission")
        a.send(
            {
                "jsonrpc": "2.0",
                "id": ask_a["id"],
                "result": {"outcome": {"outcome": "selected", "optionId": "yes"}},
            }
        )
        assert await asyncio.wait_for(asked, WAIT) == {"outcome": "selected", "optionId": "yes"}
        cancel = await b.until(lambda m: m.get("method") == "$/cancel_request")
        b.send(
            {
                "jsonrpc": "2.0",
                "id": ask_b["id"],
                "result": {"outcome": {"outcome": "selected", "optionId": "no"}},
            }
        )
        await b.until(lambda m: _note(m, "too late"))
        asks = await call(paths, "ask.pending", {"sessionId": sid})
        await a.close()
        await b.close()
    assert ask_a["params"]["sessionId"] == sid and ask_a["params"]["options"] == OPTIONS
    assert cancel["params"] == {"requestId": ask_b["id"]}
    assert asks["asks"] == []
    answered = next(r for r in asks["recentlyResolved"] if r["askId"])
    assert answered["state"] == "answered"


async def test_an_ask_open_before_a_view_attaches_reaches_it(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        asked = asyncio.create_task(adapter.created[-1].request_permission(TOOL_CALL, OPTIONS))
        await settle()
        view = View(paths, sid, "late")
        await view.attached(sid)
        ask = await view.until(lambda m: m.get("method") == "session/request_permission")
        view.send(
            {
                "jsonrpc": "2.0",
                "id": ask["id"],
                "result": {"outcome": {"outcome": "selected", "optionId": "no"}},
            }
        )
        assert await asyncio.wait_for(asked, WAIT) == {"outcome": "selected", "optionId": "no"}
        await view.close()
    assert len([m for m in view.got if m.get("method") == "session/request_permission"]) == 1


class LateViewHook(FakeHook):
    # `ask.handBack` takes a main agent's ask only from an agent with its own dialog and a deadline.
    hands_back_to_dialog = True
    ask_deadline = 600.0

    def __init__(self, how: str) -> None:
        self.how = how

    def read(self, event, payload, parent_pid):
        hook = super().read(event, payload, parent_pid)
        if payload.get("toolCallId") != "q1":
            return hook
        if self.how == "observed":
            return replace(hook, action="observe", options=[])
        return replace(hook, hand_back=self.how == "handed back at once")


@pytest.mark.parametrize("how", ["held", "observed", "handed back at once", "handed back later"])
async def test_a_late_view_opens_a_dialog_only_for_an_ask_hage_holds(
    paths: Paths, how: str
) -> None:
    adapter = HookedFake()
    adapter.hook = LateViewHook(how)
    async with hooked_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/omp-ws"}))[
            "sessionId"
        ]
        reader, first = await ask_a_question(paths)
        found = await one_pending(paths)
        if how == "handed back later":
            await call(paths, "ask.handBack", {"askId": found["askId"]})
        if how != "held":
            await reply(reader)
        _, second = await ask_a_question(paths, toolCallId="q2")
        view = View(paths, sid, "late")
        await view.attached(sid)
        await view.until(lambda m: m.get("method") == "session/request_permission")
        await settle()
        listed = (await call(paths, "ask.pending", {"sessionId": sid}))["asks"]
        await view.close()
        first.close()
        second.close()
    held = [a["askId"] for a in listed if a["held"]]
    assert len(listed) == 2 and len(held) == (2 if how == "held" else 1)
    dialogs = [m for m in view.got if m.get("method") == "session/request_permission"]
    assert sorted(m["params"]["toolCall"]["toolCallId"] for m in dialogs) == sorted(
        f"hage-question-{ask_id}-0" for ask_id in held
    )


async def test_an_interrupt_from_a_view_closes_the_open_ask_in_every_view(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        asked = asyncio.create_task(adapter.created[-1].request_permission(TOOL_CALL, OPTIONS))
        ask = await view.until(lambda m: m.get("method") == "session/request_permission")
        view.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
        assert await asyncio.wait_for(asked, WAIT) == {"outcome": "cancelled"}
        cancel = await view.until(lambda m: m.get("method") == "$/cancel_request")
        await view.close()
    assert adapter.created[-1].cancelled
    assert cancel["params"] == {"requestId": ask["id"]}


# claude-agent-acp's AskUserQuestion form: one choice, then several (#425).
QUESTION_FORM = {
    "type": "object",
    "properties": {
        "question_0": {
            "type": "string",
            "title": "Colour",
            "description": "Which colour?",
            "oneOf": [
                {"const": "Blue", "title": "Blue"},
                {"const": "Red", "title": "Red", "description": "warm"},
            ],
        },
        "question_0_custom": {"type": "string", "title": "Other"},
        "question_1": {
            "type": "array",
            "description": "Which sizes?",
            "items": {
                "anyOf": [
                    {"const": "S", "title": "S"},
                    {"const": "M", "title": "M"},
                    {"const": "L", "title": "L"},
                ]
            },
        },
        "question_1_custom": {"type": "string", "title": "Other"},
    },
}


def dialogs(view: View) -> list[dict[str, Any]]:
    return [m for m in view.got if m.get("method") == "session/request_permission"]


async def dialog(view: View, n: int) -> dict[str, Any]:
    """The n-th dialog this view got, from 1."""
    await view.until(lambda m: len(dialogs(view)) >= n)
    return dialogs(view)[n - 1]


def pick(view: View, shown: dict[str, Any], name: str) -> None:
    option = next(o for o in shown["params"]["options"] if o["name"] == name)
    view.send(
        {
            "jsonrpc": "2.0",
            "id": shown["id"],
            "result": {"outcome": {"outcome": "selected", "optionId": option["optionId"]}},
        }
    )


def names(shown: dict[str, Any]) -> list[str]:
    return [o["name"] for o in shown["params"]["options"]]


def card_text(shown: dict[str, Any]) -> str:
    return shown["params"]["toolCall"]["content"][0]["content"]["text"]


async def typed(view: View, text: str) -> dict[str, Any]:
    return await view.result(
        "session/prompt",
        {"sessionId": view.proxy.session, "prompt": [{"type": "text", "text": text}]},
    )


async def asked_question(paths: Paths, adapter: FakeAdapter) -> tuple[View, asyncio.Task]:
    sid = await new_session(paths)
    view = View(paths, sid, "toad")
    await view.attached(sid)
    asked = asyncio.create_task(
        adapter.created[-1].elicit("Please answer the following questions.", QUESTION_FORM)
    )
    return view, asked


async def test_a_question_is_one_dialog_per_question_with_its_choices_as_buttons(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        first = await dialog(view, 1)
        pick(view, first, "Red")
        second = await dialog(view, 2)
        pick(view, second, "☐ M")
        third = await dialog(view, 3)
        pick(view, third, "☐ S")
        fourth = await dialog(view, 4)
        pick(view, fourth, "Done (2 checked)")
        assert await asyncio.wait_for(asked, WAIT) == {
            "action": "accept",
            "content": {"question_0": "Red", "question_1": ["S", "M"]},
        }
        await view.close()
    kinds = {o["kind"] for d in dialogs(view) for o in d["params"]["options"]}
    assert kinds <= {"allow_once", "reject_once"}
    assert names(first) == ["Blue", "Red", OWN_NAME, "Decline"]
    assert first["params"]["toolCall"]["title"] == "Colour: Which colour?"
    assert "**Red**: warm" in card_text(first) and "Question 1 of 2" in card_text(first)
    assert "**Not in the list?**" in card_text(first)
    assert names(second) == ["☐ S", "☐ M", "☐ L", OWN_NAME, "Decline"]
    assert names(third) == ["☐ S", "☑ M", "☐ L", "Done (1 checked)", OWN_NAME, "Decline"]
    assert "☑ **M**" in card_text(third)
    assert names(fourth)[:3] == ["☑ S", "☑ M", "☐ L"]


async def test_a_pick_on_a_checked_choice_clears_it(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        pick(view, await dialog(view, 1), "Blue")
        pick(view, await dialog(view, 2), "☐ M")
        pick(view, await dialog(view, 3), "☑ M")
        cleared = await dialog(view, 4)
        pick(view, cleared, "☐ L")
        pick(view, await dialog(view, 5), "Done (1 checked)")
        assert await asyncio.wait_for(asked, WAIT) == {
            "action": "accept",
            "content": {"question_0": "Blue", "question_1": ["L"]},
        }
        await view.close()
    assert names(cleared) == ["☐ S", "☐ M", "☐ L", OWN_NAME, "Decline"]


def test_a_choice_label_is_escaped_in_the_card() -> None:
    card = _question_card(
        "a", {"question": "Which?"}, 0, 1, ["12 pt-* sessions"], {"12 pt-* sessions": "a_b"}, []
    )
    assert "- **12 pt-\\* sessions**: a\\_b" in card["content"][0]["content"]["text"]


async def test_an_own_answer_is_the_next_prompt_the_view_sends_not_a_turn(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        pick(view, await dialog(view, 1), OWN_NAME)
        await view.until(lambda m: _note(m, 'type your answer to "Which colour?"'))
        reply = await typed(view, "Teal")
        pick(view, await dialog(view, 2), "☐ S")
        pick(view, await dialog(view, 3), OWN_NAME)
        await typed(view, "XL")
        assert await asyncio.wait_for(asked, WAIT) == {
            "action": "accept",
            "content": {
                "question_0_custom": "Teal",
                "question_1": ["S"],
                "question_1_custom": "XL",
            },
        }
        await view.close()
    assert reply == {"stopReason": "end_turn"}
    assert adapter.created[-1].prompts == []


async def test_decline_in_any_dialog_declines_the_question(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        pick(view, await dialog(view, 1), "Blue")
        pick(view, await dialog(view, 2), "Decline")
        assert await asyncio.wait_for(asked, WAIT) == {"action": "decline"}
        await view.close()
    assert len(dialogs(view)) == 2


async def test_a_question_answered_elsewhere_stops_the_flow_and_the_own_answer_wait(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        pick(view, await dialog(view, 1), OWN_NAME)
        await view.until(lambda m: _note(m, "type your answer"))
        [ask] = (await call(paths, "ask.pending", {"sessionId": view.proxy.session}))["asks"]
        await call(
            paths,
            "ask.answer",
            {
                "askId": ask["askId"],
                "kind": "answer",
                "answers": {"Which colour?": "Blue", "Which sizes?": "S"},
            },
        )
        await view.until(lambda m: _note(m, "answered in another view"))
        reply = await typed(view, "Teal")
        assert await asyncio.wait_for(asked, WAIT) == {
            "action": "accept",
            "content": {"question_0": "Blue", "question_1": ["S"]},
        }
        await view.close()
    assert reply == {"stopReason": "end_turn"}
    assert adapter.created[-1].prompts == ["Teal"]
    assert len(dialogs(view)) == 1


ASKING_AGENT = """
import json, sys
dialog, out = json.loads(sys.argv[1]), sys.argv[2]
for line in sys.stdin:
    message = json.loads(line)
    if message.get("id") == "ask":
        open(out, "w").write(line)
        continue
    if message.get("method") == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
    elif message.get("method") == "session/new":
        result = {"sessionId": "s"}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    if message.get("method") == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": "ask", "method": "session/request_permission",
                          "params": {**dialog, "sessionId": "s"}}), flush=True)
"""

SHOWN_IN_TOAD = """
import asyncio, sys
from toad.app import ToadApp

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {}, "run_command": {"*": f"{sys.executable} {sys.argv[1]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(2)
        for strip in app.screen._compositor.render_strips():
            print(strip.text.rstrip())
        await pilot.press("down", "enter")
        await pilot.pause(1)
asyncio.run(main())
"""


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
async def test_toad_shows_a_question_dialog_with_its_choices_and_answers_it(
    paths: Paths, tmp_path: Path
) -> None:
    import subprocess

    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        view, asked = await asked_question(paths, adapter)
        shown = (await dialog(view, 1))["params"]
        asked.cancel()
        await view.close()
    (tmp_path / "agent.py").write_text(ASKING_AGENT)
    (tmp_path / "view.py").write_text(SHOWN_IN_TOAD)
    (tmp_path / "project").mkdir()
    agent = f"{tmp_path / 'agent.py'} '{json.dumps(shown)}' {tmp_path / 'reply.json'}"
    env = {
        "PATH": "/usr/bin:/bin",
        **{
            name: str(tmp_path / name)
            for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        },
    }
    out = await asyncio.to_thread(
        subprocess.run,
        [toads_python(), str(tmp_path / "view.py"), agent, str(tmp_path / "project")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    screen = out.stdout
    for seen in ("Colour: Which colour?", "Red", "warm", "Not in the list?", OWN_NAME, "Decline"):
        assert seen in screen, out.stdout + out.stderr[-2000:]
    reply = json.loads((tmp_path / "reply.json").read_text())
    # Toad 0.6.20 answers -32602 to an option kind outside its four (#427).
    assert reply["result"] == {"outcome": {"outcome": "selected", "optionId": "choice-1"}}


async def test_an_option_kind_the_view_does_not_know_never_reaches_it(paths: Paths) -> None:
    adapter = FakeAdapter()
    odd = [*OPTIONS, {"optionId": "x", "name": "Odd", "kind": "something_new"}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        asked = asyncio.create_task(adapter.created[-1].request_permission(TOOL_CALL, odd))
        shown = await dialog(view, 1)
        pick(view, shown, "Allow")
        assert await asyncio.wait_for(asked, WAIT) == {"outcome": "selected", "optionId": "yes"}
        await view.close()
    assert shown["params"]["options"] == OPTIONS


async def test_a_dialog_the_view_refuses_is_said_and_logged(
    paths: Paths, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        asked = asyncio.create_task(adapter.created[-1].request_permission(TOOL_CALL, OPTIONS))
        shown = await dialog(view, 1)
        view.send(
            {
                "jsonrpc": "2.0",
                "id": shown["id"],
                "error": {"code": -32602, "message": "Invalid params"},
            }
        )
        await view.until(lambda m: _note(m, "cannot show this ask: Invalid params"))
        asked.cancel()
        await view.close()
    assert "refused the dialog" in caplog.text


async def test_set_mode_and_set_config_option_change_the_session(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        await view.result("session/set_mode", {"sessionId": sid, "modeId": "plan"})
        options = await view.result(
            "session/set_config_option", {"sessionId": sid, "configId": "mode", "value": "default"}
        )
        await view.result(
            "session/set_config_option", {"sessionId": sid, "configId": "effort", "value": "high"}
        )
        await view.close()
    assert adapter.created[-1].mode == "default"
    assert adapter.created[-1].config == {"effort": "high"}
    assert (
        next(o for o in options["configOptions"] if o["id"] == "mode")["currentValue"] == "default"
    )


async def test_load_and_resume_attach_to_the_bound_session_whatever_id_they_name(
    paths: Paths,
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "before"})
        view = View(paths, sid, "a")
        await view.result("initialize", {"protocolVersion": 1})
        loaded = await view.request(
            "session/load", {"sessionId": "whatever", "cwd": "/tmp", "mcpServers": []}
        )
        replayed = view.texts("user_message_chunk")
        await view.close()
    assert "error" not in loaded
    assert replayed == ["before"]
    sent_to = {m["params"]["sessionId"] for m in view.got if m.get("method") == "session/update"}
    assert sent_to == {"whatever"}


async def test_without_a_bound_session_list_shows_live_sessions_and_load_opens_one(
    paths: Paths,
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths, description="the one")
        gone = await new_session(paths)
        await call(paths, "session.stop", {"sessionId": gone})
        view = View(paths, None, "a")
        await view.result("initialize", {"protocolVersion": 1})
        listed = await view.result("session/list", {})
        refused = await view.request("session/new", {"cwd": "/tmp", "mcpServers": []})
        loaded = await view.request(
            "session/load", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []}
        )
        await view.close()
    assert [(s["sessionId"], s["cwd"], s["title"]) for s in listed["sessions"]] == [
        (sid, "/tmp", "the one")
    ]
    assert "session/list" in refused["error"]["message"]
    assert "error" not in loaded


async def test_a_session_hage_does_not_drive_is_refused_never_resumed(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        view = View(paths, sid, "a")
        await view.result("initialize", {"protocolVersion": 1})
        refused = await view.request("session/new", {"cwd": "/tmp", "mcpServers": []})
        await view.close()
    assert "not live" in refused["error"]["message"]
    assert adapter.resumed == []


async def test_the_proxy_closes_when_the_session_exits(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        adapter.created[-1].emit({"sessionUpdate": "session_exit", "reason": "killed"})
        async with asyncio.timeout(WAIT):
            await view.task
    assert any(_note(m, "the session ended") for m in view.got)


async def test_a_view_that_leaves_does_not_end_the_session(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "a")
        await view.attached(sid)
        await view.close()
        reply = await call(paths, "session.prompt", {"sessionId": sid, "text": "still here"})
        assert reply["sent"] == "started" and not adapter.created[-1].stopped


# -- subagents (#217) ---------------------------------------------------------------------

# A background subagent streamed into the root session, with the facts an adapter puts in
# `_meta.hage` (claude's adapter reads them from claude-agent-acp's `_meta.claudeCode`).
AGENT_CALL = "toolu_agent"
AGENT_UPDATES = [
    {
        "sessionUpdate": "tool_call",
        "toolCallId": AGENT_CALL,
        "title": "Task",
        "kind": "think",
        "status": "pending",
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": AGENT_CALL,
        "title": "Probe",
        "rawInput": {"description": "Probe"},
        "_meta": {"hage": {"subagent": "Probe"}},
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": AGENT_CALL,
        "_meta": {"hage": {"background": True}},
    },
    {"sessionUpdate": "tool_call_update", "toolCallId": AGENT_CALL, "status": "completed"},
    {
        "sessionUpdate": "tool_call",
        "toolCallId": "toolu_ls",
        "title": "ls",
        "kind": "execute",
        "status": "pending",
        "_meta": {"hage": {"parentCall": AGENT_CALL}},
    },
]


def statuses(view: View, call_id: str) -> list[str]:
    return [u["status"] for u in view.updates() if u.get("toolCallId") == call_id and "status" in u]


@pytest.fixture
def fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hage.acp_proxy.SUBAGENT_POLL", 0.01)


async def test_a_subagents_tool_call_carries_its_subagents_description(
    paths: Paths, fast_poll: None
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in AGENT_UPDATES:
            adapter.created[0].emit(update)
        found = await view.until(lambda m: _call(m, "toolu_ls"))
        await view.close()
    assert found["params"]["update"]["title"] == "[Probe] ls"


async def test_a_background_agent_call_runs_until_its_subagent_ends(
    paths: Paths, fast_poll: None
) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [{"toolUseId": AGENT_CALL, "background": True, "state": "running"}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in AGENT_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: _call(m, "toolu_ls"))
        await asyncio.sleep(0.1)
        assert statuses(view, AGENT_CALL) == ["pending", "in_progress"]
        adapter.subagent_list = [{"toolUseId": AGENT_CALL, "background": True, "state": "failed"}]
        await view.until(lambda m: _call(m, AGENT_CALL, status="failed"))
        await view.close()


async def test_a_replayed_background_agent_call_whose_subagent_ended_is_done(
    paths: Paths, fast_poll: None
) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [{"toolUseId": AGENT_CALL, "background": True, "state": "done"}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        for update in AGENT_UPDATES:
            adapter.created[0].emit(update)
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.until(lambda m: _call(m, AGENT_CALL, status="completed"))
        await view.close()


# As claude-agent-acp 0.89.1 streams an MCP tool's result (measured 2026-10-20): a list (#265).
MCP_CALL = "toolu_mcp"
MCP_UPDATES = [
    {
        "sessionUpdate": "tool_call",
        "toolCallId": MCP_CALL,
        "title": "mcp__grafana__list_datasources",
        "kind": "other",
        "status": "pending",
        "_meta": {"claudeCode": {"toolName": "mcp__grafana__list_datasources"}},
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": MCP_CALL,
        "status": "completed",
        "_meta": {
            "claudeCode": {
                "toolName": "mcp__grafana__list_datasources",
                "toolResponse": [{"type": "text", "text": "[]"}],
            }
        },
    },
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "the table"}},
]


async def test_a_view_follows_past_an_mcp_tool_result(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in MCP_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: _note(m, "the table"))
        await view.close()
    assert statuses(view, MCP_CALL) == ["pending", "completed"]


async def test_a_view_replays_past_an_mcp_tool_result(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        for update in MCP_UPDATES:
            adapter.created[0].emit(update)
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.until(lambda m: _note(m, "the table"))
        await view.close()
    assert statuses(view, MCP_CALL) == ["completed"]


# As hage's agy driver sends a command (agy 1.4, measured 2026-10-31): no `content`.
AGY_CALL = "379"
AGY_UPDATES = [
    {
        "sessionUpdate": "tool_call",
        "toolCallId": AGY_CALL,
        "title": "run_command",
        "status": "in_progress",
        "rawInput": {"CommandLine": "git rev-parse HEAD"},
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": AGY_CALL,
        "status": "completed",
        "rawOutput": "a1a6d58e\r\n",
    },
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "the head"}},
]


def card_texts(update: dict[str, Any]) -> list[str]:
    return [c["content"]["text"] for c in update.get("content") or []]


async def test_a_call_with_only_raw_input_and_output_shows_them_in_its_card(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in AGY_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: _note(m, "the head"))
        await view.close()
    calls = [u for u in view.updates() if u.get("toolCallId") == AGY_CALL]
    assert [card_texts(u) for u in calls] == [
        ["git rev-parse HEAD"],
        ["git rev-parse HEAD", "a1a6d58e\r\n"],
    ]


async def test_a_replayed_call_with_only_raw_input_and_output_shows_them_in_its_card(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        for update in AGY_UPDATES:
            adapter.created[0].emit(update)
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.until(lambda m: _note(m, "the head"))
        await view.close()
    calls = [u for u in view.updates() if u.get("toolCallId") == AGY_CALL]
    assert [card_texts(u) for u in calls] == [["git rev-parse HEAD", "a1a6d58e\r\n"]]


# As hage's codex driver sends a command and a patch (codex 0.164.0, measured 2026-10-31).
CODEX_UPDATES = [
    {
        "sessionUpdate": "tool_call",
        "toolCallId": "exec-1",
        "title": "exec_command",
        "status": "pending",
        "rawInput": {"cmd": "/bin/zsh -lc 'git log -1'", "workdir": "/tmp"},
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "exec-1",
        "status": "completed",
        "rawOutput": "c31c6fb Merge\n",
    },
    {
        "sessionUpdate": "tool_call",
        "toolCallId": "exec-2",
        "title": "apply_patch",
        "status": "pending",
        "rawInput": {
            "changes": [
                {
                    "path": "/tmp/a.md",
                    "kind": {"type": "update", "move_path": None},
                    "diff": "@@ -1 +1 @@\n-old\n+new",
                }
            ]
        },
    },
    {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "exec-2",
        "status": "completed",
        "rawOutput": "",
    },
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "patched"}},
]


async def test_a_codex_call_shows_its_command_and_its_patch(paths: Paths) -> None:
    """The adapter names the key of its command line (`command_keys`)."""
    adapter = FakeAdapter()
    adapter.command_keys = ("cmd",)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in CODEX_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: _note(m, "patched"))
        await view.close()
    texts = [card_texts(u) for u in view.updates() if u.get("toolCallId") in ("exec-1", "exec-2")]
    command, patch = (
        "/bin/zsh -lc 'git log -1'",
        "/tmp/a.md\n````diff\n@@ -1 +1 @@\n-old\n+new\n````",
    )
    # An end with no output sends no `content`: Toad keeps the card's text.
    assert texts == [[command], [command, "c31c6fb Merge\n"], [patch], []]


async def test_a_call_with_its_own_content_keeps_it(paths: Paths) -> None:
    adapter = FakeAdapter()
    own = [{"type": "content", "content": {"type": "text", "text": "claude's text"}}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        agent = adapter.created[0]
        agent.emit(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "toolu_1",
                "title": "Bash",
                "status": "pending",
                "rawInput": {"command": "ls"},
                "content": own,
            }
        )
        agent.emit(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "toolu_1",
                "status": "completed",
                "rawOutput": "a\nb",
            }
        )
        agent.emit(
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "listed"}}
        )
        await view.until(lambda m: _note(m, "listed"))
        await view.close()
    calls = [u for u in view.updates() if u.get("toolCallId") == "toolu_1"]
    assert [card_texts(u) for u in calls] == [["claude's text"], []]


def toad_accepts(update: dict[str, Any]) -> bool:
    """Toad 0.6.20 rejects a whole tool call update whose rawInput or rawOutput is not an object."""
    return all(isinstance(update[k], dict) for k in ("rawInput", "rawOutput") if k in update)


async def test_a_replayed_call_with_an_ask_between_its_start_and_its_end_shows_its_end(
    paths: Paths,
) -> None:
    # As codex 0.164.0 ends an exec call with no output (#396): the end is not merged into the
    # call, because the ask comes between, and its rawOutput is a string.
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        agent = adapter.created[0]
        agent.emit(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "exec-1",
                "title": "exec_command",
                "status": "pending",
                "rawInput": {"cmd": "touch esc1.txt"},
            }
        )
        asked = asyncio.create_task(
            agent.request_permission(
                {"toolCallId": "exec-1", "title": "touch esc1.txt", "kind": "execute"}, OPTIONS
            )
        )
        await settle()
        ask_id = (await call(paths, "ask.pending", {"sessionId": sid}))["asks"][0]["askId"]
        await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
        await asyncio.wait_for(asked, WAIT)
        agent.emit(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "exec-1",
                "status": "completed",
                "rawOutput": "",
            }
        )
        agent.emit(
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}}
        )
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    calls = [u for u in view.updates() if u.get("toolCallId") == "exec-1"]
    assert [u["status"] for u in calls] == ["pending", "completed"]
    assert all(toad_accepts(u) for u in calls), calls


MALFORMED_META_UPDATES = [
    {"sessionUpdate": "tool_call_update", "toolCallId": "toolu_malformed", "_meta": {"hage": "?"}},
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "after it"}},
]


async def test_an_update_the_view_cannot_map_is_skipped_and_the_view_follows_on(
    paths: Paths, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in MALFORMED_META_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: _note(m, "after it"))
        await view.close()
    assert not any(u.get("toolCallId") == "toolu_malformed" for u in view.updates())
    assert "skipped" in caplog.text


async def test_an_update_the_view_cannot_map_is_skipped_in_the_replay(
    paths: Paths, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        for update in MALFORMED_META_UPDATES:
            adapter.created[0].emit(update)
        await settle()
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.until(lambda m: _note(m, "after it"))
        await view.close()
    assert not any(u.get("toolCallId") == "toolu_malformed" for u in view.updates())
    assert "skipped" in caplog.text


# As omp 17.4.0 streams a background `task` call (measured): progress after the result too.
TASK_CALL = "call_1|fc_1"


def task_update(status: str, a: dict, b: dict, background: bool = True) -> dict:
    details: dict[str, Any] = {"progress": [{"id": "SleepyA", **a}, {"id": "SleepyB", **b}]}
    if background:
        details["async"] = {"state": "running", "jobId": "SleepyA", "type": "task"}
    return {
        "sessionUpdate": "tool_call_update",
        "toolCallId": TASK_CALL,
        "status": status,
        "content": [{"type": "content", "content": {"type": "text", "text": "Running..."}}],
        "rawOutput": {"details": details},
    }


TASK_UPDATES = [
    {
        "sessionUpdate": "tool_call",
        "toolCallId": TASK_CALL,
        "title": "Launching sleep tasks",
        "kind": "other",
        "status": "pending",
    },
    task_update("in_progress", {"status": "running", "currentTool": "bash"}, {"status": "pending"}),
    task_update("completed", {"status": "running", "lastIntent": "Waiting"}, {"status": "running"}),
    task_update("in_progress", {"status": "running"}, {"status": "running"}),
]


def texts(view: View, call_id: str) -> list[str]:
    return [
        c["content"]["text"]
        for u in view.updates()
        if u.get("toolCallId") == call_id
        for c in u.get("content") or []
    ]


async def test_an_omp_task_card_lists_each_subagent_with_its_state_and_tool(
    paths: Paths, fast_poll: None
) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        adapter.created[0].emit(TASK_UPDATES[0])
        adapter.created[0].emit(
            task_update(
                "in_progress",
                {"status": "running", "currentTool": "bash", "lastIntent": "Waiting"},
                {"status": "completed", "lastIntent": "Done"},
                background=False,
            )
        )
        await view.until(lambda m: _call(m, TASK_CALL, status="in_progress"))
        await view.close()
    assert texts(view, TASK_CALL) == ["SleepyA — running — bash\nSleepyB — completed"]


async def test_a_background_omp_task_card_runs_until_every_subagent_ends(
    paths: Paths, fast_poll: None
) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [
        {"id": "SleepyA", "toolUseId": TASK_CALL, "description": "SleepyA", "state": "done"},
        {"id": "SleepyB", "toolUseId": TASK_CALL, "description": "SleepyB", "state": "running"},
    ]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        for update in TASK_UPDATES:
            adapter.created[0].emit(update)
        await view.until(lambda m: len(statuses(view, TASK_CALL)) == 4)
        await asyncio.sleep(0.1)
        assert statuses(view, TASK_CALL) == ["pending", "in_progress", "in_progress", "in_progress"]
        adapter.subagent_list[1]["state"] = "done"
        await view.until(lambda m: _call(m, TASK_CALL, status="completed"))
        adapter.created[0].emit(TASK_UPDATES[-1])
        await asyncio.sleep(0.1)
        await view.close()
    assert statuses(view, TASK_CALL)[-1] == "completed"
    assert texts(view, TASK_CALL)[-1] == "SleepyA — done\nSleepyB — done"


def _call(message: dict[str, Any], call_id: str, **fields: Any) -> bool:
    update = (message.get("params") or {}).get("update") or {}
    return update.get("toolCallId") == call_id and all(
        update.get(k) == v for k, v in fields.items()
    )


async def test_session_subagents_gives_what_the_agent_records(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [{"toolUseId": AGENT_CALL, "background": True, "state": "running"}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        reply = await call(paths, "session.subagents", {"sessionId": sid})
    assert reply == {"sessionId": sid, "readable": True, "subagents": adapter.subagent_list}


async def test_a_running_subagent_of_a_session_that_is_not_alive_ended(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [
        {"toolUseId": AGENT_CALL, "state": "running", "lastAt": 5.0},
        {"toolUseId": "toolu_2", "state": "failed"},
    ]
    async with running_daemon(paths, adapter) as d:
        sid = foreign(d)
        reply = await call(paths, "session.subagents", {"sessionId": sid})
    assert [(s["state"], s.get("endedAt")) for s in reply["subagents"]] == [
        ("ended", 5.0),
        ("failed", None),
    ]


async def test_a_running_subagent_of_a_live_session_hage_does_not_drive_runs(
    paths: Paths, live_pid: int
) -> None:
    adapter = FakeAdapter()
    adapter.subagent_list = [{"toolUseId": AGENT_CALL, "state": "running", "lastAt": 5.0}]
    async with running_daemon(paths, adapter, scan=in_terminal(adapter, live_pid)):
        row = await found_session(paths)
        reply = await call(paths, "session.subagents", {"sessionId": row["sessionId"]})
    assert [s["state"] for s in reply["subagents"]] == ["running"]


# -- Toad's prompt history (#226) -------------------------------------------------------


async def test_toad_recalls_the_prompts_sent_from_other_views_and_keeps_its_own(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "first", "from": "web"})
        await call(paths, "session.prompt", {"sessionId": sid, "text": "second", "from": "web"})
        monkeypatch.setenv("XDG_DATA_HOME", str(paths.home / "toad" / "sessions" / sid))
        history = toad.history_file(paths, sid, "/tmp")
        assert history is not None
        history.parent.mkdir(parents=True)
        history.write_text(
            json.dumps({"input": "second", "timestamp": 1.0})
            + "\n"
            + json.dumps({"input": "only in toad", "timestamp": 2.0})
            + "\n"
        )
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    assert [json.loads(line)["input"] for line in history.read_text().splitlines()] == [
        "only in toad",
        "first",
        "second",
    ]


async def test_a_toad_with_its_own_data_folder_is_not_changed(
    paths: Paths, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "first", "from": "web"})
        view = View(paths, sid, "toad")
        await view.attached(sid)
        await view.close()
    assert toad.history_file(paths, sid, "/tmp") is None
    assert not any(tmp_path.iterdir())


def test_only_the_prompts_a_person_typed_are_recalled(paths: Paths) -> None:
    proxy = Proxy(paths, "s_1", view="toad", write=lambda m: None)
    for provenance, text, at in [
        ("human", "typed", 10.0),
        ("scheduled", "loop", 11.0),
        ("follow-up", "task done", 12.0),
        ("steering", "also", None),
        ("skill", "/review", 13.0),
        ("human", "  ", 14.0),
    ]:
        proxy._on_daemon(
            "session/update",
            {
                "update": {
                    "sessionUpdate": "user_message_chunk",
                    "provenance": provenance,
                    "content": {"type": "text", "text": text},
                    "_meta": {"timestamp": at},
                }
            },
        )
    for origin in ("scheduled", "agent"):
        proxy._on_daemon(
            "session/update",
            {
                "at": 15.0,
                "update": {
                    "sessionUpdate": "turn_started",
                    "requestId": origin,
                    "from": origin,
                    "prompt": "not typed",
                },
            },
        )
    assert proxy._typed == [("typed", 10.0), ("also", 10.0), ("/review", 13.0)]


async def test_the_replay_mark_says_how_long_the_daemon_and_the_proxy_took(
    paths: Paths, tmp_path: Path
) -> None:
    """The open trace's replayReply splits the daemon's time from the proxy's (#810)."""
    marks = Marks(tmp_path, "0123456789ab", "proxy")
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "before", "from": "web"})
        view = View(paths, sid, "toad", trace=marks)
        await view.result("initialize", {"protocolVersion": 1})
        await view.result("session/load", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        await view.until(_live)
        await view.close()
    path = tmp_path / "marks" / "0123456789ab.jsonl"
    async with asyncio.timeout(WAIT):
        while (reply := _mark_in(path, "replayReply")) is None:
            await asyncio.sleep(0.01)
    daemon = reply["daemon"]
    assert {"queued", "handler", "journal", "transcript", "fold", "encode", "send"} <= daemon.keys()
    assert daemon["queued"] >= 0 and reply["proxy"] >= 0
    assert _mark_in(path, "replayRequest")["at"] < _mark_in(path, "proxyAttach")["at"]


def _mark_in(path: Path, name: str) -> dict[str, Any] | None:
    """The first line of a marks file that is a whole entry for `name`; the writer thread may be
    partway through one."""
    if not path.exists():
        return None
    for line in path.read_text().splitlines():
        with contextlib.suppress(ValueError):
            entry = json.loads(line)
            if entry["mark"] == name:
                return entry
    return None


async def test_a_refused_load_shows_no_replay_and_resumes_nothing(paths: Paths) -> None:
    """The replay goes out with the attach, but its updates wait for the attach (#810)."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "before", "from": "web"})
        await call(paths, "session.stop", {"sessionId": sid})
        view = View(paths, sid, "a")
        await view.result("initialize", {"protocolVersion": 1})
        refused = await view.request(
            "session/load", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []}
        )
        await view.close()
    assert "not live" in refused["error"]["message"]
    assert view.updates() == []
    assert adapter.resumed == []
