"""App-created codex sessions over `codex app-server`, against a fake app-server (#383)."""

from __future__ import annotations

import asyncio
import json
import shlex
import sys
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from waits import until

from hage.adapters.base import Choice, ForkSource, OperationUnavailable
from hage.cli import RemoteError
from hage.extensions.codex.adapter import CodexAdapter
from hage.jsonrpc import UNAVAILABLE

FAKE = Path(__file__).parent / "fake_codex.py"


@pytest.fixture
def requests(tmp_path, monkeypatch) -> Path:
    log = tmp_path / "codex-requests.jsonl"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setenv("FAKE_CODEX_HOME", str(tmp_path / "codex-home"))
    return log


def sent(log: Path, method: str) -> list[dict]:
    return [
        json.loads(line)["params"]
        for line in log.read_text().splitlines()
        if json.loads(line)["method"] == method
    ]


def codex(tmp_path: Path) -> CodexAdapter:
    return CodexAdapter(home=str(tmp_path / "codex-home"), command=[sys.executable, str(FAKE)])


def texts(seen: list[dict]) -> str:
    return "".join(
        u["update"]["content"]["text"]
        for u in seen
        if u["update"]["sessionUpdate"] == "agent_message_chunk"
    )


class Gate:
    """A human at hage's asks: each ask waits until the test picks an option."""

    def __init__(self) -> None:
        self.asks: list[tuple[dict, list[dict], asyncio.Future]] = []

    async def __call__(self, tool_call, options):
        answer = asyncio.get_running_loop().create_future()
        self.asks.append((tool_call, options, answer))
        return await answer


async def created(tmp_path, mode=None, gate=None, standing=None, config=None):
    seen: list[dict] = []
    session = await codex(tmp_path).create_session(
        cwd=str(tmp_path),
        mode=mode,
        on_update=seen.append,
        config=config,
        on_permission=gate,
        standing=standing,
    )
    return session, seen


# -- the adapter ------------------------------------------------------------------


def test_created_sessions_can_be_driven_and_foreign_ones_stay_read_only():
    adapter = CodexAdapter()
    caps = adapter.session_capabilities("created")
    assert (caps.create, caps.prompt, caps.cancel, caps.resume, caps.fork) == (True,) * 5
    assert (caps.set_mode, caps.set_config, caps.load) == (False, True, False)
    foreign = adapter.session_capabilities("foreign")
    assert not (foreign.prompt or foreign.cancel or foreign.resume or foreign.fork)
    assert not foreign.set_config


def test_only_the_gated_mode_asks_in_hage():
    adapter = CodexAdapter()
    assert adapter.gate("default").coverage == "partial"
    assert adapter.gate("auto").coverage == "none"
    assert adapter.gate("bypassPermissions").coverage == "none"
    assert adapter.gate(None).coverage == "none"


def test_a_missing_binary_is_named():
    adapter = CodexAdapter(command=["/no/such/codex"])
    with pytest.raises(OperationUnavailable, match="/no/such/codex"):
        adapter.probe()


# -- create and prompt --------------------------------------------------------------


async def test_a_new_thread_takes_two_prompts_in_one_process(tmp_path, requests):
    session, seen = await created(tmp_path)
    try:
        assert session.agent_session_id
        assert await session.prompt("echo:one") == "end_turn"
        assert await session.prompt("echo:two") == "end_turn"
        assert texts(seen) == "onetwo"
        assert all(u["sessionId"] == session.agent_session_id for u in seen)
        assert {p["pid"] for p in map(json.loads, requests.read_text().splitlines())} == {
            session.pid
        }
    finally:
        await session.stop()


async def test_hage_names_itself_so_its_threads_are_marked(tmp_path, requests):
    session, _ = await created(tmp_path)
    await session.stop()
    [init] = sent(requests, "initialize")
    assert init["clientInfo"]["name"] == "hage"


@pytest.mark.parametrize(
    "mode, expected",
    [
        (
            None,
            {
                "approvalPolicy": "on-request",
                "sandbox": "workspace-write",
                "approvalsReviewer": "auto_review",
            },
        ),
        (
            "default",
            {
                "approvalPolicy": "on-request",
                "sandbox": "workspace-write",
                "approvalsReviewer": "user",
            },
        ),
        (
            "bypassPermissions",
            {
                "approvalPolicy": "never",
                "sandbox": "danger-full-access",
                "approvalsReviewer": "user",
            },
        ),
    ],
)
async def test_the_thread_states_the_modes_policy_sandbox_and_reviewer(
    tmp_path, requests, mode, expected
):
    session, _ = await created(tmp_path, mode=mode)
    await session.stop()
    [start] = sent(requests, "thread/start")
    assert {k: start.get(k) for k in expected} == expected
    assert start["cwd"] == str(tmp_path)
    assert session.mode == (mode or "auto")


