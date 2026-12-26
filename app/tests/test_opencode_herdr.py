"""OpenCode in a Herdr pane: a new session starts there. Measured on OpenCode 2.6.6 and
Herdr 0.9.3 (`docs/research/opencode-herdr.md`)."""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from waits import until_sync

from hage.agent_api import OperationUnavailable
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.extensions.opencode import adapter as opencode_adapter
from hage.extensions.opencode import session as opencode_session
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.session import new_session_id

OPENCODE_ID = re.compile(r"ses_[0-9a-f]{12}[0-9A-Za-z]{14}")
# The conftest fakes the module's reader in every test; these tests drive the real one.
login_shell_config_home = opencode_adapter.login_shell_config_home


@pytest.fixture
def adapter(tmp_path) -> OpencodeAdapter:
    return OpencodeAdapter(store=str(tmp_path / "opencode.db"))


def started(adapter, **kw):
    return adapter.pane_start(mode=kw.pop("mode", None), prompt=kw.pop("prompt", None), **kw)


def test_a_new_session_is_named_by_hage_in_the_form_opencode_uses(adapter):
    pane = started(adapter)
    assert OPENCODE_ID.fullmatch(pane.agent_session_id)
    assert pane.argv == ["opencode", "-s", pane.agent_session_id]
    assert started(adapter).agent_session_id != pane.agent_session_id


def test_the_id_prefix_is_the_inverted_millisecond_and_counter_cut_to_48_bits(monkeypatch):
    monkeypatch.setattr(opencode_session, "_counter", 4)
    # ~(1_700_000_000_000 * 0x1000 + 5) & (2**48 - 1), OpenCode's rule
    assert new_session_id(now_ms=1_700_000_000_000)[:16] == "ses_4301a97ffffa"


def test_two_ids_of_one_millisecond_sort_the_later_first(monkeypatch):
    monkeypatch.setattr(opencode_session, "_counter", 0)
    first = new_session_id(now_ms=1_700_000_000_000)
    second = new_session_id(now_ms=1_700_000_000_000)
    assert second < first


def test_no_mode_and_default_start_with_no_flag_and_record_default(adapter):
    for mode in (None, "default"):
        pane = started(adapter, mode=mode)
        assert pane.argv[:-1] == ["opencode", "-s"]
        assert pane.mode == "default"


@pytest.mark.parametrize("mode", ["auto", "bypassPermissions"])
def test_auto_and_bypass_start_with_the_auto_flag_and_record_auto(adapter, mode):
    pane = started(adapter, mode=mode)
    assert pane.argv == ["opencode", "--auto", "-s", pane.agent_session_id]
    assert pane.mode == "auto"


def test_plan_is_refused_in_a_pane(adapter):
    with pytest.raises(OperationUnavailable, match="plan"):
        started(adapter, mode="plan")


@pytest.mark.parametrize("config", [{"model": "a/b"}, {"effort": "high"}])
def test_a_pane_takes_no_model_or_effort(adapter, config):
    with pytest.raises(OperationUnavailable, match="model"):
        started(adapter, config=config)


def test_a_stated_but_empty_config_is_no_config(adapter):
    assert started(adapter, config={"model": ""}).argv[0] == "opencode"


def test_the_first_prompt_is_never_on_argv(adapter):
    pane = started(adapter, prompt="do the thing")
    assert "do the thing" not in pane.argv and "-p" not in pane.argv
    assert adapter.pane_prompt_on_argv is False


USER_ID = "ses_d6bc19000001AbCdEfGhIjKlMn"


@pytest.fixture
def ours(adapter) -> str:
    """A session of hage's own store."""
    adapter._where["ses_ours"] = str(adapter.home.store)
    return "ses_ours"


def test_a_session_of_the_users_store_resumes_in_default_mode_in_the_users_folders(adapter):
    pane = started(adapter, resume=USER_ID)
    assert pane.argv == ["opencode", "-s", USER_ID]
    assert (pane.mode, pane.env, pane.agent_session_id) == ("default", None, USER_ID)


