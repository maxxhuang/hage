"""New records of a JSONL file whose writer may rewrite it whole (#231).

omp 17.4.0 rewrites its transcript during a turn (an older `read` result becomes "[Superseded by
a newer read of this file]"), by a temp file and a rename or in place, so the file can shrink.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from hage.tail import Tail


def rec(i: int, text: str = "x") -> dict:
    return {"id": f"e{i}", "text": text}


def write(path: Path, records: list[dict], mode: str = "w") -> None:
    with path.open(mode) as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def ids(tail: Tail) -> list[str]:
    return [r["id"] for _, r in tail.records()]


def test_it_gives_each_appended_record_once_with_where_it_starts(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    write(path, [rec(1)])
    tail = Tail(str(path), from_end=True)
    write(path, [rec(2)], "a")
    with path.open("a") as fh:
        fh.write('{"id": "e3", "te')

    got = tail.records()
    assert [r["id"] for _, r in got] == ["e2"]
    assert got[0][0] == len(json.dumps(rec(1))) + 1
    with path.open("a") as fh:
        fh.write('xt": "x"}\n')
    assert ids(tail) == ["e3"]
    assert ids(tail) == []


def test_a_file_that_comes_later_is_read_from_its_start(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    tail = Tail(str(path), from_end=True)
    assert tail.records() == []
    write(path, [rec(1), rec(2)])
    assert ids(tail) == ["e1", "e2"]


def test_after_a_rewrite_that_shrinks_the_file_it_goes_on_after_its_last_record(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    write(path, [rec(1, "long " * 50), rec(2)])
    tail = Tail(str(path), from_end=False)
    assert ids(tail) == ["e1", "e2"]

    temp = tmp_path / "t.tmp"
    write(temp, [rec(1, "[Superseded]"), rec(2), rec(3)])
    os.replace(temp, path)
    assert ids(tail) == ["e3"]


def test_after_an_in_place_rewrite_that_grows_the_file_it_goes_on_after_its_last_record(
    tmp_path: Path,
):
    path = tmp_path / "t.jsonl"
    write(path, [rec(1, "long " * 20), rec(2)])
    tail = Tail(str(path), from_end=False)
    tail.records()

    write(path, [rec(1, "short"), rec(2), rec(3, "y" * 300), rec(4)])
    assert ids(tail) == ["e3", "e4"]


def test_a_rewrite_that_lost_its_last_record_goes_on_from_the_end(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    write(path, [rec(1), rec(2, "a" * 100)])
    tail = Tail(str(path), from_end=False)
    tail.records()

    write(path, [rec(7)])
    assert ids(tail) == []
    write(path, [rec(8)], "a")
    assert ids(tail) == ["e8"]