async def test_an_unknown_mode_is_refused_before_any_process(tmp_path, requests):
    with pytest.raises(OperationUnavailable, match="plan"):
        await created(tmp_path, mode="plan")
    assert not requests.exists()


async def test_standing_text_is_the_threads_developer_instructions(tmp_path, requests):
    session, _ = await created(tmp_path, standing="Reply in French.")
    await session.stop()
    assert sent(requests, "thread/start")[0]["developerInstructions"] == "Reply in French."


async def test_the_model_and_effort_are_stated(tmp_path, requests):
    session, _ = await created(tmp_path, config={"model": "m-1", "effort": "low"})
    await session.prompt("echo:x")
    await session.stop()
    assert sent(requests, "thread/start")[0]["model"] == "m-1"
    assert sent(requests, "turn/start")[0]["effort"] == "low"


async def test_a_config_change_goes_on_the_next_turn_start(tmp_path, requests):
    """#595: `model` and `effort` on `turn/start`, not the experimental
    `thread/settings/update`."""
    session, _ = await created(tmp_path, config={"model": "m-1"})
    await session.prompt("echo:x")
    await session.set_config_option("model", "m-2")
    await session.set_config_option("effort", "high")
    await session.prompt("echo:y")
    await session.stop()
    first, second = sent(requests, "turn/start")
    assert (first["model"], first.get("effort")) == ("m-1", None)
    assert (second["model"], second["effort"]) == ("m-2", "high")
    assert session.config == {"model": "m-2", "effort": "high"}


async def test_agent_default_drops_the_key_from_the_next_turn(tmp_path, requests):
    session, _ = await created(tmp_path, config={"model": "m-1", "effort": "high"})
    await session.set_config_option("effort", None)
    await session.prompt("echo:x")
    await session.stop()
    (turn,) = sent(requests, "turn/start")
    assert (turn["model"], "effort" in turn) == ("m-1", False)
    assert session.config == {"model": "m-1"}


async def test_a_config_change_of_an_unknown_key_is_refused(tmp_path, requests):
    session, _ = await created(tmp_path)
    with pytest.raises(OperationUnavailable, match="colour"):
        await session.set_config_option("colour", "red")
    await session.stop()


async def test_an_unknown_config_key_is_refused(tmp_path, requests):
    with pytest.raises(OperationUnavailable, match="colour"):
        await created(tmp_path, config={"colour": "red"})


async def test_a_failed_turn_fails_the_prompt_with_codexs_error(tmp_path, requests):
    session, _ = await created(tmp_path)
    try:
        with pytest.raises(OperationUnavailable, match="usage limit"):
            await session.prompt("fail")
        assert await session.prompt("echo:ok") == "end_turn"
    finally:
        await session.stop()


async def test_skills_come_as_slash_commands(tmp_path, requests):
    session, seen = await created(tmp_path)
    try:
        await until(
            lambda: any(u["update"]["sessionUpdate"] == "available_commands_update" for u in seen)
        )
        [listed] = [
            u["update"]["availableCommands"]
            for u in seen
            if u["update"]["sessionUpdate"] == "available_commands_update"
        ]
        assert listed == [{"name": "review", "description": "Review a change (user)"}]
    finally:
        await session.stop()


# -- during a turn ------------------------------------------------------------------


async def test_prompts_during_a_turn_queue_in_order(tmp_path, requests):
    """A `turn/start` during a turn would join it as a steer: hage queues them itself."""
    session, seen = await created(tmp_path)
    try:
        first = asyncio.ensure_future(session.prompt("slow"))
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        second = asyncio.ensure_future(session.prompt("echo:next"))
        await asyncio.sleep(0.2)
        assert len(sent(requests, "turn/start")) == 1
        await session.cancel()
        assert await first == "cancelled"
        assert await second == "not_sent"
    finally:
        await session.stop()


async def test_a_steer_joins_the_running_turn(tmp_path, requests):
    session, _ = await created(tmp_path)
    try:
        assert session.can_steer
        assert await session.steer("idle steer") == "idle"
        turn = asyncio.ensure_future(session.prompt("slow"))
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        await until(lambda: session.in_turn)
        assert await session.steer("also this") == "injected"
        [steer] = sent(requests, "turn/steer")
        assert steer["input"][0]["text"] == "also this"
        await session.cancel()
        assert await turn == "cancelled"
    finally:
        await session.stop()


