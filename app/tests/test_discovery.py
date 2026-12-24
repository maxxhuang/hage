"""Foreign sessions: recognising them, reading them, and saying how stale the read is."""

from __future__ import annotations

import json
import os

import pytest

from hage.adapters.base import ProcessHandle
from hage.adapters.files import FileSource
from hage.adapters.pi_family import omp_identity, omp_updates
from hage.adapters.transcripts import in_flight, last_wrote, read_delta, read_tail
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.claude.transcripts import claude_identity, claude_updates
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

# -- which process is which -----------------------------------------------------


@pytest.mark.parametrize(
    "argv,name,expected",
    [
        (("bun", "/Users/<user>/.bun/bin/omp"), "omp", True),
        (("/opt/homebrew/bin/pi",), "pi", True),
        (("node", "/x/claude", "--flag"), "claude", True),
        # A `ps` line is split on whitespace, so an argument is not an executable.
        (("python3", "-c", "import math; math.pi"), "pi", False),
        (("claude", "--resume", "/tmp/pi"), "pi", False),
        (("bun", "/x/omp"), "claude", False),
    ],
)
def test_a_process_is_identified_by_what_it_runs_not_by_its_arguments(argv, name, expected):
    """A wrong count here is a false claim about the fleet, not a cosmetic slip."""
    adapter = {"omp": OmpAdapter, "pi": PiAdapter, "claude": ClaudeAdapter}[name]()
    assert adapter.process_signature.matches(ProcessHandle(pid=1, argv=argv)) is expected


def test_runs_looks_past_only_the_interpreters_it_is_given():
    handle = ProcessHandle(pid=1, argv=("deno", "/x/omp"))
    assert not handle.runs("omp", ("bun",))
    assert handle.runs("omp", ("bun", "deno"))


def test_the_sweep_asks_lsof_only_about_agents_that_hold_a_live_file(monkeypatch):
    """The query comes from the signatures, so a native binary is asked about by its
    own name, and no fd range hides a lock held at fd 316."""
    import subprocess

    from hage import discovery
    from hage.adapters.base import ProcessSignature

    calls = []
    lsof_out = (
        "p7\nfcwd\nn/work/a\nf12\nn/h/.omp/agent/sessions/s/a.jsonl\nftxt\nn/usr/lib/libc.dylib\n"
        "p8\nf316\nn/h/brain/presence/c1.lock\n"
    )
    monkeypatch.setattr(
        discovery,
        "table",
        lambda: [
            discovery.Process(7, 1, 5.0, ("bun", "/x/omp")),
            discovery.Process(8, 1, 5.0, ("agyx",)),
        ],
    )
    # `lsof` exits 1 when one `-c` command has no process.
    monkeypatch.setattr(
        discovery,
        "_run",
        lambda argv, timeout: calls.append(argv) or subprocess.CompletedProcess(argv, 1, lsof_out),
    )
    handles = discovery.sweep(
        [
            ClaudeAdapter().process_signature,
            OmpAdapter().process_signature,
            ProcessSignature(names=("agyx",), live_files=("*/presence/*.lock",)),
        ]
    )
    [argv] = calls
    assert argv == ["lsof", "-Ffn", "-c", "agyx", "-c", "bun", "-c", "omp"]
    held = {h.pid: (h.open_files, h.cwd) for h in handles}
    assert held == {
        7: (("/h/.omp/agent/sessions/s/a.jsonl",), "/work/a"),
        8: (("/h/brain/presence/c1.lock",), None),
    }


def test_a_swept_process_carries_its_start_never_later_than_it_was(monkeypatch):
    """#798: an agent hage does not drive is judged by when its process started."""
    import subprocess
    import time

    from hage import discovery

    out = {"ps": "  42     1    01:05 agy --conversation c1\n", "lsof": ""}
    monkeypatch.setattr(
        discovery, "_run", lambda argv, timeout: subprocess.CompletedProcess(argv, 0, out[argv[0]])
    )
    before = time.time()
    [handle] = discovery.sweep([])
    # `etime` 01:05 is between 65 and 66 seconds.
    assert before - 66 - 1 <= handle.started_at <= before - 65


