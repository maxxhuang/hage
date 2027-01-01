"""`hage doctor`: every external thing hage needs, checked on the machine, with a fix.

No real binary runs here: each test puts fake scripts on a temp PATH.
"""

from __future__ import annotations

import json
import logging
import os
import plistlib
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, agents_present, call, running_daemon

from hage import dependencies, discovery, launch_agent, preflight, version_check
from hage import toad as hage_toad
from hage.adapters.base import OperationUnavailable
from hage.cli import _main
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi import hook as pi_hook
from hage.install import InstallChannel
from hage.paths import Paths, is_default_home
from hage.store import SCHEMA_VERSION

REQUIRED_BINARIES = (
    "claude-agent-acp",
    "omp",
    "pi-acp",
    "pi",
    "agy",
    "codex",
    "cursor-agent",
    "opencode",
    "ps",
    "lsof",
)


def script(
    folder: Path,
    name: str,
    body: str = """case "$1" in status) echo '{"isAuthenticated": true}';; *) echo "fake 1.2.3";; esac""",
) -> Path:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def bin_dir(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    for name in ("HAGE_CLAUDE_ACP", "HAGE_OMP", "HAGE_AGY", "HAGE_PI_ACP", "HAGE_PI", "HAGE_CODEX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(tmp_path / "settings.json"))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(tmp_path / "managed.json"))
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(tmp_path / "hooks.json"))
    agents_present(tmp_path, monkeypatch)
    return folder


@pytest.fixture
def home() -> Path:
    root = tempfile.mkdtemp(prefix="hage-d", dir="/tmp")
    yield Path(root)
    import shutil

    shutil.rmtree(root, ignore_errors=True)


def feature(diagnosis: preflight.Diagnosis, feature_id: str) -> preflight.Diagnosed:
    return next(d for d in diagnosis.features if d.feature.id == feature_id)


def unmet(diagnosed: preflight.Diagnosed, check_id: str) -> preflight.Unmet:
    return next(u for u in diagnosed.unmet if u.check.id == check_id)


def herdr(folder: Path, version: str = "0.9.3", running: bool = True) -> Path:
    status = json.dumps({"server": {"running": running, "version": version}})
    return script(folder, "herdr", f"echo '{status}'")


def test_a_binary_that_answers_passes_and_says_where_it_is(bin_dir, home):
    script(bin_dir, "omp")
    omp = preflight.diagnose(Paths(home)).found["omp"]
    assert omp.state == "ok" and omp.version == "1.2.3"
    assert str(bin_dir / "omp") in omp.found


def test_a_missing_binary_says_what_you_lose_and_what_to_install(bin_dir, home):
    create = feature(preflight.diagnose(Paths(home)), "claude-create")
    assert create.state == "unavailable" and create.feature.level == "required"
    assert create.feature.impact == "you cannot create or resume claude sessions"
    acp = unmet(create, "claude-agent-acp")
    assert acp.state == "missing"
    assert "npm install -g @agentclientprotocol/claude-agent-acp" in acp.check.fix.commands
    assert "HAGE_CLAUDE_ACP" in acp.found.looked_for


def test_a_binary_on_path_that_fails_its_probe_is_broken(bin_dir, home):
    script(bin_dir, "omp", 'echo "no such flag" >&2; exit 3')
    omp = preflight.diagnose(Paths(home)).found["omp"]
    assert omp.state == "broken"
    assert "exited 3" in omp.reason and "no such flag" in omp.reason


def test_a_binary_that_hangs_is_unknown_instead_of_blocking(bin_dir, home, monkeypatch):
    """Its child holds the output pipe too, as a node wrapper's would."""
    monkeypatch.setattr(preflight, "PROBE_TIMEOUT", 0.3)
    script(bin_dir, "omp", "/bin/sleep 30 & wait")
    started = time.monotonic()
    diagnosis = preflight.diagnose(Paths(home))
    assert time.monotonic() - started < 5
    assert diagnosis.found["omp"].state == "unknown"
    assert "did not answer" in diagnosis.found["omp"].reason
    assert feature(diagnosis, "omp-create").state == "unknown"


def test_the_probe_reads_no_stdin(bin_dir, home):
    """An ACP agent serves on stdin; with stdin closed it exits rather than waits."""
    script(bin_dir, "omp", "cat; echo done")
    assert preflight.diagnose(Paths(home)).found["omp"].state == "ok"


def test_the_override_variable_is_what_gets_checked(bin_dir, home, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("HAGE_CLAUDE_ACP", str(script(elsewhere, "acp")))
    acp = preflight.diagnose(Paths(home)).found["claude-agent-acp"]
    assert acp.state == "ok"
    assert str(elsewhere / "acp") in acp.found


def test_each_check_is_probed_one_time_however_many_features_need_it(bin_dir, home, tmp_path):
    calls = tmp_path / "calls"
    status = json.dumps({"server": {"running": True, "version": "0.9.3"}})
    script(bin_dir, "herdr", f"[ \"$1\" = status ] && echo x >> {calls}; echo '{status}'")
    diagnosis = preflight.diagnose(Paths(home))
    assert {
        feature(diagnosis, f).state
        for f in ("focus-pane", "run-in-pane", "watch-in-herdr", "move-to-herdr")
    } == {"available"}
    assert calls.read_text().count("x") == 1


def test_a_version_is_decided_per_requirement(bin_dir, home):
    """Herdr 0.9.0 cannot move your view on Focus, and runs a pane as well as any."""
    herdr(bin_dir, "0.9.0")
    diagnosis = preflight.diagnose(Paths(home))
    focus = feature(diagnosis, "focus-pane")
    assert focus.state == "unavailable"
    assert unmet(focus, "herdr").state == "too old"
    assert "0.9.1" in unmet(focus, "herdr").reason
    assert diagnosis.found["herdr"].state == "ok"
    assert feature(diagnosis, "run-in-pane").state == "available"


def test_a_herdr_pane_names_its_session_only_where_herdr_sets_a_pane_environment(bin_dir, home):
    status = json.dumps({"server": {"running": True, "version": "0.9.3"}})
    help_ = "  --label <TEXT>\n  --env <KEY=VALUE>\n  --focus"
    script(bin_dir, "herdr", f'[ "$1" = status ] && echo \'{status}\' || printf "{help_}"')
    assert feature(preflight.diagnose(Paths(home)), "pane-session-id").state == "available"
    herdr(bin_dir)
    named = feature(preflight.diagnose(Paths(home)), "pane-session-id")
    assert named.state == "unavailable"
    assert unmet(named, "herdr-pane-env").found.state == "missing"
    assert "parent processes" in named.feature.impact


def test_a_herdr_whose_server_does_not_run_is_broken(bin_dir, home):
    herdr(bin_dir, running=False)
    found = preflight.diagnose(Paths(home)).found["herdr"]
    assert found.state == "broken" and "not running" in found.reason


def test_a_pi_older_than_pi_acp_needs_cannot_create(bin_dir, home):
    script(bin_dir, "pi-acp")
    script(bin_dir, "pi", 'echo "0.80.2"')
    create = feature(preflight.diagnose(Paths(home)), "pi-create")
    assert create.state == "unavailable"
    assert unmet(create, "pi").state == "too old"


def test_toad_on_path_is_what_watch_in_herdr_runs(bin_dir, home):
    script(bin_dir, "toad", 'echo "toad 0.6.20"')
    herdr(bin_dir)
    diagnosis = preflight.diagnose(Paths(home))
    assert diagnosis.found["toad"].found == f"{bin_dir / 'toad'} (toad 0.6.20)"
    toad = feature(diagnosis, "watch-opens-toad")
    assert toad.state == "available" and toad.feature.level == "optional"


def test_without_toad_uvx_is_enough(bin_dir, home):
    script(bin_dir, "uvx", 'echo "uv 0.9.0"')
    herdr(bin_dir)
    assert feature(preflight.diagnose(Paths(home)), "watch-opens-toad").state == "available"


def test_without_toad_or_uvx_watch_in_herdr_opens_hage_watch(bin_dir, home):
    herdr(bin_dir)
    toad = feature(preflight.diagnose(Paths(home)), "watch-opens-toad")
    assert toad.state == "unavailable" and toad.feature.level == "optional"
    assert toad.feature.impact == "Watch in Herdr opens hage watch instead of Toad"
    assert {u.check.id for u in toad.unmet} == {"toad", "uvx"}
    assert (
        f"uv tool install --python {hage_toad.PYTHON} batrachian-toad==0.6.20"
        in unmet(toad, "toad").check.fix.commands
    )


def test_a_check_on_another_os_is_not_applicable_and_does_not_probe(bin_dir, home, monkeypatch):
    monkeypatch.setattr(preflight.sys, "platform", "linux")
    diagnosis = preflight.diagnose(Paths(home))
    assert diagnosis.found["iterm2"].state == "not applicable"
    assert feature(diagnosis, "raise-window").state == "not applicable"


def test_a_home_too_long_for_the_socket_fails_and_names_the_variable(bin_dir):
    socket = feature(preflight.diagnose(Paths(Path("/tmp/" + "h" * 120))), "daemon-socket")
    assert socket.state == "unavailable" and socket.feature.level == "required"
    assert unmet(socket, "hage-home").check.fix.override == "HAGE_HOME"


def test_an_uninstalled_hook_is_a_degradation_not_a_failure(bin_dir, home):
    diagnosis = preflight.diagnose(Paths(home))
    for agent in ("claude", "agy"):
        asks = feature(diagnosis, f"{agent}-asks")
        assert asks.state == "unavailable" and asks.feature.level == "optional"
        assert unmet(asks, f"{agent}-hook").check.fix.commands == (
            f"hage hook install --agent {agent}",
        )


def test_a_hook_entry_whose_shim_is_gone_is_flagged_with_the_prune_fix(bin_dir, home, tmp_path):
    clean = preflight.diagnose(Paths(home))
    for agent in ("claude", "agy"):
        assert feature(clean, f"{agent}-no-dead-hooks").state == "available"
    gone = tmp_path / "gone"
    gone.mkdir()
    claude_hook.install(gone, gone / "d.sock")
    agy_hook.install(gone, gone / "d.sock")
    assert feature(preflight.diagnose(Paths(home)), "claude-no-dead-hooks").state == "available"
    claude_hook.shim_path(gone).unlink()
    agy_hook.shim_path(gone).unlink()
    diagnosis = preflight.diagnose(Paths(home))
    for agent in ("claude", "agy"):
        dead = feature(diagnosis, f"{agent}-no-dead-hooks")
        assert dead.state == "unavailable" and dead.feature.level == "optional"
        row = unmet(dead, f"{agent}-dead-hooks")
        assert row.state == "broken" and str(gone) in row.found.found
        assert row.check.fix.commands == (f"hage hook prune --agent {agent}",)


@pytest.mark.parametrize(
    ("agent", "hook", "env"),
    [("omp", omp_hook.HOOK, "HAGE_OMP_EXTENSIONS"), ("pi", pi_hook.HOOK, "HAGE_PI_EXTENSIONS")],
)
def test_an_extension_from_an_older_hage_loses_only_live_delivery(
    bin_dir, home, tmp_path, monkeypatch, agent, hook, env
):
    monkeypatch.setenv(env, str(tmp_path / f"{agent}-extensions"))
    target = Path(hook.install(home, home / "d.sock")["shim"])
    target.write_text(target.read_text().replace('"session.prompt"', ""))
    diagnosis = preflight.diagnose(Paths(home))
    assert diagnosis.found[f"{agent}-extension"].state == "ok"
    assert feature(diagnosis, f"{agent}-standing").state == "available"
    live = feature(diagnosis, f"{agent}-live-delivery")
    assert live.state == "unavailable"
    old = unmet(live, f"{agent}-channel")
    assert (old.state, old.reason) == ("too old", "hage's extension is out of date; reinstall")
    assert old.check.fix.commands == (f"hage hook install --agent {agent}",)
    hook.install(home, home / "d.sock")
    assert preflight.diagnose(Paths(home)).found[f"{agent}-channel"].state == "ok"


@pytest.fixture
def claude_registry(tmp_path, monkeypatch) -> Path:
    from hage.extensions.claude import channel as claude_channel

    registry = tmp_path / "claude-sessions"
    registry.mkdir()
    monkeypatch.setenv(claude_channel.REGISTRY_ENV, str(registry))
    return registry


def claude_session(registry: Path, pid: int, socket_path: Path) -> None:
    (registry / f"{pid}.json").write_text(
        json.dumps(
            {
                "pid": pid,
                "version": "2.1.285",
                "peerProtocol": 1,
                "messagingSocketPath": str(socket_path),
            }
        )
    )


@pytest.mark.parametrize(
    ("version", "state"),
    [("2.1.285", "ok"), ("2.1.293", "ok"), ("2.1.284", "too old"), ("2.1.317", "untested")],
)
def test_claude_live_delivery_needs_a_claude_in_the_measured_range(
    bin_dir, home, claude_registry, version, state
):
    script(bin_dir, "claude", f'echo "{version} (Claude Code)"')
    live = feature(preflight.diagnose(Paths(home)), "claude-live-delivery")
    if state == "ok":
        assert live.state == "available"
    else:
        claude = unmet(live, "claude")
        assert live.state == "unavailable" and claude.state == state
        assert (
            "older than 2.1.285" if state == "too old" else "newer than 2.1.316"
        ) in claude.reason


def test_the_claude_channel_warns_when_no_running_session_has_a_usable_socket(
    bin_dir, home, claude_registry
):
    import socket

    script(bin_dir, "claude", 'echo "2.1.285 (Claude Code)"')
    claude_session(claude_registry, 4241, claude_registry / "gone.sock")
    gone = preflight.diagnose(Paths(home))
    folder = Path(tempfile.mkdtemp(prefix="hcd", dir="/tmp"))
    try:
        with socket.socket(socket.AF_UNIX) as listening:
            listening.bind(str(folder / "4242.sock"))
            claude_session(claude_registry, 4242, folder / "4242.sock")
            one = preflight.diagnose(Paths(home))
    finally:
        import shutil

        shutil.rmtree(folder, ignore_errors=True)
    assert gone.found["claude-channel"].state == "broken"
    assert "0 of 1 claude sessions have a usable socket" in gone.found["claude-channel"].found
    assert feature(gone, "claude-live-delivery").state == "unavailable"
    assert one.found["claude-channel"].state == "ok"
    assert feature(one, "claude-live-delivery").state == "available"


def test_a_test_home_without_the_registry_override_reaches_no_claude_session(
    bin_dir, home, monkeypatch
):
    from hage.extensions.claude import channel as claude_channel

    monkeypatch.delenv(claude_channel.REGISTRY_ENV)
    found = preflight.diagnose(Paths(home)).found["claude-channel"]
    assert found.state == "not applicable" and claude_channel.REGISTRY_ENV in found.reason


def test_a_hook_switched_off_is_off_says_by_what_and_is_not_probed(bin_dir, home, tmp_path):
    (tmp_path / "settings.json").write_text('{"disableAllHooks": true}')
    diagnosis = preflight.diagnose(Paths(home))
    asks = feature(diagnosis, "claude-asks")
    assert asks.state == "off" and "disableAllHooks" in asks.off_by
    assert "claude-hook" not in diagnosis.found


MODEL_FEATURES = ["history-text", "inferred.lines", "inferred.names", "artifact-notes.describe"]


@pytest.mark.parametrize("feature_id", MODEL_FEATURES)
def test_the_model_switched_off_turns_off_each_feature_that_needs_it_unprobed(
    bin_dir,
    home,
    monkeypatch,
    feature_id,
):
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    diagnosis = preflight.diagnose(Paths(home))
    off = feature(diagnosis, feature_id)
    assert off.state == "off" and off.off_by == "HAGE_INFERENCE=off"
    assert "model" not in diagnosis.found


@pytest.mark.parametrize("feature_id", MODEL_FEATURES)
def test_the_model_on_needs_claude(bin_dir, home, monkeypatch, feature_id):
    monkeypatch.setenv("HAGE_INFERENCE", "on")
    assert feature(preflight.diagnose(Paths(home)), feature_id).state == "unavailable"
    script(bin_dir, "claude")
    diagnosis = preflight.diagnose(Paths(home))
    assert feature(diagnosis, feature_id).state == "available"
    assert diagnosis.found["model"].state == "ok"


def test_core_declares_no_feature_that_inferred_owns():
    _, features = preflight.declared({})
    assert {f.id for f in features if f.group == "inference"} == {"history-text"}
    assert not [f for f in features if "Subject" in f.words or "titles" in f.words.lower()]


def test_standing_text_is_off_for_an_agent_with_no_route_and_needs_the_route_else(bin_dir, home):
    diagnosis = preflight.diagnose(Paths(home))
    agy = feature(diagnosis, "agy-standing")
    assert agy.state == "off" and "no route" in agy.off_by
    assert unmet(feature(diagnosis, "claude-standing"), "claude-agent-acp")
    for agent in ("omp", "pi"):
        needs = feature(diagnosis, f"{agent}-standing")
        assert needs.state == "unavailable" and unmet(needs, f"{agent}-extension")


def test_every_agent_declares_its_session_folder_and_pi_its_adapter(bin_dir, home):
    found = preflight.diagnose(Paths(home)).found
    assert {"claude-sessions", "omp-sessions", "pi-sessions", "agy-sessions"} <= set(found)
    assert {"pi", "pi-acp", "agy-summaries-db"} <= set(found)


def test_two_checks_with_one_id_are_refused():
    with pytest.raises(ValueError, match="'ps'"):
        preflight.declared({}, ([preflight.binary("ps", preflight.Fix("x"))], []))


def test_the_create_error_names_the_package_and_points_to_doctor(bin_dir):
    from hage.extensions.claude import adapter as claude
    from hage.extensions.omp import adapter as omp

    with pytest.raises(OperationUnavailable) as exc:
        ClaudeAdapter().probe()
    assert claude.ACP.fix.commands[0] in exc.value.reason
    assert "hage doctor" in exc.value.reason and "HAGE_CLAUDE_ACP" in exc.value.reason
    with pytest.raises(OperationUnavailable) as exc:
        OmpAdapter().probe()
    assert omp.OMP.fix.commands[0] in exc.value.reason
    with pytest.raises(OperationUnavailable) as exc:
        AgyAdapter().probe()
    assert "Install the Antigravity CLI" in exc.value.reason


async def test_doctor_exits_non_zero_when_a_required_feature_is_unavailable(bin_dir, home, capsys):
    for name in (*REQUIRED_BINARIES[1:], "npm"):
        script(bin_dir, name)
    assert await _main(["--home", str(home), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "without it, you cannot create or resume claude sessions" in out
    assert (
        "fix: install claude-agent-acp, or set HAGE_CLAUDE_ACP to its location\n          hage setup"
        in out
    )
    assert not (home / "daemon.sock").exists()


async def test_doctor_exits_non_zero_when_opencode_is_missing_and_names_the_install(
    bin_dir, home, capsys
):
    for name in REQUIRED_BINARIES:
        if name != "opencode":
            script(bin_dir, name)
    assert await _main(["--home", str(home), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "without it, you cannot create or resume OpenCode sessions" in out
    assert "curl -fsSL https://opencode.ai/install | bash" in out


async def test_doctor_lists_features_by_group(bin_dir, home, capsys):
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    assert await _main(["--home", str(home), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out
    headers = [line for line in out.splitlines() if line and not line.startswith(" ")]
    assert headers[:5] == ["core", "claude", "omp", "pi", "agy"]


async def test_doctor_names_the_file_the_daemon_logs_to(bin_dir, home, capsys):
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    await _main(["--home", str(home), "doctor"])
    assert f"daemon log: {home / 'daemon.log'}" in capsys.readouterr().out


async def test_doctor_says_that_a_caller_hage_cannot_identify_counts_as_the_human(
    bin_dir, home, capsys
):
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    await _main(["--home", str(home), "doctor"])
    lines = capsys.readouterr().out.splitlines()
    row = next(i for i, line in enumerate(lines) if "an agent session" in line)
    assert lines[row].split()[0] == "ok"
    assert lines[row + 1].strip().startswith("gap: a caller hage cannot identify counts as")


def test_without_ps_an_agent_is_found_only_by_its_session_variable(bin_dir, home):
    ban = feature(preflight.diagnose(Paths(home)), "agent-grant-check")
    assert ban.state == "unavailable" and unmet(ban, "ps")
    assert "session variable" in ban.feature.impact


async def test_a_daemon_without_claude_agent_acp_starts_serves_and_says_why(bin_dir, paths, caplog):
    adapters = {"fake": FakeAdapter(), "claude": ClaudeAdapter()}
    with caplog.at_level(logging.WARNING, logger="hage.daemon"):
        async with running_daemon(paths, FakeAdapter(), adapters=adapters):
            listed = await call(paths, "session.list")
    assert "sessions" in listed
    warning = " ".join(r.getMessage() for r in caplog.records)
    assert "@agentclientprotocol/claude-agent-acp" in warning


def test_codex_queue_requires_the_measured_codex_version(bin_dir, home):
    script(bin_dir, "codex", 'echo "codex-cli 0.163.0"')
    old = feature(preflight.diagnose(Paths(home)), "codex-queue")
    script(bin_dir, "codex", 'echo "codex-cli 0.164.0"')
    supported = feature(preflight.diagnose(Paths(home)), "codex-queue")
    assert old.state == "unavailable" and unmet(old, "codex").state == "too old"
    assert supported.state == "available"


def _catalog(models: int) -> dict:
    return {
        "source": "codex model/list",
        "efforts": [],
        "models": [{"id": f"m{i}", "label": f"m{i}"} for i in range(models)],
    }


async def _doctor_models(bin_dir, home, capsys) -> list[str]:
    for name in REQUIRED_BINARIES:
        if not (bin_dir / name).exists():
            script(bin_dir, name)
    await _main(["--home", str(home), "doctor"])
    lines = capsys.readouterr().out.splitlines()
    start = lines.index("models")
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith(" ")), None)
    return [line.strip() for line in lines[start + 1 : end]]


async def test_doctor_says_how_many_models_hage_knows_and_how_old_they_are(bin_dir, home, capsys):
    from hage.store import Store

    store = Store.open(Paths(home).db)
    store.save_model_catalog("codex", _catalog(40), time.time() - 2 * 3600)
    store.close()
    lines = await _doctor_models(bin_dir, home, capsys)
    assert "ok    models known for codex: 40, refreshed 2h ago" in lines


async def test_doctor_has_one_models_line_for_each_agent_that_is_on(bin_dir, home, capsys):
    lines = await _doctor_models(bin_dir, home, capsys)
    agents = [line.split("models known for ")[1].split(":")[0] for line in lines if "for " in line]
    assert agents == ["claude", "omp", "pi", "agy", "codex", "cursor", "opencode"]
    claude = next(line for line in lines if "for claude:" in line)
    assert "it fills from driven sessions" in claude


async def test_doctor_shows_the_last_refresh_error_with_its_time(bin_dir, home, capsys):
    from hage.store import Store

    store = Store.open(Paths(home).db)
    store.save_model_catalog("codex", _catalog(3), time.time() - 3 * 86400)
    store.model_catalog_failed("codex", "codex exited 1", time.time() - 5 * 60)
    store.close()
    lines = await _doctor_models(bin_dir, home, capsys)
    row = next(i for i, line in enumerate(lines) if "for codex:" in line)
    assert lines[row].startswith("warn") and "3, refreshed 3d ago" in lines[row]
    assert lines[row + 1] == "last refresh failed 5m ago: codex exited 1"


async def test_doctor_starts_no_refresh_and_writes_no_store(bin_dir, home, capsys):
    log = home / "codex.log"
    script(bin_dir, "codex", f'echo "$@" >> {log}; echo "codex-cli 0.164.0"')
    lines = await _doctor_models(bin_dir, home, capsys)
    assert not (Paths(home).db).exists()
    assert "app-server" not in (log.read_text() if log.exists() else "")
    assert any("for codex:" in line for line in lines)


async def test_doctor_problems_lists_no_ok_row(bin_dir, home, capsys):
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    assert await _main(["--home", str(home), "doctor", "--problems"]) == 0
    out = capsys.readouterr().out
    assert "warn" in out and "models" not in out
    assert not [line for line in out.splitlines() if line.split()[:1] == ["ok"]]


async def test_doctor_problems_says_all_checks_pass_when_no_row_is_a_problem(
    home, capsys, monkeypatch
):
    features = [preflight.Diagnosed(f, "available") for f in preflight.CORE]
    diagnosis = preflight.Diagnosis(found={}, features=features)
    monkeypatch.setattr(preflight, "diagnose", lambda paths, adapters=None, running=(): diagnosis)
    assert await _main(["--home", str(home), "doctor", "--problems"]) == 0
    assert capsys.readouterr().out.strip() == "all checks pass"


@pytest.mark.parametrize(
    ("version", "state"),
    [("0.6.20", "ok"), ("0.6.19", "too old"), ("0.6.21", "broken")],
)
def test_toad_is_checked_against_its_pin(bin_dir, home, version, state):
    script(bin_dir, "toad", f'echo "toad {version}"')
    pin = feature(preflight.diagnose(Paths(home)), "toad-pin")
    assert pin.feature.level == "optional" and pin.feature.group == "toad"
    if state == "ok":
        assert pin.state == "available"
    else:
        assert pin.state == "unavailable" and unmet(pin, "toad").state == state
        assert "0.6.20" in unmet(pin, "toad").reason


def test_a_missing_toad_is_reported_once_by_the_pin_feature(bin_dir, home):
    pin = feature(preflight.diagnose(Paths(home)), "toad-pin")
    assert pin.state == "unavailable" and unmet(pin, "toad").state == "missing"


def npm_pi_acp(bin_dir: Path, root: Path, version: str | None) -> Path:
    """What `npm i -g pi-acp` leaves: a symlink on PATH to a file in the package."""
    entry = root / "lib" / "node_modules" / "pi-acp" / "dist" / "index.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("#!/bin/sh\n")
    entry.chmod(entry.stat().st_mode | stat.S_IXUSR)
    if version is not None:
        manifest = entry.parents[1] / "package.json"
        manifest.write_text(json.dumps({"name": "pi-acp", "version": version}))
    link = bin_dir / "pi-acp"
    link.symlink_to(entry)
    return link


@pytest.mark.parametrize(
    ("version", "state"),
    [("0.0.34", "ok"), ("0.0.33", "too old"), ("0.0.35", "broken")],
)
def test_pi_acp_is_checked_against_its_pin(bin_dir, home, tmp_path, version, state):
    npm_pi_acp(bin_dir, tmp_path, version)
    pin = feature(preflight.diagnose(Paths(home)), "pi-acp-pin")
    assert pin.feature.level == "optional" and pin.feature.group == "pi"
    if state == "ok":
        assert pin.state == "available"
    else:
        assert pin.state == "unavailable" and unmet(pin, "pi-acp").state == state
        assert "0.0.34" in unmet(pin, "pi-acp").reason


def test_a_pi_acp_whose_version_cannot_be_read_is_unknown(bin_dir, home, tmp_path):
    npm_pi_acp(bin_dir, tmp_path, None)
    pin = feature(preflight.diagnose(Paths(home)), "pi-acp-pin")
    assert pin.state == "unknown"
    assert unmet(pin, "pi-acp").reason == "could not read its version; 0.0.34 is needed"


def test_a_claude_hook_that_lost_an_observed_event_is_partial(bin_dir, home, tmp_path):
    claude_hook.install(home, home / "d.sock")
    diagnosis = preflight.diagnose(Paths(home))
    assert feature(diagnosis, "claude-dialog-answers").state == "available"
    settings = tmp_path / "settings.json"
    data = json.loads(settings.read_text())
    data["hooks"].pop("PreToolUse")
    settings.write_text(json.dumps(data))
    partial = feature(preflight.diagnose(Paths(home)), "claude-dialog-answers")
    assert partial.state == "unavailable" and partial.feature.level == "optional"
    dialog = unmet(partial, "claude-dialog")
    assert dialog.state == "too old" and dialog.reason.startswith("PARTIAL")
    assert dialog.check.fix.commands == ("hage hook install --agent claude",)


def test_a_claude_shim_from_before_the_cursor_guard_is_flagged_with_the_reinstall_fix(
    bin_dir, home
):
    claude_hook.install(home, home / "d.sock")
    assert preflight.diagnose(Paths(home)).found["claude-hook"].state == "ok"
    claude_hook.shim_path(home).write_text("# an older shim\n")
    row = preflight.diagnose(Paths(home)).found["claude-hook"]
    assert (row.state, row.reason) == ("too old", "hage's shim is out of date; reinstall")
    assert unmet(
        feature(preflight.diagnose(Paths(home)), "claude-asks"), "claude-hook"
    ).check.fix.commands == ("hage hook install --agent claude",)


def test_a_claude_hook_not_installed_is_not_applicable_to_dialog_answers(bin_dir, home):
    dialog = feature(preflight.diagnose(Paths(home)), "claude-dialog-answers")
    assert dialog.state == "not applicable"


HOUR = 3600
WATCH = ("/usr/bin/python3", "-m", "hage", "--home", "/h", "watch", "sid")
PROXY = ("/usr/bin/python3", "-m", "hage", "--home", "/h", "acp-proxy", "sid", "/cwd")
TOAD = ("/usr/bin/python3", "/x/bin/toad", "acp", "env", "PYTHONPATH=p", "-m", "hage", "acp-proxy")


@pytest.fixture
def code_changed_an_hour_ago(monkeypatch):
    monkeypatch.setattr(version_check, "code_changed_at", lambda: time.time() - HOUR)


def live(monkeypatch, *rows: tuple[int, float, tuple[str, ...]]) -> None:
    table = [discovery.Process(pid, 1, age, argv) for pid, age, argv in rows]
    monkeypatch.setattr(discovery, "table", lambda: table)


def watch_views(home: Path) -> tuple[preflight.Diagnosed, preflight.Unmet | None]:
    diagnosis = preflight.diagnose(Paths(home))
    current = feature(diagnosis, "watch-views-current")
    return current, (unmet(current, "watch-views") if current.unmet else None)


def test_a_watch_started_before_the_code_changed_is_old(
    bin_dir, home, monkeypatch, code_changed_an_hour_ago
):
    live(monkeypatch, (4321, 2 * HOUR, WATCH))
    current, old = watch_views(home)
    assert current.state == "unavailable" and current.feature.level == "optional"
    assert (old.state, old.check.fix.commands) == ("too old", ())
    assert "watch (pid 4321)" in old.reason and "close each old" in old.check.fix.text


def test_a_watch_started_after_the_code_changed_is_current(
    bin_dir, home, monkeypatch, code_changed_an_hour_ago
):
    live(monkeypatch, (4321, 60, WATCH), (4322, 60, PROXY))
    current, _ = watch_views(home)
    assert current.state == "available"
    assert preflight.diagnose(Paths(home)).found["watch-views"].found == "2 running"


def test_toad_is_not_a_view_its_proxy_is(bin_dir, home, monkeypatch, code_changed_an_hour_ago):
    live(monkeypatch, (10, 2 * HOUR, TOAD), (11, 2 * HOUR, PROXY))
    found = preflight.diagnose(Paths(home)).found["watch-views"]
    assert found.found == "1 running" and "acp-proxy (pid 11)" in found.reason
    assert "toad" not in found.reason


@pytest.mark.parametrize(
    "argv",
    [("vim", "/x/hage"), ("/x/bin/hage", "daemon"), ("python3", "/x/hage.py", "watch")],
)
def test_a_process_that_only_names_hage_is_no_view(bin_dir, home, monkeypatch, argv):
    live(monkeypatch, (10, 2 * HOUR, argv))
    assert preflight.diagnose(Paths(home)).found["watch-views"].found == "none running"


def test_a_watch_run_by_the_console_script_is_a_view(bin_dir, home, monkeypatch):
    monkeypatch.setattr(version_check, "code_changed_at", lambda: time.time() - HOUR)
    live(monkeypatch, (10, 2 * HOUR, ("/x/bin/hage", "--home", "/h", "watch", "sid")))
    assert watch_views(home)[0].state == "unavailable"


def test_a_watch_run_by_macos_python_app_is_a_view(bin_dir, home, monkeypatch):
    monkeypatch.setattr(version_check, "code_changed_at", lambda: time.time() - HOUR)
    framework = "/opt/python/Python.app/Contents/MacOS/Python"
    live(monkeypatch, (10, 2 * HOUR, (framework, "-m", "hage", "watch", "sid")))
    assert watch_views(home)[0].state == "unavailable"


def test_watch_views_say_unknown_when_ps_or_the_code_time_cannot_be_read(
    bin_dir, home, monkeypatch
):
    monkeypatch.setattr(discovery, "table", lambda: None)
    assert preflight.diagnose(Paths(home)).found["watch-views"].state == "unknown"
    live(monkeypatch, (4321, 2 * HOUR, WATCH))
    monkeypatch.setattr(version_check, "code_changed_at", lambda: None)
    assert preflight.diagnose(Paths(home)).found["watch-views"].state == "unknown"


def test_a_uv_older_than_0_9_13_or_missing_is_what_hage_update_lacks(bin_dir, home):
    update = feature(preflight.diagnose(Paths(home)), "hage-update")
    assert update.state == "unavailable" and unmet(update, "uv").state == "missing"
    script(bin_dir, "uv", 'echo "uv 0.9.12 (abc 2026-01-01)"')
    update = feature(preflight.diagnose(Paths(home)), "hage-update")
    assert unmet(update, "uv").state == "too old"
    script(bin_dir, "uv", 'echo "uv 0.9.13 (abc 2026-01-01)"')
    assert feature(preflight.diagnose(Paths(home)), "hage-update").state == "available"


def test_git_is_needed_only_by_a_source_install(bin_dir, home, monkeypatch):
    release = InstallChannel("release", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: release)
    assert feature(preflight.diagnose(Paths(home)), "source-update").state == "not applicable"
    source = InstallChannel("source", "0.1.0", checkout=home, branch="main", commit="abc1234")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: source)
    diagnosis = preflight.diagnose(Paths(home))
    assert unmet(feature(diagnosis, "source-update"), "git").state == "missing"


@pytest.mark.parametrize(
    ("system", "apt", "expected"),
    [
        ("darwin", False, ("xcode-select --install",)),
        ("linux", True, ("sudo apt install git",)),
        ("linux", False, ()),
    ],
)
def test_os_install_is_the_one_command_of_the_platform(system, apt, expected):
    assert preflight.os_install("git", system, apt) == expected


@pytest.mark.parametrize("check_id", ["python3", "git"])
def test_the_python3_and_git_fixes_carry_the_os_install_command(check_id):
    check = next(c for c in preflight.CHECKS if c.id == check_id)

    assert check.fix.commands == preflight.os_install(check_id)


def command_line_tools(tmp_path, name) -> str:
    developer = tmp_path / "CommandLineTools"
    (developer / "usr" / "bin").mkdir(parents=True)
    script(developer / "usr" / "bin", name, "")
    return f'echo "{developer}"'


def stub_found(bin_dir, home, monkeypatch, tmp_path, name, xcode_select):
    marker = tmp_path / "stub-ran"
    script(bin_dir, name, f"echo ran > {marker}")
    script(bin_dir, "xcode-select", xcode_select)
    monkeypatch.setattr(preflight, "_XCODE_STUBS", bin_dir)
    source = InstallChannel("source", "0.1.0", checkout=home, branch="main", commit="abc1234")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: source)
    return preflight.diagnose(Paths(home)).found[name], marker


@pytest.mark.parametrize("name", ["python3", "git"])
def test_a_macos_stub_without_command_line_tools_is_missing_and_never_run(
    bin_dir, home, monkeypatch, tmp_path, name
):
    found, marker = stub_found(bin_dir, home, monkeypatch, tmp_path, name, "exit 2")

    assert found.state == "missing"
    assert "command-line tools" in found.reason
    assert not marker.exists()


@pytest.mark.parametrize("name", ["python3", "git"])
def test_a_macos_stub_with_command_line_tools_is_ok(bin_dir, home, monkeypatch, tmp_path, name):
    tools = command_line_tools(tmp_path, name)

    found, _ = stub_found(bin_dir, home, monkeypatch, tmp_path, name, tools)

    assert found.state == "ok"


def test_npm_is_needed_only_where_npm_installed_pi_acp(bin_dir, home, tmp_path):
    upgrade = feature(preflight.diagnose(Paths(home)), "pi-acp-upgrade")
    assert upgrade.state == "not applicable"
    npm_pi_acp(bin_dir, tmp_path, "0.0.33")
    upgrade = feature(preflight.diagnose(Paths(home)), "pi-acp-upgrade")
    assert upgrade.state == "unavailable" and unmet(upgrade, "npm").state == "missing"
    script(bin_dir, "npm", 'echo "10.9.0"')
    assert feature(preflight.diagnose(Paths(home)), "pi-acp-upgrade").state == "available"


def test_a_store_from_a_newer_hage_stops_the_daemon_and_doctor_says_why(bin_dir, home):
    assert feature(preflight.diagnose(Paths(home)), "store-version").state == "available"
    conn = sqlite3.connect(Paths(home).db)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()
    store = feature(preflight.diagnose(Paths(home)), "store-version")
    assert store.state == "unavailable" and store.feature.level == "required"
    assert f"version {SCHEMA_VERSION + 1}" in unmet(store, "store").reason
    assert "Install a newer hage" in unmet(store, "store").reason


@pytest.mark.parametrize(
    ("agent", "argv", "agent_hook"),
    [("omp", ("bun", "/x/bin/omp", "acp"), omp_hook), ("pi", ("node", "/x/bin/pi"), pi_hook)],
)
def test_an_agent_process_older_than_its_extension_is_too_old(
    bin_dir, home, tmp_path, monkeypatch, agent, argv, agent_hook
):
    folder = tmp_path / "extensions"
    folder.mkdir()
    monkeypatch.setenv(agent_hook.EXTENSIONS_ENV, str(folder))
    extension = agent_hook.HOOK.path(home)
    extension.write_text("// hage")
    changed = time.time() - HOUR
    os.utime(extension, (changed, changed))
    live(monkeypatch, (10, 2 * HOUR, argv), (11, 60, argv))

    current = feature(preflight.diagnose(Paths(home)), f"{agent}-extension-current")
    assert current.state == "unavailable"
    reason = unmet(current, f"{agent}-extension-loaded").reason
    assert "pid 10" in reason and "pid 11" not in reason


def test_the_install_row_is_ok_for_a_release_and_for_a_clean_main(bin_dir, home, monkeypatch):
    release = InstallChannel("release", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: release)
    assert feature(preflight.diagnose(Paths(home)), "hage-install").state == "available"
    clean = InstallChannel("source", "0.1.0", checkout=home, branch="main", commit="abc1234")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: clean)
    assert feature(preflight.diagnose(Paths(home)), "hage-install").state == "available"


def test_a_dirty_or_off_main_checkout_warns_that_update_will_not_pull_it(
    bin_dir, home, monkeypatch
):
    dirty = InstallChannel(
        "source", "0.1.0", checkout=home, branch="main", commit="abc1234", dirty=True
    )
    monkeypatch.setattr(preflight.install, "install_channel", lambda: dirty)
    install_row = unmet(feature(preflight.diagnose(Paths(home)), "hage-install"), "install")
    assert install_row.state == "broken"
    assert install_row.reason == (
        "hage update will not pull this checkout: the checkout has tracked changes"
    )
    assert install_row.found.found == "0.1.0 (source, main@abc1234, dirty)"
    off_main = InstallChannel("source", "0.1.0", checkout=home, branch="feature", commit="abc1234")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: off_main)
    assert feature(preflight.diagnose(Paths(home)), "hage-install").state == "unavailable"


def test_an_unmanaged_copy_warns_that_hage_update_cannot_update_it(bin_dir, home, monkeypatch):
    unmanaged = InstallChannel("unmanaged", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: unmanaged)
    diagnosed = feature(preflight.diagnose(Paths(home)), "hage-install")
    assert diagnosed.state == "unavailable"
    assert diagnosed.feature.level == "optional"
    assert unmet(diagnosed, "install").reason == (
        "hage was not installed by uv, so `hage update` cannot update it"
    )


INSTALL_SH = "curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh"


def test_the_install_row_names_its_label_when_ok(bin_dir, home, monkeypatch):
    release = InstallChannel("release", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: release)
    shown = feature(preflight.diagnose(Paths(home)), "hage-install")
    assert shown.state == "available"
    assert [(m.check.id, m.found.found) for m in shown.met] == [("install", "0.1.0 (release)")]


async def test_doctor_prints_the_install_label_on_the_ok_line(bin_dir, home, monkeypatch, capsys):
    release = InstallChannel("release", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: release)
    await _main(["--home", str(home), "doctor"])
    assert "install: ok; looked for the install channel, found 0.1.0 (release)" in (
        capsys.readouterr().out
    )


def _ok_feature_lines(show_found: bool, home: Path) -> list[str]:
    from hage.agent_api import Fix, Found, needs
    from hage.cli import _feature_lines

    check = preflight.Check(
        "probe-check",
        "file",
        Fix("nothing to fix"),
        lambda _: Found("ok", "a probed thing", "v1", reason="tested v1"),
    )
    feature = preflight.Feature(
        "probe-feature",
        "Probe feature",
        "optional",
        "core",
        "the probe",
        (needs("probe-check"),),
        show_found=show_found,
    )
    diagnosed = preflight.diagnose_feature(Paths(home), [check], feature)
    return _feature_lines(diagnosed, 20, Paths(home))


def test_an_ok_check_of_a_show_found_feature_prints_its_found_and_reason(home):
    lines = _ok_feature_lines(True, home)
    assert any(
        "probe-check: ok (tested v1); looked for a probed thing, found v1" in line for line in lines
    )


def test_an_ok_check_of_a_feature_without_show_found_prints_nothing_of_what_it_found(home):
    lines = _ok_feature_lines(False, home)
    assert not any("probe-check" in line for line in lines)


def test_an_unmanaged_copy_is_fixed_by_the_install_sh_one_liner(bin_dir, home, monkeypatch):
    unmanaged = InstallChannel("unmanaged", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: unmanaged)
    fix = unmet(feature(preflight.diagnose(Paths(home)), "hage-install"), "install").check.fix
    assert INSTALL_SH in fix.text


def web_plist(folder: Path, python: str = sys.executable) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    body = {"Label": "com.hage.web", "ProgramArguments": [python, "-m", "hage", "web"]}
    (folder / "com.hage.web.plist").write_bytes(plistlib.dumps(body))


def test_the_web_launch_agent_is_not_applicable_without_a_plist(home, fake_launch_agent):
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "not applicable"
    assert fake_launch_agent.calls() == []


def test_the_web_launch_agent_is_not_broken_after_a_deliberate_hage_web_stop(
    home, fake_launch_agent
):
    web_plist(fake_launch_agent.folder)
    Paths(home).web_stopped_marker.write_text("{}")
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "not applicable"
    assert "hage web stop" in found.reason
    assert "hage web start" in found.reason
    assert fake_launch_agent.calls() == []


def test_the_web_launch_agent_is_ok_when_launchd_loads_it_and_it_runs_this_hage(
    home, fake_launch_agent
):
    web_plist(fake_launch_agent.folder)
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "ok"
    assert fake_launch_agent.calls() == [f"print gui/{os.getuid()}/com.hage.web"]


def test_the_web_launch_agent_is_broken_when_launchd_does_not_load_it(home, fake_launch_agent):
    web_plist(fake_launch_agent.folder)
    fake_launch_agent.exit(launch_agent.NOT_LOADED)
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "broken"
    assert "not loaded" in found.reason


def test_the_web_launch_agent_names_the_python_it_runs_when_that_is_another_hage(
    home, fake_launch_agent
):
    web_plist(fake_launch_agent.folder, python="/old/venv/bin/python")
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "broken"
    assert "/old/venv/bin/python" in found.reason


def test_the_web_launch_agent_of_the_default_home_is_not_applicable_to_another_home(
    home, fake_launch_agent, monkeypatch
):
    monkeypatch.setattr(launch_agent, "serves", is_default_home)
    web_plist(fake_launch_agent.folder)
    found = preflight._web_launch_agent(Paths(home))
    assert found.state == "not applicable"
    assert found.reason == "a LaunchAgent serves the default home only"
    assert fake_launch_agent.calls() == []


def test_the_web_launch_agent_feature_is_optional_and_off_until_a_plist_exists(
    bin_dir, home, monkeypatch, fake_launch_agent
):
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    diagnosed = feature(preflight.diagnose(Paths(home)), "web-launch-agent")
    assert diagnosed.feature.level == "optional"
    assert diagnosed.state == "not applicable"


def _source_checkout(tmp_path: Path, monkeypatch) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "pyproject.toml").write_text('[project]\ndependencies = ["websockets>=17.2"]\n')
    channel = InstallChannel("source", "0.1.0", checkout=app, branch="main", commit="abc1234")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: channel)
    monkeypatch.setattr(dependencies, "installed_versions", lambda: {})
    monkeypatch.setattr(dependencies, "receipt_extras", lambda: ())


