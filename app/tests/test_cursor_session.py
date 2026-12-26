"""cursor-agent's control path (#789): the argv of a `cursor-agent acp` process, its gate, the
prompt queue and cancel of a session, the env it starts with, and the ACP sessions hage keeps.

A fake connection stands in for the ACP server; `test_real_agents.py` drives the real binary.
"""

from __future__ import annotations

import asyncio
import gc
import json
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from acp.schema import PermissionOption
from waits import stays, until

from hage.adapters.base import Capabilities, OperationUnavailable
from hage.adapters.hook_files import STARTED_ENV
from hage.adapters.transcripts import in_flight
from hage.agent_api import CatalogModel, ModelCatalog
from hage.extensions.cursor import session as cursor_session
from hage.extensions.cursor.adapter import CursorAdapter
from hage.extensions.cursor.session import CursorClient, CursorSession

CAPS = Capabilities(prompt=True, cancel=True, set_mode=True, set_config=True)


@pytest.fixture(autouse=True)
def no_real_model_list(monkeypatch) -> None:
    """A test sets its own list; the installed cursor-agent's list must not refuse a fake model."""

    async def unread(command: str, config_dir: str) -> ModelCatalog:
        raise OperationUnavailable("no model list in this test")

    monkeypatch.setattr("hage.extensions.cursor.adapter.cursor_models.catalog", unread)


@pytest.fixture(autouse=True)
def cursor_agent_found(monkeypatch) -> None:
    """The spawn is a fake: the test must not need cursor-agent on this machine's PATH."""
    monkeypatch.setattr(CursorAdapter, "probe", lambda self: None)


