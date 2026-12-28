"""Standing text for sessions hage did not start (#531): the agent's hook asks the daemon at
session start, and the daemon gives the same joined text as at create and resume."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext
from test_standing_text import before_agent_start

from hage import extension_host, hook_shim
from hage.agent_api import STARTED_ENV
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

BUILTINS = extension_host.BUILTINS

TEXT = """
from hage.extension_api import Hage, StandingFor, StandingText


def register(hage: Hage) -> None:
    def standing(p: StandingFor, call):
        return StandingText(text=f"Use hage message ({p.agent}, {p.session.get('id')})")

    hage.rpc("standing", standing, params=StandingFor, result=StandingText, public=True)
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", tmp_path / "no-builtins")
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(tmp_path / "settings.json"))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(tmp_path / "managed.json"))
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(tmp_path / "hooks.json"))


def daemon(paths, adapter):
    write_ext(paths.home / "extensions", "talk", daemon=TEXT, api=12)
    return running_daemon(
        paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter(), "agy": AgyAdapter()}
    )


def session_start(session_id: str = "claude-term") -> dict:
    """What claude writes on a `SessionStart` hook's stdin."""
    return {
        "session_id": session_id,
        "transcript_path": f"/tmp/{session_id}.jsonl",
        "cwd": "/tmp/project",
        "hook_event_name": "SessionStart",
        "source": "startup",
    }


async def test_a_claude_terminal_session_gets_the_joined_text_as_context(paths, adapter):
    async with daemon(paths, adapter):
        result = await call(paths, "hook.standing", {"agent": "claude", "payload": session_start()})
    assert result["stdout"] == {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "Use hage message (claude, None)",
        }
    }


async def test_a_terminal_session_gets_the_agent_messages_text(paths, adapter, monkeypatch):
    monkeypatch.setattr(extension_host, "BUILTINS", BUILTINS)
    async with running_daemon(paths, adapter, adapters={"claude": ClaudeAdapter()}):
        result = await call(paths, "hook.standing", {"agent": "claude", "payload": session_start()})
    context = result["stdout"]["hookSpecificOutput"]["additionalContext"]
    assert "hage message send" in context


async def test_a_session_hage_knows_is_named_to_the_extensions(paths, adapter):
    async with daemon(paths, adapter) as d:
        row = d.store.adopt(
            session_id="s-known",
            agent_type="claude",
            agent_session_id="claude-term",
            cwd="/tmp/project",
            transcript_path=None,
            last_activity_at=time.time(),
            discovered_at=time.time(),
        )
        d.store.set_standing(row.session_id, "Your own brief")
        result = await call(paths, "hook.standing", {"agent": "claude", "payload": session_start()})
    context = result["stdout"]["hookSpecificOutput"]["additionalContext"]
    assert context == "Your own brief\n\nUse hage message (claude, s-known)"


async def test_agy_gets_the_text_as_an_injected_system_message(paths, adapter):
    async with daemon(paths, adapter):
        result = await call(
            paths, "hook.standing", {"agent": "agy", "payload": {"conversationId": "c-1"}}
        )
    assert result["stdout"] == {
        "injectSteps": [{"systemMessage": {"systemMessage": "Use hage message (agy, None)"}}]
    }


async def test_an_agent_of_another_home_gets_nothing_from_this_daemon(paths, adapter):
    async with daemon(paths, adapter):
        result = await call(
            paths,
            "hook.standing",
            {"agent": "claude", "payload": session_start(), "hageHome": "/tmp/hage-other"},
        )
    assert result["stdout"] is None


async def test_no_text_from_any_extension_gives_nothing(paths, adapter):
    async with running_daemon(paths, adapter, adapters={"claude": ClaudeAdapter()}):
        result = await call(paths, "hook.standing", {"agent": "claude", "payload": session_start()})
    assert result["stdout"] is None


# -- install, uninstall and refresh -------------------------------------------


def _claude_commands(settings: Path, event: str) -> list[str]:
    groups = json.loads(settings.read_text()).get("hooks", {}).get(event, [])
    return [h["command"] for g in groups for h in g["hooks"]]