async def test_a_steer_while_the_turn_starts_joins_it(tmp_path, requests):
    session, _ = await created(tmp_path)
    try:
        turn = asyncio.ensure_future(session.prompt("slow"))
        await asyncio.sleep(0)
        assert session.in_turn
        assert await session.steer("early") == "injected"
        [steer] = sent(requests, "turn/steer")
        assert steer["input"][0]["text"] == "early"
        await session.cancel()
        assert await turn == "cancelled"
    finally:
        await session.stop()


async def test_a_steer_that_finds_the_turn_ended_reports_no_turn_running(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_END_ON_STEER", "1")
    session, _ = await created(tmp_path)
    try:
        turn = asyncio.ensure_future(session.prompt("slow"))
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        await until(lambda: session.in_turn)
        assert await session.steer("late") == "idle"
        assert await turn == "cancelled"
    finally:
        await session.stop()


async def test_a_steer_into_a_turn_codex_never_names_is_refused(tmp_path, requests, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 0.2)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    try:
        assert await session.steer("early") == "refused"
        assert sent(requests, "turn/steer") == []
    finally:
        await session.stop()
    assert await turn == "cancelled"


async def test_a_steer_refused_for_an_id_mismatch_leaves_the_turn_running(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_STEER_MISMATCH", "1")
    session, _ = await created(tmp_path)
    try:
        turn = asyncio.ensure_future(session.prompt("slow"))
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        await until(lambda: session.in_turn)
        assert await session.steer("early") == "refused"
        assert session.in_turn
        await session.cancel()
        assert await turn == "cancelled"
    finally:
        await session.stop()


async def test_cancel_interrupts_only_a_running_turn(tmp_path, requests):
    session, _ = await created(tmp_path)
    try:
        assert await session.cancel() == []
        assert sent(requests, "turn/interrupt") == []
        turn = asyncio.ensure_future(session.prompt("slow"))
        await until(lambda: session.in_turn)
        assert await session.cancel() == []
        assert await turn == "cancelled"
        assert len(sent(requests, "turn/interrupt")) == 1
        assert await session.prompt("echo:after") == "end_turn"
    finally:
        await session.stop()


async def test_a_steer_waiting_for_the_turn_id_ends_when_the_session_stops(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    steer = asyncio.ensure_future(session.steer("early"))
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await session.stop()
    with pytest.raises(OperationUnavailable, match="stopped"):
        await asyncio.wait_for(steer, 5)
    assert time.monotonic() - started < 2.5
    assert await turn == "cancelled"


async def test_a_cancel_waiting_for_the_turn_id_ends_when_the_session_stops(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    cancel = asyncio.ensure_future(session.cancel())
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await session.stop()
    assert await asyncio.wait_for(cancel, 5) == []
    assert time.monotonic() - started < 2.5
    assert await turn == "cancelled"


async def test_a_steer_waiting_for_the_turn_id_does_not_wait_for_codex_to_exit(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setenv("FAKE_CODEX_EXIT_DELAY", "4")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    steer = asyncio.ensure_future(session.steer("early"))
    await asyncio.sleep(0.05)
    stopping = asyncio.ensure_future(session.stop())
    with pytest.raises(OperationUnavailable, match="stopped"):
        await asyncio.wait_for(steer, 2.5)
    await asyncio.wait_for(stopping, 10)
    assert await turn == "cancelled"


async def test_a_steer_waiting_for_the_turn_id_ends_when_codex_exits(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setenv("FAKE_CODEX_EXIT_AFTER_TURN_START", "0.3")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    steer = asyncio.ensure_future(session.steer("early"))
    started = time.monotonic()
    with pytest.raises(OperationUnavailable, match="exited"):
        await asyncio.wait_for(steer, 4)
    assert time.monotonic() - started < 2.5
    with pytest.raises(OperationUnavailable):
        await turn
    await session.stop()


async def test_a_cancel_waiting_for_the_turn_id_ends_when_codex_exits(
    tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setenv("FAKE_CODEX_EXIT_AFTER_TURN_START", "0.3")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    cancel = asyncio.ensure_future(session.cancel())
    started = time.monotonic()
    assert await asyncio.wait_for(cancel, 4) == []
    assert time.monotonic() - started < 2.5
    with pytest.raises(OperationUnavailable):
        await turn
    await session.stop()


async def test_a_steer_waiting_for_the_turn_id_ends_when_the_session_dies_first(
    tmp_path, requests, monkeypatch
):
    """The exit reader can clear the pending turn/start before it is sent: the turn never gets
    an id, and only the die path can end the steer's wait."""
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    session, _ = await created(tmp_path)
    turn = asyncio.ensure_future(session.prompt("slow"))
    await until(lambda: len(sent(requests, "turn/start")) == 1)
    steer = asyncio.ensure_future(session.steer("early"))
    await asyncio.sleep(0.05)
    started = time.monotonic()
    session._die("codex app-server exited with code 3")
    with pytest.raises(OperationUnavailable, match="exited with code 3"):
        await asyncio.wait_for(steer, 4)
    assert time.monotonic() - started < 2.5
    with pytest.raises(OperationUnavailable):
        await turn
    await session._end()


# -- the gate ------------------------------------------------------------------------


async def test_a_command_approval_is_a_hage_ask_and_accept_runs_it(tmp_path, requests):
    gate = Gate()
    session, seen = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("ask"))
        await until(lambda: gate.asks)
        tool_call, options, answer = gate.asks[0]
        assert tool_call["toolCallId"] == "exec-1"
        assert "touch x" in json.dumps(tool_call)
        assert [o["kind"] for o in options] == ["allow_once", "reject_once", "cancel"]
        answer.set_result(next(o["optionId"] for o in options if o["kind"] == "allow_once"))
        assert await turn == "end_turn"
        ends = [u["update"] for u in seen if u["update"].get("toolCallId") == "exec-1"]
        assert [e["sessionUpdate"] for e in ends] == ["tool_call", "tool_call_update"]
        assert ends[-1]["status"] == "completed"
    finally:
        await session.stop()


@pytest.mark.parametrize(
    "kind, stop, status",
    [
        ("reject_once", "end_turn", "failed"),
        ("cancel", "cancelled", "failed"),
    ],
)
async def test_decline_goes_on_and_cancel_ends_the_turn(tmp_path, requests, kind, stop, status):
    gate = Gate()
    session, seen = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("ask"))
        await until(lambda: gate.asks)
        _, options, answer = gate.asks[0]
        answer.set_result(next(o["optionId"] for o in options if o["kind"] == kind))
        assert await turn == stop
        assert [
            u["update"]["status"]
            for u in seen
            if u["update"]["sessionUpdate"] == "tool_call_update"
        ] == [status]
    finally:
        await session.stop()


async def test_a_file_change_ask_shows_the_paths(tmp_path, requests):
    gate = Gate()
    session, _ = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("patch"))
        await until(lambda: gate.asks)
        tool_call, options, answer = gate.asks[0]
        assert tool_call["toolCallId"] == "patch-1"
        assert "/w/a.txt" in json.dumps(tool_call)
        answer.set_result("accept")
        assert await turn == "end_turn"
    finally:
        await session.stop()


async def test_an_interrupt_under_an_ask_withdraws_it_and_no_answer_is_sent_late(
    tmp_path, requests
):
    gate = Gate()
    session, seen = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("ask"))
        await until(lambda: gate.asks)
        await session.cancel()
        assert await turn == "cancelled"

        def withdrawn() -> list[str]:
            return [
                u["update"]["toolCallId"]
                for u in seen
                if u["update"]["sessionUpdate"] == "permission_withdrawn"
            ]

        # codex sends `serverRequest/resolved` after `turn/completed` (measured, #376).
        await until(lambda: withdrawn())
        assert withdrawn() == ["exec-1"]
        gate.asks[0][2].set_result("accept")
        await asyncio.sleep(0.2)
        assert await session.prompt("echo:still here") == "end_turn"
    finally:
        await session.stop()


async def test_no_answer_from_hage_cancels_the_request(tmp_path, requests):
    """hage gives no option when it ends the ask itself (an interrupt, a stop)."""
    gate = Gate()
    session, _ = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("ask"))
        await until(lambda: gate.asks)
        gate.asks[0][2].set_result(None)
        assert await turn == "cancelled"
    finally:
        await session.stop()


async def test_a_codex_question_is_a_hage_question(tmp_path, requests):
    gate = Gate()
    session, seen = await created(tmp_path, mode="default", gate=gate)
    try:
        turn = asyncio.ensure_future(session.prompt("question"))
        await until(lambda: gate.asks)
        _, options, answer = gate.asks[0]
        question = next(o for o in options if o["kind"] == "answer")
        assert question["questions"] == [
            {
                "question": "Which colour?",
                "header": "Colour",
                "choices": ["blue", "red"],
                "multiSelect": False,
            }
        ]
        answer.set_result(Choice(question["optionId"], answers={"Which colour?": "blue"}))
        assert await turn == "end_turn"
        assert json.loads(texts(seen)) == {"answers": {"colour": {"answers": ["blue"]}}}
    finally:
        await session.stop()


# -- resume, fork, exit --------------------------------------------------------------


async def test_resume_continues_the_thread_by_id_in_a_new_process(tmp_path, requests):
    seen: list[dict] = []
    session = await codex(tmp_path).resume_session(
        agent_session_id="t-1", cwd=str(tmp_path), mode="default", config={}, on_update=seen.append
    )
    try:
        assert session.agent_session_id == "t-1"
        [resume] = sent(requests, "thread/resume")
        assert (resume["threadId"], resume["approvalsReviewer"]) == ("t-1", "user")
        assert await session.prompt("echo:back") == "end_turn"
    finally:
        await session.stop()


async def test_the_app_server_of_one_session_names_its_hage_session(tmp_path, requests):
    """hage's `codex app-server` runs one session; codex's shared daemon is never started."""
    adapter = codex(tmp_path)
    adapter.hage_home = tmp_path / "hage-home"
    created = await adapter.create_session(
        cwd=str(tmp_path), mode=None, on_update=lambda _: None, hage_session_id="s_new"
    )
    resumed = await adapter.resume_session(
        agent_session_id="t-1",
        cwd=str(tmp_path),
        mode="default",
        config={},
        on_update=lambda _: None,
        hage_session_id="s_old",
    )
    try:
        named = {
            (json.loads(line)["hageSession"], json.loads(line)["hageHome"])
            for line in requests.read_text().splitlines()
            if json.loads(line)["method"] == "initialize"
        }
        home = str(tmp_path / "hage-home")
        assert named == {("s_new", home), ("s_old", home)}
    finally:
        await created.stop()
        await resumed.stop()


async def test_a_resume_codex_refuses_names_its_reason(tmp_path, requests, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_NO_THREAD", "1")
    with pytest.raises(OperationUnavailable, match="no rollout found"):
        await codex(tmp_path).resume_session(
            agent_session_id="t-1",
            cwd=str(tmp_path),
            mode=None,
            config={},
            on_update=lambda _: None,
        )


def rollout(tmp_path: Path, turns: list[str], open_turn: bool = False) -> str:
    path = tmp_path / "parent.jsonl"
    records = [{"type": "session_meta", "payload": {"id": "p-1", "cwd": str(tmp_path)}}]
    for turn in turns:
        records += [
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}},
            {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": turn}},
        ]
    if open_turn:
        records.append(
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "open"}}
        )
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


