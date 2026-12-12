"""A session whose cwd is a temporary folder is marked, so the fleet can hide it."""

from __future__ import annotations

import os
import tempfile

import pytest

from hage.tempcwd import is_temp_cwd


@pytest.mark.parametrize(
    "cwd",
    [
        "/tmp/x",
        "/private/tmp/claude-501/-Users-me/abc/scratchpad/A/projA-claude",
        "/private/var/folders/zz/abc/T/pytest-1/test0",
        "/tmp",
    ],
)
def test_temporary_roots(cwd):
    assert is_temp_cwd(cwd)


@pytest.mark.parametrize(
    "cwd",
    [
        "/Users/<user>/Data/hage",
        "/tmpfoo/x",
        "/private/tmpx",
        "/",
        None,
        "",
    ],
)
def test_not_temporary(cwd):
    assert not is_temp_cwd(cwd)


def test_the_configured_temp_dir_counts(monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", "/hage-test-tmpdir")
    assert is_temp_cwd("/hage-test-tmpdir/work")
    assert not is_temp_cwd("/hage-test-elsewhere/work")


def test_a_symlink_into_a_temp_folder_counts(tmp_path):
    # tmp_path is itself temporary, so the root is a folder inside it.
    root = (tmp_path / "temp-root").resolve()
    root.mkdir()
    link = tmp_path / "scratch"
    os.symlink(root, link)
    assert is_temp_cwd(str(link / "proj"), [root])
    assert not is_temp_cwd(str(tmp_path / "proj"), [root])
