"""`hage.sessions.forget` and `hage.session.create(indexed=False)` (level 121, #847): an extension
forgets a session it stopped, and makes a session the search index leaves out."""

from __future__ import annotations

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage import extension_host
from hage.paths import Paths


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


FORGETTER = """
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

    def stop(p, call):
        return hage.sessions.stop(p.root["id"])

    def forget(p, call):
        try:
            return {"forgotten": hage.sessions.forget(p.root["id"])}
        except ValueError as no:
            return {"refused": str(no)}

    def get(p, call):
        return hage.sessions.get(p.root["id"])

    def forgotten(p, call):
        return {"ids": [t["sessionId"] for t in hage.sessions.forgotten()]}

    for name, fn in (
        ("create", create), ("stop", stop), ("forget", forget), ("get", get),
        ("forgotten", forgotten),
    ):
        hage.rpc(name, fn, params=Anything, result=Anything)
"""


def forgetter(paths: Paths, api: int = 121) -> None:
    write_ext(paths.home / "extensions", "forgetter", daemon=FORGETTER, api=api)


async def ext(paths: Paths, method: str, **params) -> dict:
    return await call(paths, f"ext.forgetter.{method}", params)


async def test_an_extension_forgets_a_session_it_stopped(paths, adapter):
    forgetter(paths)
    async with running_daemon(paths, adapter):
        made = await ext(paths, "create", agent="fake", cwd="/tmp", name="helper")
        sid = made["sessionId"]
        stopped = await ext(paths, "stop", id=sid)
        forgot = await ext(paths, "forget", id=sid)
        after = await ext(paths, "forgotten")
    assert stopped["stopped"] is True
    assert forgot["forgotten"] == {"sessionId": sid, "entombed": True}
    assert sid in after["ids"]


async def test_a_live_session_is_not_forgotten_until_it_is_stopped(paths, adapter):
    forgetter(paths)
    async with running_daemon(paths, adapter):
        sid = (await ext(paths, "create", agent="fake", cwd="/tmp", name="helper"))["sessionId"]
        refused = await ext(paths, "forget", id=sid)
        still = await ext(paths, "get", id=sid)
    assert "stop it first" in refused["refused"]
    assert still is not None


async def test_a_session_made_unindexed_says_so_on_its_form(paths, adapter):
    forgetter(paths)
    async with running_daemon(paths, adapter):
        plain = await ext(paths, "create", agent="fake", cwd="/tmp", name="plain")
        unindexed = await ext(
            paths, "create", agent="fake", cwd="/tmp", name="per-run", indexed=False
        )
        forms = {
            sid: await ext(paths, "get", id=sid)
            for sid in (plain["sessionId"], unindexed["sessionId"])
        }
    assert forms[plain["sessionId"]]["indexed"] is True
    assert forms[unindexed["sessionId"]]["indexed"] is False


async def test_an_unindexed_session_needs_level_121(paths, adapter):
    forgetter(paths, api=118)
    async with running_daemon(paths, adapter):
        refused = await ext(
            paths, "create", agent="fake", cwd="/tmp", name="per-run", indexed=False
        )
    assert "API level 121" in refused["refused"]
