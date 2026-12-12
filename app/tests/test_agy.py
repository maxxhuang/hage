"""agy: identity from the path, a normalizer for id-less tool calls, and a lock as liveness."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from hage.adapters.base import ProcessHandle
from hage.adapters.transcripts import in_flight
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.agy.transcripts import agy_identity, agy_updates
from hage.inference import render

FIXTURE = Path(__file__).parent / "fixtures" / "agy"
ID = "0f1d2c3b-4a59-4687-9a1b-2c3d4e5f6a7b"
FOREIGN_ID = "99999999-0000-4000-8000-000000000419"
NEW_ID = "new-conv"


def home(tmp_path: Path) -> Path:
    root = tmp_path / "antigravity-cli"
    shutil.copytree(FIXTURE, root)
    return root


# The measured DDL of agy 1.2.17 (`docs/research/agy-title-storage.md` section 2).
SUMMARIES_DDL = """CREATE TABLE `conversation_summaries` (
  `conversation_id` text, `title` text NOT NULL DEFAULT "", `preview` text NOT NULL DEFAULT "",
  `step_count` integer NOT NULL DEFAULT 0, `last_modified_time` datetime NOT NULL,
  `workspace_uris` text NOT NULL, `status` text NOT NULL DEFAULT "",
  `source` text NOT NULL DEFAULT "", `project_id` text NOT NULL DEFAULT "",
  `agent_name` text NOT NULL DEFAULT "", `parent_conversation_id` text NOT NULL DEFAULT "",
  `nesting_depth` integer NOT NULL DEFAULT 0, `battle_id` text NOT NULL DEFAULT "",
  `winning_conversation_id` text NOT NULL DEFAULT "", `not_fully_idle` numeric NOT NULL DEFAULT false,
  `killed` numeric NOT NULL DEFAULT false, `last_user_input_time` datetime NOT NULL,
  `last_user_input_step_index` integer NOT NULL DEFAULT -1, `app_data_dir` text NOT NULL DEFAULT "",
  raw_summary BLOB, group_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (`conversation_id`))"""


def summaries(root: Path, ddl: str = SUMMARIES_DDL) -> sqlite3.Connection:
    """A live agy holds the database open in WAL mode; the returned writer stands in for it."""
    db = sqlite3.connect(root / "conversation_summaries.db", isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute(ddl)
    return db


def summarize(
    db: sqlite3.Connection,
    conversation_id: str,
    title: str = "",
    workspace_uris: str = '["file:///work/summary"]',
) -> None:
    db.execute(
        "INSERT OR REPLACE INTO conversation_summaries (conversation_id, title, workspace_uris,"
        " last_modified_time, last_user_input_time) VALUES (?, ?, ?, '', '')",
        (conversation_id, title, workspace_uris),
    )


def transcript(root: Path, conversation_id: str = ID) -> Path:
    return root / "brain" / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"


def test_the_id_is_the_brain_directory_and_the_cwd_comes_from_history(tmp_path):
    root = home(tmp_path)
    assert agy_identity(str(transcript(root))) == (ID, "/work/fixture")
    assert agy_identity(str(root / "history.jsonl")) == (None, None)


def test_a_print_run_has_no_history_so_its_cwd_is_unknown(tmp_path):
    root = home(tmp_path)
    other = transcript(root, "99999999-0000-4000-8000-000000000000")
    other.parent.mkdir(parents=True)
    shutil.copy(transcript(root), other)
    assert agy_identity(str(other)) == ("99999999-0000-4000-8000-000000000000", None)
    found = {d.agent_session_id: d.cwd for d in AgyAdapter(home=str(root)).enumerate_sessions(None)}
    # Unknown, not the transcript's directory.
    assert found["99999999-0000-4000-8000-000000000000"] == ""


def test_only_the_transcript_is_enumerated(tmp_path):
    """agy keeps `transcript_full.jsonl` beside it, and an agent may write any `.jsonl`
    into its `scratch/` directory."""
    root = home(tmp_path)
    logs = transcript(root).parent
    (logs / "transcript_full.jsonl").write_text((logs / "transcript.jsonl").read_text())
    (root / "brain" / ID / "scratch").mkdir()
    (root / "brain" / ID / "scratch" / "data.jsonl").write_text("{}\n")
    found = list(AgyAdapter(home=str(root)).enumerate_sessions(None))
    assert [(d.agent_session_id, Path(d.path).name, d.cwd) for d in found] == [
        (ID, "transcript.jsonl", "/work/fixture")
    ]


def test_the_user_words_are_unwrapped_from_the_request_tag():
    [update] = agy_updates(
        {
            "type": "USER_INPUT",
            "step_index": 0,
            "content": "<USER_REQUEST>\nFix it\n</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>\ntime\n</ADDITIONAL_METADATA>",
        }
    )
    assert update["content"]["text"] == "Fix it"


def test_a_call_is_closed_by_the_step_after_it_and_its_arguments_are_decoded(tmp_path):
    root = home(tmp_path)
    updates = AgyAdapter(home=str(root)).read_session(str(transcript(root)), None).updates
    calls = [
        (u["toolCallId"], u["title"], u["rawInput"].get("CommandLine"))
        for u in updates
        if u["sessionUpdate"] == "tool_call"
    ]
    ends = [
        (u["toolCallId"], u["status"]) for u in updates if u["sessionUpdate"] == "tool_call_update"
    ]
    assert calls == [
        ("2", "run_command", "pytest -q"),
        ("4", "view_file", None),
        ("5", "run_command", "npm run watch"),
    ]
    # A tool agy moved to the background no longer holds the turn.
    assert ends == [("2", "completed"), ("4", "failed"), ("5", "completed")]
    assert in_flight(updates) == []
    assert "tool start view_file: Viewing the failing test" in render(updates)


def test_a_call_with_no_result_yet_is_in_flight():
    """Measured: the planner record is on disk about 7 s before the result of `sleep 8`."""
    planner = {
        "type": "PLANNER_RESPONSE",
        "step_index": 1,
        "created_at": "2026-10-07T10:00:01Z",
        "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"sleep 8"'}}],
    }
    assert in_flight(agy_updates(planner)) == ["2"]


def test_a_checkpoint_is_a_compaction_with_its_summary():
    """Measured: 517 of 519 CHECKPOINT records open with agy's "have been truncated" line."""
    summary = (
        "{{ CHECKPOINT 1 }}\n **The earlier parts of this conversation have been "
        "truncated due to its long length.**"
    )
    [update] = agy_updates(
        {
            "step_index": 36,
            "source": "SYSTEM",
            "type": "CHECKPOINT",
            "status": "DONE",
            "created_at": "2026-08-21T20:36:29Z",
            "content": summary,
        }
    )
    assert update == {
        "sessionUpdate": "compaction",
        "content": {"type": "text", "text": summary},
        "_meta": {"timestamp": 1787344589.0},
    }


