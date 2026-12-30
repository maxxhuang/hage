"""`hage setup` (#672) with fake binaries on a temp PATH and a temp HOME. A test hands
`setup.open_tty` its answers."""

from __future__ import annotations

import io
import json
import os
import plistlib
import shutil
import stat
import sys
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_agent_access import agent  # noqa: F401
from test_not_installed import bin_dir, home, script  # noqa: F401

from hage import autofix, discovery, launch_agent, preflight, toad, web_agent
from hage import daemon as daemon_module
from hage import setup as hage_setup
from hage.cli import _main
from hage.extensions.claude import hook as claude_hook
from hage.paths import Paths

CLAUDE_ACP = "@agentclientprotocol/claude-agent-acp"
NPM = """\
[ "$1" = "--version" ] && { echo 10.9.0; exit 0; }
echo "npm $*" >> "$CALLS"
[ -f "$NPM_FAIL" ] && { echo "npm ERR! first line" >&2; echo "npm ERR! EACCES: permission denied" >&2; exit 243; }
case "$3" in
  @agentclientprotocol/claude-agent-acp) cp "$BIN/fake" "$BIN/claude-agent-acp" ;;
  pi-acp@*)
    mkdir -p "$ROOT/lib/node_modules/pi-acp/dist"
    cp "$BIN/fake" "$ROOT/lib/node_modules/pi-acp/dist/index.js"
    printf '{"name": "pi-acp", "version": "%s"}' "${3#pi-acp@}" > "$ROOT/lib/node_modules/pi-acp/package.json"
    ln -sf "$ROOT/lib/node_modules/pi-acp/dist/index.js" "$BIN/pi-acp" ;;
esac
"""


@pytest.fixture
def calls(tmp_path, monkeypatch) -> Path:
    log = tmp_path / "tool.calls"
    monkeypatch.setenv("CALLS", str(log))
    return log


def logged(calls: Path) -> list[str]:
    return calls.read_text().splitlines() if calls.exists() else []


@pytest.fixture
def tools(bin_dir, tmp_path, monkeypatch, calls):  # noqa: F811
    """A temp PATH with fake python3, git, uv and toad, and the variables the fake `npm` reads."""
    script(bin_dir, "fake", 'echo "fake 1.2.3"')
    for name in ("cp", "mkdir", "ln", "chmod", "cat"):
        (bin_dir / name).symlink_to(shutil.which(name, path="/bin:/usr/bin"))
    for name in ("python3", "git"):
        script(bin_dir, name)
    script(bin_dir, "toad", 'echo "toad 0.6.20"')
    script(
        bin_dir,
        "uv",
        'echo "uv $*" >> "$UV_CALLS"\n'
        'case "$2" in install) printf \'#!/bin/sh\\necho "toad 0.6.20"\\n\' > "$BIN/toad";'
        ' chmod +x "$BIN/toad";; esac',
    )
    monkeypatch.setenv("UV_CALLS", str(tmp_path / "uv.calls"))
    monkeypatch.setenv("BIN", str(bin_dir))
    monkeypatch.setenv("ROOT", str(tmp_path / "npm-root"))
    monkeypatch.setenv("NPM_FAIL", str(tmp_path / "npm.fail"))
    return bin_dir


def fake_npm(folder: Path) -> Path:
    return script(folder, "npm", NPM)


def fake_brew(folder: Path, stash: Path) -> Path:
    stash.mkdir(exist_ok=True)
    npm = fake_npm(stash)
    return script(folder, "brew", f'echo "brew $*" >> "$CALLS"\ncp "{npm}" "$BIN/npm"')


def homebrew_installer(tools: Path, tmp_path: Path) -> Path:
    stash = tmp_path / "stash"
    stash.mkdir()
    npm = fake_npm(stash)
    return script(
        tmp_path,
        "homebrew-installer",
        'echo "homebrew installer $NONINTERACTIVE" >> "$CALLS"\n'
        f'printf \'#!/bin/sh\\necho "brew $*" >> "$CALLS"\\ncp "{npm}" "$BIN/npm"\\n\''
        ' > "$BIN/brew"\nchmod +x "$BIN/brew"',
    )


