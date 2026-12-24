"""OpenCode in a Herdr pane (#1021): a new session starts there. Measured on OpenCode 2.6.6 and
Herdr 0.9.3 (`docs/research/opencode-herdr.md`)."""

from __future__ import annotations

import re
import subprocess

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.agent_api import OperationUnavailable, needs
from hage.daemon import Daemon
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.session import new_session_id

OPENCODE_ID = re.compile(r"ses_[0-9a-f]{12}[0-9A-Za-z]{14}")


@pytest.fixture
def adapter(tmp_path) -> OpencodeAdapter:
    return OpencodeAdapter(store=str(tmp_path / "opencode.db"))


def started(adapter, **kw):
    return adapter.pane_start(mode=kw.pop("mode", None), prompt=kw.pop("prompt", None), **kw)


def test_herdr_joins_a_pane_to_its_session_by_the_agent_session_id(adapter):
    assert adapter.herdr_join_field == "agentSessionId"


def test_a_new_session_is_named_by_hage_in_the_form_opencode_uses(adapter):
    pane = started(adapter)
    assert OPENCODE_ID.fullmatch(pane.agent_session_id)
    assert pane.argv == ["opencode", "-s", pane.agent_session_id]
    assert started(adapter).agent_session_id != pane.agent_session_id


def test_a_later_id_sorts_before_an_earlier_one_as_opencodes_do():
    assert new_session_id(now_ms=2_000_000_000_000) < new_session_id(now_ms=1_999_999_999_000)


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


def test_resuming_in_a_pane_is_not_built_so_move_to_herdr_is_not_offered(adapter):
    with pytest.raises(OperationUnavailable):
        started(adapter, resume="ses_d6bc19000001AbCdEfGhIjKlMn")
    assert Daemon._move_offer(adapter) is False


@pytest.mark.parametrize(
    ("argv", "mode"),
    [
        (["opencode", "--auto", "-s", "ses_x"], "auto"),
        (["opencode", "--yolo"], "auto"),
        (["opencode", "--dangerously-skip-permissions", "-s", "ses_x"], "auto"),
        (["opencode", "-s", "ses_x"], None),
        (["opencode", "--standalone"], None),
        ([], None),
    ],
)
def test_a_terminal_states_auto_only_by_its_flag(adapter, argv, mode):
    assert adapter.terminal_mode(argv) == mode


def test_the_mode_a_pane_states_is_the_mode_a_terminal_keeps(adapter):
    for mode, kept in [("auto", "auto"), ("default", None)]:
        assert adapter.terminal_mode(started(adapter, mode=mode).argv) == kept


def test_a_pane_shell_gets_no_hage_marker(adapter, tmp_path):
    assert adapter.terminal_env("s_mine", tmp_path) is None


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
    assert adapter.herdr_names_sessions() is False


def test_the_default_config_home_set_by_hand_does_not_warn(adapter, herdr, monkeypatch):
    herdr("opencode: current (v13) (/h/.config/opencode/x.js)\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", "~/.config")
    assert herdr_check(adapter).probe(None).state == "ok"


def test_the_join_feature_needs_herdr_and_the_integration(adapter):
    _, features = adapter.checks()
    join = next(f for f in features if f.id == "opencode-herdr-join")
    assert join.requirements == (needs("herdr"), needs("herdr-opencode-integration"))
    assert join.group == "herdr"
