"""Plan progress (#573): each agent's plan, read from its records, as "3/7" and the current item.

Shapes measured 2026-11-15: claude 2.1.311 (`TaskCreate` `{subject, description}`, its result
`toolUseResult.task.{id, subject}`; `TaskUpdate` `{taskId, status}`); codex-cli 0.133.0
(`update_plan` `{plan: [{step, status}]}`); omp 18.20.0 (`todo` result `details.phases`, statuses
`pending`, `in_progress`, `completed`, `blocked`, `abandoned`). agy's `brain/<id>/task.md`
(`[ ]`, `[/]`, `[x]`) is from its prompt template: no planning-mode run was found.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import test_agy_background_jobs as aj
import test_omp_subagents as osub
from conftest import FakeAdapter, call, running_daemon

from hage.cli import _main
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def at(second: int) -> str:
    return f"2026-11-05T10:00:{second:02d}.000Z"


def write(tmp_path: Path, records: list[dict], name: str = "t.jsonl") -> str:
    path = tmp_path / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


# claude


def tool_use(call_id: str, name: str, args: dict, second: int, **more) -> dict:
    return {
        "type": "assistant",
        "timestamp": at(second),
        "message": {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}],
        },
        **more,
    }


def result(call_id: str, second: int, output: dict | None = None, error: bool = False) -> dict:
    return {
        "type": "user",
        "timestamp": at(second),
        "toolUseResult": output,
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": call_id, "content": "ok", "is_error": error}
            ],
        },
    }


def todos(call_id: str, second: int, *items: tuple[str, str]) -> list[dict]:
    args = {"todos": [{"content": c, "status": s, "activeForm": c} for c, s in items]}
    return [tool_use(call_id, "TodoWrite", args, second), result(call_id, second)]


def created(call_id: str, task_id: str, subject: str, second: int) -> list[dict]:
    return [
        tool_use(call_id, "TaskCreate", {"subject": subject, "description": subject}, second),
        result(call_id, second, {"task": {"id": task_id, "subject": subject}}),
    ]


def updated(call_id: str, task_id: str, second: int, **fields) -> list[dict]:
    return [
        tool_use(call_id, "TaskUpdate", {"taskId": task_id, **fields}, second),
        result(call_id, second, {"success": True, "taskId": task_id}),
    ]


def claude_plan(tmp_path: Path, records: list[dict]) -> dict | None:
    return ClaudeAdapter().plan(write(tmp_path, records), None)


def test_a_todowrite_snapshot_gives_done_total_and_the_item_in_progress(tmp_path):
    plan = claude_plan(
        tmp_path,
        [
            *todos("c1", 1, ("Read", "in_progress"), ("Write", "pending"), ("Test", "pending")),
            *todos("c2", 9, ("Read", "completed"), ("Write", "in_progress"), ("Test", "pending")),
        ],
    )
    assert plan == {
        "done": 1,
        "total": 3,
        "current": "Write",
        "items": [
            {"text": "Read", "status": "completed"},
            {"text": "Write", "status": "in_progress"},
            {"text": "Test", "status": "pending"},
        ],
        "at": epoch(at(9)),
    }


def test_task_create_and_update_are_replayed_and_a_deleted_task_leaves_the_plan(tmp_path):
    plan = claude_plan(
        tmp_path,
        [
            *created("c1", "1", "alpha", 1),
            *created("c2", "2", "beta", 2),
            *created("c3", "3", "gamma", 3),
            *updated("c4", "1", 4, status="completed"),
            *updated("c5", "3", 5, status="deleted"),
            *updated("c6", "2", 6, subject="beta two"),
        ],
    )
    assert (plan["done"], plan["total"], plan["current"]) == (1, 2, "beta two")
    assert plan["at"] == epoch(at(6))


def test_with_no_item_in_progress_the_current_item_is_the_first_not_done(tmp_path):
    plan = claude_plan(tmp_path, todos("c1", 1, ("A", "completed"), ("B", "pending")))
    assert plan["current"] == "B"


def test_a_plan_all_done_has_no_current_item(tmp_path):
    plan = claude_plan(tmp_path, todos("c1", 1, ("A", "completed")))
    assert (plan["done"], plan["total"], plan["current"]) == (1, 1, None)


def test_no_plan_and_an_emptied_plan_are_none_never_zero_of_zero(tmp_path):
    assert claude_plan(tmp_path, []) is None
    assert claude_plan(tmp_path, [*todos("c1", 1, ("A", "pending")), *todos("c2", 2)]) is None


def test_a_failed_call_and_a_subagent_record_do_not_change_the_plan(tmp_path):
    plan = claude_plan(
        tmp_path,
        [
            *todos("c1", 1, ("A", "pending")),
            tool_use("c2", "TodoWrite", {"todos": [{"content": "X", "status": "pending"}]}, 2),
            result("c2", 2, error=True),
            tool_use(
                "c3",
                "TodoWrite",
                {"todos": [{"content": "Sub", "status": "pending"}]},
                3,
                isSidechain=True,
            ),
            {**result("c3", 3), "isSidechain": True},
        ],
    )
    assert [i["text"] for i in plan["items"]] == ["A"]


def test_claude_with_no_transcript_yet_is_none():
    assert ClaudeAdapter().plan(None, None) is None


# codex


def update_plan(second: int, *steps: tuple[str, str]) -> dict:
    return {
        "timestamp": at(second),
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "update_plan",
            "arguments": json.dumps({"plan": [{"step": s, "status": st} for s, st in steps]}),
            "call_id": f"call_{second}",
        },
    }


def test_codex_update_plan_is_a_snapshot(tmp_path):
    path = write(
        tmp_path,
        [
            update_plan(1, ("Survey", "in_progress"), ("Build", "pending")),
            update_plan(5, ("Survey", "completed"), ("Build", "in_progress"), ("Ship", "pending")),
        ],
    )
    plan = CodexAdapter(home=str(tmp_path)).plan(path, None)
    assert (plan["done"], plan["total"], plan["current"], plan["at"]) == (
        1,
        3,
        "Build",
        epoch(at(5)),
    )


def test_codex_with_no_plan_is_none(tmp_path):
    assert CodexAdapter(home=str(tmp_path)).plan(write(tmp_path, []), None) is None


# omp


def todo_result(second: int, *phases: tuple[str, list[tuple[str, str]]], error=False) -> dict:
    return {
        "type": "message",
        "id": f"r{second}",
        "timestamp": at(second),
        "message": {
            "role": "toolResult",
            "toolCallId": f"call_{second}",
            "toolName": "todo",
            "content": [{"type": "text", "text": "ok"}],
            "isError": error,
            "details": {
                "op": "done",
                "phases": [
                    {"name": name, "tasks": [{"content": c, "status": s} for c, s in tasks]}
                    for name, tasks in phases
                ],
                "storage": "session",
            },
        },
    }


def test_omp_todo_phases_are_one_list_and_an_abandoned_task_is_not_counted(tmp_path):
    path = osub.session(
        tmp_path,
        [
            todo_result(1, ("Design", [("Read", "in_progress")])),
            todo_result(
                4,
                ("Design", [("Read", "completed"), ("Drop", "abandoned")]),
                ("Build", [("Code", "blocked"), ("Test", "pending")]),
            ),
            todo_result(6, ("Design", [("Bad", "pending")]), error=True),
        ],
    )
    plan = OmpAdapter().plan(path, None)
    assert (plan["done"], plan["total"], plan["current"], plan["at"]) == (
        1,
        3,
        "Code",
        epoch(at(4)),
    )
    assert plan["items"][1] == {"text": "Code", "status": "blocked"}


def test_omp_with_no_file_yet_is_none():
    assert OmpAdapter().plan(None, None) is None


# agy


def test_agy_task_md_is_a_checklist(tmp_path):
    path = aj.transcript(tmp_path, [])
    task = tmp_path / "brain" / aj.CID / "task.md"
    task.write_text(
        "# Task\n\n- [x] Read the code\n- [/] Write the fix\n  - [ ] Nested step\n"
        "* [ ] Ship\nNot an item [ ]\n"
    )
    plan = AgyAdapter(home=str(tmp_path)).plan(str(path), aj.CID)
    assert (plan["done"], plan["total"], plan["current"]) == (1, 4, "Write the fix")
    assert plan["at"] == task.stat().st_mtime


def test_agy_with_no_task_md_is_none(tmp_path):
    path = aj.transcript(tmp_path, [])
    assert AgyAdapter(home=str(tmp_path)).plan(str(path), aj.CID) is None
    assert AgyAdapter(home=str(tmp_path)).plan(None, None) is None


# pi


def test_pi_has_no_plan_reader():
    assert PiAdapter().plan is None


# the daemon and the CLI


def progress(done: int, total: int, at: float) -> dict:
    items = [{"text": f"step {n}", "status": "completed"} for n in range(done)] + [
        {"text": f"step {n}", "status": "pending"} for n in range(done, total)
    ]
    return {"done": done, "total": total, "current": f"step {done}", "items": items, "at": at}


async def new_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


async def listed(paths: Paths, **params) -> dict:
    return (await call(paths, "session.list", {"tempCwd": "show", **params}))["sessions"][0]


async def test_the_list_gives_the_plan_only_when_asked(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.plan_found = progress(3, 7, 10.0)
    async with running_daemon(paths, adapter):
        await new_session(paths)
        asked = await listed(paths, plan=True)
        plain = await listed(paths)
    assert asked["plan"] == {**adapter.plan_found, "stale": False}
    assert "plan" not in plain


async def test_a_plan_the_newest_turn_did_not_touch_is_stale(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.plan_found = progress(1, 2, 10.0)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        d.live[sid].turns[object()] = 20.0
        row = await listed(paths, plan=True)
        one = await call(paths, "session.plan", {"sessionId": sid})
    assert row["plan"]["stale"] is True
    assert one == {"sessionId": sid, "plan": {**adapter.plan_found, "stale": True}}


async def test_a_plan_from_before_a_finished_turn_hage_ran_is_stale(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.plan_found = progress(1, 2, 10.0)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "hello"})
        one = await call(paths, "session.plan", {"sessionId": sid})
    assert one["plan"]["stale"] is True


async def test_a_poll_reads_a_plan_again_only_when_its_transcript_changed(
    paths: Paths, tmp_path
) -> None:
    reads: list[str | None] = []

    class Counting(FakeAdapter):
        def plan(self, transcript_path, agent_session_id=None):
            reads.append(transcript_path)
            return self.plan_found

    adapter = Counting()
    adapter.plan_found = progress(1, 3, 10.0)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        d.store.set_transcript(sid, str(transcript))
        first = await listed(paths, plan=True)
        await listed(paths, plan=True)
        unchanged = len(reads)
        adapter.plan_found = progress(2, 3, 30.0)
        transcript.write_text("{}\n{}\n")
        again = await listed(paths, plan=True)
    assert unchanged == 1
    assert len(reads) == 2
    assert (first["plan"]["done"], again["plan"]["done"]) == (1, 2)


async def test_no_plan_or_no_reader_lists_none(paths: Paths) -> None:
    class NoReader(FakeAdapter):
        plan = None

    async with running_daemon(paths, NoReader()):
        sid = await new_session(paths)
        row = await listed(paths, plan=True)
        one = await call(paths, "session.plan", {"sessionId": sid})
    assert row["plan"] is None
    assert one == {"sessionId": sid, "plan": None}


async def test_hage_plan_prints_the_progress_and_each_item(daemon, paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    adapter.plan_found = {
        "done": 1,
        "total": 3,
        "current": "Write",
        "items": [
            {"text": "Read", "status": "completed"},
            {"text": "Write", "status": "in_progress"},
            {"text": "Ship", "status": "blocked"},
        ],
        "at": 10.0,
    }
    assert await _main(["--home", str(paths.home), "plan", sid]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "1/3  now: Write",
        "  [x] Read",
        "  [/] Write",
        "  [!] Ship",
    ]


async def test_hage_plan_json_prints_the_reply(daemon, paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    adapter.plan_found = progress(0, 1, 10.0)
    assert await _main(["--home", str(paths.home), "plan", sid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["plan"]["total"] == 1


async def test_hage_plan_says_when_there_is_none(daemon, paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    assert await _main(["--home", str(paths.home), "plan", sid]) == 0
    assert capsys.readouterr().out == "no plan\n"


async def test_a_session_whose_reads_fail_lists_with_none_and_is_read_again(
    paths: Paths, tmp_path
) -> None:
    """The list reads every row's plan and skills in one thread (#681); one row that fails
    must not take the others down, and its failure is not kept."""
    reads: list[str | None] = []
    broken: set[str] = set()

    class Failing(FakeAdapter):
        def plan(self, transcript_path, agent_session_id=None):
            reads.append(transcript_path)
            if transcript_path in broken:
                raise OSError("unreadable")
            return self.plan_found

        def skills(self, transcript_path, agent_session_id=None):
            if transcript_path in broken:
                raise OSError("unreadable")
            return [{"name": "tdd"}]

    adapter = Failing()
    adapter.plan_found = progress(1, 3, 10.0)
    async with running_daemon(paths, adapter) as d:
        good, bad = await new_session(paths), await new_session(paths)
        for sid in (good, bad):
            (tmp_path / sid).write_text("{}\n")
            d.store.set_transcript(sid, str(tmp_path / sid))
        broken.add(str(tmp_path / bad))
        rows = (
            await call(paths, "session.list", {"tempCwd": "show", "plan": True, "skills": True})
        )["sessions"]
        await call(paths, "session.list", {"tempCwd": "show", "plan": True})
    by_id = {r["sessionId"]: r for r in rows}
    assert (by_id[bad]["plan"], by_id[bad]["skills"]) == (None, [])
    assert by_id[good]["plan"]["done"] == 1
    assert by_id[good]["skills"] == [{"name": "tdd"}]
    assert reads.count(str(tmp_path / bad)) == 2
    assert reads.count(str(tmp_path / good)) == 1
