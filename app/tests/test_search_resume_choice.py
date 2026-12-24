"""The built-in `search` extension's Resume from the Palette: `check` says what a Resume needs,
and `resume` refuses with the reason, or starts the session with the model and effort the
person chose (extension API level 95)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_message_feed import FeedAdapter, answer
from test_search_on_disk import Disk, SharedStore, method, scanned

from hage import extension_host
from hage.adapters.base import Discovered
from hage.client import RemoteError
from hage.extension_host import BUILTINS
from hage.web import PAGE_CORE

ID = "search"
CATALOG = {
    "source": "test",
    "models": [
        {"id": "opus", "default": False, "efforts": ["low", "high"], "defaultEffort": "high"},
        {"id": "sonnet", "default": True, "efforts": ["low", "medium"], "defaultEffort": "medium"},
    ],
}


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    import shutil

    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


def at_rest(path) -> None:
    old = time.time() - 3600
    os.utime(path, (old, old))


async def config_of(paths, session_id: str) -> dict:
    listed = await call(paths, "session.list", {"tempCwd": "show"})
    return next(r for r in listed["sessions"] if r["sessionId"] == session_id)["config"]


def test_the_resume_sheet_may_read_the_agents_model_catalog():
    assert "agent.models" in PAGE_CORE


async def test_check_passes_a_transcript_at_rest_in_an_existing_folder(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        out = await method(paths, "check", {"key": "fake/d-1"})
    assert out["ok"] is True
    assert [(c["name"], c["ok"], c["reason"]) for c in out["checks"]] == [
        ("folder", True, None),
        ("transcript", True, None),
        ("writer", True, None),
    ]


async def test_check_names_the_gone_folder_and_the_writer_with_a_next_step(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", cwd=str(tmp_path / "gone"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        out = await method(paths, "check", {"key": "fake/d-1"})
        with pytest.raises(RemoteError, match="the working folder .* is gone"):
            await method(paths, "resume", {"key": "fake/d-1"})
    assert out["ok"] is False
    folder, transcript, writer = out["checks"]
    assert (folder["name"], folder["ok"], folder["next"]) == (
        "folder",
        False,
        "Check again once it is back",
    )
    assert transcript["ok"] is True
    assert (writer["ok"], writer["reason"]) == (False, "a process writes the conversation now")


def writer(out: dict) -> bool:
    return next(c["ok"] for c in out["checks"] if c["name"] == "writer")


def shared_at_rest(adapter: FeedAdapter, root: Path) -> tuple[SharedStore, Path]:
    shared = SharedStore(adapter, root)
    first = shared.add("d-1")
    old = time.time() - 3600
    shared.disk.rows = [Discovered(r.agent_session_id, None, r.cwd, old) for r in shared.disk.rows]
    at_rest(shared.store)
    return shared, first


async def test_a_session_of_a_shared_store_written_after_the_scan_shows_a_writer(paths, tmp_path):
    adapter = FeedAdapter()
    shared, first = shared_at_rest(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        await scanned(paths)
        shared.write("d-1", first, answer("now"), at=time.time())
        out = await method(paths, "check", {"key": "fake/d-1"})
    assert writer(out) is False, out


async def test_a_picked_session_of_a_shared_store_written_after_the_pick_shows_a_writer(
    paths, tmp_path
):
    adapter = FeedAdapter()
    shared, first = shared_at_rest(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        shared.write("d-1", first, answer("now"), at=time.time())
        await scanned(paths)
        out = await method(paths, "check", {"key": "fake/d-1"})
    assert writer(out) is False, out


async def test_a_held_session_of_a_shared_store_shows_a_writer_after_a_store_write(paths, tmp_path):
    adapter = FeedAdapter()
    shared = SharedStore(adapter, tmp_path)
    at_rest(shared.store)
    async with running_daemon(paths, adapter) as d:
        d.store.adopt(
            session_id="s_d-1",
            agent_type="fake",
            agent_session_id="d-1",
            cwd=str(tmp_path),
            transcript_path=None,
            last_activity_at=time.time() - 3600,
            discovered_at=time.time(),
        )
        await call(paths, "session.list", {"tempCwd": "show"})
        before = await method(paths, "check", {"key": "fake/d-1"})
        shared.store.write_bytes(b"store, written now")
        after = await method(paths, "check", {"key": "fake/d-1"})
    assert (writer(before), writer(after)) == (True, False)


async def test_a_session_of_a_shared_store_is_written_by_its_own_activity_not_the_stores(
    paths, tmp_path
):
    adapter = FeedAdapter()
    shared = SharedStore(adapter, tmp_path)
    shared.add("d-1")
    second = shared.add("d-2")
    old = time.time() - 3600
    shared.disk.rows = [Discovered(r.agent_session_id, None, r.cwd, old) for r in shared.disk.rows]
    shared.write("d-2", second, answer("the carry column was dropped"), at=time.time())
    async with running_daemon(paths, adapter):
        await scanned(paths)
        quiet = await method(paths, "check", {"key": "fake/d-1"})
        written = await method(paths, "check", {"key": "fake/d-2"})
    assert (writer(quiet), writer(written)) == (True, False)


async def test_a_held_session_of_a_shared_store_is_written_by_its_own_activity(paths, tmp_path):
    adapter = FeedAdapter()
    shared = SharedStore(adapter, tmp_path)
    shared.store.write_bytes(b"store, written by another session")
    async with running_daemon(paths, adapter) as d:
        for sid, at in (("d-1", time.time() - 3600), ("d-2", time.time())):
            d.store.adopt(
                session_id=f"s_{sid}",
                agent_type="fake",
                agent_session_id=sid,
                cwd=str(tmp_path),
                transcript_path=None,
                last_activity_at=at,
                discovered_at=time.time(),
            )
        await call(paths, "session.list", {"tempCwd": "show"})
        quiet = await method(paths, "check", {"key": "fake/d-1"})
        written = await method(paths, "check", {"key": "fake/d-2"})
    assert (writer(quiet), writer(written)) == (True, False)


async def test_resume_starts_the_session_with_the_model_and_effort_chosen(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter) as daemon:
        daemon.store.save_model_catalog("fake", CATALOG, 1.0)
        await scanned(paths)
        out = await method(paths, "resume", {"key": "fake/d-1", "model": "opus", "effort": "high"})
        config = await config_of(paths, out["sessionId"])
    assert out["resumed"] is True
    assert config == {"model": "opus", "effort": "high"}


class HeldAdapter(FeedAdapter):
    """An agent that takes a model or effort at its next prompt, not at resume (codex, agy)."""

    config_at_next_prompt = True


async def test_a_held_agent_keeps_the_model_and_effort_chosen_in_the_palette(paths, tmp_path):
    adapter = HeldAdapter()
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter) as daemon:
        daemon.store.save_model_catalog("fake", CATALOG, 1.0)
        await scanned(paths)
        out = await method(paths, "resume", {"key": "fake/d-1", "model": "opus", "effort": "high"})
        listed = await call(paths, "session.list", {"tempCwd": "show"})
    (row,) = [r for r in listed["sessions"] if r["sessionId"] == out["sessionId"]]
    assert out["resumed"] is True
    assert row["config"] == {"model": "opus", "effort": "high"}
    assert row["heldConfig"] == {"model": "opus", "effort": "high"}


async def test_a_held_agent_keeps_an_effort_with_a_model_the_catalog_does_not_list(paths, tmp_path):
    adapter = HeldAdapter()
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter) as daemon:
        daemon.store.save_model_catalog("fake", CATALOG, 1.0)
        await scanned(paths)
        out = await method(
            paths, "resume", {"key": "fake/d-1", "model": "gpt-fake", "effort": "high"}
        )
        listed = await call(paths, "session.list", {"tempCwd": "show"})
    (row,) = [r for r in listed["sessions"] if r["sessionId"] == out["sessionId"]]
    assert out["resumed"] is True
    assert out["warning"] == "fake has no model 'gpt-fake' in its catalog; sent as typed"
    assert row["config"] == {"model": "gpt-fake", "effort": "high"}
    assert row["heldConfig"] == {"model": "gpt-fake", "effort": "high"}


class HeldExitedAdapter(FakeAdapter):
    config_at_next_prompt = True


async def test_resume_of_an_exited_session_hage_holds_keeps_the_model_and_effort(paths):
    adapter = HeldExitedAdapter()
    async with running_daemon(paths, adapter) as daemon:
        daemon.store.save_model_catalog("fake", CATALOG, 1.0)
        created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        sid = created["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        key = f"fake/{daemon.store.get(sid).agent_session_id}"
        out = await method(paths, "resume", {"key": key, "model": "gpt-fake", "effort": "high"})
        listed = await call(paths, "session.list", {"tempCwd": "show"})
    (row,) = [r for r in listed["sessions"] if r["sessionId"] == sid]
    assert (out["resumed"], out["sessionId"]) == (True, sid)
    assert out["warning"] == "fake has no model 'gpt-fake' in its catalog; sent as typed"
    assert row["config"] == {"model": "gpt-fake", "effort": "high"}
    assert row["heldConfig"] == {"model": "gpt-fake", "effort": "high"}
