from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
INSTALL = REPO / "install.sh"

SHELLS = [
    "sh",
    pytest.param(
        "dash",
        marks=pytest.mark.skipif(shutil.which("dash") is None, reason="dash is not installed"),
    ),
]

FAKE_UV = """\
case "$1 $2" in
    "--version "*) echo "uv $FAKE_UV_VERSION (test)" ;;
    "tool dir") echo "$FAKE_TOOL_DIR" ;;
    *) echo "uv $*" >> "$CALLS" ;;
esac
"""


def write_exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


@dataclass
class Sandbox:
    root: Path
    bin: Path = field(init=False)
    home: Path = field(init=False)
    tool_dir: Path = field(init=False)
    calls_file: Path = field(init=False)

    def __post_init__(self) -> None:
        self.bin = self.root / "bin"
        self.home = self.root / "home"
        self.tool_dir = self.root / "tools"
        self.calls_file = self.root / "calls.log"
        self.bin.mkdir()
        self.home.mkdir()
        self.calls_file.touch()
        write_exe(self.bin / "uv", FAKE_UV)

    def calls(self) -> list[str]:
        return self.calls_file.read_text().splitlines()

    def run(
        self,
        shell: str,
        script: Path = INSTALL,
        *,
        uv_version: str = "0.13.9",
        bare: bool = False,
        **env: str,
    ) -> subprocess.CompletedProcess[str]:
        full_env = {
            "PATH": str(self.bin) if bare else f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "CALLS": str(self.calls_file),
            "FAKE_UV_VERSION": uv_version,
            "FAKE_TOOL_DIR": str(self.tool_dir),
            "HAGE_TTY": str(self.root / "no-terminal" / "tty"),
            "HAGE_BREW_PATHS": str(self.root / "no-brew"),
            **env,
        }
        return subprocess.run(
            [shutil.which(shell) if bare else shell, str(script)],
            env=full_env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


@pytest.mark.parametrize("shell", SHELLS)
def test_fresh_install_pins_the_version_and_python(sandbox, shell):
    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("version", ["0.9.13", "0.10.0", "1.0.0"])
def test_uv_on_path_at_0_9_13_or_later_installs_hage(sandbox, shell, version):
    done = sandbox.run(shell, uv_version=version, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("version", ["0.9.12", "0.8.99"])
def test_too_old_uv_stops_and_names_both_upgrades(sandbox, shell, version):
    done = sandbox.run(shell, uv_version=version, HAGE_VERSION="0.1.0")

    assert done.returncode != 0
    assert "brew upgrade uv" in done.stderr
    assert "uv self update" in done.stderr
    assert sandbox.calls() == []


FAKE_CURL = """\
out=
while [ $# -gt 0 ]; do
    case $1 in
        -o) out=$2; shift ;;
        http*) url=$1 ;;
    esac
    shift
done
echo "curl $url" >> "$CALLS"
cp "$FAKE_INSTALLER" "$out"
"""

FAKE_UV_INSTALLER = """\
mkdir -p "$HOME/.local/bin"
cp "$FAKE_UV_PAYLOAD" "$HOME/.local/bin/uv"
echo "installer" >> "$CALLS"
"""


def copy_with(root: Path, **constants: str) -> Path:
    text = INSTALL.read_text()
    for name, value in constants.items():
        text, count = re.subn(rf'^{name}=".*"$', f'{name}="{value}"', text, flags=re.M)
        assert count == 1, name
    copy = root / "install.sh"
    copy.write_text(text)
    copy.chmod(0o755)
    return copy


def pinned_copy(root: Path, installer_sha: str) -> Path:
    return copy_with(root, UV_INSTALLER_SHA256=installer_sha)


def pinned_uv_version() -> str:
    return re.search(r'^UV_VERSION="(.*)"$', INSTALL.read_text(), flags=re.M).group(1)


@pytest.fixture
def no_uv(sandbox: Sandbox) -> Sandbox:
    (sandbox.bin / "uv").unlink()
    write_exe(sandbox.bin / "curl", FAKE_CURL)
    write_exe(sandbox.root / "uv-payload", FAKE_UV)
    write_exe(sandbox.root / "installer.sh", FAKE_UV_INSTALLER)
    return sandbox


def installer_env(sandbox: Sandbox) -> dict[str, str]:
    return {
        "FAKE_INSTALLER": str(sandbox.root / "installer.sh"),
        "FAKE_UV_PAYLOAD": str(sandbox.root / "uv-payload"),
    }


@pytest.mark.parametrize("shell", SHELLS)
def test_missing_uv_runs_the_pinned_installer_after_its_hash_matches(no_uv, shell):
    sha = hashlib.sha256((no_uv.root / "installer.sh").read_bytes()).hexdigest()
    script = pinned_copy(no_uv.root, sha)

    done = no_uv.run(shell, script, HAGE_VERSION="0.1.0", **installer_env(no_uv))

    assert done.returncode == 0, done.stderr
    assert no_uv.calls() == [
        f"curl https://astral.sh/uv/{pinned_uv_version()}/install.sh",
        "installer",
        "uv tool install --python 3.14 hage==0.1.0",
    ]


@pytest.mark.parametrize("shell", SHELLS)
def test_installer_that_fails_the_hash_check_is_not_run(no_uv, shell):
    script = pinned_copy(no_uv.root, "0" * 64)

    done = no_uv.run(shell, script, HAGE_VERSION="0.1.0", **installer_env(no_uv))

    assert done.returncode != 0
    assert "SHA-256" in done.stderr
    assert no_uv.calls() == [f"curl https://astral.sh/uv/{pinned_uv_version()}/install.sh"]


@pytest.mark.parametrize("shell", SHELLS)
def test_copy_without_a_version_stops_before_installing(sandbox, shell):
    done = sandbox.run(shell)

    assert done.returncode != 0
    assert "HAGE_VERSION" in done.stderr
    assert sandbox.calls() == []


@pytest.mark.parametrize("shell", SHELLS)
def test_stamped_version_is_installed_and_hage_version_overrides_it(sandbox, shell):
    script = copy_with(sandbox.root, STAMPED_VERSION="0.2.0")

    stamped = sandbox.run(shell, script)
    overridden = sandbox.run(shell, script, HAGE_VERSION="0.3.0")

    assert stamped.returncode == 0, stamped.stderr
    assert overridden.returncode == 0, overridden.stderr
    assert sandbox.calls() == [
        "uv tool install --python 3.14 hage==0.2.0",
        "uv tool install --python 3.14 hage==0.3.0",
    ]


@pytest.mark.parametrize("shell", SHELLS)
def test_rerun_over_a_release_install_repairs_it_with_force(sandbox, shell):
    receipt = sandbox.tool_dir / "hage" / "uv-receipt.toml"
    receipt.parent.mkdir(parents=True)
    receipt.write_text('[tool]\nrequirements = [{ name = "hage", specifier = ">=0.1" }]\n')

    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == ["uv tool install --force --python 3.14 hage==0.1.0"]


@pytest.mark.parametrize("shell", SHELLS)
def test_rerun_over_a_source_install_refuses_and_names_hage_update(sandbox, shell):
    receipt = sandbox.tool_dir / "hage" / "uv-receipt.toml"
    receipt.parent.mkdir(parents=True)
    receipt.write_text('[tool]\nrequirements = [{ name = "hage", editable = "/work/hage/app" }]\n')

    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode != 0
    assert "hage update" in done.stderr
    assert sandbox.calls() == []


@pytest.mark.parametrize("shell", SHELLS)
def test_install_without_a_terminal_sets_up_nothing_and_lists_the_steps(sandbox, shell):
    fake_tools(sandbox, "Darwin", "hage", "claude", "codex", "npm")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]
    assert (
        "install the Claude adapter (claude-agent-acp): npm install -g @agentclientprotocol/claude-agent-acp"
        in done.stdout
    )
    assert "To check everything, run: hage doctor" in done.stdout


@pytest.mark.parametrize("shell", SHELLS)
def test_yes_to_all_on_macos_sets_up_claude_and_codex(sandbox, shell):
    fake_tools(sandbox, "Darwin", "hage", "claude", "codex", "npm")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == [
        "uv tool install --python 3.14 hage==0.1.0",
        "npm install -g @agentclientprotocol/claude-agent-acp",
        "hage hook install --agent claude",
        "hage hook install --agent codex",
        "uv tool install --python 3.14 batrachian-toad==0.6.20",
        "hage daemon install",
        "hage web install",
    ]
    assert "Left for you" not in done.stdout


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(("answer", "ran"), [("y", True), ("", True), ("n", False)])
def test_terminal_answer_decides_each_install(sandbox, shell, answer, ran):
    fake_tools(sandbox, "Darwin", "hage", "claude", "npm")
    tty = sandbox.root / "tty"
    tty.write_text(answer + "\n")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_TTY=str(tty))

    assert done.returncode == 0, done.stderr
    assert ("npm install -g @agentclientprotocol/claude-agent-acp" in sandbox.calls()) is ran
    assert ("hage hook install --agent claude" in sandbox.calls()) is ran
    assert ("Left for you" in done.stdout) is not ran
    assert (
        "Install the Claude adapter (claude-agent-acp) now with: npm install -g" in tty.read_text()
    )