def test_a_checkout_dependency_the_tool_venv_lacks_is_fixed_by_hage_update(
    bin_dir, home, tmp_path, monkeypatch
):
    _source_checkout(tmp_path, monkeypatch)
    diagnosed = feature(preflight.diagnose(Paths(home)), "source-dependencies")
    assert diagnosed.state == "unavailable"
    missing = unmet(diagnosed, "dependencies")
    assert missing.reason == "websockets missing"
    assert missing.check.fix.commands == ("hage update",)


async def test_doctor_names_the_missing_checkout_dependency(
    bin_dir, home, tmp_path, monkeypatch, capsys
):
    _source_checkout(tmp_path, monkeypatch)
    await _main(["--home", str(home), "doctor"])
    assert "websockets missing" in capsys.readouterr().out


def test_a_release_install_is_not_applicable_to_the_checkout_dependencies(
    bin_dir, home, monkeypatch
):
    release = InstallChannel("release", "0.1.0")
    monkeypatch.setattr(preflight.install, "install_channel", lambda: release)
    diagnosed = feature(preflight.diagnose(Paths(home)), "source-dependencies")
    assert diagnosed.state == "not applicable"


def test_a_daemon_stopped_on_purpose_is_a_problem_that_names_the_start(home):
    from hage import control

    paths = Paths(home)
    assert feature(preflight.diagnose(paths), "daemon-stopped").state == "not applicable"

    control.mark_stopped(paths, None)
    diagnosed = feature(preflight.diagnose(paths), "daemon-stopped")
    assert diagnosed.state == "unavailable"
    assert "hage daemon start" in unmet(diagnosed, "daemon-stopped").check.fix.commands[0]


