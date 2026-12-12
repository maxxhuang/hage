"""The built-in `search` extension in a daemon: `search.db` in the hage home, kept by the sweep
and the session events, read by `ext.search.search`. No model: text match only."""

from __future__ import annotations

import json
import shutil
import sqlite3
import time

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext

from hage import extension_host
from hage.daemon import _ExtensionCore
from hage.extension_host import BUILTINS, ExtensionHost
from hage.paths import Paths


def _has_fts5_trigram() -> bool:
    try:
        sqlite3.connect(":memory:").execute(
            "CREATE VIRTUAL TABLE t USING fts5(x, tokenize='trigram')"
        )
    except sqlite3.Error:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _has_fts5_trigram(), reason="this SQLite has no FTS5 trigram tokenizer"
)

ID = "search"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def search(paths, query: str = "", **params) -> dict:
    return await call(paths, f"ext.{ID}.search", {"query": query, **params})


def without_meaning(result: dict) -> dict:
    return {k: v for k, v in result.items() if k != "meaning"}


async def made(paths, **params) -> str:
    result = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/ledger-svc", **params})
    return result["sessionId"]


async def sweep(daemon) -> None:
    await daemon.sweep()
    await daemon.extensions.drain()


async def test_the_first_search_makes_the_index_in_the_hage_home(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        assert not (paths.home / "search.db").exists()
        await sweep(daemon)
        await search(paths, "billing")
    assert (paths.home / "search.db").exists()


def test_the_extension_loads_on_a_home_that_does_not_exist_and_opens_no_index(tmp_path):
    home = tmp_path / "fresh-home"
    host = ExtensionHost(Paths.resolve(home, ledger=tmp_path / "ledger"))
    result = host.load(register_off=True)
    assert ID in result["loaded"], result["failed"]
    assert not home.exists()


async def test_a_deleted_index_is_built_again_from_the_labels(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        await search(paths, "billing")
    (paths.home / "search.db").unlink()
    async with running_daemon(paths, adapter) as daemon:
        await sweep(daemon)
        out = await search(paths, "billing", kinds=["sessions"])
    assert [h["title"] for h in out["sessions"]["hits"]] == ["tmp/ledger-svc"]


async def test_a_session_hit_takes_the_card_g_title_your_description_else_the_folder(
    paths, adapter
):
    async with running_daemon(paths, adapter) as daemon:
        described = await made(paths, name="billing-api")
        await call(
            paths, "session.describe", {"sessionId": described, "description": "Fix the ledger"}
        )
        await made(paths, name="billing-cron")
        await sweep(daemon)
        out = await search(paths, "billing", kinds=["sessions"])
    titles = {h["sessionId"] == described: h["title"] for h in out["sessions"]["hits"]}
    assert titles == {True: "Fix the ledger", False: "tmp/ledger-svc"}


async def test_a_forgotten_session_takes_the_same_title_rule_from_its_saved_record(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await call(paths, "session.describe", {"sessionId": sid, "description": "Fix the ledger"})
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        await daemon.extensions.drain()
        out = await search(paths, "billing", kinds=["sessions"], filters={"state": ["forgotten"]})
    (hit,) = out["sessions"]["hits"]
    assert (hit["place"], hit["title"]) == ("forgotten", "Fix the ledger")


async def test_a_session_is_keyed_on_its_binding(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        agent_session_id = daemon.store.get(sid).agent_session_id
        out = await search(paths, "billing", kinds=["sessions"])
    (hit,) = out["sessions"]["hits"]
    assert hit["key"] == hit["binding"] == f"fake/{agent_session_id}"
    assert hit["sessionId"] == sid and hit["place"] == "live" and hit["match"] == "text"


async def test_the_sessions_kind_finds_the_name_the_folder_and_the_task(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        made_task = await call(paths, "task.new", {"description": "Billing cleanup"})
        sid = await made(paths, name="billing-api")
        await call(paths, "session.assign", {"sessionId": sid, "task": made_task["name"]})
        await sweep(daemon)
        by_name = await search(paths, "billing-api", kinds=["sessions"])
        by_folder = await search(paths, "ledger-svc", kinds=["sessions"])
        by_task = await search(paths, "cleanup", kinds=["sessions"])
    assert [h["sessionId"] for h in by_name["sessions"]["hits"]] == [sid]
    assert [h["sessionId"] for h in by_folder["sessions"]["hits"]] == [sid]
    assert [h["sessionId"] for h in by_task["sessions"]["hits"]] == [sid]


async def test_a_session_hit_says_its_agent_and_its_folder(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        out = await search(paths, "billing-api", kinds=["sessions"])
    (hit,) = out["sessions"]["hits"]
    assert (hit["sessionId"], hit["agent"], hit["cwd"]) == (sid, "fake", "/tmp/ledger-svc")


async def test_the_session_ask_is_searched(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="pay")
        turn = {"start_offset": 0, "end_offset": 5, "started_at": 1.0, "ended_at": 2.0}
        daemon.store.save_turns(
            sid, 1, {}, [{**turn, "end_reason": "completed", "source": "human"}], reset=False
        )
        daemon.store.put_turn_text(
            sid, 0, 5, {"request": "first", "session_ask": "rotate the signing keys"}
        )
        await sweep(daemon)
        out = await search(paths, "signing keys", kinds=["sessions"])
    assert [h["sessionId"] for h in out["sessions"]["hits"]] == [sid]


async def test_the_tasks_kind_finds_a_task_and_counts_its_sessions(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        task = await call(paths, "task.new", {"description": "Billing cleanup"})
        await sweep(daemon)
        before = await search(paths, "billing", kinds=["tasks"])
        sid = await made(paths, name="pay")
        await call(paths, "session.assign", {"sessionId": sid, "task": task["name"]})
        await sweep(daemon)
        after = await search(paths, "billing", kinds=["tasks"])
    (hit,) = before["tasks"]["hits"]
    assert hit["taskId"] == task["taskId"] and hit["sessionCount"] == 0
    assert after["tasks"]["hits"][0]["sessionCount"] == 1


async def test_a_filter_by_task_state_and_age_narrows_the_sessions(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        task = await call(paths, "task.new", {"description": "Billing cleanup"})
        in_task = await made(paths, name="billing-a")
        await call(paths, "session.assign", {"sessionId": in_task, "task": task["name"]})
        await made(paths, name="billing-b")
        old = await made(paths, name="billing-c")
        daemon.store.set_activity(old, time.time() - 30 * 86400)
        await call(paths, "session.archive", {"sessionId": old})
        await sweep(daemon)
        by_task = await search(paths, "billing", kinds=["sessions"], filters={"task": task["name"]})
        archived = await search(
            paths, "billing", kinds=["sessions"], filters={"state": ["archived"]}
        )
        recent = await search(
            paths, "billing", kinds=["sessions"], filters={"lastActivity": 7 * 86400}
        )
    assert [h["sessionId"] for h in by_task["sessions"]["hits"]] == [in_task]
    assert [h["sessionId"] for h in archived["sessions"]["hits"]] == [old]
    assert old not in [h["sessionId"] for h in recent["sessions"]["hits"]]


async def test_a_filter_by_two_tasks_finds_the_sessions_of_either(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        first = await call(paths, "task.new", {"description": "Billing cleanup"})
        second = await call(paths, "task.new", {"description": "Billing reports"})
        a = await made(paths, name="billing-a")
        b = await made(paths, name="billing-b")
        await made(paths, name="billing-c")
        await call(paths, "session.assign", {"sessionId": a, "task": first["name"]})
        await call(paths, "session.assign", {"sessionId": b, "task": second["name"]})
        await sweep(daemon)
        out = await search(
            paths, "billing", kinds=["sessions"], filters={"task": [first["name"], second["name"]]}
        )
    assert sorted(h["sessionId"] for h in out["sessions"]["hits"]) == sorted([a, b])


async def test_an_empty_kind_list_searches_nothing_and_a_session_scope_lists_no_sessions(
    paths, adapter
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        none = await search(paths, "billing", kinds=[])
        scoped = await search(paths, "billing", scope=sid, kinds=["sessions", "tasks", "messages"])
    assert without_meaning(none) == {}
    assert without_meaning(scoped) == {
        "messages": {
            "count": 0,
            "offset": 0,
            "exactTotal": 0,
            "relatedTotal": 0,
            "hits": [],
            "states": dict.fromkeys(("live", "exited", "archived", "forgotten", "disk"), 0),
            "progress": {"done": 1, "total": 1},
        }
    }


async def test_an_empty_query_lists_the_closed_sessions(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        live = await made(paths, name="live-one")
        archived = await made(paths, name="archived-one")
        await call(paths, "session.archive", {"sessionId": archived})
        await sweep(daemon)
        out = await search(paths, "", kinds=["sessions"])
    assert [h["sessionId"] for h in out["sessions"]["hits"]] == [archived]
    assert live not in [h["sessionId"] for h in out["sessions"]["hits"]]


async def test_a_rename_shows_in_search_after_the_sweep(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.name", {"sessionId": sid, "name": "ledger-sync"})
        await sweep(daemon)
        new = await search(paths, "ledger-sync", kinds=["sessions"])
        old = await search(paths, "billing-api", kinds=["sessions"])
    assert [h["sessionId"] for h in new["sessions"]["hits"]] == [sid]
    assert old["sessions"]["hits"] == []


async def test_archiving_moves_the_hit_to_archived(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.archive", {"sessionId": sid})
        await daemon.extensions.drain()
        out = await search(paths, "billing", kinds=["sessions"], filters={"state": ["archived"]})
    assert [(h["sessionId"], h["place"]) for h in out["sessions"]["hits"]] == [(sid, "archived")]


async def test_a_forget_keeps_the_hit_as_forgotten_and_a_restore_brings_it_back(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        await daemon.extensions.drain()
        gone = await search(paths, "billing", kinds=["sessions"], filters={"state": ["forgotten"]})
        await call(paths, "session.unforget", {"sessionId": sid})
        await daemon.extensions.drain()
        back = await search(paths, "billing", kinds=["sessions"], filters={"state": ["live"]})
    (kept,) = gone["sessions"]["hits"]
    assert (kept["sessionId"], kept["place"]) == (sid, "forgotten")
    assert [(h["sessionId"], h["place"]) for h in back["sessions"]["hits"]] == [(sid, "live")]


async def test_a_forget_that_keeps_nothing_removes_the_hit(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        daemon.store.remove(sid)
        await daemon.extensions.drain()
        out = await search(paths, "billing", kinds=["sessions"])
    assert (out["sessions"]["count"], out["sessions"]["hits"]) == (0, [])


async def test_the_fts5_check_is_declared_and_passes(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        checks, features = daemon.extensions.doctor_declared()
    (check,) = [c for c in checks if c.id == f"{ID}.fts5"]
    assert check.probe(paths).state == "ok"
    assert any(f.id == f"{ID}.fts5" for f in features)


async def test_a_session_removed_during_the_sweep_is_skipped_and_the_rest_are_refreshed(
    paths, adapter, monkeypatch
):
    async with running_daemon(paths, adapter) as daemon:
        gone = await made(paths, name="gone-one")
        kept = await made(paths, name="kept-one")
        await sweep(daemon)
        await call(paths, "session.name", {"sessionId": kept, "name": "ledger-sync"})
        original = _ExtensionCore.name_sources

        def removed(self, session_id):
            if session_id == gone:
                raise LookupError(session_id)
            return original(self, session_id)

        monkeypatch.setattr(_ExtensionCore, "name_sources", removed)
        await sweep(daemon)
        out = await search(paths, "ledger-sync", kinds=["sessions"])
    assert [h["sessionId"] for h in out["sessions"]["hits"]] == [kept]


async def test_a_filter_kind_narrows_the_kinds_searched(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await call(paths, "task.new", {"description": "Billing cleanup"})
        await sweep(daemon)
        only_tasks = await search(paths, "billing", filters={"kind": ["tasks"]})
        both = await search(paths, "billing", kinds=["sessions"], filters={"kind": ["tasks"]})
    assert set(without_meaning(only_tasks)) == {"tasks"}
    assert only_tasks["tasks"]["count"] == 1
    assert without_meaning(both) == {}


async def test_the_count_is_the_whole_match_and_the_hits_are_cut_to_the_limit(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        for name in ("billing-one", "billing-two", "billing-three"):
            await made(paths, name=name)
        await sweep(daemon)
        out = await search(paths, "billing", kinds=["sessions"], limitPerKind=2)
    assert out["sessions"]["count"] == 3
    assert len(out["sessions"]["hits"]) == 2


async def test_an_empty_query_with_a_state_filter_counts_every_place(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-one")
        await made(paths, name="billing-two")
        gone = await made(paths, name="billing-three")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": gone})
        await call(paths, "session.forget", {"sessionId": gone})
        await daemon.extensions.drain()
        live = await search(paths, "", kinds=["sessions"], filters={"state": ["live"]})
    assert live["sessions"]["states"] == {
        "live": 2,
        "exited": 0,
        "archived": 0,
        "forgotten": 1,
        "disk": 0,
    }


async def test_the_state_counts_are_the_whole_match_with_or_without_a_state_filter(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-one")
        await made(paths, name="billing-two")
        gone = await made(paths, name="billing-three")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": gone})
        await call(paths, "session.forget", {"sessionId": gone})
        await daemon.extensions.drain()
        plain = await search(paths, "billing", kinds=["sessions"], limitPerKind=1)
        forgotten = await search(
            paths, "billing", kinds=["sessions"], limitPerKind=1, filters={"state": ["forgotten"]}
        )
    expected = {"live": 2, "exited": 0, "archived": 0, "forgotten": 1, "disk": 0}
    assert plain["sessions"]["states"] == expected
    assert forgotten["sessions"]["states"] == expected
    assert [h["place"] for h in forgotten["sessions"]["hits"]] == ["forgotten"]


def _file_find(path, **kw) -> dict:
    return {"value": str(path), "kind": "file", "how": "mentioned", "ref": [1, 0], **kw}


def _add(daemon, session_id: str, rows: list[dict], extractor: str = "artifacts.file") -> None:
    daemon.store.put_artifacts(extractor, session_id, rows, at=time.time())
    daemon._artifacts_changed(session_id)


async def artifacts(paths, query: str = "", **params) -> list[dict]:
    out = await search(paths, query, kinds=["artifacts"], **params)
    return out["artifacts"]["hits"]


async def test_an_artifact_file_is_found_by_its_text_and_says_its_owner(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "plan.md"
        note.write_text("# Plan\nthe retry budget is capped\n")
        _add(daemon, sid, [_file_find(note, mediaType="text/markdown")])
        await daemon.extensions.drain()
        (hit,) = await artifacts(paths, "retry budget")
    assert hit["kind"] == "artifacts" and hit["artifactId"] and hit["match"] == "text"
    assert hit["sessionId"] == sid and hit["place"] == "live" and hit["status"] == "found"
    assert hit["missing"] is False and hit["capped"] is False and hit["ref"] == [1, 0]
    assert "retry budget" in hit["snippet"]


async def test_an_artifact_is_found_by_its_owners_task_and_folder(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        task = await call(paths, "task.new", {"description": "Billing cleanup"})
        sid = await made(paths, name="pay")
        await call(paths, "session.assign", {"sessionId": sid, "task": task["name"]})
        note = tmp_path / "notes.txt"
        note.write_text("nothing special here")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        by_task = await artifacts(paths, "cleanup")
        by_folder = await artifacts(paths, "ledger-svc")
    assert [h["sessionId"] for h in by_task] == [sid]
    assert [h["sessionId"] for h in by_folder] == [sid]


async def test_a_new_find_shows_in_search_without_a_sweep(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        assert await artifacts(paths, "zebra-plan") == []
        note = tmp_path / "zebra-plan.md"
        note.write_text("zebra-plan body")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        hits = await artifacts(paths, "zebra-plan")
    assert [h["sessionId"] for h in hits] == [sid]


async def test_a_hidden_or_dismissed_artifact_shows_only_when_asked(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "scratch.md"
        note.write_text("scratch-marker")
        _add(daemon, sid, [_file_find(note)])
        (row,) = daemon.store.list_artifacts(session_id=sid)
        daemon.store.set_artifact_status(row.id, "hidden")
        daemon._artifacts_changed(sid)
        await daemon.extensions.drain()
        default = await artifacts(paths, "scratch-marker")
        hidden = await artifacts(paths, "scratch-marker", filters={"status": ["hidden"]})
    assert default == []
    (hit,) = hidden
    assert hit["status"] == "hidden" and hit["sessionId"] == sid


async def test_a_text_file_is_read_to_512_kb_and_says_it_is_capped(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        big = tmp_path / "long.log"
        big.write_text("head-marker " + "x" * (600 * 1024) + " tail-marker")
        _add(daemon, sid, [_file_find(big)])
        await daemon.extensions.drain()
        (head,) = await artifacts(paths, "head-marker")
        tail = await artifacts(paths, "tail-marker")
    assert head["capped"] is True and tail == []


async def test_a_binary_file_is_not_read_but_its_name_is_found(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        blob = tmp_path / "heap-dump.bin"
        blob.write_bytes(b"\x00\x01binary-secret\x00")
        _add(daemon, sid, [_file_find(blob)])
        await daemon.extensions.drain()
        by_content = await artifacts(paths, "binary-secret")
        (by_name,) = await artifacts(paths, "heap-dump")
    assert by_content == []
    assert by_name["sessionId"] == sid and by_name["missing"] is False


async def test_an_edited_file_is_read_again_at_the_sweep(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "plan.md"
        note.write_text("alpha-word")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        assert len(await artifacts(paths, "alpha-word")) == 1
        note.write_text("beta-words-longer")
        await sweep(daemon)
        new = await artifacts(paths, "beta-words")
        old = await artifacts(paths, "alpha-word")
    assert [h["sessionId"] for h in new] == [sid]
    assert old == []


async def test_a_deleted_file_keeps_its_label_and_loses_its_text(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "vanished-plan.md"
        note.write_text("gamma-word")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        note.unlink()
        await sweep(daemon)
        by_text = await artifacts(paths, "gamma-word")
        (by_label,) = await artifacts(paths, "vanished-plan")
    assert by_text == []
    assert by_label["missing"] is True and by_label["sessionId"] == sid


async def test_a_url_artifact_is_found_by_its_label_only(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        _add(
            daemon,
            sid,
            [{"value": "https://example.com/report-42", "kind": "url", "title": "Quarterly"}],
            extractor="artifacts.url",
        )
        await daemon.extensions.drain()
        (hit,) = await artifacts(paths, "report-42")
    assert hit["sessionId"] == sid and hit["missing"] is False and hit["capped"] is False


async def test_an_artifact_of_a_forgotten_session_is_found_as_forgotten(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "kept-plan.md"
        note.write_text("forgotten-body")
        _add(daemon, sid, [_file_find(note)])
        (row,) = daemon.store.list_artifacts(session_id=sid)
        daemon.store.set_artifact_status(row.id, "kept")
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        await daemon.extensions.drain()
        (hit,) = await artifacts(paths, "forgotten-body", filters={"state": ["forgotten"]})
        live = await artifacts(paths, "forgotten-body", filters={"state": ["live"]})
    assert hit["sessionId"] == sid and hit["place"] == "forgotten" and live == []


async def test_an_archived_owners_artifact_is_found_as_archived(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "archived-plan.md"
        note.write_text("archived-body")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        await call(paths, "session.archive", {"sessionId": sid})
        await daemon.extensions.drain()
        archived = await artifacts(paths, "archived-body", filters={"state": ["archived"]})
        live = await artifacts(paths, "archived-body", filters={"state": ["live"]})
    assert [(h["sessionId"], h["place"]) for h in archived] == [(sid, "archived")]
    assert live == []


async def test_a_new_description_is_searched_and_the_file_text_is_kept(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "plan.md"
        note.write_text("kept-body-word")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        (row,) = daemon.store.list_artifacts(session_id=sid)
        daemon.store.set_artifact_description(row.id, "the migration sequence")
        daemon._artifacts_changed(sid)
        await daemon.extensions.drain()
        by_description = await artifacts(paths, "migration sequence")
        by_text = await artifacts(paths, "kept-body-word")
    assert [h["sessionId"] for h in by_description] == [sid]
    assert [h["sessionId"] for h in by_text] == [sid]


async def test_a_deleted_artifact_leaves_the_search(paths, adapter, tmp_path):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "doomed.md"
        note.write_text("doomed-body")
        _add(daemon, sid, [_file_find(note)])
        await daemon.extensions.drain()
        assert len(await artifacts(paths, "doomed-body")) == 1
        daemon.store.delete_artifact(daemon.store.list_artifacts(session_id=sid)[0].id)
        daemon._artifacts_changed(sid)
        await daemon.extensions.drain()
        assert await artifacts(paths, "doomed-body") == []


async def test_a_test_home_fetches_no_model_and_embeds_nothing(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        out = await search(paths, "billing", kinds=["sessions"])
    assert [h["match"] for h in out["sessions"]["hits"]] == ["text"]
    assert not (paths.home / "search-model").exists()
    db = sqlite3.connect(paths.home / "search.db")
    try:
        assert db.execute("SELECT COUNT(*) FROM vec_chunk").fetchone()[0] == 0
    finally:
        db.close()


def test_the_meaning_features_are_off_in_a_test_home(paths, monkeypatch):
    from hage import preflight

    monkeypatch.delenv("HAGE_INFERENCE", raising=False)
    diagnosis = preflight.diagnose(paths)
    meaning = [d for d in diagnosis.features if d.feature.words.startswith("Meaning")]
    assert len(meaning) == 3
    assert {d.state for d in meaning} == {"off"}
    assert all("outside the default home" in d.off_by for d in meaning)


async def context(paths, hit: dict, query: str, **params) -> dict:
    return await call(
        paths,
        f"ext.{ID}.context",
        {"hit": {"key": hit["key"], "kind": hit["kind"]}, "query": query, **params},
    )


async def test_a_session_hits_context_gives_its_facts_and_all_its_labels_marked(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        made_task = await call(paths, "task.new", {"description": "Billing cleanup"})
        sid = await made(paths, name="billing-api")
        await call(paths, "session.assign", {"sessionId": sid, "task": made_task["name"]})
        await sweep(daemon)
        (hit,) = (await search(paths, "billing", kinds=["sessions"]))["sessions"]["hits"]
        out = await context(paths, hit, "billing")
    facts = out["session"]
    assert (facts["sessionId"], facts["name"], facts["cwd"]) == (
        sid,
        "billing-api",
        "/tmp/ledger-svc",
    )
    assert (facts["title"], facts["titleFrom"], facts["place"]) == (
        "tmp/ledger-svc",
        "folder",
        "live",
    )
    assert facts["task"] == made_task["name"]
    labels = {row["label"]: row for row in out["labels"]}
    assert labels["Name"]["highlights"] == [[0, 7]]
    assert labels["Folder"] == {"label": "Folder", "text": "/tmp/ledger-svc", "highlights": []}
    assert "Task" in labels


async def test_an_artifact_hits_context_gives_line_windows_around_each_match(
    paths, adapter, tmp_path
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        note = tmp_path / "plan.md"
        note.write_text("\n".join(f"line {n}" for n in range(1, 31)) + "\nthe retry budget\n")
        _add(daemon, sid, [_file_find(note, mediaType="text/markdown")])
        await daemon.extensions.drain()
        (hit,) = await artifacts(paths, "retry")
        near = await context(paths, hit, "retry", before=2, after=2)
        wide = await context(paths, hit, "retry", before=7, after=7)
    assert [line["n"] for line in near["lines"]] == [29, 30, 31]
    assert near["lines"][2] == {
        "n": 31,
        "text": "the retry budget",
        "hit": True,
        "highlights": [[4, 9]],
    }
    assert (near["total"], near["matched"], near["above"], near["below"]) == (31, 1, 28, 0)
    assert [line["n"] for line in wide["lines"]][0] == 24 and wide["above"] == 23
    assert near["session"]["sessionId"] == sid and near["path"] == str(note)


def test_the_search_extension_loads_on_a_host_at_its_declared_level(tmp_path, monkeypatch):
    declared = json.loads((BUILTINS / ID / "extension.json").read_text())["api"]
    monkeypatch.setattr(extension_host, "API_LEVEL", declared)
    host = ExtensionHost(Paths.resolve(tmp_path / "home", ledger=tmp_path / "ledger"))
    result = host.load(register_off=True)
    assert ID in result["loaded"], result["failed"]


async def test_a_forgotten_session_saved_without_a_first_message_falls_back_to_its_folder(
    paths, adapter
):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        await call(paths, "session.stop", {"sessionId": sid})
        await call(paths, "session.forget", {"sessionId": sid})
        await daemon.extensions.drain()
        out = await search(paths, "billing", kinds=["sessions"], filters={"state": ["forgotten"]})
    (hit,) = out["sessions"]["hits"]
    assert (hit["place"], hit["title"]) == ("forgotten", "tmp/ledger-svc")


PER_RUN_MAKER = """
from pydantic import RootModel

from hage.extension_api import Hage


class Anything(RootModel):
    root: object = None


def register(hage: Hage) -> None:
    def make(p, call):
        return hage.session.create(**p.root)

    def stop(p, call):
        return hage.sessions.stop(p.root["id"])

    def forget(p, call):
        return hage.sessions.forget(p.root["id"])

    for name, fn in (("make", make), ("stop", stop), ("forget", forget)):
        hage.rpc(name, fn, params=Anything, result=Anything)
"""


async def test_a_per_run_session_is_left_out_of_the_index_while_it_lives_and_after_a_forget(
    paths, adapter
):
    write_ext(paths.home / "extensions", "maker", daemon=PER_RUN_MAKER, api=121)
    async with running_daemon(paths, adapter) as daemon:
        plain = await made(paths, name="billing-api")
        run = await call(
            paths,
            "ext.maker.make",
            {"agent": "fake", "cwd": "/tmp/ledger-svc", "name": "billing-run", "indexed": False},
        )
        sid = run["sessionId"]
        await sweep(daemon)
        live = await search(paths, "billing", kinds=["sessions"])
        await call(paths, "ext.maker.stop", {"id": sid})
        await call(paths, "ext.maker.forget", {"id": sid})
        await daemon.extensions.drain()
        await sweep(daemon)
        gone = await search(paths, "billing", kinds=["sessions"], filters={"state": ["forgotten"]})
    assert [h["sessionId"] for h in live["sessions"]["hits"]] == [plain]
    assert gone["sessions"]["hits"] == []


async def test_an_artifact_of_a_per_run_session_is_left_out_of_the_index(paths, adapter, tmp_path):
    write_ext(paths.home / "extensions", "maker", daemon=PER_RUN_MAKER, api=121)
    async with running_daemon(paths, adapter) as daemon:
        plain = await made(paths, name="billing-api")
        run = await call(
            paths,
            "ext.maker.make",
            {"agent": "fake", "cwd": "/tmp/ledger-svc", "name": "billing-run", "indexed": False},
        )
        sid = run["sessionId"]
        plain_note, run_note = tmp_path / "plain.md", tmp_path / "run.md"
        plain_note.write_text("plain-marker body")
        run_note.write_text("per-run-marker body")
        _add(daemon, plain, [_file_find(plain_note)])
        _add(daemon, sid, [_file_find(run_note)])
        await daemon.extensions.drain()
        await sweep(daemon)
        live = await artifacts(paths, "per-run-marker")
        await call(paths, "ext.maker.stop", {"id": sid})
        await call(paths, "ext.maker.forget", {"id": sid})
        await daemon.extensions.drain()
        await sweep(daemon)
        gone = await artifacts(paths, "per-run-marker")
        (kept,) = await artifacts(paths, "plain-marker")
    assert live == [] and gone == []
    assert kept["sessionId"] == plain
