"""The tested-with versions that a real-agent run writes (#925), from faked run results: no agent
binary runs."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import tested_with

from hage.adapters.base import TestedWith

TODAY = "2026-12-19"


class Fake:
    """An adapter whose `tested.json` is in the test's folder."""

    def __init__(self, folder, check: str, version: str | None) -> None:
        self.folder, self.check, self.version = folder, check, version

    @property
    def tested_with(self):
        path = self.folder / f"{self.check}.json"
        return TestedWith(**json.loads(path.read_text())) if path.is_file() else None


def report(nodeid: str, when: str, outcome: str, **extra) -> SimpleNamespace:
    return SimpleNamespace(
        nodeid=nodeid,
        when=when,
        outcome=outcome,
        passed=outcome == "passed",
        failed=outcome == "failed",
        skipped=outcome == "skipped",
        **extra,
    )


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A real-agent run over six fake agents, with copies of the two docs."""
    agents = {
        name: Fake(tmp_path, check, version)
        for name, check, version in [
            ("claude", "claude", "2.1.400"),
            ("omp", "omp", "18.30.0"),
            ("pi", "pi", "1.2.0"),
            ("agy", "agy", "1.7.0"),
            ("codex", "codex", "0.180.0"),
            ("cursor", "cursor-agent", None),
        ]
    }
    for agent in agents.values():
        old = TestedWith(agent.check, "1.0", "2026-12-01")
        (tmp_path / f"{agent.check}.json").write_text(json.dumps(old.__dict__))
    readme, matrix = tmp_path / "README.md", tmp_path / "matrix.md"
    old = {name: agent.tested_with for name, agent in agents.items()}
    have_readme, have_matrix = tested_with.with_tested(
        tested_with.README.read_text(), tested_with.MATRIX.read_text(), old
    )
    readme.write_text(have_readme)
    matrix.write_text(have_matrix)
    monkeypatch.setattr(tested_with, "README", readme)
    monkeypatch.setattr(tested_with, "MATRIX", matrix)
    monkeypatch.setattr(tested_with, "tested_file", lambda a: tmp_path / f"{a.check}.json")
    monkeypatch.setattr(tested_with, "version_of", lambda a, check: a.version)
    monkeypatch.setattr(tested_with, "UNCOLLECTED", set())
    monkeypatch.setattr(tested_with, "SELECTED", set())
    monkeypatch.setattr(tested_with, "OUTCOMES", {})
    monkeypatch.setattr(tested_with, "DESELECTED", set())
    monkeypatch.setattr(tested_with, "today", lambda: TODAY)
    return SimpleNamespace(agents=agents, readme=readme, matrix=matrix)


def finish(
    run, exitstatus=0, args_source=pytest.Config.ArgsSource.TESTPATHS, **option
) -> list[str]:
    option = {"numprocesses": None, "ignore": None, "ignore_glob": None, "lf": False, **option}
    config = SimpleNamespace(option=SimpleNamespace(**option), args_source=args_source)
    return tested_with.finish(config, exitstatus, lambda: run.agents)


def test_an_agent_whose_tests_all_passed_gets_the_driven_version_and_today(run):
    for nodeid in ["t.py::test_a_claude_write[x]", "t.py::test_recall[claude]"]:
        tested_with.note(report(nodeid, "call", "passed"))

    said = finish(run)

    assert run.agents["claude"].tested_with == TestedWith("claude", "2.1.400", TODAY)
    assert f"tested-with: claude: claude 2.1.400, {TODAY}" in said
    assert f"| claude | `claude` 2.1.400 | {TODAY} |" in run.readme.read_text()
    assert f"| `claude` 2.1.400, {TODAY} | `omp` 1.0, 2026-12-01 |" in run.matrix.read_text()


def test_a_failed_skipped_unselected_or_unrun_agent_keeps_its_values(run):
    tested_with.note(report("t.py::test_recall[omp]", "call", "passed"))
    tested_with.note(report("t.py::test_recall[omp]", "teardown", "failed"))
    tested_with.note(report("t.py::test_recall[pi]", "setup", "skipped"))
    tested_with.note(report("t.py::test_an_agy_ask", "call", "skipped", wasxfail="#1"))
    tested_with.note(report("t.py::test_recall[cursor]", "call", "passed"))
    tested_with.SELECTED.update(["t.py::test_a_claude_write", "t.py::test_a_codex_fork"])
    tested_with.note(report("t.py::test_a_codex_fork", "call", "passed"))
    tested_with.DESELECTED.add("t.py::test_a_codex_steer")
    tested_with.note(report("t.py::test_a_real_sweep", "call", "failed"))
    before_readme, before_matrix = run.readme.read_text(), run.matrix.read_text()

    said = finish(run)

    for name, agent in run.agents.items():
        assert agent.tested_with == TestedWith(agent.check, "1.0", "2026-12-01"), name
    assert said == [
        "tested-with: claude: unchanged (1 not run)",
        "tested-with: omp: unchanged (1 failed)",
        "tested-with: pi: unchanged (1 skipped)",
        "tested-with: agy: unchanged (1 skipped)",
        "tested-with: codex: unchanged (1 deselected)",
        "tested-with: cursor: unchanged (cursor-agent gave no version)",
        "tested-with: t.py::test_a_real_sweep names no agent, so it counts for none",
    ]
    assert (run.readme.read_text(), run.matrix.read_text()) == (before_readme, before_matrix)


def test_a_run_that_cannot_tell_what_it_left_out_writes_nothing(run):
    before = run.readme.read_text()
    assert finish(run) == []
    tested_with.note(report("t.py::test_recall[claude]", "call", "passed"))
    refusals = [
        ("the run was interrupted", finish(run, exitstatus=pytest.ExitCode.INTERRUPTED)),
        ("the run used xdist workers", finish(run, numprocesses=4)),
        ("the run named test paths", finish(run, args_source=pytest.Config.ArgsSource.ARGS)),
        ("--ignore or --lf left", finish(run, ignore=["tests/test_real_agents.py"])),
        ("--ignore or --lf left", finish(run, lf=True)),
    ]
    for why, [line] in refusals:
        assert line.startswith(f"tested-with: not written: {why}"), line
    tested_with.UNCOLLECTED.add("tests/test_real_x.py")
    [line] = finish(run)
    assert (
        line == "tested-with: not written: tests/test_real_x.py failed to collect or skipped whole"
    )
    assert run.agents["claude"].tested_with.version == "1.0"
    assert run.readme.read_text() == before


def test_a_test_names_its_agents_by_parameter_or_by_a_word_of_its_name_possessive_too():
    agents = ["claude", "omp", "pi", "agy", "codex", "cursor"]
    assert tested_with.agents_of("t.py::test_x[claude-omp]", agents) == {"claude", "omp"}
    assert tested_with.agents_of("t.py::test_a_pi_config_and_not_pis_settings", agents) == {"pi"}
    assert tested_with.agents_of("t.py::test_never_through_claudes_socket", agents) == {"claude"}
    assert tested_with.agents_of("t.py::test_a_real_sweep", agents) == set()


def test_the_docs_disagree_when_one_of_them_is_edited_alone():
    tested = {"claude": TestedWith("claude", "2.1.400", TODAY), "omp": TestedWith("omp")}
    readme, matrix = tested_with.with_tested(
        tested_with.README.read_text(), tested_with.MATRIX.read_text(), tested
    )
    assert tested_with.doc_problems(tested, readme, matrix) == []

    [problem] = tested_with.doc_problems(tested, readme.replace("2.1.400", "2.1.401"), matrix)
    assert problem.startswith("app/README.md:")
    [problem] = tested_with.doc_problems(tested, readme, matrix.replace("2.1.400", "2.1.401"))
    assert problem.startswith("docs/agents/adding-a-coding-agent.md:")


def test_a_module_that_failed_to_collect_or_skipped_whole_with_real_agent_tests_holds_the_run(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tested_with, "UNCOLLECTED", set())
    (tmp_path / "test_real.py").write_text("@pytest.mark.real_agent\ndef test_pi(): ...\n")
    (tmp_path / "test_other.py").write_text("def test_x(): ...\n")
    for nodeid, outcome in [
        ("test_real.py", "skipped"),
        ("test_other.py", "skipped"),
        ("test_broken.py", "failed"),
        ("test_real.py::test_pi", "passed"),
    ]:
        tested_with.note_collect(report(nodeid, "collect", outcome), tmp_path)
    assert tested_with.UNCOLLECTED == {"test_real.py", "test_broken.py"}
