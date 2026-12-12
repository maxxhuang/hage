"""Session names (#367): `session.name`, `hage name`, `hage new --name`, children, `hage ls`."""

from __future__ import annotations

import pytest
from conftest import call

from hage.cli import RemoteError, _main
from hage.daemon import Daemon
from hage.paths import Paths

WARNING = (
    "'old' stays an address of this session. Agents and people that know it can still"
    " reach it, and text that names it does not change."
)


async def new(paths: Paths, **params) -> dict:
    return await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **params})


async def test_a_session_is_named_and_then_found_by_its_name(daemon: Daemon, paths: Paths):
    made = await new(paths)
    named = await call(
        paths, "session.name", {"sessionId": made["sessionId"], "name": "Docs-Refresh"}
    )
    assert (named["name"], named["warning"]) == ("docs-refresh", None)
    stopped = await call(paths, "session.stop", {"sessionId": "docs-refresh"})
    assert stopped["sessionId"] == made["sessionId"]


async def test_a_new_name_for_a_named_session_warns_that_the_old_one_still_reaches_it(
    daemon: Daemon, paths: Paths
):
    sid = (await new(paths))["sessionId"]
    await call(paths, "session.name", {"sessionId": sid, "name": "old"})
    renamed = await call(paths, "session.name", {"sessionId": sid, "name": "new"})
    assert renamed["formerNames"] == ["old"]
    assert renamed["warning"].startswith(WARNING)
    assert "hage name new --release old" in renamed["warning"]
    cleared = await call(paths, "session.name", {"sessionId": sid, "clear": True})
    assert (cleared["name"], cleared["warning"]) == (None, None)


async def test_a_taken_name_is_refused_with_the_holders_id(daemon: Daemon, paths: Paths):
    a = (await new(paths))["sessionId"]
    b = (await new(paths))["sessionId"]
    await call(paths, "session.name", {"sessionId": a, "name": "docs"})
    with pytest.raises(RemoteError, match=f"taken by session {a}"):
        await call(paths, "session.name", {"sessionId": b, "name": "docs"})


async def test_a_dry_run_says_the_warning_and_the_refusal_and_names_nothing(
    daemon: Daemon, paths: Paths
):
    a = (await new(paths))["sessionId"]
    b = (await new(paths))["sessionId"]
    await call(paths, "session.name", {"sessionId": a, "name": "old"})
    asked = await call(paths, "session.name", {"sessionId": a, "name": "New", "dryRun": True})
    assert (asked["dryRun"], asked["name"], asked["formerNames"]) == (True, "new", [])
    assert asked["warning"].startswith(WARNING)
    first = await call(paths, "session.name", {"sessionId": b, "name": "b", "dryRun": True})
    assert (first["name"], first["warning"]) == ("b", None)
    with pytest.raises(RemoteError, match=f"taken by session {a}"):
        await call(paths, "session.name", {"sessionId": b, "name": "old", "dryRun": True})
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert {r["sessionId"]: r["name"] for r in rows} == {a: "old", b: None}


async def test_a_new_session_takes_its_name_at_create(daemon: Daemon, paths: Paths):
    made = await new(paths, name="API")
    assert made["name"] == "api"
    assert (await call(paths, "session.stop", {"sessionId": "api"}))["sessionId"] == (
        made["sessionId"]
    )


async def test_a_new_session_with_a_taken_name_is_refused_before_it_starts(
    daemon: Daemon, paths: Paths, adapter
):
    await new(paths, name="api")
    with pytest.raises(RemoteError, match="taken"):
        await new(paths, name="api")
    assert len(adapter.created) == 1


async def test_a_new_sessions_name_is_held_while_its_agent_starts(
    daemon: Daemon, paths: Paths, adapter
):
    other = (await new(paths))["sessionId"]
    create, taken = adapter.create_session, []

    async def slow_create(**kw):
        try:
            await call(paths, "session.name", {"sessionId": other, "name": "api"})
        except RemoteError as exc:
            taken.append(exc)
        return await create(**kw)

    adapter.create_session = slow_create
    made = await new(paths, name="api")
    assert made["name"] == "api"
    assert len(taken) == 1 and taken[0].data == {"holder": made["sessionId"]}


