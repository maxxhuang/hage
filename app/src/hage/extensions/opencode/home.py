"""hage's own OpenCode folders (#1013).

A session hage creates runs `opencode acp` with the four XDG folders under `<hage home>/opencode/`,
so that its saved "always" rows, its config and its store are never the user's. The user's own
OpenCode folders are read, never written.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hage.agent_api import default_home

from .store import STORE

DATA, CONFIG, STATE, CACHE = "data", "config", "state", "cache"
PROCESSES = "processes.json"
STANDING = "standing"
CONTENT = "OPENCODE_CONFIG_CONTENT"
PREFIX = "OPENCODE_"


@dataclass(frozen=True)
class OpencodeHome:
    root: Path

    @classmethod
    def under(cls, hage_home: Path | None) -> OpencodeHome:
        """The folders in `hage_home`, which the daemon sets on the adapter; else the default."""
        return cls(Path(hage_home or default_home()) / "opencode")

    @property
    def data(self) -> Path:
        return self.root / DATA

    @property
    def config(self) -> Path:
        return self.root / CONFIG

    @property
    def state(self) -> Path:
        return self.root / STATE

    @property
    def cache(self) -> Path:
        return self.root / CACHE

    @property
    def store(self) -> Path:
        return self.data / "opencode" / STORE

    @property
    def processes(self) -> Path:
        return self.root / PROCESSES

    @property
    def standing(self) -> Path:
        return self.root / STANDING

    def env(self) -> dict[str, str]:
        return {
            "XDG_DATA_HOME": str(self.data),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_STATE_HOME": str(self.state),
            "XDG_CACHE_HOME": str(self.cache),
        }

    def make(self) -> None:
        for folder in (self.data, self.config, self.state, self.cache):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def process_env(base: Mapping[str, str], home: OpencodeHome, content: str) -> dict[str, str]:
    """The environment of an `opencode acp` process: the caller's, with every `OPENCODE_*`
    variable removed (an inherited `OPENCODE_DB` or `OPENCODE_CONFIG_CONTENT` would point the
    process at the user's store or config), hage's four folders, and hage's config content."""
    kept = {k: v for k, v in base.items() if not k.startswith(PREFIX)}
    return {**kept, **home.env(), CONTENT: content}
