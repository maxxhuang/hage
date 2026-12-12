"""The snapshot script builds a public tree: private folders left out, one commit, leak guard run."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
OWNER = "owner@example.com"
PRIVATE_TERM = "acme-corp"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _commit(repo: Path, message: str) -> None:
    _git(repo, "-c", "user.name=W", "-c", "user.email=work@example.org", "commit", "-qm", message)


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "src"
    (src / "scripts").mkdir(parents=True)
    (src / "app").mkdir()
    for name in ("check-private-paths.sh", "public-snapshot.sh"):
        shutil.copy(SCRIPTS / name, src / "scripts" / name)
    (src / "app" / "pyproject.toml").write_text(
        f'authors = [\n    {{ name = "Owner", email = "{OWNER}" }}\n]\n'
    )
    (src / "README.md").write_text("Hello.\n")
    for folder in (".scratch", "app/prototypes", "teaching"):
        (src / folder).mkdir(parents=True, exist_ok=True)
        (src / folder / "note.md").write_text("private\n")
    (src / "scripts" / "private-paths-allow.txt").write_text(
        "# allow-list\n.scratch/note.md\napp/prototypes/note.md\nteaching/note.md\n"
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], check=True)
    _git(src, "add", "-A")
    _commit(src, "one")
    return src


def _snapshot(
    src: Path, out: Path, terms: str | None = PRIVATE_TERM
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "HAGE_PRIVATE_TERMS"}
    if terms is not None:
        env["HAGE_PRIVATE_TERMS"] = terms
    return subprocess.run(
        ["sh", str(src / "scripts" / "public-snapshot.sh"), str(out)],
        cwd=src,
        env=env,
        capture_output=True,
        text=True,
    )


def test_snapshot_leaves_out_private_folders_and_makes_one_commit(source, tmp_path):
    out = tmp_path / "out"
    result = _snapshot(source, out)
    assert result.returncode == 0, result.stdout + result.stderr
    for folder in (".scratch", "app/prototypes", "teaching"):
        assert not (out / folder).exists()
    assert _git(out, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git(out, "log", "--format=%ae %ce").strip() == f"{OWNER} {OWNER}"
    assert _git(out, "config", "user.email").strip() == OWNER
    assert _git(out, "status", "--short") == ""
    assert "note.md" not in (out / "scripts" / "private-paths-allow.txt").read_text()


def test_link_into_private_folder_fails_without_commit(source, tmp_path):
    (source / "README.md").write_text("See [plan](.scratch/map.md).\n")
    _git(source, "add", "-A")
    _commit(source, "two")
    result = _snapshot(source, tmp_path / "out")
    assert result.returncode == 1
    assert "README.md:1" in result.stderr
    assert not (tmp_path / "out" / ".git" / "refs" / "heads" / "main").exists()


def test_owner_term_in_tree_fails_without_commit(source, tmp_path):
    (source / "README.md").write_text(f"Built at {PRIVATE_TERM}.\n")
    _git(source, "add", "-A")
    _commit(source, "two")
    result = _snapshot(source, tmp_path / "out")
    assert result.returncode == 1
    assert PRIVATE_TERM not in result.stdout + result.stderr
    assert not (tmp_path / "out" / ".git" / "refs" / "heads" / "main").exists()


def test_no_owner_terms_fails(source, tmp_path):
    result = _snapshot(source, tmp_path / "out", terms=None)
    assert result.returncode == 2
    assert not (tmp_path / "out").exists()


def test_non_empty_out_dir_fails(source, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "x").write_text("")
    assert _snapshot(source, out).returncode == 2
