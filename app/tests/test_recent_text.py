"""The recent text a Conversation tab shows while Toad loads (#562): what it picks from the
session's updates, and its bounds."""

from __future__ import annotations

from hage.web.recent import MAX_PROMPT, MAX_TEXT, recent


def said(text: str) -> dict:
    return {
        "update": {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        }
    }


def asked(prompt: str, seq: int = 1) -> dict:
    return {"seq": seq, "update": {"sessionUpdate": "turn_started", "prompt": prompt}}


def you(text: str) -> dict:
    return {
        "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": text}}
    }


def ended() -> dict:
    return {"update": {"sessionUpdate": "turn_ended"}}


def tool(call_id: str = "t1") -> dict:
    return {"update": {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": "ls"}}


def test_it_picks_the_last_assistant_text_and_the_prompt_before_it():
    updates = [
        you("first"),
        said("old answer"),
        ended(),
        asked("second"),
        said("new "),
        said("answer"),
        ended(),
    ]
    assert recent(updates) == {
        "text": "new answer",
        "cut": False,
        "prompt": "second",
        "working": False,
    }


def test_text_after_the_last_tool_call_is_the_run_it_shows():
    updates = [asked("fix it"), said("I will look."), tool(), said("Done: fixed."), ended()]
    assert recent(updates)["text"] == "Done: fixed."


def test_a_turn_with_no_reply_yet_shows_the_text_before_it_and_says_the_agent_works():
    updates = [asked("one"), said("reply one"), ended(), asked("two", seq=5)]
    assert recent(updates) == {"text": "reply one", "cut": False, "prompt": "one", "working": True}


def test_no_assistant_text_gives_none():
    assert recent([]) is None
    assert recent([asked("hello"), tool(), ended()]) is None


def test_long_text_keeps_its_end_within_the_bound():
    text = "a" * 10 + "b" * (MAX_TEXT + 500)
    got = recent([said(text)])
    assert got["cut"] is True
    assert len(got["text"]) == MAX_TEXT and set(got["text"]) == {"b"}


def test_a_long_prompt_keeps_its_start_within_the_bound():
    got = recent([asked("p" * (MAX_PROMPT + 50) + "end"), said("ok")])
    assert len(got["prompt"]) == MAX_PROMPT + 1 and got["prompt"].endswith("…")
    assert "end" not in got["prompt"]


def test_non_text_content_and_odd_shapes_are_skipped():
    image = {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "image"}}}
    odd = {"update": "not a dict"}
    assert recent([said("words"), image, odd, {}]) == {
        "text": "words",
        "cut": False,
        "prompt": None,
        "working": False,
    }


def test_an_update_left_out_for_its_size_ends_the_run_before_it():
    left_out = {"omitted": True, "update": {"sessionUpdate": "agent_message_chunk"}}
    assert recent([said("old "), left_out, said("new")])["text"] == "new"
