"""Provenance, turn ends and record offsets in the normalized stream (#94).

The values are #93's; the per-agent records were measured in #90
(`docs/research/turn-boundaries-per-agent.md`).
"""

from __future__ import annotations

import json

import pytest
from conftest import builtin

from hage.adapters.pi_family import omp_updates
from hage.adapters.transcripts import read_delta, read_tail
from hage.extensions.agy.transcripts import agy_updates
from hage.extensions.claude.adapter import ClaudeAdapter, ClaudeClient
from hage.extensions.claude.transcripts import claude_updates
from hage.inference import render

_first_user_message = builtin("prose")._first_user_message


def provenance(updates: list[dict]) -> list[str | None]:
    return [u.get("provenance") for u in updates if u["sessionUpdate"] == "user_message_chunk"]


def ends(updates: list[dict]) -> list[dict]:
    return [u for u in updates if u["sessionUpdate"] == "turn_end"]


def claude_user(text, **fields):
    return {"type": "user", **fields, "message": {"role": "user", "content": text}}


# -- claude: who wrote a user record --------------------------------------------


@pytest.mark.parametrize(
    "record,expected",
    [
        (claude_user("fix it", origin={"kind": "human"}, promptSource="typed"), "human"),
        # `-p` runs carry no origin.
        (claude_user("fix it", promptSource="sdk"), "human"),
        (
            claude_user(
                "<command-message>wayfinder</command-message>\n<command-name>/wayfinder"
                "</command-name>"
            ),
            "skill",
        ),
        # A `/loop` wakeup before 2.1.285: only `queuePriority` tells it from a typed command.
        (claude_user("<command-message>pd</command-message>", queuePriority="later"), "scheduled"),
        (
            claude_user(
                "<command-message>pd</command-message>",
                queuePriority="later",
                turnOrigin="scheduled",
            ),
            "scheduled",
        ),
        (claude_user("Base directory for this skill: /x", isMeta=True), "injected"),
        (
            claude_user(
                "<task-notification>done</task-notification>",
                origin={"kind": "task-notification"},
                promptSource="system",
            ),
            "follow-up",
        ),
        (claude_user("handback", origin={"kind": "peer"}, isMeta=True), "follow-up"),
        (claude_user("Another Claude session sent a message:\n<teammate-message>x"), "follow-up"),
        (claude_user('<teammate-message teammate_id="a">do x', agentName="a"), "subagent"),
        (claude_user("explore the repo", isSidechain=True, agentId="a1"), "subagent"),
        (claude_user("<command-name>/clear</command-name>\n<command-message>clear"), "skill"),
        (
            claude_user("<command-name>/context</command-name>\n<command-message>context"),
            "injected",
        ),
        (
            claude_user(
                "<command-message>context</command-message>\n<command-name>/context</command-name>",
                origin={"kind": "human"},
            ),
            "injected",
        ),
        (claude_user("<local-command-stdout>ok</local-command-stdout>"), "injected"),
        # Old records put harness text before the human's words, with no mark.
        (claude_user("<system-reminder>x</system-reminder>\nwhy is it slow?"), "unknown"),
        (claude_user("Reply with exactly: OK"), "unknown"),
    ],
)
def test_a_claude_user_record_says_who_wrote_it(record, expected):
    assert provenance(claude_updates(record)) == [expected]


def test_a_claude_interrupt_marker_ends_the_turn_and_is_not_the_human_speaking():
    record = claude_user(
        [{"type": "text", "text": "[Request interrupted by user]"}], interruptedMessageId="msg_1"
    )
    updates = claude_updates(record)
    assert provenance(updates) == ["injected"]
    assert ends(updates) == [{"sessionUpdate": "turn_end", "reason": "interrupted"}]


