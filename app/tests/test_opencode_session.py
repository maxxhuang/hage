"""The adapter drives `fake_opencode_acp.py` over real stdio. The real binary is driven by
`test_real_agents.py` and `vh`.
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from opencode_rig import WAIT, Rig, until

from hage.adapters.base import Choice, ForkSource, OperationUnavailable
from hage.adapters.models import ModelCatalog
from hage.extensions.opencode import session as opencode_session
from hage.extensions.opencode.adapter import OpencodeAdapter


@pytest.fixture
def rig(opencode_rigs: Callable[..., Rig]) -> Rig:
    return opencode_rigs()


@pytest.fixture(autouse=True)
def stops_are_short(monkeypatch) -> None:
    monkeypatch.setattr(opencode_session, "STOP_WAIT", 1.0)


async def test_a_created_session_runs_in_hages_own_opencode_folders(rig: Rig, monkeypatch) -> None:
    monkeypatch.setenv("OPENCODE_DB", "/elsewhere/opencode.db")
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", '{"policies": []}')
    monkeypatch.setenv("OPENCODE_PERMISSION", "{}")
    monkeypatch.delenv("HAGE_STARTED", raising=False)
    await rig.create(mode="auto")
    [env] = rig.fact("env")
    home = rig.root / "hage" / "opencode"
    assert env["XDG_DATA_HOME"] == str(home / "data")
    assert env["XDG_CONFIG_HOME"] == str(home / "config")
    assert env["XDG_STATE_HOME"] == str(home / "state")
    assert env["XDG_CACHE_HOME"] == str(home / "cache")
    assert env["opencode_variables"] == ["OPENCODE_CONFIG_CONTENT"]
    assert env["HAGE_SESSION_ID"] == "hage-1"
    # hage's OpenCode plugin forwards only a fire's asks in a process that has it.
    assert env["HAGE_STARTED"] == "1"
    assert env["cwd"] == str(rig.root / "work")
    assert all((home / name).is_dir() for name in ("data", "config", "state", "cache"))


@pytest.mark.parametrize("mode", ["default", "plan"])
async def test_a_gated_mode_sets_the_policy_that_makes_every_tool_ask(rig: Rig, mode: str) -> None:
    await rig.create(mode=mode)
    [env] = rig.fact("env")
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {
        "policies": [
            {"action": "experimental.tool.auto", "resource": "*", "effect": "deny"},
            {"action": "experimental.tool.auto", "resource": "question:*", "effect": "allow"},
        ]
    }


async def test_auto_mode_sets_no_policy(rig: Rig) -> None:
    await rig.create(mode="auto")
    [env] = rig.fact("env")
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {}


async def test_the_standing_text_is_a_private_file_for_the_life_of_the_process(rig: Rig) -> None:
    session = await rig.create(mode="auto", standing="Always say hello.")
    [env] = rig.fact("env")
    [path] = json.loads(env["OPENCODE_CONFIG_CONTENT"])["instructions"]
    assert Path(path).parent == rig.root / "hage" / "opencode" / "standing"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert await session.prompt("hello") == "end_turn"
    assert rig.fact("standing")[-1]["text"] == "Always say hello."
    await session.stop()
    assert not os.path.exists(path)


async def test_a_resume_names_the_same_standing_file_as_the_create(rig: Rig) -> None:
    first = await rig.create(mode="auto", standing="First text.")
    agent_id = first.agent_session_id
    await first.stop()
    resumed = await rig.adapter.resume_session(
        agent_session_id=agent_id,
        cwd=str(rig.root / "work"),
        mode="auto",
        config=None,
        on_update=rig.frames.append,
        standing="Second text.",
        hage_session_id="hage-1",
    )
    rig.sessions.append(resumed)
    first_env, second_env = rig.fact("env")
    [first_path] = json.loads(first_env["OPENCODE_CONFIG_CONTENT"])["instructions"]
    [second_path] = json.loads(second_env["OPENCODE_CONFIG_CONTENT"])["instructions"]
    assert first_path == second_path
    assert Path(second_path).name == "hage-1.md"
    assert Path(second_path).read_text() == "Second text."
    assert stat.S_IMODE(os.stat(second_path).st_mode) == 0o600
    await resumed.stop()
    assert not os.path.exists(second_path)


async def test_a_standing_file_that_a_dead_process_left_is_written_again(rig: Rig) -> None:
    stale = rig.root / "hage" / "opencode" / "standing" / "hage-1.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("left by a process that died")
    stale.chmod(0o644)
    session = await rig.create(mode="auto", standing="Fresh text.")
    assert stale.read_text() == "Fresh text."
    assert stat.S_IMODE(os.stat(stale).st_mode) == 0o600
    await session.stop()


async def test_the_folder_and_file_work_of_a_create_never_runs_on_the_daemon_loop(
    rig: Rig, monkeypatch
) -> None:
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    for name in ("probe", "_prepare"):
        real = getattr(rig.adapter, name)
        monkeypatch.setattr(
            rig.adapter,
            name,
            lambda *args, real=real: ran_on.append(threading.get_ident()) or real(*args),
        )
    await rig.create(mode="auto", standing="Some text.")
    assert len(ran_on) == 2 and loop_thread not in ran_on


async def test_the_store_lookup_of_a_fork_never_runs_on_the_daemon_loop(
    rig: Rig, monkeypatch
) -> None:
    parent = await rig.create(mode="auto")
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    real = rig.adapter._owns
    monkeypatch.setattr(
        rig.adapter, "_owns", lambda *args: ran_on.append(threading.get_ident()) or real(*args)
    )
    source = ForkSource(parent.agent_session_id, str(rig.root / "work"), "unused", busy=False)
    child = await rig.adapter.fork_session(parent=source, mode="auto", on_update=rig.frames.append)
    rig.sessions.append(child)
    assert len(ran_on) == 1 and loop_thread not in ran_on


async def test_a_prompt_streams_the_turn_and_returns_its_stop_reason(rig: Rig) -> None:
    session = await rig.create()
    assert await session.prompt("hello") == "end_turn"
    assert rig.said() == ["echo hello"]


async def test_prompts_run_one_at_a_time_in_order(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    first = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the first prompt")
    second = asyncio.ensure_future(session.prompt("a"))
    third = asyncio.ensure_future(session.prompt("b"))
    await until(lambda: session.in_turn, "a turn")
    assert rig.prompts() == ["hold"]
    assert await session.steer("go") == "injected"
    assert await first == "end_turn"
    assert [await second, await third] == ["end_turn", "end_turn"]
    assert rig.prompts() == ["hold", "a", "b"]


async def test_a_steer_goes_into_the_running_turn(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    assert session.can_steer
    assert await session.steer("turn left") == "injected"
    assert await held == "end_turn"
    assert "steered turn left" in rig.said()
    [steering] = rig.sent("_session/steering")
    assert steering["params"]["_meta"] == {"steering": {"idleBehavior": "promptRequired"}}


async def test_a_steer_with_no_turn_sends_nothing(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    assert await session.steer("hello") == "idle"
    assert rig.sent("_session/steering") == []


async def test_a_process_with_no_steering_does_not_claim_it(opencode_rigs) -> None:
    rig = opencode_rigs("--no-steering")
    session = await rig.create(mode="auto")
    assert session.can_steer is False


async def test_a_cancel_ends_the_turn_and_gives_back_what_was_queued(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    queued = [asyncio.ensure_future(session.prompt(t)) for t in ("a", "b")]
    await until(lambda: len(session._queue) == 2, "both queued")
    assert await session.cancel() == ["a", "b"]
    assert await held == "cancelled"
    assert [await q for q in queued] == ["cancelled", "cancelled"]
    assert rig.prompts() == ["hold"]


async def prompt_two_and_drop_the_first_caller(session, rig: Rig):
    """A turn is held, and two prompts are queued behind it; the caller of the first queued
    prompt is cancelled (a dropped connection, a timeout)."""
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    gone = asyncio.ensure_future(session.prompt("gone"))
    kept = asyncio.ensure_future(session.prompt("kept"))
    await until(lambda: len(session._queue) == 2, "both queued")
    gone.cancel()
    await asyncio.gather(gone, return_exceptions=True)
    return held, kept


async def test_a_cancel_still_reaches_the_process_after_a_queued_caller_was_cancelled(
    rig: Rig,
) -> None:
    session = await rig.create(mode="auto")
    held, kept = await prompt_two_and_drop_the_first_caller(session, rig)
    assert await session.cancel() == ["kept"]
    assert await held == "cancelled"
    assert await kept == "cancelled"
    assert len(rig.sent("session/cancel")) == 1
    assert rig.prompts() == ["hold"]


async def test_a_stop_still_ends_the_process_after_a_queued_caller_was_cancelled(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    held, kept = await prompt_two_and_drop_the_first_caller(session, rig)
    await session.stop()
    assert await held == "cancelled"
    assert await kept == "cancelled"
    methods = [e.get("method") or e.get("fake") for e in rig.entries()]
    assert methods.index("session/cancel") < methods.index("eof")
    assert rig.prompts() == ["hold"]


async def test_a_queued_text_whose_caller_was_cancelled_is_never_sent(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    held, kept = await prompt_two_and_drop_the_first_caller(session, rig)
    assert await session.steer("go") == "injected"
    assert await held == "end_turn"
    assert await kept == "end_turn"
    assert rig.prompts() == ["hold", "kept"]
    await session.stop()


async def test_cancel_and_stop_still_end_a_turn_whose_caller_was_cancelled(rig: Rig) -> None:
    unretrieved: list[str] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda loop, context: unretrieved.append(context["message"])
    )
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    held.cancel()
    await asyncio.gather(held, return_exceptions=True)
    await session.cancel()
    await until(lambda: not session.in_turn, "the turn to end")
    assert len(rig.sent("session/cancel")) == 1
    assert await session.prompt("next") == "end_turn"
    await session.stop()
    gc.collect()
    assert unretrieved == []
    assert "eof" in [e.get("fake") for e in rig.entries()]


async def test_the_gate_offers_allow_and_deny_and_nothing_else(rig: Rig) -> None:
    seen: list[list[dict[str, Any]]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        seen.append(options)
        return "once"

    session = await rig.create(gate=gate)
    assert await session.prompt("ask") == "end_turn"
    assert [(o["optionId"], o["name"], o["kind"]) for o in seen[0]] == [
        ("once", "Allow", "allow_once"),
        ("reject", "Deny", "reject_once"),
    ]
    assert "ran" in rig.said()


async def test_a_deny_ends_the_turn(rig: Rig) -> None:
    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        return "reject"

    session = await rig.create(gate=gate)
    assert await session.prompt("ask") == "cancelled"
    assert "ran" not in rig.said()


async def test_a_question_is_a_question_ask_and_its_answer_reaches_the_model(rig: Rig) -> None:
    asked: list[dict[str, Any]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        asked.append({"call": tool_call, "options": options})
        return Choice("answer", {"Which colour?": "blue"})

    session = await rig.create(gate=gate)
    assert await session.prompt("question") == "end_turn"
    assert asked[0]["call"]["name"] == "question"
    assert [o["optionId"] for o in asked[0]["options"]] == ["answer", "decline"]
    assert rig.said() == ['answered {"q0": "blue"}']


async def test_a_declined_question_ends_the_turn(rig: Rig) -> None:
    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        return "decline"

    session = await rig.create(gate=gate)
    assert await session.prompt("question") == "cancelled"


async def test_a_stop_cancels_a_running_turn_before_the_process_ends(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    await session.stop()
    assert await held == "cancelled"
    methods = [e.get("method") or e.get("fake") for e in rig.entries()]
    assert methods.index("session/cancel") < methods.index("eof")
    assert rig.fact("eof")[0]["in_turn"] is False
    assert "session/close" not in methods


async def test_a_stop_is_bounded_when_the_process_never_answers_the_cancel(
    opencode_rigs,
) -> None:
    rig = opencode_rigs("--ignore-cancel")
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    await asyncio.wait_for(session.stop(), WAIT)
    await until(lambda: rig.fact("eof"), "the process to see stdin end")
    assert rig.fact("eof")[0]["in_turn"] is True
    held.cancel()


async def test_a_stopped_session_takes_no_prompt(rig: Rig) -> None:
    session = await rig.create()
    await session.stop()
    with pytest.raises(OperationUnavailable):
        await session.prompt("late")


async def test_a_mode_change_inside_the_gate_reaches_the_process(rig: Rig) -> None:
    session = await rig.create(mode="default")
    await session.set_mode("plan")
    assert session.mode == "plan"
    assert rig.sent("session/set_mode")[-1]["params"]["modeId"] == "plan"
    await session.set_mode("default")
    assert rig.sent("session/set_mode")[-1]["params"]["modeId"] == "build"


@pytest.mark.parametrize(("start", "to"), [("default", "auto"), ("plan", "auto"), ("auto", "plan")])
async def test_a_mode_change_across_the_gate_is_refused(rig: Rig, start: str, to: str) -> None:
    session = await rig.create(mode=start)
    before = len(rig.sent("session/set_mode"))
    with pytest.raises(OperationUnavailable, match="fixed when the process starts"):
        await session.set_mode(to)
    assert len(rig.sent("session/set_mode")) == before
    assert session.mode == start


async def test_the_model_then_the_effort_then_the_mode_are_stated_after_the_start(rig: Rig) -> None:
    await rig.create(mode="plan", config={"model": "fake/scripted", "effort": "high"})
    calls = [
        (e["method"], (e["params"].get("configId") or e["params"].get("modeId")))
        for e in rig.entries()
        if e.get("method") in ("session/new", "session/set_config_option", "session/set_mode")
    ]
    assert calls == [
        ("session/new", None),
        ("session/set_config_option", "model"),
        ("session/set_config_option", "effort"),
        ("session/set_mode", "plan"),
    ]


async def test_the_model_is_pinned_even_when_none_was_asked_for(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    [call] = rig.sent("session/set_config_option")
    assert call["params"]["configId"] == "model"
    assert call["params"]["value"] == "fake/scripted"
    assert session.config == {"model": "fake/scripted"}


async def test_a_model_change_reaches_the_session(rig: Rig) -> None:
    session = await rig.create(mode="auto")
    await session.set_config_option("model", "fake/other")
    assert rig.sent("session/set_config_option")[-1]["params"]["value"] == "fake/other"
    assert session.config["model"] == "fake/other"


async def test_an_effort_the_model_does_not_have_is_refused_and_the_process_ends(rig: Rig) -> None:
    with pytest.raises(OperationUnavailable, match="no effort"):
        await rig.create(mode="auto", config={"model": "fake/other", "effort": "high"})
    await until(lambda: rig.fact("eof"), "the process to end")


async def test_a_mode_hage_does_not_have_is_refused_before_a_process_starts(rig: Rig) -> None:
    with pytest.raises(OperationUnavailable, match="no mode"):
        await rig.create(mode="yolo")
    assert rig.entries() == []


async def test_a_provider_limit_is_the_plan_or_usage_limit_reply(rig: Rig) -> None:
    session = await rig.create()
    with pytest.raises(OperationUnavailable, match=r"Free usage limit.*\(provider\.free-limit\)"):
        await session.prompt("fail")


async def test_a_session_resumes_in_a_new_process_without_replay(rig: Rig) -> None:
    first = await rig.create(mode="auto")
    await first.prompt("remember this")
    agent_id = first.agent_session_id
    await first.stop()
    resumed = await rig.adapter.resume_session(
        agent_session_id=agent_id,
        cwd=str(rig.root / "work"),
        mode="auto",
        config={"model": "fake/scripted"},
        on_update=rig.frames.append,
    )
    rig.sessions.append(resumed)
    assert resumed.agent_session_id == agent_id
    assert [e["params"]["sessionId"] for e in rig.sent("session/resume")] == [agent_id]
    assert rig.sent("session/load") == []
    assert len(rig.fact("env")) == 2
    assert rig.sent("session/set_config_option")[-1]["params"]["value"] == "fake/scripted"


async def test_a_resume_that_wants_the_replay_loads_the_session_and_marks_the_frames(
    rig: Rig,
) -> None:
    first = await rig.create(mode="auto")
    await first.prompt("remember this")
    agent_id = first.agent_session_id
    await first.stop()
    rig.frames.clear()
    resumed = await rig.adapter.resume_session(
        agent_session_id=agent_id,
        cwd=str(rig.root / "work"),
        mode="auto",
        config=None,
        on_update=rig.frames.append,
        replay=True,
    )
    rig.sessions.append(resumed)
    assert [e["params"]["sessionId"] for e in rig.sent("session/load")] == [agent_id]
    replayed = [f for f in rig.frames if f["update"].get("sessionUpdate") == "user_message_chunk"]
    assert [f["update"]["content"]["text"] for f in replayed] == ["remember this"]
    assert all(f["replay"] for f in replayed)
    assert await resumed.prompt("again") == "end_turn"


async def test_a_resume_of_a_session_the_process_does_not_know_is_refused(rig: Rig) -> None:
    rig.put_in_hages_store("ses_missing")
    with pytest.raises(OperationUnavailable, match="session not found"):
        await rig.adapter.resume_session(
            agent_session_id="ses_missing",
            cwd=str(rig.root),
            mode="auto",
            config=None,
            on_update=rig.frames.append,
        )
    await until(lambda: rig.fact("eof"), "the process to end")


async def test_a_fork_is_a_new_session_that_starts_from_the_parent(rig: Rig) -> None:
    parent = await rig.create(mode="auto")
    await parent.prompt("the parent said this")
    parent_id = parent.agent_session_id
    source = ForkSource(parent_id, str(rig.root / "work"), "unused", busy=False)
    child = await rig.adapter.fork_session(
        parent=source, mode="auto", on_update=rig.frames.append, config=None
    )
    rig.sessions.append(child)
    assert child.agent_session_id != parent_id
    assert rig.sent("session/fork")[0]["params"]["sessionId"] == parent_id
    assert await child.prompt("and the child this") == "end_turn"


async def test_a_fork_reply_is_not_the_agents_default_model(opencode_rigs) -> None:
    catalogs: list[ModelCatalog] = []
    made = opencode_rigs(seen=lambda agent, catalog: catalogs.append(catalog))
    parent = await made.create(mode="auto", config={"model": "fake/other"})
    source = ForkSource(parent.agent_session_id, str(made.root / "work"), "unused", busy=False)
    reported = len(catalogs)
    child = await made.adapter.fork_session(
        parent=source, mode="auto", on_update=made.frames.append, config=None
    )
    made.sessions.append(child)

    assert len(catalogs) > reported, "the fork reply is reported"
    defaults = {model.id for catalog in catalogs for model in catalog.models if model.default}
    assert defaults == {"fake/scripted"}, "the parent's pinned model is no default of OpenCode"


async def test_a_busy_parent_is_not_forked(rig: Rig) -> None:
    parent = await rig.create(mode="auto")
    source = ForkSource(parent.agent_session_id, str(rig.root / "work"), "unused", busy=True)
    with pytest.raises(OperationUnavailable, match="the session or one of its subagents works now"):
        await rig.adapter.fork_session(parent=source, mode="auto", on_update=rig.frames.append)
    assert rig.sent("session/fork") == []


async def test_a_session_that_is_not_in_hages_store_is_not_forked(
    opencode_rigs, tmp_path: Path
) -> None:
    other = opencode_rigs(root=tmp_path / "other")
    source = ForkSource("ses_theirs", str(tmp_path), "unused", busy=False)
    with pytest.raises(OperationUnavailable, match="not in hage's store"):
        await other.adapter.fork_session(parent=source, mode="auto", on_update=lambda f: None)


async def test_a_session_that_is_not_in_hages_store_is_not_resumed(
    opencode_rigs, tmp_path: Path
) -> None:
    other = opencode_rigs(root=tmp_path / "other")
    with pytest.raises(OperationUnavailable, match="not in hage's store"):
        await other.adapter.resume_session(
            agent_session_id="ses_theirs",
            cwd=str(tmp_path),
            mode="auto",
            config=None,
            on_update=lambda f: None,
        )
    assert other.fact("env") == []


async def test_an_opencode_that_is_not_installed_is_refused_with_the_fix(tmp_path: Path) -> None:
    adapter = OpencodeAdapter(command=str(tmp_path / "missing"))
    adapter.hage_home = tmp_path / "hage"
    with pytest.raises(OperationUnavailable, match="was not found"):
        await adapter.create_session(cwd=str(tmp_path), mode="auto", on_update=lambda f: None)


async def test_a_stop_cancelled_while_it_waits_for_the_turn_still_ends_the_process(
    opencode_rigs,
) -> None:
    rig = opencode_rigs("--ignore-cancel")
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    stopping = asyncio.ensure_future(session.stop())
    await until(lambda: rig.sent("session/cancel"), "the cancel")
    stopping.cancel()
    await asyncio.gather(stopping, return_exceptions=True)
    await until(lambda: rig.fact("eof"), "the process to see stdin end")
    await asyncio.wait({held}, timeout=WAIT)
    held.cancel()


async def test_a_steer_the_agent_refuses_is_not_sent_and_the_turn_goes_on(opencode_rigs) -> None:
    rig = opencode_rigs("--steer-error")
    session = await rig.create(mode="auto")
    held = asyncio.ensure_future(session.prompt("hold"))
    await until(lambda: rig.prompts() == ["hold"], "the prompt")
    assert await session.steer("turn left") == "refused"
    assert session.in_turn
    await session.cancel()
    assert await held == "cancelled"