class FakeConn:
    """Records each call; a prompt waits on its own event, so a test decides when it ends."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.cancelled = 0
        self.modes: list[str] = []
        self.release: asyncio.Event = asyncio.Event()
        self.stop_reason = "end_turn"

    async def prompt(self, *, session_id: str, prompt: list[Any]) -> Any:
        self.prompts.append(prompt[0].text)
        await self.release.wait()
        self.release = asyncio.Event()
        return SimpleNamespace(stop_reason=self.stop_reason)

    async def cancel(self, *, session_id: str) -> None:
        self.cancelled += 1
        self.stop_reason = "cancelled"
        self.release.set()

    async def set_session_mode(self, *, session_id: str, mode_id: str) -> None:
        self.modes.append(mode_id)


def session_on(
    conn: FakeConn, gate_on: bool = True, frames: cursor_session.Frames | None = None
) -> CursorSession:
    link = cursor_session.Link(conn, None, AsyncExitStack())
    launch = cursor_session.Launch("/work", "default" if gate_on else "auto", gate_on, {})
    return CursorSession(link, "chat-1", CAPS, launch, lambda reply: None, frames=frames)


def option(option_id: str, kind: str) -> PermissionOption:
    return PermissionOption(option_id=option_id, name=option_id, kind=kind)


@pytest.mark.parametrize(
    ("mode", "flag"),
    [
        ("default", "--trust"),
        ("plan", "--trust"),
        ("auto", "--force"),
        ("bypassPermissions", "--force"),
    ],
)
def test_the_root_flags_go_before_acp(mode: str, flag: str) -> None:
    """Without a trust flag, `session/new` fails in a folder Cursor has not trusted (#1057)."""
    _, gate_on = cursor_session.resolve_mode(mode)
    assert cursor_session.argv("cursor-agent", gate_on, None) == ("cursor-agent", flag, "acp")
    assert cursor_session.argv("cursor-agent", gate_on, "gpt-5.5") == (
        "cursor-agent",
        flag,
        "--model",
        "gpt-5.5",
        "acp",
    )


def test_a_mode_names_its_session_mode_and_its_gate() -> None:
    assert cursor_session.resolve_mode("default") == ("agent", True)
    assert cursor_session.resolve_mode("plan") == ("plan", True)
    assert cursor_session.resolve_mode("auto") == ("agent", False)
    assert cursor_session.resolve_mode("bypassPermissions") == ("agent", False)
    assert cursor_session.resolve_mode(None) == ("agent", False)
    with pytest.raises(OperationUnavailable):
        cursor_session.resolve_mode("yolo")


async def test_the_gate_offers_allow_and_deny_and_never_allow_always() -> None:
    seen: list[list[dict[str, Any]]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        seen.append(options)
        return "allow-once"

    client = CursorClient(lambda frame: None, gate)
    options = [
        option("allow-always", "allow_always"),
        option("allow-once", "allow_once"),
        option("reject-once", "reject_once"),
    ]
    tool_call = SimpleNamespace(
        model_dump=lambda **_: {"toolCallId": "call-1", "title": "`touch x`"}
    )
    reply = await client.request_permission("chat-1", tool_call, options)
    assert reply.outcome.option_id == "allow-once"
    assert [(o["optionId"], o["name"]) for o in seen[0]] == [
        ("allow-once", "Allow"),
        ("reject-once", "Deny"),
    ]


async def test_a_gate_with_no_one_behind_it_cancels() -> None:
    client = CursorClient(lambda frame: None, None)
    tool_call = SimpleNamespace(model_dump=lambda **_: {"toolCallId": "call-1"})
    reply = await client.request_permission(
        "chat-1", tool_call, [option("allow-once", "allow_once")]
    )
    assert reply.outcome.outcome == "cancelled"


async def test_prompts_run_in_order_and_a_second_waits_for_the_first() -> None:
    conn = FakeConn()
    session = session_on(conn)
    first = asyncio.ensure_future(session.prompt("first"))
    second = asyncio.ensure_future(session.prompt("second"))
    await asyncio.sleep(0.01)
    assert conn.prompts == ["first"]
    conn.release.set()
    assert await first == "end_turn"
    await asyncio.sleep(0.01)
    assert conn.prompts == ["first", "second"]
    conn.release.set()
    assert await second == "end_turn"
    assert conn.cancelled == 0


async def test_a_cancel_stops_the_turn_and_ends_the_queued_prompts_unsent() -> None:
    conn = FakeConn()
    session = session_on(conn)
    running = asyncio.ensure_future(session.prompt("running"))
    queued = asyncio.ensure_future(session.prompt("queued"))
    await asyncio.sleep(0.01)
    not_sent = await session.cancel()
    assert not_sent == ["queued"]
    assert conn.cancelled == 1
    assert await queued == "cancelled"
    assert await running == "cancelled"
    assert conn.prompts == ["running"]


class DeafConn(FakeConn):
    """A cancel the agent takes no notice of: the turn runs on."""

    async def cancel(self, *, session_id: str) -> None:
        self.cancelled += 1


class BrokenCancelConn(FakeConn):
    async def cancel(self, *, session_id: str) -> None:
        self.cancelled += 1
        raise ConnectionError("the agent's stdin is closed")


def stoppable_session(conn: FakeConn, closed: list[Any]) -> CursorSession:
    link = cursor_session.Link(conn, None, AsyncExitStack())
    link.stack.callback(closed.append, True)
    launch = cursor_session.Launch("/work", "auto", False, {})
    return CursorSession(link, "chat-1", CAPS, launch, lambda reply: None)


async def test_a_stop_cancels_a_running_turn_before_the_process_ends() -> None:
    conn = FakeConn()
    seen: list[tuple[int, bool]] = []
    link = cursor_session.Link(conn, None, AsyncExitStack())
    session = CursorSession(
        link, "chat-1", CAPS, cursor_session.Launch("/work", "auto", False, {}), lambda reply: None
    )
    link.stack.callback(lambda: seen.append((conn.cancelled, session.in_turn)))
    running = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: conn.prompts == ["hold"], what="the running prompt reached the agent")
    await session.stop()
    assert seen == [(1, False)]
    assert await running == "cancelled"


async def test_a_stop_is_bounded_when_the_agent_never_ends_the_cancelled_turn(monkeypatch) -> None:
    monkeypatch.setattr(cursor_session, "STOP_WAIT", 0.05)
    conn = DeafConn()
    closed: list[Any] = []
    session = stoppable_session(conn, closed)
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: conn.prompts == ["hold"], what="the running prompt reached the agent")
    await asyncio.wait_for(session.stop(), 2)
    assert conn.cancelled == 1
    assert closed == [True]
    conn.release.set()
    await asyncio.gather(held, return_exceptions=True)


