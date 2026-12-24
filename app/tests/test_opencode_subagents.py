"""OpenCode's subagents, their jobs and the parent's activity while a subagent works (#1088): the
rows of v2.6.6 in `docs/research/opencode-column.md` section 9 and the measured shapes of a
`subagent` and a background `shell` tool part, a `job` row and a `synthetic` result."""

from __future__ import annotations

from typing import Any

from test_opencode_adapter import T0, Db, adapter_of, db  # noqa: F401

P, C, G = "ses_parent", "ses_child", "ses_grand"
SH_P, SH_C = "sh_parent", "sh_child"


def tool(
    call_id: str,
    name: str,
    tool_input: dict[str, Any],
    metadata: dict[str, Any],
    at: int,
    text: str = "",
) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": name,
        "executed": False,
        "state": {
            "status": "completed",
            "input": tool_input,
            "content": [{"type": "text", "text": text}],
            "metadata": metadata,
        },
        "time": {"created": at, "ran": at + 1, "completed": at + 20},
    }


def subagent_call(call_id: str, child: str, description: str, at: int) -> dict[str, Any]:
    prompt = {"agent": "general", "description": description, "prompt": "go"}
    meta = {"sessionID": child, "status": "running", "truncated": False}
    return tool(
        call_id, "subagent", prompt, meta, at, f"The subagent is working (sessionID: {child})"
    )


def background_call(call_id: str, shell_id: str, command: str, at: int) -> dict[str, Any]:
    args = {"command": command, "description": "a job", "background": True}
    meta = {"status": "running", "truncated": False, "shellID": shell_id, "pid": 7}
    return tool(
        call_id, "shell", args, meta, at, f"Command moved to the background (shell ID: {shell_id})."
    )


def foreground_call(call_id: str, command: str, at: int) -> dict[str, Any]:
    meta = {"status": "completed", "truncated": False, "exit": 0}
    return tool(call_id, "shell", {"command": command}, meta, at, "out\n")


def subagent_result(db: Db, sid: str, mid: str, at: int, child: str, state: str) -> None:
    text = (
        f'<background-result kind="subagent" sessionID="{child}" state="{state}"'
        f' description="child task">\nchild done\n</background-result>'
    )
    meta = {"source": "subagent", "childID": child, "agent": "General", "state": "completed"}
    db.message(sid, mid, "synthetic", {"metadata": meta, "text": text}, at)


def shell_result(
    db: Db, sid: str, mid: str, at: int, shell_id: str, state: str, exit_code: int, out: str
) -> None:
    text = (
        f'<background-result kind="shell" id="{shell_id}" state="{state}"'
        f' command="sleep 8; echo x">\n{out}\n\n</background-result>'
    )
    meta = {
        "source": "shell",
        "shellID": shell_id,
        "jobID": shell_id,
        "state": state,
        "truncated": False,
        "exit": exit_code,
    }
    db.message(sid, mid, "synthetic", {"metadata": meta, "text": text}, at)


def family(db: Db, *, child_busy: bool = False, grandchild: bool = True) -> None:
    """The parent asks for a child, and the child for a grandchild; both ask for background shells."""
    db.job_table()
    db.session(P, title="ok", updated=T0, idle=T0 + 2200)
    db.message(P, "p-u", "user", {"text": "SUB: delegate", "files": []}, T0 + 100)
    db.message(P, "p-a", "assistant", {"content": []}, T0 + 1000)
    db.part(P, "p-a", 0, "tool", subagent_call("call_hv2", C, "child task", T0 + 1100), T0 + 1100)
    db.part(
        P,
        "p-a",
        1,
        "tool",
        background_call("call_hv3", SH_P, "sleep 12; echo parent-bg", T0 + 1200),
        T0 + 1200,
    )
    db.message(P, "p-i", "idle", {"outcome": "succeeded"}, T0 + 2200)
    db.session(
        C,
        title="child task",
        parent=P,
        agent="general",
        updated=T0 + 1500,
        busy=T0 + 1500,
        idle=None if child_busy else T0 + 9000,
    )
    db.message(C, "c-a", "assistant", {"content": []}, T0 + 1600)
    db.part(
        C,
        "c-a",
        0,
        "tool",
        background_call("call_hv4", SH_C, "sleep 8; echo child-bg", T0 + 1650),
        T0 + 1650,
    )
    db.part(
        C,
        "c-a",
        1,
        "tool",
        foreground_call("call_hv5", "sleep 3; echo child-fg1", T0 + 1700),
        T0 + 4700,
    )
    if grandchild:
        db.part(
            C,
            "c-a",
            2,
            "tool",
            subagent_call("call_hv9", G, "grandchild task", T0 + 4800),
            T0 + 4800,
        )
        db.session(
            G, title="grandchild task", parent=C, agent="general", updated=T0 + 4900, idle=T0 + 4950
        )
        db.message(G, "g-a", "assistant", {"content": []}, T0 + 4900)
        db.part(G, "g-a", 0, "text", {"text": "grandchild done"}, T0 + 4910)


