"""How `hage watch` prints a session: colour by kind on a terminal, no lines for bookkeeping."""

from __future__ import annotations

from hage.cli import UpdatePrinter

ESC = "\x1b["


def update(kind: str, replay: bool = False, **fields) -> dict:
    return {"update": {"sessionUpdate": kind, **fields}, "replay": replay}


def chunk(kind: str, text: str, **kw) -> dict:
    return update(kind, content={"type": "text", "text": text}, **kw)


def printed(*updates: dict, color: bool = True) -> str:
    out: list[str] = []
    printer = UpdatePrinter(out.append, color=color)
    for u in updates:
        printer(u)
    return "".join(out)


def test_bookkeeping_updates_print_nothing():
    assert (
        printed(
            *(
                update(k)
                for k in (
                    "usage_update",
                    "available_commands_update",
                    "session_info_update",
                    "current_mode_update",
                    "config_option_update",
                )
            )
        )
        == ""
    )


def test_a_seeded_turn_prints_its_handoff_line_and_not_the_whole_seed():
    line = "You continue work that a claude agent session started. Read it before you answer."
    text = printed(
        update(
            "turn_started",
            **{
                "from": "web",
                "prompt": "go on",
                "handoffLine": line,
                "seed": line + "\n\n<handoff>x",
            },
        ),
        color=False,
    )
    assert f"  handoff: {line}" in text
    assert "<handoff>" not in text and "go on" in text


def test_a_seed_with_no_handoff_line_prints_no_handoff():
    text = printed(
        update("turn_started", **{"from": "web", "prompt": "go on", "seed": "<handoff>x"}),
        color=False,
    )
    assert "handoff:" not in text


def test_without_colour_there_are_no_escape_codes():
    text = printed(
        update("turn_started", **{"from": "web", "prompt": "hi"}),
        chunk("agent_thought_chunk", "hmm"),
        chunk("agent_message_chunk", "hello"),
        update("tool_call", title="ls", status="pending"),
        update("turn_ended", stopReason="end_turn"),
        color=False,
    )
    assert ESC not in text
    assert "hi" in text and "hello" in text and "ls" in text


def test_each_kind_has_its_own_colour():
    prompt = printed(update("turn_started", **{"from": "web", "prompt": "hi"}))
    thought = printed(chunk("agent_thought_chunk", "hmm"))
    message = printed(chunk("agent_message_chunk", "hello"))
    tool = printed(update("tool_call", title="ls", status="pending"))
    assert (
        len({prompt.split("hi")[0][-12:], thought.split("hmm")[0][-12:], tool.split("ls")[0][-12:]})
        == 3
    )
    assert ESC not in message.split("hello")[0], "the answer is plain: it is what you read"


def test_streamed_chunks_join_into_words_and_a_new_kind_starts_a_line():
    text = printed(
        chunk("agent_thought_chunk", "thi"),
        chunk("agent_thought_chunk", "nking"),
        chunk("agent_message_chunk", "p"),
        chunk("agent_message_chunk", "ong"),
        color=False,
    )
    assert "thinking" in text and "pong" in text
    assert text.index("pong") > text.index("\n", text.index("thinking"))


def test_only_a_failed_tool_update_prints():
    assert printed(update("tool_call_update", status="completed")) == ""
    assert "failed" in printed(update("tool_call_update", status="failed"), color=False)
