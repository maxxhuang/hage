"""Tasks: the declared grouping that replaced `Workspace`.

The rule under test throughout: **nothing the app stores about a task is anything the
app invented.** It derives a handle from what a human wrote, and it files sessions by a
rule a human declared — and where neither gives an answer it says so instead of guessing.
"""

from __future__ import annotations

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import tasks
from hage.adapters.base import Discovered
from hage.cli import RemoteError
from hage.paths import Paths


def _found(session_id: str = "agent-x", cwd: str = "/tmp", when: float = 1e12) -> Discovered:
    return Discovered(
        agent_session_id=session_id,
        path=f"/tmp/{session_id}.jsonl",
        cwd=cwd,
        last_activity_at=when,
    )


# -- deriving the handle -----------------------------------------------------


def test_the_handle_is_a_deterministic_slug_of_what_was_written() -> None:
    assert tasks.slug("Stop the nightly export aborting") == ("stop-the-nightly-export-aborting")
    assert tasks.slug("Fix BILL-1042: Debian → Ubuntu") == "fix-bill-1042-debian-ubuntu"
    # Deterministic, because a key that can come out differently for the same input is
    # not a key.
    assert tasks.slug("Same words") == tasks.slug("Same words")


def test_a_long_description_is_cut_at_a_word() -> None:
    handle = tasks.slug("migrate every single one of the postgresql servers to ubuntu linux")
    assert len(handle) <= tasks.SLUG_MAX and not handle.endswith("-")
    assert handle.split("-")[-1] in "migrate every single one of the postgresql servers".split()


def test_a_description_with_nothing_to_slug_still_gets_an_addressable_handle() -> None:
    """The fallback names the *handle*. The description it belongs to is still the
    human's, stored exactly as written."""
    assert tasks.slug("...  !!  ") == ""
    assert tasks.unique(tasks.slug("!!!"), set(), fallback="t_abc") == "t_abc"


def test_collisions_get_a_number_not_a_rewrite() -> None:
    assert tasks.unique("alpha", {"alpha"}, "t_x") == "alpha-2"
    assert tasks.unique("alpha", {"alpha", "alpha-2"}, "t_x") == "alpha-3"


# -- filing by a declared rule -----------------------------------------------


def test_the_most_specific_root_wins() -> None:
    assert (
        tasks.file_under(
            "/private/tmp/repo/wt/x",
            {"repo": ["/private/tmp/repo"], "wt": ["/private/tmp/repo/wt"]},
        )
        == "wt"
    )


def test_a_genuine_tie_is_left_unfiled() -> None:
    """Picking one would be the app inventing a placement. `Unassigned` is true where a
    coin flip is not."""
    assert (
        tasks.file_under("/private/tmp/a/b", {"t1": ["/private/tmp/a"], "t2": ["/private/tmp/a"]})
        is None
    )


def test_a_sibling_directory_is_not_inside_the_root() -> None:
    assert tasks.file_under("/private/tmp/abc", {"t": ["/private/tmp/ab"]}) is None


# -- the daemon's half -------------------------------------------------------


