"""A child that is not a fork starts with its parent's context as a text handoff (#176)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import handoff
from hage.adapters.base import OperationUnavailable
from hage.cli import RemoteError
from hage.daemon import Daemon, _read_settings, _write_settings
from hage.extensions.claude.transcripts import claude_records
from hage.paths import Paths

PREAMBLE = "You continue work that a fake agent session started."


@pytest.fixture(autouse=True)
def reads_the_fake(adapter: FakeAdapter) -> None:
    """The fake's sessions are read as claude's."""
    adapter.records_reader = claude_records


@pytest.fixture
def talk(tmp_path: Path) -> str:
    """A parent conversation on disk, in claude's format, read as the fake's."""
    path = tmp_path / "parent.jsonl"
    records = [
        {
            "type": "user",
            "uuid": "u1",
            "parentUuid": None,
            "promptSource": "sdk",
            "message": {"role": "user", "content": "Find the login bug"},
        },
        {
            "type": "assistant",
            "uuid": "a1",
            "parentUuid": "u1",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "It is in login.py"}],
            },
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


async def talking_parent(daemon: Daemon, paths: Paths, talk: str) -> str:
    parent = (await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"}))["sessionId"]
    daemon.store.set_transcript(parent, talk)
    return parent


async def spawn(paths: Paths, parent: str, params: dict) -> dict:
    return await call(paths, "session.new", {"parent": parent, "agent": "fake", **params})


async def listed(paths: Paths, session_id: str) -> dict:
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r for r in rows if r["sessionId"] == session_id)


async def prompts_of(adapter: FakeAdapter, index: int, count: int) -> list[str]:
    for _ in range(100):
        if len(adapter.created[index].prompts) >= count:
            break
        await asyncio.sleep(0.01)
    return adapter.created[index].prompts


async def test_a_child_that_is_not_a_fork_is_seeded_and_its_first_prompt_carries_it(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    child = await spawn(paths, parent, {"start": "seed", "cwd": "/w"})
    assert (child["start"], child["seeded"], child["forked"]) == ("seed", True, False)
    folder = paths.handoffs / child["sessionId"]
    file = folder / "handoff.md"
    assert "[User]: Find the login bug" in file.read_text()
    assert "[Assistant]: It is in login.py" in file.read_text()
    assert adapter.read_dirs[-1] == [str(folder)]
    assert (await listed(paths, child["sessionId"]))["seeded"] is True

    await call(paths, "session.prompt", {"sessionId": child["sessionId"], "text": "go on"})
    await call(paths, "session.prompt", {"sessionId": child["sessionId"], "text": "again"})
    first, second = adapter.created[-1].prompts
    assert first.startswith(PREAMBLE) and str(file) in first and first.endswith("\n\ngo on")
    assert second == "again"


async def test_a_seeded_first_turn_an_extension_starts_journals_the_seed_and_keeps_its_prompt(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    child = (await spawn(paths, parent, {"start": "seed", "cwd": "/w"}))["sessionId"]
    await daemon.extension_prompt(
        child,
        "A note from s_a.",
        extension="agent-messages",
        sender="s_a",
        hop=1,
        if_idle=True,
        wake=False,
        channel=False,
        queue=False,
    )
    await call(paths, "session.prompt", {"sessionId": child, "text": "again"})

    first, second = adapter.created[-1].prompts
    started, _ = [
        e["update"]
        for e in daemon.journal.read(child).entries
        if e["update"].get("sessionUpdate") == "turn_started"
    ]
    assert started["prompt"] == "A note from s_a."
    assert started["seed"].startswith(PREAMBLE)
    assert started["handoffLine"].startswith(PREAMBLE)
    assert first == started["seed"] + "A note from s_a."
    assert second == "again"
    replay: list[dict] = []
    await call(
        paths,
        "session.watch",
        {"sessionId": child, "follow": False},
        on_notification=lambda m, p: replay.append(p),
    )
    marked = next(u["update"] for u in replay if u["update"]["sessionUpdate"] == "turn_started")
    assert marked["handoffLine"].startswith(PREAMBLE) and marked["prompt"] == "A note from s_a."
    assert "seed" not in marked


async def test_a_large_seed_does_not_push_the_turn_start_out_of_a_byte_bounded_replay(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    await call(paths, "settings.set", {"extensions": {"handoff": {"via": "prompt"}}})
    big = tmp_path / "big.jsonl"
    record = {
        "type": "user",
        "uuid": "u1",
        "parentUuid": None,
        "promptSource": "sdk",
        "message": {"role": "user", "content": "x" * 600_000},
    }
    big.write_text(json.dumps(record) + "\n")
    parent = await talking_parent(daemon, paths, str(big))
    child = (await spawn(paths, parent, {"start": "seed", "cwd": "/w"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": child, "text": "go on"})
    replay: list[dict] = []
    await call(
        paths,
        "session.watch",
        {"sessionId": child, "follow": False, "maxBytes": 65536},
        on_notification=lambda m, p: replay.append(p),
    )
    [start] = [u["update"] for u in replay if u["update"]["sessionUpdate"] == "turn_started"]
    assert "omitted" not in start
    assert start["handoffLine"].startswith(PREAMBLE) and start["prompt"] == "go on"


async def test_a_seed_is_the_default_where_the_parent_cannot_be_forked(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    adapter.can_fork = False
    child = await spawn(paths, parent, {"prompt": "go on"})
    assert child["start"] == "seed"
    [first] = await prompts_of(adapter, -1, 1)
    assert first.startswith(PREAMBLE) and first.endswith("go on")


async def test_a_fork_stays_the_default_where_the_parent_can_be_forked(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    child = await spawn(paths, parent, {})
    assert (child["start"], child["forked"], child["seeded"]) == ("fork", True, False)
    assert not (paths.handoffs / child["sessionId"]).exists()


async def test_not_a_fork_in_the_older_words_is_a_seed(daemon: Daemon, paths: Paths, talk: str):
    parent = await talking_parent(daemon, paths, talk)
    child = await spawn(paths, parent, {"fork": False})
    assert child["start"] == "seed"


async def test_a_blank_child_gets_no_handoff(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    child = await spawn(paths, parent, {"start": "blank", "prompt": "hello"})
    assert (child["start"], child["seeded"]) == ("blank", False)
    assert await prompts_of(adapter, -1, 1) == ["hello"]
    assert adapter.read_dirs[-1] == []
    assert not (paths.handoffs / child["sessionId"]).exists()


async def test_a_seed_needs_a_conversation_to_hand_off(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter
):
    parent = (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]
    with pytest.raises(RemoteError, match="nothing to hand off yet"):
        await spawn(paths, parent, {"start": "seed"})
    adapter.can_fork = False
    assert (await spawn(paths, parent, {}))["start"] == "blank"


async def test_start_takes_only_fork_seed_or_blank(daemon: Daemon, paths: Paths):
    parent = (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]
    with pytest.raises(RemoteError, match="start is"):
        await spawn(paths, parent, {"start": "copy"})


async def test_in_prompt_mode_the_handoff_is_in_the_prompt_and_no_file_is_written(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    await call(paths, "settings.set", {"extensions": {"handoff": {"via": "prompt"}}})
    parent = await talking_parent(daemon, paths, talk)
    child = await spawn(paths, parent, {"start": "seed", "prompt": "go on"})
    [first] = await prompts_of(adapter, -1, 1)
    assert "<handoff>" in first and "[User]: Find the login bug" in first
    assert adapter.read_dirs[-1] == []
    assert not (paths.handoffs / child["sessionId"]).exists()


async def test_the_handoff_waits_over_a_restart_and_a_resume_may_read_its_file(
    paths: Paths, adapter: FakeAdapter, talk: str
):
    async with running_daemon(paths, adapter) as daemon:
        parent = await talking_parent(daemon, paths, talk)
        child = (await spawn(paths, parent, {"start": "seed", "cwd": "/w"}))["sessionId"]
    async with running_daemon(paths, adapter):
        await call(paths, "session.prompt", {"sessionId": child, "text": "go on"})
    assert adapter.read_dirs[-1] == [str(paths.handoffs / child)]
    [first] = adapter.resumed[-1].prompts
    assert first.startswith(PREAMBLE) and first.endswith("go on")


async def test_forgetting_a_seeded_child_removes_its_handoff(
    daemon: Daemon, paths: Paths, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    child = (await spawn(paths, parent, {"start": "seed", "cwd": "/w"}))["sessionId"]
    await call(paths, "session.stop", {"sessionId": child})
    await call(paths, "session.forget", {"sessionId": child})
    assert not (paths.handoffs / child).exists()


async def test_a_pane_child_is_seeded_through_its_first_prompt(
    daemon: Daemon, paths: Paths, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    made = await spawn(
        paths, parent, {"start": "seed", "cwd": "/w", "runsIn": "pane", "prompt": "go on"}
    )
    argv = made["pane"]["argv"]
    folder = str(paths.handoffs / made["sessionId"])
    assert argv[argv.index("--add-dir") + 1] == folder
    assert argv[-1].startswith(PREAMBLE) and argv[-1].endswith("go on")
    assert (made["start"], made["seeded"]) == ("seed", True)
    assert (await listed(paths, made["sessionId"]))["seeded"] is True


async def test_a_pane_childs_handoff_in_a_file_is_one_line_for_the_command_line(
    daemon: Daemon, paths: Paths, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    made = await spawn(
        paths, parent, {"start": "seed", "cwd": "/w", "runsIn": "pane", "prompt": "go on"}
    )
    assert "\n" not in made["pane"]["argv"][-1] and "prompt" not in made["pane"]


async def test_a_pane_childs_handoff_in_the_prompt_is_sent_after_the_start(
    daemon: Daemon, paths: Paths, talk: str
):
    await call(paths, "settings.set", {"extensions": {"handoff": {"via": "prompt"}}})
    parent = await talking_parent(daemon, paths, talk)
    made = await spawn(
        paths, parent, {"start": "seed", "cwd": "/w", "runsIn": "pane", "prompt": "go on"}
    )
    assert "<handoff>" in made["pane"]["prompt"] and made["pane"]["prompt"].endswith("go on")
    assert not any("<handoff>" in arg for arg in made["pane"]["argv"])


async def test_a_pane_child_with_no_first_prompt_gets_the_handoff_as_its_first_prompt(
    daemon: Daemon, paths: Paths, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    made = await spawn(paths, parent, {"start": "seed", "cwd": "/w", "runsIn": "pane"})
    assert (made["start"], made["seeded"]) == ("seed", True)
    assert made["pane"]["argv"][-1].startswith(PREAMBLE)
    assert made["pane"]["argv"][-1].endswith("and wait for my request.")


HANDOFF_DEFAULTS = {"via": "file", "fileBudget": 0, "promptBudget": 20000, "toolResultChars": 2000}


async def test_the_handoff_settings_are_the_extensions(daemon: Daemon, paths: Paths):
    got = await call(paths, "settings.get")
    assert "handoff" not in got and got["extensions"]["handoff"] == HANDOFF_DEFAULTS
    changed = await call(paths, "settings.set", {"extensions": {"handoff": {"promptBudget": 5000}}})
    assert changed["extensions"]["handoff"] == {**HANDOFF_DEFAULTS, "promptBudget": 5000}
    with pytest.raises(RemoteError, match="fileBudget is a number"):
        await call(paths, "settings.set", {"extensions": {"handoff": {"fileBudget": -1}}})
    with pytest.raises(RemoteError, match="nothing to set"):
        await call(paths, "settings.set", {"handoff": {"via": "prompt"}})


async def test_the_old_core_handoff_settings_move_to_the_extension_once(
    paths: Paths, adapter: FakeAdapter, talk: str
):
    _write_settings(
        paths.settings,
        {
            "handoff": {"via": "prompt", "promptBudget": 300},
            "extensions": {"handoff": {"promptBudget": 400}},
        },
    )
    async with running_daemon(paths, adapter) as daemon:
        assert (await call(paths, "settings.get"))["extensions"]["handoff"] == {
            **HANDOFF_DEFAULTS,
            "via": "prompt",
            "promptBudget": 400,
        }
        parent = await talking_parent(daemon, paths, talk)
        await spawn(paths, parent, {"start": "seed", "prompt": "go on"})
        [first] = await prompts_of(adapter, -1, 1)
        assert "<handoff>" in first
    assert "handoff" not in _read_settings(paths.settings)


async def switched_off(paths: Paths) -> None:
    await call(paths, "extensions.setOn", {"id": "handoff", "on": False})


async def test_with_the_handoff_extension_off_a_seed_is_refused_and_says_why(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    adapter.can_fork = False
    await switched_off(paths)
    [fake] = (await call(paths, "agent.list"))["agents"]
    assert (fake["seed"], fake["seedReason"]) == (False, handoff.OFF)
    with pytest.raises(RemoteError, match="the handoff extension is off"):
        await spawn(paths, parent, {"start": "seed"})
    assert (await spawn(paths, parent, {}))["start"] == "blank"
    await call(paths, "extensions.setOn", {"id": "handoff", "on": True})
    assert (await spawn(paths, parent, {}))["start"] == "seed"


async def test_an_agent_the_handoff_cannot_read_is_named(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    adapter.records_reader = None
    [fake] = (await call(paths, "agent.list"))["agents"]
    assert fake["seed"] is False and "cannot read a fake session" in fake["seedReason"]
    parent = await talking_parent(daemon, paths, talk)
    with pytest.raises(RemoteError, match="cannot read a fake session"):
        await spawn(paths, parent, {"start": "seed"})


async def test_a_parent_whose_file_is_gone_is_refused_with_why(
    daemon: Daemon, paths: Paths, tmp_path: Path, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    Path(talk).unlink()
    with pytest.raises(RemoteError, match="its conversation could not be read"):
        await spawn(paths, parent, {"start": "seed"})
    [ext] = [
        r
        for r in (await call(paths, "extensions.list"))["extensions"]
        if r["id"] == "handoff" and r["status"] == "loaded"
    ]
    assert not ext["handlerFailures"]


async def test_a_fork_into_a_pane_the_agent_cannot_resume_in_is_refused_before_the_fork_is_made(
    daemon: Daemon, paths: Paths, adapter: FakeAdapter, talk: str
):
    parent = await talking_parent(daemon, paths, talk)
    plain = adapter.pane_start

    def no_resume(**kw):
        if kw.get("resume"):
            raise OperationUnavailable("no resume in a pane")
        return plain(**kw)

    adapter.pane_start = no_resume
    with pytest.raises(RemoteError, match="no resume in a pane"):
        await spawn(paths, parent, {"runsIn": "pane", "start": "fork"})
    assert adapter.forks == []
