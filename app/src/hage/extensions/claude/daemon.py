"""claude as an adapter extension: hage drives Claude Code over `claude-agent-acp`, and
answers the asks of a claude it did not start through hage's claude hook (`hook.py`)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import ClaudeAdapter

# The lowest order of the built-in agents: claude comes first in each list.
ORDER = 10


def register(hage: Hage) -> None:
    adapter = ClaudeAdapter(seen=hage.models.seen)
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
