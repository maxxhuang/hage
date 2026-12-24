"""The store's interface: identity, binding, and lookup."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

from hage.ids import new_session_id
from hage.store import (
    _MIGRATIONS,
    AmbiguousAskPrefix,
    AmbiguousSessionPrefix,
    AmbiguousTaskPrefix,
    AskAlreadyResolved,
    ForgottenSession,
    SessionNameRefused,
    SessionNameTaken,
    Store,
    UnknownAsk,
    UnknownSession,
    UnknownTask,
)


def make(store: Store, session_id: str, **kw):
    return store.create_session(
        session_id=session_id,
        agent_type=kw.get("agent_type", "claude"),
        origin=kw.get("origin", "created"),
        cwd=kw.get("cwd", "/tmp"),
        mode=kw.get("mode"),
        created_at=kw.get("created_at", 1.0),
    )


def test_a_new_session_has_no_agent_id_until_one_is_bound(store: Store):
    row = make(store, "s_aaa")
    assert row.agent_session_id is None
    assert row.liveness == "alive"


def test_binding_records_the_agents_id_without_changing_the_apps(store: Store):
    make(store, "s_aaa")
    bound = store.bind_agent_session("s_aaa", "acp-123")
    assert bound.session_id == "s_aaa"
    assert bound.agent_session_id == "acp-123"


def test_binding_an_unknown_session_is_an_error(store: Store):
    with pytest.raises(UnknownSession):
        store.bind_agent_session("s_nope", "acp-123")


def test_a_session_resolves_by_unambiguous_prefix(store: Store):
    make(store, "s_abc123")
    assert store.resolve("s_abc").session_id == "s_abc123"


def test_an_ambiguous_prefix_is_refused_rather_than_guessed(store: Store):
    make(store, "s_abc111")
    make(store, "s_abc222")
    with pytest.raises(AmbiguousSessionPrefix):
        store.resolve("s_abc")


def test_an_exact_id_wins_over_a_prefix_match(store: Store):
    make(store, "s_abc")
    make(store, "s_abcdef")
    assert store.resolve("s_abc").session_id == "s_abc"


def test_a_session_resolves_by_its_native_id(store: Store):
    make(store, "s_abc123")
    store.bind_agent_session("s_abc123", "0e9c2b1a-7d4f-4c1e-9a8b-3f2d1c0b9a87")
    assert store.resolve("0e9c2b1a-7d4f-4c1e-9a8b-3f2d1c0b9a87").session_id == "s_abc123"


def test_a_native_id_held_by_two_agent_types_is_refused_rather_than_guessed(store: Store):
    make(store, "s_aaa", agent_type="omp")
    make(store, "s_bbb", agent_type="pi")
    store.bind_agent_session("s_aaa", "01a0c3d4-0000-7000-8000-000000000001")
    store.bind_agent_session("s_bbb", "01a0c3d4-0000-7000-8000-000000000001")
    with pytest.raises(AmbiguousSessionPrefix):
        store.resolve("01a0c3d4-0000-7000-8000-000000000001")


def test_a_session_resolves_by_an_unambiguous_prefix_of_its_native_id(store: Store):
    make(store, "s_abc123")
    store.bind_agent_session("s_abc123", "0e9c2b1a-7d4f-4c1e-9a8b-3f2d1c0b9a87")
    assert store.resolve("0e9c2b1a").session_id == "s_abc123"


def test_a_short_prefix_shared_by_time_ordered_native_ids_is_refused(store: Store):
    make(store, "s_old", agent_type="omp", created_at=1.0)
    make(store, "s_new", agent_type="omp", created_at=2.0)
    store.bind_agent_session("s_old", "01a0c3d4-5e6f-7000-8000-00000000000a")
    store.bind_agent_session("s_new", "01a0c3d4-5e70-7000-8000-00000000000b")
    with pytest.raises(AmbiguousSessionPrefix):
        store.resolve("01a0c3d4")
    assert store.resolve("01a0c3d4-5e70").session_id == "s_new"


def test_an_exact_native_id_wins_over_a_longer_one_it_prefixes(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.bind_agent_session("s_aaa", "abc")
    store.bind_agent_session("s_bbb", "abcdef")
    assert store.resolve("abc").session_id == "s_aaa"


def test_a_minted_app_id_can_never_equal_a_uuid_native_id():
    """Every agent's own id is a UUID (v4 or v7). Characters outside the UUID alphabet
    keep the two id spaces disjoint on an exact match."""
    uuid_alphabet = set("0123456789abcdefABCDEF-")
    for _ in range(100):
        assert set(new_session_id()) - uuid_alphabet


def test_an_app_id_wins_over_a_native_id_spelled_the_same(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.bind_agent_session("s_bbb", "s_aaa")
    assert store.resolve("s_aaa").session_id == "s_aaa"


def test_restore_by_native_id_reuses_the_original_identity_without_rediscovery(store: Store):
    make(store, "s_abc123")
    store.bind_agent_session("s_abc123", "native-123")
    store.forget("s_abc123", at=5.0)
    assert store.forgotten("native-123").session_id == "s_abc123"
    assert store.is_entombed("claude", "native-123")
    restored = store.restore("native-123")
    assert restored.session_id == "s_abc123"
    assert not store.is_entombed("claude", "native-123")
    assert store.restore("native-123") == restored


def test_only_a_forget_tells_that_the_session_is_restorable(store: Store):
    told = []
    store.observe = lambda event, payload: told.append((event, payload))
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.remove("s_aaa")
    store.forget("s_bbb", at=5.0)
    gone = [p for e, p in told if e == "session.forgotten"]
    assert gone == [{"sessionId": "s_aaa"}, {"sessionId": "s_bbb", "restorable": True}]


def test_restore_brings_back_a_session_whose_agent_reported_its_model(store: Store):
    make(store, "s_aaa")
    store.set_reported("s_aaa", "gpt-x", "high", 4.0)
    store.forget("s_aaa", at=5.0)
    assert store.restore("s_aaa").reported == {"model": "gpt-x", "effort": "high", "at": 4.0}


def test_an_ambiguous_forgotten_native_id_does_not_restore_either_session(store: Store):
    for sid, agent in (("s_aaa", "omp"), ("s_bbb", "pi")):
        make(store, sid, agent_type=agent)
        store.bind_agent_session(sid, "native-shared")
        store.forget(sid, at=5.0)
    with pytest.raises(AmbiguousSessionPrefix):
        store.restore("native-shared")
    assert store.is_entombed("omp", "native-shared")
    assert store.is_entombed("pi", "native-shared")


def test_an_unknown_handle_says_that_nothing_matched(store: Store):
    with pytest.raises(UnknownSession) as exc:
        store.resolve("nosuchid")
    assert str(exc.value) == "no session matches 'nosuchid'"


def test_an_ambiguous_handle_names_what_it_matched(store: Store):
    make(store, "s_old", agent_type="omp", created_at=1.0)
    make(store, "s_new", agent_type="omp", created_at=2.0)
    store.bind_agent_session("s_old", "01a0c3d4-5e6f-7000-8000-00000000000a")
    store.bind_agent_session("s_new", "01a0c3d4-5e70-7000-8000-00000000000b")
    with pytest.raises(AmbiguousSessionPrefix) as exc:
        store.resolve("01a0")
    assert str(exc.value) == (
        "'01a0' matches 2 sessions; type more of it:"
        " s_old (01a0c3d4-5e6f-7000-8000-00000000000a),"
        " s_new (01a0c3d4-5e70-7000-8000-00000000000b)"
    )


def test_an_ambiguous_handle_lists_a_bounded_number_of_candidates(store: Store):
    for i in range(7):
        make(store, f"s_abc{i}", created_at=float(i))
    with pytest.raises(AmbiguousSessionPrefix) as exc:
        store.resolve("s_abc")
    message = str(exc.value)
    assert message.startswith("'s_abc' matches 7 sessions; type more of it: s_abc0 (-),")
    assert "s_abc4 (-)" in message and "s_abc5" not in message
    assert message.endswith("and 2 more")


def test_liveness_and_mode_are_updatable(store: Store):
    make(store, "s_aaa")
    assert store.set_liveness("s_aaa", "exited-clean").liveness == "exited-clean"
    assert store.set_mode("s_aaa", "bypassPermissions").mode == "bypassPermissions"


def test_sessions_list_in_creation_order(store: Store):
    make(store, "s_b", created_at=2.0)
    make(store, "s_a", created_at=1.0)
    assert [r.session_id for r in store.list()] == ["s_a", "s_b"]


def test_reopening_a_store_keeps_its_sessions(tmp_path):
    path = tmp_path / "hage.db"
    first = Store.open(path)
    make(first, "s_aaa")
    first.bind_agent_session("s_aaa", "acp-1")
    first.close()

    second = Store.open(path)
    assert second.get("s_aaa").agent_session_id == "acp-1"
    second.close()


def test_a_session_outlives_the_store_that_created_it(tmp_path):
    """History is durable, the process is not."""
    db = tmp_path / "hage.db"
    first = Store.open(db)
    first.create_session(
        session_id="s_keep",
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode="default",
        created_at=1.0,
    )
    first.bind_agent_session("s_keep", "agent-1")
    first.close()

    second = Store.open(db)
    row = second.get("s_keep")
    assert row.agent_session_id == "agent-1"
    assert row.mode == "default"
    second.close()


def test_a_session_left_alive_by_a_dead_daemon_becomes_unknown_not_crashed(store: Store):
    """Never infer a crash from silence: the daemon was not there to observe the exit."""
    store.create_session(
        session_id="s_orphan",
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode="default",
        created_at=1.0,
    )
    reconciled = store.reconcile_orphans(crashed_by=1.0)

    assert [r.session_id for r in reconciled] == ["s_orphan"]
    row = store.get("s_orphan")
    assert row.liveness == "unknown"
    assert "daemon" in row.liveness_reason


def test_reconciling_leaves_an_observed_exit_alone(store: Store):
    """An exit the daemon watched is a fact, and a restart does not blur it."""
    store.create_session(
        session_id="s_done",
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode="default",
        created_at=1.0,
    )
    store.mark_exited("s_done", liveness="exited-clean", reason="stopped by the app", exited_at=9.0)
    store.reconcile_orphans(crashed_by=1.0)

    row = store.get("s_done")
    assert row.liveness == "exited-clean"
    assert row.exited_at == 9.0


def _ask(store: Store, ask_id="a_1", session_id="s_1", tool_call_id="toolu_1"):
    store.create_session(
        session_id=session_id,
        agent_type="fake",
        origin="created",
        cwd="/tmp",
        mode="default",
        created_at=1.0,
    )
    return store.create_ask(
        ask_id=ask_id,
        session_id=session_id,
        tool_call_id=tool_call_id,
        tool_call={
            "toolCallId": tool_call_id,
            "kind": "execute",
            "rawInput": {"command": "rm -rf /tmp/x"},
        },
        options=[
            {"optionId": "allow-once", "kind": "allow_once", "name": "Yes"},
            {"optionId": "reject", "kind": "reject_once", "name": "No"},
        ],
        created_at=2.0,
    )


def test_an_ask_starts_pending_and_keeps_its_payload_byte_for_byte(store: Store):
    ask = _ask(store)
    assert ask.state == "pending"
    assert ask.tool_call["rawInput"]["command"] == "rm -rf /tmp/x"
    assert [o["kind"] for o in ask.options] == ["allow_once", "reject_once"]


def test_answering_records_both_the_option_id_and_its_kind(store: Store):
    _ask(store)
    answered = store.answer_ask(
        "a_1", option_id="allow-once", kind="allow_once", answered_by="cli", answered_at=3.0
    )
    assert answered.state == "answered"
    assert answered.chosen_option_id == "allow-once"
    assert answered.chosen_kind == "allow_once"
    assert answered.answered_by == "cli"


def test_answering_an_already_resolved_ask_fails_loudly(store: Store):
    """Never answer whatever is there now: a resolved ask is not a target."""
    _ask(store)
    store.answer_ask(
        "a_1", option_id="reject", kind="reject_once", answered_by="cli", answered_at=3.0
    )
    with pytest.raises(AskAlreadyResolved):
        store.answer_ask(
            "a_1", option_id="allow-once", kind="allow_once", answered_by="cli", answered_at=4.0
        )


def test_the_decision_record_is_not_rewritten_by_a_second_answer(store: Store):
    _ask(store)
    store.answer_ask(
        "a_1", option_id="reject", kind="reject_once", answered_by="cli", answered_at=3.0
    )
    with pytest.raises(AskAlreadyResolved):
        store.answer_ask(
            "a_1", option_id="allow-once", kind="allow_once", answered_by="other", answered_at=4.0
        )
    assert store.get_ask("a_1").chosen_kind == "reject_once"
    assert store.get_ask("a_1").answered_by == "cli"


def test_an_ask_outstanding_when_the_daemon_died_is_unreachable_not_answered(store: Store):
    """A timeout is itself an answer, and so is a default. Unreachable is neither."""
    _ask(store)
    store.reconcile_orphans(crashed_by=1.0)
    ended = store.get_ask("a_1")
    assert ended.state == "unreachable"
    assert ended.chosen_option_id is None
    assert (ended.ended_by, ended.result) == ("nobody", "unknown")
    assert ended.answered_at is not None
    assert "found at the next start" in (ended.note or "")


def test_a_cancelled_ask_is_distinct_from_a_rejected_one(store: Store):
    """Rejection decides about the tool; cancellation says 'I am not answering this'."""
    _ask(store)
    cancelled = store.cancel_ask("a_1", answered_at=3.0, reason="session interrupted")
    assert cancelled.state == "cancelled"
    assert cancelled.chosen_kind is None


def test_the_outcome_of_an_answered_ask_is_recorded_beside_it(store: Store):
    _ask(store)
    store.answer_ask(
        "a_1", option_id="allow-once", kind="allow_once", answered_by="cli", answered_at=3.0
    )
    store.record_ask_outcome("a_1", {"status": "completed", "toolCallId": "toolu_1"})
    assert store.get_ask("a_1").outcome["status"] == "completed"


def test_pending_asks_are_listed_oldest_first(store: Store):
    _ask(store, ask_id="a_1", tool_call_id="t1")
    store.create_ask(
        ask_id="a_2",
        session_id="s_1",
        tool_call_id="t2",
        tool_call={"toolCallId": "t2"},
        options=[],
        created_at=5.0,
    )
    store.answer_ask(
        "a_1", option_id="reject", kind="reject_once", answered_by="cli", answered_at=6.0
    )
    assert [a.ask_id for a in store.pending_asks()] == ["a_2"]


def test_an_unknown_ask_handle_says_that_nothing_matched(store: Store):
    with pytest.raises(UnknownAsk) as exc:
        store.resolve_ask("a_nope")
    assert str(exc.value) == "no ask matches 'a_nope'"


def test_an_ambiguous_ask_handle_names_what_it_matched(store: Store):
    _ask(store, ask_id="a_abc1", session_id="s_1")
    _ask(store, ask_id="a_abc2", session_id="s_2")
    with pytest.raises(AmbiguousAskPrefix) as exc:
        store.resolve_ask("a_abc")
    assert str(exc.value) == "'a_abc' matches 2 asks; type more of it: a_abc1, a_abc2"


def _task(store: Store, task_id: str, name: str):
    return store.create_task(
        task_id=task_id, name=name, description="", roots=[], launch_cwd=None, created_at=1.0
    )


def test_an_unknown_task_handle_says_that_nothing_matched(store: Store):
    with pytest.raises(UnknownTask) as exc:
        store.resolve_task("nosuch")
    assert str(exc.value) == "no task matches 'nosuch'"


def test_an_ambiguous_task_handle_names_what_it_matched(store: Store):
    _task(store, "t_1", "api-serde")
    _task(store, "t_2", "api-bench")
    with pytest.raises(AmbiguousTaskPrefix) as exc:
        store.resolve_task("api")
    assert str(exc.value) == "'api' matches 2 tasks; type more of it: api-bench, api-serde"


# -- session names (#367) -----------------------------------------------------


def test_a_named_session_resolves_by_its_name_in_any_case(store: Store):
    make(store, "s_aaa")
    row = store.name_session("s_aaa", "Build-API", at=1.0)
    assert row.name == "build-api"
    assert store.resolve("BUILD-api").session_id == "s_aaa"


def test_a_name_another_session_holds_is_refused_with_the_holders_id(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.name_session("s_aaa", "docs", at=1.0)
    store.set_session_archived("s_aaa", 2.0)
    with pytest.raises(SessionNameTaken, match="s_aaa"):
        store.name_session("s_bbb", "DOCS", at=3.0)


def test_a_former_name_still_resolves_and_stays_reserved_until_released(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.name_session("s_aaa", "old", at=1.0)
    store.name_session("s_aaa", "new", at=2.0)
    assert store.former_names("s_aaa") == ["old"]
    assert store.resolve("old").session_id == "s_aaa"
    with pytest.raises(SessionNameTaken):
        store.name_session("s_bbb", "old", at=3.0)
    store.release_name("s_aaa", "OLD")
    assert store.former_names("s_aaa") == []
    assert store.name_session("s_bbb", "old", at=4.0).name == "old"


def test_a_cleared_name_is_a_former_name(store: Store):
    make(store, "s_aaa")
    store.name_session("s_aaa", "docs", at=1.0)
    assert store.name_session("s_aaa", None, at=2.0).name is None
    assert store.former_names("s_aaa") == ["docs"]
    assert store.resolve("docs").session_id == "s_aaa"


def test_only_a_former_name_is_released(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.name_session("s_aaa", "now", at=1.0)
    store.name_session("s_bbb", "other", at=1.0)
    with pytest.raises(SessionNameRefused, match="current name"):
        store.release_name("s_aaa", "now")
    with pytest.raises(SessionNameRefused, match="not a former name"):
        store.release_name("s_aaa", "other")


def test_forgotten_names_remain_reserved_until_explicit_release(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.name_session("s_aaa", "old", at=1.0)
    store.name_session("s_aaa", "new", at=2.0)
    store.forget("s_aaa", at=3.0)
    for name in ("old", "new"):
        with pytest.raises(SessionNameTaken):
            store.name_session("s_bbb", name, at=4.0)
        with pytest.raises(ForgottenSession) as caught:
            store.resolve(name.upper())
        assert caught.value.session_id == "s_aaa"
    store.release_forgotten_name("new", "OLD")
    store.release_forgotten_name("s_aaa", "new")
    store.name_session("s_bbb", "old", at=4.0)
    store.name_session("s_bbb", "new", at=5.0)
    restored = store.restore("s_aaa")
    assert restored.name is None
    assert store.former_names("s_aaa") == []
    assert store.retained_metadata("s_aaa")["releasedNames"] == ["old", "new"]


@pytest.mark.parametrize("text", ["", "-x", "a b", "x.y", "é", "a" * 65, "assistant", "ASSISTANT"])
def test_a_name_out_of_the_format_or_reserved_is_refused(store: Store, text: str):
    make(store, "s_aaa")
    with pytest.raises(SessionNameRefused):
        store.name_session("s_aaa", text, at=1.0)


@pytest.mark.parametrize("text", ["a", "0day", "s_3f9a", "assistant-2", "x_y-z", "a" * 64])
def test_a_name_in_the_format_is_taken(store: Store, text: str):
    make(store, "s_aaa")
    assert store.name_session("s_aaa", text, at=1.0).name == text


def test_a_name_in_the_form_of_another_sessions_id_does_not_hide_that_id(store: Store):
    make(store, "s_aaa")
    make(store, "s_bbb")
    store.name_session("s_aaa", "s_bbb", at=1.0)
    assert store.resolve("s_bbb").session_id == "s_bbb"


def test_a_name_hides_an_id_prefix_it_equals(store: Store):
    make(store, "s_abc123")
    make(store, "s_zzz")
    store.name_session("s_zzz", "s_abc", at=1.0)
    assert store.resolve("s_abc").session_id == "s_zzz"


def test_a_child_name_is_the_parents_name_and_the_lowest_free_number(store: Store):
    make(store, "s_3f9ac2d81e04")
    assert store.child_name(store.get("s_3f9ac2d81e04")) == "s_3f9ac2d81e04-child-1"
    store.name_session("s_3f9ac2d81e04", "api", at=1.0)
    make(store, "s_c1")
    make(store, "s_c3")
    store.name_session("s_c1", "api-child-1", at=1.0)
    store.name_session("s_c3", "api-child-3", at=1.0)
    assert store.child_name(store.get("s_3f9ac2d81e04")) == "api-child-2"


def test_a_child_name_cuts_a_long_parent_name_to_fit(store: Store):
    make(store, "s_aaa")
    store.name_session("s_aaa", "p" * 64, at=1.0)
    assert store.child_name(store.get("s_aaa")) == "p" * 56 + "-child-1"


def test_restore_retains_metadata_and_resume_settings_across_restart_without_disk(tmp_path):
    path = tmp_path / "store.db"
    first = Store.open(path)
    _task(first, "t_work", "work")
    first.create_session(
        session_id="s_child",
        agent_type="omp",
        origin="created",
        cwd="/missing/work",
        mode="plan",
        created_at=11.0,
        parent_id="s_missing",
        forked=True,
        seeded=True,
        seed="A saved handoff",
        runs_in="pane",
    )
    first.bind_agent_session("s_child", "native-child")
    first.set_transcript("s_child", "/missing/conversation.jsonl")
    first.set_config("s_child", {"model": "test-model", "thinking": "high"})
    first.set_activity("s_child", 12.0)
    first.describe_session("s_child", "A human description")
    first.name_session("s_child", "old-name", at=13.0)
    first.name_session("s_child", "new-name", at=14.0)
    first.fix_name("s_child")
    first.set_standing("s_child", "Standing instructions")
    first.assign_session("s_child", "t_work", by="extension", at=15.0)
    first.set_interrupted("s_child", {"at": 16.0, "turnCut": True})
    first.set_session_archived("s_child", 17.0)
    before = first.get("s_child")
    first.forget(
        "s_child",
        at=20.0,
        label={
            "subject": "Cached subject",
            "subjectAt": 12.5,
            "agentTitle": "Agent title",
            "nameSource": "human",
            "firstPrompt": "Do not retain me",
        },
    )
    first.close()
    second = Store.open(path)
    [stone] = second.tombstones()
    assert stone.label == {
        "subject": "Cached subject",
        "subjectAt": 12.5,
        "agentTitle": "Agent title",
        "nameSource": "human",
    }
    restored = second.restore("OLD-NAME")
    assert restored == replace(before, liveness="unknown", archived_at=None)
    assert second.former_names("s_child") == ["old-name"]
    assert second.retained_metadata("s_child")["label"]["subjectAt"] == 12.5
    second.describe_session("s_child", "A later human edit")
    second.close()
    third = Store.open(path)
    assert third.restore("native-child").description == "A later human edit"
    assert third.retained_metadata("s_child")["label"]["subject"] == "Cached subject"
    third.close()


def test_an_unbound_created_session_can_be_forgotten_and_restored_without_its_first_prompt(
    store: Store,
):
    make(store, "s_unbound")
    store.set_unsent_prompt(
        "s_unbound", {"text": "A private first prompt", "reason": "not sent", "at": 2.0}
    )
    store.forget("s_unbound", at=3.0)
    [stone] = store.tombstones()
    assert stone.agent_session_id is None
    assert "unsent_prompt" not in stone.metadata["session"]
    restored = store.restore("s_unb")
    assert restored.session_id == "s_unbound"
    assert restored.agent_session_id is None
    assert restored.unsent_prompt is None


def _turns(store: Store, session_id: str, *texts: dict) -> None:
    base = {"started_at": 1.0, "ended_at": 2.0, "end_reason": "completed", "source": "human"}
    rows = [{**base, "start_offset": o * 10, "end_offset": o * 10 + 5} for o in range(len(texts))]
    store.save_turns(session_id, 1, {}, rows, reset=False)
    for o, text in enumerate(texts):
        store.put_turn_text(session_id, o * 10, o * 10 + 5, text)


def test_forget_keeps_the_session_ask_and_restore_keeps_it_too(store: Store):
    make(store, "s_ask")
    _turns(
        store,
        "s_ask",
        {"request": "first", "session_ask": "old ask"},
        {"request": "second", "session_ask": "new ask"},
    )
    store.forget("s_ask", at=3.0)
    assert store.retained_metadata("s_ask")["sessionAsk"] == {
        "text": "new ask",
        "from": "sessionAsk",
    }
    store.restore("s_ask")
    assert store.retained_metadata("s_ask")["sessionAsk"] == {
        "text": "new ask",
        "from": "sessionAsk",
    }


def test_a_restored_session_shows_its_saved_session_ask_until_history_infers_one(store: Store):
    make(store, "s_back")
    _turns(store, "s_back", {"request": "first", "session_ask": "Ship the quokka report"})
    store.forget("s_back", at=3.0)
    store.restore("s_back")
    saved = {"text": "Ship the quokka report", "from": "sessionAsk"}
    assert store.session_asks()["s_back"] == saved
    assert store.session_asks("s_back") == {"s_back": saved}
    _turns(store, "s_back", {"request": "first"})
    assert store.session_asks()["s_back"] == saved
    _turns(store, "s_back", {"request": "first", "session_ask": "A newer ask"})
    assert store.session_asks()["s_back"] == {"text": "A newer ask", "from": "sessionAsk"}


def test_a_restored_session_drops_a_saved_ask_that_only_points_to_a_handoff(store: Store):
    make(store, "s_old")
    _turns(
        store,
        "s_old",
        {"request": "read handoff.md and continue"},
        {"request": "fix the cache key in prose.py"},
    )
    store.forget("s_old", at=3.0)
    saved = {"text": "read handoff.md and continue", "from": "request"}
    store._save_retained("s_old", {**store.retained_metadata("s_old"), "sessionAsk": saved})
    store.restore("s_old")
    assert "s_old" not in store.session_asks()


def test_forget_keeps_the_first_request_when_there_is_no_session_ask(store: Store):
    make(store, "s_req")
    _turns(store, "s_req", {"request": "first"}, {"request": "second"})
    store.forget("s_req", at=3.0)
    assert store.retained_metadata("s_req")["sessionAsk"] == {"text": "first", "from": "request"}


def test_forget_without_turns_saves_no_session_ask_and_remove_saves_nothing(store: Store):
    make(store, "s_none")
    store.forget("s_none", at=3.0)
    assert "sessionAsk" not in store.retained_metadata("s_none")
    make(store, "s_gone")
    _turns(store, "s_gone", {"request": "x"})
    store.remove("s_gone")
    assert store.retained_metadata("s_gone") == {}


@pytest.mark.parametrize("archived", [False, True])
def test_restore_preserves_assignment_to_an_existing_task_even_when_archived(
    store: Store,
    archived: bool,
):
    _task(store, "t_work", "work")
    make(store, "s_work")
    store.assign_session("s_work", "t_work", by="human", at=2.0)
    store.forget("s_work", at=3.0)
    if archived:
        store.set_task_archived("t_work", 4.0)
    restored = store.restore("s_work")
    assert (restored.task_id, restored.task_assigned_by, restored.task_assigned_at) == (
        "t_work",
        "human",
        2.0,
    )
    assert store.missing_references("s_work")["task"] is None
    assert store.get_task("t_work").archived_at == (4.0 if archived else None)


@pytest.mark.parametrize("forget_first", [False, True])
def test_deleted_tasks_keep_a_saved_reference_without_recreating_the_task(
    tmp_path,
    forget_first: bool,
):
    path = tmp_path / "store.db"
    first = Store.open(path)
    first.create_task(
        task_id="t_work",
        name="work",
        description="The original task",
        roots=[],
        launch_cwd=None,
        created_at=1.0,
    )
    make(first, "s_work")
    first.assign_session("s_work", "t_work", by="human", at=2.0)
    if forget_first:
        first.forget("s_work", at=3.0)
    first.remove_task("t_work", at=4.0)
    if not forget_first:
        first.forget("s_work", at=5.0)
    first.close()
    second = Store.open(path)
    assert second.restore("s_work").task_id is None
    assert second.list_tasks() == []
    assert second.missing_references("s_work")["task"] == {
        "taskId": "t_work",
        "name": "work",
        "description": "The original task",
    }
    _task(second, "t_other", "other")
    second.assign_session("s_work", "t_other", by="human", at=10.0)
    assert second.missing_references("s_work")["task"] is None
    second.close()


@pytest.mark.parametrize("forget_order", [("s_parent", "s_child"), ("s_child", "s_parent")])
@pytest.mark.parametrize("restore_order", [("s_parent", "s_child"), ("s_child", "s_parent")])
def test_relatives_reconnect_in_either_order_with_durable_missing_parent_labels(
    tmp_path,
    forget_order,
    restore_order,
):
    path = tmp_path / "store.db"
    first = Store.open(path)
    make(first, "s_parent")
    first.name_session("s_parent", "parent-name", at=1.0)
    first.create_session(
        session_id="s_child",
        agent_type="claude",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
        parent_id="s_parent",
        forked=True,
    )
    for sid in forget_order:
        first.forget(sid, at=3.0, label={"subject": "Parent subject", "subjectAt": 2.5})
    first.close()
    second = Store.open(path)
    second.restore(restore_order[0])
    if restore_order[0] == "s_child":
        assert second.root_of("s_child").session_id == "s_child"
        missing = second.missing_references("s_child")["parent"]
        assert missing["sessionId"] == "s_parent"
        assert missing["name"] == "parent-name"
    second.restore(restore_order[1])
    assert second.get("s_child").parent_id == "s_parent"
    assert second.get("s_child").forked is True
    assert second.root_of("s_child").session_id == "s_parent"
    assert second.missing_references("s_child")["parent"] is None
    second.close()


def test_restoring_parent_never_overwrites_a_later_human_placement_on_its_child(store: Store):
    _task(store, "t_old", "old")
    _task(store, "t_new", "new")
    make(store, "s_parent")
    store.create_session(
        session_id="s_child",
        agent_type="claude",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
        parent_id="s_parent",
    )
    store.assign_session("s_parent", "t_old", by="human", at=3.0)
    store.forget("s_parent", at=4.0)
    store.assign_session("s_child", "t_new", by="human", at=5.0)
    store.restore("s_parent")
    child = store.get("s_child")
    assert (child.task_id, child.task_assigned_by, child.task_assigned_at) == (
        "t_new",
        "human",
        5.0,
    )
    assert child.parent_id is None
    assert store.root_of("s_child").session_id == "s_child"
    assert store.missing_references("s_child")["parent"]["sessionId"] == "s_parent"
    store.restore("s_parent")
    assert store.get("s_child") == child


def test_restored_child_follows_a_newer_placement_its_parent_received_while_it_was_absent(
    store: Store,
):
    _task(store, "t_old", "old")
    _task(store, "t_new", "new")
    make(store, "s_parent")
    store.create_session(
        session_id="s_child",
        agent_type="claude",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
        parent_id="s_parent",
    )
    store.assign_session("s_parent", "t_old", by="human", at=3.0)
    store.forget("s_child", at=4.0)
    store.assign_session("s_parent", "t_new", by="human", at=5.0)
    restored = store.restore("s_child")
    assert (restored.task_id, restored.task_assigned_by, restored.task_assigned_at) == (
        "t_new",
        "human",
        5.0,
    )


def test_legacy_tombstone_restores_available_identity_and_discloses_missing_metadata(
    tmp_path,
):
    path = tmp_path / "store.db"
    # A store as it was before retention: every migration before it, then a forgotten session.
    retention = next(i for i, m in enumerate(_MIGRATIONS) if "retained_session" in m)
    conn = sqlite3.connect(path, isolation_level=None)
    for i, script in enumerate(_MIGRATIONS[:retention]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.execute(
        "INSERT INTO tombstone (agent_type, agent_session_id, session_id, cwd, forgotten_at)"
        " VALUES ('claude', 'native-legacy', 's_legacy', '/old/work', 10.0)"
    )
    conn.close()
    second = Store.open(path)
    restored = second.restore("native-leg")
    assert (restored.session_id, restored.agent_session_id, restored.cwd) == (
        "s_legacy",
        "native-legacy",
        "/old/work",
    )
    metadata = second.retained_metadata("s_legacy")
    assert {"names", "description", "parent", "task", "created_at"} <= set(
        metadata["missingFields"]
    )
    assert metadata["warnings"]
    assert second.restore("s_legacy") == restored
    second.close()


def test_restore_preserves_a_legacy_name_collision_as_display_data_not_a_live_alias(tmp_path):
    path = tmp_path / "store.db"
    first = Store.open(path)
    make(first, "s_old")
    first.name_session("s_old", "shared-name", at=2.0)
    first.forget("s_old", at=3.0)
    first.close()
    # Historical data can have a saved name but no reservation.
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM session_name WHERE session_id = 's_old'")
    second = Store.open(path)
    make(second, "s_holder")
    second.name_session("s_holder", "shared-name", at=4.0)
    assert second.restore("s_old").name is None
    assert second.resolve("shared-name").session_id == "s_holder"
    metadata = second.retained_metadata("s_old")
    assert metadata["session"]["name"] == "shared-name"
    assert metadata["nameConflicts"] == [{"name": "shared-name", "holder": "s_holder"}]
    assert metadata["warnings"]
    assert second.former_names("s_old") == []
    second.close()


def test_restore_failure_rolls_back_the_record_and_keeps_suppression_and_names(tmp_path):
    path = tmp_path / "store.db"
    first = Store.open(path)
    make(first, "s_old")
    first.bind_agent_session("s_old", "native-old")
    first.name_session("s_old", "old-name", at=2.0)
    first.forget("s_old", at=3.0)
    first.close()
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TRIGGER refuse_restore BEFORE INSERT ON session"
            " WHEN NEW.session_id = 's_old'"
            " BEGIN SELECT RAISE(ABORT, 'restore refused'); END;"
        )
    second = Store.open(path)
    with pytest.raises(sqlite3.IntegrityError):
        second.restore("s_old")
    assert second.list() == []
    assert second.is_entombed("claude", "native-old")
    assert second.forgotten("old-name").session_id == "s_old"
    second.close()


def test_duplicate_removal_still_releases_names_and_roots_children_without_retention(store: Store):
    make(store, "s_copy")
    store.name_session("s_copy", "copy-name", at=1.0)
    store.create_session(
        session_id="s_child",
        agent_type="claude",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
        parent_id="s_copy",
    )
    store.remove("s_copy")
    assert store.get("s_child").parent_id is None
    assert store.name_holder("copy-name") is None
    assert store.tombstones() == []
    with pytest.raises(UnknownSession):
        store.restore("s_copy")


@pytest.mark.parametrize("source", ["human", "spawn", "extension"])
def test_name_provenance_is_durable_and_retained_when_forgotten(tmp_path, source: str):
    path = tmp_path / "store.db"
    first = Store.open(path)
    make(first, "s_named")
    first.name_session("s_named", "named", at=2.0, source=source)
    first.close()
    second = Store.open(path)
    assert second.get("s_named").name_source == source
    second.forget("s_named", at=3.0)
    assert second.forgotten("named").label["nameSource"] == source
    assert second.restore("named").name_source == source
    second.close()


def test_a_release_cannot_free_a_name_the_forgotten_session_never_held(store: Store):
    make(store, "s_old")
    make(store, "s_holder")
    store.name_session("s_old", "old-name", at=1.0)
    store.name_session("s_holder", "held-name", at=2.0)
    store.forget("s_old", at=3.0)
    with pytest.raises(SessionNameRefused):
        store.release_forgotten_name("old-name", "held-name")
    assert store.resolve("held-name").session_id == "s_holder"
    assert store.forgotten("old-name").session_id == "s_old"


def test_unknown_and_ambiguous_forgotten_addresses_leave_all_records_untouched(store: Store):
    for sid in ("s_old111", "s_old222"):
        make(store, sid)
        store.forget(sid, at=3.0)
    with pytest.raises(UnknownSession):
        store.restore("s_unknown")
    with pytest.raises(AmbiguousSessionPrefix):
        store.forgotten("s_old")
    with pytest.raises(AmbiguousSessionPrefix):
        store.restore("s_old")
    assert [row.session_id for row in store.tombstones()] == ["s_old111", "s_old222"]


def test_restore_refuses_another_live_owner_of_the_native_binding_without_lifting_tombstone(
    store: Store,
):
    make(store, "s_legacy")
    store.entomb(store.bind_agent_session("s_legacy", "native-shared"), at=2.0)
    store.remove("s_legacy")
    store.adopt(
        session_id="s_holder",
        agent_type="claude",
        agent_session_id="native-shared",
        cwd="/tmp",
        transcript_path=None,
        last_activity_at=3.0,
        discovered_at=3.0,
    )
    with pytest.raises(ValueError, match="s_holder"):
        store.restore("s_legacy")
    assert [row.session_id for row in store.list()] == ["s_holder"]
    assert store.is_entombed("claude", "native-shared")
    assert store.forgotten("s_legacy").session_id == "s_legacy"


def test_legacy_restore_recovers_available_artifact_labels_and_reconnects_kept_artifacts(
    store: Store,
):
    _task(store, "t_work", "work")
    make(store, "s_legacy")
    store.describe_session("s_legacy", "The saved human description")
    store.assign_session("s_legacy", "t_work", by="human", at=2.0)
    store.put_artifacts(
        "artifacts.file",
        "s_legacy",
        [{"value": "/w/report.txt", "kind": "file"}],
        at=3.0,
    )
    [artifact] = store.list_artifacts(session_id="s_legacy")
    store.set_artifact_status(artifact.id, "kept")
    store.entomb(store.bind_agent_session("s_legacy", "native-legacy"), at=4.0)
    store.remove("s_legacy")
    store.remove_task("t_work", at=5.0)
    metadata = store.forgotten("s_legacy").metadata
    assert "description" not in metadata["missingFields"]
    assert store.restore("s_legacy").description == "The saved human description"
    assert store.missing_references("s_legacy")["task"]["name"] == "work"
    assert [item.id for item in store.list_artifacts(session_id="s_legacy")] == [artifact.id]


def test_later_human_placement_stays_detached_across_forget_restore_and_parent_moves(
    store: Store,
):
    for task_id, name in (("t_old", "old"), ("t_child", "child"), ("t_parent", "parent")):
        _task(store, task_id, name)
    make(store, "s_parent")
    store.create_session(
        session_id="s_child",
        agent_type="claude",
        origin="created",
        cwd="/tmp",
        mode=None,
        created_at=2.0,
        parent_id="s_parent",
    )
    store.assign_session("s_parent", "t_old", by="human", at=3.0)
    store.forget("s_parent", at=4.0)
    store.assign_session("s_child", "t_child", by="human", at=5.0)
    store.forget("s_child", at=6.0)
    store.restore("s_parent")
    store.assign_session("s_parent", "t_parent", by="human", at=7.0)
    child = store.restore("s_child")
    assert (child.parent_id, child.task_id, child.task_assigned_at) == (None, "t_child", 5.0)
    assert store.missing_references("s_child")["parent"]["sessionId"] == "s_parent"


def test_migration_drops_context_skill_turns_and_resets_their_scan(tmp_path):
    path = tmp_path / "store.db"
    cleanup = next(i for i, m in enumerate(_MIGRATIONS) if "'/context'" in m)
    conn = sqlite3.connect(path, isolation_level=None)
    for i, script in enumerate(_MIGRATIONS[:cleanup]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.execute(
        "INSERT INTO activity_turn (session_id, inode, start_offset, source, request, session_ask)"
        " VALUES ('s_1', 1, 100, 'human', 'fix the bug', 'fix the bug')"
    )
    conn.execute(
        "INSERT INTO activity_turn (session_id, inode, start_offset, source, request, session_ask)"
        " VALUES ('s_1', 1, 200, 'skill', '/context', 'run /context')"
    )
    conn.execute(
        "INSERT INTO activity_turn (session_id, inode, start_offset, source, request, session_ask)"
        " VALUES ('s_2', 2, 100, 'human', 'keep me', 'keep me')"
    )
    conn.execute(
        "INSERT INTO activity_scan (session_id, state) VALUES ('s_1', '{}'), ('s_2', '{}')"
    )
    conn.close()

    migrated = Store.open(path)
    assert [t["start_offset"] for t in migrated.turns("s_1")] == [100]
    assert migrated.session_asks() == {
        "s_1": {"text": "fix the bug", "from": "sessionAsk"},
        "s_2": {"text": "keep me", "from": "sessionAsk"},
    }
    assert migrated.turn_scan("s_1") is None
    assert migrated.turn_scan("s_2") == {}
    migrated.close()


def test_a_forget_label_keeps_the_first_message_bounded_like_the_other_label_fields(tmp_path):
    store = Store.open(tmp_path / "store.db")
    make(store, "s_first")
    text = "fix the ledger " + "x" * 2000
    store.forget("s_first", at=2.0, label={"firstMessage": text})
    assert store.forgotten("s_first").label["firstMessage"] == text[:1024]
    store.close()


def test_a_session_turn_origin_has_no_extension_after_the_migration(tmp_path):
    """A turn an agent session started has no extension: its origin row keeps NULL, not ""."""
    path = tmp_path / "store.db"
    rebuilt = next(i for i, m in enumerate(_MIGRATIONS) if "turn_origin_new" in m)
    conn = sqlite3.connect(path, isolation_level=None)
    for i, script in enumerate(_MIGRATIONS[:rebuilt]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.execute(
        "INSERT INTO turn_origin (session_id, transcript_offset, at, extension, sender, hop,"
        " request_id) VALUES ('s_target', 5, 1.0, '', 's_caller', 1, 'r1')"
    )
    conn.execute(
        "INSERT INTO turn_origin (session_id, transcript_offset, at, extension, sender, hop,"
        " request_id) VALUES ('s_target', 9, 2.0, 'assistant', NULL, 0, 'r2')"
    )
    conn.close()
    Store.open(path)
    conn = sqlite3.connect(path)
    rows = conn.execute(
        "SELECT request_id, extension, sender, hop FROM turn_origin ORDER BY request_id"
    ).fetchall()
    assert rows == [("r1", None, "s_caller", 1), ("r2", "assistant", None, 0)]
