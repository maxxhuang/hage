"""pi as an adapter extension: hage drives pi over ACP through `pi-acp`, and sees a pi it did
not start through hage's pi extension (`hook.py`)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import PiAdapter

ORDER = 30


def register(hage: Hage) -> None:
    adapter = PiAdapter(seen=hage.models.seen)
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
