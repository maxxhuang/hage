"""`hage.state.items(prefix)`: the keys under a prefix, in key order, for one extension."""

from __future__ import annotations

import pytest

from hage.extension_host import StateStore

KEYS = [
    "",
    "a",
    "a%",
    "a_",
    "a*",
    "a?",
    "ab",
    "ab/1",
    "abc",
    "b",
    "é",
    "éa",
    "é/1",
    "ÿ",
    "😀",
    "😀x",
    "\U0010ffff",
    "\U0010ffffq",
    "퟿",
    "",
    "z\U0010ffff",
    "zz",
]
PREFIXES = [
    "",
    "a",
    "a%",
    "a_",
    "a*",
    "a?",
    "ab",
    "ab/",
    "b",
    "é",
    "ÿ",
    "😀",
    "\U0010ffff",
    "z",
    "퟿",
    "",
    "zz",
    "x",
]


@pytest.fixture
def store(tmp_path) -> StateStore:
    db = StateStore(tmp_path / "hage.db")
    for key in KEYS:
        db.put("ext", key, {"key": key})
    db.put("other", "a", {"key": "other"})
    return db


@pytest.mark.parametrize("prefix", PREFIXES)
def test_items_are_the_keys_that_start_with_the_prefix_in_key_order(store, prefix):
    want = [(k, {"key": k}) for k in sorted(KEYS) if k.startswith(prefix)]
    assert store.items("ext", prefix) == want


def test_items_of_one_extension_never_include_another(store):
    assert store.items("other", "") == [("a", {"key": "other"})]
