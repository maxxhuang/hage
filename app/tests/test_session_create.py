"""`hage.session.create` (#411): an extension creates a session hage drives."""

from __future__ import annotations

import asyncio

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_extension_load import write_ext
from test_spawn import on_disk

from hage import extension_host, jsonrpc
from hage.cli import RemoteError, _main
from hage.paths import Paths


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


MAKER = """
from pydantic import RootModel

from hage.extension_api import Hage


class Anything(RootModel):
    root: object = None


def register(hage: Hage) -> None:
    def create(p, call):
        try:
            return hage.session.create(**p.root)
        except ValueError as no:
            return {"refused": str(no)}

    hage.rpc("create", create, params=Anything, result=Anything)
    hage.rpc("get", lambda p, call: hage.sessions.get(p.root["id"]), params=Anything,
             result=Anything)
"""


def maker(paths: Paths, api: int = 27) -> None:
    write_ext(paths.home / "extensions", "maker", daemon=MAKER, api=api)


async def create(paths: Paths, **params) -> dict:
    return await call(
        paths, "ext.maker.create", {"agent": "fake", "cwd": "/tmp", "name": "helper", **params}
    )


async def row(paths: Paths, sid: str) -> dict:
    rows = (await call(paths, "session.list", {}))["sessions"]
    return next(r for r in rows if r["sessionId"] == sid)


async def test_an_extension_creates_a_driven_session_with_its_fields(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "ship the thing", "name": "ship"})
        made = await create(
            paths, model="m-1", standing="You are the helper.", name="ship-helper", task="ship"
        )
        listed = await row(paths, made["sessionId"])
    assert (made["name"], made["task"]) == ("ship-helper", "ship")
    assert (listed["agent"], listed["cwd"], listed["runsIn"], listed["origin"]) == (
        "fake",
        "/tmp",
        "hage",
        "created",
    )
    assert listed["drives"] and listed["live"]
    assert listed["config"] == {"model": "m-1"}
    assert (listed["name"], listed["task"], listed["taskAssignedBy"]) == (
        "ship-helper",
        "ship",
        "extension",
    )
    assert adapter.standing == ["You are the helper."]


async def test_a_taken_name_gets_the_lowest_free_number(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "helper"})
        second = await create(paths)
        third = await create(paths)
        long = await create(paths, name="x" * 64)
        cut = await create(paths, name="x" * 64)
    assert (second["name"], third["name"]) == ("helper-2", "helper-3")
    assert (long["name"], cut["name"]) == ("x" * 64, "x" * 62 + "-2")


