"""How a command that an agent runs finds its own session (`session.caller`, #583)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import discovery
from hage.adapters.base import AgentAdapter
from hage.cli import RemoteError, _main
from hage.daemon import AGENT_NOT_GRANTED, UNAVAILABLE, Daemon
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths


async def _hage(paths: Paths, *argv: str) -> int:
    try:
        return await _main(["--home", str(paths.home), *argv])
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        print(exc.code, file=sys.stderr)
        return 1


async def _rows(paths: Paths) -> dict[str, dict]:
    return {r["sessionId"]: r for r in (await call(paths, "session.list"))["sessions"]}


class NamedFake(FakeAdapter):
    """A fake whose process takes the hage session id, as the built-in adapters' do."""

    driven_session_env = True

    def __init__(self) -> None:
        super().__init__()
        self.given: list[str | None] = []

    async def create_session(self, *, hage_session_id=None, **kwargs):
        self.given.append(hage_session_id)
        return await super().create_session(**kwargs)

    async def resume_session(self, *, hage_session_id=None, **kwargs):
        self.given.append(hage_session_id)
        return await super().resume_session(**kwargs)


async def test_a_driven_agent_process_is_given_its_hage_session_id(paths: Paths):
    adapter = NamedFake()
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
        await call(paths, "session.resume", {"sessionId": made["sessionId"]})
    assert adapter.given == [made["sessionId"], made["sessionId"]]


async def test_an_agent_that_does_not_take_the_id_is_not_given_it(paths: Paths, adapter):
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})


FAKE_ACP = Path(__file__).parent / "fake_claude_acp.py"


def _acp_agent(kind: str, tmp_path: Path) -> AgentAdapter:
    """The adapter of `kind`, over a stand-in ACP agent that writes what it was given."""
    script = tmp_path / "agent"
    script.write_text(
        f'#!/bin/sh\nexec {sys.executable} {FAKE_ACP} --env-log={tmp_path / "env"} "$@"\n'
    )
    script.chmod(0o700)
    if kind == "claude":
        return ClaudeAdapter(command=str(script))
    if kind == "omp":
        return OmpAdapter(command=str(script))
    return PiAdapter(command=str(script), pi=str(script))


@pytest.mark.parametrize("kind", ["claude", "omp", "pi"])
async def test_an_acp_agent_process_names_its_hage_session(kind, tmp_path):
    """The daemon's home goes with the id: the agent's `hage` must reach the daemon that knows it."""
    adapter = _acp_agent(kind, tmp_path)
    adapter.hage_home = tmp_path / "hage-home"
    assert adapter.driven_session_env
    session = await adapter.create_session(
        cwd=str(tmp_path), mode=None, on_update=lambda _: None, hage_session_id="s_mine"
    )
    try:
        assert json.loads((tmp_path / "env").read_text()) == {
            "HAGE_SESSION_ID": "s_mine",
            "HAGE_HOME": str(tmp_path / "hage-home"),
        }
    finally:
        await session.stop()


async def _two(paths: Paths) -> tuple[str, str]:
    a = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    b = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    return a["sessionId"], b["sessionId"]


async def test_hage_session_id_picks_one_session_of_the_nearest_agent_process(
    daemon: Daemon, paths: Paths
):
    a, b = await _two(paths)
    daemon.live_pids[a] = daemon.live_pids[b] = os.getppid()
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {"HAGE_SESSION_ID": b}})
    assert (found["sessionId"], found["via"]) == (b, "HAGE_SESSION_ID")


async def test_with_no_variable_the_parent_processes_find_the_session(daemon: Daemon, paths: Paths):
    a, b = await _two(paths)
    daemon.live_pids[a] = 999_999
    daemon.live_pids[b] = os.getppid()
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {}})
    assert (found["sessionId"], found["via"]) == (b, "process")


async def test_an_inherited_variable_loses_to_the_agent_process_above(daemon: Daemon, paths: Paths):
    """A codex TUI started in a claude pane inherits the pane's HAGE_SESSION_ID."""
    a, b = await _two(paths)
    daemon.live_pids[a] = 999_999
    daemon.live_pids[b] = os.getppid()
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {"HAGE_SESSION_ID": a}})
    assert (found["sessionId"], found["via"]) == (b, "process")


async def test_a_variable_whose_session_runs_no_process_above_finds_no_session(
    daemon: Daemon, paths: Paths
):
    """An agent started by hand in a pane shell, and not adopted, inherits the pane's id."""
    a, _ = await _two(paths)
    daemon.live_pids[a] = 999_999
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {"HAGE_SESSION_ID": a}})
    assert found["sessionId"] is None