def test_a_claude_end_turn_ends_the_turn_after_the_records_content():
    """claude splits one API message into one record per block, each with the same
    `stop_reason`: the message id lets the turn scan count them as one end."""
    record = {
        "type": "assistant",
        "message": {
            "id": "msg_9",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "done"}],
        },
    }
    updates = claude_updates(record)
    assert [u["sessionUpdate"] for u in updates] == ["agent_message_chunk", "turn_end"]
    assert updates[-1] == {
        "sessionUpdate": "turn_end",
        "reason": "completed",
        "stopReason": "end_turn",
        "messageId": "msg_9",
    }


def test_a_claude_tool_use_stop_is_not_a_turn_end():
    record = {
        "type": "assistant",
        "message": {
            "id": "m",
            "stop_reason": "tool_use",
            "content": [
                {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "ls"}}
            ],
        },
    }
    assert ends(claude_updates(record)) == []


def test_a_claude_steer_is_read_from_its_queued_command_attachment():
    """The full text of a message typed during a turn is only here."""
    steer = {
        "type": "attachment",
        "attachment": {
            "type": "queued_command",
            "prompt": "also check the logs",
            "commandMode": "prompt",
            "origin": {"kind": "human"},
        },
    }
    assert claude_updates(steer) == [
        {
            "sessionUpdate": "user_message_chunk",
            "provenance": "steering",
            "content": {"type": "text", "text": "also check the logs"},
        }
    ]
    as_blocks = {
        "type": "attachment",
        "attachment": {
            **steer["attachment"],
            "prompt": [{"type": "text", "text": "also check the logs"}],
        },
    }
    assert claude_updates(as_blocks) == claude_updates(steer)


def test_a_claude_task_notification_queued_mid_turn_is_a_follow_up():
    record = {
        "type": "attachment",
        "attachment": {
            "type": "queued_command",
            "prompt": "<task-notification>x</task-notification>",
            "commandMode": "task-notification",
        },
    }
    assert provenance(claude_updates(record)) == ["follow-up"]


def test_other_claude_attachments_are_still_dropped():
    record = {"type": "attachment", "attachment": {"type": "hook_success", "content": "ok"}}
    assert claude_updates(record) == []


# -- omp and pi -----------------------------------------------------------------


def omp_message(role, text, **fields):
    return {
        "type": "message",
        "message": {"role": role, "content": [{"type": "text", "text": text}], **fields},
    }


@pytest.mark.parametrize(
    "record,expected",
    [
        (omp_message("user", "fix it", attribution="user"), "human"),
        (omp_message("user", "and the pr link", attribution="user", steering=True), "steering"),
        (omp_message("user", "explore the repo", attribution="agent"), "subagent"),
        # pi writes no attribution at all.
        (omp_message("user", "fix it"), "unknown"),
        (
            omp_message("developer", "<system-reminder>x</system-reminder>", attribution="agent"),
            "injected",
        ),
        (
            omp_message(
                "developer", "<system-reminder>\nYou stopped with 3 incomplete todo item(s):"
            ),
            "follow-up",
        ),
    ],
)
def test_an_omp_or_pi_message_says_who_wrote_it(record, expected):
    assert provenance(omp_updates(record)) == [expected]


def test_the_omp_developer_role_is_never_agent_text():
    updates = omp_updates(omp_message("developer", "<system-reminder>x</system-reminder>"))
    assert [u["sessionUpdate"] for u in updates] == ["user_message_chunk"]


def custom_message(kind, content="text", **fields):
    return {"type": "custom_message", "customType": kind, "content": content, **fields}


