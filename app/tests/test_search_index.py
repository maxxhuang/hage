"""The built-in `search` extension's index, `search.db`: text match and the sync from labels.
Loaded by spec; the daemon-level behaviour is in `test_search_extension.py`."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
import time
from types import SimpleNamespace

import pytest

from hage.extension_host import BUILTINS

_spec = importlib.util.spec_from_file_location(
    "search_under_test",
    BUILTINS / "search" / "daemon.py",
    submodule_search_locations=[str(BUILTINS / "search")],
)
search = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = search
_spec.loader.exec_module(search)


FTS5 = search.fts5_probe().state == "ok"
needs_fts5 = pytest.mark.skipif(not FTS5, reason="this SQLite has no FTS5 trigram tokenizer")
pytestmark = needs_fts5


def doc(key, text, *, title=None, place="live", last=1.0, task_id=None, kind="sessions"):
    return search.Doc(
        kind=kind,
        key=key,
        session_id=key if kind == "sessions" else None,
        task_id=task_id,
        title=title or key,
        text=text,
        place=place,
        binding=key if kind == "sessions" else None,
        last_activity=last,
        extra={},
    )


@pytest.fixture
def index(tmp_path):
    idx = search.Index(tmp_path / "search.db")
    idx.sync(
        "sessions",
        [
            doc("fake/a", "billing-api\nfix the failing test"),
            doc("fake/b", "pay gateway\nthe api retries and timeouts"),
            doc("fake/c", "unrelated notes", place="archived"),
        ],
    )
    return idx


def hits(idx, query, **kw):
    out = idx.search(query, kinds=("sessions",), **kw)
    return [h["key"] for h in out["sessions"]["hits"]]


def test_contains_is_a_case_insensitive_substring(index):
    assert hits(index, "API") == ["fake/a", "fake/b"]
    assert hits(index, "ing-api") == ["fake/a"]


def test_bm25_matches_every_word_anywhere_in_the_text(index):
    assert hits(index, "failing timeouts") == []
    assert hits(index, "fix failing") == ["fake/a"]
    assert hits(index, "gateway timeouts") == ["fake/b"]


def test_a_query_of_two_characters_matches_by_contains_only(index):
    assert hits(index, "ap") == ["fake/a", "fake/b"]


def test_a_hit_says_its_match_place_binding_and_a_highlighted_snippet(index):
    (hit,) = index.search("failing", kinds=("sessions",))["sessions"]["hits"]
    assert hit["match"] == "text"
    assert hit["place"] == "live" and hit["binding"] == "fake/a" and hit["sessionId"] == "fake/a"
    assert "failing" in hit["snippet"]
    start, end = hit["highlights"][0]
    assert hit["snippet"][start:end].lower() == "failing"


def test_an_empty_query_lists_the_closed_sessions_by_place(index):
    out = index.search("", kinds=("sessions",))["sessions"]
    assert [h["key"] for h in out["hits"]] == ["fake/c"]
    assert out["count"] == 1


def test_the_state_counts_of_an_empty_query_are_over_every_place(index):
    out = index.search("", kinds=("sessions",), places=("live",))["sessions"]
    assert [h["key"] for h in out["hits"]] == ["fake/a", "fake/b"]
    assert out["states"] == {"live": 2, "exited": 0, "archived": 1, "forgotten": 0, "disk": 0}


def test_sync_removes_what_is_gone_and_changes_what_moved(index):
    index.sync("sessions", [doc("fake/a", "billing-api\nfix the failing test", place="archived")])
    out = index.search("", kinds=("sessions",), places=("archived",))["sessions"]
    assert [h["key"] for h in out["hits"]] == ["fake/a"]
    assert hits(index, "gateway") == []


def test_an_index_that_is_deleted_is_made_again_empty(tmp_path):
    path = tmp_path / "search.db"
    search.Index(path).sync("sessions", [doc("fake/a", "billing-api")])
    path.unlink()
    again = search.Index(path)
    assert again.search("billing", kinds=("sessions",))["sessions"]["count"] == 0


def test_an_index_of_another_format_is_made_again(tmp_path):
    path = tmp_path / "search.db"
    search.Index(path).sync("sessions", [doc("fake/a", "billing-api")])
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 0")
    assert search.Index(path).search("billing", kinds=("sessions",))["sessions"]["count"] == 0


def test_the_fts5_trigram_probe_is_ok_on_this_python():
    assert search.fts5_probe().state == "ok"


def test_an_index_in_a_folder_that_does_not_exist_makes_the_folder(tmp_path):
    index = search.Index(tmp_path / "fresh-home" / search.DB)
    index.sync("sessions", [doc("s1", "billing-api")])
    assert hits(index, "billing") == ["s1"]


def message(binding, offset, text, *, n=0, role="agent", at=1.0):
    seq = offset * search.ORDINALS + n
    return search.Doc(
        kind="messages",
        key=f"{binding}#{seq}",
        session_id=None,
        task_id=None,
        title="",
        text=text,
        place="live",
        binding=binding,
        last_activity=at,
        extra={"role": role, "turn": None},
        seq=seq,
    )


def sessions(place_a):
    return [
        doc("fake/a", "billing-api\nfix the failing test", place=place_a),
        doc("fake/b", "pay gateway\nthe api retries and timeouts"),
        doc("fake/c", "unrelated notes", place="archived"),
    ]


@pytest.fixture
def with_messages(index):
    index.add_messages(
        "fake/a",
        "fake/a",
        [
            message("fake/a", 10, "the rounding is wrong"),
            message("fake/a", 20, "a second look at the rounding"),
            message("fake/a", 30, "rounding fixed in the batch job"),
        ],
    )
    return index


def message_hits(idx, query, **kw):
    return idx.search(query, kinds=("messages",), **kw)["messages"]


def test_a_message_hit_has_its_session_its_offset_and_its_role(with_messages):
    (hit,) = message_hits(with_messages, "fixed")["hits"]
    assert hit["kind"] == "messages" and hit["key"] == "fake/a#30000"
    assert hit["sessionId"] == "fake/a" and hit["binding"] == "fake/a"
    assert hit["title"] == "fake/a" and hit["place"] == "live"
    assert (hit["offset"], hit["role"], hit["turn"]) == (30, "agent", None)


def test_a_message_hit_takes_the_title_from_of_the_newest_session_row_of_its_binding(
    with_messages,
):
    for key, title_from, last in (("fake/a#old", "name", 1.0), ("fake/a#new", "agent", 2.0)):
        with_messages.upsert(
            search.Doc(
                kind="sessions",
                key=key,
                session_id=key,
                task_id=None,
                title=key,
                text=key,
                place="live",
                binding="fake/a",
                last_activity=last,
                extra={"facts": {"titleFrom": title_from}},
            )
        )
    (hit,) = message_hits(with_messages, "fixed")["hits"]
    assert hit["titleFrom"] == "agent"


def test_adding_a_message_twice_adds_it_once(with_messages):
    again = with_messages.add_messages("fake/a", "fake/a", [message("fake/a", 10, "x")])
    assert again == 0
    assert message_hits(with_messages, "rounding")["count"] == 3


def test_an_empty_query_lists_no_messages(with_messages):
    no_states = dict.fromkeys(("live", "exited", "archived", "forgotten", "disk"), 0)
    found = message_hits(with_messages, "")
    assert (found["count"], found["hits"], found["states"]) == (0, [], no_states)


def test_a_message_takes_the_place_of_its_session_when_the_session_moves(with_messages):
    with_messages.sync("sessions", sessions("archived"))
    assert message_hits(with_messages, "rounding", places=("live",))["count"] == 0
    (hit,) = message_hits(with_messages, "fixed", places=("archived",))["hits"]
    assert hit["place"] == "archived"


def test_a_scope_by_binding_searches_only_that_sessions_messages(with_messages):
    with_messages.sync("sessions", sessions("live"))
    with_messages.add_messages("fake/b", "fake/b", [message("fake/b", 5, "rounding in pay")])
    assert message_hits(with_messages, "rounding", binding="fake/b")["count"] == 1


def test_context_gives_the_messages_around_a_hit_in_order(with_messages):
    out = with_messages.context("fake/a#20000", before=1, after=1)
    assert [m["text"] for m in out["messages"]] == [
        "the rounding is wrong",
        "a second look at the rounding",
        "rounding fixed in the batch job",
    ]
    assert [m["hit"] for m in out["messages"]] == [False, True, False]
    assert out["sessionId"] == "fake/a"


def test_two_texts_at_one_offset_keep_their_order(index):
    index.add_messages(
        "fake/a",
        "fake/a",
        [message("fake/a", 10, "first text", n=0), message("fake/a", 10, "second text", n=1)],
    )
    out = index.context("fake/a#10001", before=1, after=0)
    assert [m["text"] for m in out["messages"]] == ["first text", "second text"]


def test_context_of_a_message_that_is_not_indexed_is_none(index):
    assert index.context("fake/z#1", before=1, after=1) is None


def test_messages_of_a_session_with_no_label_row_are_dropped(with_messages):
    with_messages.sync("sessions", [doc("fake/b", "pay gateway")])
    assert message_hits(with_messages, "rounding")["count"] == 0


def test_a_backfill_mark_goes_when_its_session_goes(with_messages):
    with_messages.mark_backfilled("fake/a")
    with_messages.sync("sessions", [doc("fake/b", "pay gateway")])
    assert with_messages.backfilled() == set()


def artifact(
    artifact_id, text, *, status="kept", place="live", task_id=None, missing=False, capped=False
):
    return search.Doc(
        kind="artifacts",
        key=str(artifact_id),
        session_id="fake/a",
        task_id=task_id,
        title=f"notes-{artifact_id}.md",
        text=text,
        place=place,
        binding=None,
        last_activity=float(artifact_id),
        extra={
            "status": status,
            "missing": missing,
            "capped": capped,
            "ref": None,
            "label": text,
            "stat": None,
        },
    )


@pytest.fixture
def artifacts(tmp_path):
    idx = search.Index(tmp_path / "search.db")
    idx.sync(
        "artifacts",
        [
            artifact(1, "retry budget in the plan\nbody text about backoff"),
            artifact(2, "scratch notes on the retry budget", status="hidden"),
            artifact(3, "gateway timeouts", status="dismissed"),
            artifact(4, "old retry plan", status="found", place="forgotten"),
        ],
    )
    return idx


def artifact_hits(idx, query, **kw):
    out = idx.search(query, kinds=("artifacts",), **kw)
    return sorted(h["key"] for h in out["artifacts"]["hits"])


def test_an_artifact_is_found_by_its_content_as_text_match(artifacts):
    (hit,) = artifacts.search("backoff", kinds=("artifacts",))["artifacts"]["hits"]
    assert hit["kind"] == "artifacts" and hit["key"] == "1"
    assert hit["match"] == "text" and hit["place"] == "live"
    assert "backoff" in hit["snippet"]


def test_an_artifact_hit_says_its_artifact_id_status_and_owner(artifacts):
    (hit,) = artifacts.search("backoff", kinds=("artifacts",))["artifacts"]["hits"]
    assert hit["artifactId"] == 1
    assert hit["status"] == "kept" and hit["missing"] is False and hit["capped"] is False
    assert hit["sessionId"] == "fake/a" and hit["title"] == "notes-1.md"


def test_hidden_and_dismissed_artifacts_are_left_out_unless_asked_for(artifacts):
    assert artifact_hits(artifacts, "retry") == ["1", "4"]
    assert artifact_hits(artifacts, "retry", statuses=["hidden"]) == ["2"]
    assert artifact_hits(artifacts, "timeouts", statuses=["dismissed"]) == ["3"]


def test_an_artifact_hit_carries_a_missing_and_a_capped_flag(tmp_path):
    idx = search.Index(tmp_path / "search.db")
    idx.sync(
        "artifacts",
        [artifact(5, "deleted plan", missing=True), artifact(6, "long log", capped=True)],
    )
    hits = {
        h["key"]: h
        for h in idx.search("", kinds=("artifacts",), places=("live",))["artifacts"]["hits"]
    }
    assert hits["5"]["missing"] is True and hits["5"]["capped"] is False
    assert hits["6"]["capped"] is True and hits["6"]["missing"] is False


def test_an_artifact_is_filtered_by_its_owners_task_and_place(artifacts):
    assert artifact_hits(artifacts, "retry", places=("live",)) == ["1"]
    assert artifact_hits(artifacts, "retry", places=("forgotten",)) == ["4"]
    assert artifact_hits(artifacts, "retry", task_ids=["t-none"]) == []


def test_an_artifact_that_is_missing_still_matches_its_label(tmp_path):
    idx = search.Index(tmp_path / "search.db")
    idx.sync("artifacts", [artifact(7, "design doc for the ledger")])
    assert artifact_hits(idx, "ledger") == ["7"]


def test_a_batch_of_a_session_with_no_agent_id_yet_is_refused_not_dropped(tmp_path):
    from hage.extension_api import Batch

    index = search.Index(tmp_path / "search.db")
    batch = Batch(
        "s_1",
        [{"type": "text", "role": "user", "text": "rounding", "ref": {"turn": 0, "offset": 0}}],
    )
    with pytest.raises(RuntimeError, match="no agent session id"):
        search.store_batch(index, {"agent": "codex", "agentSessionId": None}, batch)
    search.store_batch(index, None, batch)


def test_a_resume_that_fails_after_the_wait_is_reported_by_the_next_call(monkeypatch):
    disk = sys.modules["search_under_test.disk"]
    monkeypatch.setattr(disk, "RESUME_WAIT", 0.01)

    class Sessions:
        def adoptBinding(self, agent, sid):
            return {"sessionId": "s_1", "adopted": True}

        def resume(self, sid, model, effort, caller=None):
            time.sleep(0.2)
            raise ValueError("the agent refused")

    on_disk = search.OnDisk(
        SimpleNamespace(sessions=Sessions()), lambda: None, lambda: set(), lambda sid: None
    )
    on_disk._entry = lambda key: {}
    on_disk.check_entry = lambda key: {"checks": []}
    assert on_disk.resume(search.ResumeParams(key="codex/x"))["pending"] is True
    time.sleep(0.4)
    with pytest.raises(ValueError, match="the agent refused"):
        on_disk.resume(search.ResumeParams(key="codex/x"))


def test_the_on_disk_snapshot_is_dated_by_the_scan_not_by_the_read():
    class Sessions:
        def inventory(self, **params):
            return {
                "inventoryId": "i-1",
                "scanning": False,
                "items": [],
                "total": 0,
                "nextOffset": None,
                "errors": [],
                "scannedAt": 100.0,
            }

    on_disk = search.OnDisk(
        SimpleNamespace(sessions=Sessions()), lambda: None, lambda: set(), lambda sid: None
    )
    assert on_disk.listing()["at"] == 100.0
