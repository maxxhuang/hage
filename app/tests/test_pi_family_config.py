"""omp and pi state hage's session config in their own ACP option ids (#592).

A fake ACP agent logs what reaches it: hage's `effort` is omp's `thinking` and pi's
`thought_level`, the model goes first (each model has its own effort list), and a resume
states the config again."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

FAKE = Path(__file__).with_name("fake_claude_acp.py")
OPENS = ("session/new", "session/load", "session/resume")
CONFIG = {"effort": "high", "model": "openai-codex/gpt-6-sol"}


def _script(path: Path, body: str) -> str:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return str(path)


def _fake_agent(tmp_path: Path) -> tuple[str, Path]:
    log = tmp_path / "requests.ndjson"
    command = _script(tmp_path / "agent", f'exec "{sys.executable}" "{FAKE}" --log="{log}"')
    return command, log


def _stated(log: Path) -> list[tuple[str, str]]:
    return [
        (r["params"]["configId"], r["params"]["value"])
        for r in map(json.loads, log.read_text().splitlines())
        if r.get("method") == "session/set_config_option"
    ]


def _methods(log: Path) -> list[str]:
    return [r["method"] for r in map(json.loads, log.read_text().splitlines()) if "method" in r]


def _pi(tmp_path: Path) -> tuple[PiAdapter, Path]:
    command, log = _fake_agent(tmp_path)
    pi = _script(tmp_path / "pi", "echo 1.1.0")
    return PiAdapter(command=command, pi=pi), log


def _omp(tmp_path: Path) -> tuple[OmpAdapter, Path]:
    command, log = _fake_agent(tmp_path)
    return OmpAdapter(command=command), log


async def _create(adapter, tmp_path: Path):
    return await adapter.create_session(
        cwd=str(tmp_path), mode="auto", on_update=lambda _e: None, config=CONFIG
    )


async def _resume(adapter, tmp_path: Path):
    return await adapter.resume_session(
        agent_session_id="a1",
        cwd=str(tmp_path),
        mode="auto",
        config=CONFIG,
        on_update=lambda _e: None,
    )


@pytest.mark.parametrize(
    ("make", "effort_id"), [(_pi, "thought_level"), (_omp, "thinking")], ids=["pi", "omp"]
)
@pytest.mark.parametrize("start", [_create, _resume], ids=["new", "resume"])
async def test_the_config_reaches_the_agent_in_its_own_ids_model_first(
    make, effort_id, start, tmp_path
) -> None:
    adapter, log = make(tmp_path)
    assert adapter.effort_key == effort_id
    session = await start(adapter, tmp_path)
    try:
        assert session.config == CONFIG
    finally:
        await session.stop()
    assert _stated(log) == [("model", CONFIG["model"]), (effort_id, "high")]
    methods = _methods(log)
    opened = max(methods.index(m) for m in OPENS if m in methods)
    assert methods.index("session/set_config_option") > opened


async def test_pi_changes_its_effort_on_a_live_session(tmp_path) -> None:
    adapter, log = _pi(tmp_path)
    session = await adapter.create_session(
        cwd=str(tmp_path), mode="auto", on_update=lambda _e: None
    )
    try:
        await session.set_config_option("effort", "low")
        assert session.config == {"effort": "low"}
    finally:
        await session.stop()
    assert _stated(log) == [("thought_level", "low")]


@pytest.mark.parametrize("make", [_pi, _omp], ids=["pi", "omp"])
async def test_agent_default_leaves_the_key_for_the_next_resume(make, tmp_path) -> None:
    """ACP has no unset: the live agent keeps its value, and a resume no longer states it."""
    adapter, log = make(tmp_path)
    session = await _create(adapter, tmp_path)
    try:
        await session.set_config_option("effort", None)
        assert session.config == {"model": CONFIG["model"]}
    finally:
        await session.stop()
    assert len(_stated(log)) == 2