def test_an_omp_skill_prompt_reads_as_the_command_typed_not_the_skill_body():
    record = custom_message(
        "skill-prompt",
        '[IMPORTANT: The user has invoked the "herdr" skill …]\n# Herdr\n…',
        attribution="user",
        details={"name": "herdr", "args": "review the changes"},
    )
    assert omp_updates(record) == [
        {
            "sessionUpdate": "user_message_chunk",
            "provenance": "skill",
            "content": {"type": "text", "text": "/herdr review the changes"},
        }
    ]
    no_args = custom_message("skill-prompt", details={"name": "my-skill"})
    assert omp_updates(no_args)[0]["content"]["text"] == "/my-skill"


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("async-result", "follow-up"),
        ("goal-continuation", "follow-up"),
        ("mid-run-todo-nudge", "injected"),
        ("llm-kb", "injected"),
        ("irc:incoming", "injected"),
    ],
)
def test_an_omp_custom_message_says_who_wrote_it(kind, expected):
    assert provenance(omp_updates(custom_message(kind))) == [expected]


@pytest.mark.parametrize(
    "stop,fields,reason",
    [
        ("stop", {}, "completed"),
        ("aborted", {"errorMessage": "Interrupted by user"}, "interrupted"),
        ("error", {}, "error"),
        ("error", {"retryRecovery": {"status": "recovered"}}, None),
        ("toolUse", {}, None),
        ("length", {}, None),
    ],
)
def test_an_omp_or_pi_stop_reason_ends_the_turn(stop, fields, reason):
    record = omp_message("assistant", "done", stopReason=stop, **fields)
    expected = (
        [{"sessionUpdate": "turn_end", "reason": reason, "stopReason": stop}] if reason else []
    )
    assert ends(omp_updates(record)) == expected


# -- agy ------------------------------------------------------------------------


def agy(kind, source, **fields):
    return {
        "step_index": 4,
        "type": kind,
        "source": source,
        "status": "DONE",
        "created_at": "2026-10-07T10:00:00Z",
        **fields,
    }


@pytest.mark.parametrize(
    "record,expected",
    [
        (
            agy("USER_INPUT", "USER_EXPLICIT", content="<USER_REQUEST>\nfix it\n</USER_REQUEST>"),
            "human",
        ),
        (agy("USER_INPUT", None, content="fix it"), "unknown"),
        (
            agy(
                "SYSTEM_MESSAGE",
                "SYSTEM",
                content="The following is a <SYSTEM_MESSAGE> not actually sent by the user.",
            ),
            "follow-up",
        ),
        (agy("EPHEMERAL_MESSAGE", "SYSTEM_SDK", content="[llm-kb PASS]"), "injected"),
    ],
)
def test_an_agy_input_says_who_wrote_it(record, expected):
    assert provenance(agy_updates(record)) == [expected]


def test_an_agy_planner_response_with_no_tool_calls_is_an_inferred_turn_end():
    final = agy("PLANNER_RESPONSE", "MODEL", content="The test file is missing.")
    assert ends(agy_updates(final)) == [
        {"sessionUpdate": "turn_end", "reason": "inferred", "_meta": {"timestamp": 1791367200.0}}
    ]
    working = agy("PLANNER_RESPONSE", "MODEL", tool_calls=[{"name": "run_command", "args": {}}])
    assert ends(agy_updates(working)) == []


# -- the record's start byte ------------------------------------------------------

RECORDS = [
    {"type": "session", "id": "s1", "cwd": "/w", "timestamp": "2026-10-07T10:00:00.000Z"},
    {**omp_message("user", "fix it", attribution="user"), "timestamp": "2026-10-07T10:00:01.000Z"},
    {
        **omp_message("assistant", "é done", stopReason="stop"),
        "timestamp": "2026-10-07T10:00:02.000Z",
    },
]


def write(tmp_path, records):
    path = tmp_path / "s.jsonl"
    path.write_bytes(b"".join(json.dumps(r, ensure_ascii=False).encode() + b"\n" for r in records))
    return str(path)


def starts(path):
    data = open(path, "rb").read()
    return [0] + [i + 1 for i, b in enumerate(data[:-1]) if b == ord("\n")]


def test_every_update_carries_its_records_start_byte(tmp_path):
    path = write(tmp_path, RECORDS)
    first, second = starts(path)[1:]
    updates = read_delta(path, None, omp_updates).updates
    assert [u["_meta"]["offset"] for u in updates] == [first, second, second]
    assert updates[0]["_meta"]["timestamp"] == 1791367201.0