def test_an_unrelated_process_is_not_mine_and_says_so_with_none():
    """`None` is a real answer: callers distinguish "not mine" from "mine but
    unattributable"."""
    handle = ProcessHandle(pid=1, argv=("/usr/bin/vim", "notes.txt"))
    assert OmpAdapter().recognize_process(handle) is None
    assert ClaudeAdapter().recognize_process(handle) is None
    assert PiAdapter().recognize_process(handle) is None


# -- identity comes from the head -----------------------------------------------


def _write(tmp_path, name, records):
    path = tmp_path / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


OMP_HEAD = [
    {"type": "title", "title": "", "pad": " " * 200},
    {"type": "session", "id": "01a0-abcd", "cwd": "/real/place"},
]


def test_omp_identity_comes_from_the_file_head_not_the_directory_slug(tmp_path):
    """The slug is scope-relative and lossy; the head holds the real cwd."""
    path = _write(tmp_path, "s.jsonl", OMP_HEAD)
    assert omp_identity(path) == ("01a0-abcd", "/real/place")


def test_claude_identity_reads_on_until_a_record_carries_a_cwd(tmp_path):
    """`sessionId` is in the first record and `cwd` is not, and the slug encoding
    replaces `.` and `_` as well as `/`, so it does not round-trip."""
    path = _write(
        tmp_path,
        "s.jsonl",
        [
            {"type": "agent-setting", "sessionId": "abc-123"},
            {"type": "mode", "sessionId": "abc-123"},
            {
                "type": "user",
                "sessionId": "abc-123",
                "cwd": "/Users/<user>/src/hage",
                "message": {"role": "user", "content": "hi"},
            },
        ],
    )
    assert claude_identity(path) == ("abc-123", "/Users/<user>/src/hage")


def test_a_file_whose_head_names_no_session_is_skipped_not_guessed_at(tmp_path):
    """A session id reconstructed from a path would be a fabricated identity."""
    _write(tmp_path, "nameless.jsonl", [{"type": "noise"}])
    source = FileSource(root=str(tmp_path), depth=0, identity=omp_identity, normalize=omp_updates)
    assert list(source.enumerate(None)) == []


def test_enumeration_returns_what_the_head_says_newest_first(tmp_path):
    older = _write(tmp_path, "a.jsonl", OMP_HEAD)
    newer = _write(
        tmp_path,
        "b.jsonl",
        [
            {"type": "title", "pad": " " * 200},
            {"type": "session", "id": "01a0-ffff", "cwd": "/elsewhere"},
        ],
    )
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))
    source = FileSource(root=str(tmp_path), depth=0, identity=omp_identity, normalize=omp_updates)
    found = list(source.enumerate(None))
    assert [f.agent_session_id for f in found] == ["01a0-ffff", "01a0-abcd"]
    assert found[0].cwd == "/elsewhere"
    assert found[0].pid is None, "a file on disk is no evidence of a live process"


def test_a_since_bound_excludes_older_files(tmp_path):
    old = _write(tmp_path, "a.jsonl", OMP_HEAD)
    os.utime(old, (1000, 1000))
    source = FileSource(root=str(tmp_path), depth=0, identity=omp_identity, normalize=omp_updates)
    assert list(source.enumerate(since=5000)) == []
    assert len(list(source.enumerate(since=500))) == 1


OMP_SUBAGENT_HEAD = [
    {"type": "title", "title": "", "pad": " " * 200},
    {"type": "session", "id": "01a0-sub1", "cwd": "/real/place"},
]


def _omp_parent_with_subagent(tmp_path):
    """omp writes a subagent's transcript, with its own session header, into a directory
    named after the parent's file, and the parent process holds both open (#194)."""
    (tmp_path / "-slug" / "stem").mkdir(parents=True)
    parent = _write(tmp_path, "-slug/stem.jsonl", OMP_HEAD)
    subagent = _write(tmp_path, "-slug/stem/WorkerCode.jsonl", OMP_SUBAGENT_HEAD)
    return parent, subagent


def test_the_sweep_adopts_no_omp_subagent_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr("hage.extensions.omp.adapter.SESSIONS_ROOT", str(tmp_path))
    parent, _ = _omp_parent_with_subagent(tmp_path)
    found = list(OmpAdapter().enumerate_sessions(None))
    assert [(f.agent_session_id, f.path) for f in found] == [("01a0-abcd", parent)]


