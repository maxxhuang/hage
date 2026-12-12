"""The advisory concern lint: each rule hits a bad sample and misses a good one (#882)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import commit, git, load_script, make_repo, run_script, script_files

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "concern_lint.py"

lint = load_script("concern_lint")
diff = load_script("concern_diff")


def rule_for(number: int):
    return next(rule for rule in lint.RULES if rule.concern == number)


def hit_lines(hits):
    return [number for number, _message in hits]


DIFF = """\
diff --git a/app/src/hage/a.py b/app/src/hage/a.py
index 1..2 100644
--- a/app/src/hage/a.py
+++ b/app/src/hage/a.py
@@ -3,0 +4,2 @@ def f():
+    x = 1
+    y = 2
@@ -10 +12 @@
-old
+new
@@ -20,2 +21,0 @@
-gone
-gone2
diff --git a/app/tests/b.py b/app/tests/b.py
new file mode 100644
--- /dev/null
+++ b/app/tests/b.py
@@ -0,0 +1,3 @@
+++ x
+y
+z
\\ No newline at end of file
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-a
-b
"""


def test_the_diff_parser_reads_added_lines_per_file():
    added = diff.parse_added(DIFF)

    assert added == {
        "app/src/hage/a.py": {4, 5, 12},
        "app/tests/b.py": {1, 2, 3},
    }


def test_the_diff_parser_reads_a_content_line_that_looks_like_a_header():
    text = "+++ b/x.py\n@@ -0,0 +1 @@\n++++ b/y.py\n"

    assert diff.parse_added(text) == {"x.py": {1}}


@pytest.mark.parametrize(
    ("source", "added", "expected"),
    [
        ("async def rpc():\n    subprocess.run(['x'])\n", {2}, [2]),
        ("async def rpc():\n    subprocess.check_output(['x'])\n", {2}, [2]),
        ("async def rpc():\n    subprocess.Popen(['x'])\n", {2}, [2]),
        ("async def rpc():\n    time.sleep(1)\n", {2}, [2]),
        ("async def rpc():\n    with open('x') as f:\n        pass\n", {2}, [2]),
        ("async def rpc(p):\n    return p.read_text()\n", {2}, [2]),
        ("async def rpc(p):\n    p.write_text('x')\n", {2}, [2]),
        ("async def rpc(p):\n    return artifact_view.read_text(p, 1)\n", {2}, [2]),
    ],
)
def test_loop_rule_hits_a_sync_call_in_async_daemon_code(source, added, expected):
    assert hit_lines(lint.loop_sync_calls(source, added)) == expected


@pytest.mark.parametrize(
    ("source", "added"),
    [
        # awaited through a thread: the call is passed, not made
        ("async def rpc():\n    await asyncio.to_thread(subprocess.run, ['x'])\n", {2}),
        ("async def rpc():\n    await asyncio.to_thread(lambda: open('x'))\n", {2}),
        # a sync helper, called from an async def, is not async code
        ("def helper():\n    subprocess.run(['x'])\n\nasync def rpc():\n    pass\n", {2}),
        # a sync def nested in an async def runs where it is called
        ("async def rpc():\n    def inner():\n        open('x')\n    return inner\n", {3}),
        # not an added line
        ("async def rpc():\n    time.sleep(1)\n", {1}),
    ],
)
def test_loop_rule_misses_a_call_that_is_not_blocking_the_loop(source, added):
    assert lint.loop_sync_calls(source, added) == []


def test_loop_rule_scope_is_every_hage_module_but_not_the_tests():
    assert rule_for(30).applies("app/src/hage/daemon.py")
    assert rule_for(30).applies("app/src/hage/extensions/handoff/daemon.py")
    assert rule_for(30).applies("app/src/hage/web/__init__.py")
    assert rule_for(30).applies("app/src/hage/cli.py")
    assert rule_for(30).applies("app/src/hage/web/terminal.py")
    assert not rule_for(30).applies("app/tests/test_web.py")
    assert not rule_for(30).applies("scripts/concern_lint.py")


@pytest.mark.parametrize(
    ("source", "added"),
    [
        ("def test_x(tmp_path):\n    home = Path.home()\n", {2}),
        ("def test_x():\n    p = os.path.expanduser('~/.hage/x')\n", {2}),
        ("def test_x():\n    p = Path('~/.hage/db.sqlite')\n", {2}),
    ],
)
def test_test_home_rule_hits_the_live_home(source, added):
    assert hit_lines(lint.live_home_uses(source, added)) == [2]


@pytest.mark.parametrize(
    ("source", "added"),
    [
        ("def test_x(tmp_path):\n    p = tmp_path / '.hage'\n", {2}),
        # prose that mentions the path inside a string is not a path use
        ("def test_x():\n    assert 'it writes ~/.hage/update-check.json' in out\n", {2}),
        # a comment is not code
        ("def test_x():\n    pass  # the live ~/.hage is never written\n", {2}),
        ("def test_x():\n    p = Path.home()\n", {1}),
    ],
)
def test_test_home_rule_misses_a_test_home_or_prose(source, added):
    assert lint.live_home_uses(source, added) == []


def test_test_home_rule_skips_the_opt_in_real_tests():
    rule = rule_for(6)

    assert not rule.applies("app/tests/test_real_agents.py")
    assert not rule.applies("app/tests/test_launch_agent_real.py")
    assert not rule.applies("app/tests/test_scheduler_real_api.py")
    assert rule.applies("app/tests/test_agent_skill.py")
    assert not rule.applies("app/src/hage/daemon.py")


@pytest.mark.parametrize(
    "line",
    [
        "    herdr.panes()",
        "    await herdr.new_pane(cwd)",
        "    run_herdr(['agent', 'list'])",
        "    raise HerdrError('no pane')",
        "    from hage.herdr import pane_agents",
        "    from ..herdr import READY_WAIT",
        "    if words[0] != 'herdr':",
    ],
)
def test_herdr_rule_hits_a_herdr_call_in_a_new_core_file(line):
    assert hit_lines(lint.herdr_calls(line + "\n", {1})) == [1]


@pytest.mark.parametrize(
    "line",
    [
        "    # Herdr is one host, not a part of hage",
        '    msg = "Focus in Herdr"',
        "    key = adapter.herdr_join_field",
    ],
)
def test_herdr_rule_misses_prose_and_names_that_are_not_calls(line):
    assert lint.herdr_calls(line + "\n", {1}) == []


def test_herdr_rule_scope_is_every_core_file_but_not_the_extensions():
    rule = rule_for(3)

    assert rule.applies("app/src/hage/store.py")
    assert rule.applies("app/src/hage/web/spare.py")
    assert rule.applies("app/src/hage/daemon.py")
    assert rule.applies("app/src/hage/cli.py")
    assert rule.applies("app/src/hage/web/__init__.py")
    assert not rule.applies("app/src/hage/extensions/terminal-actions/extension.json")
    assert not rule.applies("app/tests/test_herdr_env.py")


def test_the_herdr_rule_flags_a_new_call_in_an_owner_file_but_not_in_all_mode(
    tmp_path, monkeypatch
):
    (tmp_path / "app" / "src" / "hage").mkdir(parents=True)
    (tmp_path / "app" / "src" / "hage" / "daemon.py").write_text(
        "async def panes():\n    return await herdr.panes()\n"
    )
    monkeypatch.setattr(lint, "ROOT", tmp_path)
    added = {"app/src/hage/daemon.py": {2}}

    assert lint.lint(added) == [
        "app/src/hage/daemon.py:2: concern 3: "
        "Herdr call in a core file that does not use Herdr today: say what it does per host"
    ]
    assert lint.lint(added, whole_tree=True) == []


def test_a_line_with_a_concern_lint_waiver_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "app" / "tests").mkdir(parents=True)
    source = (
        "def test_x():\n"
        "    home = Path.home()  # concern-lint: reads only\n"
        "    other = Path.home()\n"
    )
    (tmp_path / "app" / "tests" / "test_x.py").write_text(source)
    monkeypatch.setattr(lint, "ROOT", tmp_path)

    out = lint.lint({"app/tests/test_x.py": {2, 3}})

    assert out == ["app/tests/test_x.py:3: concern 6: Path.home() in a test: use a test home"]


def test_the_lint_script_prints_each_hit_and_exits_zero_in_both_modes(tmp_path):
    repo = make_repo(
        tmp_path, script_files() | {"app/src/hage/daemon.py": "async def rpc():\n    pass\n"}
    )
    (repo / "app/src/hage/daemon.py").write_text("async def rpc():\n    time.sleep(1)\n")
    hit = "app/src/hage/daemon.py:2: concern 30:"

    diff_mode = run_script(repo, "scripts/concern_lint.py")
    all_mode = run_script(repo, "scripts/concern_lint.py", "--all")

    assert diff_mode.returncode == all_mode.returncode == 0, diff_mode.stderr + all_mode.stderr
    assert hit in diff_mode.stdout
    assert hit in all_mode.stdout


def test_the_lint_script_reports_no_base_and_exits_zero_on_a_tag_style_checkout(tmp_path):
    repo = make_repo(tmp_path, script_files(), branch="other")

    done = run_script(repo, "scripts/concern_lint.py")

    assert done.returncode == 0, done.stderr
    assert done.stdout == "No base ref (main or origin/main): nothing to lint.\n"


def test_the_lint_script_header_names_the_base_and_its_merge_base(tmp_path):
    repo = make_repo(tmp_path, script_files())
    short = git(repo, "rev-parse", "--short", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, {"notes.txt": "a note\n"})

    done = run_script(repo, "scripts/concern_lint.py")

    assert done.stdout.splitlines()[0] == f"base main (merge-base {short})"


def test_the_whole_tree_has_no_hits_for_concerns_3_6_or_30(capsys):
    assert lint.main(["--all"]) == 0

    hits = [
        line
        for line in capsys.readouterr().out.splitlines()
        if any(f": concern {n}: " in line for n in (3, 6, 30))
    ]
    assert hits == []