def test_an_offset_is_absolute_in_a_read_from_a_cursor(tmp_path):
    path = write(tmp_path, RECORDS[:2])
    cursor = read_delta(path, None, omp_updates).cursor
    with open(path, "ab") as fh:
        fh.write(json.dumps(RECORDS[2], ensure_ascii=False).encode() + b"\n")
    updates = read_delta(path, cursor, omp_updates).updates
    assert {u["_meta"]["offset"] for u in updates} == {starts(path)[2]}


def test_an_offset_is_absolute_in_a_tail_read(tmp_path):
    path = write(tmp_path, RECORDS)
    last = starts(path)[2]
    size = len(open(path, "rb").read())
    updates = read_tail(path, omp_updates, budget=size - last).updates
    assert {u["_meta"]["offset"] for u in updates} == {last}


def test_agy_keeps_its_own_timestamp_beside_the_offset(tmp_path):
    path = write(tmp_path, [agy("EPHEMERAL_MESSAGE", "SYSTEM_SDK", content="x")])
    (update,) = read_delta(path, None, agy_updates).updates
    assert update["_meta"] == {"timestamp": 1791367200.0, "offset": 0}


# -- what other code reads from it ----------------------------------------------


def test_the_first_user_message_skips_text_the_human_did_not_write():
    updates = (
        omp_updates(omp_message("developer", "<system-reminder>x</system-reminder>"))
        + omp_updates(custom_message("async-result"))
        + omp_updates(omp_message("user", "fix it", attribution="user"))
    )
    assert _first_user_message(updates) == "fix it"


def test_the_summarizer_marks_user_text_the_human_did_not_write():
    updates = (
        omp_updates(omp_message("user", "fix it", attribution="user"))
        + omp_updates(custom_message("async-result", "job done"))
        + omp_updates(omp_message("assistant", "done", stopReason="stop"))
    )
    assert render(updates) == "user: fix it\nuser [follow-up]: job done\nagent: done"


def test_a_claude_turn_hage_did_not_prompt_ends_at_the_usage_update_of_its_result():
    """Measured with claude-agent-acp 0.89.1 (#300): a scheduled prompt's run sends no user
    message; its stream ends at the `usage_update` the SDK `result` gives, the one with a cost."""
    end = ClaudeAdapter.unprompted_turn_end
    model = {"_meta": {"_claude/model": "claude-opus-5-5"}}
    assert end({"sessionUpdate": "usage_update", "used": 9, "size": 10, **model}) is None
    assert end({"sessionUpdate": "agent_message_chunk", "content": {"type": "text"}}) is None
    assert (
        end(
            {
                "sessionUpdate": "usage_update",
                "used": 9,
                "size": 10,
                **model,
                "cost": {"amount": 0.29, "currency": "USD"},
            }
        )
        == "end_turn"
    )


IDLE_FAILURE = "Error during compaction: API Error: 400 refused"


