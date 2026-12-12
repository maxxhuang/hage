"""Assistant sessions (#496, decided in #257 and #263): the `assistant` address, `hage
assistant queue|record` and the standing text."""

from __future__ import annotations

import asyncio
import json
import shutil
import time

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext
from test_loose_end_feed import GATE, checked, turn_ended

from hage import extension_host
from hage.cli import RemoteError, _main
from hage.extension_host import BUILTINS

ID = "assistant"

FEEDER = """
from pydantic import RootModel


class Anything(RootModel):
    root: object = None


def register(hage):
    hage.rpc("feed", lambda p, call: hage.ext("assistant").call("add", p.root),
             params=Anything, result=Anything)
"""


@pytest.fixture(autouse=True)
def builtins(tmp_path, monkeypatch):
    """The Assistant and agent-messages, with the fake agent as the Assistant sessions'."""
    folder = tmp_path / "builtins"
    for id_ in (ID, "agent-messages", "hage-for-agents"):
        shutil.copytree(BUILTINS / id_, folder / id_)
    manifest = folder / ID / "extension.json"
    m = json.loads(manifest.read_text())
    agent = next(s for s in m["settings"] if s["key"] == "agent")
    agent["options"].insert(0, ["fake", "Fake", "The test agent."])
    manifest.write_text(json.dumps(m))
    monkeypatch.setattr(extension_host, "BUILTINS", folder)


@pytest.fixture
def feeder(paths):
    write_ext(paths.home / "extensions", "feeder", daemon=FEEDER, api=44)


async def new(paths, name=None, task=None) -> dict:
    params = {"agent": "fake", "cwd": "/tmp", "name": name}
    if task:
        params["task"] = task
    return await call(paths, "session.new", params)


