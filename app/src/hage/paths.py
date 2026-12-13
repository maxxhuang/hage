"""Where the daemon keeps its socket, store and lock."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# sun_path is 104 bytes on macOS, 108 on Linux; bind fails cryptically past it.
SOCKET_PATH_LIMIT = 100


class SocketPathTooLong(ValueError):
    pass


def default_home() -> Path:
    return Path.home() / ".hage"


def is_default_home(home: Path) -> bool:
    """Only the default home may act on the whole machine; any other is a test or a
    second daemon, and must not spend money on, or rewire, what the live one owns."""
    return home.expanduser().resolve() == default_home().resolve()


def default_ledger() -> Path:
    """Outside every home on purpose: daemons of different homes must all see it."""
    return Path.home() / ".local" / "state" / "hage"


@dataclass(frozen=True)
class Paths:
    home: Path
    ledger: Path = field(default_factory=default_ledger)

    @classmethod
    def resolve(cls, home: Path | str | None = None, ledger: Path | None = None) -> Paths:
        if home is None:
            home = os.environ.get("HAGE_HOME") or default_home()
        return cls(Path(home).expanduser(), ledger or default_ledger())

    def ensure(self) -> Paths:
        self.home.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def socket(self) -> Path:
        path = self.home / "daemon.sock"
        if len(str(path).encode()) > SOCKET_PATH_LIMIT:
            raise SocketPathTooLong(
                f"{path} is {len(str(path).encode())} bytes; the unix socket limit is"
                f" {SOCKET_PATH_LIMIT}. Set HAGE_HOME to a shorter path."
            )
        return path

    @property
    def db(self) -> Path:
        return self.home / "hage.db"

    @property
    def settings(self) -> Path:
        return self.home / "daemon-settings.json"

    @property
    def web_settings(self) -> Path:
        return self.home / "web-settings.json"

    @property
    def opened_views(self) -> Path:
        """The session ids a person opened last in a Conversation tab, most recent first (#744)."""
        return self.home / "opened-views.json"

    @property
    def handoffs(self) -> Path:
        return self.home / "handoffs"

    @property
    def journals(self) -> Path:
        return self.home / "journals"

    @property
    def lock(self) -> Path:
        return self.home / "daemon.lock"

    @property
    def log(self) -> Path:
        return self.home / "daemon.log"

    @property
    def daemon_stderr(self) -> Path:
        """What the daemon writes before its log is set up, when a command starts it."""
        return self.home / "daemon.stderr"

    @property
    def web_stderr(self) -> Path:
        """What `hage web` writes to its stderr when its LaunchAgent runs it (#908)."""
        return self.home / "web.stderr"

    @property
    def stopped_marker(self) -> Path:
        """Written by `hage daemon stop`: no command starts the daemon until `hage daemon start` (#909)."""
        return self.home / "daemon.stopped"

    @property
    def web_stopped_marker(self) -> Path:
        """Written by `hage web stop`: the web LaunchAgent stays off until `hage web start` (#909)."""
        return self.home / "web.stopped"

    @property
    def control_log(self) -> Path:
        """What a detached `hage web restart` prints, since it runs in its own process (#909)."""
        return self.home / "control.log"

    @property
    def update_marker(self) -> Path:
        """Written by `hage update` before the restart; the next daemon reads it and deletes it."""
        return self.home / "update.json"

    @property
    def update_check(self) -> Path:
        """The daemon's last update check, read by the CLI, hage web and hage doctor (#692)."""
        return self.home / "update-check.json"

    @property
    def update_log(self) -> Path:
        """What a driven session's `hage update` prints, since it runs in its own process."""
        return self.home / "update.log"
