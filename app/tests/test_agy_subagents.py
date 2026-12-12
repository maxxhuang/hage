"""An agy conversation's subagents, read from disk (#223).

Records as agy 1.4.0 writes them (measured 2026-10-17, `/tmp/agy-sub-measure`): the parent's
`subagents/<child>.json`, the child's own transcript, the parent's messages from it, and the
child's `conversation_summaries.db` row (`status`, `not_fully_idle`, `killed`).
"""

from __future__ import annotations

import json
from pathlib import Path

from test_agy import summaries

from hage.extensions.agy.adapter import AgyAdapter

PARENT = "8070e24b-ad63-479d-9df2-477f099fd409"
CHILD = "50036534-b78e-424c-a160-04761eff6f57"
OTHER = "d2840cb6-8a7a-462b-8317-b09e8987249a"


def logs(root: Path, conversation_id: str) -> Path:
    return root / "brain" / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"


def write(path: Path, steps: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(s) + "\n" for s in steps))


def described(root: Path, child: str, role: str, state: str = "SUBAGENT_STATE_ALIVE") -> None:
    path = root / "brain" / PARENT / ".system_generated" / "subagents" / f"{child}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "conversationId": child,
                "state": state,
                "spawnStepIndex": 2,
                "subagentDescriptor": {"typeName": "self", "role": role},
            }
        )
    )


def row(
    db,
    child: str,
    status: str = "CASCADE_RUN_STATUS_RUNNING",
    busy: bool = True,
    killed: bool = False,
    preview: str = "",
    modified: str = "2026-10-17 09:00:53.265285+00:00",
) -> None:
    db.execute(
        "INSERT OR REPLACE INTO conversation_summaries (conversation_id, preview, status,"
        " not_fully_idle, killed, parent_conversation_id, agent_name, nesting_depth,"
        " workspace_uris, last_modified_time, last_user_input_time)"
        " VALUES (?, ?, ?, ?, ?, ?, 'self', 1, '[]', ?, '0001-01-01 00:00:00+00:00')",
        (child, preview, status, busy, killed, PARENT, modified),
    )


def asked(
    at: str, prompt: str = "Run the shell command 'sleep 40' and then reply 'A done'."
) -> dict:
    return {
        "step_index": 0,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": at,
        "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp={at} sender="
        f"{PARENT} priority=MESSAGE_PRIORITY_HIGH content={prompt}\n"
        "</SYSTEM_MESSAGE>",
    }


def called(index: int, at: str, name: str, summary: str | None, **args: str) -> dict:
    encoded = {k: json.dumps(v) for k, v in args.items()}
    if summary:
        encoded["toolSummary"] = json.dumps(summary)
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "created_at": at,
        "tool_calls": [{"name": name, "args": encoded}],
    }


def running(index: int, at: str) -> dict:
    """A background command's step: it stays RUNNING after the command ends (measured)."""
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "GENERIC",
        "status": "RUNNING",
        "created_at": at,
        "content": "Tool is running as a background task",
    }


def answered(index: int, at: str, text: str) -> dict:
    return {
        "step_index": index,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "created_at": at,
        "content": text,
    }


def told(at: str, content: str) -> dict:
    return {
        "step_index": 8,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": at,
        "content": f"<SYSTEM_MESSAGE>\n{content}\n</SYSTEM_MESSAGE>",
    }


def reported(child: str, at: str) -> dict:
    return told(
        at, f"[Message] timestamp={at} sender={child} priority=MESSAGE_PRIORITY_HIGH content=A done"
    )


def sleeper(root: Path) -> None:
    write(
        logs(root, CHILD),
        [
            asked("2026-10-17T09:00:04Z"),
            called(
                1, "2026-10-17T09:00:04Z", "run_command", "Run sleep 40", CommandLine="sleep 40"
            ),
            running(2, "2026-10-17T09:00:08Z"),
            called(5, "2026-10-17T09:00:51Z", "send_message", None, Message="A done"),
            answered(7, "2026-10-17T09:00:51Z", "A done"),
        ],
    )


def found(root: Path) -> list[dict]:
    return AgyAdapter(home=str(root)).subagents(None, PARENT)


