"""Which rows the fleet page draws in a window, and the rows a read takes for them (#728, #728 review)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hage import session_window

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "page_shows.json").read_text())
NOW = FIXTURE["now"]
DAY = session_window.DAY


def as_daemon_row(page_row: dict) -> SimpleNamespace:
    return SimpleNamespace(
        archived_at=1.0 if page_row["archived"] else None,
        runs_in=page_row["runsIn"],
        transcript_path="/t.jsonl" if page_row["transcript"] else None,
        created_at=float(page_row["createdAt"]),
        last_activity_at=page_row["lastActivityAt"],
        interrupted={"at": 1.0} if page_row["interrupted"] else None,
    )


SILENT = json.loads((Path(__file__).parent / "fixtures" / "silent.json").read_text())


@pytest.mark.parametrize("case", SILENT["rows"], ids=lambda c: c["name"])
def test_the_daemon_calls_the_rows_silent_that_the_page_does(case):
    row = case["row"]
    got = session_window.silent(row["liveness"], row["lastActivityAt"], SILENT["now"])
    assert got == case["silent"]


@pytest.mark.parametrize("case", FIXTURE["rows"], ids=lambda c: c["name"])
def test_the_daemon_draws_the_rows_the_page_draws_in_each_window(case):
    row = as_daemon_row(case["row"])
    for window in FIXTURE["windows"]:
        got = session_window.page_shows(
            row,
            liveness=case["row"]["liveness"],
            waiting=case["waiting"],
            window=window,
            now=NOW,
        )
        assert got == case["want"][window], window


def test_the_daemon_keeps_a_row_just_outside_the_window_for_the_page_to_cut():
    idle = SimpleNamespace(
        archived_at=None,
        runs_in="driven",
        transcript_path="/t.jsonl",
        created_at=1.0,
        last_activity_at=NOW - 7 * DAY - 60,
        interrupted=None,
    )
    assert not session_window.page_shows(
        idle, liveness="unknown", waiting=False, window="7d", now=NOW
    )
    assert session_window.page_shows(
        idle,
        liveness="unknown",
        waiting=False,
        window="7d",
        now=NOW,
        margin=session_window.CLOCK_MARGIN,
    )


def named_row(sid: str, task: str | None = None, parent: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(session_id=sid, task_id=task, parent_id=parent)


def sample_rows() -> dict[str, SimpleNamespace]:
    rows = [
        named_row("root"),
        named_row("mid", parent="root"),
        named_row("leaf", task="t1", parent="mid"),
        named_row("mate", task="t1"),
        named_row("other"),
    ]
    return {r.session_id: r for r in rows}


def test_a_drawn_row_brings_its_task_and_every_ancestor():
    rows = sample_rows()
    members = lambda task: [r for r in rows.values() if r.task_id == task]  # noqa: E731
    got = session_window.closure({"leaf": rows["leaf"]}, {"leaf"}, rows.get, members)
    assert set(got) == {"leaf", "mate", "mid", "root"}


def test_a_kept_row_brings_its_ancestors_but_not_its_task():
    rows = sample_rows()
    members = lambda task: [r for r in rows.values() if r.task_id == task]  # noqa: E731
    got = session_window.closure({"leaf": rows["leaf"]}, set(), rows.get, members)
    assert set(got) == {"leaf", "mid", "root"}


def test_the_list_path_keeps_the_same_rows_as_the_hint_path():
    rows = sample_rows()
    listed = session_window.needed(list(rows.values()), {"leaf"}, set())
    named = session_window.closure(
        {"leaf": rows["leaf"]},
        {"leaf"},
        rows.get,
        lambda task: [r for r in rows.values() if r.task_id == task],
    )
    assert listed == set(named)
