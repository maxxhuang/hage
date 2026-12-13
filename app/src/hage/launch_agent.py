"""The macOS LaunchAgents that keep the daemon (#764) and `hage web` (#908) up. `hage daemon install`
and `hage web install` write a plist and load it; their `uninstall` commands and `hage uninstall`
unload it and remove the plist.

The plist folder (`HAGE_LAUNCH_AGENTS_DIR`) and the `launchctl` on PATH are the seams: a test
fakes both, so no test loads a job or writes the real folder."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .paths import is_default_home

LABEL = "com.hage.daemon"
WEB_LABEL = "com.hage.web"
AGENTS_DIR_ENV = "HAGE_LAUNCH_AGENTS_DIR"
LAUNCHCTL_LIMIT = 10.0
# `launchctl` exits with this when no job of the label is loaded.
NOT_LOADED = 113
START_WAIT = 15.0
# launchd lists a stopping job until its process exits; it kills the process after its default
# ExitTimeOut of 20 s.
UNLOAD_WAIT = 25.0
# The agent binaries that a daemon reads when it starts. A launchd job does not inherit the shell's
# environment, so the install carries these. Test seams that point writes elsewhere never persist.
AGENT_ENVS = (
    "HAGE_AGY",
    "HAGE_CLAUDE_ACP",
    "HAGE_CODEX",
    "HAGE_CURSOR",
    "HAGE_OMP",
    "HAGE_PI",
    "HAGE_PI_ACP",
)


def supported() -> bool:
    return sys.platform == "darwin"


def serves(home: Path) -> bool:
    """A LaunchAgent serves the default home only: its label is one per machine."""
    return is_default_home(home)


def plist_path(label: str = LABEL) -> Path:
    folder = os.environ.get(AGENTS_DIR_ENV)
    base = Path(folder) if folder else Path.home() / "Library" / "LaunchAgents"
    return base / f"{label}.plist"


def agent_env(source: Mapping[str, str]) -> dict[str, str]:
    return {name: source[name] for name in AGENT_ENVS if source.get(name)}


def plist_body(
    *, python: str, path_env: str, stderr: Path, env: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "hage", "daemon"],
        "EnvironmentVariables": {"PATH": path_env, **(env or {})},
        "KeepAlive": True,
        "RunAtLoad": True,
        "StandardOutPath": str(stderr),
        "StandardErrorPath": str(stderr),
    }


def web_plist_body(
    *, python: str, path_env: str, port: int, log: Path, env: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        "Label": WEB_LABEL,
        "ProgramArguments": [python, "-m", "hage", "web", "--port", str(port)],
        "EnvironmentVariables": {"PATH": path_env, **(env or {})},
        "KeepAlive": True,
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }


class PlistConflict(Exception):
    """The plist on disk differs from the body this install writes, and `force` is off."""

    def __init__(self, path: Path, changed: list[str], job: str = "daemon") -> None:
        self.path = path
        self.changed = changed
        super().__init__(
            f"{path} differs from what this install writes ({', '.join(changed)}). Nothing was"
            f" changed. Run `hage {job} install --force` to replace it (the old file is kept as"
            f" {path.name}.bak), or `hage {job} uninstall` first, then install again."
        )


def differences(path: Path, body: dict[str, Any]) -> list[str]:
    try:
        old = plistlib.loads(path.read_bytes())
    except OSError, ValueError:
        return ["not a readable plist"]
    if not isinstance(old, dict):
        return ["not a plist dictionary"]
    if old == body:
        return []
    names: list[str] = []
    for key in sorted(set(old) | set(body)):
        before, after = old.get(key), body.get(key)
        if before == after:
            continue
        if key == "EnvironmentVariables" and isinstance(before, dict) and isinstance(after, dict):
            names += [
                f"EnvironmentVariables.{name}"
                for name in sorted(set(before) | set(after))
                if before.get(name) != after.get(name)
            ]
        else:
            names.append(key)
    return names


def write_body(
    body: dict[str, Any], *, label: str = LABEL, job: str = "daemon", force: bool = False
) -> dict[str, Any]:
    """Write the plist of `label`. One that differs from `body` stays unless `force`; with `force`
    it moves to `<name>.bak` first. An identical one is written again with no backup."""
    path = plist_path(label)
    changed: list[str] = []
    backup = None
    if path.exists():
        changed = differences(path, body)
        if changed and not force:
            raise PlistConflict(path, changed, job)
        if changed:
            backup = path.with_name(f"{path.name}.bak")
            os.replace(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(body))
    return {"plist": path, "backup": backup, "changed": changed}


def write_plist(
    *,
    python: str,
    path_env: str,
    stderr: Path,
    env: Mapping[str, str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    return write_body(
        plist_body(python=python, path_env=path_env, stderr=stderr, env=env), force=force
    )


def write_web_plist(
    *,
    python: str,
    path_env: str,
    port: int,
    log: Path,
    env: Mapping[str, str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    body = web_plist_body(python=python, path_env=path_env, port=port, log=log, env=env)
    return write_body(body, label=WEB_LABEL, job="web", force=force)


def remove_plist(label: str = LABEL) -> bool:
    path = plist_path(label)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def launchctl(*args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(
            ["launchctl", *args],
            capture_output=True,
            text=True,
            timeout=LAUNCHCTL_LIMIT,
            check=False,
        )
    except FileNotFoundError:
        return 127, "launchctl is not on PATH"
    except subprocess.TimeoutExpired:
        return 124, "launchctl did not return"
    return done.returncode, (done.stderr or done.stdout).strip()


def unload(label: str = LABEL) -> tuple[bool, str]:
    """Stop the job, forget it, and wait until launchd no longer lists it. A job that is not loaded
    is unloaded already."""
    code, text = launchctl("bootout", f"gui/{os.getuid()}/{label}")
    if code == NOT_LOADED:
        return True, text
    if code != 0:
        return False, text
    deadline = time.monotonic() + UNLOAD_WAIT
    while print_job(label)[0] != NOT_LOADED:
        if time.monotonic() >= deadline:
            return False, f"launchd still lists {label} {UNLOAD_WAIT:.0f} s after bootout"
        time.sleep(0.2)
    return True, ""


def stop(label: str = LABEL) -> tuple[bool, str]:
    """Disable the job, so that a login does not load it again, then unload it."""
    code, text = launchctl("disable", f"gui/{os.getuid()}/{label}")
    if code != 0:
        return False, text
    return unload(label)


def load(label: str = LABEL) -> tuple[bool, str]:
    """Enable the job, then load it: `stop` leaves it disabled."""
    launchctl("enable", f"gui/{os.getuid()}/{label}")
    code, text = launchctl("bootstrap", f"gui/{os.getuid()}", str(plist_path(label)))
    return code == 0, text


def print_job(label: str = LABEL) -> tuple[int, str]:
    """`launchctl print` of the job: 0 when it is loaded, NOT_LOADED when it is not."""
    return launchctl("print", f"gui/{os.getuid()}/{label}")


def plist_port(label: str = LABEL) -> int | None:
    """The `--port` that the plist's ProgramArguments name, or None when it names none."""
    try:
        body = plistlib.loads(plist_path(label).read_bytes())
    except OSError, ValueError:
        return None
    arguments = body.get("ProgramArguments", []) if isinstance(body, dict) else []
    if "--port" not in arguments:
        return None
    index = arguments.index("--port")
    try:
        return int(arguments[index + 1])
    except IndexError, ValueError:
        return None