class Kept(io.StringIO):
    """A terminal stream that `setup` may close and the test still reads."""

    def close(self) -> None:
        pass


class Terminal:
    def __init__(self) -> None:
        self.asked = Kept()

    def answers(self, text: str, monkeypatch) -> None:
        monkeypatch.setattr(hage_setup, "open_tty", lambda: (Kept(text), self.asked))

    @property
    def text(self) -> str:
        return self.asked.getvalue()


@pytest.fixture
def terminal() -> Terminal:
    return Terminal()


async def setup(home: Path, capsys, *args: str, service: bool = False) -> tuple[int, str]:
    flags = [] if service else ["--no-service"]
    code = await _main(["--home", str(home), "setup", *flags, *args])
    return code, capsys.readouterr().out


def settings_files() -> list[str]:
    folder = Path(os.environ[claude_hook.SETTINGS_ENV]).parent
    return sorted(p.name for p in folder.glob("claude-settings.json*"))


async def test_yes_installs_the_adapter_once_and_a_rerun_has_nothing_to_do(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]
    assert "  - installed claude-agent-acp with npm" in out
    assert preflight.diagnose(Paths(home)).found["claude-agent-acp"].state == "ok"
    before = settings_files()
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert "nothing to set up" in out
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]
    assert settings_files() == before