async def test_a_fixed_name_refuses_a_rename_and_a_clear(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        fixed = (await create(paths, name="hage-assistant", fixedName=True))["sessionId"]
        free = (await create(paths, name="loose"))["sessionId"]
        refusals = []
        for asked in ({"name": "other"}, {"clear": True}, {"name": "other", "dryRun": True}):
            with pytest.raises(RemoteError) as no:
                await call(paths, "session.name", {"sessionId": fixed, **asked})
            refusals.append(str(no.value))
        renamed = await call(paths, "session.name", {"sessionId": free, "name": "other"})
        fixed_row, free_row = await row(paths, fixed), await row(paths, free)
    assert all("'hage-assistant'" in r and "is fixed" in r for r in refusals)
    assert (fixed_row["name"], fixed_row["nameFixed"]) == ("hage-assistant", True)
    assert (renamed["name"], free_row["nameFixed"]) == ("other", False)


async def test_the_standing_text_is_given_again_at_each_resume(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        sid = (await create(paths, standing="You are the helper."))["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.resume", {"sessionId": sid})
    assert adapter.standing == ["You are the helper.", "You are the helper."]


async def test_a_session_with_no_task_is_unassigned(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        sid = (await create(paths))["sessionId"]
        listed = await row(paths, sid)
    assert (listed["task"], listed["taskAssignedBy"], listed["nameFixed"]) == (None, None, False)


async def test_what_hage_cannot_create_is_refused_with_the_reason(paths, adapter, monkeypatch):
    maker(paths)
    async with running_daemon(paths, adapter):
        bad_name = await create(paths, name="Not a name!")
        reserved = await create(paths, name="assistant")
        no_task = await create(paths, task="nope")
        no_agent = await create(paths, agent="ghost")
        no_cwd = await create(paths, cwd="")
        no_bool = await create(paths, fixedName="yes")
        no_model = await create(paths, model=" ")
        monkeypatch.setattr(FakeAdapter, "standing_route", None)
        no_route = await create(paths, standing="hello")
        listed = (await call(paths, "session.list", {}))["sessions"]
    assert "is not a session name" in bad_name["refused"]
    assert "'assistant' is reserved" in reserved["refused"]
    assert "nope" in no_task["refused"]
    assert "ghost" in no_agent["refused"]
    assert no_cwd["refused"] == "create: cwd is a non-empty string, not ''"
    assert no_bool["refused"] == "create: fixedName is True or False, not 'yes'"
    assert no_model["refused"] == "create: model is a non-empty string or None, not ' '"
    assert no_route["refused"] == "fake takes no standing text"
    assert listed == []


async def test_ls_marks_the_extension_placement_and_the_fixed_name(paths, adapter, capsys):
    maker(paths)
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "ship the thing", "name": "ship"})
        fixed = (await create(paths, name="hage-assistant", fixedName=True, task="ship"))[
            "sessionId"
        ]
        plain = (
            await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "ship"})
        )["sessionId"]
        assert await _main(["--home", str(paths.home), "ls"]) == 0
    lines = capsys.readouterr().out.splitlines()
    fixed_line = next(line for line in lines if line.startswith(fixed))
    plain_line = next(line for line in lines if line.startswith(plain))
    assert fixed_line.endswith("/tmp [by extension] [fixed name]")
    assert plain_line.endswith("/tmp")