async def test_a_fork_takes_the_whole_idle_parent(tmp_path, requests):
    parent = ForkSource("p-1", str(tmp_path), rollout(tmp_path, ["t1", "t2"]))
    session = await codex(tmp_path).fork_session(parent=parent, mode=None, on_update=lambda _: None)
    await session.stop()
    [fork] = sent(requests, "thread/fork")
    assert fork["threadId"] == "p-1" and "lastTurnId" not in fork
    assert session.agent_session_id != "p-1"


async def test_a_fork_of_a_busy_parent_cuts_at_its_last_complete_turn(tmp_path, requests):
    parent = ForkSource(
        "p-1", str(tmp_path), rollout(tmp_path, ["t1", "t2"], open_turn=True), busy=True
    )
    session = await codex(tmp_path).fork_session(
        parent=parent, mode="default", on_update=lambda _: None
    )
    await session.stop()
    [fork] = sent(requests, "thread/fork")
    assert (fork["lastTurnId"], fork["approvalsReviewer"]) == ("t2", "user")


async def test_a_busy_parent_with_no_complete_turn_is_refused(tmp_path, requests):
    parent = ForkSource("p-1", str(tmp_path), rollout(tmp_path, [], open_turn=True), busy=True)
    with pytest.raises(OperationUnavailable, match="no complete turn"):
        await codex(tmp_path).fork_session(parent=parent, mode=None, on_update=lambda _: None)