def _tested_with(monkeypatch, tmp_path, **tested: tuple[str | None, str | None]) -> None:
    """Each named agent gets this tested-with version; an agent not named has none."""
    for agent, (version, date) in tested.items():
        (tmp_path / f"{agent}.json").write_text(
            json.dumps({"check": agent, "version": version, "date": date})
        )
    monkeypatch.setattr(
        "hage.adapters.base.tested_file",
        lambda adapter: tmp_path / f"{type(adapter).__name__.removesuffix('Adapter').lower()}.json",
    )


async def _doctor_out(home, capsys, *args: str) -> tuple[int, str]:
    code = await _main(["--home", str(home), "doctor", *args])
    return code, capsys.readouterr().out


def _installed_pi(bin_dir, version: str) -> None:
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    script(bin_dir, "pi", f'echo "pi/{version}"')


async def test_doctor_warns_when_an_agent_is_newer_than_its_tested_version(
    bin_dir, home, capsys, monkeypatch, tmp_path
):
    _installed_pi(bin_dir, "99.0.0")
    _tested_with(monkeypatch, tmp_path, pi=("1.1.0", "2026-12-19"))
    code, out = await _doctor_out(home, capsys)
    assert code == 0
    assert "tested versions" in out
    assert "warn  pi: 99.0.0 is newer than 1.1.0, tested 2026-12-19" in out
    assert "fix: it works, but hage was not tested with this version" in out
    assert "FAIL" not in out and "unavailable" not in out


