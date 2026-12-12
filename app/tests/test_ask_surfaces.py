"""Every agent declares where it asks, and the ask-lifecycle suite can drive each surface.

A new adapter fails here until it declares its surfaces and the suite has a driver for
each (`tests/ask_lifecycle.py`); then `pytest -m ask_lifecycle` runs it on the real agent.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ask_lifecycle import DRIVERS
from conftest import every_adapter

SCENARIOS = Path(__file__).resolve().parents[2] / "docs" / "testing" / "ask-lifecycle-scenarios.md"


@pytest.mark.parametrize("name", sorted(every_adapter()))
def test_an_agent_declares_its_ask_surfaces(name) -> None:
    surfaces = every_adapter()[name].ask_surfaces
    assert surfaces, f"{name} declares no ask surface; an agent that never asks declares N"
    for s in surfaces:
        assert s.ended, f"{name} surface {s.surface} names no 'question ended' signal"


@pytest.mark.parametrize("name", sorted(every_adapter()))
def test_each_declared_surface_has_a_driver(name) -> None:
    missing = sorted(
        {s.surface for s in every_adapter()[name].ask_surfaces if (name, s.surface) not in DRIVERS}
    )
    assert not missing, (
        f"{name} declares surface(s) {', '.join(missing)} with no driver in"
        f" tests/ask_lifecycle.py DRIVERS"
    )


def test_every_driver_is_for_a_declared_surface() -> None:
    declared = {(name, s.surface) for name, a in every_adapter().items() for s in a.ask_surfaces}
    assert set(DRIVERS) <= declared, sorted(set(DRIVERS) - declared)


def test_every_declared_surface_is_in_the_scenarios_file() -> None:
    text = SCENARIOS.read_text()
    table = set(re.findall(r"^\| \*\*([A-Z])\*\* \|", text, re.MULTILINE))
    declared = {s.surface for a in every_adapter().values() for s in a.ask_surfaces}
    assert declared <= table, (
        f"surfaces with no row in {SCENARIOS.name}: {sorted(declared - table)}"
    )
