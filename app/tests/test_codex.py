"""codex: rollouts under `sessions/YYYY/MM/DD`, a normalizer for its response items, and a
shared daemon that holds many threads with no terminal (#381, #385)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from hage.adapters.base import OperationUnavailable, ProcessHandle
from hage.adapters.transcripts import in_flight
from hage.extensions.codex import titles as codex_titles
from hage.extensions.codex.adapter import NO_UPDATE_CHECK, CodexAdapter, codex_daemon_found
from hage.extensions.codex.transcripts import codex_identity

FIXTURE = Path(__file__).parent / "fixtures" / "codex" / "transcript.jsonl"
ID = "01a18c99-0000-7000-8000-00000000c0de"


def rollout(
    home: Path,
    thread_id: str = ID,
    source: Path = FIXTURE,
    day: str = "2026/10/30",
    head: dict | None = None,
) -> Path:
    path = home / "sessions" / day / f"rollout-2026-10-30T18-00-00-{thread_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = source.read_text().splitlines(keepends=True)
    first = json.loads(lines[0])
    first["payload"] = {
        **first["payload"],
        "id": thread_id,
        "session_id": thread_id,
        **(head or {}),
    }
    path.write_text(json.dumps(first, separators=(",", ":")) + "\n" + "".join(lines[1:]))
    return path


def updates(path: Path = FIXTURE) -> list[dict]:
    return CodexAdapter(home=str(path.parent)).read_session(str(path), None).updates


def kinds(found: list[dict], kind: str) -> list[dict]:
    return [u for u in found if u.get("sessionUpdate") == kind]


def said(found: list[dict]) -> list[tuple[str, str]]:
    return [
        (u["content"]["text"][:24], u["provenance"]) for u in kinds(found, "user_message_chunk")
    ]


def test_the_id_and_cwd_come_from_the_session_meta_head():
    assert codex_identity(str(FIXTURE)) == (ID, "/work/codex-fixture")


def test_who_wrote_each_user_message_comes_from_codexs_provenance():
    assert said(updates()) == [
        ("# AGENTS.md instructions", "injected"),
        ("<environment_context>\n  ", "injected"),
        ("List the files, then add", "human"),
        ("Hook context: the wiki i", "injected"),
        ("Run sleep 30.", "human"),
        ("Also say the word steer.", "human"),
        ("<subagent_notification>\n", "follow-up"),
        ("status", "human"),
    ]


def test_the_base_instructions_and_the_turn_items_are_not_said_twice():
    found = updates()
    texts = [u["content"]["text"] for u in found if "content" in u]
    assert not any("base instructions" in t for t in texts)
    assert texts.count("List the files, then add notes.txt.") == 1
    assert texts.count("I will list the files.") == 1


def test_every_call_is_paired_by_its_call_id_and_ends():
    found = updates()
    calls = kinds(found, "tool_call")
    assert [c["title"] for c in calls] == [
        "exec",
        "exec_command",
        "exec",
        "apply_patch",
        "web_search_call",
        "exec_command",
    ]
    assert in_flight(found) == []
    ended = {u["toolCallId"]: u["rawOutput"] for u in kinds(found, "tool_call_update")}
    assert ended["call_cat"].endswith("notes\n")
    assert ended["call_exec_ls"].startswith("Script completed")


def test_a_code_mode_command_and_a_patch_give_the_feed_its_evidence():
    calls = {c["toolCallId"]: c for c in kinds(updates(), "tool_call")}
    shell = calls["call_exec_ls"]
    assert (shell["effect"], shell["rawInput"]["cmd"], shell["rawInput"]["workdir"]) == (
        "run",
        "ls -la > listing.txt",
        "/work/codex-fixture",
    )
    patch = calls["call_exec_patch"]
    assert (patch["effect"], patch["write"], patch["paths"]) == (
        "write",
        "part",
        ["/work/codex-fixture/notes.txt", "/work/codex-fixture/README.md"],
    )
    assert (
        calls["call_patch"]["effect"],
        calls["call_patch"]["write"],
        calls["call_patch"]["paths"],
    ) == ("write", "whole", ["todo.md"])
    assert calls["call_cat"]["rawInput"] == {
        "cmd": "cat listing.txt",
        "workdir": "/work/codex-fixture/sub",
        "yield_time_ms": 1000,
    }
    assert calls["call_cat"]["_meta"]["cwd"] == "/work/codex-fixture/sub"


def test_turns_end_completed_interrupted_and_with_an_error():
    assert [u["reason"] for u in kinds(updates(), "turn_end")] == [
        "completed",
        "interrupted",
        "error",
    ]


def test_a_compaction_has_no_summary_text_and_keeps_no_user_message():
    found = updates()
    (compaction,) = kinds(found, "compaction")
    assert "content" not in compaction
    assert said(found).count(("List the files, then add", "human")) == 1


def test_reasoning_summary_is_a_thought_and_the_answer_is_agent_text():
    found = updates()
    assert [u["content"]["text"] for u in kinds(found, "agent_thought_chunk")] == [
        "**Listing files**"
    ]
    assert [u["content"]["text"] for u in kinds(found, "agent_message_chunk")] == [
        "I will list the files.",
        "Done: notes.txt is there.",
    ]


def test_a_subagents_rollout_and_other_files_are_not_sessions(tmp_path):
    rollout(tmp_path)
    rollout(
        tmp_path,
        "01a18c99-0000-7000-8000-0000000c41d0",
        head={"source": {"subagent": {"thread_spawn": {"parent_thread_id": ID}}}},
    )
    rollout(
        tmp_path,
        "01a18c99-0000-7000-8000-00000000a0d1",
        head={"source": {"subagent": {"other": "guardian"}}},
    )
    (tmp_path / "sessions" / "2026" / "10" / "30" / "notes.jsonl").write_text("{}\n")
    (tmp_path / "sessions" / "stray.jsonl").write_text("{}\n")
    found = list(CodexAdapter(home=str(tmp_path)).enumerate_sessions(None))
    assert [(d.agent_session_id, d.cwd) for d in found] == [(ID, "/work/codex-fixture")]


# The `threads` columns hage reads, from the measured `state_5.sqlite` (sqlx migration 62).
THREADS_DDL = (
    "CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT,"
    " title TEXT, name TEXT, cli_version TEXT)"
)


def state_db(home: Path, ddl: str = THREADS_DDL, **names: str) -> None:
    db = sqlite3.connect(home / "state_5.sqlite", isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(ddl)
    for thread_id, name in names.items():
        db.execute("INSERT INTO threads (id, name) VALUES (?, ?)", (thread_id, name))
    db.close()


def index(home: Path, *lines: tuple[str, str]) -> None:
    with (home / "session_index.jsonl").open("a") as fh:
        for thread_id, name in lines:
            fh.write(
                json.dumps(
                    {"id": thread_id, "thread_name": name, "updated_at": "2026-10-30T10:13:18Z"}
                )
                + "\n"
            )


def test_the_title_is_the_last_index_line_for_the_thread(tmp_path):
    index(tmp_path, (ID, "Capture CODEX environment"), ("other", "x"), (ID, "hage probe title"))
    state_db(tmp_path, **{ID: "an older name"})
    assert CodexAdapter(home=str(tmp_path)).reported_title(ID) == "hage probe title"


def test_a_thread_the_index_lacks_takes_its_name_from_the_state_db(tmp_path):
    """5 of 24 named threads had no index line (measured 2026-10-30)."""
    index(tmp_path, ("other", "x"))
    state_db(tmp_path, **{ID: "Check current project status"})
    adapter = CodexAdapter(home=str(tmp_path))
    assert adapter.reported_title(ID) == "Check current project status"
    assert adapter.reported_title("unknown") is None


def test_a_state_db_without_the_name_column_gives_no_title_and_a_doctor_warning(tmp_path):
    state_db(tmp_path, ddl="CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT)")
    adapter = CodexAdapter(home=str(tmp_path))
    assert adapter.reported_title(ID) is None
    found = codex_titles.db_found(str(tmp_path))
    assert found.state == "broken"
    assert found.reason.startswith("threads has no name")


DAEMON = (
    "/u/.codex/packages/app-server-daemon/releases/0.166.0-aarch64-apple-darwin/bin/codex",
    "app-server",
    "--listen",
    "unix://",
    "--analytics-default-enabled",
    "--managed-daemon",
)
OTHER = "01a18c99-0000-7000-8000-0000000000b2"
PREWARM = "01a18c99-0000-7000-8000-0000000000c3"


def held(home: Path, *thread_ids: str) -> tuple[str, ...]:
    """What `lsof` gives for a writer: a lock per thread, and the rollout once it exists."""
    files = []
    for thread_id in thread_ids:
        files.append(str(home / "thread-writer-locks" / f"{thread_id}.lock"))
        path = (
            home
            / "sessions"
            / "2026"
            / "10"
            / "30"
            / f"rollout-2026-10-30T18-00-00-{thread_id}.jsonl"
        )
        if path.exists():
            files.append(str(path))
    return tuple(files)


def test_the_shared_daemon_holds_many_threads_and_shows_none_of_them_in_a_terminal(tmp_path):
    rollout(tmp_path)
    rollout(tmp_path, OTHER)
    adapter = CodexAdapter(home=str(tmp_path))
    handle = ProcessHandle(
        pid=40204, argv=DAEMON, ppid=1, open_files=held(tmp_path, ID, OTHER, PREWARM)
    )
    found = adapter.recognize_processes(handle)
    # The auto-review prewarm thread holds a lock and never gets a rollout: not a session.
    assert sorted((d.agent_session_id, d.pid, d.terminal) for d in found) == [
        (OTHER, 40204, "none"),
        (ID, 40204, "none"),
    ]
    assert {d.cwd for d in found} == {"/work/codex-fixture"}
    assert adapter.recognize_process(handle) in found


def test_a_writers_subagent_and_auto_review_threads_are_not_sessions(tmp_path):
    rollout(tmp_path)
    rollout(
        tmp_path, OTHER, head={"source": {"subagent": {"thread_spawn": {"parent_thread_id": ID}}}}
    )
    rollout(tmp_path, PREWARM, head={"source": {"subagent": {"other": "guardian"}}})
    handle = ProcessHandle(
        pid=78555,
        argv=("codex", "app-server", "--stdio"),
        open_files=held(tmp_path, ID, OTHER, PREWARM),
    )
    found = CodexAdapter(home=str(tmp_path)).recognize_processes(handle)
    assert [d.agent_session_id for d in found] == [ID]


def test_a_subagents_rollout_that_the_writer_holds_is_no_session(tmp_path):
    """#410: `codex exec` holds its children's locks and rollouts too (10 child threads were
    stored as foreign sessions on 2026-10-31); a child is part of its parent (#232)."""
    rollout(tmp_path)
    rollout(
        tmp_path,
        OTHER,
        head={
            "source": {
                "subagent": {
                    "thread_spawn": {
                        "parent_thread_id": ID,
                        "depth": 1,
                        "agent_path": "/root/probe",
                    }
                }
            }
        },
    )
    handle = ProcessHandle(
        pid=38341, argv=("codex", "exec", "go"), open_files=held(tmp_path, ID, OTHER)
    )
    found = CodexAdapter(home=str(tmp_path)).recognize_processes(handle)
    assert [d.agent_session_id for d in found] == [ID]


def test_a_rollout_with_no_head_yet_is_decided_once_its_head_is_written(tmp_path):
    guardian = rollout(tmp_path, OTHER, head={"source": {"subagent": {"other": "guardian"}}})
    head = guardian.read_text()
    guardian.write_text("")
    adapter = CodexAdapter(home=str(tmp_path))
    handle = ProcessHandle(
        pid=78555, argv=("codex", "app-server", "--stdio"), open_files=held(tmp_path, OTHER)
    )
    assert adapter.recognize_processes(handle) == []
    guardian.write_text(head)
    assert adapter.recognize_processes(handle) == []


def test_a_tui_with_no_daemon_writes_its_own_thread_in_its_terminal(tmp_path):
    rollout(tmp_path)
    handle = ProcessHandle(
        pid=38341,
        argv=("codex", "--no-daemon", "-s", "workspace-write"),
        open_files=held(tmp_path, ID, PREWARM),
    )
    (found,) = CodexAdapter(home=str(tmp_path)).recognize_processes(handle)
    assert (found.agent_session_id, found.pid, found.terminal) == (ID, 38341, "own")


def test_a_resumed_tui_on_the_daemon_is_the_threads_terminal_but_not_its_writer(tmp_path):
    path = rollout(tmp_path)
    handle = ProcessHandle(pid=26652, argv=("codex", "resume", "-m", "gpt-6.1", ID))
    (found,) = CodexAdapter(home=str(tmp_path)).recognize_processes(handle)
    assert (found.agent_session_id, found.pid, found.terminal, found.path) == (
        ID,
        26652,
        "view",
        str(path),
    )


def test_a_tui_with_no_id_and_the_daemons_updater_name_no_session(tmp_path):
    rollout(tmp_path)
    adapter = CodexAdapter(home=str(tmp_path))
    tui = ProcessHandle(pid=26652, argv=("codex", "-s", "workspace-write"))
    assert adapter.recognize_processes(tui) == []
    assert adapter.process_signature.matches(tui)
    updater = ProcessHandle(pid=26688, argv=(DAEMON[0], "app-server", "daemon", "pid-update-loop"))
    assert not adapter.process_signature.matches(updater)
    assert adapter.recognize_processes(ProcessHandle(pid=1, argv=("claude",))) == []


def test_a_codex_sandbox_and_a_foreign_app_server_are_told_apart():
    """`codex sandbox …` runs one command for a session; an app-server can hold threads (#418)."""
    signature = CodexAdapter().process_signature
    sandbox = "/Applications/ChatGPT.app/Contents/Resources/codex"
    assert not signature.matches(ProcessHandle(pid=60415, argv=(sandbox, "sandbox", "-c", "x")))
    assert signature.matches(
        ProcessHandle(pid=61617, argv=(sandbox, "app-server", "--listen", "stdio://"))
    )


@pytest.mark.parametrize(
    ("files", "matches"),
    [
        ((), False),
        (("/scratch/thread-writer-locks/prewarm.lock",), False),
        (("/scratch/sessions/2026/11/10/rollout-test.jsonl",), True),
    ],
)
def test_a_managed_daemon_matches_only_when_it_holds_a_rollout(files, matches):
    handle = ProcessHandle(pid=40204, argv=DAEMON, open_files=files)
    assert CodexAdapter().process_signature.matches(handle) is matches


def test_a_tui_with_managed_daemon_in_its_prompt_still_matches():
    handle = ProcessHandle(pid=40204, argv=("codex", "--managed-daemon"))
    assert CodexAdapter().process_signature.matches(handle)


def test_hages_own_codex_terminals_run_with_no_daemon_and_state_the_mode():
    adapter = CodexAdapter()
    assert adapter.resume_argv({"agentSessionId": ID}) == ["codex", "resume", "--no-daemon", ID]
    start = adapter.pane_start(mode=None, prompt="hi")
    assert start.argv == [
        "codex",
        "--no-daemon",
        *NO_UPDATE_CHECK,
        "-a",
        "on-request",
        "-s",
        "workspace-write",
        "-c",
        'approvals_reviewer="auto_review"',
        "hi",
    ]
    assert (start.agent_session_id, start.mode) == (None, "auto")
    gated = adapter.pane_start(mode="default", prompt=None, resume=ID)
    assert gated.argv == [
        "codex",
        "resume",
        "--no-daemon",
        *NO_UPDATE_CHECK,
        "-a",
        "on-request",
        "-s",
        "workspace-write",
        "-c",
        'approvals_reviewer="user"',
        ID,
    ]
    assert (gated.agent_session_id, gated.mode) == (ID, "default")
    assert adapter.pane_start(mode="bypassPermissions", prompt=None).argv[-6:] == [
        "-a",
        "never",
        "-s",
        "danger-full-access",
        "-c",
        'approvals_reviewer="user"',
    ]
    with pytest.raises(OperationUnavailable, match="no mode 'plan'"):
        adapter.pane_start(mode="plan", prompt=None)


def test_the_mode_a_codex_terminal_states_maps_back():
    adapter = CodexAdapter()
    for mode in ("auto", "default", "bypassPermissions"):
        assert adapter.terminal_mode(adapter.pane_start(mode=mode, prompt=None).argv) == mode
    assert adapter.terminal_mode(["codex", "--dangerously-bypass-approvals-and-sandbox"]) == (
        "bypassPermissions"
    )
    assert adapter.terminal_mode(["codex", "--approve-for-me"]) == "auto"
    # Under `never` nothing reaches a reviewer, so a user's argv need not state one.
    assert adapter.terminal_mode(["codex", "-a", "never", "-s", "danger-full-access"]) == (
        "bypassPermissions"
    )
    assert adapter.terminal_mode(["codex", "-s", "workspace-write"]) is None


def test_a_forks_records_start_with_its_parents_history_up_to_the_fork(tmp_path):
    """`codex exec fork` writes only `session_meta` and `thread_settings_applied`; the history
    is the parent's file up to `history_base.end_byte_offset` (measured, #375 §10)."""
    parent = rollout(tmp_path)
    lines = parent.read_bytes().splitlines(keepends=True)
    cut = sum(len(line) for line in lines[:6])
    fork_id = "01a18c99-0000-7000-8000-00000000f02c"
    fork = parent.with_name(f"rollout-2026-10-30T18-30-00-{fork_id}.jsonl")
    head = {
        "timestamp": "2026-10-30T10:30:00.000Z",
        "ordinal": 6,
        "type": "session_meta",
        "payload": {
            "id": fork_id,
            "cwd": "/work/codex-fixture",
            "forked_from_id": ID,
            "history_base": {"thread_id": ID, "end_ordinal_exclusive": 6, "end_byte_offset": cut},
        },
    }
    own = {
        "timestamp": "2026-10-30T10:30:01.000Z",
        "ordinal": 7,
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "after the fork"}],
        },
    }
    fork.write_text(json.dumps(head) + "\n" + json.dumps(own) + "\n")

    records = CodexAdapter(home=str(tmp_path)).read_records(str(fork))

    assert [r["record"]["ordinal"] for r in records] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert [r["said"] for r in records if r["said"]] == ["injected", "human", "human"]


