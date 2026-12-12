"""cursor-agent as an adapter extension: hage reads its chats (#787) and drives its sessions (#789)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import CursorAdapter

ORDER = 60
SWEEP_SECONDS = 30


def register(hage: Hage) -> None:
    adapter = CursorAdapter()
    hage.agents.register(adapter, order=ORDER)
    hage.every(SWEEP_SECONDS, adapter.sweep_processes)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
