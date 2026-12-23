from __future__ import annotations

from hage.extension_api import Hage

from .adapter import OpencodeAdapter

ORDER = 70
SWEEP_SECONDS = 30


def register(hage: Hage) -> None:
    adapter = OpencodeAdapter(seen=hage.models.seen)
    hage.agents.register(adapter, order=ORDER)
    hage.every(SWEEP_SECONDS, adapter.sweep_processes)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
