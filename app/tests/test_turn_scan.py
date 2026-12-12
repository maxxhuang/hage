"""The turn scan: turns found in the normalized stream, no model (#124, rules from #93)."""

from __future__ import annotations

from hage.turns import PendingEnd, TurnScan

T0 = 1790000000.0


class Stream:
    """Normalized updates with growing record offsets, as `read_session` emits them."""

    def __init__(self) -> None:
        self.offset = 0
        self.updates: list[dict] = []

    def _add(self, update: dict) -> Stream:
        self.offset += 100
        self.updates.append(
            {
                **update,
                "_meta": {
                    **update.get("_meta", {}),
                    "offset": self.offset,
                    "timestamp": T0 + self.offset,
                },
            }
        )
        return self

    def said(self, text: str, provenance: str = "human") -> Stream:
        return self._add(
            {
                "sessionUpdate": "user_message_chunk",
                "provenance": provenance,
                "content": {"type": "text", "text": text},
            }
        )

    def says(self, text: str = "working") -> Stream:
        return self._add(
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
        )

    def calls(self) -> Stream:
        return self._add(
            {"sessionUpdate": "tool_call", "toolCallId": str(self.offset), "status": "pending"}
        )

    def result(self) -> Stream:
        return self._add(
            {"sessionUpdate": "tool_call_update", "toolCallId": "x", "status": "completed"}
        )

    def ends(self, reason: str = "completed", message_id: str | None = None) -> Stream:
        update = {"sessionUpdate": "turn_end", "reason": reason}
        if message_id:
            update["messageId"] = message_id
        return self._add(update)

    def exits(self) -> Stream:
        return self._add({"sessionUpdate": "session_exit", "kind": "normal"})

    def take(self) -> list[dict]:
        out, self.updates = self.updates, []
        return out


def turns(stream: Stream, *, by_position: bool = False, live: bool = True) -> list[dict]:
    scan = TurnScan(by_position)
    scan.feed(stream.take())
    if not live:
        scan.stop()
    return sorted(scan.changed.values(), key=lambda t: t["start_offset"])


def shape(rows: list[dict]) -> list[tuple]:
    return [(t["start_offset"], t["end_offset"], t["end_reason"], t["source"]) for t in rows]


def test_a_turn_runs_from_a_human_message_to_its_end_marker():
    s = Stream().said("fix it").says().calls().result().says("done").ends()
    [turn] = turns(s)
    assert shape([turn]) == [(100, 600, "completed", "human")]
    assert turn["started_at"] == T0 + 100 and turn["ended_at"] == T0 + 600


def test_work_before_any_turn_starts_none():
    s = Stream().says("hello").said("x", "injected").said("hi").says()
    assert shape(turns(s)) == [(300, None, None, "human")]


def test_skill_scheduled_and_unknown_messages_start_turns_with_their_source():
    s = (
        Stream()
        .said("/wayfinder 89", "skill")
        .ends()
        .said("/loop check", "scheduled")
        .ends()
        .said("hm", "unknown")
    )
    assert [t["source"] for t in turns(s)] == ["skill", "scheduled", "unknown"]


def test_steering_joins_the_open_turn():
    s = Stream().said("fix it").calls().said("also docs", "steering").result().ends()
    assert shape(turns(s)) == [(100, 500, "completed", "human")]


def test_a_steer_just_after_an_interrupt_joins_the_interrupted_turn():
    s = Stream().said("fix it").says().ends("interrupted").said("no, use ruff", "steering").says()
    assert shape(turns(s)) == [(100, None, None, "human")]


def test_a_follow_up_reopens_the_turn_that_caused_it():
    s = Stream().said("run tests").ends().said("task done", "follow-up").says().ends()
    assert shape(turns(s)) == [(100, 500, "completed", "human")]


def test_subagent_injected_and_compaction_text_start_no_turn():
    s = (
        Stream()
        .said("go")
        .ends()
        .said("explore", "subagent")
        .said("<reminder>", "injected")
        .said("summary", "compaction")
    )
    assert shape(turns(s)) == [(100, 200, "completed", "human")]


def test_the_next_human_message_closes_an_open_turn_as_not_closed():
    s = Stream().said("fix it").calls().said("hello again")
    first, second = turns(s)
    assert (first["end_offset"], first["end_reason"]) == (200, "not closed")
    assert first["ended_at"] == T0 + 200
    assert second["end_offset"] is None


