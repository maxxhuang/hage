"""The install step of `hage update` (#688): the new code for the install channel, the companions
that hage pins, and the store facts that a rollback needs.

Each step runs in a thread: `uv` and `git` can take minutes, and the drain renews while they run.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import dependencies, install, toad, version_check
from .adapters.base import AgentAdapter
from .install import InstallChannel
from .paths import Paths

UV_MINIMUM = (0, 9, 13)
COMMAND_LIMIT = 900.0


class InstallError(RuntimeError):
    pass


@dataclass(frozen=True)
class Installed:
    before: InstallChannel
    # source: the commit before the pull, the checkout's git root, and what was done
    before_sha: str | None = None
    root: Path | None = None
    pulled: bool = False
    reinstalled: bool = False
    note: str = ""
    companions: tuple[str, ...] = ()


def check_uv() -> None:
    if shutil.which("uv") is None:
        raise InstallError("uv is not on PATH; hage update needs uv 0.9.13 or later")
    found = _uv_version()
    if found is None or found < UV_MINIMUM:
        raise InstallError(
            "hage update needs uv 0.9.13 or later"
            f" (found {'.'.join(map(str, found)) if found else 'none'}); run `uv self update`"
        )


def _uv_version() -> tuple[int, ...] | None:
    return version_check.numbers(_capture(["uv", "--version"]))


def install_release() -> str:
    """`uv tool upgrade hage`; a pin in the receipt (from a rollback) blocks that, so the
    tool is installed again without it."""
    tool = _tool()
    pinned = any(
        "specifier" in req for req in tool.get("requirements", []) if req.get("name") == "hage"
    )
    if not pinned:
        _uv(["tool", "upgrade", "hage"])
        return "upgraded hage"
    _uv(["tool", "install", *_python(tool), "hage@latest"])
    return "installed the latest hage without the pin of the rollback"


def install_source(before: InstallChannel) -> Installed:
    """`git pull --ff-only` when the checkout is a clean `main` that can fast-forward; a
    reinstall when `app/pyproject.toml` changed. Never stashes, resets or switches branch."""
    checkout = before.checkout
    top = install.git_out(checkout, "rev-parse", "--show-toplevel") if checkout else None
    if checkout is None or top is None:
        raise InstallError(f"the checkout at {checkout} is not a git work tree")
    root = Path(top)
    before_sha = install.git_out(root, "rev-parse", "HEAD")
    skipped = _pull(root, before)
    after_sha = install.git_out(root, "rev-parse", "HEAD")
    pulled = before_sha != after_sha
    note = skipped or ("pulled main" if pulled else "main is up to date")
    changed = _changed(root, checkout, before_sha, after_sha)
    stale = dependencies.source_problems(before)
    reinstalled = changed or bool(stale)
    if reinstalled:
        tool = _tool()
        spec = editable_spec(checkout)
        _uv(["tool", "install", *_python(tool), "--reinstall", "--editable", spec])
        cause = "a changed pyproject.toml" if changed else "dependencies out of date"
        note = f"{note}; reinstalled for {cause}"
    return Installed(
        before,
        before_sha=before_sha,
        root=root,
        pulled=pulled,
        reinstalled=reinstalled,
        note=note,
    )


def editable_spec(checkout: Path) -> str:
    """The checkout to install, with the extras that the install was made with."""
    extras = dependencies.receipt_extras()
    return f"{checkout}[{','.join(extras)}]" if extras else str(checkout)


def _pull(root: Path, before: InstallChannel) -> str | None:
    if blocked := install.pull_skip(before):
        return f"pull skipped: {blocked}"
    done = install.git(root, "pull", "--ff-only", timeout=COMMAND_LIMIT)
    if done is None or done.returncode != 0:
        return "pull skipped: main cannot fast-forward"
    return None


def _changed(root: Path, checkout: Path, before: str | None, after: str | None) -> bool:
    if before is None or after is None or before == after:
        return False
    rel = Path(os.path.realpath(checkout)).relative_to(root) / "pyproject.toml"
    done = install.git(
        root, "diff", "--quiet", before, after, "--", str(rel), timeout=COMMAND_LIMIT
    )
    return done is None or done.returncode != 0


def reinstall_release(version: str) -> None:
    _uv(["tool", "install", *_python(_tool()), f"hage=={version}"])


def install_companions(adapters: Mapping[str, AgentAdapter]) -> list[str]:
    """Toad, and each agent's companion (`upgrade_companion`), only where it is installed by
    its own package manager and its version differs from the pin. A failure is a warning,
    never a reason to stop."""
    return _each(_steps(adapters, _toad, lambda a: a.upgrade_companion), "could not upgrade")


def companion_plans(adapters: Mapping[str, AgentAdapter]) -> list[str]:
    """The companions that differ from their pin, read with no install (`hage update --check`).
    A companion that cannot be read is a line too: an update must not skip on a guess."""
    return _each(_steps(adapters, _toad_plan, lambda a: a.companion_plan), "could not read")


def _steps(
    adapters: Mapping[str, AgentAdapter],
    toad_step: Callable[[], str | None],
    step_of: Callable[[AgentAdapter], Callable[[], str | None] | None],
) -> list[tuple[str, Callable[[], str | None]]]:
    steps: list[tuple[str, Callable[[], str | None]]] = [("Toad", toad_step)]
    for name, adapter in adapters.items():
        if (step := step_of(adapter)) is not None:
            steps.append((f"the {name} companion", step))
    return steps


def _each(steps: list[tuple[str, Callable[[], str | None]]], failure: str) -> list[str]:
    lines: list[str] = []
    for label, step in steps:
        try:
            done = step()
        except (InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
            lines.append(f"warning: {failure} {label}: {exc}")
            continue
        if done:
            lines.append(done)
    return lines


def _toad() -> str | None:
    plan = _toad_plan()
    if plan is None:
        return None
    _uv(["tool", "install", f"batrachian-toad=={toad.VERSION}"])
    return f"upgraded {plan}"


def _toad_plan() -> str | None:
    for line in (_capture(["uv", "tool", "list"]) or "").splitlines():
        parts = line.split()
        if parts[:1] == ["batrachian-toad"] and len(parts) > 1:
            installed = parts[1].lstrip("v")
            break
    else:
        return None
    if installed == toad.VERSION:
        return None
    return f"Toad {installed} -> {toad.VERSION}"


def backups(paths: Paths) -> set[str]:
    folder = paths.home / "backups"
    return {p.name for p in folder.glob("hage.db.v*")} if folder.is_dir() else set()


def migrated_backup(paths: Paths, before: set[str], ping: dict[str, Any] | None) -> Path | None:
    """The backup that the failed start made, if it migrated the store. A daemon that answers
    says so in `daemon.ping`; one that does not, left the backup it made in the folder."""
    if ping is not None:
        migration = ping.get("migration") or {}
        return Path(migration["backup"]) if migration.get("backup") else None
    new = sorted(backups(paths) - before)
    return paths.home / "backups" / new[-1] if new else None


def restore_backup(paths: Paths, backup: Path) -> None:
    for name in (paths.db.name, f"{paths.db.name}-wal", f"{paths.db.name}-shm"):
        (paths.db.parent / name).unlink(missing_ok=True)
    shutil.copyfile(backup, paths.db)


def _tool() -> dict[str, Any]:
    return (install.read_receipt() or {}).get("tool", {})


def _python(tool: dict[str, Any]) -> list[str]:
    return ["--python", tool["python"]] if tool.get("python") else []


def _uv(args: list[str]) -> None:
    _run(["uv", *args])


def _capture(command: list[str]) -> str | None:
    try:
        done = _run(command, check=False)
    except OSError, InstallError:
        return None
    return done.stdout if done.returncode == 0 else None


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Output is captured: a failure names its last lines, and the rest goes nowhere."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=COMMAND_LIMIT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InstallError(f"`{' '.join(command)}` did not finish in time") from exc
    if check and done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
        raise InstallError(f"`{' '.join(command)}` failed: {' '.join(tail) or done.returncode}")
    return done