def test_doctor_names_codexs_checks_and_what_each_feature_loses(tmp_path):
    checks, features = CodexAdapter(home=str(tmp_path)).checks()
    assert [c.id for c in checks] == [
        "codex",
        "codex-hook",
        "codex-sessions",
        "codex-session-index",
        "codex-state-db",
        "codex-format",
        "codex-daemon",
    ]
    assert {f.id: [r.checks for r in f.requirements] for f in features} == {
        "codex-create": [("codex",)],
        "codex-format": [("codex-format",)],
        "codex-queue": [("codex",)],
        "codex-standing": [("codex",)],
        "codex-reopen": [("codex",)],
        "codex-discover": [("codex-sessions",)],
        "codex-titles": [("codex-session-index",)],
        "codex-older-titles": [("codex-state-db",)],
        "codex-terminals": [("codex-daemon",)],
        "codex-asks": [("codex-hook",), ("python3",)],
    }
    assert all(f.group == "codex" for f in features)
    assert [f.id for f in features if f.level == "required"] == ["codex-create"]


def test_the_daemon_check_suggests_no_daemon_and_writes_nothing(tmp_path):
    home = str(tmp_path)
    binary = f"{home}/packages/app-server-daemon/releases/0.166.0/bin/codex"
    running = {
        40204: (1, (binary, "app-server", "--listen", "unix://", "--managed-daemon")),
        40300: (1, ("/other/codex", "app-server", "--managed-daemon")),
        26688: (1, (binary, "app-server", "daemon", "pid-update-loop")),
    }
    found = codex_daemon_found(home, running)
    assert (found.state, found.reason) == ("broken", "codex's shared daemon runs (pid 40204)")
    (check,) = [c for c in CodexAdapter(home=home).checks()[0] if c.id == "codex-daemon"]
    assert "`codex --no-daemon`" in check.fix.text and not check.fix.commands
    assert "daemon_auto_start = false" in check.fix.text
    assert codex_daemon_found(home, {}).state == "ok"
    assert codex_daemon_found(home, None).state == "unknown"
    # The daemon's argv names the real path: on macOS /tmp is /private/tmp (measured).
    (tmp_path / "link").symlink_to(tmp_path)
    assert codex_daemon_found(str(tmp_path / "link"), running).state == "broken"


def test_the_daemon_check_is_unknown_when_ps_does_not_answer(tmp_path):
    found = codex_daemon_found(str(tmp_path), None)
    assert (found.state, found.reason) == ("unknown", "`ps` did not answer")


def test_no_index_and_no_state_db_is_no_title_and_no_error(tmp_path):
    (tmp_path / "state_5.sqlite").write_text("not a database")
    assert CodexAdapter(home=str(tmp_path)).reported_title(ID) is None
