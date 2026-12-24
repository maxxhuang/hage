"""What hage reads of an OpenCode session's plan, skill uses and reported model from the store
(#1087): the rows of v2.6.6 in `docs/research/opencode-column.md` section 9."""

from __future__ import annotations

import json
from typing import Any

from test_opencode_adapter import T0, Db, adapter_of, db  # noqa: F401

from hage.agent_api import ReportedModel, newest_reported_in

SID = "ses_a"


def todos(*items: tuple[str, str]) -> dict[str, Any]:
    return {"todos": [{"content": c, "status": s} for c, s in items]}


def call(name: str, tool_input: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": name,
        "executed": True,
        "state": {"status": "completed", "input": tool_input, "content": []},
    }


def turn(
    db: Db, n: int, prompt: str | None, *calls: dict[str, Any], status: str = "completed"
) -> None:
    at = T0 + n * 10_000
    if prompt is not None:
        db.message(SID, f"u{n}", "user", {"text": prompt, "files": []}, at)
    db.message(SID, f"a{n}", "assistant", {"content": []}, at + 1000)
    for ordinal, data in enumerate(calls):
        data = (
            {**data, "state": {**data["state"], "status": status}}
            if status != "completed"
            else data
        )
        db.part(SID, f"a{n}", ordinal, "tool", data, at + 2000 + ordinal * 100)
    db.message(SID, f"i{n}", "idle", {"outcome": "succeeded"}, at + 5000)


def path_of(db: Db) -> str:
    return f"{db.path}/{SID}"


def plan(db: Db):
    return adapter_of(db).plan(path_of(db), SID)


def skills(db: Db):
    return adapter_of(db).skills(path_of(db), SID)


def reported(db: Db):
    adapter = adapter_of(db)
    return newest_reported_in(adapter.records_backwards(path_of(db)), adapter.reported_model)


