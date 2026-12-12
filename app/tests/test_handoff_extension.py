"""The handoff extension: a parent's context as text for a seeded child (#148, #176)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from hage.adapters.pi_family import omp_updates, pi_family_records
from hage.adapters.transcripts import read_records
from hage.extension_host import BUILTINS
from hage.extensions.agy.transcripts import agy_records, agy_updates
from hage.extensions.claude.transcripts import claude_records, claude_updates

_spec = importlib.util.spec_from_file_location(
    "handoff_under_test", BUILTINS / "handoff" / "daemon.py"
)
_handoff = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_handoff)

NORMALIZE = {"claude": claude_updates, "omp": omp_updates, "pi": omp_updates, "agy": agy_updates}


# Each agent's reader: its adapter's `records_reader`.
OWN_READER = {
    "claude": claude_records,
    "omp": pi_family_records,
    "pi": pi_family_records,
    "agy": agy_records,
}


def handoff_text(agent: str, path: str, cwd: str | None, budget: int, cut: int):
    """Over the agent's records as `hage.transcripts.records` gives them."""
    entries = [(e["record"], e["said"]) for e in read_records(path, NORMALIZE[agent])]
    return _handoff.build(agent, entries, path, cwd, budget, cut, OWN_READER[agent])


def transcript(tmp_path: Path, records: list[dict]) -> str:
    path = tmp_path / "parent.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def claude_user(uuid: str, parent: str | None, content, **extra) -> dict:
    return {
        "type": "user",
        "uuid": uuid,
        "parentUuid": parent,
        "promptSource": "sdk",
        "message": {"role": "user", "content": content},
        **extra,
    }


def claude_said(uuid: str, parent: str | None, *blocks: dict) -> dict:
    return {
        "type": "assistant",
        "uuid": uuid,
        "parentUuid": parent,
        "message": {"role": "assistant", "content": list(blocks)},
    }


def omp_message(entry: str, parent: str | None, role: str, content, **extra) -> dict:
    return {
        "type": "message",
        "id": entry,
        "parentId": parent,
        "message": {"role": role, "content": content, **extra},
    }


def test_a_claude_handoff_follows_the_active_branch_and_keeps_tool_results(tmp_path):
    path = transcript(
        tmp_path,
        [
            claude_user("u1", None, "Fix the login bug"),
            claude_said(
                "a1",
                "u1",
                {"type": "text", "text": "I look at it."},
                {"type": "tool_use", "name": "Read", "input": {"file_path": "/w/login.py"}},
            ),
            claude_user("r1", "a1", [{"type": "tool_result", "content": "def login(): pass"}]),
            claude_said("a2", "r1", {"type": "text", "text": "An abandoned answer."}),
            claude_said(
                "a3",
                "r1",
                {"type": "thinking", "thinking": "hidden"},
                {"type": "text", "text": "The login has no body."},
            ),
            claude_user("u2", "a3", "<system-reminder>x</system-reminder>", isMeta=True),
        ],
    )
    text = handoff_text("claude", path, "/w", 0, 2000).text
    assert "- Parent working directory: `/w`" in text
    assert "[User]: Fix the login bug" in text
    assert '[Assistant tool calls]: Read(file_path="/w/login.py")' in text
    assert "[Tool result]: def login(): pass" in text
    assert "[Assistant]: The login has no body." in text
    for left_out in ("abandoned", "hidden", "system-reminder"):
        assert left_out not in text


def test_a_claude_handoff_starts_at_the_latest_compaction(tmp_path):
    path = transcript(
        tmp_path,
        [
            claude_user("u1", None, "Old request"),
            {"type": "system", "subtype": "compact_boundary", "uuid": "b1", "parentUuid": None},
            claude_user("s1", "b1", "The user asked for the old request.", isCompactSummary=True),
            claude_user("u2", "s1", "New request"),
        ],
    )
    text = handoff_text("claude", path, None, 0, 2000).text
    assert "## Summary of the earlier work (claude's own compaction summary)" in text
    assert "The user asked for the old request." in text
    assert "[User]: New request" in text
    assert "Old request" not in text.replace("the old request", "")


