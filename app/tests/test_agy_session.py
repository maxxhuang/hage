"""App-created agy sessions over `agy -p` stream-json, against a fake agy (#100, #103)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from conftest import asks_about, call, running_daemon

from hage.adapters.base import OperationUnavailable, UnsupportedOperation
from hage.cli import RemoteError
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy import policy as agy_policy
from hage.extensions.agy import session as agy_session
from hage.extensions.agy.adapter import AgyAdapter

FAKE = Path(__file__).parent / "fake_agy.py"


@pytest.fixture
def spawns(tmp_path, monkeypatch) -> Path:
    log = tmp_path / "agy-argv.jsonl"
    monkeypatch.setenv("FAKE_AGY_LOG", str(log))
    monkeypatch.setenv("FAKE_AGY_SLOW", "30")
    return log


@pytest.fixture
def transcripts(tmp_path, monkeypatch) -> Path:
    """The fake writes its transcript under the adapter's home, read every 0.05 s."""
    home = tmp_path / "agy-home"
    monkeypatch.setenv("FAKE_AGY_HOME", str(home))
    monkeypatch.setattr(agy_session, "TAIL_EVERY", 0.05)
    return home


def argvs(log: Path) -> list[list[str]]:
    return [json.loads(line)["argv"] for line in log.read_text().splitlines()]


def agy(tmp_path: Path) -> AgyAdapter:
    return AgyAdapter(home=str(tmp_path / "agy-home"), command=[sys.executable, str(FAKE)])


async def created(tmp_path: Path, mode: str | None = None, config=None):
    seen: list[dict] = []
    session = await agy(tmp_path).create_session(
        cwd=str(tmp_path), mode=mode, on_update=seen.append, config=config
    )
    return session, seen


def texts(seen: list[dict]) -> str:
    return "".join(
        u["update"]["content"]["text"]
        for u in seen
        if u["update"]["sessionUpdate"] == "agent_message_chunk"
    )


def tool_updates(updates: list[dict]) -> list[tuple[str, str]]:
    return [
        (u["sessionUpdate"], u["toolCallId"])
        for u in updates
        if u["sessionUpdate"].startswith("tool_call")
    ]


