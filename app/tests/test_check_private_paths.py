"""The leak guard fails on private data in tracked files, outside its allow-list."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-private-paths.sh"
HOME_PATH = "/" + "Users/alice/projects/x"


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("scripts/private-terms.local\n")
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "check-private-paths.sh")
    (tmp_path / "scripts" / "private-paths-allow.txt").write_text("# allow-list\n")
    (tmp_path / "README.md").write_text("Use ~/projects/x or /Users/<user>/x.\n")
    _add(tmp_path)
    return tmp_path


def _add(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)


def _scan(
    repo: Path, terms: str | None = None, base: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("HAGE_PRIVATE_TERMS", "HAGE_SCAN_BASE")}
    if terms is not None:
        env["HAGE_PRIVATE_TERMS"] = terms
    if base is not None:
        env["HAGE_SCAN_BASE"] = base
    return subprocess.run(
        ["sh", "scripts/check-private-paths.sh"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def test_clean_tree_passes(repo):
    result = _scan(repo)
    assert result.returncode == 0, result.stdout + result.stderr


def test_home_path_in_new_file_fails_with_file_line_and_rule(repo):
    (repo / "notes.md").write_text("one\nsee " + HOME_PATH + "\n")
    _add(repo)
    result = _scan(repo)
    assert result.returncode == 1
    assert "notes.md:2: home-path" in result.stdout
    assert "alice" not in result.stdout + result.stderr


def _allow(repo: Path, *paths: str) -> None:
    (repo / "scripts" / "private-paths-allow.txt").write_text(
        "# allow-list\n" + "".join(p + "\n" for p in paths)
    )
    _add(repo)


def test_allow_listed_file_passes(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    _allow(repo, "old.md")
    result = _scan(repo, terms="")
    assert result.returncode == 0, result.stdout + result.stderr


def test_allow_list_does_not_cover_other_files(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "old.md")
    result = _scan(repo)
    assert result.returncode == 1
    assert "new.md:1: home-path" in result.stdout
    assert "old.md" not in result.stdout


def test_stale_allow_list_entry_fails(repo):
    (repo / "old.md").write_text("scrubbed\n")
    _allow(repo, "old.md")
    result = _scan(repo, terms="acme")
    assert result.returncode == 1
    assert "old.md: stale" in result.stdout


def test_term_from_environment_fails_case_insensitively_without_echo(repo):
    (repo / "about.md").write_text("Built at ACME Corp.\n")
    _add(repo)
    result = _scan(repo, terms="widgets\nacme")
    assert result.returncode == 1
    assert "about.md:1: term 2" in result.stdout
    assert "acme" not in (result.stdout + result.stderr).lower()


def test_term_from_local_file(repo):
    (repo / "scripts" / "private-terms.local").write_text("# mine\nacme\n")
    (repo / "about.md").write_text("Built at ACME Corp.\n")
    _add(repo)
    result = _scan(repo)
    assert result.returncode == 1
    hits = [line for line in result.stdout.splitlines() if not line.startswith("scan:")]
    assert hits == ["about.md:1: term 1"]


def test_no_terms_skips_term_and_stale_checks(repo):
    (repo / "about.md").write_text("Built at ACME Corp.\n")
    _allow(repo, "about.md")
    result = _scan(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped the term check" in result.stdout


def _commit(repo: Path, message: str = "change") -> str:
    _add(repo)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", message], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return head.stdout.strip()


def test_allow_list_growth_against_base_fails(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "old.md")
    base = _commit(repo, "base")
    _allow(repo, "old.md", "new.md")
    _commit(repo)
    result = _scan(repo, base=base)
    assert result.returncode == 1
    assert "new.md: new allow-list entry" in result.stdout
    assert "old.md: new" not in result.stdout


def test_allow_list_shrink_against_base_passes(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    (repo / "gone.md").write_text(HOME_PATH + "\n")
    _allow(repo, "old.md", "gone.md")
    base = _commit(repo, "base")
    (repo / "gone.md").unlink()
    _allow(repo, "old.md")
    _commit(repo)
    result = _scan(repo, base=base)
    assert result.returncode == 0, result.stdout + result.stderr


def test_allow_list_growth_with_trailer_for_the_path_passes(repo):
    base = _commit(repo, "base")
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "new.md")
    _commit(repo, "Add new.md\n\nAllow-private-path: new.md")
    _commit(repo, "later")
    result = _scan(repo, base=base)
    assert result.returncode == 0, result.stdout + result.stderr


def test_trailer_for_another_path_does_not_allow_growth(repo):
    base = _commit(repo, "base")
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "new.md")
    _commit(repo, "Add new.md\n\nAllow-private-path: other.md")
    result = _scan(repo, base=base)
    assert result.returncode == 1
    assert "new.md: new allow-list entry" in result.stdout


def test_base_on_a_side_branch_compares_from_the_fork_point(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    _allow(repo, "old.md")
    fork = _commit(repo, "fork")
    _allow(repo)
    (repo / "old.md").unlink()
    main_tip = _commit(repo, "main scrubs old.md")
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", fork], check=True)
    _commit(repo, "branch work")
    result = _scan(repo, base=main_tip)
    assert result.returncode == 0, result.stdout + result.stderr


def test_unknown_base_is_an_error(repo):
    _commit(repo, "base")
    missing = "0123456789abcdef0123456789abcdef01234567"
    result = _scan(repo, base=missing)
    assert result.returncode == 2
    assert missing in result.stderr
    assert "HAGE_SCAN_BASE" in result.stderr
    assert "force push" in result.stderr


def test_no_base_skips_the_growth_check(repo):
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "new.md")
    _commit(repo)
    result = _scan(repo, terms="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped the allow-list growth check" in result.stdout


def test_all_zero_base_skips_the_growth_check(repo):
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "new.md")
    _commit(repo)
    result = _scan(repo, terms="", base="0" * 40)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped the allow-list growth check" in result.stdout


def test_base_without_allow_list_counts_each_entry_as_new_with_a_note(repo):
    (repo / "scripts" / "private-paths-allow.txt").unlink()
    base = _commit(repo, "base")
    (repo / "new.md").write_text(HOME_PATH + "\n")
    _allow(repo, "new.md")
    _commit(repo)
    result = _scan(repo, base=base)
    assert result.returncode == 1
    assert "has no scripts/private-paths-allow.txt" in result.stdout
    assert "new.md: new allow-list entry" in result.stdout


def test_crlf_allow_list_entry_matches(repo):
    (repo / "old.md").write_text(HOME_PATH + "\n")
    (repo / "scripts" / "private-paths-allow.txt").write_bytes(b"# allow-list\r\nold.md \r\n")
    _add(repo)
    base = _commit(repo, "base")
    _commit(repo)
    result = _scan(repo, terms="acme", base=base)
    assert result.returncode == 0, result.stdout + result.stderr