async def test_doctor_problems_shows_the_newer_than_tested_warning_and_keeps_the_exit_code(
    bin_dir, home, capsys, monkeypatch, tmp_path
):
    _installed_pi(bin_dir, "99.0.0")
    _tested_with(monkeypatch, tmp_path, pi=("1.1.0", "2026-12-19"))
    code, out = await _doctor_out(home, capsys, "--problems")
    assert code == 0
    assert "all checks pass" not in out
    assert "warn  pi: 99.0.0 is newer than 1.1.0, tested 2026-12-19" in out
    assert not [line for line in out.splitlines() if line.split()[:1] == ["ok"]]


@pytest.mark.parametrize(
    ("installed", "said"),
    [("1.1.0", "is the same as"), ("1.0.9", "is older than")],
)
async def test_doctor_does_not_warn_for_an_agent_at_or_below_its_tested_version(
    bin_dir, home, capsys, monkeypatch, tmp_path, installed, said
):
    _installed_pi(bin_dir, installed)
    _tested_with(monkeypatch, tmp_path, pi=("1.1.0", "2026-12-19"))
    code, out = await _doctor_out(home, capsys)
    assert code == 0
    assert f"ok    pi: {installed} {said} 1.1.0, tested 2026-12-19" in out
    assert "newer than" not in out
    _, problems = await _doctor_out(home, capsys, "--problems")
    assert "pi:" not in problems