async def test_a_failed_start_leaves_no_session_and_frees_the_name(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        adapter.unavailable = "the agent did not start"
        failed = await create(paths, name="hage-assistant", fixedName=True)
        listed = (await call(paths, "session.list", {}))["sessions"]
        adapter.unavailable = None
        again = await create(paths, name="hage-assistant", fixedName=True)
    assert failed == {"refused": "the agent did not start"}
    assert listed == []
    assert again["name"] == "hage-assistant"


@pytest.mark.parametrize(
    "failure", [RuntimeError("the agent exited"), jsonrpc.RpcError(-32603, "the agent exited")]
)
async def test_every_start_failure_reaches_the_extension_as_a_value_error(
    paths, adapter, monkeypatch, failure
):
    async def fails(*args, **kwargs):
        raise failure

    maker(paths)
    async with running_daemon(paths, adapter):
        monkeypatch.setattr(adapter, "create_session", fails)
        failed = await create(paths)
        listed = (await call(paths, "session.list", {}))["sessions"]
    assert failed == {"refused": "the agent exited"}
    assert listed == []


async def test_a_fork_keeps_the_standing_text_but_not_the_fixed_name(paths, adapter):
    maker(paths)
    async with running_daemon(paths, adapter):
        sid = (
            await create(
                paths, name="hage-assistant", fixedName=True, standing="You are the helper."
            )
        )["sessionId"]
        await on_disk(paths, adapter, "agent-1", cwd="/tmp")
        fork = await call(paths, "session.new", {"parent": sid, "start": "fork"})
        await call(paths, "session.stop", {"sessionId": fork["sessionId"]})
        await call(paths, "session.resume", {"sessionId": fork["sessionId"]})
        forked = await row(paths, fork["sessionId"])
    assert adapter.standing == ["You are the helper."] * 3
    assert (forked["name"], forked["nameFixed"]) == ("hage-assistant-child-1", False)


async def test_a_create_states_effort_and_mode_and_its_first_prompt_names_the_sender(
    paths, adapter
):
    maker(paths, api=91)
    async with running_daemon(paths, adapter) as daemon:
        made = await create(
            paths,
            model="m-1",
            effort="high",
            mode="plan",
            prompt="run the checks",
            sender="schedule nightly",
        )
        await asyncio.sleep(0.05)
        listed = await row(paths, made["sessionId"])
        [start] = [
            e["update"]
            for e in daemon.journal.read(made["sessionId"]).entries
            if e["update"]["sessionUpdate"] == "turn_started"
        ]
    assert listed["config"] == {"model": "m-1", "effort": "high"}
    assert (made["mode"], listed["mode"]) == ("plan", "plan")
    assert made["prompted"] and made["requestId"] == start["requestId"]
    assert adapter.created[0].prompts == ["run the checks"]
    assert (start["from"], start["extension"], start["sender"], start["hop"]) == (
        "extension",
        "maker",
        "schedule nightly",
        0,
    )


async def test_a_create_without_a_prompt_starts_no_turn(paths, adapter):
    maker(paths, api=91)
    async with running_daemon(paths, adapter):
        made = await create(paths)
    assert (made["prompted"], made["requestId"]) == (False, None)
    assert adapter.created[0].prompts == []


async def test_a_mode_the_agent_does_not_have_or_a_bad_new_field_is_refused(paths, adapter):
    maker(paths, api=91)
    async with running_daemon(paths, adapter):
        no_mode = await create(paths, mode="yolo")
        no_effort = await create(paths, effort="")
        no_prompt = await create(paths, prompt=" ")
        no_label = await create(paths, startedBy=" ")
        listed = (await call(paths, "session.list", {}))["sessions"]
    assert no_mode["refused"] == (
        "create: fake has no mode 'yolo'; its modes are bypassPermissions, default, plan"
    )
    assert no_effort["refused"] == "create: effort is a non-empty string or None, not ''"
    assert no_prompt["refused"] == "create: prompt is a non-empty string or None, not ' '"
    assert no_label["refused"] == "create: startedBy is a non-empty string or None, not ' '"
    assert listed == []


async def test_a_create_forks_a_session_as_its_lineage_child(paths, adapter):
    maker(paths, api=91)
    async with running_daemon(paths, adapter):
        source = await on_disk(paths, adapter, "terminal-1", cwd="/tmp")
        made = await create(paths, cwd=None, forkOf=source["sessionId"], prompt="go on")
        listed = await row(paths, made["sessionId"])
        elsewhere = await create(paths, cwd="/", forkOf=source["sessionId"], name="other")
        no_cwd = await create(paths, cwd=None, name="other")
    assert (made["forked"], made["parentId"], made["cwd"]) == (True, source["sessionId"], "/tmp")
    assert (listed["parentId"], listed["forked"], listed["origin"]) == (
        source["sessionId"],
        True,
        "created",
    )
    [fork] = adapter.forks
    assert fork.agent_session_id == "terminal-1"
    assert "a fork starts in its parent's directory" in elsewhere["refused"]
    assert no_cwd["refused"] == "create: cwd is a non-empty string, not None"


async def test_started_by_is_kept_on_the_session_across_a_restart(paths, adapter):
    maker(paths, api=91)
    async with running_daemon(paths, adapter):
        made = await create(paths, startedBy="schedule nightly")
        plain = await create(paths, name="plain")
        form = await call(paths, "ext.maker.get", {"id": made["sessionId"]})
    async with running_daemon(paths, adapter):
        listed = await row(paths, made["sessionId"])
        unmarked = await row(paths, plain["sessionId"])
    assert listed["startedBy"] == {"extension": "maker", "label": "schedule nightly"}
    assert form["startedBy"] == {"extension": "maker", "label": "schedule nightly"}
    assert unmarked["startedBy"] is None
