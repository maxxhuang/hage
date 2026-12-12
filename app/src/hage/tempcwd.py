"""Whether a session works in a temporary folder: agents and tests start real sessions
there, and they are noise in the fleet."""

from __future__ import annotations

import functools
import tempfile
from collections.abc import Iterable
from pathlib import Path

TEMP_ROOTS = ("/tmp", "/private/tmp", "/private/var/folders")


def temp_roots() -> list[Path]:
    return [Path(p).resolve() for p in (*TEMP_ROOTS, tempfile.gettempdir())]


def is_temp_cwd(cwd: str | None, roots: Iterable[Path] | None = None) -> bool:
    if not cwd:
        return False
    path = _resolved(cwd)
    return any(path.is_relative_to(root) for root in (temp_roots() if roots is None else roots))


@functools.lru_cache(maxsize=4096)
def _resolved(cwd: str) -> Path:
    return Path(cwd).resolve()
