"""agy's Agent policy (`toolPermission`): whether agy's own dialog still decides a call
after hage's hook allows it.

Measured on agy 1.3.3 (#153, #172, #173): under `request-review` a hook allow only opens
agy's dialog, and only a deny is final; `strict` is taken to gate too (not measured). With the
key in no file agy acts as `request-review`; `--dangerously-skip-permissions` on agy's argv
makes it `always-proceed`. A project file's `toolPermission` has no effect (project files hold
only allow grants). An admin file can override the value (from agy's binary, its shape not
measured), so one hage cannot read a value from makes the policy unknown.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

ADMIN = (
    "/Library/Application Support/Antigravity/admin_settings.json",
    "/etc/antigravity/admin_settings.json",
)
SETTINGS = "~/.gemini/antigravity-cli/settings.json"
# The tests point these elsewhere; ADMIN_ENV holds paths split by os.pathsep.
ADMIN_ENV, SETTINGS_ENV = "HAGE_AGY_ADMIN", "HAGE_AGY_SETTINGS"
KEY = "toolPermission"
SKIP_FLAG = "--dangerously-skip-permissions"

OPEN = "always-proceed"
GATING = ("request-review", "strict")
# What agy 1.3.3 does with the key in no file (#172).
UNSET = "request-review"


@dataclass(frozen=True)
class Policy:
    value: str | None
    # The file the value came from, or why there is none.
    source: str

    @property
    def gate(self) -> Literal["open", "gating", "unknown"]:
        if self.value == OPEN:
            return "open"
        return "gating" if self.value in GATING else "unknown"

    def to_json(self) -> dict[str, Any]:
        return {"policy": self.value, "gate": self.gate, "source": self.source}


def read(agent_pid: int | None = None) -> Policy:
    if agent_pid and SKIP_FLAG in _argv(agent_pid):
        return Policy(OPEN, f"agy's argv: {SKIP_FLAG}")
    admin = [p for p in _admin_paths() if Path(p).exists()]
    for path in (*admin, _settings_path()):
        try:
            settings = json.loads(Path(path).read_text())
        except FileNotFoundError:
            continue
        except OSError, ValueError:
            return Policy(None, f"{path} could not be read")
        if not isinstance(settings, dict):
            return Policy(None, f"{path} is not a JSON object")
        if KEY in settings:
            value = settings[KEY]
            return Policy(value if isinstance(value, str) else None, path)
        if path in admin:
            return Policy(None, f"{path} names no {KEY} hage can read")
    return Policy(UNSET, f"agy's default: no {KEY} in any file")


def _admin_paths() -> list[str]:
    chosen = os.environ.get(ADMIN_ENV)
    return [p for p in chosen.split(os.pathsep) if p] if chosen is not None else list(ADMIN)


def _settings_path() -> str:
    return os.environ.get(SETTINGS_ENV) or os.path.expanduser(SETTINGS)


def _argv(pid: int) -> list[str]:
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", "args=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return []
    return out.split()
