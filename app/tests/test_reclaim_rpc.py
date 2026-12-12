"""Recovery through the same RPC methods used by the CLI and Closed window."""

from __future__ import annotations

import asyncio
import os

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.adapters.base import Discovered
from hage.client import RemoteError


async def inventory(paths, **params):
    page = await call(paths, "session.inventory", {"scan": True, **params})
    async with asyncio.timeout(5):
        while page["scanning"]:
            await asyncio.sleep(0.01)
            page = await call(
                paths, "session.inventory", {"inventoryId": page["inventoryId"], **params}
            )
    return page


@pytest.mark.parametrize("calculation_time", [120.0, None])
async def test_restore_keeps_cached_label_before_forget_clears_extension_state(
    paths, calculation_time
):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter) as daemon:
        sid = (
            await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "billing"})
        )["sessionId"]
        await call(paths, "session.describe", {"sessionId": sid, "description": "Billing retry"})
        daemon.extensions.state_store().put(
            "inferred",
            f"{sid}:subject",
            {"text": "Billing retries", "calculated_at": calculation_time, "ran_at": 200.0},
        )
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        stone = (await call(paths, "session.forgotten"))["tombstones"][0]
        assert (stone["name"], stone["description"], stone["subject"], stone.get("subjectAt")) == (
            "billing",
            "Billing retry",
            "Billing retries",
            calculation_time,
        )
        assert ("subjectAt" in stone["missingMetadata"]) == (calculation_time is None)
        adapter.no_conversation.add("agent-1")
        restored = await call(paths, "session.unforget", {"sessionId": "billing"})
        assert restored["sessionId"] == sid
        assert restored["resumable"] is False
        assert "conversation" in restored["notResumableReason"]
        again = await call(paths, "session.unforget", {"sessionId": sid})
        assert again["sessionId"] == sid
        assert adapter.resumed == []
        row = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
        assert row["retained"]["subject"] == "Billing retries"


async def test_forgotten_name_explains_state_and_explicit_release_frees_it(paths):
    async with running_daemon(paths, FakeAdapter()):
        sid = (
            await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "billing"})
        )["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        with pytest.raises(RemoteError, match="forgotten"):
            await call(paths, "session.resume", {"sessionId": "billing"})
        await call(paths, "session.name", {"sessionId": "billing", "release": "billing"})
        new = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "billing"})
        assert new["sessionId"] != sid
        restored = await call(paths, "session.unforget", {"sessionId": sid})
        assert restored["name"] is None


async def test_inventory_pages_all_dates_without_adopting_and_adds_only_selected_binding(paths):
    adapter = FakeAdapter()
    found = [
        Discovered(f"old-{i}", f"/transcripts/{i}.jsonl", "/tmp", float(i)) for i in range(2003)
    ]
    adapter.inventory_sessions = lambda: iter(found)
    adapter.inventory_label = lambda row: {"agentTitle": None, "firstPrompt": "Check billing"}
    async with running_daemon(paths, adapter):
        page = await inventory(paths, limit=2)
        assert page["total"] == 2003
        assert [r["agentSessionId"] for r in page["items"]] == ["old-2002", "old-2001"]
        assert page["nextOffset"] == 2
        assert (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"] == []
        last = await call(
            paths,
            "session.inventory",
            {"inventoryId": page["inventoryId"], "offset": 2002, "limit": 2},
        )
        assert [r["agentSessionId"] for r in last["items"]] == ["old-0"]
        assert last["nextOffset"] is None
        params = {"inventoryId": page["inventoryId"], "agent": "fake", "agentSessionId": "old-0"}
        selected = await call(paths, "session.inventoryAdopt", params)
        retried = await call(paths, "session.inventoryAdopt", params)
        assert retried["sessionId"] == selected["sessionId"]
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        assert [(r["sessionId"], r["agentSessionId"]) for r in rows] == [
            (selected["sessionId"], "old-0")
        ]
        with pytest.raises(RemoteError):
            await call(paths, "session.inventoryAdopt", {**params, "agentSessionId": "not-in-scan"})


async def test_inventory_refuses_stale_snapshot_and_reports_adapter_scan_errors(paths):
    adapter = FakeAdapter()

    def broken():
        raise OSError("unreadable inventory root")

    adapter.inventory_sessions = broken
    async with running_daemon(paths, adapter):
        first = await inventory(paths)
        assert first["errors"] == [{"agent": "fake", "error": "unreadable inventory root"}]
        await inventory(paths)
        with pytest.raises(RemoteError, match="inventory"):
            await call(paths, "session.inventory", {"inventoryId": first["inventoryId"]})


async def test_restore_missing_folder_succeeds_but_resume_reports_the_folder(paths, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    async with running_daemon(paths, FakeAdapter()) as daemon:
        daemon.is_directory = os.path.isdir
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": str(folder)}))["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        folder.rmdir()
        restored = await call(paths, "session.unforget", {"sessionId": sid})
        assert restored["sessionId"] == sid
        assert restored["resumable"] is False
        assert "directory" in restored["notResumableReason"]
        with pytest.raises(RemoteError, match="directory"):
            await call(paths, "session.resume", {"sessionId": sid})


async def test_restore_survives_restart_with_an_unavailable_agent(paths):
    adapter = FakeAdapter()
    async with running_daemon(paths, adapter):
        sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
    async with running_daemon(paths, adapter) as daemon:
        daemon.adapters.clear()
        restored = await call(paths, "session.unforget", {"sessionId": sid})
        assert restored["sessionId"] == sid
        assert restored["resumable"] is False
        with pytest.raises(RemoteError, match="adapter"):
            await call(paths, "session.resume", {"sessionId": sid})
    assert adapter.resumed == []