async def until(predicate, seconds: float = 5.0) -> None:
    for _ in range(int(seconds / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


# -- the adapter --------------------------------------------------------------


def test_created_sessions_can_be_driven_and_foreign_ones_stay_read_only():
    adapter = AgyAdapter()
    caps = adapter.session_capabilities("created")
    assert (caps.create, caps.prompt, caps.cancel, caps.resume) == (True, True, True, True)
    assert (caps.set_mode, caps.set_config, caps.load) == (False, True, False)
    foreign = adapter.session_capabilities("foreign")
    assert not (foreign.prompt or foreign.cancel or foreign.resume)


async def test_one_process_takes_two_prompts(tmp_path, spawns):
    session, seen = await created(tmp_path)
    try:
        assert await session.prompt("one") == "end_turn"
        assert await session.prompt("two") == "end_turn"
        assert texts(seen) == "echo:oneecho:two"
        assert len(argvs(spawns)) == 1
        assert all(u["sessionId"] == session.agent_session_id for u in seen)
    finally:
        await session.stop()


async def test_the_argv_states_the_mode_model_and_effort(tmp_path, spawns):
    session, _ = await created(tmp_path, config={"model": "m-1", "effort": "high"})
    await session.stop()
    [argv] = argvs(spawns)
    assert argv[:4] == ["--input-format", "stream-json", "--output-format", "stream-json"]
    assert argv[argv.index("--mode") + 1] == "accept-edits"
    assert argv[argv.index("--model") + 1] == "m-1"
    assert argv[argv.index("--effort") + 1] == "high"
    assert argv[-1] == "-p="
    assert "--sandbox" not in argv and "--dangerously-skip-permissions" not in argv
    assert session.mode == "accept-edits" and session.config == {"model": "m-1", "effort": "high"}


async def test_plan_is_a_mode_and_an_unknown_mode_is_refused(tmp_path, spawns):
    session, _ = await created(tmp_path, mode="plan")
    await session.stop()
    assert argvs(spawns)[0][argvs(spawns)[0].index("--mode") + 1] == "plan"
    with pytest.raises(OperationUnavailable, match="accept-edits"):
        await created(tmp_path, mode="bypassPermissions")
    with pytest.raises(OperationUnavailable, match="model"):
        await created(tmp_path, config={"temperature": "1"})


async def test_a_tool_step_becomes_a_tool_call_and_its_update(tmp_path, spawns):
    session, seen = await created(tmp_path)
    try:
        await session.prompt("tool please")
    finally:
        await session.stop()
    calls = [u["update"] for u in seen if u["update"]["sessionUpdate"].startswith("tool_call")]
    assert [c["sessionUpdate"] for c in calls] == ["tool_call", "tool_call_update"]
    assert calls[0]["title"] == "run_command" and calls[0]["rawInput"] == {"CommandLine": "ls"}
    assert calls[1]["toolCallId"] == calls[0]["toolCallId"]
    assert calls[1]["status"] == "completed"


async def test_cancel_ends_the_turn_and_restarts_the_conversation(tmp_path, spawns):
    session, seen = await created(tmp_path)
    try:
        turn = asyncio.create_task(session.prompt("slow one"))
        queued = asyncio.create_task(session.prompt("after"))
        await until(lambda: texts(seen))
        assert await session.cancel() == ["after"]
        assert await turn == "cancelled"
        assert await queued == "not_sent"
        first, second = argvs(spawns)
        assert "--conversation" not in first
        assert second[second.index("--conversation") + 1] == session.agent_session_id
        assert await session.prompt("again") == "end_turn"
    finally:
        await session.stop()


async def test_each_agy_process_of_a_session_names_its_hage_session(tmp_path, spawns):
    seen: list[dict] = []
    adapter = agy(tmp_path)
    adapter.hage_home = tmp_path / "hage-home"
    session = await adapter.create_session(
        cwd=str(tmp_path), mode=None, on_update=seen.append, hage_session_id="s_mine"
    )
    try:
        turn = asyncio.create_task(session.prompt("slow one"))
        await until(lambda: texts(seen))
        await session.cancel()
        await turn
        lines = [json.loads(line) for line in spawns.read_text().splitlines()]
        home = str(tmp_path / "hage-home")
        assert [(line["hageSession"], line["hageHome"]) for line in lines] == [("s_mine", home)] * 2
    finally:
        await session.stop()


async def test_each_agy_process_of_a_session_says_when_it_started(tmp_path, spawns):
    """#798: agy's schedules live in its process, so the view needs the current one's start."""
    before = time.time()
    session, seen = await created(tmp_path)
    try:
        first = session.process_started_at
        assert before <= first <= time.time()
        turn = asyncio.create_task(session.prompt("slow one"))
        await until(lambda: texts(seen))
        await session.cancel()
        await turn
        assert session.process_started_at > first
    finally:
        await session.stop()


async def test_cancel_while_idle_does_nothing(tmp_path, spawns):
    session, _ = await created(tmp_path)
    try:
        await session.cancel()
        assert len(argvs(spawns)) == 1
        assert await session.prompt("still here") == "end_turn"
    finally:
        await session.stop()


async def test_stop_while_a_turn_runs_cancels_it(tmp_path, spawns):
    session, seen = await created(tmp_path)
    turn = asyncio.create_task(session.prompt("slow"))
    await until(lambda: texts(seen))
    await asyncio.wait_for(session.stop(), 5)
    assert await turn == "cancelled"
    assert len(argvs(spawns)) == 1


async def test_resume_continues_the_conversation_in_a_new_process(tmp_path, spawns):
    first, _ = await created(tmp_path)
    await first.stop()
    seen: list[dict] = []
    resumed = await agy(tmp_path).resume_session(
        agent_session_id=first.agent_session_id,
        cwd=str(tmp_path),
        mode="plan",
        config={"model": "m-2"},
        on_update=seen.append,
    )
    try:
        assert resumed.agent_session_id == first.agent_session_id
        assert await resumed.prompt("back") == "end_turn"
    finally:
        await resumed.stop()
    argv = argvs(spawns)[1]
    assert argv[argv.index("--conversation") + 1] == first.agent_session_id
    assert argv[argv.index("--mode") + 1] == "plan" and "m-2" in argv


def flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


async def test_a_config_change_respawns_agy_once_before_the_next_turn(tmp_path, spawns):
    session, seen = await created(tmp_path, config={"model": "m-1", "effort": "high"})
    try:
        assert await session.prompt("one") == "end_turn"
        await session.set_config_option("model", "m-2")
        await session.set_config_option("effort", "low")
        assert len(argvs(spawns)) == 1
        assert await session.prompt("two") == "end_turn"
        assert await session.prompt("three") == "end_turn"
    finally:
        await session.stop()
    first, second = argvs(spawns)
    assert (flag(first, "--model"), flag(first, "--effort")) == ("m-1", "high")
    assert (flag(second, "--model"), flag(second, "--effort")) == ("m-2", "low")
    assert flag(second, "--conversation") == session.agent_session_id
    assert flag(second, "--mode") == "accept-edits"
    assert session.config == {"model": "m-2", "effort": "low"}
    assert texts(seen) == "echo:oneecho:twoecho:three"


async def test_agent_default_drops_the_flag_from_the_respawn(tmp_path, spawns):
    session, _ = await created(tmp_path, config={"model": "m-1", "effort": "high"})
    try:
        await session.set_config_option("effort", None)
        assert await session.prompt("one") == "end_turn"
    finally:
        await session.stop()
    first, second = argvs(spawns)
    assert (flag(first, "--effort"), flag(second, "--effort")) == ("high", None)
    assert flag(second, "--model") == "m-1"
    assert session.config == {"model": "m-1"}


async def test_a_cancel_after_a_config_change_restarts_on_the_new_model(tmp_path, spawns):
    session, seen = await created(tmp_path)
    try:
        turn = asyncio.create_task(session.prompt("slow one"))
        await until(lambda: texts(seen))
        await session.cancel()
        assert await turn == "cancelled"
        await session.set_config_option("model", "m-2")
        assert await session.prompt("again") == "end_turn"
    finally:
        await session.stop()
    assert [flag(a, "--model") for a in argvs(spawns)] == [None, None, "m-2"]


async def test_a_model_agy_refuses_fails_the_next_turn_with_agys_error(
    tmp_path, spawns, monkeypatch
):
    monkeypatch.setenv("FAKE_AGY_NO_MODEL", "nope")
    session, seen = await created(tmp_path)
    try:
        await session.set_config_option("model", "nope")
        with pytest.raises(OperationUnavailable, match="model nope is not recognized"):
            await session.prompt("hello")
    finally:
        await session.stop()
    assert seen[-1]["update"]["sessionUpdate"] == "session_exit"


async def test_a_refusal_before_agys_model_list_is_the_error_the_turn_fails_with(
    tmp_path, spawns, monkeypatch
):
    monkeypatch.setenv("FAKE_AGY_NO_MODEL", "nope")
    monkeypatch.setenv("FAKE_AGY_LIST_MODELS", "1")
    session, _ = await created(tmp_path)
    try:
        await session.set_config_option("model", "nope")
        with pytest.raises(OperationUnavailable) as failed:
            await session.prompt("hello")
    finally:
        await session.stop()
    assert failed.value.reason == (
        "model nope is not recognized as a known model or custom model in settings"
    )


async def test_a_config_key_agy_does_not_take_is_refused(tmp_path, spawns):
    session, _ = await created(tmp_path)
    try:
        with pytest.raises(OperationUnavailable, match="temperature"):
            await session.set_config_option("temperature", "1")
    finally:
        await session.stop()


async def test_replay_is_not_offered(tmp_path, spawns):
    with pytest.raises(UnsupportedOperation):
        await agy(tmp_path).resume_session(
            agent_session_id="x",
            cwd=str(tmp_path),
            mode=None,
            config=None,
            on_update=lambda u: None,
            replay=True,
        )


async def test_a_failure_before_init_is_agys_own_error(tmp_path, spawns, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_FAIL", "Authentication required")
    with pytest.raises(OperationUnavailable, match="Authentication required"):
        await created(tmp_path)


async def test_an_exit_in_a_turn_fails_it_and_reports_the_exit(tmp_path, spawns):
    session, seen = await created(tmp_path)
    with pytest.raises(OperationUnavailable, match="model went away"):
        await session.prompt("crash now")
    await until(lambda: any(u["update"]["sessionUpdate"] == "session_exit" for u in seen))
    exit_ = next(u["update"] for u in seen if u["update"]["sessionUpdate"] == "session_exit")
    assert exit_["kind"] == "fatal" and "model went away" in exit_["reason"]
    with pytest.raises(OperationUnavailable):
        await session.prompt("too late")


async def test_an_exit_after_agys_error_result_keeps_the_session(tmp_path, spawns):
    session, seen = await created(tmp_path)
    try:
        with pytest.raises(OperationUnavailable, match="Spend cap breached"):
            await session.prompt("spent")
        assert await session.prompt("again") == "end_turn"
        assert "echo:again" in texts(seen)
        assert not [u for u in seen if u["update"]["sessionUpdate"] == "session_exit"]
        assert [flag(a, "--conversation") for a in argvs(spawns)] == [
            None,
            session.agent_session_id,
        ]
    finally:
        await session.stop()


async def test_replies_behind_a_running_schedule_show_from_the_transcript(
    tmp_path, spawns, transcripts, monkeypatch
):
    """agy holds stdout behind a running `schedule` until its cron ends (#264)."""
    monkeypatch.setenv("FAKE_AGY_SCHEDULE", "2")
    session, seen = await created(tmp_path)
    try:
        turn = asyncio.create_task(session.prompt("schedule a check"))
        await until(lambda: texts(seen) == "scheduledtick", 1.5)
        assert not turn.done()
        assert await turn == "end_turn"
    finally:
        await session.stop()
    assert texts(seen) == "scheduledtick"
    updates = [u["update"] for u in seen]
    assert not any(u["sessionUpdate"] == "turn_end" for u in updates)
    assert tool_updates(updates) == [("tool_call", "2"), ("tool_call_update", "2")]


async def test_a_cron_run_between_turns_shows_once_before_the_next_prompt(
    tmp_path, spawns, transcripts
):
    """agy 1.5.5 holds a cron's steps between turns on stdout until the next prompt (#545)."""
    session, seen = await created(tmp_path)
    try:
        assert await session.prompt("cron check") == "end_turn"
        await until(lambda: texts(seen) == "scheduledtick", 2)
        between = len(seen)
        assert await session.prompt("two") == "end_turn"
    finally:
        await session.stop()
    assert texts(seen) == "scheduledtick" + "echo:two"
    assert texts(seen[between:]) == "echo:two"
    updates = [u["update"] for u in seen]
    assert tool_updates(updates) == [
        ("tool_call", "1"),
        ("tool_call_update", "1"),
        ("tool_call", "5"),
        ("tool_call_update", "5"),
    ]
    assert not any(u["sessionUpdate"] == "turn_end" for u in updates)


async def test_steps_of_a_turn_are_not_repeated_from_the_transcript(
    tmp_path, spawns, transcripts, monkeypatch
):
    monkeypatch.setenv("FAKE_AGY_SCHEDULE", "0")
    session, seen = await created(tmp_path)
    try:
        assert await session.prompt("schedule a check") == "end_turn"
        await asyncio.sleep(0.3)
    finally:
        await session.stop()
    assert texts(seen) == "scheduledtick"
    assert tool_updates([u["update"] for u in seen]) == [
        ("tool_call", "2"),
        ("tool_call_update", "2"),
    ]


async def test_a_resumed_session_does_not_show_the_old_transcript_again(
    tmp_path, spawns, transcripts
):
    session, seen = await created(tmp_path)
    assert await session.prompt("cron check") == "end_turn"
    await until(lambda: texts(seen) == "scheduledtick", 2)
    await session.stop()
    again: list[dict] = []
    resumed = await agy(tmp_path).resume_session(
        agent_session_id=session.agent_session_id,
        cwd=str(tmp_path),
        mode=None,
        config=None,
        on_update=again.append,
    )
    try:
        await asyncio.sleep(0.3)
    finally:
        await resumed.stop()
    assert again == []


async def test_a_transcript_that_shrinks_is_read_again_from_its_start(
    tmp_path, spawns, transcripts, caplog
):
    session, seen = await created(tmp_path)
    try:
        assert await session.prompt("cron check") == "end_turn"
        await until(lambda: texts(seen) == "scheduledtick", 2)
        path = (
            transcripts
            / "brain"
            / session.agent_session_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        record = {
            "step_index": 99,
            "type": "PLANNER_RESPONSE",
            "content": "after",
            "status": "DONE",
        }
        path.write_text(json.dumps(record) + "\n")
        await until(lambda: texts(seen) == "scheduledtickafter", 2)
        await asyncio.sleep(0.2)
    finally:
        await session.stop()
    assert texts(seen) == "scheduledtickafter"
    assert [r.levelname for r in caplog.records if "shrank" in r.getMessage()] == ["WARNING"]


async def test_stop_while_a_schedule_runs_ends_the_transcript_reads(
    tmp_path, spawns, transcripts, monkeypatch
):
    monkeypatch.setenv("FAKE_AGY_SCHEDULE", "30")
    session, seen = await created(tmp_path)
    turn = asyncio.create_task(session.prompt("schedule a check"))
    await until(lambda: texts(seen) == "scheduledtick")
    await asyncio.wait_for(session.stop(), 5)
    assert await turn == "cancelled"
    shown = len(seen)
    await asyncio.sleep(0.2)
    assert len(seen) == shown


# -- the / list: agy's skills ----------------------------------------------------

SKILLS = Path(__file__).parent / "fixtures" / "agy" / "skills.json"


@pytest.fixture
def skills(tmp_path, monkeypatch) -> None:
    """The measured `agy -p /skills` answer (agy 1.4.0), its project skill under the cwd."""
    listed = tmp_path / "skills.json"
    listed.write_text(SKILLS.read_text().replace("{cwd}", str(tmp_path)))
    monkeypatch.setenv("FAKE_AGY_SKILLS", str(listed))


def command_lists(seen: list[dict]) -> list[list[dict]]:
    return [
        u["update"]["availableCommands"]
        for u in seen
        if u["update"]["sessionUpdate"] == "available_commands_update"
    ]


async def test_the_skills_are_the_slash_commands_with_their_scope(tmp_path, spawns, skills):
    session, seen = await created(tmp_path)
    try:
        await until(lambda: command_lists(seen))
        assert await session.prompt("one") == "end_turn"
    finally:
        await session.stop()
    [listed] = command_lists(seen)
    assert [(c["name"], c["description"].rsplit(" (", 1)[1]) for c in listed] == [
        ("agy-customizations", "built-in)"),
        ("claude-hud:SKILL", "plugin)"),
        ("ask-matt", "user)"),
        ("hage-probe", "project)"),
    ]
    assert listed[3]["description"] == "A probe skill for hage. (project)"
    assert all(u["sessionId"] == session.agent_session_id for u in seen)
    assert len(argvs(spawns)) == 1


async def test_a_cancel_restart_reads_the_skills_again(tmp_path, spawns, skills):
    session, seen = await created(tmp_path)
    try:
        await until(lambda: command_lists(seen))
        turn = asyncio.create_task(session.prompt("slow one"))
        await until(lambda: texts(seen))
        await session.cancel()
        assert await turn == "cancelled"
        await until(lambda: len(command_lists(seen)) == 2)
    finally:
        await session.stop()


async def test_no_skills_list_logs_one_line_and_never_fails_the_session(tmp_path, spawns, caplog):
    session, seen = await created(tmp_path)
    try:
        assert await session.prompt("one") == "end_turn"
        await until(lambda: "agy skills not listed" in caplog.text)
    finally:
        await session.stop()
    assert not command_lists(seen)
    assert caplog.text.count("agy skills not listed") == 1


async def test_a_slow_skills_list_holds_neither_the_start_nor_the_stop(
    tmp_path, spawns, skills, monkeypatch, caplog
):
    monkeypatch.setenv("FAKE_AGY_SKILLS_SLOW", "30")
    session, seen = await asyncio.wait_for(created(tmp_path), 5)
    try:
        assert await asyncio.wait_for(session.prompt("one"), 5) == "end_turn"
    finally:
        await asyncio.wait_for(session.stop(), 5)
    assert not command_lists(seen)


async def test_a_skills_list_with_no_answer_is_given_up(
    tmp_path, spawns, skills, monkeypatch, caplog
):
    monkeypatch.setenv("FAKE_AGY_SKILLS_SLOW", "30")
    monkeypatch.setattr(agy_session, "SKILLS_WAIT", 0.3)
    session, seen = await created(tmp_path)
    try:
        await until(lambda: "no answer" in caplog.text)
    finally:
        await session.stop()
    assert not command_lists(seen)


def test_a_missing_binary_is_a_condition(tmp_path):
    adapter = AgyAdapter(command=["/nonexistent/agy"])
    with pytest.raises(OperationUnavailable, match="not found"):
        asyncio.run(adapter.create_session(cwd=str(tmp_path), mode=None, on_update=print))


def test_agys_own_commands_are_refused_and_a_skill_is_not(tmp_path):
    adapter = agy(tmp_path)
    for text in ("/help", "  /Help me", "/model gemini-3-pro", "/clear\nthen this"):
        assert "agy runs its own commands only in its TUI" in adapter.refuse_prompt(text)
    for text in ("/my-skill review this", "/nosuch-thing", "help", "say /help", "", "  "):
        assert adapter.refuse_prompt(text) is None


# -- through the daemon -------------------------------------------------------


def daemon_with_agy(paths, adapter, tmp_path):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "agy": agy(tmp_path)})


async def test_the_daemon_creates_prompts_cancels_and_resumes(paths, adapter, tmp_path, spawns):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        assert made["mode"] == "accept-edits"
        assert made["capabilities"]["cancel"] is True
        assert made["gate"]["coverage"] == "partial"
        sid = made["sessionId"]
        assert (await call(paths, "session.prompt", {"sessionId": sid, "text": "one"}))[
            "stopReason"
        ] == "end_turn"
        assert (await call(paths, "session.prompt", {"sessionId": sid, "text": "two"}))[
            "stopReason"
        ] == "end_turn"

        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow-turn-xyz"})
        )
        await until(lambda: "echo:slow" in texts(list(d.journal.read(sid).entries)))
        await call(paths, "session.cancel", {"sessionId": sid})
        assert (await turn)["stopReason"] == "cancelled"
        row = next(
            r for r in (await call(paths, "session.list"))["sessions"] if r["sessionId"] == sid
        )
        assert row["live"] is True

        await call(paths, "session.stop", {"sessionId": sid})
        assert d.store.get(sid).liveness == "exited-clean"
        resumed = await call(paths, "session.resume", {"sessionId": sid})
        assert resumed["agentSessionId"] == made["agentSessionId"]
        assert (await call(paths, "session.prompt", {"sessionId": sid, "text": "three"}))[
            "resumed"
        ] is False
        await call(paths, "session.stop", {"sessionId": sid})


async def test_an_agy_cron_reads_ended_once_its_session_is_resumed(
    paths, adapter, tmp_path, spawns, transcripts
):
    """#798: agy's crons live in its process. A resume starts another one, so the cron that the
    old process made reads ended, not active; a cron the new process makes is active."""

    async def states(sid: str) -> list[str]:
        rows = (await call(paths, "session.list", {"ids": [sid], "schedules": True}))["sessions"]
        return [s["state"] for s in rows[0]["schedules"]]

    async with daemon_with_agy(paths, adapter, tmp_path):
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "own-cron"})
        assert await states(sid) == ["active"]
        await call(paths, "session.stop", {"sessionId": sid})
        # agy stamps whole seconds: a cron made in the process's first second is not older.
        await asyncio.sleep(1)
        await call(paths, "session.resume", {"sessionId": sid})
        assert await states(sid) == ["ended"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "own-cron"})
        assert await states(sid) == ["ended", "active"]
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_view_of_an_agy_session_gets_its_skills(paths, adapter, tmp_path, spawns, skills):
    async with daemon_with_agy(paths, adapter, tmp_path):
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]

        async def view() -> list[dict]:
            got: list[dict] = []
            await call(
                paths,
                "session.watch",
                {"sessionId": sid, "follow": False},
                on_notification=lambda m, p: got.append(p),
            )
            return got

        lists: list[list[dict]] = []
        for _ in range(500):
            if lists := command_lists(await view()):
                break
            await asyncio.sleep(0.01)
        assert [c["name"] for c in lists[-1]][-1] == "hage-probe"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_crash_marks_the_session_and_the_next_prompt_resumes(
    paths, adapter, tmp_path, spawns
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        with pytest.raises(RemoteError, match="model went away"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "crash"})
        await until(lambda: sid not in d.live)
        assert d.store.get(sid).liveness == "exited-crashed"
        again = await call(paths, "session.prompt", {"sessionId": sid, "text": "hello"})
        assert again["resumed"] is True and again["stopReason"] == "end_turn"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_an_inference_error_that_ends_agy_keeps_the_session_live(
    paths, adapter, tmp_path, spawns
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        with pytest.raises(RemoteError, match="Spend cap breached"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "spent"})
        await until(lambda: len(argvs(spawns)) == 2)
        assert sid in d.live and d.store.get(sid).liveness == "alive"
        again = await call(paths, "session.prompt", {"sessionId": sid, "text": "hello"})
        assert again["resumed"] is False and again["stopReason"] == "end_turn"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_hage_config_reaches_agy_at_the_next_turn_and_waits_out_a_running_one(
    paths, adapter, tmp_path, spawns, monkeypatch
):
    monkeypatch.setenv("FAKE_AGY_SLOW", "1")
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        sid = made["sessionId"]
        reply = await call(
            paths, "session.setConfig", {"sessionId": sid, "config": {"model": "m-2"}}
        )
        assert reply["status"] == "applied"
        await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})

        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow two"})
        )
        await until(lambda: "echo:s" in texts(list(d.journal.read(sid).entries)))
        reply = await call(
            paths, "session.setConfig", {"sessionId": sid, "config": {"effort": "low"}}
        )
        assert reply["status"] == "held"
        assert (await turn)["stopReason"] == "end_turn"
        await call(paths, "session.prompt", {"sessionId": sid, "text": "three"})
        assert d.store.get(sid).config == {"model": "m-2", "effort": "low"}
        await call(paths, "session.stop", {"sessionId": sid})
    spawned = argvs(spawns)
    assert [(flag(a, "--model"), flag(a, "--effort")) for a in spawned] == [
        (None, None),
        ("m-2", None),
        ("m-2", "low"),
    ]
    assert all(flag(a, "--conversation") == made["agentSessionId"] for a in spawned[1:])


