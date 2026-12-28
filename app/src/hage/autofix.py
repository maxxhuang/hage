"""The automatic fixes of `hage doctor` checks that `hage setup` runs (#672).

A check holds an `AutoFix`; this module holds the shared work: npm, Homebrew and Node.js, hage's
hook and skill, Toad, the first update check, the LaunchAgents, the macOS command-line tools. A
`run` returns the line that `hage setup` prints for it and raises `FixFailed` with the last line
of the tool's error when it fails. A fix that changes the system outside hage's own folders is
`outside`: `hage setup` asks before it runs one.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TextIO

from . import launch_agent, toad, update_check
from .adapters.base import HookPart, install_hook
from .paths import Paths

TOOL_LIMIT = 900.0
INSTALLER_LIMIT = 1800.0

HOMEBREW_COMMAND = '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
BREW_PATHS = "/opt/homebrew/bin/brew /usr/local/bin/brew"
NODE_STEP = (
    "install Node.js with npm (Debian/Ubuntu: sudo apt install nodejs npm; or install Homebrew"
    " from https://brew.sh and run: brew install node), then run: hage setup"
)


class FixFailed(Exception):
    """A fix that did not work; the text is what the person reads. `command` is what they run
    instead, when it is not the command of the fix."""

    def __init__(self, text: str, command: str = "") -> None:
        super().__init__(text)
        self.command = command


def _unblocked(paths: Paths) -> str | None:
    return None


def _no_steps(paths: Paths) -> tuple[AutoFix, ...]:
    return ()


@dataclass(frozen=True)
class AutoFix:
    """What `hage setup` does for an unmet check. One run per `key`: several checks share a fix."""

    key: str
    # "install pi-acp 0.0.34 with npm": the fix text of the doctor row and of a failure line.
    words: str
    run: Callable[[Paths], str]
    # Why the fix cannot run here (no way to get npm), else None.
    blocked: Callable[[Paths], str | None] = _unblocked
    # A job that runs at login; `--no-service` skips it.
    service: bool = False
    # It stops the daemon, which ends the process of every session hage drives.
    restarts_daemon: bool = False
    # It changes the system outside hage's own folders, so `hage setup` asks first.
    outside: bool = False
    # The exact command, for the question and the reminder.
    command: str = ""
    # The short name in the start line and the question: "claude hook", "Node.js".
    label: str = ""
    # The question for an outside fix, when "Install <label> now with: <command>?" is not it.
    question: str = ""
    # The outside fixes that must come first and are not done yet (Node.js before npm).
    before: Callable[[Paths], tuple[AutoFix, ...]] = _no_steps

    @property
    def name(self) -> str:
        return self.label or self.words


@dataclass
class Session:
    """What a `hage setup` run lends to its fixes: yes to all, and the terminal (read, write)
    for a child that talks to the person (the Homebrew installer asks for the sudo password)."""

    yes: bool = False
    tty: tuple[TextIO, TextIO] | None = None


SESSION = Session()


def new_run(yes: bool = False, tty: tuple[TextIO, TextIO] | None = None) -> None:
    global SESSION
    SESSION = Session(yes, tty)


def _on_tty() -> dict[str, TextIO | int]:
    """The child's stdin, stdout and stderr: the terminal when it is a real one."""
    if SESSION.tty is None:
        return {"stdin": subprocess.DEVNULL}
    reader, writer = SESSION.tty
    try:
        reader.fileno(), writer.fileno()
    except OSError, ValueError:
        return {"stdin": subprocess.DEVNULL}
    return {"stdin": reader, "stdout": writer, "stderr": writer}


def last_line(text: str) -> str:
    return next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")


def run_tool(argv: list[str], limit: float = TOOL_LIMIT, env: dict[str, str] | None = None) -> str:
    """The tool's output; a failure raises `FixFailed` with its last error line."""
    name = os.path.basename(argv[0])
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=limit,
            check=False,
            env={**os.environ, **(env or {})},
        )
    except subprocess.TimeoutExpired:
        raise FixFailed(f"{name} did not finish in {limit:.0f} s") from None
    except OSError as exc:
        raise FixFailed(f"could not run {name}: {exc}") from None
    if done.returncode != 0:
        said = last_line(done.stderr) or last_line(done.stdout) or f"exited {done.returncode}"
        raise FixFailed(said)
    return done.stdout


