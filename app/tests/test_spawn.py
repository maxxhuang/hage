"""Spawning a session from another one: lineage, fork and the default agent."""

from __future__ import annotations

import time
from collections import Counter
from contextvars import ContextVar

import pytest
from conftest import FakeAdapter, call
from waits import until

from hage.adapters.base import Discovered
from hage.agent_api import pi_family_records
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.paths import Paths


async def listed(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def test_a_child_starts_in_its_parents_directory_and_names_its_parent(
    daemon: Daemon, paths: Paths
):
    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    child = await call(
        paths, "session.new", {"parent": parent["sessionId"], "fork": False, "agent": "fake"}
    )
    assert child["cwd"] == "/work/repo"
    assert child["parentId"] == parent["sessionId"]
    row = await listed(paths, child["sessionId"])
    assert row["parentId"] == parent["sessionId"]
    assert row["forked"] is False
    assert (await listed(paths, parent["sessionId"]))["parentId"] is None


async def spawn(paths: Paths, parent: str, **params) -> dict:
    return await call(
        paths, "session.new", {"parent": parent, "fork": False, "agent": "fake", **params}
    )


async def test_a_child_follows_its_roots_task(daemon: Daemon, paths: Paths):
    await call(paths, "task.new", {"description": "Spawn work", "name": "spawn"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "task": "spawn"})
    child = await spawn(paths, root["sessionId"])
    grandchild = await spawn(paths, child["sessionId"])
    assert child["task"] == "spawn"
    assert (await listed(paths, grandchild["sessionId"]))["task"] == "spawn"


async def test_a_child_cannot_be_given_a_task_of_its_own(daemon: Daemon, paths: Paths):
    await call(paths, "task.new", {"description": "Other work", "name": "other"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    with pytest.raises(RemoteError, match="root"):
        await spawn(paths, root["sessionId"], task="other")
    child = await spawn(paths, root["sessionId"])
    with pytest.raises(RemoteError, match="root"):
        await call(paths, "session.assign", {"sessionId": child["sessionId"], "task": "other"})


async def test_placing_the_root_moves_the_whole_tree(daemon: Daemon, paths: Paths):
    await call(paths, "task.new", {"description": "Moved work", "name": "moved"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    child = await spawn(paths, root["sessionId"])
    grandchild = await spawn(paths, child["sessionId"])
    await call(paths, "session.assign", {"sessionId": root["sessionId"], "task": "moved"})
    for s in (child, grandchild):
        row = await listed(paths, s["sessionId"])
        assert (row["task"], row["taskAssignedBy"]) == ("moved", "human")
    await call(paths, "session.assign", {"sessionId": root["sessionId"], "task": None})
    assert (await listed(paths, grandchild["sessionId"]))["task"] is None


async def test_a_rule_that_files_the_root_files_its_children_with_it(daemon: Daemon, paths: Paths):
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    child = await spawn(paths, root["sessionId"], cwd="/elsewhere")
    await call(
        paths, "task.new", {"description": "Repo work", "name": "repo", "roots": ["/work/repo"]}
    )
    row = await listed(paths, child["sessionId"])
    assert (row["task"], row["taskAssignedBy"]) == ("repo", "rule")


async def test_a_rule_never_files_a_child_on_its_own(daemon: Daemon, paths: Paths):
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/elsewhere"})
    child = await spawn(paths, root["sessionId"], cwd="/work/repo")
    await call(
        paths, "task.new", {"description": "Repo work", "name": "repo", "roots": ["/work/repo"]}
    )
    assert (await listed(paths, child["sessionId"]))["task"] is None


async def test_restoring_a_parent_preserves_its_childs_later_manual_placement(
    daemon: Daemon, paths: Paths
):
    await call(paths, "task.new", {"description": "Kept work", "name": "kept"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "task": "kept"})
    middle = await spawn(paths, root["sessionId"])
    leaf = await spawn(paths, middle["sessionId"])
    await call(paths, "session.stop", {"sessionId": middle["sessionId"]})
    await call(paths, "session.forget", {"sessionId": middle["sessionId"]})
    row = await listed(paths, leaf["sessionId"])
    assert row["parentId"] == middle["sessionId"]
    assert row["missingParent"]["sessionId"] == middle["sessionId"]
    assert row["task"] == "kept"
    await call(paths, "task.new", {"description": "New work", "name": "new"})
    await call(paths, "session.assign", {"sessionId": leaf["sessionId"], "task": "new"})
    await call(paths, "session.unforget", {"sessionId": middle["sessionId"]})
    row = await listed(paths, leaf["sessionId"])
    assert row["task"] == "new"
    assert row["parentId"] is None


async def test_an_exited_parent_is_still_the_parent(daemon: Daemon, paths: Paths):
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    child = await spawn(paths, root["sessionId"])
    await call(paths, "session.stop", {"sessionId": root["sessionId"]})
    assert (await listed(paths, child["sessionId"]))["parentId"] == root["sessionId"]


async def test_the_default_agent_is_the_first_in_order_until_a_human_sets_it(
    paths: Paths, adapter: FakeAdapter
):
    from conftest import running_daemon

    async with running_daemon(paths, adapter, adapters={"first": First(), "fake": adapter}):
        assert (await call(paths, "settings.get"))["defaultAgent"] == "first"
        changed = await call(paths, "settings.set", {"defaultAgent": "fake"})
        assert changed["defaultAgent"] == "fake"
        created = await call(paths, "session.new", {"cwd": "/w"})
        assert created["agent"] == "fake"


class First(FakeAdapter):
    agent_type = "first"


async def test_a_default_agent_that_is_not_loaded_falls_back_to_the_first_in_order(
    paths: Paths, adapter: FakeAdapter
):
    """Its adapter extension is off, failed or was removed."""
    import json

    from conftest import running_daemon

    paths.settings.parent.mkdir(parents=True, exist_ok=True)
    paths.settings.write_text(json.dumps({"defaultAgent": "gone"}))
    async with running_daemon(paths, adapter, adapters={"first": First(), "fake": adapter}):
        assert (await call(paths, "settings.get"))["defaultAgent"] == "first"
        created = await call(paths, "session.new", {"cwd": "/w"})
        assert created["agent"] == "first"


async def test_the_default_agent_must_be_one_that_can_start_sessions(
    paths: Paths, adapter: FakeAdapter
):
    from conftest import running_daemon

    async with running_daemon(paths, adapter, adapters={"fake": adapter, "pi": ReadOnly()}):
        with pytest.raises(RemoteError, match="cannot start sessions"):
            await call(paths, "settings.set", {"defaultAgent": "pi"})
        with pytest.raises(RemoteError, match="no such agent"):
            await call(paths, "settings.set", {"defaultAgent": "codex"})


class ReadOnly(FakeAdapter):
    agent_type = "pi"
    # A handoff reads its sessions.
    records_reader = staticmethod(pi_family_records)

    def session_capabilities(self, origin):
        from hage.adapters.base import read_only

        return read_only(self.static_capabilities)


# -- fork --------------------------------------------------------------------


async def on_disk(
    paths: Paths, adapter: FakeAdapter, agent_session_id: str, cwd: str = "/work/repo"
) -> dict:
    """A transcript the sweep finds: a foreign session, or the file of one hage drives."""
    adapter.on_disk.append(
        Discovered(agent_session_id, f"/t/{agent_session_id}.jsonl", cwd, time.time())
    )
    await call(paths, "session.discover")
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r for r in rows if r["agentSessionId"] == agent_session_id)


async def test_a_spawn_forks_by_default_where_the_parents_agent_can(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    parent = await on_disk(paths, adapter, "terminal-1")
    child = await call(paths, "session.new", {"parent": parent["sessionId"]})
    assert (child["agent"], child["forked"], child["cwd"]) == ("fake", True, "/work/repo")
    assert child["agentSessionId"] == "fork-of-terminal-1"
    (source,) = adapter.forks
    assert (source.agent_session_id, source.cwd, source.busy) == ("terminal-1", "/work/repo", False)
    row = await listed(paths, child["sessionId"])
    assert (row["origin"], row["forked"]) == ("created", True)


async def test_a_fork_keeps_a_parents_mode_that_no_create_may_state(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    parent = await on_disk(paths, adapter, "terminal-1")
    daemon.store.set_mode(parent["sessionId"], "yolo")
    child = await call(paths, "session.new", {"parent": parent["sessionId"]})
    assert (child["forked"], child["mode"]) == (True, "yolo")


async def test_a_spawn_without_fork_starts_blank(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    parent = await on_disk(paths, adapter, "terminal-1")
    child = await call(
        paths, "session.new", {"parent": parent["sessionId"], "fork": False, "agent": "fake"}
    )
    assert child["forked"] is False
    assert adapter.forks == []


async def test_nothing_to_fork_before_the_parent_has_a_transcript(daemon: Daemon, paths: Paths):
    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    with pytest.raises(RemoteError, match="nothing to fork yet"):
        await call(paths, "session.new", {"parent": parent["sessionId"], "fork": True})


async def test_a_fork_locks_the_agent_and_the_directory(paths: Paths, adapter: FakeAdapter):
    from conftest import running_daemon

    other = FakeAdapter()
    async with running_daemon(paths, adapter, adapters={"fake": adapter, "other": other}):
        parent = await on_disk(paths, adapter, "terminal-1")
        with pytest.raises(RemoteError, match="locks the agent"):
            await call(
                paths,
                "session.new",
                {"parent": parent["sessionId"], "fork": True, "agent": "other"},
            )
        with pytest.raises(RemoteError, match="parent's directory"):
            await call(
                paths,
                "session.new",
                {"parent": parent["sessionId"], "fork": True, "cwd": "/elsewhere"},
            )
        blank = await call(paths, "session.new", {"parent": parent["sessionId"], "agent": "other"})
        assert (blank["agent"], blank["forked"]) == ("other", False)


async def test_a_parent_whose_agent_cannot_fork_gets_a_blank_child(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    await call(paths, "settings.set", {"defaultAgent": "fake"})
    parent = await on_disk(paths, adapter, "terminal-1")
    adapter.can_fork = False
    child = await call(paths, "session.new", {"parent": parent["sessionId"]})
    assert child["forked"] is False
    with pytest.raises(RemoteError, match="cannot fork"):
        await call(paths, "session.new", {"parent": parent["sessionId"], "fork": True})


async def test_a_parent_mid_turn_is_forked_as_busy(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    import asyncio

    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    await on_disk(paths, adapter, parent["agentSessionId"])
    turn = adapter.created[0].hold_turn()
    prompt = asyncio.ensure_future(
        call(paths, "session.prompt", {"sessionId": parent["sessionId"], "text": "go"})
    )
    await asyncio.sleep(0.05)
    adapter.refuses_busy = True
    with pytest.raises(RemoteError, match="busy"):
        await call(paths, "session.new", {"parent": parent["sessionId"]})
    adapter.refuses_busy = False
    await call(paths, "session.new", {"parent": parent["sessionId"]})
    assert adapter.forks[-1].busy is True
    turn.set_result("end_turn")
    await prompt


async def test_a_refused_fork_leaves_no_session_so_its_name_is_free(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    import asyncio

    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    await on_disk(paths, adapter, parent["agentSessionId"])
    turn = adapter.created[0].hold_turn()
    prompt = asyncio.ensure_future(
        call(paths, "session.prompt", {"sessionId": parent["sessionId"], "text": "go"})
    )
    await until(lambda: not adapter.created[0].held, what="the turn to reach the agent")
    adapter.refuses_busy = True
    with pytest.raises(RemoteError, match="busy"):
        await call(paths, "session.new", {"parent": parent["sessionId"], "name": "try-fork"})
    adapter.refuses_busy = False
    forked = await call(paths, "session.new", {"parent": parent["sessionId"], "name": "try-fork"})
    assert forked["name"] == "try-fork"
    turn.set_result("end_turn")
    await prompt


async def test_a_spawn_keeps_the_description_as_written(daemon: Daemon, paths: Paths):
    created = await call(
        paths, "session.new", {"agent": "fake", "cwd": "/w", "description": "  Try the  other fix "}
    )
    assert created["description"] == "  Try the  other fix "
    blank = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "description": "   "})
    assert blank["description"] is None


async def test_a_first_prompt_starts_the_first_turn_and_the_spawn_does_not_wait_for_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    import asyncio

    turn = adapter.first_turn = asyncio.get_running_loop().create_future()
    created = await asyncio.wait_for(
        call(paths, "session.new", {"agent": "fake", "cwd": "/w", "prompt": "fix the sort"}), 2
    )
    await asyncio.sleep(0.05)
    assert adapter.created[0].prompts == ["fix the sort"]
    assert not turn.done()
    assert created["prompted"] is True
    turn.set_result("end_turn")


async def test_without_a_first_prompt_the_session_starts_and_waits(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    for prompt in (None, "", "   "):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "prompt": prompt})
        assert created["prompted"] is False
    assert all(not s.prompts for s in adapter.created)


async def test_a_spawn_into_a_directory_that_is_not_there_is_refused_and_leaves_no_row(
    daemon: Daemon, paths: Paths, tmp_path
):
    import os

    daemon.is_directory = os.path.isdir
    with pytest.raises(RemoteError, match="no such directory"):
        await call(paths, "session.new", {"agent": "fake", "cwd": str(tmp_path / "missing")})
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert [r for r in rows if r["origin"] == "created"] == []


async def test_a_spawn_reads_a_leading_tilde_as_the_home_directory(
    daemon: Daemon, paths: Paths, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "work").mkdir()
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "~/work"})
    assert created["cwd"] == str(tmp_path / "work")


# -- the agents a spawn can choose --------------------------------------------


async def test_the_agents_say_which_can_start_and_which_can_fork(
    paths: Paths, adapter: FakeAdapter
):
    from conftest import running_daemon

    async with running_daemon(paths, adapter, adapters={"fake": adapter, "pi": ReadOnly()}):
        agents = {a["agent"]: a for a in (await call(paths, "agent.list"))["agents"]}
    assert agents["fake"].pop("form")["agent"] == "fake"
    assert agents["fake"] == {
        "agent": "fake",
        "create": True,
        "fork": True,
        "seed": False,
        "seedReason": "hage cannot read a fake session for a handoff",
        "reason": None,
        "pane": True,
        "paneReason": None,
        "takeOver": True,
        "moveToHerdr": True,
        "paneViewsSharedWriter": False,
        "models": True,
        "setConfig": True,
    }
    assert agents["pi"]["models"] is False
    assert agents["pi"]["setConfig"] is False
    assert (agents["pi"]["create"], agents["pi"]["pane"]) == (False, False)
    assert "read" in agents["pi"]["reason"]
    assert agents["pi"]["seed"] is True and agents["pi"]["seedReason"] is None


async def test_the_list_shows_what_each_session_read_alone_shows(daemon: Daemon, paths: Paths):
    """`session.list` and the extensions' full list build every row in one pass (#681); each
    row must still say what reading that session alone says, through a change, a forget and
    a restore."""

    async def rows_match_alone() -> set[str]:
        params = {"tempCwd": "show", "plan": True, "skills": True, "subagents": True}
        rows = (await call(paths, "session.list", params))["sessions"]
        for r in rows:
            alone = daemon.store.missing_references(r["sessionId"])
            assert (r["missingParent"], r["missingTask"]) == (alone["parent"], alone["task"])
            grants = daemon.store.asks_for_session(r["sessionId"])
            assert r["standingGrant"] == any(a.chosen_kind == "allow_always" for a in grants)
        forms = daemon.extension_sessions(None)
        assert forms == [daemon.extension_sessions(f["id"])[0] for f in forms]
        assert {f["id"] for f in forms} == {r["sessionId"] for r in rows}
        return {r["sessionId"] for r in rows}

    await call(paths, "task.new", {"description": "Kept work", "name": "kept"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "task": "kept"})
    middle = await spawn(paths, root["sessionId"])
    leaf = await spawn(paths, middle["sessionId"])

    def grant(session_id: str) -> None:
        ask = daemon.store.create_ask(
            ask_id=f"a-{session_id}",
            session_id=session_id,
            tool_call_id=None,
            tool_call={"title": "Bash"},
            options=[],
            created_at=1.0,
        )
        daemon.store.answer_ask(
            ask.ask_id, option_id="o", kind="allow_always", answered_by="web", answered_at=2.0
        )

    grant(root["sessionId"])
    everyone = {root["sessionId"], middle["sessionId"], leaf["sessionId"]}
    assert await rows_match_alone() == everyone
    assert (await listed(paths, leaf["sessionId"]))["standingGrant"] is False

    grant(leaf["sessionId"])
    assert await rows_match_alone() == everyone
    assert (await listed(paths, leaf["sessionId"]))["standingGrant"] is True

    await call(paths, "session.stop", {"sessionId": middle["sessionId"]})
    await call(paths, "session.forget", {"sessionId": middle["sessionId"]})
    assert await rows_match_alone() == everyone - {middle["sessionId"]}
    assert (await listed(paths, leaf["sessionId"]))["missingParent"] is not None

    await call(paths, "task.remove", {"task": "kept"})
    await call(paths, "session.unforget", {"sessionId": middle["sessionId"]})
    assert await rows_match_alone() == everyone
    assert (await listed(paths, middle["sessionId"]))["missingTask"]["name"] == "kept"


async def test_the_list_reads_each_rows_missing_references_at_most_once(
    daemon: Daemon, paths: Paths, monkeypatch: pytest.MonkeyPatch
):
    """`session.list` reads a row's missing references once per call, not once per use (#669)."""
    await call(paths, "task.new", {"description": "Kept work", "name": "kept"})
    root = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "task": "kept"})
    middle = await spawn(paths, root["sessionId"])
    await spawn(paths, middle["sessionId"])
    await call(paths, "session.stop", {"sessionId": middle["sessionId"]})
    await call(paths, "session.forget", {"sessionId": middle["sessionId"]})

    reads: Counter[str] = Counter()
    listing: ContextVar[bool] = ContextVar("listing", default=False)
    missing_references = daemon.store.missing_references
    session_list = daemon._rpc_session_list

    def counting(session_id: str) -> dict:
        # Extension handlers and timers read rows too, outside this call's context.
        if listing.get():
            reads[session_id] += 1
        return missing_references(session_id)

    async def counted_list(params: dict, send: object) -> dict:
        token = listing.set(True)
        try:
            return await session_list(params, send)
        finally:
            listing.reset(token)

    monkeypatch.setattr(daemon.store, "missing_references", counting)
    monkeypatch.setattr(daemon, "_rpc_session_list", counted_list)
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]

    assert len(rows) == 2
    assert max(reads.values(), default=0) <= 1