def hook_event(conversation: str, step: int = 2) -> dict:
    return {
        "agent": "agy",
        "event": "PreToolUse",
        "payload": {
            "conversationId": conversation,
            "workspacePaths": ["/tmp/agy-ws"],
            "stepIdx": step,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf build"}},
        },
    }


async def first_ask(paths) -> dict:
    for _ in range(400):
        if asks := (await call(paths, "ask.pending"))["asks"]:
            return asks[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no ask ever appeared")


async def test_a_hook_ask_on_an_app_created_agy_session_is_asked(paths, adapter, tmp_path, spawns):
    asks_about(paths, "agy", "run_command")
    async with daemon_with_agy(paths, adapter, tmp_path):
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        asking = asyncio.create_task(
            call(paths, "hook.permission", hook_event(made["agentSessionId"]))
        )
        ask = await first_ask(paths)
        assert ask["sessionId"] == made["sessionId"]
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await asking)["stdout"]["decision"] == "allow"
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


@pytest.mark.parametrize(
    "method,reason",
    [
        ("session.cancel", "the session was interrupted"),
        ("session.stop", "the session was stopped"),
    ],
)
async def test_cancel_and_stop_close_open_hook_asks(
    paths, adapter, tmp_path, spawns, method, reason
):
    asks_about(paths, "agy", "run_command")
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        sid = made["sessionId"]
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "slow"})
        )
        asking = asyncio.create_task(
            call(paths, "hook.permission", hook_event(made["agentSessionId"]))
        )
        ask = await first_ask(paths)
        await call(paths, method, {"sessionId": sid})
        answer = await asking
        assert answer["stdout"]["decision"] == "deny" and reason in answer["stdout"]["reason"]
        assert not answer.get("unreachable")
        closed = d.store.get_ask(ask["askId"])
        assert closed.state == "cancelled" and closed.note == reason
        assert (await turn)["stopReason"] == "cancelled"
        if method == "session.cancel":
            await call(paths, "session.stop", {"sessionId": sid})