def test_an_omp_compaction_keeps_the_entries_from_its_first_kept_entry(tmp_path):
    path = transcript(
        tmp_path,
        [
            omp_message("e1", None, "user", "First", attribution="user"),
            omp_message("e2", "e1", "user", "Second", attribution="user"),
            {
                "type": "compaction",
                "id": "c1",
                "parentId": "e2",
                "summary": "Worked on first.",
                "firstKeptEntryId": "e2",
            },
            omp_message("e3", "c1", "assistant", [{"type": "text", "text": "Third"}]),
        ],
    )
    text = handoff_text("omp", path, None, 0, 2000).text
    assert "Worked on first." in text
    assert "[User]: Second" in text and "[Assistant]: Third" in text
    assert "[User]: First" not in text


def test_an_omp_remote_compaction_stub_is_not_a_summary(tmp_path):
    path = transcript(
        tmp_path,
        [
            omp_message("e1", None, "user", "Early work", attribution="user"),
            {
                "type": "compaction",
                "id": "c1",
                "parentId": "e1",
                "firstKeptEntryId": "e1",
                "summary": "Remote compaction preserved provider-native history",
            },
            omp_message("e2", "c1", "assistant", [{"type": "text", "text": "Later"}]),
        ],
    )
    text = handoff_text("omp", path, None, 0, 2000).text
    assert "Summary of the earlier work" not in text
    assert "[User]: Early work" in text and "[Assistant]: Later" in text


def test_a_long_tool_result_is_cut_and_says_so(tmp_path):
    path = transcript(
        tmp_path,
        [
            omp_message("e1", None, "toolResult", [{"type": "text", "text": "x" * 50}]),
        ],
    )
    text = handoff_text("pi", path, None, 0, 20).text
    assert "[Tool result]: " + "x" * 20 + "\n[... 30 more characters cut]" in text
    assert "x" * 50 in handoff_text("pi", path, None, 0, 0).text


def test_a_budget_keeps_the_newest_items_and_says_what_it_left_out(tmp_path):
    path = transcript(
        tmp_path,
        [
            omp_message(f"e{i}", f"e{i - 1}" if i else None, "user", f"message {i} " + "y" * 40)
            for i in range(10)
        ],
    )
    built = handoff_text("pi", path, None, 30, 0)
    assert "message 9" in built.text and "message 0" not in built.text
    assert (
        f"[{built.items - built.kept} older items left out: over the 30-token budget;"
        " and no summary covers them]" in built.text
    )


def test_a_message_the_harness_wrote_is_left_out_by_who_wrote_it(tmp_path):
    path = transcript(
        tmp_path,
        [
            claude_user("u1", None, "<command-message>wayfinder</command-message> 285"),
            claude_user("u2", "u1", "Fix the login bug"),
            omp_message("x", None, "user", "ignored by claude"),
        ],
    )
    text = handoff_text("claude", path, None, 0, 2000).text
    assert "[User]: Fix the login bug" in text and "wayfinder" not in text


def test_an_agy_handoff_reads_its_flat_list(tmp_path):
    path = transcript(
        tmp_path,
        [
            {
                "type": "USER_INPUT",
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "content": "<USER_REQUEST>Find the bug</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "content": "Looking",
                "tool_calls": [{"name": "view_file", "args": {"path": "/w/a.py"}}],
            },
            {"type": "GENERIC", "step_index": 2, "content": "def a(): pass"},
            {"type": "CHECKPOINT", "step_index": 3, "content": "Found it in a.py."},
            {"type": "USER_INPUT", "step_index": 4, "source": "USER_EXPLICIT", "content": "Fix it"},
        ],
    )
    text = handoff_text("agy", path, None, 0, 2000).text
    assert "Found it in a.py." in text and "[User]: Fix it" in text
    assert "Find the bug" not in text


def test_the_preamble_names_the_file_or_carries_the_handoff():
    built = _handoff.Built(text="# Handoff", agent="omp", items=1, kept=1)
    in_file = _handoff.preamble(built, "/h/handoff.md")
    assert in_file.startswith("You continue work that a omp agent session started.")
    assert "/h/handoff.md (9 characters)" in in_file and "<handoff>" not in in_file
    assert "\n" not in _handoff.preamble(built, "/h/handoff.md", one_line=True).strip()
    assert "<handoff>\n# Handoff\n</handoff>" in _handoff.preamble(built, None)