def test_an_omp_process_holding_a_subagent_file_first_is_its_parent_session(tmp_path, monkeypatch):
    monkeypatch.setattr("hage.extensions.omp.adapter.SESSIONS_ROOT", str(tmp_path))
    parent, subagent = _omp_parent_with_subagent(tmp_path)
    handle = ProcessHandle(pid=46267, argv=("bun", "/x/omp"), open_files=(subagent, parent))
    found = OmpAdapter().recognize_process(handle)
    assert (found.agent_session_id, found.path, found.pid) == ("01a0-abcd", parent, 46267)


# -- when the agent last wrote ---------------------------------------------------

SAID_AT = "2026-09-22T10:00:00.000Z"
SAID_TS = 1790071200.0
CLAUDE_IDLE = [
    {
        "type": "user",
        "sessionId": "abc",
        "cwd": "/x",
        "timestamp": SAID_AT,
        "message": {"role": "user", "content": "hi"},
    },
    {"type": "system", "subtype": "away_summary", "timestamp": "2026-09-22T10:05:00.000Z"},
    {"type": "last-prompt", "lastPrompt": "hi", "sessionId": "abc"},
    {"type": "atis-latch", "atis": "", "sessionId": "abc"},
    {"type": "cost-state", "sessionId": "abc", "totalCostUSD": 0},
]


def test_last_wrote_is_the_last_conversation_record_not_the_mtime(tmp_path):
    """Measured: claude appends untimestamped bookkeeping to a session idle for 11 days,
    and the mtime then reads as if it spoke a minute ago."""
    path = _write(tmp_path, "s.jsonl", CLAUDE_IDLE)
    os.utime(path, (SAID_TS + 11 * 86400, SAID_TS + 11 * 86400))
    assert last_wrote(path, claude_updates) == SAID_TS


def test_last_wrote_ignores_a_timestamped_record_that_is_not_conversation(tmp_path):
    path = _write(
        tmp_path,
        "s.jsonl",
        OMP_HEAD
        + [
            {
                "type": "message",
                "timestamp": SAID_AT,
                "message": {"role": "assistant", "content": "done"},
            },
            {
                "type": "custom",
                "customType": "extension_state",
                "timestamp": "2026-10-03T14:30:01.412Z",
            },
        ],
    )
    assert last_wrote(path, omp_updates) == SAID_TS


def test_last_wrote_finds_a_record_more_than_one_read_step_back(tmp_path):
    """The tail is read backward in steps; a record cut by a step is joined, not lost."""
    filler = [{"type": "cost-state", "pad": "x" * 5000} for _ in range(10)]
    path = _write(tmp_path, "s.jsonl", CLAUDE_IDLE[:1] + filler)
    assert last_wrote(path, claude_updates) == SAID_TS


def test_last_wrote_falls_back_to_the_mtime_when_no_record_says_when(tmp_path):
    path = _write(tmp_path, "s.jsonl", OMP_HEAD)
    os.utime(path, (1000, 1000))
    assert last_wrote(path, omp_updates) == 1000


def test_last_wrote_sees_a_record_appended_after_an_earlier_answer(tmp_path):
    path = _write(tmp_path, "s.jsonl", CLAUDE_IDLE)
    assert last_wrote(path, claude_updates) == SAID_TS
    with open(path, "a") as fh:
        fh.write(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": "2026-09-23T10:00:00.000Z",
                    "message": {"content": [{"type": "text", "text": "back"}]},
                }
            )
            + "\n"
        )
    assert last_wrote(path, claude_updates) == SAID_TS + 86400


def test_discovery_and_every_read_agree_on_when_the_agent_last_wrote(tmp_path):
    path = _write(tmp_path, "s.jsonl", CLAUDE_IDLE)
    os.utime(path, (SAID_TS + 3600, SAID_TS + 3600))
    source = FileSource(
        root=str(tmp_path), depth=0, identity=claude_identity, normalize=claude_updates
    )
    [found] = source.enumerate(None)
    assert found.last_activity_at == SAID_TS
    assert read_delta(path, None, claude_updates).activity_at == SAID_TS
    assert read_tail(path, claude_updates).activity_at == SAID_TS


# -- the cursor and its integrity check -----------------------------------------


def test_a_second_read_returns_only_what_was_appended(tmp_path):
    path = _write(tmp_path, "s.jsonl", OMP_HEAD)
    first = read_delta(path, None, omp_updates)
    with open(path, "a") as fh:
        fh.write(
            json.dumps(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "later"}],
                    },
                }
            )
            + "\n"
        )
    second = read_delta(path, first.cursor, omp_updates)
    assert [u["content"]["text"] for u in second.updates] == ["later"]
    assert not second.reset


