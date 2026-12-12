"""Every store write to a session row sends a session event, so the fleet page reads it by a
hint (#733). A setter that sends none is on `store.NO_HINT`, with its reason."""

from __future__ import annotations

import ast
import inspect
import re
import time

import pytest

from hage import store as store_module
from hage.extension_host import SESSION_EVENTS
from hage.store import NO_HINT, Store

WRITES_A_ROW = re.compile(r"(UPDATE session |INSERT INTO session |DELETE FROM session )")
TELLS = re.compile(r'_tell\(\s*"([^"]+)"')
CHANGED = re.compile(r"self\._changed\(")


def _row_writers() -> dict[str, list[str]]:
    """Each Store method whose SQL writes the session table, and the events it tells."""
    source = inspect.getsource(store_module)
    tree = ast.parse(source)
    (cls,) = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Store"]
    out = {}
    for fn in cls.body:
        if isinstance(fn, ast.FunctionDef):
            text = ast.get_source_segment(source, fn) or ""
            if WRITES_A_ROW.search(text):
                out[fn.name] = TELLS.findall(text) + ["session.changed"] * len(
                    CHANGED.findall(text)
                )
    return out


def test_every_setter_that_writes_a_session_row_sends_a_session_event():
    writers = _row_writers()
    assert "set_liveness" in writers and "create_session" in writers
    silent = sorted(
        name
        for name, told in writers.items()
        if name not in NO_HINT and not set(told) & SESSION_EVENTS
    )
    assert silent == [], f"these write a session row and send no hint: {silent}"


def test_the_no_hint_list_names_only_row_writers_that_send_nothing():
    writers = _row_writers()
    for name, why in NO_HINT.items():
        assert name in writers, name
        assert not set(writers[name]) & SESSION_EVENTS, name
        assert why.strip(), name


def _store_with_row() -> tuple[Store, list[tuple[str, dict]]]:
    store = Store.in_memory()
    store.adopt(
        session_id="s_a",
        agent_type="fake",
        agent_session_id="s_a-native",
        cwd="/srv/billing-api",
        transcript_path=None,
        last_activity_at=100.0,
        discovered_at=100.0,
    )
    told: list[tuple[str, dict]] = []
    store.observe = lambda event, payload: told.append((event, payload))
    return store, told


@pytest.mark.parametrize(
    "act",
    [
        lambda s: s.set_liveness("s_a", "exited-crashed"),
        lambda s: s.set_activity("s_a", 200.0),
        lambda s: s.set_cwd("s_a", "/srv/billing-api/web"),
        lambda s: s.set_transcript("s_a", "/srv/t.jsonl"),
        lambda s: s.set_runs_in("s_a", "pane"),
        lambda s: s.set_reported("s_a", "m-1", None, time.time()),
        lambda s: s.bind_agent_session("s_a", "s_a-other"),
        lambda s: s.fix_name("s_a"),
        lambda s: s.set_started_by("s_a", extension="ext", label="by ext"),
    ],
    ids=[
        "liveness",
        "activity",
        "cwd",
        "transcript",
        "runs_in",
        "reported",
        "bind",
        "fix_name",
        "started_by",
    ],
)
def test_a_setter_tells_the_row_it_changed(act):
    store, told = _store_with_row()
    act(store)
    assert ("session.changed", {"sessionId": "s_a"}) in told


def test_an_activity_time_that_did_not_move_sends_nothing():
    store, told = _store_with_row()
    store.set_activity("s_a", 100.0)
    assert told == []
