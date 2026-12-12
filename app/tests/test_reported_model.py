"""The reported model of a session hage drives (#598, decided in #579): the model and effort
the agent last reported, kept on the session row next to `configAt`, and shown by one rule
in `hage ls` and `hage config`."""

from __future__ import annotations

import asyncio
import json

from conftest import FakeAdapter, FakeAgentSession, call, running_daemon

from hage.agent_api import ReportedModel, reported_update
from hage.cli import _main
from hage.daemon import Daemon
from hage.paths import Paths


async def until(check, what: str) -> None:
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


async def session(paths: Paths, adapter: FakeAdapter, **params) -> tuple[str, FakeAgentSession]:
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **params})
    return created["sessionId"], adapter.created[-1]


async def row(paths: Paths, sid: str) -> dict:
    listed = await call(paths, "session.list", {"tempCwd": "show"})
    return next(r for r in listed["sessions"] if r["sessionId"] == sid)


async def hage(paths: Paths, *argv: str) -> int:
    return await _main(["--home", str(paths.home), *argv])


def report(agent: FakeAgentSession, model: str, effort: str | None = None) -> None:
    agent.emit(reported_update(ReportedModel(model, effort)))


async def test_what_the_agent_reports_is_on_the_row_and_not_in_the_journal(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "opus"})
    before = await row(paths, sid)
    assert (before["reported"], before["configAt"]) == (None, None)

    report(agent, "claude-opus-5-5", "high")

    listed = await row(paths, sid)
    assert listed["config"] == {"model": "opus"}
    assert {k: v for k, v in listed["reported"].items() if k != "at"} == {
        "model": "claude-opus-5-5",
        "effort": "high",
    }
    assert listed["reported"]["at"] > 0
    kinds = {e["update"]["sessionUpdate"] for e in daemon.journal.read(sid).entries}
    assert "reported_model" not in kinds


async def test_the_reported_model_outlives_the_daemon(paths: Paths, adapter: FakeAdapter) -> None:
    async with running_daemon(paths, adapter):
        sid, agent = await session(paths, adapter)
        report(agent, "gpt-6.1-sol", "medium")
    async with running_daemon(paths, adapter):
        assert (await row(paths, sid))["reported"]["model"] == "gpt-6.1-sol"


async def test_a_config_change_is_older_than_the_report_it_causes(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter)
    report(agent, "opus", "high")
    stated = agent.set_config_option

    async def set_and_report(key: str, value: str) -> None:
        await stated(key, value)
        report(agent, agent.config.get("model", "opus"), agent.config.get("effort", "high"))

    agent.set_config_option = set_and_report

    await call(paths, "session.setConfig", {"sessionId": sid, "config": {"model": "sonnet"}})

    listed = await row(paths, sid)
    assert listed["reported"]["model"] == "sonnet"
    assert 0 < listed["configAt"] < listed["reported"]["at"]


async def test_session_config_has_the_reported_model(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "opus"})
    report(agent, "opus", "low")
    shown = await call(paths, "session.config", {"sessionId": sid})
    assert shown["reported"]["model"] == "opus"
    assert shown["configAt"] is None
    assert shown["origin"] == "created"


async def test_hage_ls_has_a_model_column_after_agent(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    quiet, _ = await session(paths, adapter)
    stated, _ = await session(paths, adapter, config={"model": "opus", "effort": "high"})
    differs, agent = await session(paths, adapter, config={"effort": "max"})
    report(agent, "gpt-6.1-sol", "high")
    capsys.readouterr()

    assert await hage(paths, "ls") == 0

    lines = capsys.readouterr().out.splitlines()
    head = next(line for line in lines if line.startswith("SESSION"))
    assert head.index("AGENT") < head.index("MODEL") < head.index("STATE")
    column = head.index("MODEL")

    def model_of(sid: str) -> str:
        line = next(line for line in lines if line.startswith(sid))
        return line[column:].split()[0]

    assert model_of(quiet) == "-"
    assert model_of(stated) == "opus/high"
    assert model_of(differs) == "gpt-6.1-sol/high*"


async def test_hage_ls_json_carries_the_raw_config_and_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "opus"})
    report(agent, "claude-opus-5-5")
    capsys.readouterr()

    assert await hage(paths, "ls", "--json") == 0

    [listed] = [r for r in json.loads(capsys.readouterr().out)["sessions"] if r["sessionId"] == sid]
    assert listed["config"] == {"model": "opus"}
    assert listed["reported"]["model"] == "claude-opus-5-5"
    assert listed["reported"]["effort"] is None
    assert "shown" not in listed


async def test_hage_config_prints_stated_and_reported(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "fable", "effort": "max"})
    report(agent, "opus", "high")
    capsys.readouterr()

    assert await hage(paths, "config", sid) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{sid}",
        "  stated: effort=max model=fable",
        "  reported: opus/high (just now; differs from stated)",
    ]


async def test_hage_config_says_a_clamped_effort_differs_from_stated(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, agent = await session(paths, adapter, config={"model": "gpt-6-luna", "effort": "ultra"})
    report(agent, "gpt-6-luna", "medium")
    capsys.readouterr()

    assert await hage(paths, "config", sid) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{sid}",
        "  stated: effort=ultra model=gpt-6-luna",
        "  reported: gpt-6-luna/medium (just now; differs from stated)",
    ]


async def test_hage_config_says_a_change_is_applying(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, agent = await session(paths, adapter)
    report(agent, "opus", "high")
    await call(paths, "session.setConfig", {"sessionId": sid, "config": {"model": "sonnet"}})
    capsys.readouterr()

    assert await hage(paths, "config", sid) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{sid}",
        "  stated: model=sonnet",
        "  reported: opus/high (just now; applying: model=sonnet)",
    ]


async def test_hage_config_of_a_session_nothing_reported_for(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, capsys
) -> None:
    sid, _ = await session(paths, adapter)
    capsys.readouterr()
    assert await hage(paths, "config", sid) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{sid}",
        "  stated: agent default",
        "  reported: nothing yet",
    ]