def test_rewriting_the_history_under_the_cursor_forces_a_reset(tmp_path):
    """Compaction rewrites the prefix outright. A cursor is only valid over the bytes
    it actually read, so the check is on the content and not just the length."""
    path = _write(
        tmp_path,
        "s.jsonl",
        OMP_HEAD
        + [
            {
                "type": "message",
                "message": {"role": "assistant", "content": [{"type": "text", "text": "one"}]},
            }
        ],
    )
    first = read_delta(path, None, omp_updates)
    _write(
        tmp_path,
        "s.jsonl",
        [
            {"type": "title", "pad": " " * 200},
            {"type": "session", "id": "01a0-abcd", "cwd": "/real/place"},
            {
                "type": "message",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "compacted"}],
                },
            },
            {
                "type": "message",
                "message": {"role": "assistant", "content": [{"type": "text", "text": "and more"}]},
            },
        ],
    )
    second = read_delta(path, first.cursor, omp_updates)
    assert second.reset
    assert [u["content"]["text"] for u in second.updates] == ["compacted", "and more"]


def test_a_record_past_the_head_sample_rewritten_shorter_forces_a_reset(tmp_path):
    """The head hash holds and the file grew, but the cursor now points into the middle of a
    record: what was before it is not what the cursor read."""

    def said(text):
        return {
            "type": "message",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        }

    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [said("x" * 5000), said("long " * 20)])
    first = read_delta(path, None, omp_updates)
    inode = os.stat(path).st_ino
    _write(
        tmp_path,
        "s.jsonl",
        OMP_HEAD + [said("x" * 5000), said("short"), said("summary " * 40)],
    )
    assert os.stat(path).st_ino == inode and os.path.getsize(path) > first.cursor.size

    second = read_delta(path, first.cursor, omp_updates)

    assert second.reset
    assert [u["content"]["text"] for u in second.updates][1:] == ["short", "summary " * 40]


def test_rewriting_only_the_title_slot_does_not_force_a_reset(tmp_path):
    """`omp` rewrites a fixed 256-byte title slot in place, up to four times a session.
    Hashing from byte 0 would reset the cursor on every re-title."""
    path = _write(tmp_path, "s.jsonl", OMP_HEAD)
    first = read_delta(path, None, omp_updates)
    with open(path, "r+b") as fh:
        fh.seek(0)
        line = json.dumps({"type": "title", "title": "a new title", "pad": ""})
        fh.write(line.encode().ljust(len(json.dumps(OMP_HEAD[0]))))
    assert not read_delta(path, first.cursor, omp_updates).reset


def test_a_bounded_read_is_marked_rather_than_passed_off_as_complete(tmp_path):
    """The fleet measured ~113 MB. A read that quietly swallowed a 22 MB session would
    be the thing this app exists not to do."""
    records = OMP_HEAD + [
        {
            "type": "message",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "x" * 500}]},
        }
        for _ in range(50)
    ]
    path = _write(tmp_path, "s.jsonl", records)
    result = read_delta(path, None, omp_updates, budget=2000)
    assert result.truncated
    assert result.cursor.offset < result.cursor.size
    assert read_delta(path, result.cursor, omp_updates).cursor.offset == result.cursor.size


def test_a_half_written_final_line_is_left_for_next_time(tmp_path):
    """The agent is mid-write. Half a record is not a record."""
    path = _write(tmp_path, "s.jsonl", OMP_HEAD)
    with open(path, "a") as fh:
        fh.write('{"type": "message", "mess')
    result = read_delta(path, None, omp_updates)
    assert result.cursor.offset == os.path.getsize(path) - len('{"type": "message", "mess')


# -- reading backward: the last words ------------------------------------------