def test_claude_install_adds_a_session_start_entry_and_uninstall_removes_it(paths, tmp_path):
    settings = tmp_path / "settings.json"
    claude_hook.install(paths.home, paths.socket)
    [command] = _claude_commands(settings, "SessionStart")
    assert " --standing " in command and f" --unless-env {claude_hook.STARTED_ENV} " in command
    assert claude_hook.state(paths.home)["standing"] is True
    claude_hook.uninstall(paths.home)
    assert _claude_commands(settings, "SessionStart") == []


async def test_an_install_without_the_standing_entry_is_refreshed_at_daemon_start(
    paths, adapter, tmp_path
):
    settings = tmp_path / "settings.json"
    claude_hook.install(paths.home, paths.socket)
    old = json.loads(settings.read_text())
    del old["hooks"]["SessionStart"]
    settings.write_text(json.dumps(old))
    assert claude_hook.state(paths.home)["stale"] is True
    async with daemon(paths, adapter):
        assert len(_claude_commands(settings, "SessionStart")) == 1


def test_agy_install_adds_a_session_start_handler(paths, tmp_path):
    agy_hook.install(paths.home, paths.socket)
    group = json.loads((tmp_path / "hooks.json").read_text())[agy_hook.group_name(paths.home)]
    [handler] = group["SessionStart"]
    assert "--standing" in handler["command"] and handler["timeout"] <= 10
    assert agy_hook.state(paths.home)["standing"] is True


async def test_an_agy_install_without_the_standing_handler_is_refreshed_at_daemon_start(
    paths, adapter, tmp_path
):
    hooks = tmp_path / "hooks.json"
    agy_hook.install(paths.home, paths.socket)
    old = json.loads(hooks.read_text())
    del old[agy_hook.group_name(paths.home)]["SessionStart"]
    hooks.write_text(json.dumps(old))
    assert agy_hook.state(paths.home)["stale"] is True
    async with daemon(paths, adapter):
        group = json.loads(hooks.read_text())[agy_hook.group_name(paths.home)]
        assert "SessionStart" in group


# -- the shim's standing mode --------------------------------------------------


def _shim(socket_path: Path, stdin: dict, env: dict | None = None, *extra: str):
    return subprocess.run(
        [
            sys.executable,
            hook_shim.__file__,
            "--agent",
            "claude",
            "--event",
            "SessionStart",
            "--standing",
            *extra,
            "--socket",
            str(socket_path),
        ],
        input=json.dumps(stdin),
        capture_output=True,
        text=True,
        timeout=30,
        env={"PATH": os.environ["PATH"], **(env or {})},
    )


async def test_the_shim_prints_the_daemons_reply_end_to_end(paths, adapter):
    async with daemon(paths, adapter):
        done = await asyncio.to_thread(_shim, paths.socket, session_start())
    assert done.returncode == 0
    context = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context == "Use hage message (claude, None)"


async def test_the_shim_says_nothing_in_a_session_hage_started(paths, adapter):
    async with daemon(paths, adapter):
        done = await asyncio.to_thread(
            _shim,
            paths.socket,
            session_start(),
            {"HAGE_STARTED": "1"},
            "--unless-env",
            "HAGE_STARTED",
        )
    assert done.returncode == 0 and done.stdout == ""


def test_the_shim_says_nothing_when_no_daemon_listens(tmp_path):
    done = _shim(tmp_path / "nope.sock", session_start())
    assert done.returncode == 0 and done.stdout == ""


def test_the_shim_gives_up_on_a_daemon_that_does_not_answer_in_about_a_second():
    with (
        tempfile.TemporaryDirectory(prefix="hage-s", dir="/tmp") as tmp,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server,
    ):
        path = Path(tmp) / "mute.sock"
        server.bind(str(path))
        server.listen()
        started = time.monotonic()
        done = _shim(path, session_start())
        took = time.monotonic() - started
    assert done.returncode == 0 and done.stdout == ""
    assert took < 3


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_a_terminal_omp_session_asks_the_daemon_before_each_turn(paths, adapter, tmp_path):
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(paths.socket))
    write_ext(paths.home / "extensions", "talk", daemon=TEXT, api=12)
    async with running_daemon(paths, adapter, adapters={"omp": OmpAdapter(command="omp")}):
        results = await before_agent_start(
            extension, [["base"], "base"], {"HAGE_STANDING": "", STARTED_ENV: ""}
        )
    said = "Use hage message (omp, None)"
    assert results == [{"systemPrompt": ["base", said]}, {"systemPrompt": f"base\n\n{said}"}]


