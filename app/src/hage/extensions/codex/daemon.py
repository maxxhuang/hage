"""codex as an adapter extension: hage drives the Codex CLI over `codex app-server`, and
answers the asks of a codex it did not start through hage's codex hook (`hook.py`)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import CodexAdapter

ORDER = 50


def register(hage: Hage) -> None:
    adapter = CodexAdapter()
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
