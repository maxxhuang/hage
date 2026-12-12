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
        **env: str,
    ) -> subprocess.CompletedProcess[str]:
        full_env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "CALLS": str(self.calls_file),
            "FAKE_UV_VERSION": uv_version,
            "FAKE_TOOL_DIR": str(self.tool_dir),
            **env,
        }
        return subprocess.run(
            [shell, str(script)],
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
def test_install_ends_with_doctor_when_hage_is_on_path(sandbox, shell):
    write_exe(sandbox.bin / "hage", 'echo "hage $*" >> "$CALLS"\n')

    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls() == [
        "uv tool install --python 3.14 hage==0.1.0",
        "hage doctor --problems",
    ]


@pytest.mark.parametrize("shell", SHELLS)
def test_doctor_problems_do_not_fail_the_install(sandbox, shell):
    write_exe(sandbox.bin / "hage", 'echo "hage $*" >> "$CALLS"\nexit 1\n')

    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert sandbox.calls()[-1] == "hage doctor --problems"


@pytest.mark.parametrize("shell", SHELLS)
def test_install_says_how_to_put_hage_on_path_when_it_is_missing(sandbox, shell):
    done = sandbox.run(shell, HAGE_VERSION="0.1.0")

    assert done.returncode == 0, done.stderr
    assert "uv tool update-shell" in done.stdout