@pytest.mark.parametrize(
    ("kind", "tool", "status", "raw", "ends"),
    [
        ("tool_call_update", "compact", None, {"trigger": "idle", "preTokens": 9}, True),
        ("tool_call", "compact", "completed", {"trigger": "idle", "preTokens": 9}, True),
        ("tool_call_update", "compact", None, {"trigger": "automatic", "preTokens": 9}, False),
        ("tool_call_update", "compact", None, {"trigger": "manual", "preTokens": 9}, False),
        ("tool_call_update", "compact", "completed", None, False),
        ("tool_call_update", "compact", "failed", {"error": IDLE_FAILURE}, True),
        ("tool_call", "compact", "failed", {"error": IDLE_FAILURE}, True),
        ("tool_call_update", "compact", "failed", {"error": "aborted"}, False),
        ("tool_call_update", "compact", "failed", {"error": "API Error: 400 refused"}, False),
        ("tool_call_update", "compact", "failed", None, False),
        ("tool_call_update", "compact", None, "idle", False),
        ("tool_call_update", "mcp__probe__status", None, {"trigger": "idle"}, False),
        ("tool_call_update", "mcp__probe__status", "failed", {"error": "aborted"}, False),
    ],
)
def test_a_claude_idle_compaction_ends_at_its_report_and_no_other_compaction_does(
    kind, tool, status, raw, ends
):
    """claude-agent-acp 0.120.1 runs its idle `/compact` as a turn of its own with no cost
    (#1289). Its failure has no trigger, as an automatic one's, so a failure ends only a turn
    with no prompt in flight: a prompt's run goes on after its automatic compaction (#1295)."""
    update = {
        "sessionUpdate": kind,
        "toolCallId": "c",
        **({"status": status} if status else {}),
        "rawOutput": raw,
        "_meta": {"claudeCode": {"toolName": tool}},
    }
    end = ClaudeAdapter.unprompted_turn_end
    assert end(update, prompted=False) == ("end_turn" if ends else None)
    failed = status == "failed"
    assert end(update, prompted=True) == ("end_turn" if ends and not failed else None)


NO_TOKENS = {"input_tokens": 0, "output_tokens": 0, "output_tokens_details": {"thinking_tokens": 0}}


@pytest.mark.parametrize(
    ("method", "message", "ends"),
    [
        ("claude/sdkMessage", {"type": "result", "num_turns": 1, "usage": NO_TOKENS}, True),
        (
            "claude/sdkMessage",
            {"type": "result", "num_turns": 1, "usage": {**NO_TOKENS, "output_tokens": 4}},
            False,
        ),
        ("claude/sdkMessage", {"type": "result", "num_turns": 0, "usage": NO_TOKENS}, False),
        (
            "claude/sdkMessage",
            {"type": "result", "num_turns": 0, "is_error": True, "usage": NO_TOKENS},
            True,
        ),
        ("claude/sdkMessage", {"type": "system", "num_turns": 1}, False),
        ("claude/other", {"type": "result", "num_turns": 1, "usage": NO_TOKENS}, False),
    ],
)
async def test_a_claude_run_with_no_model_reply_ends_at_its_sdk_result(method, message, ends):
    """claude-agent-acp 0.120.1 sends no cost update for a run that failed before any model
    reply, if no model reply came since the last prompt began. A result with tokens has its cost update."""
    updates: list[dict] = []
    client = ClaudeClient(updates.append)
    await client.ext_notification(method, {"sessionId": "s", "message": message})
    end = ClaudeAdapter.unprompted_turn_end
    assert [end(u["update"]) for u in updates] == (["end_turn"] if ends else [])


def test_a_claude_title_update_ends_no_turn():
    end = ClaudeAdapter.unprompted_turn_end
    assert end({"sessionUpdate": "session_info_update", "title": "Fix the login"}) is None


def test_a_claude_scheduled_prompt_is_read_from_its_transcript_record():
    prompt = ClaudeAdapter.scheduled_prompt
    assert (
        prompt(claude_user("Say PING.", turnOrigin="scheduled", isMeta=True, promptSource="system"))
        == "Say PING."
    )
    assert (
        prompt(claude_user([{"type": "text", "text": "Say PING."}], turnOrigin="scheduled"))
        == "Say PING."
    )
    assert prompt(claude_user("fix it", origin={"kind": "human"}, turnOrigin="human")) is None
    assert (
        prompt(
            claude_user(
                "<task-notification>done</task-notification>", origin={"kind": "task-notification"}
            )
        )
        is None
    )
    assert (
        prompt(
            {
                "type": "assistant",
                "turnOrigin": "scheduled",
                "message": {"content": [{"type": "text", "text": "PING"}]},
            }
        )
        is None
    )