async def test_a_gating_policy_offers_only_deny_on_an_app_created_session(
    paths, adapter, tmp_path, spawns, agy_policy_files
):
    """Headless, agy soft-denies a call its policy gates whatever hage answers (#153)."""
    (agy_policy_files / "settings.json").write_text(json.dumps({"model": "x"}))
    asks_about(paths, "agy", "run_command")
    async with daemon_with_agy(paths, adapter, tmp_path):
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        asking = asyncio.create_task(
            call(paths, "hook.permission", hook_event(made["agentSessionId"]))
        )
        ask = await first_ask(paths)
        assert ask["kinds"] == ["reject_once"]
        assert ask["agentPolicy"]["policy"] == "request-review"
        with pytest.raises(RemoteError) as refused:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "blocks the call in headless mode" in str(refused.value)
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
        await asyncio.wait_for(asking, 2)


async def test_at_its_deadline_a_gating_policy_s_ask_ends_not_run_on_an_app_created_session(
    paths, adapter, tmp_path, spawns, agy_policy_files
):
    (agy_policy_files / "settings.json").write_text(json.dumps({"model": "x"}))
    paths.settings.write_text(
        json.dumps({"askTools": {"agy": ["run_command"]}, "askDeadline": {"agy": 0.3}})
    )
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        reply = await asyncio.wait_for(
            call(paths, "hook.permission", hook_event(made["agentSessionId"])), 2
        )
        assert reply["stdout"] is None
        (ended,) = d.store.asks_for_session(made["sessionId"])
        assert (ended.state, ended.ended_by, ended.result) == (
            "ended-elsewhere",
            "policy",
            "not-run",
        )
        assert "request-review blocks the call in headless mode" in ended.note
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


