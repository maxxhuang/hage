"""The artifact store: what extractors find, what the human keeps, and what outlives a forget."""

from __future__ import annotations

import pytest
from conftest import call

from hage.cli import RemoteError, _main
from hage.daemon import Daemon
from hage.paths import Paths
from hage.store import Store, UnknownArtifact
from hage.web import PAGE_CORE


def make(store: Store, session_id: str, **kw):
    return store.create_session(
        session_id=session_id,
        agent_type=kw.get("agent_type", "claude"),
        origin="created",
        cwd=kw.get("cwd", "/w/proj"),
        mode=None,
        created_at=1.0,
    )


def found(value: str, **kw):
    return {"value": value, "kind": kw.pop("kind", "file"), "how": kw.pop("how", "written"), **kw}


def test_an_extractors_find_is_a_found_artifact_of_its_session(store: Store):
    make(store, "s_a")
    store.put_artifacts(
        "artifacts.file",
        "s_a",
        [found("/w/proj/out.md", mediaType="text/markdown", title="out.md", ref=[0, 120])],
        at=10.0,
    )
    [a] = store.list_artifacts(session_id="s_a")
    assert (a.session_id, a.extractor, a.value, a.kind, a.media_type, a.how, a.title) == (
        "s_a",
        "artifacts.file",
        "/w/proj/out.md",
        "file",
        "text/markdown",
        "written",
        "out.md",
    )
    assert (a.status, a.first_at, a.last_at, a.count, a.ref, a.body) == (
        "found",
        10.0,
        10.0,
        1,
        [0, 120],
        None,
    )