def _said(text):
    return {
        "type": "message",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def test_a_tail_read_returns_the_last_records_and_never_a_cut_one(tmp_path):
    """A forward read stops at its budget, so it cannot reach the last words of a long
    session. The seek lands mid-record; that record is dropped, not half-parsed."""
    path = _write(
        tmp_path, "s.jsonl", OMP_HEAD + [_said(f"{i:03d}" + "x" * 300) for i in range(100)]
    )
    line = len(json.dumps(_said("000" + "x" * 300))) + 1
    result = OmpAdapter().read_tail(path, budget=3 * line + line // 2)
    texts = [u["content"]["text"][:3] for u in result.updates]
    assert texts == ["097", "098", "099"]
    assert result.truncated


def test_a_tail_read_over_the_whole_file_is_not_marked_truncated(tmp_path):
    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [_said("only")])
    result = ClaudeAdapter().read_tail(path, budget=1 << 20)
    assert not result.truncated


def test_a_tail_read_leaves_a_half_written_final_line_alone(tmp_path):
    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [_said("done")])
    with open(path, "a") as fh:
        fh.write('{"type": "message", "mess')
    result = PiAdapter().read_tail(path, budget=1 << 20)
    assert [u["content"]["text"] for u in result.updates] == ["done"]


# -- normalizing into one vocabulary --------------------------------------------


def test_both_agents_normalize_into_the_same_update_vocabulary():
    """Stream for the present, file for the past — one model, two producers."""
    claude = claude_updates(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "hello"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Bash",
                        "input": {"command": "ls"},
                    },
                ]
            },
        }
    )
    omp = omp_updates(
        {
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "hello"},
                    {
                        "type": "toolCall",
                        "id": "call_1",
                        "name": "bash",
                        "arguments": {"command": "ls"},
                    },
                ],
            },
        }
    )
    assert [u["sessionUpdate"] for u in claude] == [u["sessionUpdate"] for u in omp]
    assert claude[1]["rawInput"] == omp[1]["rawInput"] == {"command": "ls"}


def test_omp_closes_a_tool_call_with_a_message_role_not_a_content_block():
    """Measured: 129 `toolCall` blocks and zero `toolResult` blocks — the completion is
    a message role, and the id it closes sits on the message."""
    out = omp_updates(
        {
            "type": "message",
            "message": {
                "role": "toolResult",
                "toolCallId": "call_1",
                "toolName": "read",
                "content": "...",
            },
        }
    )
    assert out == [
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "call_1",
            "title": "read",
            "status": "completed",
            "rawOutput": "...",
        }
    ]


def test_an_omp_message_whose_content_is_a_string_is_still_read():
    """Measured in the live fleet: one record does this, and it failed the whole read."""
    out = omp_updates({"type": "message", "message": {"role": "user", "content": "hello"}})
    assert out == [
        {
            "sessionUpdate": "user_message_chunk",
            "provenance": "unknown",
            "content": {"type": "text", "text": "hello"},
        }
    ]


def test_an_unmatched_tool_call_is_the_running_now_signal():
    """A call is written before it executes — measured gaps of 11.87 s and 10.02 s on a
    `sleep 10` probe. Unmatched means in flight."""
    updates = [
        {"sessionUpdate": "tool_call", "toolCallId": "a"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "a", "status": "completed"},
        {"sessionUpdate": "tool_call", "toolCallId": "b"},
    ]
    assert in_flight(updates) == ["b"]


def test_a_matched_tool_call_is_not_in_flight_however_old_it_is():
    """The failure this guards: a finished session once reported as stalled for five
    hours, because the last start was read as in-flight without pairing it."""
    updates = [
        {"sessionUpdate": "tool_call", "toolCallId": "a"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "a", "status": "failed"},
    ]
    assert in_flight(updates) == []


def test_a_tail_read_that_starts_on_a_record_boundary_keeps_that_record(tmp_path):
    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [_said("a"), _said("b")])
    line = len(json.dumps(_said("b"))) + 1
    result = OmpAdapter().read_tail(path, budget=line)
    assert [u["content"]["text"] for u in result.updates] == ["b"]


# -- what an agent reports about itself -----------------------------------------


def test_both_agents_report_their_own_title_as_a_session_info_update():
    """`claude` appends `ai-title` records; `omp` rewrites a title slot at line 1. Both
    become ACP's `session_info_update`, so the title stays in the one vocabulary."""
    claude = claude_updates({"type": "ai-title", "aiTitle": "Fix the cache"})
    omp = omp_updates({"type": "title", "title": "Fix the cache", "pad": "  "})
    expected = [{"sessionUpdate": "session_info_update", "title": "Fix the cache"}]
    assert claude == omp == expected


def test_an_empty_title_slot_reports_no_title():
    assert omp_updates({"type": "title", "title": "", "pad": " " * 200}) == []


# -- compaction -----------------------------------------------------------------