async def test_an_exit_hage_did_not_ask_for_fails_the_turn_and_says_so(tmp_path, requests):
    session, seen = await created(tmp_path)
    with pytest.raises(OperationUnavailable):
        await session.prompt("crash")
    await until(lambda: any(u["update"]["sessionUpdate"] == "session_exit" for u in seen))
    with pytest.raises(OperationUnavailable):
        await session.prompt("echo:x")
    await session.stop()


async def test_stop_ends_the_process(tmp_path, requests):
    session, _ = await created(tmp_path)
    proc = session._proc
    await session.stop()
    assert proc.returncode is not None


# -- through the daemon ---------------------------------------------------------------


def daemon_with_codex(paths, adapter, tmp_path):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "codex": codex(tmp_path)})


async def first_ask(paths) -> dict:
    for _ in range(400):
        if asks := (await call(paths, "ask.pending"))["asks"]:
            return asks[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no ask ever appeared")


def journal_text(d, sid: str) -> str:
    return "".join(
        e["update"]["content"]["text"]
        for e in d.journal.read(sid).entries
        if (e.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
    )


async def test_the_daemon_creates_steers_cancels_and_resumes(paths, adapter, tmp_path, requests):
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)})
        assert (made["mode"], made["gate"]["coverage"]) == ("auto", "none")
        sid = made["sessionId"]
        assert (await call(paths, "session.prompt", {"sessionId": sid, "text": "echo:hi"}))[
            "stopReason"
        ] == "end_turn"
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow"})
        )
        await until(
            lambda: (
                d.live[sid].agent._running is not None and d.live[sid].agent._running.id is not None
            )
        )
        steered = await call(paths, "session.prompt", {"sessionId": sid, "text": "and this"})
        assert steered["sent"] == "steered"
        await call(paths, "session.cancel", {"sessionId": sid})
        assert (await turn)["stopReason"] == "cancelled"
        await call(paths, "session.stop", {"sessionId": sid})
        assert d.store.get(sid).liveness == "exited-clean"
        resumed = await call(paths, "session.resume", {"sessionId": sid})
        assert resumed["agentSessionId"] == made["agentSessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
    assert sent(requests, "thread/resume")[0]["threadId"] == made["agentSessionId"]


async def test_a_prompt_whose_steer_finds_the_turn_ended_is_started(
    paths, adapter, tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_END_ON_STEER", "1")
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)})
        sid = made["sessionId"]
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow"})
        )
        await until(
            lambda: (
                d.live[sid].agent._running is not None and d.live[sid].agent._running.id is not None
            )
        )
        sent_as = await call(paths, "session.prompt", {"sessionId": sid, "text": "echo:next"})
        assert sent_as["sent"] == "started"
        assert (await turn)["stopReason"] == "cancelled"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_steer_waiting_for_the_turn_id_fails_its_prompt_when_the_session_stops(
    paths, adapter, tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        slow = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow"})
        )
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        early = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "early"})
        )
        await until(lambda: d.live[sid].cycle == "steered")
        await call(paths, "session.stop", {"sessionId": sid})

        with pytest.raises(RemoteError, match="stopped") as failed:
            await asyncio.wait_for(early, 5)
        assert failed.value.code == UNAVAILABLE
        assert (await asyncio.wait_for(slow, 5))["stopReason"] == "cancelled"
    assert len(sent(requests, "turn/start")) == 1