async def test_a_variable_that_names_no_session_is_ignored(daemon: Daemon, paths: Paths):
    _, b = await _two(paths)
    daemon.live_pids[b] = os.getppid()
    found = await call(
        paths, "session.caller", {"pid": os.getpid(), "env": {"HAGE_SESSION_ID": "s_gone"}}
    )
    assert found["sessionId"] == b


async def test_a_process_that_runs_two_sessions_is_an_error_not_a_guess(
    daemon: Daemon, paths: Paths
):
    a, b = await _two(paths)
    daemon.live_pids[a] = daemon.live_pids[b] = os.getppid()
    with pytest.raises(RemoteError, match="more than one session"):
        await call(paths, "session.caller", {"pid": os.getpid(), "env": {}})


async def test_the_agents_own_variable_picks_one_session_of_a_shared_process(
    daemon: Daemon, paths: Paths
):
    a, b = await _two(paths)
    b_native = (await _rows(paths))[b]["agentSessionId"]
    daemon.live_pids[a] = daemon.live_pids[b] = os.getppid()
    found = await call(
        paths, "session.caller", {"pid": os.getpid(), "env": {"FAKE_SESSION_ID": b_native}}
    )
    assert (found["sessionId"], found["via"]) == (b, "FAKE_SESSION_ID")


async def test_with_no_agent_process_above_the_agents_own_variable_names_the_session(
    daemon: Daemon, paths: Paths
):
    """A foreign agent whose process hage does not know: its own variable, never hage's."""
    a, b = await _two(paths)
    b_native = (await _rows(paths))[b]["agentSessionId"]
    found = await call(
        paths,
        "session.caller",
        {"pid": os.getpid(), "env": {"FAKE_SESSION_ID": b_native, "HAGE_SESSION_ID": a}},
    )
    assert (found["sessionId"], found["via"]) == (b, "FAKE_SESSION_ID")


async def test_no_variable_and_no_agent_process_above_finds_no_session(
    daemon: Daemon, paths: Paths
):
    await _two(paths)
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {}})
    assert found["sessionId"] is None
    assert "no hage session runs this command" in found["why"]


async def _mine(daemon: Daemon, paths: Paths) -> tuple[str, str]:
    """Two sessions; the second runs this test's process, as an agent's command would."""
    a, b = await _two(paths)
    daemon.live_pids[b] = os.getppid()
    return a, b


