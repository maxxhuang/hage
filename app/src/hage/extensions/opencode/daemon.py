from __future__ import annotations

from hage.extension_api import Hage

from .adapter import OpencodeAdapter

ORDER = 70


def register(hage: Hage) -> None:
    adapter = OpencodeAdapter()
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
