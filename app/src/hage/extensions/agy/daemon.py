"""agy as an adapter extension: hage drives the Antigravity CLI over `agy -p` stream-json,
and answers the asks of an agy it did not start through hage's agy hook (`hook.py`)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import AgyAdapter

ORDER = 40


def register(hage: Hage) -> None:
    adapter = AgyAdapter()
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