@pytest.mark.skipif(shutil.which("bun") is None, reason="bun is not installed")
async def test_an_omp_session_hage_started_does_not_ask_the_daemon(paths, adapter, tmp_path):
    extension = tmp_path / "hage.ts"
    extension.write_text(omp_hook.render(paths.socket))
    write_ext(paths.home / "extensions", "talk", daemon=TEXT, api=12)
    async with running_daemon(paths, adapter, adapters={"omp": OmpAdapter(command="omp")}):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                before_agent_start(extension, ["base"], {"HAGE_STANDING": "", STARTED_ENV: "1"}),
                2,
            )


def test_the_omp_extension_state_says_whether_it_has_the_route(paths, tmp_path, monkeypatch):
    monkeypatch.setenv(omp_hook.EXTENSIONS_ENV, str(tmp_path / "ext"))
    omp_hook.install(paths.home, paths.socket)
    assert omp_hook.state(paths.home)["standing"] is True
    path = omp_hook.extension_path(paths.home)
    path.write_text(path.read_text().replace("hook.standing", "hook.other"))
    assert omp_hook.state(paths.home)["standing"] is False


@pytest.mark.usefixtures("present_agents")
def test_doctor_has_a_terminal_standing_row_per_agent_fixed_by_hook_install(
    paths, tmp_path, monkeypatch
):
    from hage import preflight
    from hage.extensions.pi import hook as pi_hook

    monkeypatch.setattr(extension_host, "BUILTINS", BUILTINS)
    monkeypatch.setenv(omp_hook.EXTENSIONS_ENV, str(tmp_path / "omp-ext"))
    monkeypatch.setenv(pi_hook.EXTENSIONS_ENV, str(tmp_path / "pi-ext"))

    def found(agent: str) -> str:
        return preflight.diagnose(paths).found[f"{agent}-standing-route"].state

    agents = ("claude", "omp", "pi", "agy")
    features = {d.feature.id: d for d in preflight.diagnose(paths).features}
    for agent in agents:
        row = features[f"{agent}-terminal-standing"]
        assert row.state == "unavailable"
        [fix] = [u.check.fix for u in row.unmet if u.check.id == f"{agent}-standing-route"]
        assert f"hage hook install --agent {agent}" in fix.commands
    claude_hook.install(paths.home, paths.socket)
    agy_hook.install(paths.home, paths.socket)
    omp_hook.install(paths.home, paths.socket)
    pi_hook.HOOK.install(paths.home, paths.socket)
    assert [found(a) for a in agents] == ["ok"] * 4
    settings = tmp_path / "settings.json"
    old = json.loads(settings.read_text())
    del old["hooks"]["SessionStart"]
    settings.write_text(json.dumps(old))
    assert found("claude") == "too old"


class _Stop(Exception):
    pass


@pytest.mark.parametrize(
    ("module", "make"),
    [
        ("hage.extensions.claude.adapter", lambda: ClaudeAdapter(command="claude-agent-acp")),
        ("hage.extensions.omp.adapter", lambda: OmpAdapter(command="omp")),
        ("hage.extensions.pi.adapter", lambda: PiAdapter(command="pi-acp")),
    ],
)
async def test_every_process_hage_starts_carries_the_started_marker(module, make, monkeypatch):
    seen: list[dict] = []

    async def spawn(stack, client, command, *args, cwd, env=None):
        seen.append(env or {})
        raise _Stop

    monkeypatch.setattr(f"{module}.spawn", spawn)
    adapter = make()
    monkeypatch.setattr(adapter, "probe", lambda: None)
    with pytest.raises(_Stop):
        await adapter.create_session(cwd="/w", mode=None, on_update=lambda _: None)
    assert seen[0].get(STARTED_ENV)
