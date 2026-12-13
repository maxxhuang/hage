"""The version of the hage that runs, against the one installed on disk (#686)."""

from __future__ import annotations

import contextlib
import importlib.metadata
import re
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

_DOTTED = re.compile(r"\d+(?:\.\d+)+")
_NUMBERS = re.compile(r"\d+(?:\.\d+)*")


def numbers(text: str | None) -> tuple[int, ...] | None:
    """The first dotted version in `text`, as numbers: `uv 0.9.13 (abc)` gives (0, 9, 13)."""
    found = _DOTTED.search(text or "")
    return tuple(int(part) for part in found.group(0).split(".")) if found else None


def exact_numbers(text: str) -> tuple[int, ...] | None:
    """A version of numbers and dots only; None for a pre-release or any other form."""
    if not _NUMBERS.fullmatch(text):
        return None
    return tuple(int(part) for part in text.split("."))


def installed() -> str:
    """The version on disk now. An update changes it before the running hage restarts."""
    try:
        return version("hage")
    except PackageNotFoundError:
        return "unknown"


# Read once per process: a daemon keeps the code it loaded until it restarts.
RUNNING = installed()
LOADED_AT = time.time()
# The folder of the code this process loaded: `hage daemon status` compares it with the install.
CODE_PATH = str(Path(__file__).resolve().parent)


def code_changed_at() -> float | None:
    """When hage's code last changed on disk: its source files, and the install record that
    each install writes, since a wheel keeps the build's own file times."""
    times = [p.stat().st_mtime for p in Path(__file__).resolve().parent.rglob("*.py")]
    with contextlib.suppress(importlib.metadata.PackageNotFoundError, OSError):
        dist = importlib.metadata.distribution("hage")
        times += [
            dist.locate_file(f).stat().st_mtime for f in dist.files or () if f.name == "INSTALLER"
        ]
    return max(times, default=None)


def mismatch(running: str | None, loaded_at: float | None = None) -> dict[str, Any] | None:
    """The running and the installed version, with the line to show, when they differ, or when
    the code on disk changed after the daemon loaded its code (`loaded_at`). A daemon too old to
    report its version gives `running` None."""
    current = installed()
    changed = code_changed_at() if loaded_at is not None else None
    stale = changed is not None and loaded_at is not None and changed > loaded_at
    if running == current and not stale:
        return None
    named = running or "an older version"
    if running == current:
        why = "but its code changed on disk since it started"
    else:
        why = f"installed is {current}"
    text = f"hage is running {named}, {why}. Run `hage update` to finish."
    return {"running": running, "installed": current, "text": text, "why": why}