SUMMARY = "This session is being continued from a previous conversation that ran out of context."


def test_a_claude_compact_boundary_is_a_compaction():
    record = {
        "type": "system",
        "subtype": "compact_boundary",
        "content": "Conversation compacted",
        "compactMetadata": {"trigger": "manual", "preTokens": 247226},
    }
    assert claude_updates(record) == [{"sessionUpdate": "compaction"}]


def test_a_claude_compact_summary_is_a_compaction_not_the_human_speaking():
    """Measured: claude files the model's summary as a `type: user` record."""
    as_string = {
        "type": "user",
        "isCompactSummary": True,
        "isVisibleInTranscriptOnly": True,
        "message": {"role": "user", "content": SUMMARY},
    }
    as_blocks = {
        **as_string,
        "message": {"role": "user", "content": [{"type": "text", "text": SUMMARY}]},
    }
    expected = [{"sessionUpdate": "compaction", "content": {"type": "text", "text": SUMMARY}}]
    assert claude_updates(as_string) == claude_updates(as_blocks) == expected


def test_other_claude_system_records_are_still_dropped():
    assert claude_updates({"type": "system", "subtype": "turn_duration"}) == []


def test_an_omp_compaction_is_a_compaction_with_its_summary():
    record = {
        "type": "compaction",
        "id": "6f1262ee",
        "summary": SUMMARY,
        "shortSummary": "Archived 142,871 chars",
        "firstKeptEntryId": "3ad08820",
        "tokensBefore": 232427,
    }
    assert omp_updates(record) == [
        {"sessionUpdate": "compaction", "content": {"type": "text", "text": SUMMARY}}
    ]


def test_an_update_carries_the_time_its_record_was_written_not_the_read_time(tmp_path):
    """The Quote needs a timestamp, and the file mtime is the time of the *last* write,
    which is any record but this one."""
    record = {**_said("hi"), "timestamp": "2026-10-02T11:08:47.500Z"}
    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [record])
    (update,) = OmpAdapter().read_tail(path).updates
    assert update["_meta"]["timestamp"] == 1790939327.5
    (update,) = read_delta(path, None, omp_updates).updates
    assert update["_meta"]["timestamp"] == 1790939327.5


def test_a_claude_process_with_no_transcript_yet_has_no_path_not_its_pid_file(
    tmp_path,
    monkeypatch,
):
    """Before its first turn a `claude` has a pid file and no `.jsonl`. The pid file is
    not a transcript, so the session is found with no path at all."""
    monkeypatch.setenv("HOME", str(tmp_path))
    beats = tmp_path / ".claude" / "sessions"
    beats.mkdir(parents=True)
    (beats / "321.json").write_text(json.dumps({"sessionId": "s-new", "cwd": "/w"}))
    adapter = ClaudeAdapter()

    found = adapter.recognize_process(ProcessHandle(pid=321, argv=("claude",)))
    assert found is not None and found.agent_session_id == "s-new"
    assert found.path is None

    project = tmp_path / ".claude" / "projects" / "-w"
    project.mkdir(parents=True)
    (project / "s-new.jsonl").write_text("{}\n")
    found = adapter.recognize_process(ProcessHandle(pid=321, argv=("claude",)))
    assert found is not None and found.path == str(project / "s-new.jsonl")


def test_a_claude_process_that_never_keeps_a_session_is_not_a_session(
    tmp_path,
    monkeypatch,
):
    """hage's own model calls run `claude -p --no-session-persistence`: they publish a
    pid file but can never have a transcript, so the sweep must not adopt them."""
    monkeypatch.setenv("HOME", str(tmp_path))
    beats = tmp_path / ".claude" / "sessions"
    beats.mkdir(parents=True)
    (beats / "321.json").write_text(json.dumps({"sessionId": "s-call", "cwd": "/tmp"}))
    argv = ("claude", "-p", "--model", "claude-sonnet-5", "--no-session-persistence")

    assert ClaudeAdapter().recognize_process(ProcessHandle(pid=321, argv=argv)) is None


