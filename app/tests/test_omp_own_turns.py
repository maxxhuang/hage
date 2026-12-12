"""The turns omp starts by itself, read from its transcript (#231).

Records as omp 17.4.0 writes them (measured 2026-10-17, `/tmp/omp-231-measure`): when a
background subagent ends while omp is idle, omp writes an `async-result` custom message and
runs a turn that ends with an assistant `stopReason`. Results that arrive during that turn join
it; one that arrives during a prompt's turn joins the prompt's turn, which ACP shows.
"""

from __future__ import annotations

from hage.extensions.omp.own_turns import OwnTurns


def user(text: str) -> dict:
    return {
        "type": "message",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def assistant(stop: str, text: str = "", tool: str | None = None) -> dict:
    content = [{"type": "thinking", "thinking": "hm"}]
    if text:
        content.append({"type": "text", "text": text})
    if tool:
        content.append(
            {"type": "toolCall", "id": tool, "name": "bash", "arguments": {"command": "sleep 1"}}
        )
    return {
        "type": "message",
        "message": {"role": "assistant", "stopReason": stop, "content": content},
    }


def tool_result(call: str) -> dict:
    return {
        "type": "message",
        "message": {"role": "toolResult", "toolCallId": call, "toolName": "bash", "content": []},
    }


def async_result(agent_id: str) -> dict:
    return {
        "type": "custom_message",
        "customType": "async-result",
        "content": f"<system-notice>\nBackground job {agent_id} has completed. Resume your"
        f' work using the result below.\n<task-result id="{agent_id}"'
        f' status="completed">\n</task-result>\n</system-notice>',
    }


def kinds(updates: list[dict]) -> list[str]:
    return [u["sessionUpdate"] for u in updates]


def feed(turns: OwnTurns, records: list[dict]) -> list[dict]:
    return [u for r in records for u in turns.feed(r)]


def test_a_result_after_the_turn_ended_starts_a_turn_from_the_agent():
    turns = OwnTurns()
    feed(turns, [user("launch it"), assistant("stop", "launched")])

    started = turns.feed(async_result("SleepyProbe"))

    assert kinds(started) == ["turn_started"]
    assert started[0]["from"] == "agent"
    assert started[0]["prompt"] == "Background job SleepyProbe has completed."
    assert started[0]["requestId"].startswith("r_")
    assert turns.request_id == started[0]["requestId"]


def test_the_turn_shows_what_omp_says_and_runs_then_ends_at_its_stop():
    turns = OwnTurns()
    request_id = turns.feed(async_result("A"))[0]["requestId"]

    updates = feed(
        turns, [assistant("toolUse", tool="c1"), tool_result("c1"), assistant("stop", "got it")]
    )

    assert kinds(updates) == [
        "agent_thought_chunk",
        "tool_call",
        "tool_call_update",
        "agent_thought_chunk",
        "agent_message_chunk",
        "turn_ended",
    ]
    assert updates[-1] == {
        "sessionUpdate": "turn_ended",
        "requestId": request_id,
        "stopReason": "end_turn",
    }
    assert turns.request_id is None


def test_a_second_result_during_the_turn_joins_it():
    turns = OwnTurns()
    feed(turns, [async_result("A"), assistant("toolUse", tool="c1"), tool_result("c1")])

    assert turns.feed(async_result("B")) == []
    assert kinds(feed(turns, [assistant("stop", "both")]))[-1] == "turn_ended"


def test_a_result_during_a_prompts_turn_is_that_turns_and_shows_nothing():
    turns = OwnTurns()
    updates = feed(
        turns,
        [
            user("go"),
            assistant("toolUse", tool="c1"),
            async_result("A"),
            tool_result("c1"),
            assistant("stop", "done"),
        ],
    )

    assert updates == []
    assert turns.request_id is None


def test_a_steer_during_the_turn_is_not_shown_again():
    """hage shows a steer it sent when it sends it."""
    turns = OwnTurns()
    turns.feed(async_result("A"))

    assert turns.feed(user("also say PINEAPPLE")) == []
    assert turns.request_id is not None


def test_an_aborted_turn_ends_cancelled_and_an_error_recovered_by_a_retry_does_not_end_it():
    turns = OwnTurns()
    turns.feed(async_result("A"))
    recovered = assistant("error")
    recovered["message"]["retryRecovery"] = {"status": "recovered"}

    assert "turn_ended" not in kinds(turns.feed(recovered))
    assert turns.feed(assistant("aborted"))[-1]["stopReason"] == "cancelled"


def test_records_of_other_kinds_change_nothing():
    turns = OwnTurns()
    feed(turns, [assistant("stop", "idle now")])

    assert (
        feed(
            turns,
            [
                {"type": "custom", "customType": "tool_execution_start", "data": {}},
                {"type": "custom_message", "customType": "llm-kb", "content": "x"},
                {"type": "credential_pin"},
            ],
        )
        == []
    )
    assert kinds(turns.feed(async_result("A"))) == ["turn_started"]