def test_an_open_turn_stays_open_while_live_and_closes_when_the_session_stops():
    s = Stream().said("fix it").calls()
    assert shape(turns(s)) == [(100, None, None, "human")]
    s = Stream().said("fix it").calls()
    assert shape(turns(s, live=False)) == [(100, 200, "session stopped", "human")]


def test_an_omp_exit_record_closes_the_open_turn():
    s = Stream().said("fix it").calls().exits()
    assert shape(turns(s)) == [(100, 300, "session stopped", "human")]


def test_claude_end_turn_repeated_on_one_message_moves_the_end():
    s = Stream().said("q").says().ends(message_id="m1").says().ends(message_id="m1")
    assert shape(turns(s)) == [(100, 500, "completed", "human")]


def test_an_end_moved_by_a_later_read_stores_no_scan_flag():
    scan = TurnScan(False)
    s = Stream().said("q").says("hm").ends(message_id="m1")
    scan.feed(s.take())
    scan.feed(s.says("Want me to file it?").ends(message_id="m1").take())
    [moved] = scan.changed.values()
    assert moved["end_offset"] == 500
    assert "same_message" not in moved


def test_claude_steering_echoed_as_a_user_record_is_not_a_new_turn():
    s = Stream().said("fix it").said("also docs", "steering").calls().said("also docs").ends()
    assert shape(turns(s)) == [(100, 500, "completed", "human")]


def test_an_error_with_a_retry_after_it_does_not_end_the_turn():
    s = Stream().said("fix it").ends("error").calls().result().ends()
    assert shape(turns(s)) == [(100, 500, "completed", "human")]


def test_a_trailing_error_keeps_the_turn_open_until_the_next_turn():
    s = Stream().said("fix it").says().ends("error")
    assert shape(turns(s)) == [(100, None, None, "human")]
    s = Stream().said("fix it").says().ends("error").said("try again")
    assert shape(turns(s))[0] == (100, 300, "error", "human")


def test_a_trailing_error_in_a_stopped_session_ends_as_an_error():
    s = Stream().said("fix it").says().ends("error")
    assert shape(turns(s, by_position=True, live=False)) == [(100, 300, "error", "human")]


def test_position_steering_after_a_tool_result_joins_for_an_agent_that_steers_by_position():
    s = Stream().said("fix it", "unknown").calls().result().said("also docs", "unknown").ends()
    assert shape(turns(s, by_position=True)) == [(100, 500, "completed", "unknown")]


def test_position_steering_is_not_read_for_an_agent_with_a_steering_mark():
    s = Stream().said("fix it").calls().result().said("new thing")
    assert [t["end_reason"] for t in turns(s)] == ["not closed", None]


def test_agy_work_after_an_inferred_end_reopens_the_turn():
    s = (
        Stream()
        .said("fix it")
        .says("plan")
        .ends("inferred")
        .calls()
        .result()
        .says()
        .ends("inferred")
    )
    assert shape(turns(s, by_position=True)) == [(100, 700, "inferred", "human")]


def test_work_after_a_session_stopped_close_reopens_the_turn():
    scan = TurnScan()
    s = Stream().said("fix it").calls()
    scan.feed(s.take())
    scan.stop()
    scan.changed.clear()
    scan.feed(s.result().says().ends().take())
    assert shape(list(scan.changed.values())) == [(100, 500, "completed", "human")]


def test_a_scan_resumed_from_its_saved_state_finds_the_same_turns():
    whole = Stream().said("a").calls().said("b", "steering").result().ends().said("c").says()
    updates = whole.take()
    once = TurnScan(True)
    once.feed(updates)
    first = TurnScan(True)
    first.feed(updates[:3])
    second = TurnScan(True, first.state())
    second.feed(updates[3:])
    merged = {**first.changed, **second.changed}
    assert merged == once.changed


def test_a_turn_keeps_a_key_of_the_prompt_that_started_it_for_quiet_loop_groups():
    s = (
        Stream()
        .said("/loop check CI", "scheduled")
        .ends()
        .said("/loop check CI", "scheduled")
        .ends()
        .said("/loop deploy", "scheduled")
    )
    keys = [t["prompt_key"] for t in turns(s)]
    assert keys[0] == keys[1] != keys[2]


