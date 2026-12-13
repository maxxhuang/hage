"""The dependencies that a source install runs with, read from its checkout and compared with the
distributions of the tool venv (#910).

A checkout can gain a dependency that no `hage update` pulled in. This check finds it. It uses
the standard library only. A requirement with an environment marker is not checked: no marker
evaluator is available here, and a check that a platform does not need would never clear.
"""

from __future__ import annotations

import re
import sys
import tomllib
from collections.abc import Iterable, Mapping
from importlib import metadata
from pathlib import Path
from typing import Any

from . import install, version_check
from .install import InstallChannel

_REQUIREMENT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)")
_CLAUSE = re.compile(r"(==|!=|~=|>=|<=|>|<)\s*(\S+)")


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def installed_versions() -> dict[str, str]:
    """The distributions of this environment, by canonical name."""
    found: dict[str, str] = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if name and dist.version:
            found.setdefault(canonical(name), dist.version)
    return found


def receipt_extras() -> tuple[str, ...]:
    """The extras that the install of hage was made with, from its uv receipt."""
    for requirement in (install.read_receipt() or {}).get("tool", {}).get("requirements", []):
        if requirement.get("name") == "hage":
            return tuple(requirement.get("extras", ()))
    return ()


def required(app: Path, extras: Iterable[str]) -> list[str]:
    """`[project].dependencies` of the checkout, and the ones of each extra asked for."""
    project: dict[str, Any] = tomllib.loads((app / "pyproject.toml").read_text())["project"]
    optional = project.get("optional-dependencies", {})
    chosen = [dep for extra in extras for dep in optional.get(extra, [])]
    return [*project.get("dependencies", []), *chosen]


def problems(requirements: Iterable[str], installed: Mapping[str, str]) -> list[str]:
    """What each requirement lacks: a missing distribution, or one outside its specifier. A
    version that is not numbers and dots (a pre-release, a wildcard) meets any specifier."""
    named: list[str] = []
    for text in requirements:
        if ";" in text:
            continue
        match = _REQUIREMENT.fullmatch(text.strip())
        if match is None:
            continue
        name, specifier = match.group(1), match.group(2).strip()
        have = installed.get(canonical(name))
        if have is None:
            named.append(f"{name} missing")
        elif not all(_holds(have, clause) for clause in specifier.split(",") if clause.strip()):
            named.append(f"{name} {have} installed, needs {specifier}")
    return named


def source_problems(
    channel: InstallChannel,
    installed: Mapping[str, str] | None = None,
    extras: Iterable[str] | None = None,
) -> list[str]:
    """The problems of a source install's dependencies; nothing for any other channel. The
    host's distributions and receipt are read unless a caller passes its own."""
    if channel.channel != "source" or channel.checkout is None:
        return []
    try:
        declared = required(channel.checkout, receipt_extras() if extras is None else extras)
    except (OSError, ValueError, KeyError) as exc:
        return [f"the checkout's pyproject.toml cannot be read: {exc}"]
    return problems(declared, installed_versions() if installed is None else installed)


def start_problem(command: str) -> str | None:
    """The one line that a command prints when its checkout's dependencies are out of date."""
    try:
        channel = install.install_channel()
    except metadata.PackageNotFoundError:
        return None
    named = source_problems(channel)
    if not named:
        return None
    return f"{command}: dependencies out of date ({'; '.join(named)}); run `hage update`"


def start_refused(command: str) -> bool:
    """Prints the one line and returns True when a start must stop for its dependencies."""
    if problem := start_problem(command):
        print(problem, file=sys.stderr)
        return True
    return False


def _holds(have: str, clause: str) -> bool:
    match = _CLAUSE.fullmatch(clause.strip())
    if match is None:
        return True
    op, wanted_text = match.groups()
    got = version_check.exact_numbers(have)
    wanted = version_check.exact_numbers(wanted_text)
    if got is None or wanted is None:
        return True
    order = _order(got, wanted)
    if op == "~=":
        return order >= 0 and _order(got[: len(wanted) - 1], wanted[:-1]) == 0
    return {
        "==": order == 0,
        "!=": order != 0,
        ">=": order >= 0,
        "<=": order <= 0,
        ">": order > 0,
        "<": order < 0,
    }[op]


def _order(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    width = max(len(left), len(right))
    a = left + (0,) * (width - len(left))
    b = right + (0,) * (width - len(right))
    return (a > b) - (a < b)