async def test_an_extension_steer_waiting_for_the_turn_id_fails_its_prompt_when_the_session_stops(
    paths, adapter, tmp_path, requests, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_HOLD_TURN_START", "1")
    monkeypatch.setattr("hage.extensions.codex.session.TURN_ID_WAIT", 5.0)
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        slow = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow"})
        )
        await until(lambda: len(sent(requests, "turn/start")) == 1)
        live = d.live[sid]
        early = asyncio.create_task(
            d.extension_prompt(
                sid,
                "early",
                extension="agent-messages",
                sender="s_a",
                hop=1,
                if_idle=False,
                wake=False,
                channel=False,
                queue=False,
            )
        )
        await until(lambda: live.cycle == "steered")
        await call(paths, "session.stop", {"sessionId": sid})

        with pytest.raises(OperationUnavailable, match="stopped"):
            await asyncio.wait_for(early, 5)
        assert live.cycle == "running"
        assert (await asyncio.wait_for(slow, 5))["stopReason"] == "cancelled"
    assert len(sent(requests, "turn/start")) == 1


async def test_two_sessions_in_one_folder_each_describe_only_themselves(
    paths, adapter, tmp_path, requests
):
    """#583: each agent's shell runs `hage describe "<text>"` with no session."""
    hage = f"{shlex.quote(sys.executable)} -m hage --home {shlex.quote(str(paths.home))}"
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        ids = [
            (await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)}))[
                "sessionId"
            ]
            for _ in range(2)
        ]
        await asyncio.gather(
            *(
                call(paths, "session.prompt", {"sessionId": sid, "text": f"run:{hage} {cmd}"})
                for sid, cmd in zip(
                    ids, ["describe 'the left one'", "describe 'the right one'"], strict=True
                )
            )
        )
        assert [d.store.get(sid).description for sid in ids] == ["the left one", "the right one"]
        # With no variable, the parent processes find the session.
        await call(
            paths,
            "session.prompt",
            {"sessionId": ids[0], "text": f"run:env -u HAGE_SESSION_ID {hage} describe walked"},
        )
        assert [d.store.get(sid).description for sid in ids] == ["walked", "the right one"]
        for sid in ids:
            await call(paths, "session.stop", {"sessionId": sid})


