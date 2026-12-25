"""A cancelled open ends the agent process it started (#1167).

Claude, omp, pi and opencode close their exit stack when an open raises, cancellation included.
Each open is cancelled after its agent process starts, and the process must have ended by the
time the cancellation returns. `fake_claude_acp.py` and `fake_opencode_acp.py` stand in for the
agents, as in the other adapter tests.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from opencode_rig import make_rig

from hage.adapters.base import ForkSource
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

FAKE = Path(__file__).with_name("fake_claude_acp.py")


def _ignore(_event: dict[str, Any]) -> None:
    return None


def _script(path: Path, body: str) -> str:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return str(path)


def _fake_agent(tmp_path: Path) -> str:
    return _script(tmp_path / "agent", f'exec "{sys.executable}" "{FAKE}" "$@"')


def _create(adapter: Any, cwd: str) -> Awaitable[Any]:
    return adapter.create_session(cwd=cwd, mode="auto", on_update=_ignore)


def _resume(adapter: Any, cwd: str) -> Awaitable[Any]:
    return adapter.resume_session(
        agent_session_id="a1", cwd=cwd, mode="auto", config=None, on_update=_ignore
    )


def _fork(adapter: Any, cwd: str) -> Awaitable[Any]:
    path = Path(cwd, "a1.jsonl")
    path.write_text(json.dumps({"type": "session", "version": 3, "id": "a1", "cwd": cwd}) + "\n")
    parent = ForkSource("a1", cwd, str(path))
    return adapter.fork_session(parent=parent, mode="auto", on_update=_ignore)


def _claude(_tmp_path: Path) -> ClaudeAdapter:
    return ClaudeAdapter(command=sys.executable, args=(str(FAKE),))


def _omp(tmp_path: Path) -> OmpAdapter:
    return OmpAdapter(command=_fake_agent(tmp_path))


def _pi(tmp_path: Path) -> PiAdapter:
    return PiAdapter(command=_fake_agent(tmp_path), pi=_script(tmp_path / "pi", "echo 1.1.0"))


def _opencode(tmp_path: Path) -> Any:
    rig = make_rig(tmp_path / "opencode")
    rig.put_in_hages_store("a1")
    return rig.adapter


OPENS: dict[str, tuple[Callable[[Path], Any], list[Callable[[Any, str], Awaitable[Any]]]]] = {
    "claude": (_claude, [_create, _resume, _fork]),
    "omp": (_omp, [_create, _resume, _fork]),
    "pi": (_pi, [_create, _resume]),
    "opencode": (_opencode, [_create, _resume, _fork]),
}

CASES = [
    pytest.param(name, opener, id=f"{name}-{opener.__name__.removeprefix('_')}")
    for name, (_, openers) in OPENS.items()
    for opener in openers
]


@pytest.mark.parametrize(("name", "opener"), CASES)
async def test_a_cancelled_open_ends_the_agent_process_it_started(
    name: str, opener: Callable[[Any, str], Awaitable[Any]], tmp_path: Path, monkeypatch
) -> None:
    adapter = OPENS[name][0](tmp_path)
    module = importlib.import_module(f"hage.extensions.{name}.adapter")
    real_spawn = module.spawn
    started: list[Any] = []
    running = asyncio.Event()

    async def spawn_and_hang(*args: Any, **kwargs: Any) -> None:
        _, proc = await real_spawn(*args, **kwargs)
        started.append(proc)
        running.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(module, "spawn", spawn_and_hang)
    opening = asyncio.ensure_future(opener(adapter, str(tmp_path)))
    try:
        async with asyncio.timeout(10):
            await running.wait()
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert started[0].returncode is not None
    finally:
        opening.cancel()
        for proc in started:
            if proc.returncode is None:
                proc.kill()