# -- Node.js and npm ----------------------------------------------------------------------


def _homebrew() -> AutoFix:
    return AutoFix(
        "homebrew",
        "install Homebrew",
        _install_homebrew,
        outside=True,
        command=HOMEBREW_COMMAND,
        label="Homebrew",
        question="Node.js needs Homebrew. Install Homebrew now (it asks for your password)?",
    )


def _install_homebrew(paths: Paths) -> str:
    """The installer asks the person (sudo, Enter) on their terminal; with yes to all it asks
    nothing."""
    env = {**os.environ, **({"NONINTERACTIVE": "1"} if SESSION.yes else {})}
    try:
        done = subprocess.run(
            ["/bin/sh", "-c", HOMEBREW_COMMAND],
            **_on_tty(),
            env=env,
            timeout=INSTALLER_LIMIT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FixFailed(f"the Homebrew installer did not run: {exc}") from None
    if done.returncode != 0:
        raise FixFailed(f"the Homebrew installer exited {done.returncode}")
    if not find_brew():
        raise FixFailed("brew is still not on PATH after the Homebrew installer")
    return "installed Homebrew"


def find_brew() -> str | None:
    """The `brew` on PATH, else the one in the folders where the Homebrew installer puts it
    (HAGE_BREW_PATHS names others). It changes nothing: `hage doctor` calls it too."""
    if found := shutil.which("brew"):
        return found
    for brew in os.environ.get("HAGE_BREW_PATHS", BREW_PATHS).split():
        if os.access(brew, os.X_OK):
            return brew
    return None


def _brew_on_path() -> None:
    """Put brew's folder on this process's PATH, for the node and npm that brew installs."""
    if (brew := find_brew()) and not shutil.which("brew"):
        os.environ["PATH"] = os.path.dirname(brew) + os.pathsep + os.environ["PATH"]


def _before_node(paths: Paths) -> tuple[AutoFix, ...]:
    return () if find_brew() or sys.platform != "darwin" else (_homebrew(),)


def _node() -> AutoFix:
    return AutoFix(
        "node",
        "install Node.js with Homebrew",
        _install_node,
        _node_blocked,
        outside=True,
        command="brew install node",
        label="Node.js",
        before=_before_node,
    )


def _node_blocked(paths: Paths) -> str | None:
    return None if find_brew() or sys.platform == "darwin" else NODE_STEP


def _install_node(paths: Paths) -> str:
    _brew_on_path()
    run_tool(["brew", "install", "node"], INSTALLER_LIMIT, {"HOMEBREW_NO_ENV_HINTS": "1"})
    if shutil.which("npm") is None:
        raise FixFailed("npm is still not on PATH after brew install node")
    return "installed Node.js with Homebrew"


def npm_blocked(paths: Paths) -> str | None:
    """Why npm cannot be had here: no npm, and no Homebrew to get Node.js with."""
    return None if shutil.which("npm") else _node_blocked(paths)


def _before_npm(paths: Paths) -> tuple[AutoFix, ...]:
    return () if shutil.which("npm") else (_node(),)


def _words(spec: str) -> str:
    name, _, version = spec.rpartition("@")
    return f"{name} {version}" if name else spec.rsplit("/", 1)[-1]


def npm_global(spec: str) -> str:
    """`npm install -g <spec>`."""
    run_tool(["npm", "install", "-g", spec])
    return f"installed {_words(spec)} with npm"


def npm_fix(key: str, spec: str, label: str | None = None) -> AutoFix:
    """The automatic fix of a package that npm installs globally, `key` its short name. With no
    npm, Node.js comes first (Homebrew, when the system has it or can have it)."""
    version = spec.rpartition("@")[2] if spec.rpartition("@")[0] else ""
    return AutoFix(
        f"npm:{key}",
        f"install {key}{f' {version}' if version else ''} with npm",
        lambda paths: npm_global(spec),
        npm_blocked,
        outside=True,
        command=f"npm install -g {spec}",
        label=label or key,
        before=_before_npm,
    )


# -- the macOS command-line tools ----------------------------------------------------------


def xcode_fix() -> AutoFix:
    return AutoFix(
        "xcode-tools",
        "install the macOS command-line tools",
        _install_xcode,
        outside=True,
        command="xcode-select --install",
        label="the Xcode Command Line Tools (git, python3)",
    )


def _install_xcode(paths: Paths) -> str:
    """It opens a dialog and returns; the install runs on after this command ends."""
    run_tool(["xcode-select", "--install"])
    return "opened the macOS command-line tools installer; when it finishes, run hage setup again"


# -- inside hage's own scope ---------------------------------------------------------------


def hook_fix(agent: str) -> AutoFix:
    """hage's hook, extension and skill for one agent: what `hage hook install` writes."""
    return AutoFix(
        f"hook:{agent}",
        f"install hage's {agent} hook",
        lambda paths: _install_hook(paths, agent),
        label=f"{agent} hook",
    )


def _install_hook(paths: Paths, agent: str) -> str:
    from .agents import registry

    adapters, _ = registry(paths)
    part: HookPart | None = adapters[agent].hook if agent in adapters else None
    if part is None:
        raise FixFailed(f"{agent} has no hook to install, or its extension is off")
    result = install_hook(part, paths.home, paths.socket)
    return f"installed hage's {agent} hook" + (" and skill" if result.get("skill") else "")


def toad_fix() -> AutoFix:
    return AutoFix(
        "toad",
        f"install Toad {toad.VERSION} with uv",
        _install_toad,
        lambda paths: None if shutil.which("uv") else "install uv, then run: hage setup",
        label="Toad",
    )


def _install_toad(paths: Paths) -> str:
    installed = "batrachian-toad" in run_tool(["uv", "tool", "list"])
    pin = f"batrachian-toad=={toad.VERSION}"
    run_tool(["uv", "tool", "install", *(["--force"] if installed else []), pin])
    return f"installed Toad {toad.VERSION} with uv"


def update_check_fix() -> AutoFix:
    return AutoFix(
        "update-check",
        "run the first update check",
        _first_update_check,
        update_check.off_reason,
        label="update check",
    )


def _first_update_check(paths: Paths) -> str:
    record = asyncio.run(update_check.run_check(paths))
    if record.get("error"):
        raise FixFailed(f"the update check failed: {record['error']}")
    return "ran the first update check"


def service_fix(name: str) -> AutoFix:
    """The LaunchAgent that keeps `hage daemon` or `hage web` up at login."""
    return AutoFix(
        f"service:{name}",
        f"keep hage {name} up at login with a LaunchAgent",
        lambda paths: _install_service(paths, name),
        service=True,
        restarts_daemon=name == "daemon",
        label=f"{name} at login",
    )


def _job(paths: Paths, name: str) -> launch_agent.Job:
    from .web_agent import DEFAULT_PORT

    path, env = os.environ.get("PATH", ""), launch_agent.agent_env(os.environ)
    if name == "daemon":
        return launch_agent.daemon_job(
            python=sys.executable, path_env=path, stderr=paths.daemon_stderr, env=env
        )
    return launch_agent.web_job(
        python=sys.executable, path_env=path, port=DEFAULT_PORT, log=paths.web_stderr, env=env
    )


def _install_service(paths: Paths, name: str) -> str:
    """The code of `hage daemon install` and `hage web install`, unless the job already runs
    the plist that install would write: the install restarts it."""
    from .cli import _caller_facts, _launch_agent
    from .web_agent import DEFAULT_PORT
    from .web_agent import run as web_run

    if not launch_agent.supported() or not launch_agent.serves(paths.home):
        raise FixFailed(f"a LaunchAgent serves the default home on macOS only ({name})")
    job = _job(paths, name)
    plist = launch_agent.plist_path(job.label)
    if (
        plist.exists()
        and not launch_agent.differences(plist, job.body)
        and launch_agent.print_job(job.label)[0] == 0
    ):
        return f"the {name} LaunchAgent is already installed and loaded"
    if plist.exists() and (changed := launch_agent.differences(plist, job.body)):
        raise FixFailed(
            f"{plist} differs from what this install writes ({', '.join(changed)})",
            f"hage {name} install --force",
        )
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        if name == "daemon":
            code = asyncio.run(_launch_agent(paths, "install"))
        else:
            code = asyncio.run(
                web_run(
                    paths, "install", port=DEFAULT_PORT, force=False, caller_facts=_caller_facts
                )
            )
    if code != 0:
        raise FixFailed(last_line(err.getvalue()) or last_line(out.getvalue()) or f"exit {code}")
    return f"installed the {name} LaunchAgent"
