"""`just release` refuses, drafts and tags; `release.py check|notes` gate and fill release.yml."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release.py"

FAKE_UV = """\
#!/bin/sh
for last; do :; done
sed "s/^version = .*/version = \\"$last\\"/" app/pyproject.toml > app/pyproject.toml.new
mv app/pyproject.toml.new app/pyproject.toml
echo "# locked $last" >> app/uv.lock
"""

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def commit(work: Path, subject: str) -> None:
    marker = work / "history.txt"
    marker.write_text(marker.read_text() + subject + "\n" if marker.exists() else subject + "\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", subject)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-q", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "config", "commit.gpgsign", "false")
    git(work, "config", "tag.gpgsign", "false")
    (work / "app").mkdir()
    (work / "app" / "pyproject.toml").write_text('[project]\nname = "hage"\nversion = "0.1.0"\n')
    (work / "app" / "uv.lock").write_text("# locked 0.1.0\n")
    (work / "CHANGELOG.md").write_text("# Changelog\n\n")
    (work / "README.md").write_text("hage\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "Initial")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "tag", "-a", "v0.1.0", "-m", "Release v0.1.0")

    commit(work, "Add a feature (#12)")
    git(work, "switch", "-q", "-c", "side")
    commit(work, "Side work")
    git(work, "switch", "-q", "main")
    git(work, "merge", "-q", "--no-ff", "side", "-m", "Merge branch 'side'")
    commit(work, "Fix #13 and closes #14")

    git(work, "push", "-q", "origin", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(FAKE_UV)
    (bin_dir / "uv").chmod(0o755)
    return work


def run(work: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    full_env = {
        "PATH": f"{work.parent / 'bin'}:/usr/bin:/bin",
        "HOME": str(work.parent),
        **GIT_ENV,
        **env,
    }
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=work,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def version_of(work: Path) -> str:
    data = tomllib.loads((work / "app" / "pyproject.toml").read_text())
    return data["project"]["version"]


def changelog(work: Path) -> str:
    return (work / "CHANGELOG.md").read_text()


def finish_draft(work: Path, version: str) -> None:
    text = changelog(work).replace("<!-- draft: edit the lines, then delete this line -->\n", "")
    (work / "CHANGELOG.md").write_text(text)
    done = run(work, "release", version)
    assert done.returncode == 0, done.stderr


# The local flow: `just release X.Y.Z`.


@pytest.mark.parametrize(
    "make_dirty",
    [
        lambda work: (work / "scratch.txt").write_text("draft\n"),
        lambda work: (work / "README.md").write_text("changed\n"),
    ],
    ids=["untracked-file", "modified-file"],
)
def test_refuses_a_dirty_tree(repo, make_dirty):
    make_dirty(repo)

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "uncommitted changes" in done.stderr
    assert version_of(repo) == "0.1.0"


def test_refuses_a_staged_rename_into_a_release_file(repo):
    (repo / "NOTES.md").write_text("# Changelog\n\n")
    git(repo, "add", "NOTES.md")
    git(repo, "commit", "-q", "-m", "Add notes")
    git(repo, "rm", "-q", "CHANGELOG.md")
    git(repo, "commit", "-q", "-m", "Drop the changelog")
    git(repo, "mv", "NOTES.md", "CHANGELOG.md")
    (repo / "app" / "pyproject.toml").write_text('[project]\nname = "hage"\nversion = "0.2.0"\n')

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "uncommitted changes" in done.stderr
    assert "NOTES.md" in done.stderr


def test_refuses_an_untracked_name_with_an_arrow(repo):
    (repo / "app" / "pyproject.toml").write_text('[project]\nname = "hage"\nversion = "0.2.0"\n')
    (repo / "scratch -> CHANGELOG.md").write_text("draft\n")

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "uncommitted changes" in done.stderr
    assert "## v0.2.0" not in changelog(repo)


def test_refuses_when_not_on_main(repo):
    git(repo, "switch", "-q", "-c", "feature")

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "not on main" in done.stderr
    assert version_of(repo) == "0.1.0"


def test_refuses_when_behind_origin_main(repo, tmp_path):
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(repo.parent / "origin.git"), str(clone))
    commit(clone, "Someone else's change")
    git(clone, "push", "-q", "origin", "main")

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "behind origin/main" in done.stderr
    assert version_of(repo) == "0.1.0"


@pytest.mark.parametrize("version", ["0.1.0", "0.0.9", "0.1.0a1"])
def test_refuses_a_version_not_above_the_last_tag(repo, version):
    done = run(repo, "release", version)

    assert done.returncode != 0
    assert "not above the last tag v0.1.0" in done.stderr
    assert version_of(repo) == "0.1.0"


@pytest.mark.parametrize("version", ["0.2.0.dev1", "1.2", "v0.2.0", "0.2.0-rc1", "junk"])
def test_refuses_a_version_that_is_not_a_release_version(repo, version):
    done = run(repo, "release", version)

    assert done.returncode != 0
    assert "not a release version" in done.stderr
    assert version_of(repo) == "0.1.0"


def test_first_run_sets_the_version_and_drafts_the_section_without_committing(repo):
    head = git(repo, "rev-parse", "HEAD")

    done = run(repo, "release", "0.2.0")

    assert done.returncode == 0, done.stderr
    assert "CHANGELOG.md" in done.stdout
    assert version_of(repo) == "0.2.0"
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "tag", "--list", "v0.2.0") == ""
    section = changelog(repo).split("## v0.2.0", 1)[1]
    assert "<!-- draft: edit the lines, then delete this line -->" in section
    assert "- Add a feature (#12)" in section
    assert "- Side work" in section
    assert "Merge branch" not in section


def test_draft_scrubs_close_keywords_from_the_commit_subjects(repo):
    done = run(repo, "release", "0.2.0")

    assert done.returncode == 0, done.stderr
    assert "- (#13) and (#14)" in changelog(repo)
    assert "closes #14" not in changelog(repo)


def test_second_run_refuses_while_the_draft_marker_stays(repo):
    assert run(repo, "release", "0.2.0").returncode == 0

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "still a draft" in done.stderr
    assert git(repo, "tag", "--list", "v0.2.0") == ""


def test_second_run_after_the_edit_commits_and_tags_without_pushing(repo):
    assert run(repo, "release", "0.2.0").returncode == 0
    origin_main = git(repo.parent / "origin.git", "rev-parse", "main")

    done = run(repo, "release", "0.2.0")
    assert done.returncode != 0
    assert "still a draft" in done.stderr

    finish_draft(repo, "0.2.0")

    assert git(repo, "log", "-1", "--format=%s") == "Release v0.2.0"
    assert git(repo, "cat-file", "-t", "v0.2.0") == "tag"
    assert git(repo, "rev-parse", "v0.2.0^{commit}") == git(repo, "rev-parse", "HEAD")
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo.parent / "origin.git", "rev-parse", "main") == origin_main
    assert git(repo.parent / "origin.git", "tag", "--list", "v0.2.0") == ""


def test_refuses_to_commit_a_section_with_a_close_keyword(repo):
    assert run(repo, "release", "0.2.0").returncode == 0
    text = changelog(repo).replace("<!-- draft: edit the lines, then delete this line -->\n", "")
    (repo / "CHANGELOG.md").write_text(text.replace("(#12)", "Fixes #12"))

    done = run(repo, "release", "0.2.0")

    assert done.returncode != 0
    assert "close keyword" in done.stderr
    assert git(repo, "tag", "--list", "v0.2.0") == ""


def test_a_pre_release_needs_no_changelog_section(repo):
    before = changelog(repo)

    done = run(repo, "release", "0.2.0a1")

    assert done.returncode == 0, done.stderr
    assert changelog(repo) == before
    assert git(repo, "log", "-1", "--format=%s") == "Release v0.2.0a1"
    assert git(repo, "cat-file", "-t", "v0.2.0a1") == "tag"
    assert version_of(repo) == "0.2.0a1"


def test_first_release_drafts_from_the_whole_history(repo):
    git(repo, "tag", "-d", "v0.1.0")

    done = run(repo, "release", "0.1.0")

    assert done.returncode == 0, done.stderr
    assert "- Initial" in changelog(repo)


def test_draft_starts_from_the_last_final_tag_not_a_pre_release(repo):
    git(repo, "tag", "-a", "v0.2.0a1", "-m", "Pre-release of 0.2.0")
    commit(repo, "After the pre-release")

    done = run(repo, "release", "0.2.0")

    assert done.returncode == 0, done.stderr
    assert "- Add a feature (#12)" in changelog(repo)
    assert "- After the pre-release" in changelog(repo)


# The CI gate and the body: `release.py check vTAG`, `release.py notes vTAG`.


@pytest.mark.parametrize(
    ("version", "kind"),
    [("0.1.0", "final"), ("0.2.0a1", "pre"), ("0.2.0b2", "pre"), ("0.2.0rc1", "pre")],
)
def test_check_accepts_final_and_pre_release_tags(repo, version, kind):
    (repo / "app" / "pyproject.toml").write_text(
        f'[project]\nname = "hage"\nversion = "{version}"\n'
    )
    (repo / "CHANGELOG.md").write_text(f"# Changelog\n\n## v{version}\n\n- Thing\n")

    done = run(repo, "check", f"v{version}")

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == kind


@pytest.mark.parametrize("tag", ["v0.1.0.dev1", "v0.1", "v0.1.0-rc1", "0.1.0", "v1.2.3.post1"])
def test_check_refuses_other_tags(repo, tag):
    done = run(repo, "check", tag)

    assert done.returncode != 0
    assert "not a release tag" in done.stderr


def test_check_refuses_a_tag_that_is_not_the_package_version(repo):
    done = run(repo, "check", "v0.3.0")

    assert done.returncode != 0
    assert "does not match the package version 0.1.0" in done.stderr


def test_check_refuses_a_final_release_without_a_section(repo):
    done = run(repo, "check", "v0.1.0")

    assert done.returncode != 0
    assert "CHANGELOG.md has no section for v0.1.0" in done.stderr


def test_check_refuses_a_section_that_still_has_the_draft_marker(repo):
    run(repo, "release", "0.2.0")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Draft v0.2.0")

    done = run(repo, "check", "v0.2.0")

    assert done.returncode != 0
    assert "still a draft" in done.stderr


def test_notes_returns_only_the_version_section(repo):
    (repo / "CHANGELOG.md").write_text(
        "# Changelog\n\n## v0.2.0\n\n- New thing\n\n## v0.1.0\n\n- Old thing\n"
    )

    done = run(repo, "notes", "v0.2.0")

    assert done.returncode == 0, done.stderr
    assert done.stdout == "- New thing\n"


@pytest.mark.parametrize("tag", ["v0.1.0.dev1", "v0.1", "0.1.0"])
def test_notes_refuses_a_tag_that_is_not_a_release_tag(repo, tag):
    done = run(repo, "notes", tag)

    assert done.returncode != 0
    assert "not a release tag" in done.stderr
    assert "Traceback" not in done.stderr


def test_notes_for_a_final_release_without_a_section_fails(repo):
    done = run(repo, "notes", "v0.1.0")

    assert done.returncode != 0
    assert "CHANGELOG.md has no section for v0.1.0" in done.stderr


def test_notes_for_a_pre_release_name_the_base_and_compare_from_the_last_tag(repo):
    done = run(repo, "notes", "v0.2.0a1", GITHUB_REPOSITORY="maxxhuang/hage")

    assert done.returncode == 0, done.stderr
    assert "Pre-release of 0.2.0" in done.stdout
    assert "https://github.com/maxxhuang/hage/compare/v0.1.0...v0.2.0a1" in done.stdout


def write_dependencies(work: Path, version: str, dependencies: list[str]) -> None:
    listed = ", ".join(f'"{dependency}"' for dependency in dependencies)
    (work / "app" / "pyproject.toml").write_text(
        f'[project]\nname = "hage"\nversion = "{version}"\ndependencies = [{listed}]\n'
    )


@pytest.mark.parametrize(
    "dependency",
    [
        "agent-client-protocol==1.0.0rc1",
        "fastapi>=2.0a1",
        "pydantic==2.13b2",
        "pygments==2.21.dev3",
        "uvicorn[standard]==0.54.0rc2; python_version >= '3.12'",
        "websockets>=17.2,<18rc1",
    ],
)
def test_check_refuses_a_pre_release_dependency(repo, dependency):
    write_dependencies(repo, "0.2.0a1", [dependency])

    done = run(repo, "check", "v0.2.0a1")

    assert done.returncode != 0
    assert "pre-release dependency" in done.stderr
    assert dependency in done.stderr


@pytest.mark.parametrize(
    "dependency",
    [
        "agent-client-protocol==1.0.0",
        "fastapi>=0.142.2",
        "pydantic>=2.13",
        "uvicorn>=0.54.0,<1",
        "websockets>=17.2; python_version >= '3.12'",
        "httpx2>=2.13.1",
    ],
)
def test_check_accepts_a_final_dependency(repo, dependency):
    write_dependencies(repo, "0.2.0a1", [dependency])

    done = run(repo, "check", "v0.2.0a1")

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "pre"


def load_release_script():
    spec = importlib.util.spec_from_file_location("release", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_hage_dependencies_pin_no_pre_release():
    release = load_release_script()

    assert release.pre_release_dependencies(REPO_ROOT) == []