async def test_a_stop_still_ends_the_process_when_the_cancel_fails() -> None:
    conn = BrokenCancelConn()
    closed: list[Any] = []
    session = stoppable_session(conn, closed)
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: conn.prompts == ["hold"], what="the running prompt reached the agent")
    await asyncio.wait_for(session.stop(), 2)
    assert conn.cancelled == 1
    assert closed == [True]
    conn.release.set()
    await asyncio.gather(held, return_exceptions=True)


async def test_a_stop_with_no_running_turn_sends_no_cancel() -> None:
    conn = FakeConn()
    closed: list[Any] = []
    session = stoppable_session(conn, closed)
    finished = asyncio.ensure_future(session.prompt("finished"))
    await until(lambda: conn.prompts == ["finished"], what="the prompt reached the agent")
    conn.release.set()
    assert await finished == "end_turn"
    await session.stop()
    assert conn.cancelled == 0
    assert closed == [True]


async def test_a_cancelled_turn_ends_its_open_tool_calls_as_stopped() -> None:
    """Cursor sends no final frame for a cancelled tool call: hage ends each live open call as
    `stopped` at the cancelled turn's end, and a call that completed is not ended again."""
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)

    def call(call_id: str, kind: str, status: str | None = None) -> dict[str, Any]:
        update = {
            "sessionUpdate": kind,
            "toolCallId": call_id,
            **({"status": status} if status else {}),
        }
        return {"sessionId": "chat-1", "replay": False, "update": update}

    conn = FakeConn()
    session = session_on(conn, frames=frames)
    frames.sink(call("open", "tool_call", "in_progress"))
    frames.sink(call("done", "tool_call", "in_progress"))
    frames.sink(call("done", "tool_call_update", "completed"))
    running = asyncio.ensure_future(session.prompt("go"))
    await asyncio.sleep(0.01)
    await session.cancel()
    assert await running == "cancelled"
    assert seen[-1] == {
        "sessionId": "chat-1",
        "update": {"sessionUpdate": "tool_call_update", "toolCallId": "open", "status": "stopped"},
    }
    assert len(seen) == 4
    assert in_flight([frame["update"] for frame in seen]) == []


async def hold_two_and_drop_the_first_caller(
    conn: FakeConn, session: CursorSession
) -> tuple[asyncio.Future[str], asyncio.Future[str]]:
    """A turn is held, and two prompts are queued behind it; the caller of the first queued
    prompt is cancelled (a dropped connection, a timeout)."""
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: conn.prompts == ["hold"], what="the held prompt reached the agent")
    gone = asyncio.ensure_future(session.prompt("gone"))
    kept = asyncio.ensure_future(session.prompt("kept"))
    await until(lambda: len(session._queue) == 2, what="both prompts queued behind the turn")
    gone.cancel()
    await asyncio.gather(gone, return_exceptions=True)
    return held, kept


async def test_a_cancel_still_reaches_the_process_after_a_queued_caller_was_cancelled() -> None:
    conn = FakeConn()
    session = session_on(conn)
    held, kept = await hold_two_and_drop_the_first_caller(conn, session)
    assert await session.cancel() == ["kept"]
    assert await held == "cancelled"
    assert await kept == "cancelled"
    assert conn.cancelled == 1
    assert conn.prompts == ["hold"]


async def test_a_stop_still_ends_the_process_after_a_queued_caller_was_cancelled() -> None:
    conn = FakeConn()
    closed: list[bool] = []
    link = cursor_session.Link(conn, None, AsyncExitStack())
    link.stack.callback(closed.append, True)
    launch = cursor_session.Launch("/work", "auto", False, {})
    session = CursorSession(link, "chat-1", CAPS, launch, lambda reply: None)
    held, kept = await hold_two_and_drop_the_first_caller(conn, session)
    await session.stop()
    assert closed == [True]
    conn.release.set()
    await stays(lambda: conn.prompts == ["hold"], what="no queued prompt was sent after the stop")
    assert await held == "cancelled"
    assert await kept == "cancelled"