def test_the_plan_is_the_newest_todowrite_call(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending"), ("b", "pending")), "c1"))
    turn(
        db,
        2,
        "next",
        call("todowrite", todos(("a", "completed"), ("b", "in_progress")), "c2"),
        call("shell", {"command": "ls"}, "c3"),
    )
    found = plan(db)
    assert (found["done"], found["total"], found["current"]) == (1, 2, "b")
    assert [i["status"] for i in found["items"]] == ["completed", "in_progress"]
    assert found["at"] == (T0 + 2 * 10_000 + 2000) / 1000


def test_a_plan_read_by_the_session_id_alone_finds_the_store(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    assert adapter_of(db).plan(None, SID)["total"] == 1


def test_an_empty_todo_list_is_no_plan(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    turn(db, 2, "clear", call("todowrite", todos(), "c2"))
    assert plan(db) is None


def test_a_session_with_no_todowrite_has_no_plan_and_nothing_to_read_yet_has_none(db):
    db.session(SID)
    turn(db, 1, "go", call("shell", {"command": "ls"}, "c1"))
    assert plan(db) is None
    assert adapter_of(db).plan(None, None) is None


def test_a_todowrite_with_no_list_leaves_the_older_plan(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    turn(db, 2, "bad", call("todowrite", {"todos": "oops"}, "c2"))
    assert plan(db)["total"] == 1


def test_a_skill_tool_call_is_a_model_use_in_its_turn(db):
    db.session(SID)
    turn(db, 1, "go", call("skill", {"id": "probe-skill"}, "c1"))
    turn(db, 2, "again", call("skill", {"id": "probe-skill"}, "c2"))
    turn(db, 3, "more", call("skill", {"id": "other"}, "c3"), call("skill", {"id": "other"}, "c4"))
    found = skills(db)
    assert [(u["name"], u["origin"], u["turn"]) for u in found] == [
        ("probe-skill", "model", 0),
        ("probe-skill", "model", 1),
        ("other", "model", 2),
    ]
    assert found[0]["at"] == (T0 + 10_000 + 2000) / 1000


def test_a_skill_loaded_in_a_turn_with_no_prompt_is_a_use_of_that_turn(db):
    db.session(SID)
    turn(db, 1, "go", call("skill", {"id": "probe-skill"}, "c1"))
    turn(db, 2, None, call("skill", {"id": "probe-skill"}, "c2"))
    assert [(u["name"], u["turn"]) for u in skills(db)] == [("probe-skill", 0), ("probe-skill", 1)]


def test_a_slash_prompt_is_plain_text_and_the_skill_call_is_the_models(db):
    db.session(SID)
    turn(db, 1, "/probe-skill do it", call("skill", {"id": "probe-skill"}, "c1"))
    assert [(u["name"], u["origin"]) for u in skills(db)] == [("probe-skill", "model")]


def pick(db: Db, mid: str, text: str, picked: Any, at: int) -> None:
    db.message(SID, mid, "user", {"text": text, "files": [], "skills": picked}, at)


def named(skill: str) -> dict[str, Any]:
    return {"id": skill, "name": skill, "text": "<skill_content>"}


def test_a_skill_a_person_picks_on_a_user_message_is_a_human_use_in_its_turn(db):
    db.session(SID)
    pick(db, "u1", "/probe-skill go", [named("probe-skill")], T0 + 10_000)
    turn(db, 1, None)
    found = skills(db)
    assert [(u["name"], u["origin"], u["turn"]) for u in found] == [("probe-skill", "human", 0)]
    assert found[0]["at"] == (T0 + 10_000) / 1000


def test_each_skill_of_a_users_list_is_a_human_use(db):
    db.session(SID)
    pick(db, "u1", "/a /b go", [named("a"), named("b")], T0 + 10_000)
    turn(db, 1, None, call("skill", {"id": "b"}, "c1"))
    assert [(u["name"], u["origin"], u["turn"]) for u in skills(db)] == [
        ("a", "human", 0),
        ("b", "human", 0),
    ]


def test_a_skill_message_is_a_human_use_in_its_turn(db):
    db.session(SID)
    turn(db, 1, "go")
    db.message(SID, "s2", "skill", {"skill": "probe-skill", "name": "probe-skill"}, T0 + 20_000)
    turn(db, 2, "more")
    found = skills(db)
    assert [(u["name"], u["origin"], u["turn"]) for u in found] == [("probe-skill", "human", 1)]
    assert found[0]["at"] == (T0 + 20_000) / 1000


def test_a_pick_and_a_model_call_of_the_same_skill_in_a_turn_are_one_human_use(db):
    db.session(SID)
    pick(db, "u1", "/probe-skill go", [named("probe-skill")], T0 + 10_000)
    turn(db, 1, None, call("skill", {"id": "probe-skill"}, "c1"))
    assert [(u["name"], u["origin"], u["turn"]) for u in skills(db)] == [
        ("probe-skill", "human", 0)
    ]


def test_a_skills_value_that_is_not_a_list_or_an_entry_with_no_id_gives_nothing(db):
    db.session(SID)
    pick(db, "u1", "a", "probe-skill", T0 + 1000)
    pick(db, "u2", "b", {"id": "probe-skill"}, T0 + 2000)
    pick(db, "u3", "c", [{"name": "x"}, {"id": ""}, {"id": 7}, "probe-skill", None], T0 + 3000)
    db.message(SID, "s4", "skill", {"skill": ""}, T0 + 4000)
    db.message(SID, "s5", "skill", {"skill": 7}, T0 + 5000)
    turn(db, 1, None)
    assert skills(db) == []


def test_a_skill_call_that_errored_is_no_use(db):
    db.session(SID)
    turn(db, 1, "go", call("skill", {"id": "nope"}, "c1"), status="error")
    turn(db, 2, "again", call("skill", {"id": "real"}, "c2"))
    assert [u["name"] for u in skills(db)] == ["real"]


def test_a_todowrite_that_errored_leaves_the_older_plan(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    turn(
        db,
        2,
        "bad",
        call("todowrite", todos(("x", "pending"), ("y", "pending")), "c2"),
        status="error",
    )
    assert plan(db)["total"] == 1


def test_a_session_with_no_skill_call_has_an_empty_list_and_none_to_read_has_none(db):
    db.session(SID)
    turn(db, 1, "go", call("shell", {"command": "ls"}, "c1"))
    assert skills(db) == []
    assert adapter_of(db).skills(None, None) is None


def set_column(db: Db, model: dict[str, Any] | None) -> None:
    db.db.execute(
        "update session_v2 set model = ? where id = ?",
        (None if model is None else json.dumps(model), SID),
    )


def said(db: Db, mid: str, kind: str, model: dict[str, Any] | None, at: int) -> None:
    db.message(SID, mid, kind, {} if model is None else {"model": model}, at)


def test_the_reported_model_is_the_newest_assistant_message(db):
    db.session(SID)
    said(db, "a1", "assistant", {"id": "haiku", "providerID": "claude-agent"}, T0 + 1000)
    said(db, "a2", "assistant", {"id": "sonnet", "providerID": "claude-agent"}, T0 + 2000)
    set_column(db, {"id": "opus", "providerID": "claude-agent"})
    assert reported(db) == ReportedModel("claude-agent/sonnet")


def test_a_model_switched_message_after_an_assistant_message_is_the_reported_model(db):
    db.session(SID)
    said(db, "a1", "assistant", {"id": "haiku", "providerID": "claude-agent"}, T0 + 1000)
    db.message(
        SID,
        "m1",
        "model-switched",
        {
            "model": {"id": "sonnet", "providerID": "claude-agent", "variant": "high"},
            "previous": {"id": "haiku", "providerID": "claude-agent", "variant": "default"},
        },
        T0 + 2000,
    )
    assert reported(db) == ReportedModel("claude-agent/sonnet", "high")


def test_an_assistant_message_after_a_switch_is_the_reported_model_again(db):
    db.session(SID)
    said(db, "m1", "model-switched", {"id": "sonnet", "providerID": "claude-agent"}, T0 + 1000)
    said(
        db,
        "a1",
        "assistant",
        {"id": "haiku", "providerID": "claude-agent", "variant": "default"},
        T0 + 2000,
    )
    assert reported(db) == ReportedModel("claude-agent/haiku")


def test_the_effort_is_the_variant_and_default_is_no_effort(db):
    db.session(SID)
    said(db, "a1", "assistant", {"id": "haiku", "providerID": "claude-agent", "variant": "low"}, 1)
    assert reported(db) == ReportedModel("claude-agent/haiku", "low")
    said(
        db,
        "a2",
        "assistant",
        {"id": "haiku", "providerID": "claude-agent", "variant": "default"},
        2,
    )
    assert reported(db) == ReportedModel("claude-agent/haiku")


def test_a_session_with_no_model_message_reports_its_column(db):
    db.session(SID)
    said(db, "u1", "user", None, T0)
    set_column(db, {"id": "haiku", "providerID": "claude-agent", "variant": "high"})
    assert reported(db) == ReportedModel("claude-agent/haiku", "high")


def test_a_session_with_no_model_anywhere_reports_nothing(db):
    db.session(SID)
    said(db, "u1", "user", None, T0)
    assert reported(db) is None


def test_a_store_with_no_model_column_reports_nothing_and_still_warns_of_a_real_break(db, caplog):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    db.db.execute("alter table session_v2 drop column model")
    adapter = adapter_of(db)
    assert (
        newest_reported_in(adapter.records_backwards(path_of(db)), adapter.reported_model) is None
    )
    assert "not read" not in caplog.text
    db.db.execute("update session_part set data = 'not json'")
    assert adapter.plan(path_of(db), SID) is None
    assert "not read" in caplog.text


def test_a_store_that_cannot_be_read_gives_nothing_and_raises_nothing(tmp_path):
    from hage.extensions.opencode.adapter import OpencodeAdapter

    bad = tmp_path / "opencode.db"
    bad.write_bytes(b"not a database, " * 100)
    adapter = OpencodeAdapter(str(bad))
    path = f"{bad}/{SID}"
    assert adapter.plan(path, SID) is None
    assert adapter.skills(path, SID) is None
    assert list(adapter.records_backwards(path)) == []


def test_a_row_that_is_not_json_does_not_raise_into_core(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    db.db.execute("update session_part set data = 'not json'")
    assert plan(db) is None
    assert skills(db) is None


def test_a_store_with_no_model_column_still_lists_and_reads_sessions(db):
    db.session(SID)
    turn(db, 1, "go", call("todowrite", todos(("a", "pending")), "c1"))
    said(db, "a9", "assistant", {"id": "haiku", "providerID": "claude-agent"}, T0 + 9000)
    db.db.execute("alter table session_v2 drop column model")
    adapter = adapter_of(db)
    assert [s.agent_session_id for s in adapter.inventory_sessions()] == [SID]
    assert plan(db)["total"] == 1
    assert reported(db) == ReportedModel("claude-agent/haiku")
