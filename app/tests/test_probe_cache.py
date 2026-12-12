"""A `session.list` asks an agent's probe once per PROBE_TTL, not once per row (#728)."""

from __future__ import annotations

from types import SimpleNamespace

from hage import daemon as daemon_mod


class CountingAdapter:
    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> None:
        self.calls += 1


def test_a_probe_answer_serves_the_rows_until_the_ttl_expires(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(daemon_mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    holder = SimpleNamespace(_probed={})
    adapter = CountingAdapter()

    def probe():
        return daemon_mod.Daemon._probe_failure(holder, "fake", adapter)

    assert probe() is None
    clock[0] += daemon_mod.PROBE_TTL - 0.5
    assert probe() is None
    assert adapter.calls == 1

    clock[0] += 1.0
    assert probe() is None
    assert adapter.calls == 2