def test_a_working_child_is_running_with_its_role_and_last_step(tmp_path):
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Subagent A")
    write(
        logs(tmp_path, CHILD),
        [
            asked("2026-10-17T09:00:04Z"),
            called(
                1, "2026-10-17T09:00:04Z", "run_command", "Run sleep 40", CommandLine="sleep 40"
            ),
        ],
    )
    row(db, CHILD)
    [sub] = found(tmp_path)
    assert sub == {
        "id": CHILD,
        "toolUseId": None,
        "type": "self",
        "description": "Subagent A",
        "background": True,
        "state": "running",
        "lastStep": "Run sleep 40",
        "startedAt": 1792227604.0,
        "endedAt": None,
        "lastAt": 1792227604.0,
        "parentId": None,
        "depth": 1,
    }


def test_a_child_that_reported_and_went_idle_is_done(tmp_path):
    """Its `send_message` is the hand-back, not its last step."""
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Subagent A")
    sleeper(tmp_path)
    write(logs(tmp_path, PARENT), [reported(CHILD, "2026-10-17T09:00:51Z")])
    row(db, CHILD, "CASCADE_RUN_STATUS_IDLE", busy=False)
    [sub] = found(tmp_path)
    assert (sub["state"], sub["lastStep"]) == ("done", "Run sleep 40")
    assert sub["endedAt"] - sub["startedAt"] == 47


def test_agys_gone_idle_notice_ends_a_child_that_sent_nothing(tmp_path):
    """The row can come about 12 s after the child's first step: the notice is enough."""
    summaries(tmp_path)
    described(tmp_path, OTHER, "Subagent B")
    write(
        logs(tmp_path, OTHER),
        [
            asked("2026-10-17T09:00:04Z", "Reply 'B done'."),
            answered(1, "2026-10-17T09:00:10Z", "B done"),
        ],
    )
    write(
        logs(tmp_path, PARENT),
        [
            told(
                "2026-10-17T09:00:10Z",
                f"[Message] timestamp=2026-10-17T09:00:10Z sender=system "
                f"content=Subagent {OTHER} has gone idle. This was the subagent's most recent "
                "response: B done",
            )
        ],
    )
    [sub] = found(tmp_path)
    assert (sub["state"], sub["lastStep"], sub["endedAt"]) == ("done", "B done", 1792227610.0)


def test_an_idle_child_with_no_report_ended_without_finishing(tmp_path):
    """The agy process ended mid-run; the next agy start cleared `not_fully_idle`."""
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Sleeper Agent")
    write(
        logs(tmp_path, CHILD),
        [
            asked("2026-10-17T09:01:47Z"),
            called(
                1, "2026-10-17T09:01:47Z", "run_command", "Sleep command", CommandLine="sleep 90"
            ),
            running(2, "2026-10-17T09:01:51Z"),
            answered(3, "2026-10-17T09:02:01Z", "I am running `sleep 90` and will reply."),
        ],
    )
    row(db, CHILD, "CASCADE_RUN_STATUS_IDLE", busy=True)
    assert found(tmp_path)[0]["state"] == "running"
    row(db, CHILD, "CASCADE_RUN_STATUS_IDLE", busy=False)
    assert found(tmp_path)[0]["state"] == "ended"


def test_an_early_progress_report_does_not_make_a_later_end_done(tmp_path):
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Subagent A")
    write(
        logs(tmp_path, CHILD),
        [
            asked("2026-10-17T09:00:04Z"),
            called(1, "2026-10-17T09:00:05Z", "send_message", None, Message="started"),
            called(2, "2026-10-17T09:00:06Z", "run_command", "Run it", CommandLine="sleep 900"),
            answered(3, "2026-10-17T09:15:06Z", "Still running."),
        ],
    )
    write(logs(tmp_path, PARENT), [reported(CHILD, "2026-10-17T09:00:05Z")])
    row(db, CHILD, "CASCADE_RUN_STATUS_IDLE", busy=False)
    assert found(tmp_path)[0]["state"] == "ended"


def test_a_child_its_parent_killed_is_stopped(tmp_path):
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Doomed", "SUBAGENT_STATE_KILLED")
    write(logs(tmp_path, CHILD), [asked("2026-10-17T09:03:00Z")])
    row(
        db,
        CHILD,
        "CASCADE_RUN_STATUS_IDLE",
        busy=False,
        killed=True,
        modified="2026-10-17 09:03:13.300000+00:00",
    )
    [sub] = found(tmp_path)
    assert (sub["state"], sub["endedAt"]) == ("stopped", 1792227793.3)