async def test_describe_with_only_text_sets_the_callers_own_description(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _mine(daemon, paths)
    assert await _hage(paths, "describe", "fix the flaky test") == 0
    rows = await _rows(paths)
    assert (rows[a]["description"], rows[b]["description"]) == (None, "fix the flaky test")
    assert capsys.readouterr().out.strip() == f"{b} fix the flaky test"


async def test_describe_with_one_word_sets_it_even_when_it_is_a_session_id(
    daemon: Daemon, paths: Paths
):
    a, b = await _mine(daemon, paths)
    assert await _hage(paths, "describe", a) == 0
    rows = await _rows(paths)
    assert (rows[a]["description"], rows[b]["description"]) == (None, a)


async def test_describe_session_reads_another_sessions_description(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _mine(daemon, paths)
    await call(paths, "session.describe", {"sessionId": a, "description": "theirs"})
    assert await _hage(paths, "describe", "--session", a) == 0
    assert capsys.readouterr().out.strip() == f"{a} theirs"
    assert (await _rows(paths))[b]["description"] is None


async def test_describe_with_nothing_reads_and_clear_clears_the_own_description(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _mine(daemon, paths)
    await call(paths, "session.describe", {"sessionId": b, "description": "mine"})
    assert await _hage(paths, "describe") == 0
    assert capsys.readouterr().out.strip() == f"{b} mine"
    assert await _hage(paths, "describe", "--clear") == 0
    assert capsys.readouterr().out.strip() == f"{b} has no description"
    assert (await _rows(paths))[b]["description"] is None


async def test_describe_clear_with_a_session_clears_that_session(daemon: Daemon, paths: Paths):
    a, b = await _two(paths)
    await call(paths, "session.describe", {"sessionId": a, "description": "theirs"})
    assert await _hage(paths, "describe", "--clear", a) == 0
    assert (await _rows(paths))[a]["description"] is None


async def test_describe_session_and_text_sets_that_session(daemon: Daemon, paths: Paths):
    a, b = await _two(paths)
    await call(paths, "session.name", {"sessionId": a, "name": "billing"})
    assert await _hage(paths, "describe", "billing", "split the invoice job") == 0
    assert (await _rows(paths))[a]["description"] == "split the invoice job"


async def test_in_a_human_shell_one_word_is_still_text_and_fails(
    daemon: Daemon, paths: Paths, capsys
):
    a, _ = await _two(paths)
    await call(paths, "session.name", {"sessionId": a, "name": "billing"})
    assert await _hage(paths, "describe", "billing") != 0
    assert "no hage session runs this command" in capsys.readouterr().err
    assert (await _rows(paths))[a]["description"] is None


async def test_describe_with_no_session_to_find_fails_and_writes_nothing(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _two(paths)
    assert await _hage(paths, "describe") != 0
    assert "no hage session runs this command" in capsys.readouterr().err
    rows = await _rows(paths)
    assert (rows[a]["description"], rows[b]["description"]) == (None, None)


async def test_describe_in_a_process_that_runs_two_sessions_fails(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _two(paths)
    daemon.live_pids[a] = daemon.live_pids[b] = os.getppid()
    assert await _hage(paths, "describe", "which one") != 0
    assert "more than one session" in capsys.readouterr().err
    rows = await _rows(paths)
    assert (rows[a]["description"], rows[b]["description"]) == (None, None)


async def test_name_self_names_the_callers_own_session_and_no_args_prints_it(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _mine(daemon, paths)
    assert await _hage(paths, "name", "--self", "flaky-test") == 0
    assert await _hage(paths, "name") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "flaky-test"
    rows = await _rows(paths)
    assert (rows[a]["name"], rows[b]["name"]) == (None, "flaky-test")


async def test_name_with_one_word_reads_that_session_even_in_an_agent(
    daemon: Daemon, paths: Paths, capsys
):
    a, b = await _mine(daemon, paths)
    await call(paths, "session.name", {"sessionId": a, "name": "billing"})
    assert await _hage(paths, "name", a) == 0
    assert capsys.readouterr().out.strip() == "billing"
    assert (await _rows(paths))[b]["name"] is None


async def test_name_self_with_a_session_is_refused(daemon: Daemon, paths: Paths, capsys):
    a, _ = await _mine(daemon, paths)
    assert await _hage(paths, "name", a, "--self", "x") != 0
    assert (await _rows(paths))[a]["name"] is None


def _no_ps_answer() -> None:
    return None


def _ps_raises() -> None:
    raise OSError("ps did not start")


@pytest.fixture(params=[_no_ps_answer, _ps_raises])
def ps_fails(request, daemon: Daemon, monkeypatch):
    """`ps` does not answer; no process table is kept from before."""
    monkeypatch.setattr(discovery, "parents", request.param)
    monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    monkeypatch.delenv("HAGE_SESSION_ID", raising=False)
    daemon._parents = None


async def test_one_ps_read_that_does_not_answer_is_read_again(
    daemon: Daemon, paths: Paths, monkeypatch
):
    _, b = await _mine(daemon, paths)
    real, failed = discovery.parents, []

    def fails_once() -> dict[int, int] | None:
        if not failed:
            failed.append(True)
            return None
        return real()

    monkeypatch.setattr(discovery, "parents", fails_once)
    monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    monkeypatch.delenv("HAGE_SESSION_ID", raising=False)
    daemon._parents = None
    found = await call(paths, "session.caller", {"pid": os.getpid(), "env": {}})
    assert (found["sessionId"], found["via"]) == (b, "process")


async def test_when_ps_does_not_answer_the_caller_is_unknown_not_the_human(
    daemon: Daemon, paths: Paths, ps_fails
):
    await _mine(daemon, paths)
    with pytest.raises(RemoteError, match="ps did not answer") as error:
        await call(paths, "session.caller", {"pid": os.getpid(), "env": {}})
    assert error.value.code == UNAVAILABLE


async def test_when_ps_does_not_answer_an_agents_command_is_refused_not_run_as_the_human(
    daemon: Daemon, paths: Paths, ps_fails
):
    """Drive is off: the human may start a session and the agent may not."""
    await _mine(daemon, paths)
    for argv in (("new", "--agent", "fake", "--cwd", "/tmp"), ("message", "deliver", "m1")):
        with pytest.raises(RemoteError, match="ps did not answer") as error:
            await _hage(paths, *argv)
        assert error.value.code == UNAVAILABLE
    assert len(daemon.store.list()) == 2


async def test_when_ps_does_not_answer_the_agents_own_variable_still_names_the_session(
    daemon: Daemon, paths: Paths, ps_fails, monkeypatch
):
    _, b = await _mine(daemon, paths)
    b_native = (await _rows(paths))[b]["agentSessionId"]
    found = await call(
        paths, "session.caller", {"pid": os.getpid(), "env": {"FAKE_SESSION_ID": b_native}}
    )
    assert (found["sessionId"], found["via"]) == (b, "FAKE_SESSION_ID")
    monkeypatch.setenv("FAKE_SESSION_ID", b_native)
    with pytest.raises(RemoteError) as error:
        await _hage(paths, "new", "--agent", "fake", "--cwd", "/tmp")
    assert error.value.code == AGENT_NOT_GRANTED
