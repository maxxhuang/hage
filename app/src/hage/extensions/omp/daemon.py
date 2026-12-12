"""omp as an adapter extension: hage drives oh-my-pi over `omp acp`, and observes and steers
an omp it did not start through hage's omp extension (`hook.py`)."""

from __future__ import annotations

from hage.extension_api import Hage

from .adapter import OmpAdapter

ORDER = 20


def register(hage: Hage) -> None:
    adapter = OmpAdapter(seen=hage.models.seen)
    hage.agents.register(adapter, order=ORDER)
    checks, features = adapter.checks()
    hage.doctor.declare(checks, features)