def subagents(db: Db, sid: str = P) -> list[dict[str, Any]] | None:
    return adapter_of(db).subagents(f"{db.path}/{sid}", sid)


def jobs(db: Db, sid: str = P) -> list[dict[str, Any]] | None:
    return adapter_of(db).background_jobs(f"{db.path}/{sid}", sid)


def by_id(rows: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in rows or []}


def test_a_running_subagent_has_the_type_the_call_and_the_last_step(db):
    family(db, child_busy=True, grandchild=False)
    db.job(C, P, "subagent", child=C, title="child task")
    [row] = subagents(db)
    assert row == {
        "id": C,
        "toolUseId": "call_hv2",
        "type": "general",
        "description": "child task",
        "background": True,
        "state": "running",
        "lastStep": "shell(sleep 3; echo child-fg1)",
        "startedAt": (T0 + 1500) / 1000,
        "endedAt": None,
        "lastAt": (T0 + 4700) / 1000,
        "parentId": None,
        "depth": 1,
    }


def test_a_grandchild_is_listed_under_its_child(db):
    family(db, child_busy=True)
    found = by_id(subagents(db))
    assert list(found) == [C, G]
    assert (found[G]["parentId"], found[G]["depth"], found[G]["toolUseId"]) == (C, 2, "call_hv9")
    assert (found[C]["parentId"], found[C]["depth"]) == (None, 1)
    assert found[G]["lastStep"] == "grandchild done"


def test_a_subagent_whose_last_result_is_completed_is_done_at_that_message(db):
    family(db, grandchild=False)
    subagent_result(db, P, "p-r1", T0 + 5000, C, "running")
    subagent_result(db, P, "p-r2", T0 + 9100, C, "completed")
    [row] = subagents(db)
    assert (row["state"], row["endedAt"]) == ("done", (T0 + 9100) / 1000)


def test_a_result_that_says_running_while_the_child_work_runs_is_running(db):
    family(db, grandchild=False)
    db.job(SH_C, C, "shell", title="sleep 8; echo child-bg")
    subagent_result(db, P, "p-r1", T0 + 5000, C, "running")
    [row] = subagents(db)
    assert (row["state"], row["endedAt"]) == ("running", None)


def test_a_result_that_says_running_with_no_work_left_is_ended_not_done(db):
    family(db, grandchild=False)
    subagent_result(db, P, "p-r1", T0 + 5000, C, "running")
    [row] = subagents(db)
    assert row["state"] == "ended"


def test_a_state_the_reader_does_not_know_and_no_result_are_ended(db):
    family(db, grandchild=False)
    assert subagents(db)[0]["state"] == "ended"
    subagent_result(db, P, "p-r1", T0 + 5000, C, "cancelled")
    assert subagents(db)[0]["state"] == "ended"


def test_a_busy_child_with_no_job_row_is_running(db):
    family(db, child_busy=True, grandchild=False)
    assert subagents(db)[0]["state"] == "running"


def test_a_child_with_no_call_part_takes_its_title_and_has_no_tool_use(db):
    family(db, grandchild=False)
    db.db.execute("delete from session_part where session_id = ?", (P,))
    [row] = subagents(db)
    assert (row["description"], row["toolUseId"]) == ("child task", None)


def test_a_session_with_no_child_has_an_empty_list(db):
    db.session(P)
    assert subagents(db) == []
    assert jobs(db) == []


def test_the_jobs_of_a_session_run_while_their_job_row_stands(db):
    family(db, child_busy=True, grandchild=False)
    db.job(SH_P, P, "shell", title="sleep 12; echo parent-bg")
    [own, theirs] = jobs(db)
    assert own == {
        "id": SH_P,
        "toolUseId": "call_hv3",
        "kind": "bash",
        "label": "a job",
        "command": "sleep 12; echo parent-bg",
        "how": "asked",
        "state": "running",
        "exitCode": None,
        "output": None,
        "startedAt": (T0 + 1200) / 1000,
        "endedAt": None,
        "subagentId": None,
        "subagentLabel": None,
    }
    assert (theirs["id"], theirs["subagentId"], theirs["subagentLabel"]) == (SH_C, C, "child task")
    assert theirs["state"] == "ended"


def test_a_job_whose_result_exits_zero_is_done_with_its_output(db):
    family(db, grandchild=False)
    shell_result(db, P, "p-r", T0 + 7000, SH_P, "completed", 0, "parent-bg")
    own = by_id(jobs(db))[SH_P]
    assert (own["state"], own["exitCode"], own["output"]) == ("done", 0, "parent-bg")
    assert own["endedAt"] == (T0 + 7000) / 1000


def test_a_job_whose_result_exits_non_zero_is_failed(db):
    family(db, grandchild=False)
    shell_result(db, P, "p-r", T0 + 7000, SH_P, "completed", 3, "boom")
    own = by_id(jobs(db))[SH_P]
    assert (own["state"], own["exitCode"], own["output"]) == ("failed", 3, "boom")


