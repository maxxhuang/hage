"""Each command a CI check job runs is one that `just check` runs too, so a green `just check`
is a green CI run (concern 23)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# CI-only steps: the setup of the runner, and the workflow linters of the `workflows` job.
CI_ONLY = ("uv sync ", 'uvx --from "actionlint-py', "uvx zizmor")


def ci_commands(workflow: str) -> list[str]:
    return [
        command
        for command in re.findall(r"^\s+run: (\S.*)$", workflow, re.M)
        if not command.startswith(CI_ONLY)
    ]


def check_commands(justfile: str) -> list[str]:
    """The commands of `check` and the recipes it depends on, with `{{var}}`s filled in."""
    variables = dict(re.findall(r'^(\w+) := "(.*)"$', justfile, re.M))
    recipes: dict[str, tuple[list[str], list[str]]] = {}
    for name, deps, body in re.findall(
        r"^([\w-]+)[^:\n]*:([^\n=]*)\n((?:    .*\n)*)", justfile, re.M
    ):
        recipes[name] = (deps.split(), [line.strip() for line in body.splitlines()])
    commands, todo, seen = [], ["check"], set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        deps, body = recipes[name]
        todo += deps
        for line in body:
            todo += re.findall(r"^just ([\w-]+)", line)
            commands.append(re.sub(r"\{\{(\w+)\}\}", lambda m: variables[m[1]], line))
    return commands


def missing(workflow: str, justfile: str) -> list[str]:
    ours = check_commands(justfile)
    return [c for c in ci_commands(workflow) if not any(c in line for line in ours)]


def test_every_ci_check_command_runs_in_just_check():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert missing(workflow, (ROOT / "justfile").read_text()) == [], (
        "add the command to a recipe that `check` runs in the justfile"
    )


JUST = """\
ruff := "uv run ruff"

check: lint test
    just extra

lint:
    {{ruff}} check .

test *args:
    pytest -q "$@"

extra:
    echo extra

other:
    node --test x
"""


def test_a_ci_command_that_check_does_not_run_is_missing():
    ci = "      - run: uv run ruff check .\n        run: pytest -q\n        run: node --test x\n"
    assert missing(ci, JUST) == ["node --test x"]


def test_a_dependency_and_a_just_call_both_count():
    assert missing("        run: echo extra\n        run: uv run ruff check .\n", JUST) == []
