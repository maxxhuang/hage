"""Spawning a session into a Herdr pane: hage records it, the pane's own CLI is the one writer."""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from conftest import FakeAdapter, call, every_adapter, running_daemon

from hage.adapters.base import Discovered, OperationUnavailable
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.herdr import PaneAgent, agent_name
from hage.paths import Paths


async def listed(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def rows(paths: Paths) -> list[dict]:
    return (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]


async def in_pane(paths: Paths, **params) -> dict:
    return await call(
        paths, "session.new", {"agent": "fake", "cwd": "/work/repo", "runsIn": "pane", **params}
    )


async def test_a_pane_for_an_agent_of_one_session_per_process_names_its_hage_session(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    monkeypatch.setattr(adapter, "terminal_session_env", True, raising=False)
    made = await in_pane(paths)
    assert made["pane"]["env"] == {
        "HAGE_SESSION_ID": made["sessionId"],
        "HAGE_HOME": str(paths.home),
    }


async def test_a_pane_spawn_records_a_created_session_that_runs_in_a_pane(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    made = await in_pane(paths, mode="plan", prompt="hello", description="mine")
    assert made["runsIn"] == "pane"
    assert made["pane"] == {
        "argv": ["fake", "--session-id", "pane-1", "--mode", "plan", "hello"],
        "kind": "fake",
        "cwd": "/work/repo",
    }
    assert adapter.created == []
    row = await listed(paths, made["sessionId"])
    assert (row["origin"], row["runsIn"], row["agentSessionId"]) == ("created", "pane", "pane-1")
    assert (row["mode"], row["description"]) == ("plan", "mine")
    assert row["live"] is False
    assert row["gate"]["coverage"] == "unobserved"


async def test_hage_does_not_drive_a_session_that_runs_in_a_pane(daemon: Daemon, paths: Paths):
    made = await in_pane(paths)
    for method in ("session.prompt", "session.stop", "session.resume"):
        with pytest.raises(RemoteError):
            await call(paths, method, {"sessionId": made["sessionId"], "text": "hi"})
    assert (await listed(paths, made["sessionId"]))["resumable"] is False


async def test_a_pane_spawn_files_under_its_task_and_its_parent(daemon: Daemon, paths: Paths):
    await call(paths, "task.new", {"description": "Pane work", "name": "pane"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "task": "pane"})
    made = await in_pane(paths, parent=root["sessionId"], fork=False, cwd=None)
    row = await listed(paths, made["sessionId"])
    assert (row["parentId"], row["task"], row["cwd"]) == (root["sessionId"], "pane", "/w")


async def test_an_agent_that_cannot_run_in_a_pane_is_refused_and_leaves_no_row(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane = False
    with pytest.raises(RemoteError, match="cannot run in a Herdr pane"):
        await in_pane(paths)
    assert await rows(paths) == []


async def test_runs_in_is_hage_or_pane(daemon: Daemon, paths: Paths):
    with pytest.raises(RemoteError, match="runsIn"):
        await in_pane(paths, runsIn="tmux")
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    assert (await listed(paths, made["sessionId"]))["runsIn"] == "hage"


async def test_a_session_whose_id_is_learned_binds_at_the_first_sweep_by_agent_and_directory(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    row = await listed(paths, made["sessionId"])
    assert row["agentSessionId"] is None
    assert row["livenessReason"] == "starting in its Herdr pane: answer any dialog there"
    adapter.on_disk.append(
        Discovered("learned-1", "/t/learned-1.jsonl", "/work/repo/", time.time())
    )
    await call(paths, "session.discover")
    (row,) = await rows(paths)
    assert (row["sessionId"], row["agentSessionId"], row["origin"]) == (
        made["sessionId"],
        "learned-1",
        "created",
    )
    assert row["transcript"] == "/t/learned-1.jsonl"


async def test_a_session_in_another_directory_is_not_taken_for_a_waiting_pane(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    adapter.on_disk.append(Discovered("other-1", "/t/other-1.jsonl", "/elsewhere", time.time()))
    await call(paths, "session.discover")
    assert (await listed(paths, made["sessionId"]))["agentSessionId"] is None
    assert len(await rows(paths)) == 2


async def test_the_bridge_reports_the_id_herdr_saw(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    await call(
        paths,
        "session.paneStarted",
        {"sessionId": made["sessionId"], "agentSession": {"kind": "id", "value": "seen-1"}},
    )
    assert (await listed(paths, made["sessionId"]))["agentSessionId"] == "seen-1"


async def test_a_ready_pane_is_swept_at_once(daemon: Daemon, paths: Paths, adapter: FakeAdapter):
    made = await in_pane(paths)
    assert (await listed(paths, made["sessionId"]))["transcript"] is None
    adapter.on_disk.append(Discovered("pane-1", "/t/pane-1.jsonl", "/work/repo", time.time()))
    await call(
        paths,
        "session.paneStarted",
        {"sessionId": made["sessionId"], "agentSession": {"kind": "id", "value": "pane-1"}},
    )
    assert (await listed(paths, made["sessionId"]))["transcript"] == "/t/pane-1.jsonl"


async def test_a_pane_that_never_started_leaves_no_row(daemon: Daemon, paths: Paths):
    made = await in_pane(paths)
    await call(
        paths,
        "session.paneStarted",
        {"sessionId": made["sessionId"], "error": "herdr is not running"},
    )
    assert await rows(paths) == []


async def test_a_pane_that_never_started_drops_the_read_path_it_held(daemon: Daemon, paths: Paths):
    made = await in_pane(paths)
    row = daemon.store.get(made["sessionId"])
    key = (row.agent_type, row.agent_session_id)
    daemon._read_paths[key] = (None, time.monotonic())
    await call(
        paths,
        "session.paneStarted",
        {"sessionId": made["sessionId"], "error": "herdr is not running"},
    )
    assert key not in daemon._read_paths


async def test_a_pane_that_never_started_keeps_its_row_while_ps_does_not_answer(
    paths: Paths, adapter: FakeAdapter
):
    """No process table cannot show the agent gone, so its row stays (#1063)."""
    async with running_daemon(paths, adapter, scan=lambda: None):
        made = await in_pane(paths)
        reply = await call(
            paths,
            "session.paneStarted",
            {"sessionId": made["sessionId"], "error": "herdr is not running"},
        )
        assert reply["removed"] is False
        assert [r["sessionId"] for r in await rows(paths)] == [made["sessionId"]]


async def test_a_pane_that_failed_after_the_reply_stays_exited_and_takes_no_later_agent(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    await call(
        paths,
        "session.paneStarted",
        {"sessionId": made["sessionId"], "error": "not an available shell", "afterReply": True},
    )
    failed = await listed(paths, made["sessionId"])
    assert failed["livenessReason"] == "its pane did not start: not an available shell"
    adapter.on_disk.append(Discovered("later-1", "/t/later-1.jsonl", "/work/repo", time.time()))
    await call(paths, "session.discover")
    assert (await listed(paths, made["sessionId"]))["agentSessionId"] is None
    assert len(await rows(paths)) == 2


async def test_agent_list_says_which_agents_run_in_a_pane(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    (fake,) = (await call(paths, "agent.list"))["agents"]
    assert (fake["pane"], fake["paneReason"]) == (True, None)
    adapter.pane = False
    (fake,) = (await call(paths, "agent.list"))["agents"]
    assert fake["pane"] is False
    assert "pane" in fake["paneReason"]


# -- fork into a pane --------------------------------------------------------


async def on_disk(paths: Paths, adapter: FakeAdapter, agent_session_id: str) -> dict:
    adapter.on_disk.append(
        Discovered(agent_session_id, f"/t/{agent_session_id}.jsonl", "/work/repo", time.time())
    )
    await call(paths, "session.discover")
    return next(r for r in await rows(paths) if r["agentSessionId"] == agent_session_id)


async def test_a_fork_into_a_pane_is_made_by_hage_then_resumed_in_the_pane(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    parent = await on_disk(paths, adapter, "terminal-1")
    made = await in_pane(paths, parent=parent["sessionId"], cwd=None, prompt="go on")
    assert made["forked"] is True
    (fork,) = adapter.created
    assert fork.stopped
    assert made["pane"]["argv"] == [
        "fake",
        "--resume",
        "fork-of-terminal-1",
        "--mode",
        "bypassPermissions",
        "go on",
    ]
    row = await listed(paths, made["sessionId"])
    assert (row["runsIn"], row["agentSessionId"], row["forked"], row["live"]) == (
        "pane",
        "fork-of-terminal-1",
        True,
        False,
    )
    # The pane is the writer from here: hage keeps no process on the fork.
    with pytest.raises(RemoteError):
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hi"})


async def test_a_failed_herdr_check_after_a_fork_still_records_the_fork(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    def fails() -> bool:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(adapter, "herdr_names_sessions", fails)
    parent = await on_disk(paths, adapter, "terminal-1")
    made = await in_pane(paths, parent=parent["sessionId"], cwd=None)
    assert made["forked"] is True
    assert "hage doctor" in made["paneNote"]
    row = await listed(paths, made["sessionId"])
    assert (row["runsIn"], row["agentSessionId"]) == ("pane", "fork-of-terminal-1")


async def test_the_pane_start_of_a_fork_never_runs_on_the_daemon_loop(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    """opencode's `pane_start(resume=...)` may open hage's store to learn where a session lives."""
    resumes: list[int] = []
    pane_start = adapter.pane_start

    def noted(**kwargs):
        if kwargs.get("resume"):
            resumes.append(threading.get_ident())
        return pane_start(**kwargs)

    monkeypatch.setattr(adapter, "pane_start", noted)
    parent = await on_disk(paths, adapter, "terminal-1")
    await in_pane(paths, parent=parent["sessionId"], cwd=None)
    assert len(resumes) == 2 and threading.get_ident() not in resumes


# -- each agent's command line in a pane (#185) ------------------------------


def test_claude_starts_under_an_id_hage_chooses():
    start = every_adapter()["claude"].pane_start(mode=None, prompt="hi")
    uuid.UUID(start.agent_session_id)
    assert start.argv == [
        "claude",
        "--session-id",
        start.agent_session_id,
        "--permission-mode",
        "auto",
        "hi",
    ]
    resumed = every_adapter()["claude"].pane_start(mode="plan", prompt=None, resume="f-1")
    assert (resumed.argv, resumed.agent_session_id) == (
        ["claude", "--resume", "f-1", "--permission-mode", "plan"],
        "f-1",
    )


def test_omp_states_its_approval_mode_and_learns_its_id():
    omp = every_adapter()["omp"]
    start = omp.pane_start(mode=None, prompt="hi")
    assert (start.argv, start.agent_session_id, start.mode) == (
        ["omp", "--approval-mode", "yolo", "hi"],
        None,
        "auto",
    )
    assert omp.pane_start(mode="default", prompt=None, resume="f-1").argv == [
        "omp",
        "--approval-mode",
        "always-ask",
        "--resume",
        "f-1",
    ]
    with pytest.raises(OperationUnavailable, match="plan"):
        omp.pane_start(mode="plan", prompt=None)


def test_agy_starts_in_a_pane_with_or_without_a_first_prompt():
    agy = every_adapter()["agy"]
    blank = agy.pane_start(mode=None, prompt=None)
    assert (blank.argv, blank.agent_session_id) == (["agy", "--mode", "accept-edits"], None)
    start = agy.pane_start(mode=None, prompt="hi")
    assert (start.argv, start.agent_session_id) == (
        ["agy", "--mode", "accept-edits", "-i", "hi"],
        None,
    )
    assert Daemon._pane_offer(agy, True) == (True, None)


@pytest.mark.parametrize("prompt", ["fix it\nthen test", "a\tb", "a\rb"])
async def test_a_first_prompt_herdr_cannot_put_on_argv_is_kept_apart(
    daemon: Daemon, paths: Paths, prompt: str
):
    made = await in_pane(paths, prompt=prompt)
    assert made["pane"] == {
        "argv": ["fake", "--session-id", "pane-1", "--mode", "bypassPermissions"],
        "kind": "fake",
        "cwd": "/work/repo",
        "prompt": prompt,
    }
    assert made["prompted"] is True


async def test_a_one_line_first_prompt_stays_on_argv(daemon: Daemon, paths: Paths):
    made = await in_pane(paths, prompt='it\'s "quoted" $(x) 中文')
    assert made["pane"]["argv"][-1] == 'it\'s "quoted" $(x) 中文'
    assert "prompt" not in made["pane"]


async def test_a_first_prompt_that_only_ends_with_a_line_break_stays_on_argv(
    daemon: Daemon, paths: Paths
):
    made = await in_pane(paths, prompt="  fix it\n")
    assert made["pane"]["argv"][-1] == "fix it"
    assert "prompt" not in made["pane"]


def test_pi_is_not_started_in_a_pane():
    assert every_adapter()["pi"].pane_start(mode=None, prompt="hi") is None


async def test_a_failed_start_report_keeps_a_session_whose_process_runs(
    paths: Paths, adapter: FakeAdapter, live_pid
):
    from conftest import running_daemon

    from hage.adapters.base import ProcessHandle

    handles: list[ProcessHandle] = []
    async with running_daemon(paths, adapter, scan=lambda: handles):
        made = await in_pane(paths)
        # The agent runs in its pane, but no sweep has seen it yet.
        adapter.processes[live_pid] = Discovered(
            "pane-1", None, "/work/repo", time.time(), pid=live_pid
        )
        handles.append(ProcessHandle(pid=live_pid, argv=("fake",)))
        reply = await call(
            paths, "session.paneStarted", {"sessionId": made["sessionId"], "error": "timed out"}
        )
        assert reply["removed"] is False
        row = await listed(paths, made["sessionId"])
        assert (row["runsIn"], row["pid"]) == ("pane", live_pid)


def herdr_lists(daemon: Daemon, agents: dict[str, PaneAgent]) -> None:
    async def listed_agents():
        return agents

    daemon.read_pane_agents = listed_agents


async def test_a_waiting_session_binds_to_the_id_its_named_agent_reports(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    herdr_lists(daemon, {agent_name(made["sessionId"]): PaneAgent("w1:p1", "named-1", "id")})
    await call(paths, "session.discover")
    assert (await listed(paths, made["sessionId"]))["agentSessionId"] == "named-1"


async def test_another_agent_in_the_same_directory_does_not_take_a_waiting_session(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    herdr_lists(daemon, {agent_name(made["sessionId"]): PaneAgent("w1:p1", None)})
    adapter.on_disk.append(Discovered("other-1", "/t/other-1.jsonl", "/work/repo", time.time()))
    await call(paths, "session.discover")
    assert (await listed(paths, made["sessionId"]))["agentSessionId"] is None
    assert len(await rows(paths)) == 2


async def test_a_waiting_session_whose_agent_left_its_pane_ends(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    herdr_lists(daemon, {})
    await call(paths, "session.discover")
    assert (await listed(paths, made["sessionId"]))["exitedAt"] is None
    monkeypatch.setattr("hage.daemon.PANE_GRACE", -1.0)
    await call(paths, "session.discover")
    row = await listed(paths, made["sessionId"])
    assert row["exitedAt"] is not None
    assert row["livenessReason"] == "its agent ended before its first prompt"


async def test_a_hook_binds_a_waiting_session_only_from_its_own_pane(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    adapter.pane_known_id = False
    made = await in_pane(paths)
    daemon._pane_agents = {agent_name(made["sessionId"]): PaneAgent("w1:p1", None)}
    names = {"hook-1", None}
    assert daemon._waiting_pane("fake", "/work/repo", names, pane="w2:p1", by_folder=False) is None
    assert daemon._waiting_pane("fake", "/work/repo", names, pane="", by_folder=False) is None
    found = daemon._waiting_pane("fake", "/work/repo", names, pane="w1:p1", by_folder=False)
    assert found.session_id == made["sessionId"]
    # A shim from before #198 does not say its pane: the directory decides, as before.
    assert daemon._waiting_pane("fake", "/work/repo", names).session_id == made["sessionId"]


# -- the model and effort a pane starts with, as the agent's own flags (#593) ----------

PANE_CONFIG_FLAGS = {
    "claude": ["--model", "opus", "--effort", "high"],
    "codex": ["-m", "opus", "-c", "model_reasoning_effort=high"],
    "omp": ["--model", "opus", "--thinking", "high"],
    "agy": ["--model", "opus", "--effort", "high"],
}


def argv_of(adapter, **kw) -> list[str]:
    """The argv, with the id claude mints at random written as `ID`."""
    start = adapter.pane_start(**kw)
    minted = None if kw.get("resume") else start.agent_session_id
    return ["ID" if minted and w == minted else w for w in start.argv]


@pytest.mark.parametrize("agent", sorted(PANE_CONFIG_FLAGS))
def test_a_pane_states_model_and_effort_as_the_agents_flags(agent: str):
    adapter = every_adapter()[agent]
    config = {"model": "opus", "effort": "high"}
    for resume in (None, "f-1"):
        argv = argv_of(adapter, mode=None, prompt=None, resume=resume, config=config)
        plain = argv_of(adapter, mode=None, prompt=None, resume=resume)
        at = argv.index(PANE_CONFIG_FLAGS[agent][0])
        assert argv[at : at + 4] == PANE_CONFIG_FLAGS[agent]
        assert argv[:at] + argv[at + 4 :] == plain


@pytest.mark.parametrize("agent", sorted(PANE_CONFIG_FLAGS))
def test_a_pane_with_no_config_adds_no_flag(agent: str):
    adapter = every_adapter()[agent]
    assert argv_of(adapter, mode=None, prompt="hi", config={}) == argv_of(
        adapter, mode=None, prompt="hi"
    )


@pytest.mark.parametrize("agent", sorted(PANE_CONFIG_FLAGS))
def test_a_pane_refuses_a_config_its_command_line_has_no_flag_for(agent: str):
    with pytest.raises(OperationUnavailable, match="fast"):
        every_adapter()[agent].pane_start(mode=None, prompt=None, config={"fast": "true"})


def test_the_first_prompt_stays_last_after_the_config_flags():
    argv = every_adapter()["claude"].pane_start(mode=None, prompt="hi", config={"model": "o"}).argv
    assert argv[-1] == "hi"


RESUME_CONFIG_FLAGS = {**PANE_CONFIG_FLAGS, "pi": ["--model", "opus", "--thinking", "high"]}


@pytest.mark.parametrize("agent", sorted(RESUME_CONFIG_FLAGS))
def test_the_resume_command_restates_the_stored_config(agent: str, monkeypatch):
    adapter = every_adapter()[agent]
    monkeypatch.setattr(type(adapter), "has_conversation", lambda *a: True)
    row = {"agentSessionId": "s-1", "cwd": "/w", "mode": None}
    plain = adapter.resume_argv(row)
    argv = adapter.resume_argv({**row, "config": {"model": "opus", "effort": "high", "fast": "1"}})
    flags = RESUME_CONFIG_FLAGS[agent]
    at = argv.index(flags[0])
    assert argv[at : at + 4] == flags
    assert argv[:at] + argv[at + 4 :] == plain


def test_an_omp_row_with_omps_own_thinking_key_gets_its_flag(monkeypatch):
    """`hage new --set thinking=high` stores omp's own key; Move to Herdr must not refuse it."""
    omp = every_adapter()["omp"]
    monkeypatch.setattr(type(omp), "has_conversation", lambda *a: True)
    config = {"model": "opus", "thinking": "high"}
    for argv in (
        omp.pane_start(mode=None, prompt=None, resume="f-1", config=config).argv,
        omp.resume_argv({"agentSessionId": "f-1", "config": config}),
    ):
        at = argv.index("--model")
        assert argv[at : at + 4] == ["--model", "opus", "--thinking", "high"]


def test_codex_takes_the_config_flags_before_the_thread_id_on_both_resumes():
    """`codex resume [OPTIONS] [SESSION_ID] [PROMPT]`, as its `--help` says."""
    codex = every_adapter()["codex"]
    config = {"model": "opus"}
    for argv in (
        codex.resume_argv({"agentSessionId": "s-1", "config": config}),
        codex.pane_start(mode=None, prompt=None, resume="s-1", config=config).argv,
    ):
        assert argv[-1] == "s-1"
        assert argv.index("-m") < argv.index("s-1")


async def test_a_pane_spawn_passes_the_config_and_records_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    made = await in_pane(paths, prompt="hi", config={"model": "opus", "effort": "high"})
    assert made["pane"]["argv"] == [
        "fake",
        "--session-id",
        "pane-1",
        "--mode",
        "bypassPermissions",
        "--model",
        "opus",
        "--effort",
        "high",
        "hi",
    ]
    assert made["config"] == {"effort": "high", "model": "opus"}
    assert (await listed(paths, made["sessionId"]))["config"] == {"effort": "high", "model": "opus"}


async def test_a_pane_spawn_with_no_config_records_none(daemon: Daemon, paths: Paths):
    made = await in_pane(paths)
    assert "--model" not in made["pane"]["argv"]
    assert (await listed(paths, made["sessionId"]))["config"] == {}


async def test_a_pane_spawn_with_a_refused_config_leaves_no_row(daemon: Daemon, paths: Paths):
    with pytest.raises(RemoteError, match="fast"):
        await in_pane(paths, config={"fast": "true"})
    assert await rows(paths) == []


async def test_a_refused_pane_start_comes_before_herdr_is_asked(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    # `herdr integration status` can take 10 s: a refusal must not wait for it.
    asked: list[bool] = []
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: asked.append(True) or True)
    with pytest.raises(RemoteError, match="fast"):
        await in_pane(paths, config={"fast": "true"})
    assert asked == []
    await in_pane(paths)
    assert asked == [True]


async def test_a_pane_whose_first_prompt_was_not_typed_gets_one_note(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, monkeypatch
):
    monkeypatch.setattr(adapter, "pane_prompt_waits_for_session", True)
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: False)
    made = await in_pane(paths, prompt="fix it\nthen test")
    row = await listed(paths, made["sessionId"])
    assert "integration" in row["unsentPrompt"]["reason"]
    assert "paneNote" not in made
    adapter.pane_known_id = False
    assert "hage doctor" in (await in_pane(paths))["paneNote"]
