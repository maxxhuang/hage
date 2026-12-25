"""No test file adds a fixed sleep: each file's count may only go down (`fixed-sleeps.txt`).

A test that sleeps a fixed time and then asserts races work that a loaded runner has not finished
(#616, #943, #984, #1030). Wait with `waits.until`. A sleep that is the behaviour under test (a fake
agent that stays busy) takes a waiver on its line:
`# fixed-sleep: <reason>; until YYYY-MM-DD; approved by <human>`.
"""

from __future__ import annotations

import ast
import datetime
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
BASELINE = TESTS / "fixed-sleeps.txt"
OWNER = "waits.py"
WAIVER = re.compile(r"#\s*fixed-sleep:\s*\S.*;\s*until (\d{4}-\d{2}-\d{2});\s*approved by \S+")


def _is_sleep(call: ast.Call) -> bool:
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if name != "sleep" or not call.args:
        return False
    arg = call.args[0]
    return not (isinstance(arg, ast.Constant) and arg.value == 0)


def sleeps(source: str, today: datetime.date) -> tuple[int, list[str]]:
    """The fixed sleeps in `source` that no waiver covers, and the problems with its waivers."""
    lines = source.splitlines()
    count, problems = 0, []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and _is_sleep(node)):
            continue
        line = lines[node.lineno - 1]
        if "fixed-sleep:" not in line:
            count += 1
        elif not (match := WAIVER.search(line)):
            problems.append(
                f"line {node.lineno}: the waiver needs `; until YYYY-MM-DD; approved by`"
            )
        elif datetime.date.fromisoformat(match[1]) < today:
            problems.append(f"line {node.lineno}: the waiver expired on {match[1]}")
    return count, problems


def read_baseline(text: str) -> dict[str, int]:
    rows = (line.split() for line in text.splitlines() if line.strip())
    return {path: int(count) for count, path in rows}


def problems(counts: dict[str, int], baseline: dict[str, int]) -> list[str]:
    out = []
    for path in sorted(counts.keys() | baseline.keys()):
        now, allowed = counts.get(path, 0), baseline.get(path, 0)
        if now > allowed:
            out.append(
                f"{path} has {now} fixed sleeps, {now - allowed} over {BASELINE.name}: wait for the "
                "state with `waits.until(check, seconds, what)` (or `until_sync`), and show that "
                "nothing more happens with `waits.stays`, not a sleep"
            )
        elif now < allowed:
            out.append(f"{path} has {now} fixed sleeps: lower its row in {BASELINE.name} to {now}")
    return out


def test_no_test_file_adds_a_fixed_sleep():
    today = datetime.date.today()
    counts, waiver_problems = {}, []
    for file in sorted(TESTS.rglob("*.py")):
        path = file.relative_to(TESTS).as_posix()
        if path == OWNER:
            continue
        count, found = sleeps(file.read_text(), today)
        if count:
            counts[path] = count
        waiver_problems += [f"{path} {problem}" for problem in found]
    assert waiver_problems + problems(counts, read_baseline(BASELINE.read_text())) == []


DAY = datetime.date(2026, 12, 24)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("await asyncio.sleep(0.2)\n", 1),
        ("time.sleep(1)\n", 1),
        ("sleep(POLL)\n", 1),
        ("await asyncio.sleep(0)\n", 0),
        ("await until(lambda: done)\n", 0),
        ("text = 'time.sleep(5)'\n", 0),
        (
            "time.sleep(30)  # fixed-sleep: the fake stays busy; until 2027-03-01; approved by maintainer\n",
            0,
        ),
    ],
)
def test_sleeps_counts_each_unwaived_sleep(source, expected):
    assert sleeps(source, DAY) == (expected, [])


def test_a_waiver_without_an_expiry_or_an_approver_is_a_problem():
    count, found = sleeps("time.sleep(3)  # fixed-sleep: slow\n", DAY)
    assert count == 0 and "until YYYY-MM-DD" in found[0]


def test_an_expired_waiver_is_a_problem():
    line = "time.sleep(3)  # fixed-sleep: slow; until 2026-12-01; approved by maintainer\n"
    assert sleeps(line, DAY)[1] == ["line 1: the waiver expired on 2026-12-01"]


def test_a_file_over_its_row_names_the_helper_and_one_under_names_the_new_row():
    over, under = problems({"a.py": 3, "b.py": 1}, {"a.py": 2, "b.py": 2})
    assert "a.py has 3 fixed sleeps, 1 over" in over and "waits.until" in over
    assert under == "b.py has 1 fixed sleeps: lower its row in fixed-sleeps.txt to 1"


def test_a_new_file_has_no_allowance():
    assert problems({"test_new.py": 1}, {}) != []