async def test_an_app_server_ask_is_answered_in_hage(paths, adapter, tmp_path, requests):
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        sid = (
            await call(
                paths, "session.new", {"agent": "codex", "cwd": str(tmp_path), "mode": "default"}
            )
        )["sessionId"]
        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        ask = await first_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await turn)["stopReason"] == "end_turn"
        assert d.store.get_ask(ask["askId"]).outcome is not None
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_codex_question_is_answered_with_hage_answer(paths, adapter, tmp_path, requests):
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        sid = (
            await call(
                paths, "session.new", {"agent": "codex", "cwd": str(tmp_path), "mode": "default"}
            )
        )["sessionId"]
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "question"})
        )
        ask = await first_ask(paths)
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {"Which colour?": "red"}},
        )
        assert (await turn)["stopReason"] == "end_turn"
        assert json.loads(journal_text(d, sid)) == {"answers": {"colour": {"answers": ["red"]}}}
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_late_answer_after_an_interrupt_is_refused(paths, adapter, tmp_path, requests):
    async with daemon_with_codex(paths, adapter, tmp_path):
        sid = (
            await call(
                paths, "session.new", {"agent": "codex", "cwd": str(tmp_path), "mode": "default"}
            )
        )["sessionId"]
        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        ask = await first_ask(paths)
        await call(paths, "session.cancel", {"sessionId": sid})
        assert (await turn)["stopReason"] == "cancelled"
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await call(paths, "session.stop", {"sessionId": sid})


async def test_codex_withdrawing_an_ask_ends_it_in_hage(paths, adapter, tmp_path, requests):
    """codex resolves the request itself (here: hage's cancel with the ask open) and hage
    learns it from `serverRequest/resolved`."""
    async with daemon_with_codex(paths, adapter, tmp_path) as d:
        sid = (
            await call(
                paths, "session.new", {"agent": "codex", "cwd": str(tmp_path), "mode": "default"}
            )
        )["sessionId"]
        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        ask = await first_ask(paths)
        d.live[sid].agent._interrupt(d.live[sid].agent._running.id)
        assert (await turn)["stopReason"] == "cancelled"
        await until(lambda: d.store.get_ask(ask["askId"]).state != "pending")
        await call(paths, "session.stop", {"sessionId": sid})


# -- the reported model (#598) ----------------------------------------------------------


def reports(seen: list[dict]) -> list[tuple[str, str | None]]:
    return [
        (u["update"]["model"], u["update"]["effort"])
        for u in seen
        if u["update"]["sessionUpdate"] == "reported_model"
    ]


async def test_a_codex_session_reports_the_thread_model_then_each_turn_context(tmp_path, requests):
    session, seen = await created(tmp_path, config={"model": "gpt-6.1-sol"})
    try:
        assert reports(seen) == [("gpt-6.1-sol", "medium")]
        await session.set_config_option("effort", "high")
        await session.prompt("hello")
        await until(lambda: reports(seen)[-1:] == [("gpt-6.1-sol", "high")])
    finally:
        await session.stop()


# Measured: codex 0.172.0 takes effort `ultra` on gpt-6-luna (not listed for it) and runs
# `medium`, which `thread/settings/updated` names (#750).
async def test_a_clamped_effort_is_reported_as_codex_runs_it(tmp_path, requests):
    session, seen = await created(tmp_path, config={"model": "gpt-6-luna", "effort": "ultra"})
    try:
        await session.prompt("clamp:medium")
        await until(lambda: len(reports(seen)) == 3)
        assert reports(seen) == [
            ("gpt-6-luna", None),
            ("gpt-6-luna", "medium"),
            ("gpt-6-luna", "medium"),
        ]
    finally:
        await session.stop()


