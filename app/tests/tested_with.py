"""The tested-with version of each agent (#925). At the end of a real-agent run (`just test-real`)
each agent whose real-agent tests were all selected and all passed gets the version of its binary
and the date in its `tested.json`. The same values go into the README table and the support matrix
row, which the guard in `test_agent_guards.py` compares with `tested.json`."""

from __future__ import annotations

import datetime
import functools
import json
import re
import shutil
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

from hage.adapters.base import TestedWith, tested_file
from hage.paths import Paths

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "app"  # the run's rootdir; tested_with_plugin sets it at configure
README = REPO / "app" / "README.md"
MATRIX = REPO / "docs" / "agents" / "adding-a-coding-agent.md"
NOT_TESTED = "not tested yet"
README_HEADER = "| Agent | Tested with | Date |"
MATRIX_ROW = "| Tested with (`just test-real`) |"

UNCOLLECTED: set[str] = set()
SELECTED: set[str] = set()
OUTCOMES: dict[str, str] = {}
DESELECTED: set[str] = set()


def agents_of(nodeid: str, agents: Iterable[str]) -> set[str]:
    """The agents a test names: a parameter id or a word of its name, possessive too
    (`test_a_claude_...[omp]`, `test_omps_own_turn`)."""
    words = set(re.split(r"[^a-z0-9]+", nodeid.rpartition("::")[2].lower()))
    return {agent for agent in agents if agent in words or f"{agent}s" in words}


def nameless(nodeids: Iterable[str], agents: Iterable[str]) -> list[str]:
    """The node ids that name no agent, sorted."""
    agents = list(agents)
    return sorted(n for n in nodeids if not agents_of(n, agents))


@functools.cache
def every_adapter() -> dict[str, Any]:
    """Every agent hage knows, in order: core's and the built-in adapter extensions'."""
    from hage.agents import registry

    root = tempfile.mkdtemp(prefix="hage-r", dir="/tmp")
    try:
        return registry(Paths.resolve(root, ledger=Path(root) / "ledger"))[0]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def note_collect(report: Any, root: Path | None = None) -> None:
    """A module that failed to collect, or skipped whole with real-agent tests in it: its
    real-agent tests are never reported."""
    path = (root or ROOT) / report.nodeid
    whole = report.skipped and path.suffix == ".py" and "real_agent" in path.read_text()
    if report.failed or whole:
        UNCOLLECTED.add(report.nodeid)


def note(report: Any) -> None:
    """One phase of a real-agent test: the call, a setup that did not pass, a failed teardown."""
    if report.when == "call" or report.failed or (report.when == "setup" and report.skipped):
        OUTCOMES[report.nodeid] = "skipped" if hasattr(report, "wasxfail") else report.outcome


def why_not(outcomes: list[str]) -> str | None:
    """`None` when the agent's tests all ran and passed; else what kept it from a stamp."""
    if not outcomes:
        return "not run"
    counts = {o: outcomes.count(o) for o in ("failed", "skipped", "not run", "deselected")}
    held = [f"{n} {o}" for o, n in counts.items() if n]
    return ", ".join(held) or None


def stamped(
    tested: Mapping[str, TestedWith | None],
    outcomes: Mapping[str, str],
    deselected: Iterable[str],
    version_of: Callable[[str], str | None],
    today: str,
) -> tuple[dict[str, TestedWith | None], dict[str, str]]:
    """The new values, and for each agent what the run did to its value and why."""
    per_agent: dict[str, list[str]] = defaultdict(list)
    for nodeid, outcome in [*outcomes.items(), *((n, "deselected") for n in deselected)]:
        for agent in agents_of(nodeid, tested):
            per_agent[agent].append(outcome)
    new, said = dict(tested), {}
    for agent, old in tested.items():
        held = "no tested.json" if old is None else why_not(per_agent[agent])
        version = None if held else version_of(agent)
        if held is None and version is None:
            held = f"{old.check} gave no version"
        if held:
            said[agent] = f"unchanged ({held})"
        else:
            new[agent] = replace(old, version=version, date=today)
            said[agent] = f"{old.check} {version}, {today}"
    return new, said


def readme_table(tested: Mapping[str, TestedWith | None]) -> str:
    rows = [README_HEADER, "|---|---|---|"]
    for agent, t in tested.items():
        if t is None:
            continue
        if t.version is None:
            rows.append(f"| {agent} | {NOT_TESTED} | |")
        else:
            rows.append(f"| {agent} | `{t.check}` {t.version} | {t.date} |")
    return "\n".join(rows)