def test_a_session_of_hages_store_resumes_standalone_with_only_hages_data_home(adapter, ours):
    pane = started(adapter, resume=ours)
    assert pane.argv == ["opencode", "--standalone", "-s", ours]
    assert pane.env == {"XDG_DATA_HOME": str(adapter.home.data)}
    assert (pane.mode, pane.agent_session_id) == ("default", ours)


@pytest.mark.parametrize("resume", [USER_ID, "ses_ours"])
@pytest.mark.parametrize("mode", ["auto", "bypassPermissions"])
def test_a_resume_states_auto_only_when_it_is_asked_for(adapter, ours, resume, mode):
    pane = started(adapter, resume=resume, mode=mode)
    assert "--auto" in pane.argv and pane.mode == "auto"
    for none in (None, "default"):
        pane = started(adapter, resume=resume, mode=none)
        assert "--auto" not in pane.argv and pane.mode == "default"


@pytest.mark.parametrize("resume", [USER_ID, "ses_ours"])
def test_a_resume_in_plan_is_refused(adapter, ours, resume):
    with pytest.raises(OperationUnavailable, match="plan"):
        started(adapter, resume=resume, mode="plan")


def test_a_resume_with_a_model_in_the_row_config_is_not_refused_and_puts_none_on_argv(adapter):
    pane = started(adapter, resume=USER_ID, config={"model": "a/b", "effort": "high"})
    assert pane.argv == ["opencode", "-s", USER_ID]


def test_the_resume_probe_of_the_agent_list_opens_no_store_but_hages(adapter, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "hage.extensions.opencode.adapter.holds_session",
        lambda path, session_id: opened.append(path) or False,
    )
    monkeypatch.setattr("hage.extensions.opencode.adapter.Store", None)
    assert Daemon._move_offer(adapter) is True
    assert opened == [str(adapter.home.store)]


def test_a_standalone_tui_ends_with_its_child_after_a_linger_that_covers_the_exit(adapter):
    assert 0.17 < adapter.resume_linger <= 1.0
    assert adapter.pane_views_shared_writer is True


@pytest.mark.parametrize(
    ("argv", "mode"),
    [
        (["opencode", "--auto", "-s", "ses_x"], "auto"),
        (["opencode", "--yolo"], "auto"),
        (["opencode", "--dangerously-skip-permissions", "-s", "ses_x"], "auto"),
        (["opencode", "-s", "ses_x"], "default"),
        (["opencode", "--standalone"], "default"),
        ([], "default"),
    ],
)
def test_a_terminal_states_auto_only_by_its_flag(adapter, argv, mode):
    assert adapter.terminal_mode(argv) == mode


def test_the_mode_a_pane_states_is_the_mode_a_terminal_keeps(adapter):
    for mode, kept in [("auto", "auto"), ("default", "default")]:
        assert adapter.terminal_mode(started(adapter, mode=mode).argv) == kept


async def test_a_new_pane_session_gets_the_prompt_typed_later_and_no_hage_env(paths, adapter):
    async with running_daemon(paths, adapter, adapters={"opencode": adapter}):
        made = await call(
            paths,
            "session.new",
            {"agent": "opencode", "cwd": "/w", "runsIn": "pane", "prompt": "hello there"},
        )
    pane = made["pane"]
    assert pane["prompt"] == "hello there"
    assert "hello there" not in pane["argv"]
    assert "env" not in pane
    assert OPENCODE_ID.fullmatch(made["agentSessionId"])
    assert pane["argv"] == ["opencode", "-s", made["agentSessionId"]]
    assert made["mode"] == "default"


async def test_a_pane_that_may_not_take_the_prompt_on_argv_gets_it_typed_later(paths):
    class Typed(FakeAdapter):
        pane_prompt_on_argv = False

    adapter = Typed()
    async with running_daemon(paths, adapter):
        made = await call(
            paths, "session.new", {"agent": "fake", "cwd": "/w", "runsIn": "pane", "prompt": "hi"}
        )
    assert made["pane"]["prompt"] == "hi"
    assert "hi" not in made["pane"]["argv"]


