"""Standing text (#349): each extension's `standing(session, agent)` method, joined, goes
through the agent's route at create and resume."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_extension_load import write_ext
from test_spawn import on_disk

from hage import extension_host
from hage.adapters.base import ForkSource
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths


@pytest.fixture(autouse=True)
def no_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")


STANDING = """
from pydantic import BaseModel

from hage.extension_api import Hage, StandingFor, StandingText


class Asked(BaseModel):
    asked: int


def register(hage: Hage) -> None:
    def standing(p: StandingFor, call):
        hage.state.put("asked", hage.state.get("asked", 0) + 1)
        if p.session.get("cwd") == "/quiet":
            return StandingText(text=None)
        return StandingText(text=%r + " for " + p.agent + " in " + p.session["cwd"])

    hage.rpc("standing", standing, params=StandingFor, result=StandingText, public=True)
    hage.rpc("asked", lambda p, call: {"asked": hage.state.get("asked", 0)}, result=Asked)
"""


def standing_ext(paths: Paths, id_: str, text: str) -> None:
    write_ext(paths.home / "extensions", id_, daemon=STANDING % text, api=12)


async def test_create_and_resume_put_the_joined_texts_through_the_route(paths, adapter):
    standing_ext(paths, "alpha", "Messages: use hage message")
    standing_ext(paths, "beta", "Be brief")
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
    async with running_daemon(paths, adapter):
        await call(paths, "session.resume", {"sessionId": made["sessionId"]})
    joined = "Messages: use hage message for fake in /w\n\nBe brief for fake in /w"
    assert adapter.standing == [joined, joined]


async def test_an_agent_with_no_route_gets_none_and_no_extension_is_asked(paths):
    standing_ext(paths, "alpha", "Messages")
    adapter = FakeAdapter()
    adapter.standing_route = None
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        assert await call(paths, "ext.alpha.asked") == {"asked": 0}
    assert adapter.standing == []


async def test_a_fork_is_a_create_and_gets_the_text(paths, adapter):
    standing_ext(paths, "alpha", "Messages")
    async with running_daemon(paths, adapter):
        parent = await on_disk(paths, adapter, "terminal-1", cwd="/w")
        child = await call(paths, "session.new", {"parent": parent["sessionId"], "fork": True})
    assert child["forked"] is True
    assert adapter.standing == ["Messages for fake in /w"]


async def test_no_text_from_any_extension_passes_none(paths, adapter):
    standing_ext(paths, "alpha", "Messages")
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/quiet"})
        assert await call(paths, "ext.alpha.asked") == {"asked": 1}
    assert adapter.standing == []


BROKEN = """
from hage.extension_api import StandingFor


def register(hage):
    hage.rpc("standing", lambda p, call: 1 / 0, params=StandingFor, public=True)
"""

SLOW = """
import time
from hage.extension_api import StandingFor


def register(hage):
    hage.rpc("standing", lambda p, call: time.sleep(5), params=StandingFor, public=True)
"""

PRIVATE = """
from hage.extension_api import StandingFor, StandingText


def register(hage):
    hage.rpc("standing", lambda p, call: StandingText(text="secret"), params=StandingFor,
             result=StandingText)
"""


async def test_a_failing_slow_or_private_one_is_left_out_and_counted(paths, adapter, monkeypatch):
    monkeypatch.setattr(extension_host, "STANDING_TIMEOUT", 1.0)
    root = paths.home / "extensions"
    write_ext(root, "a-broken", daemon=BROKEN, api=12)
    write_ext(root, "b-slow", daemon=SLOW, api=12)
    write_ext(root, "c-private", daemon=PRIVATE, api=12)
    standing_ext(paths, "d-ok", "Messages")
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/w"})
        rows = {r["id"]: r for r in (await call(paths, "extensions.list"))["extensions"]}
    assert adapter.standing == ["Messages for fake in /w"]
    assert rows["a-broken"]["handlerFailures"]["failures"] == 1
    assert rows["b-slow"]["handlerFailures"]["timeouts"] == 1


# -- the routes ----------------------------------------------------------------------


class _Conn:
    """Records the session calls a claude adapter makes."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def _reply(self, name: str, kwargs: dict) -> SimpleNamespace:
        self.calls.append((name, kwargs))
        return SimpleNamespace(session_id=kwargs.get("session_id", "new-1"), modes=None)

    async def new_session(self, **kwargs):
        return self._reply("new", kwargs)

    async def resume_session(self, **kwargs):
        return self._reply("resume", kwargs)

    async def load_session(self, **kwargs):
        return self._reply("load", kwargs)

    async def fork_session(self, **kwargs):
        self.calls.append(("fork", kwargs))
        return SimpleNamespace(session_id="fork-1")

    async def set_session_mode(self, **kwargs):
        pass

    async def prompt(self, **kwargs):
        return SimpleNamespace(stop_reason="end_turn")


