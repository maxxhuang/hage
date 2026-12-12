"""The hage skill (#532): one SKILL.md that hage writes into an agent's own skill root.

`hage hook install` writes it, daemon start makes a stale one current, and `hage hook
uninstall` removes it. The text is the same for every agent and every session.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import is_default_home

TEMPLATE = Path(__file__).with_name("agent_skill.md")
FOLDER = "hage"
FILE_NAME = "SKILL.md"


@dataclass(frozen=True)
class AgentSkill:
    agent: str
    # The agent's own skill root, never the shared `~/.agents/skills`.
    root: str
    # A test or a verify instance writes into a root of its own (concern 6).
    root_env: str

    def path(self) -> Path:
        root = os.environ.get(self.root_env) or os.path.expanduser(self.root)
        return Path(root) / FOLDER / FILE_NAME

    def render(self) -> str:
        return TEMPLATE.read_text()

    def owned(self, home: Path) -> bool:
        """The skill root is one per user, so only the default home writes it; another home
        writes only into a root its environment names."""
        return is_default_home(home) or bool(os.environ.get(self.root_env))

    def install(self, home: Path) -> str | None:
        if not self.owned(home):
            return None
        target = self.path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.render())
        return str(target)

    def uninstall(self, home: Path) -> str | None:
        target = self.path()
        if not self.owned(home) or not target.exists():
            return None
        target.unlink()
        try:
            target.parent.rmdir()
        except OSError:
            pass
        return str(target)

    def state(self, home: Path) -> dict[str, Any]:
        target = self.path()
        present = target.exists()
        return {
            "path": str(target),
            "present": present,
            "current": present and target.read_text() == self.render(),
            "owned": self.owned(home),
        }
