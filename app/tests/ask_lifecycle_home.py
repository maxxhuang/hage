"""The scratch home where the ask-lifecycle agents run, and the one-time sign-in in it.

claude, omp, pi and agy run under this home once a person has signed each one in here. The
sign-in is done by hand; `just ask-lifecycle-home` prints the steps. This module never reads or
copies a login file: `signed-in` only checks that the file exists, then writes a mark.

Stdlib only, so `python3 app/tests/ask_lifecycle_home.py` runs without the test environment.
"""

from __future__ import annotations

import os
import shlex
import sys
from datetime import datetime
from pathlib import Path

HOME_ENV = "HAGE_ASK_LIFECYCLE_HOME"
AGENTS = ("claude", "omp", "pi", "agy")
# Variables that point an agent's state outside HOME. Every isolated agent runs without them.
UNSET = ("CLAUDE_CONFIG_DIR", "PI_CODING_AGENT_DIR", "OMP_PROFILE", "PI_PROFILE")
# agy keeps its login in a file under HOME only with this set (its binary names the variable).
EXTRA_ENV = {"agy": {"AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}}
# The login file each agent writes, where measured. The others are marked without a file check.
LOGIN_FILES = {"omp": ".omp/agent/agent.db", "pi": ".pi/agent/auth.json"}
# The command for the one-time sign-in of each agent.
SIGN_IN_COMMANDS = {
    "claude": ["claude"],
    "omp": ["omp", "login"],
    "pi": ["pi"],
    "agy": ["agy", "login"],
}
SIGN_IN_STEPS = {
    "claude": [
        "Pick a theme.",
        'At "Managed settings require approval", choose "Yes, I trust these settings".',
        "At the folder trust prompt, choose yes.",
        "Type /login and finish the browser sign-in.",
        "Type /exit.",
    ],
    "omp": ["Pick a provider and finish its sign-in."],
    "pi": ["Type /login, pick a provider and finish its sign-in.", "Type /quit."],
    "agy": [
        'At the "Do you trust" prompt for the folder, choose yes.',
        "Finish the sign-in, then exit agy.",
    ],
}
MARK_DIR = ".signed-in"
DEFAULT_HOME = (".local", "share", "hage-ask-lifecycle", "home")


class SignInError(ValueError):
    """An agent cannot be marked signed in yet."""


def home_root() -> Path:
    chosen = os.environ.get(HOME_ENV)
    if chosen:
        return Path(os.path.abspath(os.path.expanduser(chosen)))
    return Path(os.path.expanduser("~")).joinpath(*DEFAULT_HOME)


def _known(agent: str) -> str:
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent!r}; one of {', '.join(AGENTS)}")
    return agent


def agent_env(agent: str, home: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    """The variables an agent runs with under `home`, and the variables it must not have."""
    _known(agent)
    return {"HOME": str(home), **EXTRA_ENV.get(agent, {})}, UNSET


def launch_prefix(agent: str, home: Path) -> list[str]:
    env, unset = agent_env(agent, home)
    return [
        "env",
        *(arg for name in unset for arg in ("-u", name)),
        *(f"{key}={value}" for key, value in env.items()),
    ]


def _mark(home: Path, agent: str) -> Path:
    return home / MARK_DIR / agent


def signed_in(agent: str, home: Path) -> bool:
    return _mark(home, _known(agent)).is_file()


def mark_signed_in(agent: str, home: Path) -> None:
    _known(agent)
    if not home.is_dir():
        raise SignInError(f"the home {home} does not exist: run just ask-lifecycle-home")
    login = LOGIN_FILES.get(agent)
    if login and not (home / login).is_file():
        raise SignInError(f"{agent}: no {login} under {home}; finish the sign-in step first")
    _mark(home, agent).parent.mkdir(exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    _mark(home, agent).write_text(f"signed in {stamp}\n")


def mark_signed_out(agent: str, home: Path) -> None:
    _mark(home, _known(agent)).unlink(missing_ok=True)


def prepare(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    home.chmod(0o700)


def not_isolated_reason(agent: str, home: Path) -> str:
    _known(agent)
    if not home.is_dir():
        return f"the home {home} does not exist"
    return f"no sign-in in {home}"


def status_lines(home: Path) -> list[str]:
    if not home.is_dir():
        return [f"the home {home} does not exist: run just ask-lifecycle-home"]
    return [
        f"{agent:<7}  {'signed in' if signed_in(agent, home) else 'not signed in'}"
        for agent in AGENTS
    ]


def sign_in_steps(home: Path) -> str:
    lines = [f"ask-lifecycle home: {home}", *(f"  {line}" for line in status_lines(home))]
    if not home.is_dir():
        return "\n".join(lines)
    pending = [agent for agent in AGENTS if not signed_in(agent, home)]
    if not pending:
        lines += ["", "All four agents are signed in. Run a test to prove each sign-in."]
        return "\n".join(lines)
    lines += [
        "",
        "One-time sign-in. Run each step in its own terminal, from an empty folder that is not a",
        "repository. Each command sets HOME to the home above, so the sign-in stays there.",
        "Do not copy a login file into the home.",
    ]
    for number, agent in enumerate(pending, start=1):
        command = shlex.join(launch_prefix(agent, home) + SIGN_IN_COMMANDS[agent])
        lines += [
            "",
            f"{number}. {agent}",
            f"   {command}",
            *(f"   - {step}" for step in SIGN_IN_STEPS[agent]),
            f"   Then run: just ask-lifecycle-home signed-in {agent}",
        ]
    lines += [
        "",
        "claude and agy have no login file this step can check, so their mark is your word that",
        "the sign-in worked. A test run proves it. A sign-in that expires makes its tests NOT RUN",
        "with the reason: sign in again, then run the signed-in command again.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    try:
        if not args or args == ["prepare"]:
            home = home_root()
            prepare(home)
            print(sign_in_steps(home))
            return 0
        if args == ["status"]:
            print("\n".join(status_lines(home_root())))
            return 0
        if len(args) == 2 and args[0] in ("signed-in", "signed-out") and args[1] in AGENTS:
            home = home_root()
            if args[0] == "signed-in":
                mark_signed_in(args[1], home)
            else:
                mark_signed_out(args[1], home)
            print(f"{args[1]}: {args[0]}")
            return 0
    except SignInError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        "usage: ask_lifecycle_home.py [prepare | status | signed-in <agent> | signed-out <agent>]"
        f" with agent one of {', '.join(AGENTS)}",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