def matrix_cell(t: TestedWith | None) -> str:
    return NOT_TESTED if t is None or t.version is None else f"`{t.check}` {t.version}, {t.date}"


def with_tested(
    readme: str, matrix: str, tested: Mapping[str, TestedWith | None]
) -> tuple[str, str]:
    """Both docs with the tested-with table and row written from `tested`. Raises `ValueError`
    when a doc has no place for them."""
    table = re.compile(rf"^{re.escape(README_HEADER)}\n(?:\|.*\n?)*", re.MULTILINE)
    if not table.search(readme):
        raise ValueError(f"{README.name}: no table that starts `{README_HEADER}`")
    readme = table.sub(lambda m: readme_table(tested) + "\n", readme, count=1)
    row = re.compile(rf"^{re.escape(MATRIX_ROW)}.*$", re.MULTILINE)
    header = re.search(r"^\| Feature \|(.*)\|$", matrix, re.MULTILINE)
    if not (header and row.search(matrix)):
        raise ValueError(f"{MATRIX.name}: no `{MATRIX_ROW}` row under a `| Feature |` header")
    cells = [matrix_cell(tested.get(agent.strip())) for agent in header.group(1).split("|")]
    matrix = row.sub(lambda m: f"{MATRIX_ROW} {' | '.join(cells)} |", matrix, count=1)
    return readme, matrix


def doc_problems(tested: Mapping[str, TestedWith | None], readme: str, matrix: str) -> list[str]:
    try:
        want_readme, want_matrix = with_tested(readme, matrix, tested)
    except ValueError as exc:
        return [str(exc)]
    return [
        f"{path.relative_to(REPO)}: its tested-with values differ from the agents' tested.json; "
        "run `just test-real`, or write the values from tested.json"
        for path, have, want in ((README, readme, want_readme), (MATRIX, matrix, want_matrix))
        if have != want
    ]


def today() -> str:
    return datetime.date.today().isoformat()


def version_of(adapter: Any, check_id: str) -> str | None:
    """What `hage doctor` reads as the version of the adapter's check `check_id`."""
    checks, _ = adapter.checks()
    with tempfile.TemporaryDirectory(prefix="hage-t", dir="/tmp") as root:
        paths = Paths.resolve(root, ledger=Path(root) / "ledger")
        return next((c.probe(paths).version for c in checks if c.id == check_id), None)


def not_written(config: Any, exitstatus: int) -> str | None:
    """Why the run cannot tell that it ran each agent's whole real-agent set."""
    option = config.option
    if exitstatus == pytest.ExitCode.INTERRUPTED:
        return "the run was interrupted"
    if UNCOLLECTED:
        return f"{', '.join(sorted(UNCOLLECTED))} failed to collect or skipped whole"
    if getattr(option, "numprocesses", None):
        return "the run used xdist workers, which keep their filters; run it without -n"
    if config.args_source is not pytest.Config.ArgsSource.TESTPATHS:
        return "the run named test paths, which can leave tests out; filter with -k or -m"
    if option.ignore or option.ignore_glob or getattr(option, "lf", False):
        return "--ignore or --lf left test files out; filter with -k or -m"
    return None


def finish(config: Any, exitstatus: int, registered: Callable[[], Mapping[str, Any]]) -> list[str]:
    if not OUTCOMES or hasattr(config, "workerinput"):
        return []
    if why := not_written(config, exitstatus):
        return [f"tested-with: not written: {why}"]
    adapters = registered()
    tested = {agent: adapter.tested_with for agent, adapter in adapters.items()}
    new, said = stamped(
        tested,
        {**dict.fromkeys(SELECTED, "not run"), **OUTCOMES},
        DESELECTED,
        lambda agent: version_of(adapters[agent], tested[agent].check),
        today(),
    )
    for agent, t in new.items():
        if t is not None and t != tested[agent]:
            tested_file(adapters[agent]).write_text(json.dumps(asdict(t)) + "\n")
    readme, matrix = with_tested(README.read_text(), MATRIX.read_text(), new)
    README.write_text(readme)
    MATRIX.write_text(matrix)
    return [f"tested-with: {agent}: {line}" for agent, line in said.items()]