def test_created_at_becomes_the_timestamp():
    updates = agy_updates(
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 3,
            "content": "OK",
            "created_at": "2026-10-06T18:12:59Z",
        }
    )
    assert {u["_meta"]["timestamp"] for u in updates} == {1791310379.0}


def test_a_live_process_is_named_by_the_lock_it_holds(tmp_path):
    root = home(tmp_path)
    lock = root / "presence" / f"{ID}.lock"
    adapter = AgyAdapter(home=str(root))
    found = adapter.recognize_process(
        ProcessHandle(pid=56056, argv=("agy",), open_files=(str(lock),), cwd="/work/live")
    )
    assert (found.agent_session_id, found.cwd, found.pid) == (ID, "/work/live", 56056)
    assert found.path == str(transcript(root))


def test_a_resumed_process_is_named_by_its_argv_and_history_gives_the_cwd(tmp_path):
    adapter = AgyAdapter(home=str(home(tmp_path)))
    found = adapter.recognize_process(ProcessHandle(pid=7, argv=("agy", "--conversation", ID)))
    assert (found.agent_session_id, found.cwd) == (ID, "/work/fixture")


def test_a_resumed_conversation_of_another_home_is_not_this_daemons(tmp_path):
    adapter = AgyAdapter(home=str(home(tmp_path)))
    assert (
        adapter.recognize_process(ProcessHandle(pid=7, argv=("agy", "--conversation", FOREIGN_ID)))
        is None
    )
    lock = f"/elsewhere/.gemini/antigravity-cli/presence/{ID}.lock"
    assert (
        adapter.recognize_process(
            ProcessHandle(pid=7, argv=("agy", "--conversation", ID), open_files=(lock,))
        )
        is None
    )


def test_a_new_conversation_with_no_transcript_yet_is_still_live(tmp_path):
    adapter = AgyAdapter(home=str(home(tmp_path)))
    lock = f"{tmp_path}/antigravity-cli/presence/{NEW_ID}.lock"
    found = adapter.recognize_process(ProcessHandle(pid=8, argv=("agy",), open_files=(lock,)))
    assert (found.agent_session_id, found.path) == (NEW_ID, None)


def test_other_processes_are_not_agy(tmp_path):
    adapter = AgyAdapter(home=str(home(tmp_path)))
    assert adapter.recognize_process(ProcessHandle(pid=1, argv=("node", "/x/agy"))) is None
    assert adapter.recognize_process(ProcessHandle(pid=1, argv=("vim", "agy"))) is None
    assert adapter.recognize_process(ProcessHandle(pid=1, argv=("agy", "--version"))) is None