async def test_a_clamped_effort_stays_reported_on_a_turn_that_gets_no_notification(
    tmp_path, requests
):
    session, seen = await created(tmp_path, config={"model": "gpt-6-luna", "effort": "ultra"})
    try:
        await session.prompt("clamp:medium")
        await until(lambda: len(reports(seen)) == 3)
        await session.prompt("hello")
        await until(lambda: len(reports(seen)) == 4)
        assert reports(seen)[-1] == ("gpt-6-luna", "medium")
    finally:
        await session.stop()


async def test_a_changed_effort_replaces_the_clamped_one_until_codex_says_otherwise(
    tmp_path, requests
):
    session, seen = await created(tmp_path, config={"model": "gpt-6-luna", "effort": "ultra"})
    try:
        await session.prompt("clamp:medium")
        await until(lambda: len(reports(seen)) == 3)
        await session.set_config_option("effort", "high")
        await session.prompt("hello")
        await until(lambda: len(reports(seen)) == 4)
        assert reports(seen)[-1] == ("gpt-6-luna", "high")
    finally:
        await session.stop()


async def test_a_stated_effort_is_not_reported_before_the_turn_that_takes_it(tmp_path, requests):
    session, seen = await created(tmp_path, config={"effort": "max"})
    try:
        assert reports(seen) == [("gpt-fake", None)]
        await session.prompt("hello")
        await until(lambda: reports(seen)[-1:] == [("gpt-fake", "max")])
    finally:
        await session.stop()


# Measured: codex 0.172.0 signed in with a ChatGPT account, one `turn/start` each (#749).
@pytest.mark.parametrize(
    ("text", "code"),
    [
        (
            "The 'gpt-nonsense' model is not supported when using Codex with a ChatGPT account.",
            "modelNotFound",
        ),
        (
            '{"type":"error","error":{"message":"Unsupported value: \'minimal\' is not supported '
            "with the 'gpt-6.1-sol' model. Supported values are: 'low', 'medium', 'high', "
            '\'xhigh\', and \'max\'.","type":"invalid_request_error",'
            '"param":"input[8].reasoning.effort","code":"unsupported_value"},"status":400}',
            "other",
        ),
        (
            "unexpected status 403 Forbidden: This reasoning level isn't available for the "
            "selected model in your workspace. Choose an available reasoning level or another "
            "model., url: https://chatgpt.com/backend-api/codex/responses",
            "httpConnectionFailed",
        ),
        ("Reasoning effort 'xhigh' is not supported for model 'gpt-plain'.", None),
    ],
)
def test_codex_refuses_a_model_it_does_not_have_or_an_effort_a_model_does_not_take(
    text: str, code: str | None
) -> None:
    assert CodexAdapter().config_refusal(text, code)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("You've hit your usage limit for gpt-6.1-sol.", "usageLimitExceeded"),
        ("Selected model is at capacity. Please try a different model.", "serverOverloaded"),
        # Measured: codex 0.172.0 signed in, one turn over the 475,000-token window (#748).
        (
            "Codex ran out of room in the model's context window. Start a new thread or clear "
            "earlier history before retrying.",
            "contextWindowExceeded",
        ),
    ],
)
def test_codex_keeps_a_held_value_for_a_real_failure_that_names_the_model(
    text: str, code: str
) -> None:
    assert not CodexAdapter().config_refusal(text, code)


def test_codex_keeps_a_held_value_for_a_failure_that_is_not_its_config() -> None:
    # Measured: codex 0.172.0 with no login (2026-11-27), and codex's own usage-limit text.
    adapter = CodexAdapter()
    assert not adapter.config_refusal(
        "unexpected status 401 Unauthorized: Missing bearer or basic authentication in header, "
        "url: https://api.openai.com/v1/responses"
    )
    assert not adapter.config_refusal("Usage limit reached. You've reached your usage limit.")
    assert not adapter.config_refusal("usage limit reached")


async def test_a_failed_turn_carries_codexs_error_code(tmp_path, requests):
    session, _ = await created(tmp_path)
    try:
        with pytest.raises(OperationUnavailable) as failed:
            await session.prompt("fail:modelNotFound:The requested model 'x' does not exist.")
        assert failed.value.code == "modelNotFound"
    finally:
        await session.stop()


async def test_a_failed_turn_carries_the_name_of_codexs_structured_error_code(tmp_path, requests):
    # Measured (#749): an HTTP failure's `codexErrorInfo` is an object keyed by its name.
    session, _ = await created(tmp_path)
    try:
        with pytest.raises(OperationUnavailable) as failed:
            await session.prompt("fail-http:403:This reasoning level isn't available.")
        assert failed.value.code == "httpConnectionFailed"
    finally:
        await session.stop()