@pytest.fixture
def agy_hooks(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "hooks.json"
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(path))
    return path


async def test_with_hage_s_hook_installed_agy_starts_with_the_hook_as_its_only_gate(
    paths, tmp_path, spawns, agy_hooks
):
    """`--dangerously-skip-permissions` only when this home's hook can ask (#172, #174)."""
    adapter = agy(tmp_path)
    adapter.hage_home = paths.home
    for _ in range(2):
        session = await adapter.create_session(cwd=str(tmp_path), mode=None, on_update=print)
        await session.stop()
        agy_hook.install(paths.home, paths.socket)
    without, with_hook = argvs(spawns)
    assert agy_policy.SKIP_FLAG not in without and agy_policy.SKIP_FLAG in with_hook
    resumed = await adapter.resume_session(
        agent_session_id="c-1", cwd=str(tmp_path), mode=None, config=None, on_update=print
    )
    await resumed.stop()
    assert agy_policy.SKIP_FLAG in argvs(spawns)[-1]


async def test_the_daemon_tells_the_agy_adapter_its_home(
    paths, adapter, tmp_path, spawns, agy_hooks
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        assert d.adapters["agy"].hage_home == paths.home


async def test_an_ask_on_an_agy_hage_started_has_no_deadline(
    paths, adapter, tmp_path, spawns, monkeypatch
):
    """Under the flag no decision runs the call, so hage holds the ask until an answer (#174)."""
    monkeypatch.setattr(agy_policy, "_argv", lambda pid: ["agy", agy_policy.SKIP_FLAG])
    paths.settings.write_text(
        json.dumps({"askTools": {"agy": ["run_command"]}, "askDeadline": {"agy": 0.2}})
    )
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        made = await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)})
        asking = asyncio.create_task(
            call(
                paths,
                "hook.permission",
                {**hook_event(made["agentSessionId"]), "parentPid": os.getpid()},
            )
        )
        ask = await first_ask(paths)
        assert ask["kinds"] == ["allow_once", "reject_once"] and ask["agentPolicy"] is None
        assert d.store.get_ask(ask["askId"]).deadline_at is None
        await asyncio.sleep(0.5)
        assert not asking.done() and d.store.get_ask(ask["askId"]).state == "pending"
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await asking)["stdout"]["decision"] == "allow"
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