def test_the_scan_of_a_transcript_reads_the_adapters_hook_point(tmp_path):
    from hage.adapters.base import AgentAdapter
    from hage.turns import scan_transcript

    class ByPosition(AgentAdapter):
        agent_type = "tortoise"
        steers_by_position = True

        def read_session(self, path, cursor, budget=None):
            from hage.adapters.base import Cursor, ReadResult

            updates = (
                Stream()
                .said("fix it", "unknown")
                .calls()
                .result()
                .said("also docs", "unknown")
                .ends()
                .take()
            )
            return ReadResult(
                updates=updates,
                cursor=Cursor(offset=1, inode=1, size=1),
                read_at=0.0,
                activity_at=0.0,
            )

    scanned = scan_transcript(ByPosition(), str(tmp_path / "t.jsonl"), None, live=True)
    assert shape(list(scanned.changed)) == [(100, 500, "completed", "unknown")]


def test_a_turn_keeps_the_agent_record_its_first_message_came_from():
    s = Stream()
    s._add(
        {
            "sessionUpdate": "user_message_chunk",
            "provenance": "scheduled",
            "content": {"type": "text", "text": "check"},
            "_meta": {"recordId": "u-1"},
        }
    )
    s.says("done").ends()
    [turn] = turns(s)
    assert turn["record_id"] == "u-1"


def test_a_turn_whose_first_message_has_no_record_id_keeps_none():
    [turn] = turns(Stream().said("fix it").says().ends())
    assert turn["record_id"] is None


def _plain(text: str, offset: int, stamp: float | None = None) -> dict:
    meta = {"offset": offset, **({} if stamp is None else {"timestamp": stamp})}
    return {
        "sessionUpdate": "user_message_chunk",
        "content": {"type": "text", "text": text},
        "_meta": meta,
    }


def _work(offset: int, stamp: float | None = None) -> dict:
    meta = {"offset": offset, **({} if stamp is None else {"timestamp": stamp})}
    return {"sessionUpdate": "tool_call", "toolCallId": f"c{offset}", "_meta": meta}


def test_an_unstamped_third_turn_does_not_close_a_newer_turn_with_an_older_error():
    first = TurnScan()
    first.feed([_plain("A", 0), _work(10), _plain("B", 100), _work(110)])
    pending = PendingEnd(
        reason="error",
        stop_reason=None,
        since=0,
        started_at=None,
        ended_at=1000.0,
        newer_start_of=lambda: 100,
    )
    scan = TurnScan(False, first.state(), [pending])
    scan.feed([_plain("C", 200)])
    scan.end_pending()
    ends = {t["start_offset"]: t["end_reason"] for t in scan.changed.values()}
    assert ends[100] == "not closed"


def test_an_older_turns_late_records_are_not_closed_by_a_newer_turns_end():
    pending = PendingEnd(
        reason="completed", stop_reason="end_turn", since=100, started_at=40.0, ended_at=50.0
    )
    scan = TurnScan(False, None, [pending])
    scan.feed([_plain("A", 100, 10.0), _work(110, 11.0), _plain("B", 200, 20.0), _work(210, 21.0)])
    scan.end_pending()
    ends = {t["start_offset"]: t["end_reason"] for t in scan.changed.values()}
    assert ends[100] == "not closed"


def test_a_transcript_minute_stamp_does_not_give_a_newer_turn_of_that_minute_the_older_end():
    first = TurnScan()
    first.feed([_plain("A", 0, 60.0), _work(10, 61.0), _plain("B", 100, 60.0), _work(110, 61.0)])
    pending = PendingEnd(
        reason="error",
        stop_reason=None,
        since=0,
        started_at=None,
        ended_at=None,
        newer_start_of=lambda: 100,
    )
    scan = TurnScan(False, first.state(), [pending])
    scan.feed([_work(120, 61.0)])
    scan.end_pending()
    assert scan.turn["start_offset"] == 100 and scan.turn["end_offset"] is None


def test_a_turn_prompted_just_before_a_newer_turn_is_not_closed_by_the_newer_turns_end():
    pending = PendingEnd(
        reason="completed", stop_reason="end_turn", since=100, started_at=10.01, ended_at=50.0
    )
    scan = TurnScan(False, None, [pending])
    scan.feed([_plain("A", 100, 9.8), _work(110, 9.9), _plain("B", 200, 10.05), _work(210, 11.0)])
    scan.end_pending()
    ends = {t["start_offset"]: t["end_reason"] for t in scan.changed.values()}
    assert ends[100] == "not closed"