async def hage(paths, capsys, monkeypatch, *argv, as_=None) -> tuple[int, str, str]:
    """`hage …` as the agent session `as_` (its agent session id), or a human shell."""
    if as_ is None:
        monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("FAKE_SESSION_ID", as_)
    capsys.readouterr()
    code = await _main(["--home", str(paths.home), *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


async def rows(paths) -> dict[str, dict]:
    listed = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return {r["name"]: r for r in listed}


async def delivered(paths, daemon, count, limit=3.0) -> list[dict]:
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while True:
        await daemon.extensions.drain()
        got = await call(paths, "ext.agent-messages.list", {})
        done = [m for m in got["messages"] if m["delivery"] == "delivered"]
        if not got["busy"] and len(done) >= count:
            return got["messages"]
        if loop.time() > end:
            raise AssertionError(f"not delivered: {got}")
        await asyncio.sleep(0.02)


def assistant_part(daemon):
    """The extension's Assistant sessions, which its idle timer is a method of."""
    return next(
        fn.__self__
        for _, fn in daemon.extensions.current.loaded[ID].timers
        if fn.__name__ == "stop_idle"
    )


async def test_a_message_to_assistant_reaches_the_assistant_session_of_the_senders_task(
    paths, adapter, capsys, monkeypatch, tmp_path
):
    launch = tmp_path / "ship-dir"
    launch.mkdir()
    async with running_daemon(paths, adapter) as daemon:
        await call(
            paths, "task.new", {"description": "ship it", "name": "ship", "cwd": str(launch)}
        )
        worker = await new(paths, "worker", task="ship")
        loose = await new(paths, "loose")
        for who in (worker, worker, loose):
            code, _, err = await hage(
                paths,
                capsys,
                monkeypatch,
                "message",
                "send",
                "assistant",
                "is the deploy done?",
                as_=who["agentSessionId"],
            )
            assert (code, err) == (0, "")
        messages = await delivered(paths, daemon, 3)
        found = await rows(paths)
    ship, top = found["ship-assistant"], found["hage-assistant"]
    assert [m["to"] for m in messages] == [ship["sessionId"], ship["sessionId"], top["sessionId"]]
    assert (ship["task"], ship["cwd"], ship["nameFixed"], ship["drives"]) == (
        "ship",
        str(launch),
        True,
        True,
    )
    assert (top["task"], top["cwd"]) == (None, str(paths.home / "assistant"))
    assert len(adapter.created) == 4


async def test_a_stopped_assistant_session_starts_again_at_the_next_message(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        worker = await new(paths, "worker")
        send = ("message", "send", "assistant", "hello")
        await hage(paths, capsys, monkeypatch, *send, as_=worker["agentSessionId"])
        await delivered(paths, daemon, 1)
        sid = (await rows(paths))["hage-assistant"]["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        await hage(paths, capsys, monkeypatch, *send, as_=worker["agentSessionId"])
        messages = await delivered(paths, daemon, 2)
    assert [m["to"] for m in messages] == [sid, sid]
    assert messages[1]["woke"] is True
    assert adapter.resumed[0].prompts[0].startswith("[hage agent message")


async def test_an_idle_assistant_session_is_stopped(paths, adapter, capsys, monkeypatch):
    async with running_daemon(paths, adapter) as daemon:
        worker = await new(paths, "worker")
        await hage(
            paths,
            capsys,
            monkeypatch,
            "message",
            "send",
            "assistant",
            "hello",
            as_=worker["agentSessionId"],
        )
        await delivered(paths, daemon, 1)
        part = assistant_part(daemon)
        await asyncio.to_thread(part.stop_idle)
        still = (await rows(paths))["hage-assistant"]["live"]
        part.now = lambda: time.time() + 3600
        await asyncio.to_thread(part.stop_idle)
        found = await rows(paths)
    assert still is True
    assert found["hage-assistant"]["live"] is False
    assert found["worker"]["live"] is True


async def test_the_assistant_commands_refuse_a_human_and_a_session_that_is_not_an_assistant(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter):
        worker = await new(paths, "worker")
        results = []
        for verb in ("queue", "record"):
            results.append(await hage(paths, capsys, monkeypatch, "assistant", verb))
            results.append(
                await hage(
                    paths, capsys, monkeypatch, "assistant", verb, as_=worker["agentSessionId"]
                )
            )
    assert [r[0] for r in results] == [1, 1, 1, 1]
    assert all("only an Assistant session" in r[2] for r in results)


async def assistant_of(paths, capsys, monkeypatch, daemon, sender) -> dict:
    await hage(
        paths,
        capsys,
        monkeypatch,
        "message",
        "send",
        "assistant",
        "hi",
        as_=sender["agentSessionId"],
    )
    messages = await delivered(paths, daemon, 1, limit=3.0)
    sid = messages[-1]["to"]
    return next(r for r in (await rows(paths)).values() if r["sessionId"] == sid)


async def test_the_queue_is_scoped_to_the_assistant_sessions_task(
    paths, adapter, capsys, monkeypatch, feeder
):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        other = await new(paths, "other")
        for s, turn in ((worker, "t_ship"), (other, "t_other")):
            await call(
                paths,
                "ext.feeder.feed",
                {
                    "sessionId": s["sessionId"],
                    "turnId": turn,
                    "at": time.time() - 5,
                    "items": [{"kind": "offer", "quote": "Shall I push?"}],
                    "reason": "the agent offered to push",
                },
            )
        ship = await assistant_of(paths, capsys, monkeypatch, daemon, worker)
        top_sender = await new(paths, "third")
        await hage(
            paths,
            capsys,
            monkeypatch,
            "message",
            "send",
            "assistant",
            "hi",
            as_=top_sender["agentSessionId"],
        )
        await delivered(paths, daemon, 2)
        top = (await rows(paths))["hage-assistant"]
        scoped = await hage(
            paths, capsys, monkeypatch, "assistant", "queue", "--json", as_=ship["agentSessionId"]
        )
        everything = await hage(
            paths, capsys, monkeypatch, "assistant", "queue", "--json", as_=top["agentSessionId"]
        )
        text = await hage(
            paths, capsys, monkeypatch, "assistant", "queue", as_=ship["agentSessionId"]
        )
    assert scoped[0] == 0
    assert [i["id"] for i in json.loads(scoped[1])] == ["t_ship"]
    assert sorted(i["id"] for i in json.loads(everything[1])) == ["t_other", "t_ship"]
    assert "t_ship" in text[1] and "worker" in text[1] and "offer" in text[1]
    assert "t_other" not in text[1]


async def test_the_record_since_a_time_is_scoped_too(paths, adapter, capsys, monkeypatch, feeder):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        other = await new(paths, "other")
        for s, turn in ((worker, "t_ship"), (other, "t_other")):
            await call(
                paths,
                "ext.feeder.feed",
                {
                    "sessionId": s["sessionId"],
                    "turnId": turn,
                    "at": time.time() - 5,
                    "items": [{"kind": "offer", "quote": "Shall I push?"}],
                },
            )
        ship = await assistant_of(paths, capsys, monkeypatch, daemon, worker)
        recent = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "record",
            "--since",
            "1h",
            "--json",
            as_=ship["agentSessionId"],
        )
        future = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "record",
            "--since",
            str(time.time() + 60),
            "--json",
            as_=ship["agentSessionId"],
        )
        bad = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "record",
            "--since",
            "soon",
            as_=ship["agentSessionId"],
        )
    assert recent[0] == 0
    assert [(r["event"], r["itemId"]) for r in json.loads(recent[1])] == [("came", "t_ship")]
    assert json.loads(future[1]) == []
    assert bad[0] == 2 and "--since" in bad[2]


async def test_the_assistant_session_is_told_its_scope_and_its_commands(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        ship = await assistant_of(paths, capsys, monkeypatch, daemon, worker)
        await call(paths, "session.stop", {"sessionId": ship["sessionId"]})
        await call(paths, "session.resume", {"sessionId": ship["sessionId"]})
        own = await call(
            paths,
            "ext.assistant.standing",
            {"session": {"id": ship["sessionId"], "questionTool": "fake_ask"}, "agent": "fake"},
        )
    at_create, at_resume = adapter.standing[-2:]
    for text in (at_create, at_resume):
        identity, role = text.split("\n\n")[:2]
        assert identity.startswith(f'You are hage session {ship["sessionId"]} "ship-assistant"')
        assert role.startswith("You are an Assistant session") and 'task "ship"' in role
        assert "hage assistant queue" in role and "hage assistant record --since" in role
        assert "hage ls" not in role and "ship-assistant" not in role
    assert "Since you last ran:" in at_resume
    assert "Since you last ran:" in own["text"] and len(own["text"]) <= 500


async def test_the_question_tool_text_goes_only_where_the_session_has_one(
    paths, adapter, monkeypatch
):
    async with running_daemon(paths, adapter):
        await new(paths, "with-tool")
        monkeypatch.setattr(adapter, "question_tool", lambda origin: None)
        await new(paths, "without")
    with_tool, without = adapter.standing[-2:] if len(adapter.standing) >= 2 else (None, None)
    assert "Call `fake_ask` with clear options" in (with_tool or "")
    assert "fake_ask" not in (without or "")
    assert "hage assistant" not in (with_tool or "")


async def test_an_assistant_sessions_own_turns_are_not_checked_for_loose_ends(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        worker = await new(paths, "worker")
        own = await assistant_of(paths, capsys, monkeypatch, daemon, worker)
        # A plain session whose name only looks like an Assistant session's.
        lookalike = await new(paths, "billing-assistant")
        turn_ended(daemon, own["sessionId"], GATE, turn="t_own")
        turn_ended(daemon, lookalike["sessionId"], GATE, turn="t_lookalike")
        items = await checked(paths, daemon)
    assert [i["id"] for i in items] == ["t_lookalike"]


async def chat_lines(paths, daemon, count, limit=3.0) -> list[dict]:
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while True:
        await daemon.extensions.drain()
        lines = (await call(paths, f"ext.{ID}.chatLog", {}))["lines"]
        if len(lines) >= count:
            return lines
        if loop.time() > end:
            raise AssertionError(f"chat lines: {lines}")
        await asyncio.sleep(0.02)


async def web(paths, method, params):
    return await call(
        paths, "extensions.fromWeb", {"method": f"ext.{ID}.{method}", "params": params}
    )


async def test_the_chat_in_hage_web_talks_to_the_global_assistant_session(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await web(paths, "chat", {"text": "  what waits on me?  "})
        # The fake agent answers each prompt with "echo:<prompt>".
        await chat_lines(paths, daemon, 2)
        worker = await new(paths, "worker")
        turn_ended(daemon, worker["sessionId"], "Done with the parser.", turn="t_w")
        await daemon.extensions.drain()
        lines = await chat_lines(paths, daemon, 2)
        top = (await rows(paths))["hage-assistant"]
    assert adapter.created[0].prompts == ["what waits on me?"]
    assert top["sessionId"] != worker["sessionId"]
    assert [(m["from"], m["text"]) for m in lines] == [
        ("you", "what waits on me?"),
        ("assistant", "echo:what waits on me?"),
    ]


async def test_only_the_human_chats_and_an_empty_line_is_refused(paths, adapter):
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError, match="the human's"):
            await call(paths, f"ext.{ID}.chat", {"text": "hi"})
        with pytest.raises(RemoteError, match="empty"):
            await web(paths, "chat", {"text": "   "})
        lines = (await call(paths, f"ext.{ID}.chatLog", {}))["lines"]
    assert lines == []


async def test_an_assistant_session_writes_a_better_draft_into_an_items_box(
    paths, adapter, capsys, monkeypatch, feeder
):
    async with running_daemon(paths, adapter) as daemon:
        worker = await new(paths, "worker")
        await call(
            paths,
            "ext.feeder.feed",
            {
                "sessionId": worker["sessionId"],
                "turnId": "t_1",
                "at": time.time() - 5,
                "items": [{"kind": "decision", "quote": "Which one?"}],
                "draft": "The first.",
            },
        )
        top = await assistant_of(paths, capsys, monkeypatch, daemon, worker)
        wrote = await hage(
            paths,
            capsys,
            monkeypatch,
            "assistant",
            "draft",
            "t_1",
            "Take",
            "the second.",
            as_=top["agentSessionId"],
        )
        human = await hage(paths, capsys, monkeypatch, "assistant", "draft", "t_1", "no")
        item = (await call(paths, f"ext.{ID}.item", {"id": "t_1"}))["item"]
    assert wrote[0] == 0 and item["draft"] == "Take the second."
    assert human[0] == 1 and "only an Assistant session" in human[2]


async def test_the_model_setting_picks_the_assistant_sessions_model(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "settings.set", {"extensions": {ID: {"model": "claude-sonnet-5"}}})
        await web(paths, "chat", {"text": "hi"})
        await chat_lines(paths, daemon, 2)
        top = (await rows(paths))["hage-assistant"]
    assert top["config"] == {"model": "claude-sonnet-5"}


async def test_a_task_archived_stops_and_archives_its_assistant_session_and_unarchive_returns_it(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        send = ("message", "send", "assistant", "hello")
        await hage(paths, capsys, monkeypatch, *send, as_=worker["agentSessionId"])
        await delivered(paths, daemon, 1)
        await call(paths, "task.archive", {"task": "ship"})
        await daemon.extensions.drain()
        archived = (await call(paths, "session.list", {"archived": "only"}))["sessions"]
        gone = {r["name"]: r for r in archived}["ship-assistant"]
        await call(paths, "task.archive", {"task": "ship", "undo": True})
        await daemon.extensions.drain()
        back = (await rows(paths))["ship-assistant"]
    assert (gone["live"], gone["archived"]) == (False, True)
    assert back["sessionId"] == gone["sessionId"] and not back["archived"]


async def test_a_task_removed_archives_its_assistant_session_and_drops_it(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        send = ("message", "send", "assistant", "hello")
        await hage(paths, capsys, monkeypatch, *send, as_=worker["agentSessionId"])
        await delivered(paths, daemon, 1)
        sid = (await rows(paths))["ship-assistant"]["sessionId"]
        await call(paths, "task.remove", {"task": "ship"})
        await daemon.extensions.drain()
        listed = (await call(paths, "session.list", {"archived": "only"}))["sessions"]
        ids = assistant_part(daemon).ids()
    assert sid in {r["sessionId"] for r in listed}
    assert sid not in ids


async def test_the_chat_from_a_session_of_a_task_talks_to_that_tasks_assistant_session(
    paths, adapter
):
    async with running_daemon(paths, adapter) as daemon:
        task = await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        worker = await new(paths, "worker", task="ship")
        loose = await new(paths, "loose")
        await web(paths, "chat", {"text": "is the deploy done?", "sessionId": worker["sessionId"]})
        await chat_lines(paths, daemon, 2)
        await web(paths, "chat", {"text": "anything else?", "sessionId": loose["sessionId"]})
        lines = await chat_lines(paths, daemon, 4)
        found = await rows(paths)
    ship, top = found["ship-assistant"], found["hage-assistant"]
    assert [(m["from"], m["text"], m["scope"]) for m in lines] == [
        ("you", "is the deploy done?", task["taskId"]),
        ("assistant", "echo:is the deploy done?", task["taskId"]),
        ("you", "anything else?", "-"),
        ("assistant", "echo:anything else?", "-"),
    ]
    assert lines[1]["name"] == "ship-assistant" and lines[3]["name"] == "hage-assistant"
    assert ship["sessionId"] != top["sessionId"]


async def test_a_human_shell_sends_to_assistant_and_reaches_the_global_assistant_session(
    paths, adapter, capsys, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        code, out, err = await hage(
            paths, capsys, monkeypatch, "message", "send", "assistant", "hi"
        )
        other = await hage(paths, capsys, monkeypatch, "message", "send", "worker", "hi")
        [m] = await delivered(paths, daemon, 1)
        top = (await rows(paths))["hage-assistant"]
    assert (code, err) == (0, "")
    assert out.strip() == m["id"]
    assert (m["to"], m["sender"]["kind"], m["hop"]) == (top["sessionId"], "human", 0)
    assert other[0] == 1