async def test_a_queued_text_whose_caller_was_cancelled_is_never_sent() -> None:
    conn = FakeConn()
    session = session_on(conn)
    held, kept = await hold_two_and_drop_the_first_caller(conn, session)
    conn.release.set()
    assert await held == "end_turn"
    await until(lambda: conn.prompts == ["hold", "kept"], what="the kept prompt reached the agent")
    conn.release.set()
    assert await asyncio.wait_for(kept, 2) == "end_turn"
    assert conn.prompts == ["hold", "kept"]


async def test_cancel_and_stop_still_end_a_turn_whose_caller_was_cancelled() -> None:
    unretrieved: list[str] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda loop, context: unretrieved.append(context["message"])
    )
    conn = FakeConn()
    session = session_on(conn)
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: conn.prompts == ["hold"], what="the held prompt reached the agent")
    held.cancel()
    await asyncio.gather(held, return_exceptions=True)
    await session.cancel()
    await until(lambda: not session.in_turn, what="the cancelled turn ended")
    assert conn.cancelled == 1
    conn.stop_reason = "end_turn"
    next_turn = asyncio.ensure_future(session.prompt("next"))
    await until(lambda: conn.prompts == ["hold", "next"], what="the next turn reached the agent")
    conn.release.set()
    assert await asyncio.wait_for(next_turn, 2) == "end_turn"
    await session.stop()
    gc.collect()
    assert unretrieved == []


def text_frame(text: str) -> dict[str, Any]:
    update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    return {"sessionId": "chat-1", "replay": False, "update": update}


async def test_a_plan_refusal_ends_the_turn_as_an_error_and_is_not_shown_as_a_reply() -> None:
    """Cursor sends its plan refusal as the reply text with `end_turn`: no field tells it apart."""
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("\n\nUpgrade your plan to continue"))
    conn.release.set()
    with pytest.raises(OperationUnavailable, match="^Upgrade your plan to continue$"):
        await running
    assert seen == []


async def test_a_usage_limit_reply_ends_the_turn_as_an_error_with_cursors_text() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("Your team has reached its usage limit "))
    frames.sink(text_frame("Please reach out to an admin, or return on 12/16/2026."))
    conn.release.set()
    with pytest.raises(OperationUnavailable, match="usage limit"):
        await running
    assert seen == []


async def test_a_normal_reply_streams_while_the_turn_runs_and_is_not_an_error() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("OK"))
    assert seen == [text_frame("OK")]
    conn.release.set()
    assert await running == "end_turn"


async def test_a_reply_that_only_starts_like_a_refusal_is_shown_in_order() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("Upgrade your plan"))
    frames.sink(text_frame(" to continue, then ask again"))
    conn.release.set()
    assert await running == "end_turn"
    assert seen == [text_frame("Upgrade your plan"), text_frame(" to continue, then ask again")]


def meta_frame(kind: str = "usage_update") -> dict[str, Any]:
    update = {"sessionUpdate": kind, "used": 10, "size": 100}
    return {"sessionId": "chat-1", "replay": False, "update": update}


async def test_a_refusal_split_by_a_frame_with_no_content_is_still_a_refusal() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("Upgrade your plan"))
    frames.sink(meta_frame())
    frames.sink(text_frame(" to continue"))
    conn.release.set()
    with pytest.raises(OperationUnavailable, match="^Upgrade your plan to continue$"):
        await running
    assert seen == [meta_frame()], "the frame with no content is shown; the refusal text is not"


async def test_a_frame_with_content_after_held_text_shows_the_held_text_first() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    frames.sink(text_frame("Upgrade your plan"))
    frames.sink(meta_frame())
    frames.sink(text_frame(" to Friday"))
    conn.release.set()
    assert await running == "end_turn"
    assert seen == [text_frame("Upgrade your plan"), meta_frame(), text_frame(" to Friday")]


async def test_a_long_reply_that_quotes_the_usage_limit_streams_and_is_not_an_error() -> None:
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    quoted = (
        "Your team has reached its usage limit is the message Cursor shows when a team "
        "runs out of its quota, and this sentence goes on for much longer than a refusal does."
    )
    frames.sink(text_frame(quoted))
    assert seen == [text_frame(quoted)], "the reply streams while the turn runs"
    conn.release.set()
    assert await running == "end_turn"