async def test_a_send_during_a_turn_is_queued_and_an_interrupt_gives_it_back(
    paths, adapter, tmp_path, spawns
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        first = await call(
            paths, "session.prompt", {"sessionId": sid, "text": "slow-turn-xyz", "wait": False}
        )
        assert first["sent"] == "started"
        await until(lambda: "echo:slow" in texts(list(d.journal.read(sid).entries)))

        queued = await call(paths, "session.prompt", {"sessionId": sid, "text": "after"})
        assert queued["sent"] == "queued"

        assert (await call(paths, "session.cancel", {"sessionId": sid}))["notSent"] == ["after"]
        await until(lambda: not d.live[sid].turns)
        await call(paths, "session.stop", {"sessionId": sid})


async def test_an_agy_command_is_refused_and_the_session_stays_alive(
    paths, adapter, tmp_path, spawns
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        with pytest.raises(RemoteError, match="agy runs its own commands only in its TUI: /help"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "/help"})
        assert sid in d.live and len(argvs(spawns)) == 1
        assert not [
            e for e in d.journal.read(sid).entries if e["update"]["sessionUpdate"] == "turn_started"
        ]
        reply = await call(paths, "session.prompt", {"sessionId": sid, "text": "/my-skill go"})
        assert reply["stopReason"] == "end_turn" and reply["resumed"] is False
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_spawn_with_an_agy_command_as_its_first_prompt_starts_nothing(
    paths, adapter, tmp_path, spawns
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        with pytest.raises(RemoteError, match="only in its TUI: /clear"):
            await call(
                paths, "session.new", {"agent": "agy", "cwd": str(tmp_path), "prompt": "/clear"}
            )
        assert not d.store.list() and not spawns.exists()


def turn_marks(entries) -> list[str]:
    marks = []
    for e in entries:
        kind = e["update"]["sessionUpdate"]
        if kind in ("turn_started", "turn_ended"):
            marks.append(kind)
        elif kind == "agent_message_chunk":
            marks.append(e["update"]["content"]["text"])
    return marks


CRON_THEN_TWO = [
    "turn_started",
    "scheduled",
    "turn_ended",
    "tick",
    "turn_started",
    "echo:two",
    "turn_ended",
]


async def test_a_cron_run_between_turns_is_journaled_outside_any_turn(
    paths, adapter, tmp_path, spawns, transcripts
):
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "cron check"})
        await until(lambda: "tick" in texts(list(d.journal.read(sid).entries)), 3)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        await call(paths, "session.stop", {"sessionId": sid})
        assert turn_marks(d.journal.read(sid).entries) == CRON_THEN_TWO


async def test_a_cron_step_not_yet_read_when_a_prompt_comes_shows_before_its_turn(
    paths, adapter, tmp_path, spawns, transcripts, monkeypatch
):
    monkeypatch.setattr(agy_session, "TAIL_EVERY", 60)
    async with daemon_with_agy(paths, adapter, tmp_path) as d:
        sid = (await call(paths, "session.new", {"agent": "agy", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "cron check"})
        conversation = d.live[sid].agent.agent_session_id
        written = transcripts / "brain" / conversation / ".system_generated" / "logs"
        await until(lambda: "tick" in "".join(p.read_text() for p in written.glob("*.jsonl")), 3)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
        await call(paths, "session.stop", {"sessionId": sid})
        assert turn_marks(d.journal.read(sid).entries) == CRON_THEN_TWO
