"""The shown-value rule of a session's model (#598, decided in #579). The case table is
shared with the web's copy of the rule (`web/static/shown-model.js`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hage.shown_model import shown

CASES = json.loads((Path(__file__).parent / "fixtures" / "shown_model.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_shown_value(case: dict) -> None:
    got = shown(case["row"])
    assert {
        "model": got.model,
        "effort": got.effort,
        "mark": got.mark,
        "target": got.target,
        "text": got.text,
    } == case["want"]