@pytest.mark.parametrize("shell", SHELLS)
def test_present_adapter_and_toad_are_not_installed_again(sandbox, shell):
    fake_tools(sandbox, "Linux", "hage", "claude", "claude-agent-acp", "toad")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == [
        "uv tool install --python 3.14 hage==0.1.0",
        "hage hook install --agent claude",
    ]


@pytest.mark.parametrize("shell", SHELLS)
def test_linux_without_npm_names_apt_and_never_runs_sudo(sandbox, shell):
    fake_tools(sandbox, "Linux", "hage", "claude", "toad", "sudo")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1")

    assert done.returncode == 0, done.stderr
    assert "sudo apt install nodejs npm" in done.stdout
    assert not any(call.startswith("sudo") for call in sandbox.calls())


@pytest.mark.parametrize("shell", SHELLS)
def test_macos_without_npm_installs_node_with_homebrew(sandbox, shell):
    fake_tools(sandbox, "Darwin", "hage", "claude", "toad", "brew")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1")

    assert done.returncode == 0, done.stderr
    assert "brew install node" in sandbox.calls()


@pytest.mark.parametrize("shell", SHELLS)
def test_failed_setup_steps_do_not_fail_the_install(sandbox, shell):
    fake_tools(sandbox, "Darwin", "claude", "npm")
    write_exe(sandbox.bin / "hage", 'echo "hage $*" >> "$CALLS"\nexit 1\n')

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1")

    assert done.returncode == 0, done.stderr
    assert "hage hooks for claude failed; run: hage hook install --agent claude" in done.stdout