def test_an_error_as_the_last_step_is_failed(tmp_path):
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Subagent A")
    write(
        logs(tmp_path, CHILD),
        [
            asked("2026-10-17T09:00:04Z"),
            {
                "step_index": 1,
                "source": "SYSTEM",
                "type": "ERROR_MESSAGE",
                "status": "DONE",
                "created_at": "2026-10-17T09:00:05Z",
                "error": "quota",
            },
        ],
    )
    row(db, CHILD, "CASCADE_RUN_STATUS_IDLE", busy=False)
    assert found(tmp_path)[0]["state"] == "failed"


def test_older_agy_has_only_the_db_row_named_by_its_preview(tmp_path):
    db = summaries(tmp_path)
    sleeper(tmp_path)
    row(
        db,
        CHILD,
        "CASCADE_RUN_STATUS_IDLE",
        busy=False,
        preview="You are responsible for the benchmark.\nMore",
    )
    write(logs(tmp_path, PARENT), [reported(CHILD, "2026-10-17T09:00:51Z")])
    [sub] = found(tmp_path)
    assert (sub["description"], sub["state"]) == ("You are responsible for the benchmark.", "done")


def test_no_children_and_no_id(tmp_path):
    summaries(tmp_path)
    assert found(tmp_path) == []
    adapter = AgyAdapter(home=str(tmp_path))
    assert adapter.subagents(None, None) is None
    assert adapter.subagents(str(logs(tmp_path, PARENT)), None) == []


def enumerated(root: Path) -> list[str]:
    return [d.agent_session_id for d in AgyAdapter(home=str(root)).enumerate_sessions(None)]


def test_a_child_is_no_session_from_its_first_step(tmp_path):
    """agy 1.4.0: the db row comes ~12 s late; step 0 is the parent's message at once."""
    summaries(tmp_path)
    write(logs(tmp_path, PARENT), [answered(0, "2026-10-17T09:00:00Z", "started")])
    sleeper(tmp_path)
    assert enumerated(tmp_path) == [PARENT]
    files = AgyAdapter(home=str(tmp_path)).files
    assert files.owns(str(logs(tmp_path, PARENT)))
    assert not files.owns(str(logs(tmp_path, CHILD)))


def test_an_older_child_is_known_by_its_db_row(tmp_path):
    """Older agy starts a child with `USER_INPUT`: only the row says it has a parent."""
    db = summaries(tmp_path)
    write(logs(tmp_path, PARENT), [answered(0, "2026-10-17T09:00:00Z", "started")])
    write(
        logs(tmp_path, CHILD),
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-09-21T04:08:42Z",
                "content": "<USER_REQUEST>\nRun the benchmark.\n</USER_REQUEST>",
            }
        ],
    )
    assert sorted(enumerated(tmp_path)) == sorted([PARENT, CHILD])
    row(db, CHILD)
    assert enumerated(tmp_path) == [PARENT]


def test_a_childs_own_child_is_listed_under_it(tmp_path):
    """agy 1.4.2 (measured 2026-10-19, #253): the depth-2 conversation is a sibling folder in
    `brain/`; its parent's `subagents/<child>.json` and its db row (`nesting_depth` 2) link it."""
    db = summaries(tmp_path)
    described(tmp_path, CHILD, "Depth 1")
    sleeper(tmp_path)
    row(db, CHILD)
    grandchild = tmp_path / "brain" / CHILD / ".system_generated" / "subagents" / f"{OTHER}.json"
    grandchild.parent.mkdir(parents=True, exist_ok=True)
    grandchild.write_text(
        json.dumps(
            {
                "conversationId": OTHER,
                "state": "SUBAGENT_STATE_ALIVE",
                "subagentDescriptor": {"typeName": "self", "role": "Depth 2"},
            }
        )
    )
    write(logs(tmp_path, OTHER), [asked("2026-10-17T09:00:10Z")])
    db.execute("UPDATE conversation_summaries SET nesting_depth = 1")
    row(db, OTHER)
    db.execute(
        "UPDATE conversation_summaries SET parent_conversation_id = ?, nesting_depth = 2"
        " WHERE conversation_id = ?",
        (CHILD, OTHER),
    )
    db.commit()
    subs = found(tmp_path)
    assert [(s["description"], s["parentId"], s["depth"]) for s in subs] == [
        ("Depth 1", None, 1),
        ("Depth 2", CHILD, 2),
    ]
