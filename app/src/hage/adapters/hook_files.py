"""File work every hook installer shares: the shim copy, a JSON settings file, a backup."""

from __future__ import annotations

import json
import shutil
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from .. import hook_shim

# Set in the process of every agent session hage starts: there the standing text comes by the
# agent's `standing_route`, and the route for sessions hage did not start adds nothing (#531).
STARTED_ENV = "HAGE_STARTED"


class HookFileKind(StrEnum):
    """The name an agent gives the file hage installs, as the status and the errors show it."""

    SHIM = "shim"
    EXTENSION = "extension"
    PLUGIN = "plugin"


class InstallWrite(StrEnum):
    """What an extension install did to its one file."""

    CREATED = "created"
    REWRITTEN = "rewritten"
    CURRENT = "current"


def file_kind(state: dict[str, Any]) -> str:
    """A state without the key reads as a shim; a kind this file does not name passes through."""
    return state.get("kind", HookFileKind.SHIM)


def copy_shim(target: Path) -> None:
    shutil.copyfile(hook_shim.__file__, target)
    target.chmod(0o755)


def shim_current(target: Path) -> bool:
    try:
        return target.read_text() == Path(hook_shim.__file__).read_text()
    except OSError:
        return False


def read_json(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text())
    except OSError, ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def backup(path: Path) -> str | None:
    if not path.exists():
        return None
    copy = path.with_name(f"{path.name}.hage-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copyfile(path, copy)
    return str(copy)