def test_a_handle_names_its_parent_so_hage_knows_its_own_agents(monkeypatch):
    """hage runs agents itself; only a process outside its own tree is a second writer."""
    import subprocess

    from hage import discovery

    out = "  101     1 00:10 /usr/bin/claude --resume x\n  202   101 00:05 node /x/acp.js\n"
    monkeypatch.setattr(
        discovery, "_run", lambda argv, timeout: subprocess.CompletedProcess(argv, 0, out)
    )
    handles = {h.pid: (h.ppid, h.argv) for h in discovery.sweep([])}
    assert handles == {
        101: (1, ("/usr/bin/claude", "--resume", "x")),
        202: (101, ("node", "/x/acp.js")),
    }


def test_a_claude_session_wrote_when_its_subagent_last_wrote(tmp_path):
    """Measured: claude's parent transcript stops while a subagent works in its own file."""
    path = _write(tmp_path, "s.jsonl", CLAUDE_IDLE)
    (tmp_path / "s" / "subagents").mkdir(parents=True)
    _write(
        tmp_path / "s" / "subagents",
        "agent-a1.jsonl",
        [
            {
                "type": "assistant",
                "timestamp": "2026-09-23T10:00:00.000Z",
                "isSidechain": True,
                "message": {"content": [{"type": "text", "text": "still at it"}]},
            }
        ],
    )
    source = ClaudeAdapter().files
    assert source.wrote(path) == SAID_TS + 86400
    assert source.read(path, None).activity_at == SAID_TS + 86400
    assert source.read_tail(path).activity_at == SAID_TS + 86400


def test_an_omp_session_wrote_when_its_nested_subagent_last_wrote(tmp_path):
    """Measured 17.4.0: the parent waits on `hub` and writes nothing while `Outer` works."""
    said = {
        "type": "message",
        "timestamp": SAID_AT,
        "message": {"role": "assistant", "content": "waiting"},
    }
    path = _write(tmp_path, "s.jsonl", OMP_HEAD + [said])
    (tmp_path / "s" / "Outer").mkdir(parents=True)
    _write(tmp_path / "s", "Outer.jsonl", OMP_HEAD + [said])
    _write(
        tmp_path / "s" / "Outer",
        "Outer.Inner.jsonl",
        OMP_HEAD + [{**said, "timestamp": "2026-09-23T10:00:00.000Z"}],
    )
    assert OmpAdapter().files.wrote(path) == SAID_TS + 86400


def test_the_process_table_reads_each_age_from_ps(monkeypatch):
    import subprocess

    from hage import discovery

    out = "  7     1 1-02:03:04 /x/bin/hage watch sid\n  8     7 00:00:09 node\n"
    monkeypatch.setattr(
        discovery, "_run", lambda argv, timeout: subprocess.CompletedProcess(argv, 0, out)
    )
    assert discovery.table() == [
        discovery.Process(7, 1, 93784, ("/x/bin/hage", "watch", "sid")),
        discovery.Process(8, 7, 9, ("node",)),
    ]


def test_a_ps_that_fails_after_printing_its_rows_is_not_read(monkeypatch, tmp_path):
    import shutil

    from hage import discovery

    (tmp_path / "ps").write_text(f'#!/bin/sh\n{shutil.which("ps")} "$@"\nexit 1\n')
    (tmp_path / "ps").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert discovery.table() is None


def test_the_sweep_and_the_process_maps_are_none_when_ps_fails_after_its_rows(monkeypatch):
    import subprocess

    from hage import discovery

    out = {"ps": "  7     1 00:10 /usr/bin/claude\n  8     7 00:05 node\n", "lsof": ""}
    monkeypatch.setattr(
        discovery, "_run", lambda argv, timeout: subprocess.CompletedProcess(argv, 1, out[argv[0]])
    )
    assert discovery.table() is None
    assert discovery.sweep([]) is None
    assert discovery.processes() is None
    assert discovery.parents() is None


def test_the_sweep_and_the_process_maps_are_none_when_ps_does_not_run(monkeypatch):
    from hage import discovery

    monkeypatch.setattr(discovery, "_run", lambda argv, timeout: None)
    assert discovery.sweep([]) is None
    assert discovery.processes() is None
    assert discovery.parents() is None


def test_a_long_command_line_is_read_whole_in_a_narrow_terminal(monkeypatch):
    import subprocess
    import sys

    from hage import discovery

    monkeypatch.setenv("COLUMNS", "40")
    long_arg = "x" * 300
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", long_arg, "hage", "daemon"]
    )
    try:
        assert discovery.argv_of(child.pid)[-3:] == (long_arg, "hage", "daemon")
    finally:
        child.kill()
        child.wait()
