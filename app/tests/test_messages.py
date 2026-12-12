"""Seam: normalized updates become the typed messages of the message feed."""

from __future__ import annotations

from hage.adapters.pi_family import omp_updates
from hage.extensions.agy.transcripts import agy_updates
from hage.extensions.claude.transcripts import claude_updates
from hage.feed import messages_of


def at(offset, updates, stamp=None):
    meta = {"offset": offset, **({"timestamp": stamp} if stamp else {})}
    return [{**u, "_meta": {**(u.get("_meta") or {}), **meta}} for u in updates]


def test_one_record_gives_text_tool_and_result_messages_with_ref_and_cwd():
    updates = [
        *at(
            0,
            claude_updates(
                {
                    "type": "user",
                    "promptSource": "sdk",
                    "cwd": "/w",
                    "message": {"role": "user", "content": "Write the plan"},
                }
            ),
            5.0,
        ),
        *at(
            100,
            claude_updates(
                {
                    "type": "assistant",
                    "cwd": "/w/sub",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "thinking", "thinking": "hmm"},
                            {"type": "text", "text": "I write it."},
                            {"type": "text", "text": "Now."},
                            {
                                "type": "tool_use",
                                "id": "t1",
                                "name": "Write",
                                "input": {"file_path": "docs/plan.md", "content": "x"},
                            },
                        ],
                    },
                }
            ),
        ),
        *at(
            200,
            claude_updates(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}],
                    },
                }
            ),
        ),
    ]
    assert messages_of(updates, turns=[0], cwd="/home") == [
        {
            "type": "text",
            "role": "user",
            "text": "Write the plan",
            "said": "human",
            "cwd": "/w",
            "ref": {"turn": 0, "offset": 0},
            "at": 5.0,
        },
        {
            "type": "text",
            "role": "agent",
            "text": "I write it.\nNow.",
            "said": None,
            "cwd": "/w/sub",
            "ref": {"turn": 0, "offset": 100},
            "at": None,
        },
        {
            "type": "tool",
            "toolCallId": "t1",
            "name": "Write",
            "input": {"file_path": "docs/plan.md", "content": "x"},
            "effect": "write",
            "write": "whole",
            "paths": ["/w/sub/docs/plan.md"],
            "cwd": "/w/sub",
            "ref": {"turn": 0, "offset": 100},
            "at": None,
        },
        {
            "type": "result",
            "toolCallId": "t1",
            "text": "ok",
            "failed": False,
            "truncated": False,
            "cwd": "/home",
            "ref": {"turn": 0, "offset": 200},
            "at": None,
        },
    ]


def test_each_message_belongs_to_the_turn_it_falls_in():
    updates = [
        *at(
            5,
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "before"}],
                    },
                }
            ),
        ),
        *at(
            50,
            omp_updates(
                {
                    "type": "message",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": "in 2"}]},
                }
            ),
        ),
    ]
    refs = [m["ref"] for m in messages_of(updates, turns=[10, 40], cwd="/w")]
    assert refs == [{"turn": None, "offset": 5}, {"turn": 40, "offset": 50}]


def test_thinking_titles_compaction_and_turn_marks_are_left_out():
    updates = [
        *at(0, omp_updates({"type": "title", "title": "A title"})),
        *at(10, omp_updates({"type": "compaction", "summary": "the summary"})),
        *at(
            20,
            omp_updates(
                {
                    "type": "custom",
                    "customType": "tool_execution_start",
                    "data": {"toolCallId": "c1", "toolName": "bash"},
                }
            ),
        ),
        *at(
            30,
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "stopReason": "stop",
                        "content": [{"type": "thinking", "thinking": "hmm"}],
                    },
                }
            ),
        ),
    ]
    assert messages_of(updates, turns=[], cwd="/w") == []


def test_a_failed_and_cut_result_says_so():
    long = "x" * (70 * 1024)
    updates = at(
        0,
        omp_updates(
            {
                "type": "message",
                "message": {
                    "role": "toolResult",
                    "toolCallId": "c1",
                    "toolName": "bash",
                    "isError": True,
                    "content": [{"type": "text", "text": long}],
                },
            }
        ),
    )
    [result] = messages_of(updates, turns=[], cwd="/w")
    assert result["failed"] is True and result["truncated"] is True
    assert len(result["text"]) == 64 * 1024


def test_agy_file_uris_and_absolute_paths_stay_absolute():
    updates = at(
        0,
        agy_updates(
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "tool_calls": [
                    {"name": "write_to_file", "args": {"TargetFile": '"file:///w/a%20b.md"'}},
                    {"name": "write_to_file", "args": {"TargetFile": '"/w/../w/c.md"'}},
                ],
            }
        ),
    )
    tools = messages_of(updates, turns=[], cwd="/elsewhere")
    assert [t["paths"] for t in tools] == [["/w/a b.md"], ["/w/c.md"]]
    assert all(t["cwd"] == "/elsewhere" for t in tools)


def test_a_tool_that_is_not_a_write_has_no_paths():
    updates = at(
        0,
        claude_updates(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "Read",
                            "input": {"file_path": "/w/a.py"},
                        }
                    ],
                },
            }
        ),
    )
    [tool] = messages_of(updates, turns=[], cwd="/w")
    assert tool["effect"] == "read" and tool["paths"] == [] and tool["write"] is None
