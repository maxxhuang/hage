"""The built-in `search` extension's exited state: a session hage holds whose process is not
running and whose end was seen (`exited-clean`, `exited-crashed`). It is read from the session
at each search, so it is never stale; `search resume` starts such a session on the same
conversation, and refuses one that runs."""

from __future__ import annotations

import shutil

import pytest
from conftest import call, running_daemon

from hage import extension_host
from hage.client import RemoteError
from hage.extension_host import BUILTINS

ID = "search"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def search(paths, query: str = "", **params) -> dict:
    return await call(paths, f"ext.{ID}.search", {"query": query, **params})


async def method(paths, name: str, params: dict) -> dict:
    return await call(paths, f"ext.{ID}.{name}", params)


async def made(paths, **params) -> str:
    result = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/ledger-svc", **params})
    return result["sessionId"]


async def sweep(daemon) -> None:
    await daemon.sweep()
    await daemon.extensions.drain()


async def exited_hits(paths, query: str) -> list[tuple[str, str]]:
    out = await search(paths, query, kinds=["sessions"], filters={"state": ["exited"]})
    return [(h["sessionId"], h["place"]) for h in out["sessions"]["hits"]]


async def test_a_stopped_session_is_found_in_the_exited_state_and_not_in_live(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await sweep(daemon)
        exited = await exited_hits(paths, "billing")
        live = await search(paths, "billing", kinds=["sessions"], filters={"state": ["live"]})
    assert exited == [(sid, "exited")]
    assert live["sessions"]["hits"] == []


async def test_a_session_started_again_is_live_again(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await sweep(daemon)
        await call(paths, "session.resume", {"sessionId": sid})
        await sweep(daemon)
        exited = await exited_hits(paths, "billing")
        live = await search(paths, "billing", kinds=["sessions"], filters={"state": ["live"]})
    assert exited == []
    assert [(h["sessionId"], h["place"]) for h in live["sessions"]["hits"]] == [(sid, "live")]


async def test_resume_from_an_exited_hit_starts_it_on_the_same_conversation(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await sweep(daemon)
        key = f"fake/{daemon.store.get(sid).agent_session_id}"
        out = await method(paths, "resume", {"key": key})
        await sweep(daemon)
        exited = await exited_hits(paths, "billing")
    assert out["sessionId"] == sid and out["resumed"] is True
    assert exited == []


async def test_resume_refuses_a_session_that_runs(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        key = f"fake/{daemon.store.get(sid).agent_session_id}"
        with pytest.raises(RemoteError, match="has not exited"):
            await method(paths, "resume", {"key": key})


async def test_check_says_what_a_resume_of_an_exited_session_needs(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api", cwd=str(tmp_path))
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await sweep(daemon)
        key = f"fake/{daemon.store.get(sid).agent_session_id}"
        out = await method(paths, "check", {"key": key})
    assert out["checks"][0]["name"] == "folder" and out["checks"][0]["ok"] is True


async def test_check_of_a_forgotten_session_checks_its_folder_only(paths, adapter, tmp_path):
    gone = tmp_path / "gone"
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api", cwd=str(gone))
        await sweep(daemon)
        key = f"fake/{daemon.store.get(sid).agent_session_id}"
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        await daemon.extensions.drain()
        out = await method(paths, "check", {"key": key})
    assert [c["name"] for c in out["checks"]] == ["folder"]
    assert (out["checks"][0]["ok"], out["checks"][0]["reason"]) == (
        False,
        f"the working folder {gone} is gone",
    )
    assert out["ok"] is False