async def test_doctor_says_when_an_agent_version_cannot_be_read(
    bin_dir, home, capsys, monkeypatch, tmp_path
):
    _installed_pi(bin_dir, "1.1.0")
    script(bin_dir, "omp", 'echo "omp build abc"')
    _tested_with(monkeypatch, tmp_path, omp=("17.4.0", "2026-12-19"))
    code, out = await _doctor_out(home, capsys)
    assert code == 0
    assert "--    omp: could not read its version; tested with 17.4.0 (2026-12-19)" in out
    assert "newer than" not in out
    _, problems = await _doctor_out(home, capsys, "--problems")
    assert "omp:" not in problems


async def test_doctor_says_when_an_agent_has_no_tested_version(
    bin_dir, home, capsys, monkeypatch, tmp_path
):
    _installed_pi(bin_dir, "99.0.0")
    _tested_with(monkeypatch, tmp_path, pi=(None, None))
    code, out = await _doctor_out(home, capsys)
    assert code == 0
    assert "--    pi: 99.0.0; not tested yet" in out
    assert "newer than" not in out
    _, problems = await _doctor_out(home, capsys, "--problems")
    assert "pi:" not in problems


async def test_doctor_says_nothing_of_the_tested_version_of_an_agent_that_is_not_installed(
    bin_dir, home, capsys, monkeypatch, tmp_path
):
    for name in REQUIRED_BINARIES:
        if name != "pi":
            script(bin_dir, name)
    _tested_with(monkeypatch, tmp_path, pi=("1.1.0", "2026-12-19"))
    _, out = await _doctor_out(home, capsys)
    assert "tested versions" not in out