async def test_a_new_session_whose_name_is_taken_while_it_waits_starts_no_agent(
    daemon: Daemon, paths: Paths, adapter, monkeypatch
):
    other = (await new(paths))["sessionId"]
    spawn_start = daemon._spawn_start

    async def take_first(*args, **kw):
        await call(paths, "session.name", {"sessionId": other, "name": "api"})
        return await spawn_start(*args, **kw)

    monkeypatch.setattr(daemon, "_spawn_start", take_first)
    parent = (await new(paths))["sessionId"]
    before = len(adapter.created)
    with pytest.raises(RemoteError, match="taken"):
        await new(paths, parent=parent, fork=False, name="api")
    assert len(adapter.created) == before
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert {r["sessionId"] for r in rows} == {other, parent}


async def test_a_child_is_named_after_its_parent_with_the_lowest_free_number(
    daemon: Daemon, paths: Paths
):
    parent = await new(paths, name="api")
    first = await new(paths, parent=parent["sessionId"], fork=False)
    own = await new(paths, parent=parent["sessionId"], fork=False, name="tests")
    second = await new(paths, parent=parent["sessionId"], fork=False)
    assert (first["name"], own["name"], second["name"]) == ("api-child-1", "tests", "api-child-2")
    unnamed = await new(paths)
    child = await new(paths, parent=unnamed["sessionId"], fork=False)
    assert child["name"] == f"{unnamed['sessionId']}-child-1"


async def test_a_rename_of_the_parent_does_not_rename_its_children(daemon: Daemon, paths: Paths):
    parent = await new(paths, name="api")
    child = await new(paths, parent=parent["sessionId"], fork=False)
    await call(paths, "session.name", {"sessionId": parent["sessionId"], "name": "core"})
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert {r["sessionId"]: r["name"] for r in rows} == {
        parent["sessionId"]: "core",
        child["sessionId"]: "api-child-1",
    }


async def hage(paths: Paths, capsys, *argv: str) -> tuple[int, str, str]:
    capsys.readouterr()
    try:
        code = await _main(["--home", str(paths.home), *argv])
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out, out.err


async def test_hage_name_names_renames_releases_and_clears(daemon: Daemon, paths: Paths, capsys):
    sid = (await new(paths))["sessionId"]
    assert await hage(paths, capsys, "name", sid, "old") == (0, f"{sid} old\n", "")
    code, out, err = await hage(paths, capsys, "name", "old", "new")
    assert (code, out) == (0, f"{sid} new\n")
    assert WARNING in err and "--release old" in err
    assert await hage(paths, capsys, "name", "new", "--release", "old") == (
        0,
        f"{sid} new (old released)\n",
        "",
    )
    assert await hage(paths, capsys, "name", "new", "--clear") == (0, f"{sid} has no name\n", "")


async def test_hage_ls_has_a_name_column(daemon: Daemon, paths: Paths, capsys):
    named = (await new(paths, name="docs-refresh"))["sessionId"]
    unnamed = (await new(paths))["sessionId"]
    code, out, _ = await hage(paths, capsys, "ls")
    lines = out.splitlines()
    head = next(line for line in lines if line.startswith("SESSION"))
    assert head.split()[:2] == ["SESSION", "NAME"]
    row = {line.split()[0]: line.split()[1] for line in lines if line.startswith("s_")}
    assert (row[named], row[unnamed]) == ("docs-refresh", "-")


async def test_hage_new_takes_a_name(daemon: Daemon, paths: Paths, capsys):
    code, out, err = await hage(
        paths, capsys, "new", "--agent", "fake", "--cwd", "/tmp", "--name", "Scratch"
    )
    assert code == 0 and "name=scratch" in err
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert [r["name"] for r in rows] == ["scratch"]


async def test_hage_name_refuses_a_taken_name(daemon: Daemon, paths: Paths, capsys):
    a = (await new(paths))["sessionId"]
    b = (await new(paths))["sessionId"]
    await hage(paths, capsys, "name", a, "docs")
    with pytest.raises(RemoteError, match=f"taken by session {a}"):
        await hage(paths, capsys, "name", b, "docs")