def test_hage_web_reopens_by_conversation_and_joins_on_the_id():
    adapter = AgyAdapter()
    assert adapter.resume_argv({"agentSessionId": ID}) == ["agy", "--conversation", ID]
    assert adapter.herdr_join_field == "agentSessionId"


def test_agys_own_title_is_the_reported_title(tmp_path):
    root = home(tmp_path)
    summarize(summaries(root), ID, title="Fixing The Failing Test")
    assert AgyAdapter(home=str(root)).reported_title(ID) == "Fixing The Failing Test"


def test_an_empty_title_is_no_title(tmp_path):
    root = home(tmp_path)
    summarize(summaries(root), ID, title="")
    adapter = AgyAdapter(home=str(root))
    assert adapter.reported_title(ID) is None
    assert adapter.reported_title("not-a-conversation") is None


def test_a_print_run_gets_its_cwd_from_agys_summary(tmp_path):
    root = home(tmp_path)
    other = "99999999-0000-4000-8000-000000000000"
    transcript(root, other).parent.mkdir(parents=True)
    shutil.copy(transcript(root), transcript(root, other))
    db = summaries(root)
    summarize(db, other, workspace_uris='["file:///work/print%20run", "file:///work/second"]')
    summarize(db, ID, workspace_uris='["file:///work/summary"]')
    adapter = AgyAdapter(home=str(root))
    found = {d.agent_session_id: d.cwd for d in adapter.enumerate_sessions(None)}
    # history.jsonl still wins where it has the conversation.
    assert found == {other: "/work/print run", ID: "/work/fixture"}
    resumed = adapter.recognize_process(ProcessHandle(pid=9, argv=("agy", "--conversation", other)))
    assert resumed.cwd == "/work/print run"


def test_a_changed_format_gives_no_title_and_no_cwd_and_says_so_once(tmp_path, caplog):
    root = home(tmp_path)
    renamed = SUMMARIES_DDL.replace("`title` text", "`name` text").replace(
        "`workspace_uris` text", "`workspaces` text"
    )
    db = summaries(root, renamed)
    db.execute(
        "INSERT INTO conversation_summaries (conversation_id, name, workspaces,"
        " last_modified_time, last_user_input_time) VALUES (?, 'T', '[]', '', '')",
        (ID,),
    )
    adapter = AgyAdapter(home=str(root))
    other = "99999999-0000-4000-8000-000000000000"
    (root / "conversations").mkdir(exist_ok=True)
    (root / "conversations" / f"{other}.db").touch()
    with caplog.at_level("WARNING"):
        assert adapter.reported_title(ID) is None
        assert adapter.reported_title(ID) is None
        resumed = adapter.recognize_process(
            ProcessHandle(pid=9, argv=("agy", "--conversation", other))
        )
    assert resumed.cwd == ""
    [record] = [r for r in caplog.records if "conversation_summaries" in r.getMessage()]
    assert "title" in record.getMessage()


def test_a_file_that_is_not_a_database_gives_no_title(tmp_path, caplog):
    root = home(tmp_path)
    (root / "conversation_summaries.db").write_bytes(b"not sqlite at all" * 100)
    with caplog.at_level("WARNING"):
        assert AgyAdapter(home=str(root)).reported_title(ID) is None


def test_a_title_written_after_the_first_read_is_seen(tmp_path):
    """agy writes the title about 1 s into the first turn, after the row exists."""
    root = home(tmp_path)
    db = summaries(root)
    summarize(db, ID)
    adapter = AgyAdapter(home=str(root))
    assert adapter.reported_title(ID) is None
    db.execute(
        "UPDATE conversation_summaries SET title = 'Late Title' WHERE conversation_id = ?", (ID,)
    )
    assert (root / "conversation_summaries.db-wal").stat().st_size > 0
    assert adapter.reported_title(ID) == "Late Title"


def test_agy_names_a_model_or_effort_it_refuses_at_a_prompt() -> None:
    # The texts agy 1.5.8 printed for a bad value (docs/research/agy-models.md §2, 2026-11-14).
    refused = [
        "model nonsense is not recognized as a known model or custom model in settings",
        'gemini-4-argon has no "xhigh" effort (available: low, medium, high)',
        'invalid --effort "nonsense" (valid: low, medium, high, xhigh, max)',
        "--model gemini-4-argon-low conflicts with --effort=high",
    ]
    adapter = AgyAdapter()
    assert all(adapter.config_refusal(text) for text in refused)


def test_agy_keeps_a_held_value_for_a_failure_that_is_not_its_config() -> None:
    not_config = [
        "Error: timed out waiting for available models",
        "/model failed: no model configuration is available for this account",
        "agy exited with code 1",
    ]
    adapter = AgyAdapter()
    assert not any(adapter.config_refusal(text) for text in not_config)