def test_a_job_with_no_row_and_no_result_is_ended(db):
    family(db, grandchild=False)
    own = by_id(jobs(db))[SH_P]
    assert (own["state"], own["exitCode"], own["output"], own["endedAt"]) == (
        "ended",
        None,
        None,
        None,
    )


def test_a_foreground_shell_call_is_no_job(db):
    family(db, grandchild=False)
    assert [j["id"] for j in jobs(db)] == [SH_P, SH_C]


def test_the_output_of_a_job_is_cut_to_its_tail(db):
    family(db, grandchild=False)
    shell_result(db, P, "p-r", T0 + 7000, SH_P, "completed", 0, "x" * 20_000 + "tail")
    output = by_id(jobs(db))[SH_P]["output"]
    assert len(output) == 16 * 1024 and output.endswith("tail")


def test_the_jobs_of_a_grandchild_are_named_by_it(db):
    family(db, child_busy=True)
    db.part(
        G, "g-a", 1, "tool", background_call("call_g1", "sh_grand", "sleep 1", T0 + 4920), T0 + 4920
    )
    db.job("sh_grand", G, "shell", title="sleep 1")
    found = by_id(jobs(db))
    assert (found["sh_grand"]["subagentId"], found["sh_grand"]["state"]) == (G, "running")
    assert found[SH_C]["subagentId"] == C


def test_the_jobs_and_subagents_of_a_store_with_no_job_table_show_no_running_row(db):
    family(db, child_busy=False)
    db.db.execute("drop table job")
    subagent_result(db, P, "p-r", T0 + 9100, C, "completed")
    assert [(s["id"], s["state"]) for s in subagents(db)] == [(C, "done"), (G, "ended")]
    assert {j["state"] for j in jobs(db)} == {"ended"}


def test_a_store_with_no_job_table_and_a_busy_child_still_has_the_child_running(db):
    family(db, child_busy=True, grandchild=False)
    db.db.execute("drop table job")
    assert subagents(db)[0]["state"] == "running"


def test_a_store_this_reader_does_not_know_gives_none(db):
    family(db)
    db.db.execute("drop table session_part")
    assert subagents(db) is None
    assert jobs(db) is None


def test_a_row_that_is_not_json_gives_none(db):
    family(db)
    db.db.execute("update session_part set data = 'not json'")
    assert subagents(db) is None
    assert jobs(db) is None


def test_with_no_session_to_read_the_lists_are_none(db):
    family(db)
    assert adapter_of(db).subagents(None, None) is None
    assert adapter_of(db).background_jobs(None, None) is None


def test_the_session_id_alone_finds_the_store(db):
    family(db, grandchild=False)
    assert [s["id"] for s in adapter_of(db).subagents(None, P)] == [C]


def test_the_listing_activity_of_a_parent_follows_a_child_that_writes_after_it(db):
    family(db, child_busy=True)
    db.message(C, "c-late", "assistant", {"content": []}, T0 + 8400)
    [found] = [d for d in adapter_of(db).inventory_sessions() if d.agent_session_id == P]
    assert found.last_activity_at == (T0 + 8400) / 1000


def test_the_activity_of_a_member_follows_a_grandchild_too(db):
    family(db, child_busy=True)
    db.message(G, "g-late", "assistant", {"content": []}, T0 + 8800)
    adapter = adapter_of(db)
    assert adapter.member_written_at(f"{db.path}/{P}") == (T0 + 8800) / 1000
    assert adapter.member_written_at(f"{db.path}/{C}") == (T0 + 8800) / 1000


def test_a_child_that_wrote_before_the_parent_leaves_the_parent_activity_alone(db):
    family(db, child_busy=True)
    db.message(P, "p-late", "synthetic", {"text": "x"}, T0 + 11_000)
    assert adapter_of(db).member_written_at(f"{db.path}/{P}") == (T0 + 11_000) / 1000


def test_an_idle_child_that_a_job_row_names_is_running(db):
    family(db, grandchild=False)
    db.job(C, P, "subagent", child=C, title="child task")
    assert subagents(db)[0]["state"] == "running"


def test_the_description_is_the_calls_not_the_childs_title(db):
    family(db, grandchild=False)
    db.db.execute("update session_v2 set title = 'a generated title' where id = ?", (C,))
    assert subagents(db)[0]["description"] == "child task"


def test_a_job_result_in_a_state_not_measured_is_ended_and_keeps_its_exit_code(db):
    family(db, grandchild=False)
    shell_result(db, P, "p-r", T0 + 7000, SH_P, "cancelled", 130, "")
    own = by_id(jobs(db))[SH_P]
    assert (own["state"], own["exitCode"]) == ("ended", 130)


def test_the_idle_time_of_a_child_counts_as_activity_of_its_parent(db):
    family(db, grandchild=False)
    db.settle(C, T0 + 9500)
    assert adapter_of(db).member_written_at(f"{db.path}/{P}") == (T0 + 9500) / 1000