async def test_a_task_is_declared_and_the_app_derives_only_the_handle(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(paths, "task.new", {"description": "Postgres upgrade for billing"})
        assert made["name"] == "postgres-upgrade-for-billing"
        assert made["description"] == "Postgres upgrade for billing"
        shown = await call(paths, "task.show", {"task": "postgres"})
        assert shown["taskId"] == made["taskId"]


async def test_a_task_needs_words_of_its_own(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError) as caught:
            await call(paths, "task.new", {"description": "   "})
        assert "in your own words" in str(caught.value)


async def test_names_are_unique_because_they_are_what_you_type(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        first = await call(paths, "task.new", {"description": "Shared name"})
        second = await call(paths, "task.new", {"description": "Shared name"})
        assert (first["name"], second["name"]) == ("shared-name", "shared-name-2")
        with pytest.raises(RemoteError):
            await call(paths, "task.rename", {"task": second["name"], "name": first["name"]})


async def test_editing_the_description_never_rekeys(paths: Paths) -> None:
    """Re-deriving the handle would reshuffle grouping under whoever is reading it."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(paths, "task.new", {"description": "First wording"})
        edited = await call(
            paths, "task.set", {"task": made["name"], "description": "Completely different now"}
        )
        assert edited["name"] == made["name"] == "first-wording"
        assert edited["description"] == "Completely different now"


async def test_renaming_keeps_the_id_and_is_recorded(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        made = await call(paths, "task.new", {"description": "Old handle"})
        renamed = await call(paths, "task.rename", {"task": "old-handle", "name": "new-handle"})
        assert renamed["taskId"] == made["taskId"]
        kinds = [
            e["kind"] for e in (await call(paths, "task.show", {"task": "new-handle"}))["events"]
        ]
        assert kinds == ["created", "renamed"]


async def test_a_discovered_session_files_itself_by_rule(paths: Paths, tmp_path) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    adapter.on_disk = [_found(cwd=str(root / "sub"))]
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Repo work", "roots": [str(root)]})
        await call(paths, "session.discover")
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["task"] == "repo-work"
        # Recorded as a rule, never as a person: "this is where it belongs" and "this is
        # where nothing contradicted" are different claims.
        assert row["taskAssignedBy"] == "rule"


async def test_a_task_declared_later_collects_what_is_already_known(paths: Paths, tmp_path) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    adapter.on_disk = [_found(cwd=str(root))]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"][0]["task"] is None
        made = await call(paths, "task.new", {"description": "Late rule", "roots": [str(root)]})
        assert len(made["filed"]) == 1
        assert (await call(paths, "session.list"))["sessions"][0]["task"] == "late-rule"


async def test_a_rule_never_overrules_a_placement(paths: Paths, tmp_path) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    adapter.on_disk = [_found(cwd=str(root))]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "task.new", {"description": "Mine"})
        await call(paths, "session.assign", {"sessionId": sid, "task": "mine"})
        await call(paths, "task.new", {"description": "Rule task", "roots": [str(root)]})
        row = (await call(paths, "session.list"))["sessions"][0]
        assert (row["task"], row["taskAssignedBy"]) == ("mine", "human")


async def test_a_session_taken_out_by_hand_is_kept_out_of_every_rule(
    paths: Paths, tmp_path
) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    adapter.on_disk = [_found(cwd=str(root))]
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Rule task", "roots": [str(root)]})
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.assign", {"sessionId": sid, "task": None})
        await call(paths, "task.set", {"task": "rule-task", "addRoots": [str(root / "x")]})
        made = await call(paths, "task.new", {"description": "Second", "roots": [str(root)]})
        assert made["filed"] == []
        row = (await call(paths, "session.list"))["sessions"][0]
        assert (row["task"], row["taskAssignedBy"]) == (None, "human")


async def test_released_to_the_rules_a_kept_out_session_is_filed_at_once(
    paths: Paths, tmp_path
) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    adapter.on_disk = [_found(cwd=str(root))]
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Rule task", "roots": [str(root)]})
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.assign", {"sessionId": sid, "task": None})
        released = await call(paths, "session.assign", {"sessionId": sid, "release": True})
        assert (released["task"], released["assignedBy"]) == ("rule-task", "rule")


async def test_released_with_no_rule_to_match_a_session_is_plainly_unassigned(
    paths: Paths,
) -> None:
    adapter = FakeAdapter()
    adapter.on_disk = [_found(cwd="/nowhere")]
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Mine"})
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        await call(paths, "session.assign", {"sessionId": sid, "task": "mine"})
        released = await call(paths, "session.assign", {"sessionId": sid, "release": True})
        assert (released["task"], released["assignedBy"]) == (None, None)


async def test_a_dry_run_says_what_a_root_would_file_and_writes_nothing(
    paths: Paths, tmp_path
) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    adapter.on_disk = [_found(cwd=str(root))]
    async with running_daemon(paths, adapter):
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        preview = await call(
            paths,
            "task.new",
            {"description": "Repo work", "roots": [str(root)], "dryRun": True},
        )
        assert (preview["name"], preview["filed"], preview["ties"]) == ("repo-work", [sid], [])
        assert (await call(paths, "task.list"))["tasks"] == []
        assert (await call(paths, "session.list"))["sessions"][0]["task"] is None


async def test_a_tie_stays_unresolved_whichever_task_is_edited_next(paths: Paths, tmp_path) -> None:
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "One", "roots": [str(root)]})
        await call(paths, "task.new", {"description": "Two", "roots": [str(root)]})
        adapter.on_disk = [_found(cwd=str(root))]
        await call(paths, "session.discover")
        sid = (await call(paths, "session.list"))["sessions"][0]["sessionId"]
        edit = {"task": "one", "addRoots": [str(tmp_path / "elsewhere")]}
        preview = await call(paths, "task.set", {**edit, "dryRun": True})
        assert preview["filed"] == []
        assert preview["ties"] == [{"sessionId": sid, "tasks": ["one", "two"]}]
        assert (await call(paths, "task.set", edit))["filed"] == []
        assert (await call(paths, "session.list"))["sessions"][0]["task"] is None


async def test_membership_is_an_edit_and_unassigned_is_a_view(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Somewhere"})
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        sid = created["sessionId"]
        assert (await call(paths, "session.assign", {"sessionId": sid, "task": "somewhere"}))[
            "task"
        ] == "somewhere"
        # Nullable, not a task called Unassigned.
        assert (await call(paths, "session.assign", {"sessionId": sid, "task": None}))[
            "task"
        ] is None
        row = next(
            r for r in (await call(paths, "session.list"))["sessions"] if r["sessionId"] == sid
        )
        # Taken out by a human, so kept out: unassigned, and still somebody's claim.
        assert row["taskId"] is None and row["taskAssignedBy"] == "human"


async def test_deleting_a_task_never_deletes_sessions(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Doomed"})
        created = await call(
            paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "doomed"}
        )
        removed = await call(paths, "task.remove", {"task": "doomed"})
        assert removed["unassigned"] == [created["sessionId"]]
        rows = (await call(paths, "session.list"))["sessions"]
        assert len(rows) == 1 and rows[0]["task"] is None
        # Nobody took it out, so it is not kept out: a rule may file it again.
        assert rows[0]["taskAssignedBy"] is None


async def test_an_archived_task_stops_collecting(paths: Paths, tmp_path) -> None:
    """Archiving says someone is done looking; filing fresh sessions into it would put
    it back on their screen."""
    adapter = FakeAdapter()
    root = tmp_path / "repo"
    root.mkdir()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Done with this", "roots": [str(root)]})
        await call(paths, "task.archive", {"task": "done-with-this"})
        adapter.on_disk = [_found(cwd=str(root))]
        await call(paths, "session.discover")
        assert (await call(paths, "session.list"))["sessions"][0]["task"] is None
        assert (await call(paths, "task.list", {}))["tasks"] == []
        assert len((await call(paths, "task.list", {"archived": True}))["tasks"]) == 1


async def test_archiving_a_session_hides_it_without_retiring_it(paths: Paths) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        sid = created["sessionId"]
        assert (await call(paths, "session.archive", {"sessionId": sid}))["archived"]
        row = next(
            r for r in (await call(paths, "session.list"))["sessions"] if r["sessionId"] == sid
        )
        # Still there, still queryable, still updating — hidden is a view concern.
        assert row["archived"] is True and row["live"] is True
        assert not (await call(paths, "session.archive", {"sessionId": sid, "undo": True}))[
            "archived"
        ]


async def test_a_session_description_is_the_humans_words_until_cleared(paths: Paths) -> None:
    """`null` until a human writes it, stored as written, and a clear means none again —
    never an empty string standing in for one."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]

        async def listed() -> dict:
            rows = (await call(paths, "session.list"))["sessions"]
            return next(r for r in rows if r["sessionId"] == sid)

        assert (await listed())["description"] is None
        written = "  Port the search benchmark to Ubuntu  "
        reply = await call(paths, "session.describe", {"sessionId": sid, "description": written})
        assert reply == {"sessionId": sid, "description": written}
        assert (await listed())["description"] == written

        for clear in ({"description": None}, {"description": "   "}, {}):
            await call(paths, "session.describe", {"sessionId": sid, "description": "x"})
            assert (await call(paths, "session.describe", {"sessionId": sid, **clear}))[
                "description"
            ] is None
            assert (await listed())["description"] is None


async def test_describing_an_unknown_session_is_an_error(paths: Paths) -> None:
    async with running_daemon(paths, FakeAdapter()):
        with pytest.raises(RemoteError):
            await call(paths, "session.describe", {"sessionId": "nope", "description": "x"})


# -- the app never picks a directory to run an agent in ----------------------


async def test_a_task_supplies_the_launch_directory(paths: Paths, tmp_path) -> None:
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "Has a home", "cwd": str(tmp_path)})
        created = await call(paths, "session.new", {"agent": "fake", "task": "has-a-home"})
        assert created["cwd"] == str(tmp_path.resolve())
        assert created["task"] == "has-a-home"


async def test_without_a_directory_the_daemon_refuses_rather_than_inventing_one(
    paths: Paths,
) -> None:
    """The daemon's own cwd is wherever it happened to be started and means nothing."""
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "No home"})
        with pytest.raises(RemoteError) as caught:
            await call(paths, "session.new", {"agent": "fake", "task": "no-home"})
        assert "declares no default launch cwd" in str(caught.value)