@pytest.mark.parametrize("shell", SHELLS)
def test_no_setup_skips_every_setup_step(sandbox, shell):
    fake_tools(sandbox, "Darwin", "hage", "claude", "npm")

    done = sandbox.run(shell, HAGE_VERSION="0.1.0", HAGE_YES="1", HAGE_NO_SETUP="1")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]


def test_toad_pin_matches_the_one_doctor_checks():
    from hage import toad

    assert f'TOAD_PIN="{toad.PACKAGE.replace("@", "==")}"' in INSTALL.read_text()


def fake_tools(sandbox: Sandbox, uname: str, *tools: str) -> None:
    write_exe(sandbox.bin / "uname", f'echo "{uname}"')
    if uname == "Darwin":
        developer = sandbox.root / "developer"
        for name in ("git", "python3"):
            write_exe(developer / "usr" / "bin" / name, "")
        write_exe(sandbox.bin / "xcode-select", f'echo "{developer}"')
    for name in tools:
        write_exe(sandbox.bin / name, f'echo "{name} $*" >> "$CALLS"\n')


@pytest.mark.parametrize("shell", SHELLS)
def test_install_says_how_to_put_hage_on_path_when_it_is_missing(sandbox, shell):
    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert "uv tool update-shell" in done.stdout


INSTALL_UTILITIES = ("sed", "awk", "grep", "mktemp", "rm")
MISSING_LINE = "install.sh: warning: missing {tools}; hook shims run with python3, and hage update of a checkout needs git"