def test_a_hook_state_with_no_kind_names_its_file_a_shim():
    state = {"installed": True, "shimPresent": False, "settings": "/s.json", "shim": "/s.py"}
    assert preflight._hook(state).reason == "the shim /s.py is missing"


def test_format_marker_warns_on_a_mismatch_or_no_marker_and_is_ok_on_the_tested_value():
    from hage.agent_api import format_marker, version_in

    ok = format_marker("version of the newest record", "3", "3", True)
    assert (ok.state, ok.found, ok.reason) == ("ok", "3", "tested 3")
    other = format_marker("version of the newest record", "4", "3", False)
    assert (other.state, other.found, other.reason) == ("unknown", "4", "found 4, tested 3")
    none = format_marker("version of the newest record", None, "3", True)
    assert (none.state, none.found, none.reason) == (
        "unknown",
        "no marker",
        "found no marker, tested 3",
    )
    assert version_in("2.1.300", "2.1.293", "2.1.311")
    assert version_in("2.1.311", "2.1.293", "2.1.311")
    assert not version_in("2.2.0", "2.1.293", "2.1.311")
    assert not version_in(None, "2.1.293", "2.1.311")


def test_newest_file_is_the_glob_match_with_the_latest_mtime(tmp_path):
    from hage.agent_api import newest_file

    older = tmp_path / "rollout-z.jsonl"
    newer = tmp_path / "rollout-a.jsonl"
    older.write_text("x")
    newer.write_text("x")
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))
    assert newest_file([str(tmp_path / "rollout-*.jsonl")]) == str(newer)
    assert newest_file([str(tmp_path / "none-*.jsonl")]) is None


