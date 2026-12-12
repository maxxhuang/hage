"""The concern path map: each glob names a tracked path, and the matcher reads globs as git does."""

from __future__ import annotations

import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest
from conftest import load_script, make_repo, run_script, script_files

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "concerns.py"
LIST = REPO_ROOT / "docs" / "agents" / "cross-cutting-concerns.md"

concerns = load_script("concerns")
CONCERNS = concerns.load(LIST.read_text())
PATH_CASES = [(c.number, glob) for c in CONCERNS for glob in c.paths]


@cache
def tracked_paths() -> list[str]:
    return load_script("concern_diff").tracked_files()


def git_glob_matches(glob: str) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", "--", f":(glob){glob}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()


def test_the_map_has_path_globs():
    assert len(PATH_CASES) >= 10


@pytest.mark.parametrize(("number", "glob"), PATH_CASES, ids=lambda v: str(v))
def test_each_glob_matches_a_tracked_path(number, glob):
    matched = [p for p in tracked_paths() if concerns.glob_matches(glob, p)]

    assert matched, f"concern {number}: {glob!r} matches no tracked path"


@pytest.mark.parametrize(("number", "glob"), PATH_CASES, ids=lambda v: str(v))
def test_the_matcher_agrees_with_git_glob_pathspecs(number, glob):
    mine = sorted(p for p in tracked_paths() if concerns.glob_matches(glob, p))

    assert mine == sorted(git_glob_matches(glob)), f"concern {number}: {glob!r}"


@pytest.mark.parametrize(
    ("glob", "path", "expected"),
    [
        ("app/src/hage/daemon*.py", "app/src/hage/daemon.py", True),
        ("app/src/hage/daemon*.py", "app/src/hage/daemon_log.py", True),
        ("app/src/hage/daemon*.py", "app/src/hage/extensions/x/daemon.py", False),
        ("app/src/hage/daemon*.py", "app/src/hage/daemon/x.py", False),
        ("docs/**", "docs/agents/a.md", True),
        ("docs/**", "docs/x.md", True),
        ("docs/**", "docs", False),
        ("docs/**", "docs2/x.md", False),
        ("app/src/hage/extensions/*/hook.py", "app/src/hage/extensions/claude/hook.py", True),
        ("app/src/hage/extensions/*/hook.py", "app/src/hage/extensions/claude/sub/hook.py", False),
        ("app/src/hage/extensions/**/*.js", "app/src/hage/extensions/a/b/page.js", True),
        ("a/**/b.py", "a/b.py", True),
        ("a/**/b.py", "a/x/y/b.py", True),
        ("a/**/b.py", "a/xb.py", False),
        (".github/**", ".github/workflows/ci.yml", True),
        ("justfile", "justfile", True),
        ("justfile", "scripts/justfile", False),
    ],
)
def test_the_matcher_reads_globs_as_git_does(glob, path, expected):
    assert concerns.glob_matches(glob, path) is expected


SAMPLE = """\
# Cross-cutting concerns

### 1. Alpha

- **Trigger**: the change adds a daemon.
  It keeps going on a second line.
- **Action**: do the alpha thing.
- **Enforced by**: `app/tests/test_a.py`; partly manual
- **Paths**: `app/src/hage/daemon*.py`, `scripts/**`

### 2. Beta

- **Trigger**: the change edits docs.
- **Action** (a parenthetical note): do the beta thing.
- **Enforced by**: manual

#### Traps that already cost us

- A trap bullet with no label.

### 3. Gamma

- **Trigger**: the change edits the justfile.
- **Action**: do the gamma thing.
- **Enforced by**: manual
- **Paths**: `justfile`
"""


def test_the_parser_reads_labels_paths_and_continuations():
    parsed = concerns.load(SAMPLE)

    assert [c.number for c in parsed] == [1, 2, 3]
    assert parsed[0].title == "Alpha"
    assert parsed[0].fields["Trigger"] == [
        "the change adds a daemon. It keeps going on a second line."
    ]
    assert parsed[1].fields["Action"] == ["do the beta thing."]
    assert parsed[0].paths == ["app/src/hage/daemon*.py", "scripts/**"]
    assert parsed[1].paths == []


def test_a_bold_bullet_under_a_subsection_is_not_a_field():
    text = "### 1. A\n\n- **Trigger**: x\n- **Action**: y\n\n#### Sub\n\n- **Paths**: `z`\n"

    assert concerns.load(text)[0].paths == []


@pytest.mark.parametrize(
    ("changed", "numbers"),
    [
        (["app/src/hage/daemon_log.py"], [1]),
        (["scripts/x/y.sh"], [1]),
        (["justfile"], [3]),
        (["docs/x.md"], []),
        ([], []),
    ],
)
def test_a_change_matches_the_concerns_whose_paths_it_touches(changed, numbers):
    parsed = concerns.load(SAMPLE)

    hits = [c.number for c in concerns.matching(parsed, changed)]

    assert hits == numbers


def test_a_concern_without_paths_is_printed_as_check_by_hand():
    parsed = concerns.load(SAMPLE)

    out = concerns.render(parsed, ["justfile"], "main")

    assert "### 3. Gamma" in out
    assert "Check by hand:\n  2. Beta\n" in out


def test_the_recipe_script_runs_against_head():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert "Check by hand:" in done.stdout


def test_the_concern_map_script_reports_no_base_and_exits_zero(tmp_path):
    repo = make_repo(tmp_path, script_files(), branch="other")

    done = run_script(repo, "scripts/concerns.py")

    assert done.returncode == 0, done.stderr
    assert done.stdout == "No base ref (main or origin/main): nothing to lint.\n"