def bare(sandbox: Sandbox, uname: str, *tools: str) -> Sandbox:
    """A PATH that holds only what install.sh runs, a fake uname and the given fake tools."""
    for name in INSTALL_UTILITIES:
        (sandbox.bin / name).symlink_to(shutil.which(name))
    write_exe(sandbox.bin / "uname", f'echo "{uname}"')
    for name in tools:
        write_exe(sandbox.bin / name, 'echo "ran" >> "$CALLS"')
    return sandbox


def warn(sandbox: Sandbox, shell: str, script: Path = INSTALL) -> subprocess.CompletedProcess[str]:
    return sandbox.run(shell, script, bare=True, HAGE_VERSION="0.1.0")


@pytest.mark.parametrize("shell", SHELLS)
def test_missing_git_and_python3_on_apt_say_one_apt_command_and_install_goes_on(sandbox, shell):
    bare(sandbox, "Linux", "apt-get")

    done = warn(sandbox, shell)

    assert done.returncode == 0, done.stderr
    assert MISSING_LINE.format(tools="git python3") in done.stderr
    assert "to install them, run: sudo apt install git python3" in done.stderr
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]


@pytest.mark.parametrize("shell", SHELLS)
def test_only_git_missing_on_apt_names_only_git(sandbox, shell):
    bare(sandbox, "Linux", "apt-get", "python3")

    done = warn(sandbox, shell)

    assert done.returncode == 0, done.stderr
    assert MISSING_LINE.format(tools="git") in done.stderr
    assert "run: sudo apt install git\n" in done.stderr


@pytest.mark.parametrize("shell", SHELLS)
def test_other_linux_names_the_package_manager_and_no_apt(sandbox, shell):
    bare(sandbox, "Linux")

    done = warn(sandbox, shell)

    assert done.returncode == 0, done.stderr
    assert "install them with the package manager of your system" in done.stderr
    assert "sudo apt" not in done.stderr


def macos_stubs(sandbox: Sandbox, xcode_select: str) -> Path:
    bare(sandbox, "Darwin")
    for name in ("git", "python3"):
        write_exe(sandbox.bin / name, 'echo "stub ran" >> "$CALLS"')
    write_exe(sandbox.bin / "xcode-select", xcode_select)
    return copy_with(sandbox.root, XCODE_STUBS=str(sandbox.bin))


@pytest.mark.parametrize("shell", SHELLS)
def test_macos_stubs_without_command_line_tools_count_as_missing_and_never_run(sandbox, shell):
    script = macos_stubs(sandbox, "exit 2")

    done = warn(sandbox, shell, script)

    assert done.returncode == 0, done.stderr
    assert MISSING_LINE.format(tools="git python3") in done.stderr
    assert "to install them, run: xcode-select --install" in done.stderr
    assert "stub ran" not in sandbox.calls()
    assert sandbox.calls() == ["uv tool install --python 3.14 hage==0.1.0"]


@pytest.mark.parametrize("shell", SHELLS)
def test_macos_with_command_line_tools_gives_no_warning(sandbox, shell):
    developer = sandbox.root / "CommandLineTools"
    for name in ("git", "python3"):
        write_exe(developer / "usr" / "bin" / name, "")
    script = macos_stubs(sandbox, f'echo "{developer}"')

    done = warn(sandbox, shell, script)

    assert done.returncode == 0, done.stderr
    assert "warning" not in done.stderr
    assert "stub ran" not in sandbox.calls()


@pytest.mark.parametrize("shell", SHELLS)
def test_git_and_python3_present_gives_no_warning(sandbox, shell):
    bare(sandbox, "Linux", "git", "python3")

    done = warn(sandbox, shell)

    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
