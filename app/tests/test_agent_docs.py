"""The agent docs: the concern list's structure and the line budget of the always-read docs (#881)."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest
from conftest import load_script

ROOT = Path(__file__).resolve().parents[2]
concerns = load_script("concerns")
concern_diff = load_script("concern_diff")
CONCERNS = ROOT / "docs/agents/cross-cutting-concerns.md"

# About 20% above each size when its budget was set. Raise a budget only with a reason.
LINE_BUDGETS = {
    "AGENTS.md": (129, "the root rules that every agent reads first"),
    "CLAUDE.md": (2, "imports AGENTS.md; more would copy the rules"),
    "app/tests/AGENTS.md": (15, "the rules every test author reads"),
    "app/tests/CLAUDE.md": (2, "imports app/tests/AGENTS.md; more would copy the rules"),
    "app/src/hage/extensions/AGENTS.md": (15, "the rules every built-in extension author reads"),
    "app/src/hage/extensions/CLAUDE.md": (2, "imports the extensions AGENTS.md; more would copy"),
    "docs/agents/cross-cutting-concerns.md": (
        953,
        "read at the start of every change; a new concern is its own reason to raise it",
    ),
}

SAMPLE = """\
# Cross-cutting concerns

## The concerns

### 1. First

- **Trigger**: a change.
- **Action**: do it.
- **Enforced by**: manual

### 2. Second

- **Trigger**: a change
  that wraps onto a second line.
- **Action**: do it.
- **Paths**: `README.md`
- **Enforced by**: `README.md`, `app/tests/test_agent_docs.py`; partly manual

#### Traps that already cost us

- A trap, with no label.
"""
SAMPLE_TRACKED = frozenset({"README.md", "app/tests/test_agent_docs.py"})


@cache
def tracked_files() -> frozenset[str]:
    return frozenset(concern_diff.tracked_files())


def budget_problems(label: str, text: str, budget: int) -> list[str]:
    lines = len(text.splitlines())
    if lines <= budget:
        return []
    return [f"{label} has {lines} lines, over its budget of {budget}"]


def test_sample_concern_text_passes():
    assert concerns.problems(SAMPLE, SAMPLE_TRACKED) == []


def test_missing_enforced_by_line_fails():
    text = SAMPLE.replace("- **Enforced by**: manual\n", "")
    problems = concerns.problems(text, SAMPLE_TRACKED)
    assert any("concern 1" in p and "Enforced by" in p for p in problems)


def test_missing_trigger_line_fails():
    text = SAMPLE.replace("- **Trigger**: a change.\n", "", 1)
    problems = concerns.problems(text, SAMPLE_TRACKED)
    assert any("concern 1" in p and "Trigger" in p for p in problems)


def test_missing_action_line_fails():
    text = SAMPLE.replace("- **Action**: do it.\n", "", 1)
    problems = concerns.problems(text, SAMPLE_TRACKED)
    assert any("concern 1" in p and "Action" in p for p in problems)


def test_number_gap_fails():
    text = SAMPLE.replace("### 2. Second", "### 3. Second")
    problems = concerns.problems(text, SAMPLE_TRACKED)
    assert any("1..2" in p for p in problems)


def test_repeated_number_fails():
    text = SAMPLE.replace("### 2. Second", "### 1. Second")
    assert concerns.problems(text, SAMPLE_TRACKED) != []


def test_untracked_enforced_by_path_fails():
    text = SAMPLE.replace("`README.md`, `app/tests", "`nope/missing.py`, `app/tests")
    problems = concerns.problems(text, SAMPLE_TRACKED)
    assert any("nope/missing.py" in p for p in problems)


def test_enforced_by_without_a_path_or_manual_fails():
    text = SAMPLE.replace("- **Enforced by**: manual", "- **Enforced by**: partly manual")
    assert concerns.problems(text, SAMPLE_TRACKED) != []


def test_over_budget_doc_fails():
    assert budget_problems("doc.md", "line\n" * 11, 10) != []


def test_doc_at_budget_passes():
    assert budget_problems("doc.md", "line\n" * 10, 10) == []


def test_concern_list_structure():
    assert concerns.problems(CONCERNS.read_text(), tracked_files()) == []


@pytest.mark.parametrize("label", sorted(LINE_BUDGETS))
def test_always_read_doc_within_budget(label):
    budget, _reason = LINE_BUDGETS[label]
    assert budget_problems(label, (ROOT / label).read_text(), budget) == []


def test_every_tracked_agent_doc_has_a_budget():
    agent_docs = {p for p in tracked_files() if Path(p).name in ("AGENTS.md", "CLAUDE.md")}
    budgeted = {p for p in LINE_BUDGETS if Path(p).name in ("AGENTS.md", "CLAUDE.md")}
    assert agent_docs == budgeted