MEASURED = Path(__file__).parent / "fixtures" / "cursor" / "measured" / "turns.json"


async def replay_measured(name: str) -> tuple[list[dict[str, Any]], asyncio.Future[str]]:
    """A turn as Cursor sent it (measured 2026-12-06): its updates, then its `end_turn`."""
    turn = json.loads(MEASURED.read_text())[name]
    seen: list[dict[str, Any]] = []
    frames = cursor_session.Frames(seen.append, keep_replay=False)
    conn = FakeConn()
    conn.stop_reason = turn["stopReason"]
    session = session_on(conn, frames=frames)
    running = asyncio.ensure_future(session.prompt("hi"))
    await asyncio.sleep(0.01)
    for update in turn["updates"]:
        frames.sink({"sessionId": "chat-1", "replay": False, "update": update})
    conn.release.set()
    return seen, running


@pytest.mark.parametrize("name", ["no_model_refusal", "auto_refusal", "sonnet_refusal"])
async def test_a_measured_refusal_turn_is_an_error_and_its_status_is_shown(name: str) -> None:
    seen, running = await replay_measured(name)
    with pytest.raises(OperationUnavailable, match="^Upgrade your plan to continue$"):
        await running
    assert [u["update"]["sessionUpdate"] for u in seen] == ["session_info_update"]


async def test_a_measured_reply_turn_streams_every_update_and_ends_normally() -> None:
    seen, running = await replay_measured("composer_reply")
    assert await running == "end_turn"
    assert len(seen) == 5
    assert seen[-1]["update"]["content"]["text"] == "OK"


async def test_a_gate_cannot_change_on_a_live_session() -> None:
    session = session_on(FakeConn(), gate_on=True)
    with pytest.raises(OperationUnavailable, match="resume it in that mode"):
        await session.set_mode("auto")
    await session.set_mode("plan")
    assert session.mode == "plan"


async def test_a_gate_off_session_cannot_switch_live_to_plan() -> None:
    """A `--force` process has no gate, so a plan reached live would run its tool calls with no
    ask after the approval. Plan is reached only by starting the session in it."""
    conn = FakeConn()
    session = session_on(conn, gate_on=False)
    with pytest.raises(OperationUnavailable, match="start the session in plan mode"):
        await session.set_mode("plan")
    assert conn.modes == []
    with pytest.raises(OperationUnavailable, match="resume it in that mode"):
        await session.set_mode("default")


def test_a_driven_session_has_the_control_capabilities_but_no_fork() -> None:
    adapter = CursorAdapter(chats="/none", projects="/none")
    created = adapter.session_capabilities("created")
    assert (created.create, created.prompt, created.cancel, created.resume) == (True,) * 4
    assert created.fork is False
    assert adapter.session_capabilities("foreign").create is False


def test_the_gate_of_a_mode_states_what_cursor_asks() -> None:
    adapter = CursorAdapter(chats="/none", projects="/none")
    assert adapter.gate(None).coverage == "unobserved"
    assert adapter.gate("default").coverage == "partial"
    assert adapter.gate("plan").coverage == "partial"
    assert adapter.gate("auto").coverage == "none"


def test_an_acp_session_has_no_terminal_command_and_its_own_store(tmp_path) -> None:
    config = tmp_path / "config"
    store = config / "acp-sessions" / "chat-1" / "store.db"
    store.parent.mkdir(parents=True)
    store.write_bytes(b"")
    adapter = CursorAdapter(
        chats=str(tmp_path / "chats"), projects=str(tmp_path), config=str(config)
    )
    assert adapter.has_conversation("chat-1", None) is True
    assert adapter.resume_argv({"agentSessionId": "chat-1", "transcript": None}) is None
    assert adapter._store("chat-1") == str(store)


def test_the_config_folder_is_hages_own_under_its_home(tmp_path) -> None:
    adapter = CursorAdapter(chats="/none", projects="/none")
    adapter.hage_home = tmp_path
    assert adapter.config_dir == str(tmp_path / "cursor" / "config")
    assert adapter.acp_sessions == str(tmp_path / "cursor" / "config" / "acp-sessions")


