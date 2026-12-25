"""The tested-with versions that a real-agent run writes (#925), from faked run results: no agent
binary runs."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import tested_with

from hage.adapters.base import TestedWith

pytest_plugins = ["pytester"]

TODAY = "2026-12-19"
TESTS = Path(__file__).resolve().parent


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
    tested_with.note(report("t.py::test_a_claude_sweep", "call", "failed"))
    before_readme, before_matrix = run.readme.read_text(), run.matrix.read_text()

    said = finish(run)

    for name, agent in run.agents.items():
        assert agent.tested_with == TestedWith(agent.check, "1.0", "2026-12-01"), name
    assert said == [
        "tested-with: claude: unchanged (1 failed, 1 not run)",
        "tested-with: omp: unchanged (1 failed)",
        "tested-with: pi: unchanged (1 skipped)",
        "tested-with: agy: unchanged (1 skipped)",
        "tested-with: codex: unchanged (1 deselected)",
        "tested-with: cursor: unchanged (cursor-agent gave no version)",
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


def test_a_real_agent_test_names_an_agent_or_it_is_reported_by_name():
    agents = ["claude", "pi"]
    assert tested_with.nameless(["t.py::test_a_pi_x", "t.py::test_a_real_sweep"], agents) == [
        "t.py::test_a_real_sweep"
    ]


PLUGIN = "tested_with_plugin"


@pytest.fixture
def empty_run_state(monkeypatch):
    """The run's state, empty for one inner pytest run, and three fake agents. The real registry
    stays out: pytester rolls sys.modules back at teardown and would unload its adapters."""
    monkeypatch.setattr(
        tested_with, "every_adapter", lambda: dict.fromkeys(["claude", "pi", "codex"])
    )
    for name, empty in [
        ("UNCOLLECTED", set()),
        ("SELECTED", set()),
        ("OUTCOMES", {}),
        ("DESELECTED", set()),
        ("ROOT", tested_with.ROOT),
    ]:
        monkeypatch.setattr(tested_with, name, empty)


@pytest.fixture
def pytester(pytester):
    """Inner runs set the asyncio fixture loop scope, so pytest-asyncio prints no warning, and
    register the `real_agent` marker, so its tests are not unknown."""
    pytester.makeini(
        "[pytest]\n"
        "asyncio_default_fixture_loop_scope = function\n"
        "markers =\n"
        "    real_agent: drives a real agent binary\n"
    )
    return pytester


def test_the_plugin_hooks_record_selected_deselected_failed_and_skipped_whole_end_to_end(
    pytester, empty_run_state
):
    pytester.makepyfile(
        test_run="""
import pytest

@pytest.mark.real_agent
def test_a_claude_passes():
    pass

@pytest.mark.real_agent
def test_a_pi_fails():
    assert False

@pytest.mark.real_agent
def test_a_codex_is_deselected():
    pass
""",
        test_skipped_module="""
import pytest

pytest.skip("no binary", allow_module_level=True)

@pytest.mark.real_agent
def test_a_claude_in_a_skipped_module():
    pass
""",
    )

    pytester.runpytest_inprocess("-p", PLUGIN, "-k", "not codex")

    assert tested_with.SELECTED == {
        "test_run.py::test_a_claude_passes",
        "test_run.py::test_a_pi_fails",
    }
    assert tested_with.DESELECTED == {"test_run.py::test_a_codex_is_deselected"}
    assert tested_with.OUTCOMES == {
        "test_run.py::test_a_claude_passes": "passed",
        "test_run.py::test_a_pi_fails": "failed",
    }
    assert tested_with.UNCOLLECTED == {"test_skipped_module.py"}


def test_a_real_agent_test_that_names_no_agent_fails_the_run_at_collection(
    pytester, empty_run_state
):
    pytester.makepyfile(
        test_sweep="""
import pytest

@pytest.mark.real_agent
def test_a_real_sweep_for_no_second_writer():
    pass
"""
    )

    result = pytester.runpytest_inprocess("-p", PLUGIN)

    assert result.ret != 0
    assert "test_sweep.py::test_a_real_sweep_for_no_second_writer" in (
        result.stdout.str() + result.stderr.str()
    )
    assert tested_with.OUTCOMES == {}


def test_a_run_with_no_real_agent_test_does_not_build_the_adapter_registry(
    pytester, empty_run_state, monkeypatch
):
    def built():
        raise AssertionError("the adapter registry was built")

    monkeypatch.setattr(tested_with, "every_adapter", built)
    pytester.makepyfile(test_plain="def test_x():\n    pass\n")

    result = pytester.runpytest_inprocess("-p", PLUGIN)

    assert result.ret == 0


@pytest.mark.parametrize(
    "filter_args", [["-m", "not real_agent"], ["-k", "not no_second_writer"]], ids=["mark", "name"]
)
def test_a_nameless_real_agent_test_deselected_by_a_filter_still_fails_the_run(
    pytester, empty_run_state, filter_args
):
    pytester.makepyfile(
        test_sweep="""
import pytest

@pytest.mark.real_agent
def test_a_real_sweep_for_no_second_writer():
    pass
"""
    )

    result = pytester.runpytest_inprocess("-p", PLUGIN, *filter_args)

    node = "test_sweep.py::test_a_real_sweep_for_no_second_writer"
    assert result.ret != 0
    assert node in (result.stdout.str() + result.stderr.str())
    assert tested_with.DESELECTED == {node}


def dynamic_marks(source: str) -> list[int]:
    """The lines that reach a marker by a name that is not a string literal: a getattr on the
    mark registry or on a name bound to it, and any call to the registry's `__getattr__`."""
    tree = ast.parse(source)

    def is_mark(node: ast.expr, names: set[str]) -> bool:
        return (isinstance(node, ast.Attribute) and node.attr == "mark") or (
            isinstance(node, ast.Name) and (node.id == "mark" or node.id in names)
        )

    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)]
    names: set[str] = set()
    grew = True
    while grew:
        before = len(names)
        for node in assigns:
            if is_mark(node.value, names):
                names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        grew = len(names) > before

    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "__getattr__":
            if is_mark(func.value, names):
                lines.append(node.lineno)
        elif (
            isinstance(func, ast.Name)
            and func.id == "getattr"
            and len(node.args) >= 2
            and is_mark(node.args[0], names)
            and not (isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str))
        ):
            lines.append(node.lineno)
    return sorted(lines)


def test_the_guard_flags_a_marker_whose_name_is_not_a_string_literal():
    assert dynamic_marks('mark = getattr(pytest.mark, "real_" + "agent")\n') == [1]
    assert dynamic_marks('name = "agent"\ngetattr(mark, name)\n') == [2]
    assert dynamic_marks('getattr(pytest.mark, "real_agent")\n') == []


def test_the_guard_flags_a_getattr_on_a_name_bound_to_the_mark_registry():
    assert dynamic_marks('m = pytest.mark\ngetattr(m, "real_" + "agent")\n') == [2]


def test_the_guard_flags_a_call_to_the_mark_registrys_getattr_dunder():
    assert dynamic_marks('pytest.mark.__getattr__("real_agent")\n') == [1]
    assert dynamic_marks('m = pytest.mark\nm.__getattr__("real_agent")\n') == [2]


def test_no_test_module_builds_a_marker_from_a_name_that_is_not_a_literal():
    found = {
        path.name: lines
        for path in TESTS.rglob("*.py")
        if (lines := dynamic_marks(path.read_text()))
    }
    assert found == {}