@pytest.fixture
def claude(monkeypatch):
    adapter = ClaudeAdapter()
    conn = _Conn()

    async def connect(stack, cwd, on_update, on_permission=None, hidden=None, env=None):
        return conn, None, SimpleNamespace(can_steer=False, replaying=False)

    monkeypatch.setattr(adapter, "probe", lambda: None)
    monkeypatch.setattr(adapter, "_connect", connect)
    monkeypatch.setattr(adapter, "transcript_for", lambda _id: None)
    return adapter, conn


async def test_claude_appends_the_text_to_its_system_prompt(claude):
    adapter, conn = claude

    def none(_):
        return None

    await adapter.create_session(cwd="/w", mode=None, on_update=none, standing="Be brief")
    await adapter.resume_session(
        agent_session_id="a1", cwd="/w", mode=None, config=None, on_update=none, standing="Be brief"
    )
    await adapter.resume_session(
        agent_session_id="a1",
        cwd="/w",
        mode=None,
        config=None,
        on_update=none,
        replay=True,
        standing="Be brief",
    )
    await adapter.fork_session(
        parent=ForkSource("a1", "/w", "/t/a1.jsonl"), mode=None, on_update=none, standing="Be brief"
    )
    await adapter.create_session(cwd="/w", mode=None, on_update=none)
    sent = [(name, kw.get("systemPrompt")) for name, kw in conn.calls]
    append = {"append": "Be brief"}
    assert sent == [
        ("new", append),
        ("resume", append),
        ("load", append),
        ("fork", None),
        ("resume", append),
        ("new", None),
    ]


class _Stop(Exception):
    pass


@pytest.mark.parametrize(
    "module, make",
    [
        ("hage.extensions.omp.adapter", lambda: OmpAdapter(command="omp")),
        ("hage.extensions.pi.adapter", lambda: PiAdapter(command="pi-acp")),
    ],
)
async def test_omp_and_pi_get_the_text_in_the_agents_environment(module, make, monkeypatch):
    seen: list[dict | None] = []

    async def spawn(stack, client, command, *args, cwd, env=None):
        seen.append(env)
        raise _Stop

    monkeypatch.setattr(f"{module}.spawn", spawn)
    adapter = make()
    monkeypatch.setattr(adapter, "probe", lambda: None)
    for standing in ("Be brief", None):
        with pytest.raises(_Stop):
            await adapter.create_session(
                cwd="/w", mode=None, on_update=lambda _: None, standing=standing
            )
    assert seen[0]["HAGE_STANDING"] == "Be brief"
    assert "HAGE_STANDING" not in (seen[1] or {})


HOST = Path(__file__).with_name("fake_omp_host.ts")


async def before_agent_start(extension: Path, prompts: list, env: dict[str, str]) -> list:
    """What the extension returns at each `before_agent_start`, loaded as omp loads it. A
    last prompt "end" marks the end: a handler that returns nothing prints nothing."""
    host = await asyncio.create_subprocess_exec(
        "bun",
        str(HOST),
        str(extension),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, **env},
    )
    try:
        for prompt in [*prompts, "end"]:
            data = {"prompt": "hi", "systemPrompt": prompt}
            host.stdin.write(
                (json.dumps({"event": "before_agent_start", "data": data}) + "\n").encode()
            )
        await host.stdin.drain()
        results = []
        while True:
            result = json.loads(await asyncio.wait_for(host.stdout.readline(), 10))["result"]
            if str(result.get("systemPrompt")).startswith("end"):
                return results
            results.append(result)
    finally:
        host.kill()
        await host.wait()


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_agent_extension_appends_the_text_once(paths, tmp_path):
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(paths.socket))
    already = "base\n\nBe brief"
    results = await before_agent_start(
        extension, [["base"], "base", already, [already]], {"HAGE_STANDING": "Be brief"}
    )
    assert results == [{"systemPrompt": ["base", "Be brief"]}, {"systemPrompt": "base\n\nBe brief"}]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_the_agent_extension_adds_nothing_without_the_variable(paths, tmp_path):
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(paths.socket))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(before_agent_start(extension, ["base"], {"HAGE_STANDING": ""}), 1.5)


NAMED = """
from hage.extension_api import Hage, StandingFor, StandingText


def register(hage: Hage) -> None:
    def standing(p, call):
        keys = sorted(k for k in p.session if k in ("line", "name"))
        return StandingText(text=f"{p.session.get('name')} {keys}")

    hage.rpc("standing", standing, params=StandingFor, result=StandingText, public=True)
"""


# The line is still empty at create: a description is saved after the agent starts.
@pytest.mark.parametrize(("api", "seen"), [(19, "None ['name']"), (20, "docs ['line', 'name']")])
async def test_the_standing_session_has_the_shape_of_the_extensions_level(
    paths, adapter, api, seen
):
    write_ext(paths.home / "extensions", "named", daemon=NAMED, api=api)
    async with running_daemon(paths, adapter):
        await call(
            paths,
            "session.new",
            {"agent": "fake", "cwd": "/w", "name": "docs", "description": "Refresh the docs"},
        )
    assert adapter.standing == [seen]