# -- doctor ------------------------------------------------------------------------------------


def completed(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def herdr_check(adapter):
    checks, _ = adapter.checks()
    return next(c for c in checks if c.id == "herdr-opencode-integration")


@pytest.fixture
def herdr(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/opt/herdr")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    def says(text: str) -> None:
        monkeypatch.setattr("subprocess.run", lambda *a, **k: completed(text))

    return says


def test_the_check_is_ok_when_herdr_lists_opencode_as_current(adapter, herdr):
    herdr("claude: current (v1)\nopencode: current (v13) (/h/.config/opencode/x.js)\n")
    assert herdr_check(adapter).probe(None).state == "ok"
    assert adapter.herdr_names_sessions() is True


def test_the_check_is_missing_when_the_integration_is_not_installed(adapter, herdr):
    herdr("opencode: not installed (/h/.config/opencode/x.js)\n")
    assert herdr_check(adapter).probe(None).state == "missing"
    assert adapter.herdr_names_sessions() is False


def test_the_check_is_broken_for_an_outdated_integration(adapter, herdr):
    herdr("opencode: outdated (v12 < v13) (/h/x.js)\n")
    found = herdr_check(adapter).probe(None)
    assert found.state == "broken" and "v12" in found.reason and "v13" in found.reason
    assert adapter.herdr_names_sessions() is False


def test_the_check_is_unknown_when_herdr_lists_no_opencode_row(adapter, herdr):
    herdr("claude: current (v1)\n")
    assert herdr_check(adapter).probe(None).state == "unknown"


def test_the_check_is_missing_without_herdr(adapter, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert herdr_check(adapter).probe(None).state == "missing"


def test_a_config_home_other_than_dot_config_warns_that_opencode_will_not_load_it(
    adapter, herdr, monkeypatch, tmp_path
):
    herdr("opencode: current (v13) (/h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    found = herdr_check(adapter).probe(None)
    assert found.state == "unknown"
    assert found.reason.startswith("warn:") and "XDG_CONFIG_HOME" in found.reason
    assert "hage's own environment" in found.reason
    assert adapter.herdr_names_sessions() is False


def test_a_missing_integration_under_a_custom_config_home_does_not_offer_the_plain_install(
    adapter, herdr, monkeypatch, tmp_path
):
    herdr("opencode: not installed (/h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    found = herdr_check(adapter).probe(None)
    assert found.state == "unknown"
    assert "hage's own environment" in found.reason
    assert str(tmp_path / "cfg" / "opencode" / "plugins") in found.reason


def test_an_outdated_integration_under_a_custom_config_home_does_not_offer_the_plain_reinstall(
    adapter, herdr, monkeypatch, tmp_path
):
    herdr("opencode: outdated (v12 < v13) (/h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    found = herdr_check(adapter).probe(None)
    assert found.state == "unknown"
    assert str(tmp_path / "cfg" / "opencode" / "plugins") in found.reason


def test_a_broken_integration_under_a_custom_config_home_keeps_herdrs_reason(
    adapter, herdr, monkeypatch, tmp_path
):
    herdr("opencode: error (cannot parse /h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    found = herdr_check(adapter).probe(None)
    assert found.state == "broken"
    assert found.reason == "error (cannot parse /h/.config/opencode/x.js)"


@pytest.mark.parametrize(
    ("status", "noted"),
    [("opencode: not installed (/h/x.js)\n", True), ("opencode: current (v13) (/h/x.js)\n", False)],
)
async def test_a_pane_start_says_when_herdr_will_not_name_its_session(
    paths, adapter, herdr, status, noted
):
    herdr(status)
    async with running_daemon(paths, adapter, adapters={"opencode": adapter}):
        made = await call(
            paths, "session.new", {"agent": "opencode", "cwd": "/w", "runsIn": "pane"}
        )
    assert ("hage doctor" in made.get("paneNote", "")) is noted


def test_a_custom_config_home_of_the_login_shell_warns_when_hage_has_none(
    adapter, herdr, monkeypatch
):
    herdr("opencode: current (v13) (/h/.config/opencode/x.js)\n")
    monkeypatch.setattr(opencode_adapter, "login_shell_config_home", lambda: "/c")
    found = herdr_check(adapter).probe(None)
    assert found.state == "unknown"
    # A login shell inherits hage's environment: the value may not come from the user's rc files.
    assert "XDG_CONFIG_HOME is /c as a login shell sees it" in found.reason
    assert "your login shell" not in found.reason
    assert adapter.herdr_names_sessions() is False


@pytest.fixture
def login_shell(tmp_path, monkeypatch):
    """A fake `$SHELL`: it runs `rc` as a login shell runs its rc files, then the command hage
    gives it. Each start adds its first argument to the returned file."""
    monkeypatch.setattr(opencode_adapter, "_shell_config_home", None)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    runs = tmp_path / "shell-runs"
    script = tmp_path / "fake-shell"

    def make(rc: str = "") -> Path:
        script.write_text(f'#!/bin/sh\necho "$1" >> {q(runs)}\n{rc}\nexec /bin/sh -c "$2"\n')
        script.chmod(0o755)
        monkeypatch.setenv("SHELL", str(script))
        return runs

    return make


def q(path: Path | str) -> str:
    return shlex.quote(str(path))


def runs_of(runs: Path) -> list[str]:
    return runs.read_text().splitlines() if runs.exists() else []


def gone(pid: int) -> bool:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_the_login_shell_value_is_read_away_from_the_terminal(login_shell, tmp_path):
    sid, stdin = tmp_path / "sid", tmp_path / "stdin"
    runs = login_shell(
        "echo motd\nexport XDG_CONFIG_HOME=/c\n"
        f"{q(sys.executable)} -c 'import os; print(os.getsid(0))' > {q(sid)}\necho $$ >> {q(sid)}\n"
        f"{q(sys.executable)} -c 'import os; print(os.path.samestat(os.fstat(0),"
        f" os.stat(os.devnull)))' > {q(stdin)}"
    )
    # A pipe stands in for the terminal on hage's own stdin.
    read, write = os.pipe()
    own = os.dup(0)
    os.dup2(read, 0)
    try:
        assert login_shell_config_home() == "/c"
    finally:
        os.dup2(own, 0)
        for fd in (own, read, write):
            os.close(fd)
    assert runs_of(runs) == ["-lic"]
    # Its own session: an interactive shell never takes the terminal `hage doctor` runs in.
    session, shell_pid = sid.read_text().split()
    assert session == shell_pid
    assert stdin.read_text().strip() == "True"


def test_the_rc_files_can_tell_that_hage_runs_them(login_shell, tmp_path):
    seen = tmp_path / "probe"
    login_shell(f'echo "${{HAGE_SHELL_PROBE-unset}}" > {q(seen)}')
    login_shell_config_home()
    assert seen.read_text().strip() == "1"
    assert "HAGE_SHELL_PROBE" not in os.environ


def test_a_daemon_that_the_rc_files_start_does_not_hold_up_the_value(
    login_shell, tmp_path, monkeypatch
):
    monkeypatch.setattr(opencode_adapter, "SHELL_TIMEOUT", 3.0)
    kid = tmp_path / "kid"
    # As ssh-agent: in its own session, it keeps the shell's stdout and stderr open.
    login_shell(
        f"{q(sys.executable)} -c 'import os, time; os.setsid(); time.sleep(15)' &\n"
        f"echo $! > {q(kid)}\nexport XDG_CONFIG_HOME=/c"
    )
    try:
        began = time.monotonic()
        assert login_shell_config_home() == "/c"
        assert time.monotonic() - began < 2
        assert list((tmp_path / "tmp").iterdir()) == []
    finally:
        os.kill(int(kid.read_text()), signal.SIGKILL)


def test_a_login_shell_that_times_out_is_killed_with_all_it_started(
    login_shell, tmp_path, monkeypatch
):
    monkeypatch.setattr(opencode_adapter, "SHELL_TIMEOUT", 0.5)
    kid = tmp_path / "kid"
    # A slow start under load: the timeout must not run while the shell is still starting.
    login_shell(f"sleep 1\nsleep 30 &\necho $! > {q(kid)}\nwait")
    real_popen = subprocess.Popen

    class ClockStartsWithKid(real_popen):
        def wait(self, timeout=None):
            if timeout is not None:
                with contextlib.suppress(pytest.fail.Exception):
                    until_sync(lambda: kid.exists() and kid.read_text().endswith("\n"), 10, "kid")
            return super().wait(timeout=timeout)

    monkeypatch.setattr(subprocess, "Popen", ClockStartsWithKid)
    assert login_shell_config_home() is None
    assert gone(int(kid.read_text()))
    assert list((tmp_path / "tmp").iterdir()) == []


def test_the_login_shell_is_asked_once(login_shell):
    runs = login_shell()
    assert login_shell_config_home() == login_shell_config_home() == ""
    assert len(runs_of(runs)) == 1


def test_two_callers_at_once_start_one_login_shell(login_shell):
    runs = login_shell("sleep 0.5\nexport XDG_CONFIG_HOME=/c")
    both = threading.Barrier(2)

    def ask(_):
        both.wait()
        return login_shell_config_home()

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(ask, range(2))) == ["/c", "/c"]
    assert len(runs_of(runs)) == 1


def test_two_callers_at_once_share_one_login_shell_that_did_not_answer(login_shell, monkeypatch):
    # Long enough that the second caller is waiting before the first read ends, under load too.
    monkeypatch.setattr(opencode_adapter, "SHELL_TIMEOUT", 2.0)
    runs = login_shell("sleep 10")
    both = threading.Barrier(2)

    def ask(_):
        both.wait()
        return login_shell_config_home()

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(ask, range(2))) == [None, None]
    assert len(runs_of(runs)) == 1


def test_a_login_shell_that_did_not_answer_is_asked_again(login_shell, tmp_path):
    once = tmp_path / "once"
    runs = login_shell(
        f"[ -f {q(once)} ] || {{ touch {q(once)}; exit 0; }}\nexport XDG_CONFIG_HOME=/c"
    )
    assert login_shell_config_home() is None
    assert login_shell_config_home() == login_shell_config_home() == "/c"
    assert len(runs_of(runs)) == 2


@pytest.mark.parametrize(
    "rc", ["exit 0", "sleep 5", None], ids=["no-answer", "timeout", "no-shell"]
)
def test_a_login_shell_that_does_not_answer_gives_no_value(login_shell, monkeypatch, tmp_path, rc):
    monkeypatch.setattr(opencode_adapter, "SHELL_TIMEOUT", 0.5)
    login_shell(rc or "")
    if rc is None:
        monkeypatch.setenv("SHELL", str(tmp_path / "no-such-shell"))
    assert login_shell_config_home() is None


def test_no_login_shell_is_started_without_a_shell(login_shell, monkeypatch):
    runs = login_shell()
    monkeypatch.delenv("SHELL")
    assert login_shell_config_home() is None
    assert runs_of(runs) == []


def test_the_default_config_home_set_by_hand_does_not_warn(adapter, herdr, monkeypatch):
    herdr("opencode: current (v13) (/h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    assert herdr_check(adapter).probe(None).state == "ok"


async def test_take_over_of_an_opencode_pane_row_is_refused_and_leaves_it_running(
    paths, adapter, monkeypatch
):
    signals = []
    monkeypatch.setattr("hage.daemon.os.kill", lambda *a: signals.append(a))
    async with running_daemon(paths, adapter, adapters={"opencode": adapter}):
        made = await call(
            paths, "session.new", {"agent": "opencode", "cwd": "/w", "runsIn": "pane"}
        )
        with pytest.raises(RemoteError, match="OpenCode store"):
            await call(paths, "session.takeOver", {"sessionId": made["sessionId"]})
        listed = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    row = next(r for r in listed if r["sessionId"] == made["sessionId"])
    assert signals == []
    assert row["liveness"] != "exited-clean"