def test_newest_file_expands_the_home_and_reads_every_pattern(tmp_path, monkeypatch):
    from hage.agent_api import newest_file

    monkeypatch.setenv("HOME", str(tmp_path))
    nested = tmp_path / "sessions" / "a.jsonl"
    nested.parent.mkdir()
    nested.write_text("x")
    logged = tmp_path / "b.log"
    logged.write_text("x")
    os.utime(nested, (1000, 1000))
    os.utime(logged, (2000, 2000))
    assert newest_file(["~/sessions/*.jsonl", str(tmp_path / "*.log")]) == str(logged)


def test_first_json_record_is_the_first_non_empty_line_when_it_is_an_object(tmp_path):
    from hage.agent_api import first_json_record

    path = tmp_path / "t.jsonl"
    path.write_text('\n{"type": "session"}\n{"x": 1}\n')
    assert first_json_record(str(path)) == {"type": "session"}
    path.write_text("[1, 2]\n")
    assert first_json_record(str(path)) is None
    path.write_text("not json\n")
    assert first_json_record(str(path)) is None
    assert first_json_record(str(tmp_path / "missing.jsonl")) is None


def test_model_check_uses_the_selected_provider(bin_dir, home, monkeypatch):
    monkeypatch.setenv("HAGE_INFERENCE", "on")
    monkeypatch.setenv("HAGE_INFERENCE_PROVIDER", "codex")
    monkeypatch.setenv("HAGE_CODEX", "custom-codex")
    script(bin_dir, "claude")
    missing = preflight.diagnose(Paths(home)).found["model"]
    assert missing.state == "missing" and "Codex" in missing.fix.text
    script(bin_dir, "custom-codex")
    assert preflight.diagnose(Paths(home)).found["model"].state == "ok"
