"""The JSON files hage keeps in its home: read as an object, written in one step."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    """The object in `path`; `{}` when it is missing, unreadable or not an object."""
    try:
        stored = json.loads(path.read_text())
    except OSError, ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def write_atomic(path: Path, data: Any) -> None:
    """Replace `path` with `data` in one step: a reader sees the old file or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
