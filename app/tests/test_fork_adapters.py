"""The pure parts of each agent's fork: where claude cuts, and how omp's fork is checked."""

from __future__ import annotations

import json
from pathlib import Path

from hage.extensions.claude.adapter import fork_point
from hage.extensions.omp.fork import omp_parent


def jsonl(path: Path, *records: dict) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def assistant(message_id: str, stop: str | None) -> dict:
    return {
        "type": "assistant",
        "uuid": f"u-{message_id}",
        "message": {
            "id": message_id,
            "role": "assistant",
            "stop_reason": stop,
            "content": [{"type": "text", "text": "..."}],
        },
    }


def test_claude_cuts_a_busy_parent_at_its_last_complete_turn(tmp_path: Path):
    path = jsonl(
        tmp_path / "s.jsonl",
        {"type": "user", "message": {"role": "user", "content": "one"}},
        assistant("msg_1", "end_turn"),
        {"type": "user", "message": {"role": "user", "content": "two"}},
        assistant("msg_2", "tool_use"),
    )
    assert fork_point(path) == "msg_1"


def test_claude_has_no_fork_point_before_a_complete_turn(tmp_path: Path):
    path = jsonl(
        tmp_path / "s.jsonl",
        {"type": "user", "message": {"role": "user", "content": "one"}},
        assistant("msg_1", "tool_use"),
    )
    assert fork_point(path) is None


def test_omp_names_the_parent_of_a_fork_in_its_header(tmp_path: Path):
    fork = jsonl(
        tmp_path / "fork.jsonl", {"type": "session", "id": "f1", "cwd": "/w", "parentSession": "p1"}
    )
    blank = jsonl(tmp_path / "blank.jsonl", {"type": "session", "id": "b1", "cwd": "/w"})
    assert omp_parent(fork) == "p1"
    assert omp_parent(blank) is None


def omp_message(entry_id: str, role: str, stop: str | None = None) -> dict:
    message = {"role": role, "content": [{"type": "text", "text": entry_id}]}
    if stop:
        message["stopReason"] = stop
    return {"type": "message", "id": entry_id, "parentId": None, "message": message}


def test_omp_copy_of_a_busy_parent_keeps_the_turns_before_the_open_one(tmp_path: Path):
    from hage.adapters.pi_family import omp_identity
    from hage.extensions.omp.fork import omp_fork_copy

    title = {"type": "title", "v": 1, "title": "Parent", "pad": " " * 40}
    header = {
        "type": "session",
        "version": 3,
        "id": "p1",
        "timestamp": "t0",
        "cwd": "/w",
        "providerPromptCacheKey": "k1",
    }
    parent = jsonl(
        tmp_path / "2026-10-11T06-00-00-000Z_p1.jsonl",
        title,
        header,
        omp_message("u1", "user"),
        omp_message("a1", "assistant", "toolUse"),
        omp_message("a2", "assistant", "stop"),
        omp_message("u2", "user"),
        omp_message("a3", "assistant", "toolUse"),
    )
    (tmp_path / "2026-10-11T06-00-00-000Z_p1").mkdir()
    (tmp_path / "2026-10-11T06-00-00-000Z_p1" / "out.txt").write_text("artifact")

    copy = omp_fork_copy(parent, "f1", "2026-10-11T07:08:09.010Z")

    assert Path(copy).name == "2026-10-11T07-08-09-010Z_f1.jsonl"
    records = [json.loads(line) for line in Path(copy).read_text().splitlines()]
    assert records[0] == title
    assert records[1] == {
        **header,
        "id": "f1",
        "timestamp": "2026-10-11T07:08:09.010Z",
        "parentSession": "p1",
        "providerPromptCacheKey": "k1",
    }
    assert [r["id"] for r in records[2:]] == ["u1", "a1", "a2"]
    assert omp_identity(copy) == ("f1", "/w")
    assert (Path(copy).with_suffix("") / "out.txt").read_text() == "artifact"


def test_omp_copy_needs_one_complete_turn(tmp_path: Path):
    import pytest

    from hage.extensions.omp.fork import omp_fork_copy

    parent = jsonl(
        tmp_path / "x_p1.jsonl",
        {"type": "session", "version": 3, "id": "p1", "timestamp": "t0", "cwd": "/w"},
        omp_message("u1", "user"),
        omp_message("a1", "assistant", "toolUse"),
    )
    with pytest.raises(ValueError, match="no complete turn"):
        omp_fork_copy(parent, "f1", "2026-10-11T07:08:09.010Z")


def cron_create(tool_id: str) -> dict:
    return {
        "type": "assistant",
        "uuid": f"a-{tool_id}",
        "message": {
            "id": f"msg_{tool_id}",
            "role": "assistant",
            "stop_reason": "tool_use",
            "content": [
                {
                    "type": "tool_use",
                    "id": tool_id,
                    "name": "CronCreate",
                    "input": {"cron": "* * * * *", "prompt": "PING", "recurring": True},
                }
            ],
        },
    }


def tool_result(tool_id: str, result: dict) -> dict:
    return {
        "type": "user",
        "uuid": f"r-{tool_id}",
        "parentUuid": f"a-{tool_id}",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "Scheduled"}],
        },
        "toolUseResult": result,
    }


def test_a_claude_fork_loses_what_rebuilds_its_parents_session_crons(tmp_path: Path):
    from hage.extensions.claude.adapter import drop_session_crons

    session_only = {"id": "0e6ed837", "recurring": True, "durable": False}
    durable = {"id": "d1", "recurring": True, "durable": True}
    other = {
        "type": "user",
        "uuid": "r-bash",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t-bash", "content": "ok"}],
        },
        "toolUseResult": {"stdout": "ok"},
    }
    carry = {
        "type": "attachment",
        "uuid": "c1",
        "attachment": {
            "type": "session_cron_carry",
            "tasks": [{"id": "0e6ed837", "cron": "* * * * *"}],
        },
    }
    path = jsonl(
        tmp_path / "fork.jsonl",
        cron_create("t1"),
        tool_result("t1", session_only),
        cron_create("t2"),
        tool_result("t2", durable),
        other,
        carry,
    )

    assert drop_session_crons(path) == 2
    records = [json.loads(line) for line in Path(path).read_text().splitlines()]
    assert "toolUseResult" not in records[1]
    assert records[1]["message"] == tool_result("t1", session_only)["message"]
    assert records[1]["parentUuid"] == "a-t1"
    assert records[3]["toolUseResult"] == durable
    assert records[4]["toolUseResult"] == {"stdout": "ok"}
    assert records[5]["attachment"]["tasks"] == []


def test_a_claude_fork_with_no_cron_is_not_rewritten(tmp_path: Path):
    from hage.extensions.claude.adapter import drop_session_crons

    path = jsonl(
        tmp_path / "fork.jsonl",
        {"type": "user", "message": {"role": "user", "content": "one"}},
        assistant("msg_1", "end_turn"),
    )
    before = Path(path).stat().st_mtime_ns
    assert drop_session_crons(path) == 0
    assert Path(path).stat().st_mtime_ns == before