def test_the_same_value_found_again_counts_and_never_changes_the_status(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.url", "s_a", [found("https://x.io", kind="url")], at=10.0)
    [a] = store.list_artifacts(session_id="s_a")
    store.set_artifact_status(a.id, "dismissed")
    store.put_artifacts(
        "artifacts.url", "s_a", [found("https://x.io", kind="url", ref=[9, 9])], at=20.0
    )
    [again] = store.list_artifacts(session_id="s_a", status=None)
    assert (again.id, again.status, again.first_at, again.last_at, again.count) == (
        a.id,
        "dismissed",
        10.0,
        20.0,
        2,
    )
    assert again.ref is None


def test_a_rows_context_is_set_at_its_first_find_only(store: Store):
    make(store, "s_a")
    store.put_artifacts(
        "artifacts.url",
        "s_a",
        [found("https://e.com/a", kind="url", context="the first word on it")],
        at=1.0,
    )
    store.put_artifacts(
        "artifacts.url",
        "s_a",
        [found("https://e.com/a", kind="url", context="a later word")],
        at=2.0,
    )
    [row] = store.list_artifacts()
    assert (row.context, row.count) == ("the first word on it", 2)
    assert [a.value for a in store.list_artifacts(text="FIRST WORD")] == ["https://e.com/a"]


def test_a_look_back_does_not_count_again_and_a_rows_own_time_wins(store: Store):
    make(store, "s_a")
    store.put_artifacts(
        "artifacts.url", "s_a", [found("https://x.io", kind="url", at=5.0)], at=10.0
    )
    store.put_artifacts(
        "artifacts.url",
        "s_a",
        [found("https://x.io", kind="url", at=3.0), found("https://y.io", kind="url", at=2.0)],
        at=50.0,
        look_back=True,
    )
    x, y = sorted(store.list_artifacts(session_id="s_a"), key=lambda a: a.value)
    assert (x.first_at, x.last_at, x.count) == (3.0, 5.0, 1)
    assert (y.first_at, y.last_at, y.count) == (2.0, 2.0, 1)


def test_two_extractors_may_find_the_same_value(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/a")], at=1.0)
    store.put_artifacts("other.file", "s_a", [found("/w/a")], at=1.0)
    assert len(store.list_artifacts(session_id="s_a")) == 2


def test_a_write_names_its_own_extractor_only(store: Store):
    make(store, "s_a")
    with pytest.raises(ValueError):
        store.put_artifacts(
            "artifacts.file", "s_a", [{**found("/w/a"), "extractor": "x.y"}], at=1.0
        )
    with pytest.raises(ValueError):
        store.put_artifacts("artifacts.file", "s_a", [found("/w/a", kind="blob")], at=1.0)


def _three(store: Store, session_id: str = "s_a") -> dict[str, int]:
    store.put_artifacts(
        "artifacts.file",
        session_id,
        [found("/w/kept"), found("/w/found"), found("/w/dismissed")],
        at=1.0,
    )
    ids = {
        a.value.rsplit("/", 1)[1]: a.id
        for a in store.list_artifacts(session_id=session_id, status=None)
    }
    store.set_artifact_status(ids["kept"], "kept")
    store.set_artifact_status(ids["dismissed"], "dismissed")
    return ids


def test_a_description_is_written_to_its_own_column_and_written_again_on_request(store: Store):
    make(store, "s_a")
    store.put_artifacts(
        "artifacts.file", "s_a", [found("/w/proj/out.md", context="the plan")], at=1.0
    )
    [a] = store.list_artifacts(session_id="s_a")
    assert a.description is None
    assert (
        store.set_artifact_description(a.id, "A plan for the cache.").description
        == "A plan for the cache."
    )
    store.set_artifact_description(a.id, "The cache plan, second draft.")
    [a] = store.list_artifacts(session_id="s_a")
    assert (a.description, a.context, a.status) == (
        "The cache plan, second draft.",
        "the plan",
        "found",
    )
    with pytest.raises(UnknownArtifact):
        store.set_artifact_description(999, "x")


def test_a_find_again_never_changes_a_description(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/proj/out.md")], at=1.0)
    [a] = store.list_artifacts(session_id="s_a")
    store.set_artifact_description(a.id, "A plan.")
    store.put_artifacts(
        "artifacts.file", "s_a", [found("/w/proj/out.md", description="no")], at=2.0
    )
    assert store.get_artifact(a.id).description == "A plan."


def test_the_text_filter_reads_the_description(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/a.md"), found("/w/b.md")], at=1.0)
    a = next(r for r in store.list_artifacts() if r.value == "/w/a.md")
    store.set_artifact_description(a.id, "Notes on the Redis cache.")
    assert [r.value for r in store.list_artifacts(text="redis")] == ["/w/a.md"]


def test_a_view_shows_kept_and_found_unless_asked_for_more(store: Store):
    make(store, "s_a")
    _three(store)
    assert {a.status for a in store.list_artifacts(session_id="s_a")} == {"kept", "found"}
    assert len(store.list_artifacts(session_id="s_a", status=None)) == 3
    assert [a.status for a in store.list_artifacts(session_id="s_a", status="kept")] == ["kept"]


def test_any_status_may_become_any_other(store: Store):
    make(store, "s_a")
    ids = _three(store)
    assert store.set_artifact_status(ids["dismissed"], "kept").status == "kept"
    assert store.set_artifact_status(ids["kept"], "found").status == "found"
    with pytest.raises(ValueError):
        store.set_artifact_status(ids["kept"], "approved")
    with pytest.raises(UnknownArtifact):
        store.set_artifact_status(999, "kept")


def test_a_hidden_find_is_stored_apart_and_counted_as_no_new_row(store: Store):
    make(store, "s_a")
    new = store.put_artifacts(
        "artifacts.file",
        "s_a",
        [found("/w/a.md"), found("/w/b.md", status="hidden", how="like dismissed /w/c.md")],
        at=1.0,
    )
    assert new == 1
    assert [a.value for a in store.list_artifacts(session_id="s_a")] == ["/w/a.md"]
    [b] = store.list_artifacts(session_id="s_a", status="hidden")
    assert (b.value, b.status, b.how) == ("/w/b.md", "hidden", "like dismissed /w/c.md")
    with pytest.raises(ValueError):
        store.put_artifacts("artifacts.file", "s_a", [found("/w/d.md", status="kept")], at=1.0)


def test_a_value_found_again_never_changes_a_hidden_or_a_kept_status(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/b.md", status="hidden")], at=1.0)
    [b] = store.list_artifacts(session_id="s_a", status="hidden")
    store.set_artifact_status(b.id, "kept")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/b.md", status="hidden")], at=2.0)
    assert [a.status for a in store.list_artifacts(session_id="s_a", status=None)] == ["kept"]
    assert store.set_artifact_status(b.id, "hidden").status == "hidden"


def test_a_found_value_replaces_a_hidden_one_and_counts_as_new_but_never_a_kept_or_dismissed_one(
    store: Store,
):
    make(store, "s_a")

    def put(*rows, **kw):
        return store.put_artifacts("artifacts.file", "s_a", list(rows), at=1.0, **kw)

    put(
        found("/w/h.md", status="hidden", how="Jev: 12%, below 50%"),
        found("/w/k.md", status="hidden"),
        found("/w/d.md", status="hidden"),
        found("/w/l.md", status="hidden"),
    )
    by = {a.value: a for a in store.list_artifacts(session_id="s_a", status=None)}
    store.set_artifact_status(by["/w/k.md"].id, "kept")
    store.set_artifact_status(by["/w/d.md"].id, "dismissed")
    assert put(found("/w/h.md", how="mentioned"), found("/w/k.md"), found("/w/d.md")) == 1
    assert put(found("/w/l.md", how="mentioned"), look_back=True) == 0
    now = {
        a.value: (a.status, a.how, a.count)
        for a in store.list_artifacts(session_id="s_a", status=None)
    }
    assert now["/w/h.md"] == ("found", "mentioned", 2)
    assert now["/w/l.md"][:2] == ("found", "mentioned")
    assert now["/w/k.md"][0] == "kept" and now["/w/d.md"][0] == "dismissed"


def test_keep_all_keeps_only_the_found_of_one_session(store: Store):
    make(store, "s_a")
    make(store, "s_b")
    ids = _three(store)
    store.put_artifacts("artifacts.file", "s_b", [found("/w/other")], at=1.0)
    assert store.keep_found("s_a") == [ids["found"]]
    assert {a.value: a.status for a in store.list_artifacts(status=None)} == {
        "/w/kept": "kept",
        "/w/found": "kept",
        "/w/dismissed": "dismissed",
        "/w/other": "found",
    }


def test_filters_by_kind_media_type_and_text(store: Store):
    make(store, "s_a")
    store.put_artifacts(
        "artifacts.file",
        "s_a",
        [
            found("/w/Report.md", mediaType="text/markdown"),
            found("https://example.com/a", kind="url", title="The Report"),
            found("/w/pic.png", mediaType="image/png"),
        ],
        at=1.0,
    )
    assert [a.value for a in store.list_artifacts(kind="url")] == ["https://example.com/a"]
    assert [a.value for a in store.list_artifacts(media_type="image/png")] == ["/w/pic.png"]
    assert {a.value for a in store.list_artifacts(text="report")} == {
        "/w/Report.md",
        "https://example.com/a",
    }


def test_forget_keeps_the_kept_with_a_copy_of_the_label_and_drops_the_rest(store: Store):
    task = store.create_task(
        task_id="t_1", name="ship", description="ship it", roots=[], launch_cwd=None, created_at=1.0
    )
    make(store, "s_a", agent_type="omp", cwd="/w/proj")
    store.describe_session("s_a", "the release notes")
    store.assign_session("s_a", task.task_id, by="human", at=1.0)
    ids = _three(store)
    store.add_gap("artifacts.file", "s_a", turn_from=0, turn_to=10, error="boom", at=2.0)
    store.forget("s_a", at=5.0)
    assert [a.id for a in store.list_artifacts(status=None)] == [ids["kept"]]
    assert store.artifact_label("s_a") == {
        "name": "the release notes",
        "agent": "omp",
        "cwd": "/w/proj",
        "taskId": "t_1",
        "task": "ship",
        "forgottenAt": 5.0,
    }
    assert store.gaps(session_id="s_a") == []


def test_a_live_sessions_label_is_its_own(store: Store):
    make(store, "s_a", agent_type="pi", cwd="/w/x")
    assert store.artifact_label("s_a") == {
        "name": None,
        "agent": "pi",
        "cwd": "/w/x",
        "taskId": None,
        "task": None,
        "forgottenAt": None,
    }
    assert store.artifact_label("s_gone") is None


def test_a_forgotten_session_with_nothing_kept_leaves_no_label(store: Store):
    make(store, "s_a")
    store.put_artifacts("artifacts.file", "s_a", [found("/w/a")], at=1.0)
    store.forget("s_a", at=5.0)
    assert store.list_artifacts(status=None) == []
    assert store.artifact_label("s_a") is None


def test_archive_changes_no_artifact(store: Store):
    make(store, "s_a")
    _three(store)
    store.set_session_archived("s_a", 3.0)
    assert len(store.list_artifacts(status=None)) == 3


def test_a_row_removed_without_a_forget_keeps_only_the_kept_with_a_label(store: Store):
    make(store, "s_a")
    _three(store)
    store.remove("s_a")
    assert [a.value for a in store.list_artifacts(status=None)] == ["/w/kept"]
    assert store.artifact_label("s_a")["forgottenAt"] is not None


def test_a_row_removed_into_the_session_it_is_moves_its_artifacts_there(store: Store):
    make(store, "s_dup")
    make(store, "s_real")
    _three(store, "s_dup")
    store.put_artifacts(
        "artifacts.file", "s_real", [found("/w/kept", at=0.5), found("/w/own")], at=2.0
    )
    store.add_gap("artifacts.url", "s_dup", turn_from=0, turn_to=0, error="boom", at=1.0)
    store.remove("s_dup", into="s_real")
    moved = {a.value: a for a in store.list_artifacts(session_id="s_real", status=None)}
    assert {v: a.status for v, a in moved.items()} == {
        "/w/kept": "kept",
        "/w/found": "found",
        "/w/dismissed": "dismissed",
        "/w/own": "found",
    }
    assert (moved["/w/kept"].first_at, moved["/w/kept"].last_at, moved["/w/kept"].count) == (
        0.5,
        1.0,
        2,
    )
    assert store.list_artifacts(session_id="s_dup", status=None) == []
    assert store.artifact_label("s_dup") is None
    assert [g.session_id for g in store.gaps()] == ["s_real"]


def test_forgotten_sessions_can_be_left_out_of_a_list(store: Store):
    make(store, "s_a")
    make(store, "s_b")
    _three(store, "s_a")
    store.put_artifacts("artifacts.file", "s_b", [found("/w/b")], at=1.0)
    store.forget("s_a", at=5.0)
    assert [a.value for a in store.list_artifacts(forgotten=False)] == ["/w/b"]
    assert {a.value for a in store.list_artifacts()} == {"/w/b", "/w/kept"}


def test_a_task_lists_its_sessions_and_its_forgotten_ones(store: Store):
    store.create_task(
        task_id="t_1", name="ship", description="d", roots=[], launch_cwd=None, created_at=1.0
    )
    for sid in ("s_a", "s_b", "s_c"):
        make(store, sid)
    store.assign_session("s_a", "t_1", by="human", at=1.0)
    store.assign_session("s_b", "t_1", by="human", at=1.0)
    for sid in ("s_a", "s_b", "s_c"):
        store.put_artifacts("artifacts.file", sid, [found(f"/w/{sid}")], at=1.0)
    store.set_artifact_status(store.list_artifacts(session_id="s_b")[0].id, "kept")
    store.forget("s_b", at=2.0)
    assert {a.value for a in store.list_artifacts(task_id="t_1")} == {"/w/s_a", "/w/s_b"}
    assert {a.value for a in store.list_artifacts(task_id="t_1", forgotten=False)} == {"/w/s_a"}


def test_delete_removes_one_artifact_or_all_of_a_forgotten_session(store: Store):
    make(store, "s_a")
    ids = _three(store)
    assert store.delete_artifact(ids["found"]) == 1
    with pytest.raises(UnknownArtifact):
        store.delete_artifact(ids["found"])
    with pytest.raises(ValueError):
        store.delete_session_artifacts("s_a")
    store.forget("s_a", at=2.0)
    assert store.delete_session_artifacts("s_a") == 1
    assert store.list_artifacts(status=None) == []
    assert store.artifact_label("s_a") is None


def test_gaps_are_kept_per_extractor_and_session(store: Store):
    make(store, "s_a")
    store.add_gap("artifacts.file", "s_a", turn_from=0, turn_to=500, error="timeout", at=1.0)
    store.add_gap("artifacts.url", "s_a", turn_from=500, turn_to=None, error="boom", at=2.0)
    assert [
        (g.extractor, g.turn_from, g.turn_to, g.error) for g in store.gaps(session_id="s_a")
    ] == [("artifacts.file", 0, 500, "timeout"), ("artifacts.url", 500, None, "boom")]
    store.clear_gaps("artifacts.file", "s_a")
    assert [g.extractor for g in store.gaps()] == ["artifacts.url"]


# -- the daemon's methods ------------------------------------------------------


async def _session_with_finds(daemon: Daemon, paths: Paths) -> str:
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [found("/tmp/out.md", mediaType="text/markdown", ref=[0, 40])],
        at=10.0,
    )
    daemon.store.put_artifacts(
        "artifacts.url",
        sid,
        [
            found(
                "https://example.com/pr/1",
                kind="url",
                how="mentioned",
                context="the fix is in this PR",
            )
        ],
        at=11.0,
    )
    return sid


async def test_list_gives_each_artifact_with_its_sessions_label(daemon: Daemon, paths: Paths):
    sid = await _session_with_finds(daemon, paths)
    daemon.store.add_gap("artifacts.url", sid, turn_from=0, turn_to=None, error="boom", at=12.0)
    listed = await call(paths, "artifacts.list", {"sessionId": sid[:6]})
    assert [a["value"] for a in listed["artifacts"]] == ["https://example.com/pr/1", "/tmp/out.md"]
    md = listed["artifacts"][1]
    assert {
        k: md[k]
        for k in (
            "sessionId",
            "extractor",
            "kind",
            "mediaType",
            "how",
            "status",
            "firstAt",
            "lastAt",
            "count",
            "ref",
            "body",
            "title",
            "context",
            "description",
        )
    } == {
        "sessionId": sid,
        "extractor": "artifacts.file",
        "kind": "file",
        "mediaType": "text/markdown",
        "how": "written",
        "status": "found",
        "firstAt": 10.0,
        "lastAt": 10.0,
        "count": 1,
        "ref": [0, 40],
        "body": None,
        "title": None,
        "context": None,
        "description": None,
    }
    assert listed["sessions"][sid] == {
        "name": None,
        "agent": "fake",
        "cwd": "/tmp",
        "taskId": None,
        "task": None,
        "forgottenAt": None,
    }
    assert [(g["extractor"], g["sessionId"], g["error"]) for g in listed["gaps"]] == [
        ("artifacts.url", sid, "boom")
    ]


async def test_list_says_a_file_that_is_not_there_now_is_gone(
    daemon: Daemon, paths: Paths, tmp_path
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    here = tmp_path / "here.md"
    here.write_text("x")
    daemon.store.put_artifacts(
        "artifacts.file", sid, [found(str(here)), found(str(tmp_path / "away.md"))], at=1.0
    )
    daemon.store.put_artifacts(
        "artifacts.url", sid, [found("https://example.com", kind="url", how="mentioned")], at=1.0
    )
    listed = await call(paths, "artifacts.list", {"sessionId": sid})
    assert {a["value"]: a["gone"] for a in listed["artifacts"]} == {
        str(here): False,
        str(tmp_path / "away.md"): True,
        "https://example.com": False,
    }


async def test_list_filters_by_kind_and_status(daemon: Daemon, paths: Paths):
    sid = await _session_with_finds(daemon, paths)
    [url] = (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"]
    await call(paths, "artifacts.status", {"id": url["id"], "status": "dismissed"})
    assert [a["kind"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]] == ["file"]
    every = await call(paths, "artifacts.list", {"status": "all", "sessionId": sid})
    assert len(every["artifacts"]) == 2


async def test_list_gives_hidden_artifacts_only_when_asked_and_keep_undoes_them(
    daemon: Daemon, paths: Paths
):
    sid = await _session_with_finds(daemon, paths)
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [found("/tmp/h.md", status="hidden", how="like dismissed /tmp/x.md")],
        at=12.0,
    )
    assert [a["value"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]] == [
        "https://example.com/pr/1",
        "/tmp/out.md",
    ]
    [hidden] = (await call(paths, "artifacts.list", {"status": "hidden"}))["artifacts"]
    assert (hidden["status"], hidden["how"]) == ("hidden", "like dismissed /tmp/x.md")
    assert len((await call(paths, "artifacts.list", {"status": "all"}))["artifacts"]) == 3
    for params in ({}, {"status": "hidden"}, {"status": "all"}, {"kind": "file"}):
        assert (await call(paths, "artifacts.list", params))["hidden"] == 1
    assert (await call(paths, "artifacts.list", {"kind": "url"}))["hidden"] == 0
    await call(paths, "artifacts.status", {"ids": [hidden["id"]], "status": "kept"})
    assert "/tmp/h.md" in [
        a["value"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]
    ]


async def test_status_keeps_all_found_of_a_session(daemon: Daemon, paths: Paths):
    sid = await _session_with_finds(daemon, paths)
    kept = await call(paths, "artifacts.status", {"sessionId": sid, "status": "kept"})
    assert len(kept["changed"]) == 2
    listed = await call(paths, "artifacts.list", {"status": "found"})
    assert listed["artifacts"] == []


async def test_status_refuses_a_word_it_does_not_know(daemon: Daemon, paths: Paths):
    await _session_with_finds(daemon, paths)
    with pytest.raises(RemoteError):
        await call(paths, "artifacts.status", {"id": 1, "status": "approved"})
    with pytest.raises(RemoteError):
        await call(paths, "artifacts.status", {"id": 999, "status": "kept"})


async def test_kept_artifacts_of_a_forgotten_session_stay_listed_and_deletable(
    daemon: Daemon, paths: Paths
):
    sid = await _session_with_finds(daemon, paths)
    [md] = (await call(paths, "artifacts.list", {"kind": "file"}))["artifacts"]
    await call(paths, "artifacts.status", {"id": md["id"], "status": "kept"})
    await call(paths, "session.stop", {"sessionId": sid})
    await call(paths, "session.forget", {"sessionId": sid})
    assert (await call(paths, "artifacts.list", {}))["artifacts"] == []
    listed = await call(paths, "artifacts.list", {"forgotten": True})
    assert [a["value"] for a in listed["artifacts"]] == ["/tmp/out.md"]
    assert listed["sessions"][sid]["forgottenAt"] is not None
    by_id = await call(paths, "artifacts.list", {"sessionId": sid})
    assert [a["value"] for a in by_id["artifacts"]] == ["/tmp/out.md"]
    assert (await call(paths, "artifacts.delete", {"sessionId": sid})) == {"deleted": 1}
    assert (await call(paths, "artifacts.list", {"forgotten": True}))["artifacts"] == []


async def test_delete_removes_one_artifact(daemon: Daemon, paths: Paths):
    await _session_with_finds(daemon, paths)
    [url] = (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"]
    assert await call(paths, "artifacts.delete", {"id": url["id"]}) == {"deleted": 1}
    assert (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"] == []


async def test_status_and_delete_take_many_ids_with_one_hint_per_session(
    daemon: Daemon, paths: Paths, monkeypatch
):
    one = await _session_with_finds(daemon, paths)
    two = await _session_with_finds(daemon, paths)
    hints = []
    monkeypatch.setattr(
        daemon.extensions, "notify", lambda event, data: hints.append((event, data))
    )
    every = (await call(paths, "artifacts.list", {}))["artifacts"]
    ids = sorted(a["id"] for a in every)
    kept = await call(paths, "artifacts.status", {"ids": ids, "status": "kept"})
    assert sorted(kept["changed"]) == ids
    assert {a["status"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]} == {"kept"}
    assert sorted(d["sessionId"] for _, d in hints) == sorted([one, two])
    hints.clear()
    assert await call(paths, "artifacts.delete", {"ids": ids[:3]}) == {"deleted": 3}
    assert [a["id"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]] == ids[3:]
    assert sorted(d["sessionId"] for _, d in hints) == sorted([one, two])


async def test_many_ids_change_nothing_when_one_is_unknown(daemon: Daemon, paths: Paths):
    await _session_with_finds(daemon, paths)
    ids = [a["id"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]]
    with pytest.raises(RemoteError):
        await call(paths, "artifacts.status", {"ids": [*ids, 999], "status": "dismissed"})
    with pytest.raises(RemoteError):
        await call(paths, "artifacts.delete", {"ids": [*ids, 999]})
    listed = (await call(paths, "artifacts.list", {}))["artifacts"]
    assert {a["status"] for a in listed} == {"found"}


async def test_list_by_task(daemon: Daemon, paths: Paths):
    sid = await _session_with_finds(daemon, paths)
    await call(paths, "task.new", {"description": "ship the thing", "name": "ship"})
    await call(paths, "session.assign", {"sessionId": sid, "task": "ship"})
    listed = await call(paths, "artifacts.list", {"task": "ship"})
    assert len(listed["artifacts"]) == 2
    assert listed["sessions"][sid]["task"] == "ship"


async def test_list_gives_the_gaps_of_sessions_in_scope_with_no_artifacts(
    daemon: Daemon, paths: Paths
):
    await _session_with_finds(daemon, paths)
    bare = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    other = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    daemon.store.add_gap("artifacts.url", bare, turn_from=0, turn_to=0, error="boom", at=1.0)
    daemon.store.add_gap("artifacts.url", other, turn_from=0, turn_to=0, error="boom", at=1.0)
    await call(paths, "task.new", {"description": "ship the thing", "name": "ship"})
    await call(paths, "session.assign", {"sessionId": bare, "task": "ship"})
    every = await call(paths, "artifacts.list", {})
    assert {g["sessionId"] for g in every["gaps"]} == {bare, other}
    assert bare in every["sessions"] and other in every["sessions"]
    by_task = await call(paths, "artifacts.list", {"task": "ship"})
    assert [g["sessionId"] for g in by_task["gaps"]] == [bare]


async def test_a_foreign_copy_removed_in_the_adoption_race_gives_its_kept_artifacts_over(
    daemon: Daemon, paths: Paths
):
    copy = daemon.store.create_session(
        session_id="s_copy",
        agent_type="fake",
        origin="foreign",
        cwd="/tmp",
        mode=None,
        created_at=1.0,
    )
    daemon.store.bind_agent_session(copy.session_id, "a-1")
    _three(daemon.store, "s_copy")
    mine = daemon.store.create_session(
        session_id="s_mine",
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
    )
    daemon._bind(mine, "a-1")
    assert {a.value for a in daemon.store.list_artifacts(session_id="s_mine")} == {
        "/w/kept",
        "/w/found",
    }


def test_page_halves_may_read_and_decide_artifacts():
    assert {"artifacts.list", "artifacts.status", "artifacts.delete"} <= PAGE_CORE


# -- hage artifacts --------------------------------------------------------------


def _hage(paths: Paths, *argv: str):
    return _main(["--home", str(paths.home), "artifacts", *argv])


async def test_cli_lists_one_line_per_artifact_with_its_id_and_status(
    daemon: Daemon, paths: Paths, capsys
):
    sid = await _session_with_finds(daemon, paths)
    [url] = (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"]
    assert await _hage(paths, sid) == 0
    lines = capsys.readouterr().out.splitlines()
    line = next(line for line in lines if "https://example.com/pr/1" in line)
    assert line.split()[:3] == [str(url["id"]), "found", "url"]
    assert "https://example.com/pr/1  · the fix is in this PR  [" in line
    assert any("/tmp/out.md" in line for line in lines)


async def test_cli_says_how_many_are_hidden_lists_them_with_the_reason_and_keeps_one(
    daemon: Daemon, paths: Paths, capsys
):
    sid = await _session_with_finds(daemon, paths)
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [found("/tmp/h.md", status="hidden", how="like dismissed /tmp/x.md")],
        at=12.0,
    )
    assert await _hage(paths, sid) == 0
    out, err = capsys.readouterr()
    assert "/tmp/h.md" not in out
    assert "1 hidden by earlier marks or Jev" in err
    assert await _hage(paths, sid, "--status", "hidden") == 0
    out, err = capsys.readouterr()
    assert "/tmp/h.md" in out and "like dismissed /tmp/x.md" in out
    assert "hidden because" not in err
    [h] = (await call(paths, "artifacts.list", {"status": "hidden"}))["artifacts"]
    assert await _hage(paths, "keep", str(h["id"])) == 0
    assert (await call(paths, "artifacts.list", {"status": "hidden"}))["artifacts"] == []


async def test_cli_keep_and_dismiss_change_the_status(daemon: Daemon, paths: Paths, capsys):
    await _session_with_finds(daemon, paths)
    [url] = (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"]
    assert await _hage(paths, "dismiss", str(url["id"])) == 0
    assert f"{url['id']} dismissed" in capsys.readouterr().out
    assert await _hage(paths, "--all") == 0
    assert "https://example.com/pr/1" not in capsys.readouterr().out
    assert await _hage(paths, "--status", "dismissed", "--kind", "url") == 0
    assert "https://example.com/pr/1" in capsys.readouterr().out
    assert await _hage(paths, "keep", str(url["id"])) == 0
    assert (await call(paths, "artifacts.list", {"kind": "url"}))["artifacts"][0][
        "status"
    ] == "kept"


async def test_cli_says_an_id_that_is_not_a_number_is_wrong(daemon: Daemon, paths: Paths):
    with pytest.raises(SystemExit, match="abc.*not an artifact id"):
        await _hage(paths, "keep", "abc")


async def test_cli_by_task_says_when_there_is_nothing(daemon: Daemon, paths: Paths, capsys):
    await call(paths, "task.new", {"description": "empty", "name": "empty"})
    assert await _hage(paths, "--task", "empty") == 0
    assert "no artifacts" in capsys.readouterr().out