async def test_setup_installs_the_hook_and_the_skill_of_a_present_agent(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    settings = json.loads(Path(os.environ[claude_hook.SETTINGS_ENV]).read_text())
    assert any(claude_hook.MARKER in json.dumps(v) for v in settings["hooks"].values())
    assert Path(claude_hook.SKILL.path()).exists()
    assert "  - installed hage's claude hook and skill" in out
    assert logged(calls) == []


async def test_setup_installs_toad_on_the_python_hage_runs_on(
    tools,
    home,
    capsys,
    tmp_path,
    calls,  # noqa: F811
):
    (tools / "toad").unlink()
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert "  - installed Toad 0.6.20 with uv" in out
    installs = [c for c in (tmp_path / "uv.calls").read_text().splitlines() if " install " in c]
    assert installs == [f"uv tool install --python {toad.PYTHON} batrachian-toad==0.6.20"]


async def test_setup_on_a_home_that_does_not_exist_yet_installs_the_hooks(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    script(tools, "codex")
    fresh = home / "new-home"
    code, out = await setup(fresh, capsys, "--yes")
    assert code == 0, out
    assert "  - installed hage's claude hook and skill" in out
    assert "  - installed hage's codex hook" in out
    assert "failed" not in out


async def test_setup_leaves_an_agent_that_is_not_installed_alone(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    _, out = await setup(home, capsys, "--yes")
    assert "not installed: omp, pi, agy, codex, cursor, opencode;" in out
    assert "install one you want, then run: hage setup" in out
    assert "To check everything, run: hage doctor" in out


async def test_with_no_agent_at_all_there_is_nothing_to_set_up(tools, home, capsys):  # noqa: F811
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert "nothing to set up" in out
    assert "not installed: claude, omp, pi, agy, codex, cursor, opencode;" in out


async def test_the_start_line_lists_the_inside_fixes_and_an_empty_answer_is_yes(
    tools,
    home,
    capsys,
    calls,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    terminal.answers("\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert "hage will set up: claude hook" in terminal.text
    assert "Go on? [Y/n]" in terminal.text
    assert "  - installed hage's claude hook" in out


async def test_no_to_the_start_line_runs_no_inside_fix_and_leaves_its_command(
    tools,
    home,
    capsys,
    calls,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    terminal.answers("n\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert not Path(os.environ[claude_hook.SETTINGS_ENV]).exists()
    left = out.split("Left for you:")[1]
    assert "hage hook install --agent claude" in left


async def test_an_outside_fix_asks_with_its_exact_command_and_runs_on_yes(
    tools,
    home,
    capsys,
    calls,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    terminal.answers("y\ny\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert (
        f"Install the Claude adapter (claude-agent-acp) now with: npm install -g {CLAUDE_ACP}? [Y/n]"
        in terminal.text
    )
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]


async def test_no_to_an_outside_fix_runs_nothing_and_leaves_the_command(
    tools,
    home,
    capsys,
    calls,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    terminal.answers("y\nn\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == []
    left = out.split("Left for you:")[1]
    assert f"npm install -g {CLAUDE_ACP}" in left


async def test_with_no_terminal_the_inside_fixes_run_and_the_outside_ones_are_reminders(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == []
    assert "  - installed hage's claude hook" in out
    assert "hage will set up: claude hook." in out
    left = out.split("Left for you:")[1]
    assert f"npm install -g {CLAUDE_ACP}" in left and "no terminal" in left


async def test_hage_yes_in_the_environment_answers_every_question_with_no_prompt(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    monkeypatch.setenv("HAGE_YES", "1")
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]


async def test_with_brew_and_no_npm_one_run_installs_node_once_for_both_adapters(
    tools,
    home,
    capsys,
    calls,
    tmp_path,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "pi")
    fake_brew(tools, tmp_path / "stash")
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == [
        "brew install node",
        f"npm install -g {CLAUDE_ACP}",
        "npm install -g pi-acp@0.0.34",
    ]
    assert "  - installed Node.js with Homebrew" in out


async def test_node_is_asked_for_before_the_adapter_that_needs_it(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_brew(tools, tmp_path / "stash")
    terminal.answers("y\ny\ny\n", monkeypatch)
    await setup(home, capsys)
    asked = terminal.text
    assert asked.index("Install Node.js now with: brew install node?") < asked.index(
        "Install the Claude adapter (claude-agent-acp) now with"
    )


async def test_a_declined_node_skips_the_adapter_and_leaves_both_commands(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_brew(tools, tmp_path / "stash")
    terminal.answers("y\nn\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == []
    left = out.split("Left for you:")[1]
    assert "brew install node" in left
    assert f"npm install -g {CLAUDE_ACP} (needs Node.js first; then run: hage setup)" in left
    assert "Install the Claude adapter" not in terminal.text


async def test_a_failed_brew_is_not_tried_again_for_the_second_adapter(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "pi")
    script(tools, "brew", 'echo "brew $*" >> "$CALLS"; echo "Error: no network" >&2; exit 1')
    code, out = await setup(home, capsys, "--yes")
    assert code == 1, out
    assert logged(calls) == ["brew install node"]
    assert "install Node.js with Homebrew failed (Error: no network); run: brew install node" in out
    assert "needs Node.js first" in out


async def test_on_a_mac_with_no_brew_the_homebrew_installer_comes_first(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    monkeypatch,
    terminal,  # noqa: F811
):
    installer = homebrew_installer(tools, tmp_path)
    monkeypatch.setattr(autofix, "HOMEBREW_COMMAND", f"/bin/sh {installer}")
    monkeypatch.setattr(autofix.sys, "platform", "darwin")
    script(tools, "claude")
    terminal.answers("y\ny\ny\ny\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == [
        "homebrew installer ",
        "brew install node",
        f"npm install -g {CLAUDE_ACP}",
    ]
    assert terminal.text.index("Install Homebrew now") < terminal.text.index(
        "Install Node.js now with:"
    )


async def test_homebrew_runs_without_questions_when_yes_says_so(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    installer = homebrew_installer(tools, tmp_path)
    monkeypatch.setattr(autofix, "HOMEBREW_COMMAND", f"/bin/sh {installer}")
    monkeypatch.setattr(autofix.sys, "platform", "darwin")
    script(tools, "claude")
    await setup(home, capsys, "--yes")
    assert logged(calls)[0] == "homebrew installer 1"


async def test_without_npm_and_brew_on_linux_the_node_step_is_left_to_the_person(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(autofix.sys, "platform", "linux")
    script(tools, "claude")
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == []
    left = out.split("Left for you:")[1]
    assert "install Node.js with npm" in left and "sudo apt install nodejs npm" in left
    assert "then run: hage setup" in left


async def test_a_failed_npm_install_says_its_last_error_line_and_exits_1(
    tools,
    home,
    capsys,
    calls,
    tmp_path,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    (tmp_path / "npm.fail").write_text("")
    code, out = await setup(home, capsys, "--yes")
    assert code == 1, out
    assert "install claude-agent-acp with npm failed (npm ERR! EACCES: permission denied)" in out
    assert "first line" not in out
    assert f"run: npm install -g {CLAUDE_ACP}" in out.split("Left for you:")[1]


async def test_a_sign_in_is_left_for_the_person(tools, home, capsys):  # noqa: F811
    script(tools, "cursor-agent", 'case "$1" in status) echo "Not logged in";; *) echo 1.0;; esac')
    _, out = await setup(home, capsys, "--yes")
    left = out.split("Left for you:")[1]
    assert "cursor" in left.lower()


@pytest.mark.skipif(sys.platform != "darwin", reason="the stub check is macOS only")
async def test_a_missing_python3_on_a_mac_offers_the_command_line_tools(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    (tools / "python3").unlink()
    script(tools, "xcode-select", 'echo "xcode-select $*" >> "$CALLS"')
    code, out = await setup(home, capsys, "--yes")
    assert logged(calls) == ["xcode-select --install"]
    assert "run hage setup again" in out


async def test_an_agent_session_may_not_run_setup_and_nothing_changes(
    tools,
    paths,
    capsys,
    calls,
    agent,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    assert await _main(["--home", str(paths.home), "setup", "--no-service", "--yes"]) == 1
    assert "never allowed for agent sessions" in capsys.readouterr().err
    assert logged(calls) == []
    assert not Path(os.environ[claude_hook.SETTINGS_ENV]).exists()


def web_plist_calls(fake) -> list[str]:
    return [c for c in fake.calls() if "com.hage" in c]


async def test_setup_installs_the_login_jobs_and_a_rerun_does_not_restart_them(
    tools,
    paths,
    adapter,
    capsys,
    calls,
    monkeypatch,
    fake_launch_agent,  # noqa: F811
):
    (tools / "ps").unlink()
    (tools / "ps").symlink_to(shutil.which("ps", path="/bin:/usr/bin"))
    (tools / "rm").symlink_to(shutil.which("rm", path="/bin:/usr/bin"))
    (tools / "launchctl").symlink_to(fake_launch_agent.folder.parent / "bin" / "launchctl")
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    monkeypatch.setattr(web_agent, "serving", lambda p, port: True)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: True)
    monkeypatch.setenv("HAGE_AUTOSTART", "1")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "setup", "--yes"])
        out, err = capsys.readouterr()
        assert code == 0, out + err
        assert (fake_launch_agent.folder / f"{launch_agent.LABEL}.plist").exists()
        assert (fake_launch_agent.folder / f"{launch_agent.WEB_LABEL}.plist").exists()
        assert "  - installed the daemon LaunchAgent" in out
        assert "  - installed the web LaunchAgent" in out
        installed = fake_launch_agent.calls()
        code = await _main(["--home", str(paths.home), "setup", "--yes"])
        out, err = capsys.readouterr()
        assert code == 0, out + err
        assert "installed the daemon LaunchAgent" not in out
        assert [c for c in fake_launch_agent.calls() if "bootout" in c] == [
            c for c in installed if "bootout" in c
        ]


async def test_no_service_leaves_the_login_jobs_alone(
    tools,
    home,
    capsys,
    monkeypatch,
    fake_launch_agent,  # noqa: F811
):
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert "LaunchAgent" not in out
    assert not fake_launch_agent.folder.exists() or not list(fake_launch_agent.folder.iterdir())
    assert stat.S_ISDIR(os.stat(home).st_mode)


real_open_tty = hage_setup.open_tty


async def test_a_new_mac_with_claude_and_codex_is_set_up_and_a_rerun_has_nothing_to_do(
    tools,
    home,
    capsys,
    calls,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "codex")
    fake_npm(tools)
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]
    set_up, _, tail = out.partition("Set up:\n")[2].partition("not installed:")
    assert "  - installed claude-agent-acp with npm" in set_up
    assert "  - installed hage's claude hook" in set_up
    assert "  - installed hage's codex hook" in set_up
    assert "Left for you:" not in out
    assert out.rstrip().endswith("To check everything, run: hage doctor")
    _, again = await setup(home, capsys, "--yes")
    assert "nothing to set up" in again
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]


async def test_a_home_that_owns_no_skill_root_has_nothing_to_do_on_a_rerun(
    tools,
    home,
    capsys,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.delenv(claude_hook.SKILL.root_env)
    script(tools, "claude")
    fake_npm(tools)
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    _, again = await setup(home, capsys, "--yes")
    assert "nothing to set up" in again
    assert not (tmp_path / "user" / ".claude" / "skills").exists()


async def test_the_terminal_is_the_file_that_hage_tty_names(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    answers = tmp_path / "tty"
    answers.write_text("y\ny\n")
    monkeypatch.setattr(hage_setup, "open_tty", real_open_tty)
    monkeypatch.setenv("HAGE_TTY", str(answers))
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == [f"npm install -g {CLAUDE_ACP}"]
    assert (
        f"Install the Claude adapter (claude-agent-acp) now with: npm install -g {CLAUDE_ACP}? [Y/n]"
        in (answers.read_text())
    )


async def test_a_hage_tty_that_cannot_be_opened_is_no_terminal(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    monkeypatch.setattr(hage_setup, "open_tty", real_open_tty)
    monkeypatch.setenv("HAGE_TTY", str(tmp_path / "no-such-folder" / "tty"))
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert logged(calls) == []
    assert f"npm install -g {CLAUDE_ACP}" in out.split("Left for you:")[1]


async def test_brew_is_found_in_the_folders_hage_brew_paths_names(
    tools,
    home,
    capsys,
    calls,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    folder = tmp_path / "homebrew" / "bin"
    folder.mkdir(parents=True)
    brew = fake_brew(folder, tmp_path / "stash")
    monkeypatch.setenv("HAGE_BREW_PATHS", f"{tmp_path / 'missing' / 'brew'} {brew}")
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == ["brew install node", f"npm install -g {CLAUDE_ACP}"]


def test_a_check_for_brew_does_not_change_path(tools, paths, tmp_path, monkeypatch):  # noqa: F811
    folder = tmp_path / "homebrew" / "bin"
    folder.mkdir(parents=True)
    brew = fake_brew(folder, tmp_path / "stash")
    monkeypatch.setenv("HAGE_BREW_PATHS", str(brew))
    path = os.environ["PATH"]
    assert autofix.find_brew()
    assert autofix.npm_blocked(paths) is None
    assert os.environ["PATH"] == path


async def test_linux_names_the_apt_command_and_never_runs_sudo_or_apt(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(autofix.sys, "platform", "linux")
    script(tools, "claude")
    for name in ("sudo", "apt", "apt-get"):
        script(tools, name, 'echo "$0 $*" >> "$CALLS"')
    code, out = await setup(home, capsys, "--yes")
    assert code == 0, out
    assert logged(calls) == []
    assert "sudo apt install nodejs npm" in out.split("Left for you:")[1]


@pytest.mark.skipif(sys.platform != "darwin", reason="the stub check is macOS only")
async def test_the_command_line_tools_are_asked_for_with_their_command(
    tools,
    home,
    capsys,
    calls,
    terminal,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    (tools / "python3").unlink()
    script(tools, "xcode-select", 'echo "xcode-select $*" >> "$CALLS"')
    terminal.answers("y\nn\n", monkeypatch)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert (
        "Install the Xcode Command Line Tools (git, python3) now with: xcode-select --install? [Y/n]"
        in (terminal.text)
    )
    assert logged(calls) == []
    assert "xcode-select --install" in out.split("Left for you:")[1]


async def test_setup_runs_against_a_daemon_that_predates_setup_check(
    tools,
    paths,
    adapter,
    capsys,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    script(tools, "claude-agent-acp")
    (tools / "ps").unlink()
    (tools / "ps").symlink_to(shutil.which("ps", path="/bin:/usr/bin"))
    monkeypatch.delattr(daemon_module.Daemon, "_rpc_setup_check")
    monkeypatch.setenv("HAGE_AUTOSTART", "0")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "setup", "--no-service", "--yes"])
        out, err = capsys.readouterr()
    assert code == 0, out + err
    assert Path(os.environ[claude_hook.SETTINGS_ENV]).exists()


async def test_an_agent_session_may_not_run_setup_on_a_daemon_that_predates_setup_check(
    tools,
    paths,
    capsys,
    calls,
    monkeypatch,
    agent,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    monkeypatch.delattr(daemon_module.Daemon, "_rpc_setup_check")
    assert await _main(["--home", str(paths.home), "setup", "--no-service", "--yes"]) == 1
    assert "never allowed for agent sessions" in capsys.readouterr().err
    assert logged(calls) == []
    assert not Path(os.environ[claude_hook.SETTINGS_ENV]).exists()


async def test_a_session_may_not_run_setup_while_no_daemon_can_check_who_runs_it(
    tools,
    home,
    capsys,
    calls,
    monkeypatch,  # noqa: F811
):
    script(tools, "claude")
    fake_npm(tools)
    monkeypatch.setenv("HAGE_AUTOSTART", "0")
    monkeypatch.setenv("HAGE_SESSION_ID", "s-1")
    assert await _main(["--home", str(home), "setup", "--no-service", "--yes"]) == 1
    assert "start the daemon so that it can check who runs this" in capsys.readouterr().err
    assert logged(calls) == []
    assert not Path(os.environ[claude_hook.SETTINGS_ENV]).exists()


async def test_setup_leaves_the_daemon_job_alone_while_a_session_runs(
    tools,
    paths,
    adapter,
    capsys,
    monkeypatch,
    fake_launch_agent,  # noqa: F811
):
    (tools / "ps").unlink()
    (tools / "ps").symlink_to(shutil.which("ps", path="/bin:/usr/bin"))
    (tools / "rm").symlink_to(shutil.which("rm", path="/bin:/usr/bin"))
    (tools / "launchctl").symlink_to(fake_launch_agent.folder.parent / "bin" / "launchctl")
    stopped: list[int] = []
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    monkeypatch.setattr(web_agent, "serving", lambda p, port: True)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: stopped.append(pid) or True)
    monkeypatch.setenv("HAGE_AUTOSTART", "1")
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        code = await _main(["--home", str(paths.home), "setup", "--yes"])
        out, err = capsys.readouterr()
        assert code == 0, out + err
    assert stopped == []
    assert not (fake_launch_agent.folder / f"{launch_agent.LABEL}.plist").exists()
    assert "  - installed the web LaunchAgent" in out
    left = out.split("Left for you:")[1]
    assert "hage daemon install" in left
    assert "ends every session" in left


async def test_the_login_jobs_run_after_node_so_their_path_holds_the_brew_folder(
    tools,
    paths,
    adapter,
    capsys,
    tmp_path,
    monkeypatch,
    fake_launch_agent,  # noqa: F811
):
    script(tools, "claude")
    (tools / "ps").unlink()
    (tools / "ps").symlink_to(shutil.which("ps", path="/bin:/usr/bin"))
    (tools / "rm").symlink_to(shutil.which("rm", path="/bin:/usr/bin"))
    (tools / "launchctl").symlink_to(fake_launch_agent.folder.parent / "bin" / "launchctl")
    folder = tmp_path / "homebrew" / "bin"
    folder.mkdir(parents=True)
    brew = fake_brew(folder, tmp_path / "stash")
    monkeypatch.setenv("HAGE_BREW_PATHS", str(brew))
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    monkeypatch.setattr(web_agent, "serving", lambda p, port: True)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: True)
    monkeypatch.setenv("HAGE_AUTOSTART", "1")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "setup", "--yes"])
        out, err = capsys.readouterr()
    assert code == 0, out + err
    assert "installed claude-agent-acp" in out
    for label in (launch_agent.LABEL, launch_agent.WEB_LABEL):
        plist = plistlib.loads((fake_launch_agent.folder / f"{label}.plist").read_bytes())
        assert str(folder) in plist["EnvironmentVariables"]["PATH"].split(os.pathsep), label


async def test_a_plist_that_differs_and_is_not_loaded_is_left_with_the_force_command(
    tools,
    paths,
    adapter,
    capsys,
    monkeypatch,
    fake_launch_agent,  # noqa: F811
):
    (tools / "ps").unlink()
    (tools / "ps").symlink_to(shutil.which("ps", path="/bin:/usr/bin"))
    (tools / "rm").symlink_to(shutil.which("rm", path="/bin:/usr/bin"))
    (tools / "launchctl").symlink_to(fake_launch_agent.folder.parent / "bin" / "launchctl")
    fake_launch_agent.folder.mkdir(parents=True)
    old = fake_launch_agent.folder / f"{launch_agent.LABEL}.plist"
    old.write_bytes(
        plistlib.dumps(
            {"Label": launch_agent.LABEL, "ProgramArguments": [sys.executable, "-m", "elsewhere"]}
        )
    )
    before = old.read_bytes()
    fake_launch_agent.gone()
    monkeypatch.setattr(preflight.sys, "platform", "darwin")
    monkeypatch.setattr(web_agent, "serving", lambda p, port: True)
    monkeypatch.setattr(discovery, "stop_process", lambda pid, kind: True)
    monkeypatch.setenv("HAGE_AUTOSTART", "1")
    async with running_daemon(paths, adapter):
        code = await _main(["--home", str(paths.home), "setup", "--yes"])
        out, err = capsys.readouterr()
    assert "PlistConflict" not in out + err
    assert code == 1, out + err
    assert old.read_bytes() == before
    left = out.split("Left for you:")[1]
    assert left.count("hage daemon install --force") == 1
    assert "RemoteError" not in out
    assert "; run: hage daemon install --force" in left


async def test_setup_closes_the_terminal_it_opened_and_opens_none_under_yes(
    tools, home, capsys, monkeypatch
):
    script(tools, "claude")
    fake_npm(tools)
    opened: list[io.StringIO] = []

    def open_pair():
        pair = io.StringIO("y\ny\n"), io.StringIO()
        opened.extend(pair)
        return pair

    monkeypatch.setattr(hage_setup, "open_tty", open_pair)
    code, out = await setup(home, capsys)
    assert code == 0, out
    assert len(opened) == 2
    assert all(stream.closed for stream in opened)

    opened.clear()
    (tools / "claude-agent-acp").unlink(missing_ok=True)
    await setup(home, capsys, "--yes")
    assert opened == []
