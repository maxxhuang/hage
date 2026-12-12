"""The concern scripts' shared git helper: the base ref falls back to origin/main, and the header
names the base and its merge-base (#879, #882)."""

from __future__ import annotations

from conftest import commit, git, load_script, make_repo

diff = load_script("concern_diff")


def test_the_default_base_falls_back_to_origin_main_without_a_local_main(tmp_path, monkeypatch):
    repo = make_repo(tmp_path, {"a.txt": "a\n"}, branch="other")
    git(repo, "update-ref", "refs/remotes/origin/main", "other")
    monkeypatch.setattr(diff, "ROOT", repo)

    assert diff.resolve_base("main") == "origin/main"


def test_the_default_base_is_none_when_neither_main_nor_origin_main_exists(tmp_path, monkeypatch):
    repo = make_repo(tmp_path, {"a.txt": "a\n"}, branch="other")
    monkeypatch.setattr(diff, "ROOT", repo)

    assert diff.resolve_base("main") is None


def test_an_explicit_base_is_used_as_it_is_named(tmp_path, monkeypatch):
    repo = make_repo(tmp_path, {"a.txt": "a\n"}, branch="other")
    monkeypatch.setattr(diff, "ROOT", repo)

    assert diff.resolve_base("other") == "other"
    assert diff.resolve_base("no-such-ref") is None


def test_the_header_names_the_base_and_its_merge_base(tmp_path, monkeypatch):
    repo = make_repo(tmp_path, {"a.txt": "a\n"})
    short = git(repo, "rev-parse", "--short", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, {"b.txt": "b\n"})
    monkeypatch.setattr(diff, "ROOT", repo)

    assert diff.header("main") == f"base main (merge-base {short})\n"


def test_a_non_ascii_path_keeps_its_own_name_in_the_diff(tmp_path, monkeypatch):
    repo = make_repo(tmp_path, {"app/src/hage/café.py": "x = 1\n"})
    (repo / "app/src/hage/café.py").write_text("x = 1\ny = 2\n")
    (repo / "app/src/hage/naïve.py").write_text("z = 3\n")
    monkeypatch.setattr(diff, "ROOT", repo)

    assert diff.added_lines("HEAD") == {
        "app/src/hage/café.py": {2},
        "app/src/hage/naïve.py": {1},
    }
    assert diff.changed_paths("HEAD") == ["app/src/hage/café.py", "app/src/hage/naïve.py"]