async def test_the_spawn_starts_with_hages_started_marker_and_its_own_config(
    monkeypatch, tmp_path
) -> None:
    seen: dict[str, Any] = {}

    class SpawnConn:
        async def initialize(self, **_: Any) -> None:
            pass

        async def new_session(self, *, cwd: str) -> SimpleNamespace:
            return SimpleNamespace(session_id="chat-1", config_options=None)

    async def fake_spawn(stack, client, *command, cwd, env, intercept=None):
        seen["command"] = command
        seen["env"] = env
        return SpawnConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", fake_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    session = await adapter.create_session(
        cwd=str(tmp_path), mode="auto", on_update=lambda frame: None, hage_session_id="s1"
    )
    assert session.agent_session_id == "chat-1"
    assert seen["env"][STARTED_ENV] == "1"
    assert seen["env"]["CURSOR_CONFIG_DIR"] == str(tmp_path / "cursor" / "config")
    assert seen["command"] == ("cursor-agent", "--force", "acp")


class EchoConn:
    """A prompt that ends at once, recording its text."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def prompt(self, *, session_id: str, prompt: list[Any]) -> Any:
        self.prompts.append(prompt[0].text)
        return SimpleNamespace(stop_reason="end_turn")


async def test_the_standing_text_rides_the_first_prompt_that_runs() -> None:
    conn = EchoConn()
    link = cursor_session.Link(conn, None, AsyncExitStack())
    launch = cursor_session.Launch("/work", "default", True, {})
    session = CursorSession(link, "chat-1", CAPS, launch, lambda reply: None, standing="STAND")
    await session.prompt("one")
    await session.prompt("two")
    assert conn.prompts == ["STAND\n\none", "two"]


async def test_a_created_session_sends_its_standing_text_and_a_resumed_one_does_not(
    monkeypatch, tmp_path
) -> None:
    prompts: list[str] = []

    class SpawnConn:
        async def initialize(self, **_: Any) -> None:
            pass

        async def new_session(self, *, cwd: str) -> SimpleNamespace:
            return SimpleNamespace(session_id="chat-1", config_options=None)

        async def load_session(self, *, cwd: str, session_id: str) -> SimpleNamespace:
            return SimpleNamespace(config_options=None)

        async def prompt(self, *, session_id: str, prompt: list[Any]) -> SimpleNamespace:
            prompts.append(prompt[0].text)
            return SimpleNamespace(stop_reason="end_turn")

    async def fake_spawn(stack, client, *command, cwd, env, intercept=None):
        return SpawnConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", fake_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    created = await adapter.create_session(
        cwd=str(tmp_path),
        mode="auto",
        on_update=lambda frame: None,
        standing="STAND",
    )
    await created.prompt("hello")
    resumed = await adapter.resume_session(
        agent_session_id="chat-1",
        cwd=str(tmp_path),
        mode="auto",
        config=None,
        on_update=lambda frame: None,
        standing="STAND",
    )
    await resumed.prompt("again")
    assert prompts == ["STAND\n\nhello", "again"]


def test_the_standing_route_is_the_first_prompt() -> None:
    assert CursorAdapter(chats="/none", projects="/none").standing_route == "first-prompt"


async def test_a_session_with_no_mode_runs_in_auto(monkeypatch, tmp_path) -> None:
    seen: dict[str, Any] = {}

    class SpawnConn:
        async def initialize(self, **_: Any) -> None:
            pass

        async def new_session(self, *, cwd: str) -> SimpleNamespace:
            return SimpleNamespace(session_id="chat-1", config_options=None)

    async def fake_spawn(stack, client, *command, cwd, env, intercept=None):
        seen["command"] = command
        return SpawnConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", fake_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    await adapter.create_session(cwd=str(tmp_path), mode=None, on_update=lambda frame: None)
    assert seen["command"] == ("cursor-agent", "--force", "acp")


@pytest.mark.parametrize("mode", ["default", "auto", "plan"])
async def test_a_created_session_keeps_hages_mode_name_and_its_gate_reads_back(
    monkeypatch, tmp_path, mode
) -> None:
    class SpawnConn:
        async def initialize(self, **_: Any) -> None:
            pass

        async def new_session(self, *, cwd: str) -> SimpleNamespace:
            return SimpleNamespace(session_id="chat-1", config_options=None)

        async def set_session_mode(self, **_: Any) -> None:
            pass

    async def fake_spawn(stack, client, *command, cwd, env, intercept=None):
        return SpawnConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", fake_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    session = await adapter.create_session(
        cwd=str(tmp_path), mode=mode, on_update=lambda frame: None
    )
    assert session.mode == mode
    assert adapter.gate(session.mode).coverage in {"none", "partial"}


def catalog_of(*ids: str) -> ModelCatalog:
    return ModelCatalog("test", tuple(CatalogModel(model_id) for model_id in ids))


async def test_a_model_the_list_does_not_name_is_refused_before_the_spawn(
    monkeypatch, tmp_path
) -> None:
    async def no_spawn(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the spawn must not run for a model the list does not name")

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", no_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path

    async def listed() -> ModelCatalog:
        return catalog_of("gpt-5.6-sol-high", "auto")

    monkeypatch.setattr(adapter, "model_catalog", listed)
    with pytest.raises(OperationUnavailable, match="has no model 'nope'"):
        await adapter.create_session(
            cwd=str(tmp_path),
            mode="auto",
            on_update=lambda frame: None,
            config={"model": "nope"},
        )


async def test_a_create_for_a_model_the_list_does_not_name_is_refused_with_no_spawn(
    monkeypatch, tmp_path
) -> None:
    async def no_spawn(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the create must be refused before any process starts")

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", no_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")

    async def listed() -> ModelCatalog:
        return catalog_of("gpt-5.6-sol-high", "auto")

    monkeypatch.setattr(adapter, "model_catalog", listed)
    with pytest.raises(OperationUnavailable, match="has no model 'nope'"):
        await adapter.check_create({"model": "nope"})
    await adapter.check_create({"model": "auto"})


async def test_a_parameterised_id_is_checked_by_its_id_and_the_list_is_read_once(
    monkeypatch, tmp_path
) -> None:
    calls = 0

    async def listed() -> ModelCatalog:
        nonlocal calls
        calls += 1
        return catalog_of("gpt-5.5", "auto")

    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    monkeypatch.setattr(adapter, "model_catalog", listed)
    await adapter._check_model({"model": "gpt-5.5[context=272k,reasoning=medium]"})
    await adapter._check_model({"model": "auto"})
    assert calls == 1
    with pytest.raises(OperationUnavailable):
        await adapter._check_model({"model": "gpt-5.5x[context=1m]"})


async def test_a_resume_with_the_model_the_agent_reported_reaches_the_spawn(
    monkeypatch, tmp_path
) -> None:
    spawned: list[tuple[str, ...]] = []

    class Spawned(Exception):
        pass

    async def stop_at_spawn(stack, client, *command, **kwargs):
        spawned.append(command)
        raise Spawned

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", stop_at_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path

    async def listed() -> ModelCatalog:
        return catalog_of("gpt-5.6-sol-high", "auto")

    monkeypatch.setattr(adapter, "model_catalog", listed)
    with pytest.raises(Spawned):
        await adapter.resume_session(
            agent_session_id="chat-1",
            cwd=str(tmp_path),
            mode="auto",
            config={"model": "auto-smart"},
            on_update=lambda frame: None,
        )
    assert "auto-smart" in spawned[0]


async def test_a_list_that_cannot_be_read_does_not_refuse_the_spawn(monkeypatch) -> None:
    async def unreadable() -> ModelCatalog:
        raise OperationUnavailable("cursor-agent exited 1")

    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    monkeypatch.setattr(adapter, "model_catalog", unreadable)
    await adapter._check_model({"model": "anything"})


async def test_a_spawn_that_never_answers_is_refused_with_its_stderr(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("hage.extensions.cursor.adapter.SPAWN_WAIT", 0.05)

    class SilentConn:
        async def initialize(self, **_: Any) -> None:
            await asyncio.Event().wait()

    async def silent_spawn(stack, client, *command, cwd, env, intercept=None):
        stderr = asyncio.StreamReader()
        stderr.feed_data(b"Cannot use this model\n")
        stderr.feed_eof()
        await client.watch_stderr(SimpleNamespace(stderr=stderr))
        return SilentConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", silent_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    with pytest.raises(OperationUnavailable, match="did not answer.*Cannot use this model"):
        await adapter.create_session(
            cwd=str(tmp_path), mode="auto", on_update=lambda frame: None, config={"model": "x"}
        )


@pytest.mark.parametrize("opening", ["create", "resume"])
async def test_a_session_the_agent_never_answers_is_refused_with_its_stderr(
    monkeypatch, tmp_path, opening
) -> None:
    """The deadline covers `session/new` and `session/load` too, not only `initialize`."""
    monkeypatch.setattr("hage.extensions.cursor.adapter.SPAWN_WAIT", 0.05)

    class SilentSession:
        async def initialize(self, **_: Any) -> None:
            return None

        async def new_session(self, **_: Any) -> None:
            await asyncio.Event().wait()

        async def load_session(self, **_: Any) -> None:
            await asyncio.Event().wait()

    async def spawn_with_stderr(stack, client, *command, cwd, env, intercept=None):
        stderr = asyncio.StreamReader()
        stderr.feed_data(b"Session store is locked\n")
        stderr.feed_eof()
        await client.watch_stderr(SimpleNamespace(stderr=stderr))
        return SilentSession(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", spawn_with_stderr)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    with pytest.raises(OperationUnavailable, match="did not answer.*Session store is locked"):
        if opening == "create":
            await adapter.create_session(
                cwd=str(tmp_path), mode="auto", on_update=lambda frame: None
            )
        else:
            await adapter.resume_session(
                agent_session_id="chat-1",
                cwd=str(tmp_path),
                mode="auto",
                config=None,
                on_update=lambda frame: None,
            )


async def test_a_session_refused_after_the_handshake_carries_cursors_stderr(
    monkeypatch, tmp_path
) -> None:
    class RefusingConn:
        async def initialize(self, **_: Any) -> None:
            pass

        async def new_session(self, *, cwd: str) -> None:
            raise ConnectionError("Connection closed")

    async def refusing_spawn(stack, client, *command, cwd, env, intercept=None):
        stderr = asyncio.StreamReader()
        stderr.feed_data(b"Cannot use this model: gpt-x[reasoning=high]\n")
        stderr.feed_eof()
        await client.watch_stderr(SimpleNamespace(stderr=stderr))
        return RefusingConn(), SimpleNamespace(stderr=None, pid=None, returncode=None)

    monkeypatch.setattr("hage.extensions.cursor.adapter.spawn", refusing_spawn)
    adapter = CursorAdapter(chats="/none", projects="/none", command="cursor-agent")
    adapter.hage_home = tmp_path
    with pytest.raises(OperationUnavailable, match="Cannot use this model: gpt-x"):
        await adapter.create_session(
            cwd=str(tmp_path), mode="auto", on_update=lambda frame: None, config={"model": "gpt-x"}
        )


def test_the_model_list_names_each_model_and_its_default() -> None:
    from hage.extensions.cursor import models as cursor_models

    listed = "Available models\n\nauto - Auto (default)\ngpt-5.6-sol-high - GPT-5.6 Sol 1M High\n"
    catalog = cursor_models.parse(listed)
    assert [(m.id, m.default) for m in catalog.models] == [
        ("auto", True),
        ("gpt-5.6-sol-high", False),
    ]


async def test_a_cancelled_open_ends_the_process_it_started(tmp_path, monkeypatch) -> None:
    adapter = CursorAdapter(chats=str(tmp_path / "chats"), projects=str(tmp_path / "projects"))
    ended: list[str] = []
    attached = asyncio.Event()

    async def connect(self, stack, tree, launch, on_update, on_permission, keep_replay):
        stack.callback(ended.append, "process")
        frames = cursor_session.Frames(on_update, keep_replay)
        client = CursorClient(frames.sink, on_permission)
        return cursor_session.Link(FakeConn(), None, stack), client, frames

    async def attach(conn, client):
        attached.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(CursorAdapter, "_connect", connect)
    opening = asyncio.ensure_future(
        adapter._open(
            "/work",
            None,
            None,
            None,
            lambda frame: None,
            None,
            attach,
            keep_replay=False,
            new=True,
            standing=None,
        )
    )
    await attached.wait()
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert ended == ["process"]
