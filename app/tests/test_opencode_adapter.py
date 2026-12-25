from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hage.adapters.base import Discovered, ProcessHandle
from hage.agent_api import Cursor, OperationUnavailable
from hage.extensions.opencode.adapter import OpencodeAdapter, _write_plugin
from hage.extensions.opencode.home import OpencodeHome
from hage.extensions.opencode.hook import HOOK
from hage.extensions.opencode.store import (
    SESSIONS_SQL,
    TESTED_MARKER,
    TURN_SPAN,
    Store,
    StoreFormatError,
    store_path,
)
from hage.paths import Paths

FIXTURE = Path(__file__).parent / "fixtures/opencode/home/.local/share/opencode/opencode.sql"
SCHEMA = FIXTURE.read_text().split("INSERT INTO migration")[0]
PROJECT = "0000000000000000000000000000000000000001"
FINISHED = "ses_d6bc19000001AbCdEfGhIjKlMn"
RUNNING = "ses_d6bbe2000002NoPqRsTuVwXyZa"
CHILD = "ses_d6bb91000003BcDeFgHiJkLmNo"
T0 = 1_797_000_000_000
JOB_TABLE = """
CREATE TABLE `job` (
  `notification_id` text PRIMARY KEY, `id` text NOT NULL, `session_id` text NOT NULL,
  `child_session_id` text, `kind` text NOT NULL, `title` text, `status` text NOT NULL,
  `output` text, `error` text, `recovery` text NOT NULL, `time_created` integer NOT NULL,
  `time_updated` integer NOT NULL
);
"""


class Db:
    def __init__(self, path: Path, *, wal: bool = False, marker: str = TESTED_MARKER) -> None:
        self.path = str(path)
        self.db = sqlite3.connect(self.path, isolation_level=None)
        if wal:
            self.db.execute("pragma journal_mode=wal")
            self.db.execute("pragma wal_autocheckpoint=0")
        self.db.executescript(SCHEMA)
        self.db.execute("insert into migration values (?, ?)", (marker, T0))
        self.db.execute(
            "insert into project (id, worktree, time_created, time_updated, sandboxes)"
            " values (?, '/work/example', ?, ?, '[]')",
            (PROJECT, T0, T0),
        )
        self.seq: dict[str, int] = {}

    def session(
        self,
        sid: str,
        *,
        title: str | None = None,
        parent: str | None = None,
        cwd: str = "/work/example",
        updated: int = T0,
        busy: int | None = None,
        idle: int | None = None,
        agent: str | None = None,
    ) -> None:
        self.db.execute(
            "insert into session_v2 (id, project_id, parent_id, slug, directory, title, version,"
            " time_created, time_updated, time_busy, time_idle, agent)"
            " values (?, ?, ?, ?, ?, ?, '2.6.6', ?, ?, ?, ?, ?)",
            (sid, PROJECT, parent, sid[-6:], cwd, title, updated, updated, busy, idle, agent),
        )

    def job_table(self) -> None:
        self.db.executescript(JOB_TABLE)

    def job(
        self,
        job_id: str,
        session_id: str,
        kind: str,
        *,
        child: str | None = None,
        title: str | None = None,
    ) -> None:
        self.db.execute(
            "insert into job values (?, ?, ?, ?, ?, ?, 'running', null, null, '{}', ?, ?)",
            (f"msg_{job_id}", job_id, session_id, child, kind, title, T0, T0),
        )

    def settle(self, sid: str, at: int) -> None:
        self.db.execute("update session_v2 set time_idle = ? where id = ?", (at, sid))

    def busy(self, sid: str, at: int) -> None:
        self.db.execute("update session_v2 set time_busy = ? where id = ?", (at, sid))

    def message(self, sid: str, mid: str, kind: str, data: dict[str, Any], at: int) -> None:
        seq = self.seq[sid] = self.seq.get(sid, 0) + 1
        self.db.execute(
            "insert into session_message values (?, ?, ?, ?, ?, ?, ?)",
            (mid, sid, kind, seq, at, at, json.dumps({"time": {"created": at}, **data})),
        )
        self.touch(sid, at)

    def part(
        self, sid: str, mid: str, ordinal: int, kind: str, data: dict[str, Any], at: int
    ) -> None:
        call_id = data.get("id") if kind == "tool" else None
        self.db.execute(
            "insert into session_part values (?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, sid, ordinal, kind, call_id, at, at, json.dumps({"type": kind, **data})),
        )
        self.touch(sid, at)

    def touch(self, sid: str, at: int) -> None:
        self.db.execute("update session_v2 set time_updated = ? where id = ?", (at, sid))

    def set_session_times(self, sid: str, *, updated: int, idle: int | None = None) -> None:
        self.db.execute(
            "update session_v2 set time_updated = ?, time_idle = ? where id = ?",
            (updated, idle, sid),
        )

    def turn(self, sid: str, n: int, prompt: str, reply: str, *, tool: str | None = None) -> None:
        at = T0 + n * 10_000
        self.message(sid, f"{sid}-u{n}", "user", {"text": prompt, "files": []}, at)
        assistant = f"{sid}-a{n}"
        self.message(sid, assistant, "assistant", {"content": []}, at + 1000)
        if tool:
            self.part(sid, assistant, 0, "tool", running_tool(f"toolu_{n}", tool), at + 2000)
            self.end_tool(sid, assistant, 0, f"toolu_{n}", tool, "done", at + 2000, at + 3000)
        self.part(sid, assistant, 1, "text", {"text": reply}, at + 4000)
        self.message(sid, f"{sid}-i{n}", "idle", {"outcome": "succeeded"}, at + 5000)

    def end_tool(
        self,
        sid: str,
        mid: str,
        ordinal: int,
        call_id: str,
        command: str,
        out: str,
        started: int,
        at: int,
    ) -> None:
        data = {
            "id": call_id,
            "name": "shell",
            "executed": True,
            "state": {
                "status": "completed",
                "input": {"command": command},
                "content": [{"type": "text", "text": out}],
                "time": {"created": started, "completed": at},
            },
        }
        self.db.execute(
            "update session_part set data = ?, time_updated = ? where message_id = ? and ordinal = ?",
            (json.dumps({"type": "tool", **data}), at, mid, ordinal),
        )
        self.touch(sid, at)

    def close(self) -> None:
        self.db.close()


def running_tool(call_id: str, command: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "shell",
        "executed": False,
        "state": {"status": "running", "input": {"command": command}, "metadata": {}},
    }


@pytest.fixture
def db(tmp_path):
    store = Db(tmp_path / "opencode.db")
    yield store
    store.close()


def adapter_of(db: Db) -> OpencodeAdapter:
    return OpencodeAdapter(db.path)


def read(adapter: OpencodeAdapter, sid: str, cursor: Cursor | None = None, budget=None):
    return adapter.read_session(adapter.read_path_for(sid), cursor, budget)


def offsets(updates: list[dict]) -> list[int]:
    return [u["_meta"]["offset"] for u in updates if u["sessionUpdate"] != "session_info_update"]


def two_turns(db: Db, sid: str = "ses_a") -> None:
    db.session(sid, title="Fix billing")
    db.turn(sid, 1, "first prompt", "first reply", tool="just test")
    db.turn(sid, 2, "second prompt", "second reply")


def test_a_listing_holds_the_top_level_sessions_newest_first_with_their_folder(db):
    db.session("ses_old", cwd="/work/old", updated=T0)
    db.session("ses_new", cwd="/work/new", updated=T0 + 5000)
    db.session("ses_sub", parent="ses_new", updated=T0 + 9000)
    found = list(adapter_of(db).inventory_sessions())
    assert [(d.agent_session_id, d.cwd, d.path) for d in found] == [
        ("ses_new", "/work/new", None),
        ("ses_old", "/work/old", None),
    ]
    assert found[0].last_activity_at == (T0 + 9000) / 1000


def started_then_written(db: Db, sid: str, *, started: int = T0, wrote: int = T0 + 5600) -> None:
    db.session(sid)
    db.message(sid, f"{sid}-u", "user", {"text": "go", "files": []}, started)
    db.message(sid, f"{sid}-i", "idle", {"outcome": "succeeded"}, wrote)
    db.set_session_times(sid, updated=started)


def test_a_session_is_as_recent_as_its_newest_message_when_its_turn_started_earlier(db):
    started_then_written(db, "ses_a")
    [found] = adapter_of(db).inventory_sessions()
    assert found.last_activity_at == (T0 + 5600) / 1000


def test_a_session_is_as_recent_as_its_idle_time_when_that_is_the_newest_value(db):
    started_then_written(db, "ses_a")
    db.set_session_times("ses_a", updated=T0, idle=T0 + 5700)
    [found] = adapter_of(db).inventory_sessions()
    assert found.last_activity_at == (T0 + 5700) / 1000


def test_a_sweep_since_a_time_inside_a_turn_still_holds_the_session_that_writes(db):
    started_then_written(db, "ses_a")
    since = (T0 + 3000) / 1000
    assert [d.agent_session_id for d in adapter_of(db).enumerate_sessions(since)] == ["ses_a"]
    assert list(adapter_of(db).enumerate_sessions((T0 + 5601) / 1000)) == []


def test_a_listing_puts_the_session_with_the_newest_write_first(db):
    started_then_written(db, "ses_late_start", started=T0 + 4000, wrote=T0 + 4500)
    started_then_written(db, "ses_early_start", started=T0, wrote=T0 + 9000)
    assert [d.agent_session_id for d in adapter_of(db).inventory_sessions()] == [
        "ses_early_start",
        "ses_late_start",
    ]


def test_a_new_message_moves_the_activity_of_its_session_and_no_other(db):
    started_then_written(db, "ses_a")
    started_then_written(db, "ses_b")
    adapter = adapter_of(db)
    before = {d.agent_session_id: d.last_activity_at for d in adapter.inventory_sessions()}
    db.message("ses_a", "ses_a-n", "user", {"text": "more", "files": []}, T0 + 8000)
    db.set_session_times("ses_a", updated=T0)
    after = {d.agent_session_id: d.last_activity_at for d in adapter.inventory_sessions()}
    assert after["ses_a"] == (T0 + 8000) / 1000 != before["ses_a"]
    assert after["ses_b"] == before["ses_b"]


def test_a_member_path_gives_the_last_write_of_its_own_session_and_none_when_it_has_none(
    db, tmp_path
):
    started_then_written(db, "ses_a")
    started_then_written(db, "ses_b")
    adapter = adapter_of(db)
    path_a, path_b = f"{db.path}/ses_a", f"{db.path}/ses_b"
    assert adapter.member_written_at(path_a) == (T0 + 5600) / 1000
    db.message("ses_b", "ses_b-n", "user", {"text": "more", "files": []}, T0 + 8000)
    assert adapter.member_written_at(path_b) == (T0 + 8000) / 1000
    assert adapter.member_written_at(path_a) == (T0 + 5600) / 1000
    db.set_session_times("ses_a", updated=T0, idle=T0 + 9000)
    assert adapter.member_written_at(path_a) == (T0 + 9000) / 1000
    assert adapter.member_written_at(f"{db.path}/ses_none") is None
    (tmp_path / "no.db").write_bytes(b"not a database, " * 100)
    assert adapter.member_written_at(f"{tmp_path}/no.db/ses_a") is None


def test_the_newest_message_of_a_session_is_found_by_its_index(db):
    started_then_written(db, "ses_a")
    plan = " ".join(row[3] for row in db.db.execute("explain query plan " + SESSIONS_SQL, (0, -1)))
    assert "session_message_session_time_created_id_idx" in plan
    assert "SCAN session_message" not in plan


def test_an_inventory_holds_a_session_of_any_date_and_a_sweep_holds_the_recent_ones(db):
    db.session("ses_ancient", updated=T0 - 400 * 86_400_000)
    db.session("ses_recent", updated=T0)
    adapter = adapter_of(db)
    assert {d.agent_session_id for d in adapter.inventory_sessions()} == {
        "ses_ancient",
        "ses_recent",
    }
    assert {d.agent_session_id for d in adapter.enumerate_sessions(None)} == {
        "ses_ancient",
        "ses_recent",
    }
    assert [d.agent_session_id for d in adapter.enumerate_sessions(T0 / 1000)] == ["ses_recent"]


def test_a_session_is_labelled_by_its_title_else_by_its_first_prompt(db):
    db.session("ses_titled", title="  Fix billing  ")
    db.session("ses_bare")
    db.message("ses_bare", "m1", "user", {"text": "Run the slow suite", "files": []}, T0)
    adapter = adapter_of(db)
    labels = {d.agent_session_id: adapter.inventory_label(d) for d in adapter.inventory_sessions()}
    assert labels["ses_titled"] == {"agentTitle": "Fix billing", "firstPrompt": None}
    assert labels["ses_bare"] == {"agentTitle": None, "firstPrompt": "Run the slow suite"}


def test_the_reported_title_comes_from_the_last_listing_and_opens_no_store(db, monkeypatch):
    db.session("ses_a", title="Fix billing")
    adapter = adapter_of(db)
    assert adapter.reported_title("ses_a") is None
    list(adapter.inventory_sessions())
    monkeypatch.setattr("hage.extensions.opencode.adapter.Store", None)
    assert adapter.reported_title("ses_a") == "Fix billing"


def test_a_session_is_read_at_the_member_path_of_its_store(db):
    db.session("ses_a")
    adapter = adapter_of(db)
    assert adapter.read_path_for("ses_a") == f"{db.path}/ses_a"
    assert OpencodeAdapter(db.path + ".gone").read_path_for("ses_a") is None


def test_a_store_that_is_not_there_lists_no_session(tmp_path):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    assert list(adapter.inventory_sessions()) == []
    assert list(adapter.enumerate_sessions(None)) == []


def test_the_turns_of_a_session_read_with_increasing_offsets_that_stay_the_same(db):
    two_turns(db)
    adapter = adapter_of(db)
    first = read(adapter, "ses_a")
    again = read(adapter, "ses_a")
    assert first.updates == again.updates
    found = offsets(first.updates)
    assert found == sorted(set(found))
    assert [u["sessionUpdate"] for u in first.updates] == [
        "session_info_update",
        "user_message_chunk",
        "tool_call",
        "tool_call_update",
        "agent_message_chunk",
        "turn_end",
        "user_message_chunk",
        "agent_message_chunk",
        "turn_end",
    ]
    assert [o >> 32 for o in found] == [1, 1, 1, 1, 1, 2, 2, 2]
    assert first.updates[0]["title"] == "Fix billing"
    assert first.updates[1]["provenance"] == "human"


def test_a_second_read_with_the_cursor_sends_nothing(db):
    two_turns(db)
    adapter = adapter_of(db)
    first = read(adapter, "ses_a")
    second = read(adapter, "ses_a", first.cursor)
    assert second.updates == []
    assert second.cursor.head_hash == first.cursor.head_hash
    assert read(adapter, "ses_a", second.cursor).updates == []


def test_a_turn_added_later_is_the_only_one_a_read_with_the_cursor_sends(db):
    two_turns(db)
    adapter = adapter_of(db)
    first = read(adapter, "ses_a")
    db.turn("ses_a", 3, "third prompt", "third reply")
    second = read(adapter, "ses_a", first.cursor)
    assert [u["sessionUpdate"] for u in second.updates] == [
        "user_message_chunk",
        "agent_message_chunk",
        "turn_end",
    ]
    assert {o >> 32 for o in offsets(second.updates)} == {3}
    whole = read(adapter, "ses_a")
    assert whole.updates[: len(first.updates)] == first.updates


def test_a_write_to_another_session_leaves_the_key_of_this_one(db):
    two_turns(db)
    db.session("ses_b")
    adapter = adapter_of(db)
    before = read(adapter, "ses_a").cursor
    db.turn("ses_b", 1, "other prompt", "other reply")
    assert read(adapter, "ses_a", before).cursor.head_hash == before.head_hash


def test_a_call_that_ends_later_is_sent_again_once_with_its_result(db):
    db.session("ses_a")
    db.message("ses_a", "m1", "user", {"text": "Run the slow suite", "files": []}, T0)
    db.message("ses_a", "m2", "assistant", {"content": []}, T0 + 1000)
    db.part("ses_a", "m2", 0, "tool", running_tool("toolu_1", "sleep 25"), T0 + 2000)
    adapter = adapter_of(db)
    first = read(adapter, "ses_a")
    assert [(u["sessionUpdate"], u.get("status")) for u in first.updates] == [
        ("user_message_chunk", None),
        ("tool_call", "in_progress"),
    ]
    assert read(adapter, "ses_a", first.cursor).updates == []

    db.part("ses_a", "m2", 1, "text", {"text": "Working"}, T0 + 3000)
    during = read(adapter, "ses_a", first.cursor)
    assert [u["sessionUpdate"] for u in during.updates] == ["agent_message_chunk"]

    db.end_tool("ses_a", "m2", 0, "toolu_1", "sleep 25", "slept", T0 + 2000, T0 + 4000)
    ended = read(adapter, "ses_a", during.cursor)
    [update] = ended.updates
    assert update["sessionUpdate"] == "tool_call_update"
    assert (update["toolCallId"], update["status"], update["rawOutput"]) == (
        "toolu_1",
        "completed",
        "slept",
    )
    assert read(adapter, "ses_a", ended.cursor).updates == []


def test_a_read_within_a_budget_goes_on_from_where_it_stopped(db):
    two_turns(db)
    adapter = adapter_of(db)
    whole = read(adapter, "ses_a").updates
    taken: list[dict] = []
    cursor = None
    for _ in range(20):
        result = read(adapter, "ses_a", cursor, budget=1)
        taken += result.updates
        cursor = result.cursor
        if not result.truncated:
            break
    assert result.truncated is False
    assert taken == whole
    assert read(adapter, "ses_a", cursor).updates == []


def test_the_tail_is_the_last_two_turns_and_its_cursor_reads_from_the_start(db):
    db.session("ses_a")
    for n in range(1, 5):
        db.turn("ses_a", n, f"prompt {n}", f"reply {n}")
    adapter = adapter_of(db)
    tail = adapter.read_tail(adapter.read_path_for("ses_a"))
    assert {o >> 32 for o in offsets(tail.updates)} == {3, 4}
    assert tail.cursor.more is True


def test_a_tool_call_names_its_effect_and_a_result_keeps_its_text(db):
    two_turns(db)
    updates = read(adapter_of(db), "ses_a").updates
    [call] = [u for u in updates if u["sessionUpdate"] == "tool_call"]
    assert (call["title"], call["effect"], call["rawInput"]) == (
        "shell",
        "run",
        {"command": "just test"},
    )


def test_a_message_type_hage_does_not_know_is_skipped(db):
    two_turns(db)
    db.message("ses_a", "m9", "hologram", {"text": "new in a later opencode"}, T0 + 90_000)
    kinds = [u["sessionUpdate"] for u in read(adapter_of(db), "ses_a").updates]
    assert kinds.count("user_message_chunk") == 2


def test_a_store_in_wal_mode_with_its_writer_open_is_read_from_its_wal(tmp_path):
    db = Db(tmp_path / "opencode.db", wal=True)
    try:
        two_turns(db)
        assert (tmp_path / "opencode.db-wal").stat().st_size > 0
        adapter = adapter_of(db)
        assert len(read(adapter, "ses_a").updates) == 9
        db.turn("ses_a", 3, "third prompt", "third reply")
        assert len(read(adapter, "ses_a").updates) == 12
    finally:
        db.close()


def test_the_store_is_opened_read_only(db):
    with Store(db.path) as store, pytest.raises(StoreFormatError):
        store._rows("insert into migration values ('x', 1)")


def test_a_store_with_no_session_table_is_a_format_error_and_a_refusal(db):
    two_turns(db)
    db.db.execute("alter table session_part rename to session_part_gone")
    with pytest.raises(StoreFormatError, match="session_part"):
        Store(db.path)
    adapter = adapter_of(db)
    with pytest.raises(OperationUnavailable, match="cannot be read"):
        adapter.read_session(f"{db.path}/ses_a", None)
    assert list(adapter.inventory_sessions()) == []


def test_a_store_that_lacks_a_column_hage_reads_is_a_format_error(db):
    db.db.execute("alter table session_message drop column time_updated")
    with pytest.raises(StoreFormatError, match="time_updated"):
        Store(db.path)


def test_a_file_that_is_no_database_is_a_format_error(tmp_path):
    path = tmp_path / "opencode.db"
    path.write_bytes(b"not a database, " * 100)
    with pytest.raises(StoreFormatError):
        Store(str(path))


def test_doctor_says_ok_for_a_store_of_the_tested_format(db):
    found = adapter_of(db)._store_found(None)
    assert found.state == "ok" and TESTED_MARKER in found.found


def test_doctor_says_none_yet_for_a_store_that_is_not_there(tmp_path):
    found = OpencodeAdapter(str(tmp_path / "none.db"))._store_found(None)
    assert (found.state, found.found) == ("ok", "none yet")


def test_doctor_says_broken_for_a_store_hage_cannot_read(db):
    db.db.execute("alter table session_part rename to session_part_gone")
    found = adapter_of(db)._store_found(None)
    assert found.state == "broken" and "session_part" in found.reason


def test_a_newer_migration_is_a_warning_and_hage_reads_on(db):
    two_turns(db)
    db.db.execute("insert into migration values ('29991231000000_newer', 1)")
    adapter = adapter_of(db)
    found = adapter._store_found(None)
    assert found.state == "unknown" and found.reason.startswith("warn:")
    assert "reads on" in found.reason
    assert len(read(adapter, "ses_a").updates) == 9


def test_the_checks_name_the_binary_the_store_and_the_features_that_need_them():
    checks, features = OpencodeAdapter().checks()
    assert [c.id for c in checks] == [
        "opencode",
        "opencode-db",
        "opencode-store",
        "opencode-login",
        "opencode-plugin",
        "herdr-opencode-integration",
    ]
    assert {f.id: f.level for f in features} == {
        "opencode-read": "optional",
        "opencode-store": "optional",
        "opencode-plugin": "optional",
        "opencode-version": "optional",
        "opencode-create": "required",
        "opencode-login": "optional",
        "opencode-standing": "optional",
        "opencode-question": "optional",
        "opencode-process-cleanup": "optional",
        "opencode-herdr-join": "optional",
    }
    assert checks[0].fix.override == "HAGE_OPENCODE"


def test_the_store_is_opencode_db_in_the_default_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert store_path() == str(tmp_path / ".local/share/opencode/opencode.db")


def test_xdg_data_home_moves_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert store_path() == str(tmp_path / "data/opencode/opencode.db")


def test_opencode_db_names_the_store_and_a_relative_name_is_in_the_data_folder(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("OPENCODE_DB", "/elsewhere/oc.db")
    assert store_path() == "/elsewhere/oc.db"
    monkeypatch.setenv("OPENCODE_DB", "oc-dev.db")
    assert store_path() == str(tmp_path / "data/opencode/oc-dev.db")


def test_a_store_in_memory_is_no_file_to_read(monkeypatch):
    monkeypatch.setenv("OPENCODE_DB", ":memory:")
    adapter = OpencodeAdapter()
    assert store_path() is None
    assert adapter.read_path_for("ses_a") is None
    assert list(adapter.inventory_sessions()) == []
    assert adapter._db_found(None).state == "missing"


def test_an_adapter_with_no_store_of_its_own_finds_the_store_at_each_use(tmp_path, monkeypatch):
    adapter = OpencodeAdapter()
    first = Db(tmp_path / "one.db")
    first.session("ses_one")
    monkeypatch.setenv("OPENCODE_DB", first.path)
    assert [d.agent_session_id for d in adapter.inventory_sessions()] == ["ses_one"]
    second = Db(tmp_path / "two.db")
    second.session("ses_two")
    monkeypatch.setenv("OPENCODE_DB", second.path)
    assert [d.agent_session_id for d in adapter.inventory_sessions()] == ["ses_two"]
    first.close()
    second.close()


def test_the_journal_position_is_the_offset_the_next_turn_starts_at(db):
    two_turns(db)
    adapter = adapter_of(db)
    path = adapter.read_path_for("ses_a")
    assert adapter.journal_position(path) == 3 * TURN_SPAN
    db.turn("ses_a", 3, "third prompt", "third reply")
    assert adapter.journal_position(path) == 4 * TURN_SPAN


def test_the_journal_position_of_a_new_session_is_where_its_first_prompt_is_scanned(db):
    db.session("ses_a")
    db.message("ses_a", "ses_a-m", "model-switched", {"id": "scripted"}, T0 + 1)
    db.message("ses_a", "ses_a-g", "agent-switched", {"agent": "build"}, T0 + 2)
    adapter = adapter_of(db)
    path = adapter.read_path_for("ses_a")
    told = adapter.journal_position(path)
    db.turn("ses_a", 1, "first prompt", "first reply")
    first = next(
        u for u in read(adapter, "ses_a").updates if u["sessionUpdate"] == "user_message_chunk"
    )
    assert told == first["_meta"]["offset"]


def test_the_journal_position_after_a_model_switch_between_turns_is_where_the_prompt_is_scanned(db):
    two_turns(db)
    db.message("ses_a", "ses_a-m", "model-switched", {"id": "other"}, T0 + 40_000)
    adapter = adapter_of(db)
    told = adapter.journal_position(adapter.read_path_for("ses_a"))
    db.turn("ses_a", 5, "third prompt", "third reply")
    prompts = [
        u for u in read(adapter, "ses_a").updates if u["sessionUpdate"] == "user_message_chunk"
    ]
    assert told == prompts[-1]["_meta"]["offset"]


def test_a_position_after_leading_switches_is_no_byte_count_and_its_turn_ends_where_the_next_starts(
    db,
):
    db.session("ses_a")
    db.message("ses_a", "ses_a-m", "model-switched", {"id": "scripted"}, T0 + 1)
    db.message("ses_a", "ses_a-g", "agent-switched", {"agent": "build"}, T0 + 2)
    adapter = adapter_of(db)
    position = adapter.journal_position(adapter.read_path_for("ses_a"))
    assert position % TURN_SPAN != 0
    assert adapter.journal_legacy(position) is False
    assert adapter.journal_turn_end(position) == 2 * TURN_SPAN


def test_a_turn_ends_at_the_next_span_and_a_size_that_is_no_position_is_a_byte_count():
    adapter = OpencodeAdapter()
    assert adapter.journal_turn_end(2 * TURN_SPAN) == 3 * TURN_SPAN
    assert adapter.journal_legacy(3 * TURN_SPAN) is False
    assert adapter.journal_legacy(4096) is True


def test_the_journal_position_of_a_store_that_cannot_be_read_is_none(db):
    db.db.execute("alter table session_part rename to session_part_gone")
    adapter = adapter_of(db)
    assert adapter.journal_position(f"{db.path}/ses_a") is None


def test_the_handoff_reads_what_the_person_and_the_agent_said_and_what_the_agent_ran(db):
    two_turns(db)
    adapter = adapter_of(db)
    records = adapter.read_records(adapter.read_path_for("ses_a"))
    entries = [(r["record"], r["said"]) for r in records]
    assert list(adapter.records_reader(entries)) == [
        ("user", "first prompt"),
        ("calls", 'shell(command="just test")'),
        ("result", "done"),
        ("assistant", "first reply"),
        ("user", "second prompt"),
        ("assistant", "second reply"),
    ]


def test_a_compaction_is_a_summary_in_the_handoff_and_the_offset_to_continue_from(db):
    two_turns(db)
    db.message(
        "ses_a",
        "m_compact",
        "compaction",
        {"status": "completed", "summary": "We fixed billing."},
        T0 + 60_000,
    )
    adapter = adapter_of(db)
    path = adapter.read_path_for("ses_a")
    kinds = [r["record"]["sessionUpdate"] for r in adapter.read_records(path)]
    assert kinds[-1] == "compaction"
    cut = adapter.latest_compaction(path)
    assert cut is not None and cut.offset >> 32 == 3


def test_a_compaction_that_has_not_finished_is_no_cut(db):
    two_turns(db)
    adapter = adapter_of(db)
    path = adapter.read_path_for("ses_a")
    assert adapter.latest_compaction(path) is None
    db.message("ses_a", "m_compact", "compaction", {"status": "running"}, T0 + 60_000)
    assert adapter.latest_compaction(path) is None


def test_a_session_hage_created_is_driven_and_a_foreign_one_is_only_read():
    adapter = OpencodeAdapter()
    created = adapter.session_capabilities("created")
    assert all(
        getattr(created, name)
        for name in (
            "create",
            "prompt",
            "cancel",
            "set_mode",
            "load",
            "resume",
            "set_config",
            "fork",
        )
    )
    foreign = adapter.session_capabilities("foreign")
    assert not any(
        getattr(foreign, name)
        for name in ("create", "prompt", "cancel", "set_mode", "resume", "set_config", "fork")
    )


def test_a_mode_names_its_gate():
    adapter = OpencodeAdapter()
    assert adapter.modes == ("auto", "default", "plan")
    assert adapter.default_mode == "auto"
    assert adapter.gate(None).coverage == "unobserved"
    assert adapter.gate("auto").coverage == "none"
    for mode in ("default", "plan"):
        gate = adapter.gate(mode)
        assert gate.coverage == "partial"
        assert "ends the whole turn" in gate.note


def test_only_a_created_session_has_a_question_tool():
    adapter = OpencodeAdapter()
    assert adapter.question_tool("created") == "question"
    assert adapter.question_tool("foreign") is None


def test_the_fixture_store_lists_two_sessions_and_leaves_the_subagent_out(tmp_path):
    path = tmp_path / "opencode.db"
    connection = sqlite3.connect(path)
    connection.executescript(FIXTURE.read_text())
    connection.close()
    adapter = OpencodeAdapter(str(path))
    found = list(adapter.inventory_sessions())
    assert [(d.agent_session_id, d.cwd) for d in found] == [
        (RUNNING, "/work/example"),
        (FINISHED, "/work/example"),
    ]
    assert CHILD not in {d.agent_session_id for d in found}
    assert isinstance(found[0], Discovered)


def process(pid: int, *argv: str, files: tuple[str, ...] = ()) -> ProcessHandle:
    return ProcessHandle(pid=pid, argv=argv, open_files=files)


def busy_and_idle(db: Db) -> None:
    db.session("ses_busy", title="Writing", cwd="/work/busy", busy=T0 + 20, idle=T0 + 10)
    db.session("ses_idle", title="Done", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_never", title="Never ran")
    db.session("ses_sub", parent="ses_busy", busy=T0 + 20)


def real_program(argv: tuple[str, ...], tmp_path: Path) -> tuple[str, ...]:
    """Puts an executable at a `{tmp}` program path that `ps` split at its space."""
    argv = tuple(token.replace("{tmp}", str(tmp_path)) for token in argv)
    if str(tmp_path) in argv[0]:
        end = next(i for i, token in enumerate(argv) if token.endswith("/opencode-cli"))
        program = Path(" ".join(argv[: end + 1]))
        program.parent.mkdir(parents=True)
        program.write_text("#!/bin/sh\n")
        program.chmod(0o755)
    return argv


SERVERS = [
    pytest.param(("opencode", "serve", "--service"), id="shared service"),
    pytest.param(("/opt/oc/opencode-cli", "serve", "--service"), id="desktop service"),
    pytest.param(
        ("{tmp}/Library/Application", "Support/rune.stable/cli/2.6.6/opencode-cli", "serve")
        + ("--service",),
        id="desktop service, path with a space",
    ),
    pytest.param(("opencode", "serve", "--stdio", "--port", "0"), id="private server"),
    pytest.param(("opencode", "serve", "--port", "4096"), id="server on a port"),
    pytest.param(("opencode", "--log-level", "debug", "serve", "--service"), id="flag first"),
]


@pytest.mark.parametrize("argv", SERVERS)
def test_a_server_that_holds_the_store_writes_each_busy_session_with_no_terminal(
    db, argv, tmp_path
):
    argv = real_program(argv, tmp_path)
    busy_and_idle(db)
    adapter = OpencodeAdapter(db.path)
    found = adapter.recognize_processes(process(41, *argv, files=(db.path,)))
    assert [(d.agent_session_id, d.terminal, d.pid) for d in found] == [("ses_busy", "none", 41)]
    assert (found[0].path, found[0].cwd) == (f"{db.path}/ses_busy", "/work/busy")
    listed = {d.agent_session_id: d for d in adapter.inventory_sessions()}
    assert found[0].last_activity_at == listed["ses_busy"].last_activity_at


def test_a_server_writes_every_busy_session_and_none_that_is_idle_or_a_subagents(db):
    busy_and_idle(db)
    db.session("ses_busy2", busy=T0 + 30, idle=T0 + 5)
    adapter = OpencodeAdapter(db.path)
    handle = process(41, "opencode", "serve", "--service", files=(db.path,))
    assert {d.agent_session_id for d in adapter.recognize_processes(handle)} == {
        "ses_busy",
        "ses_busy2",
    }
    assert adapter.recognize_process(handle).agent_session_id in {"ses_busy", "ses_busy2"}


def test_a_session_whose_turn_ended_is_no_longer_written(db):
    busy_and_idle(db)
    db.settle("ses_busy", T0 + 30)
    db.settle("ses_sub", T0 + 30)
    handle = process(41, "opencode", "serve", "--service", files=(db.path,))
    assert OpencodeAdapter(db.path).recognize_processes(handle) == []


def written(db: Db) -> list[str]:
    handle = process(41, "opencode", "serve", "--service", files=(db.path,))
    return [d.agent_session_id for d in OpencodeAdapter(db.path).recognize_processes(handle)]


def test_a_session_whose_own_turn_ended_is_written_while_its_subagent_works(db):
    db.session("ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_kid", parent="ses_top", busy=T0 + 30)
    assert written(db) == ["ses_top"]


def test_a_session_is_written_while_its_grandchild_works(db):
    db.session("ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_kid", parent="ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_grand", parent="ses_kid", busy=T0 + 30)
    assert written(db) == ["ses_top"]


def test_a_session_with_two_working_subagents_is_written_once(db):
    db.session("ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_kid", parent="ses_top", busy=T0 + 30)
    db.session("ses_kid2", parent="ses_top", busy=T0 + 30)
    db.session("ses_grand", parent="ses_kid", busy=T0 + 30)
    assert written(db) == ["ses_top"]


def test_a_session_whose_subagents_all_ended_is_not_written_for_a_standing_job_row(db):
    db.job_table()
    db.session("ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_kid", parent="ses_top", busy=T0 + 10, idle=T0 + 20)
    db.job("job_1", "ses_top", "shell")
    db.job("job_2", "ses_top", "subagent", child="ses_kid")
    assert written(db) == []


def test_a_busy_subagent_of_a_session_that_is_idle_makes_no_claim_for_the_subagent(db):
    db.session("ses_top", busy=T0 + 10, idle=T0 + 20)
    db.session("ses_kid", parent="ses_top", busy=T0 + 30)
    assert "ses_kid" not in written(db)


def test_a_server_of_another_store_or_with_no_store_writes_nothing_here(db, tmp_path):
    busy_and_idle(db)
    (tmp_path / "other").mkdir()
    other = Db(tmp_path / "other" / "opencode.db")
    other.session("ses_busy", busy=T0 + 20)
    adapter = OpencodeAdapter(db.path)
    argv = ("opencode", "serve", "--service")
    assert adapter.recognize_processes(process(41, *argv, files=(other.path,))) == []
    assert adapter.recognize_processes(process(41, *argv)) == []
    other.close()


def test_a_driven_sessions_own_processes_are_not_read_as_a_server_of_the_users_store(stores):
    stores.own.session("ses_ours", busy=T0 + 20)
    adapter = stores.adapter
    private = ("opencode", "serve", "--stdio", "--port", "0")
    held = (str(adapter.home.store),)
    assert adapter.recognize_processes(process(41, *private, files=held)) == []
    assert adapter.recognize_processes(process(40, "opencode", "acp", files=held)) == []


def test_a_server_holds_the_store_by_its_real_path_when_hage_reaches_it_through_a_link(
    db, tmp_path
):
    busy_and_idle(db)
    link = tmp_path / "home"
    link.symlink_to(tmp_path)
    adapter = OpencodeAdapter(str(link / "opencode.db"))
    handle = process(
        41, "opencode", "serve", "--service", files=(str(tmp_path.resolve() / "opencode.db"),)
    )
    assert [d.agent_session_id for d in adapter.recognize_processes(handle)] == ["ses_busy"]


@pytest.mark.parametrize(
    "argv",
    [
        ("opencode", "-s", "ses_busy"),
        ("opencode", "--session", "ses_busy"),
        ("opencode", "--session=ses_busy"),
        ("opencode", "-s=ses_busy"),
        ("opencode", "/work/project", "-s", "ses_busy"),
        ("opencode", "run", "-s=ses_busy", "fix", "the", "bug"),
        ("opencode", "run", "--standalone", "--session", "ses_busy", "hello"),
        ("opencode", "mini", "-s", "ses_busy"),
        ("opencode", "mini", "--session=ses_busy", "--agent", "plan"),
    ],
)
def test_a_client_that_names_a_session_is_its_terminal_not_its_writer(db, argv):
    busy_and_idle(db)
    found = OpencodeAdapter(db.path).recognize_processes(process(52, *argv))
    assert [(d.agent_session_id, d.terminal, d.pid, d.cwd) for d in found] == [
        ("ses_busy", "view", 52, "/work/busy")
    ]
    assert found[0].path == f"{db.path}/ses_busy"


@pytest.mark.parametrize(
    "argv",
    [
        ("/opt/oc/bin/opencode", "--standalone", "-s", "ses_busy"),
        ("opencode", "-s", "ses_busy", "--standalone"),
        ("opencode", "--auto", "--standalone", "--session=ses_busy"),
        ("/opt/oc/bin/opencode", "/work/project", "--standalone", "-s", "ses_busy"),
    ],
)
def test_a_standalone_tui_that_names_a_session_is_that_sessions_own_terminal(db, argv):
    busy_and_idle(db)
    found = OpencodeAdapter(db.path).recognize_processes(process(52, *argv))
    assert [(d.agent_session_id, d.terminal, d.pid) for d in found] == [("ses_busy", "own", 52)]


@pytest.mark.parametrize(
    "argv",
    [
        ("opencode", "run", "--standalone", "--session", "ses_busy", "hello"),
        ("opencode", "--standalone", "--fork", "-s", "ses_busy"),
        ("opencode", "--prompt", "--standalone", "-s", "ses_busy"),
        ("opencode", "-s", "ses_busy", "-p", "--standalone"),
    ],
)
def test_only_a_standalone_tui_is_a_sessions_own_terminal(db, argv):
    busy_and_idle(db)
    found = OpencodeAdapter(db.path).recognize_processes(process(52, *argv))
    assert all(d.terminal != "own" for d in found)


def test_a_standalone_tui_that_names_no_session_claims_none(db):
    busy_and_idle(db)
    adapter = OpencodeAdapter(db.path)
    assert adapter.recognize_processes(process(52, "opencode", "--standalone")) == []


def test_only_a_service_is_a_writer_that_a_pane_may_view(db):
    adapter = OpencodeAdapter(db.path)
    viewable = {
        ("opencode", "serve", "--service"): True,
        ("/opt/oc/opencode-cli", "serve", "--service"): True,
        ("opencode", "serve", "--stdio", "--port", "0"): False,
        ("opencode", "serve", "--port", "4096"): False,
        ("opencode", "acp"): False,
        (): False,
    }
    assert {argv: adapter.pane_views_writer(process(9, *argv)) for argv in viewable} == viewable


def test_a_client_shows_an_idle_session_too(db):
    busy_and_idle(db)
    found = OpencodeAdapter(db.path).recognize_processes(process(52, "opencode", "-s", "ses_idle"))
    assert [(d.agent_session_id, d.terminal) for d in found] == [("ses_idle", "view")]


@pytest.mark.parametrize("session", ["ses_sub", "ses_missing", "hage-not-a-session"])
def test_a_client_names_no_session_that_is_not_a_top_level_session_of_the_store(db, session):
    busy_and_idle(db)
    adapter = OpencodeAdapter(db.path)
    assert adapter.recognize_processes(process(52, "opencode", "-s", session)) == []
    assert adapter.recognize_processes(process(52, "opencode", "run", "-s", session)) == []


@pytest.mark.parametrize(
    "argv",
    [
        ("opencode",),
        ("opencode", "--standalone"),
        ("opencode", "-c"),
        ("opencode", "run", "hello"),
        ("opencode", "acp"),
        ("opencode", "acp", "-s", "ses_busy"),
        ("opencode", "run", "--fork", "-s", "ses_busy"),
        ("opencode", "run", "-s=ses_busy", "--fork", "go"),
        ("opencode", "mini", "--fork", "-s", "ses_busy"),
        ("opencode", "mini"),
        ("opencode", "--fork", "--session", "ses_busy"),
        ("opencode", "models"),
        ("opencode", "service", "start"),
        ("opencode", "session", "list", "-s", "ses_busy"),
        ("opencode", "auth", "login"),
        ("opencode", "debug", "-s", "ses_busy"),
        ("/cache/opencode-pty/1/opencode-pty", "daemon", "--runtime-dir", "/state", "--name", "u"),
        ("claude", "--output-format", "stream-json", "--session-id=ses_busy"),
        ("cat", "/x/opencode"),
        ("vim", "opencode", "-s", "ses_busy"),
    ],
)
def test_a_process_that_names_no_session_of_the_store_is_nothing_to_the_adapter(db, argv):
    busy_and_idle(db)
    adapter = OpencodeAdapter(db.path)
    assert adapter.recognize_processes(process(52, *argv)) == []
    assert adapter.recognize_processes(process(52, *argv, files=(db.path,))) == []
    assert adapter.recognize_process(process(52, *argv)) is None


def test_a_store_hage_cannot_read_gives_no_session_and_warns_once(db, caplog):
    busy_and_idle(db)
    db.db.execute("alter table session_message drop column time_updated")
    adapter = OpencodeAdapter(db.path)
    handle = process(41, "opencode", "serve", "--service", files=(db.path,))
    with caplog.at_level("WARNING"):
        assert adapter.recognize_processes(handle) == []
        assert adapter.recognize_processes(process(52, "opencode", "-s", "ses_busy")) == []
        assert adapter.recognize_processes(handle) == []
    assert len([r for r in caplog.records if "not read" in r.getMessage()]) == 1


def test_a_store_that_is_not_there_gives_no_session(tmp_path):
    handle = process(41, "opencode", "serve", "--service", files=(str(tmp_path / "opencode.db"),))
    adapter = OpencodeAdapter(str(tmp_path / "opencode.db"))
    assert adapter.recognize_processes(handle) == []
    assert adapter.recognize_processes(process(52, "opencode", "-s", "ses_x")) == []


@pytest.mark.parametrize(
    ("argv", "is_unnamed_live_agent"),
    [
        (("opencode",), False),
        (("opencode", "--standalone", "-s", "ses_x"), True),
        (("/opt/oc/bin/opencode", "run", "hello"), False),
        (("opencode", "run", "--standalone", "hello"), False),
        (("opencode", "acp"), True),
        (("opencode", "mini"), False),
        (("opencode", "mini", "-s", "ses_x"), True),
        (("opencode", "run", "--fork", "-s", "ses_x"), False),
        (("opencode", "serve", "--service"), False),
        (("/opt/oc/opencode-cli", "serve", "--stdio", "--port", "0"), False),
        (("opencode", "models"), False),
        (("opencode", "service", "start"), False),
        (("opencode-pty", "daemon"), False),
        (("claude", "--session-id=x"), False),
        (("cat", "/x/opencode"), False),
    ],
)
def test_only_a_client_that_names_a_session_or_acp_is_a_live_agent_the_count_cannot_name(
    argv, is_unnamed_live_agent
):
    assert OpencodeAdapter().process_signature.matches(process(9, *argv)) is is_unnamed_live_agent


def test_the_signature_keeps_every_opencode_store_file_and_the_configured_one(tmp_path):
    signature = OpencodeAdapter(str(tmp_path / "custom.sqlite")).process_signature
    assert signature.names == ("opencode", "opencode-cli")
    assert signature.holds("/data/opencode/opencode.db")
    assert signature.holds("/tmp/h/opencode-dev.db")
    assert signature.holds(str(tmp_path / "custom.sqlite"))
    assert not signature.holds(str(tmp_path / "other.sqlite"))
    assert not signature.holds("/data/opencode/opencode.db-wal")
    assert not signature.holds("/data/opencode/log/opencode.log")


def test_the_signature_follows_the_store_the_environment_names_at_each_sweep(tmp_path, monkeypatch):
    adapter = OpencodeAdapter()
    monkeypatch.setenv("OPENCODE_DB", str(tmp_path / "first.sqlite"))
    assert adapter.process_signature.holds(str(tmp_path / "first.sqlite"))
    monkeypatch.setenv("OPENCODE_DB", str(tmp_path / "second.sqlite"))
    assert not adapter.process_signature.holds(str(tmp_path / "first.sqlite"))
    assert adapter.process_signature.holds(str(tmp_path / "second.sqlite"))


def test_a_session_reopens_by_its_id_in_the_users_shared_service():
    row = {"agentSessionId": "ses_busy"}
    assert OpencodeAdapter().resume_argv(row) == ["opencode", "-s", "ses_busy"]


def test_a_store_without_the_busy_columns_is_a_format_error_and_doctor_says_broken(db):
    db.db.execute("alter table session_v2 drop column time_busy")
    with pytest.raises(StoreFormatError, match="time_busy"):
        Store(db.path)
    adapter = adapter_of(db)
    assert adapter._store_found(None).state == "broken"


class Stores:
    def __init__(self, tmp_path: Path) -> None:
        (tmp_path / "user").mkdir(parents=True, exist_ok=True)
        self.user = Db(tmp_path / "user" / "opencode.db")
        self.adapter = OpencodeAdapter(self.user.path)
        self.adapter.hage_home = tmp_path / "hage"
        self.adapter.home.store.parent.mkdir(parents=True, exist_ok=True)
        self.own = Db(self.adapter.home.store)

    def close(self) -> None:
        self.user.close()
        self.own.close()


@pytest.fixture
def stores(tmp_path):
    made = Stores(tmp_path)
    yield made
    made.close()


def test_a_listing_reads_the_users_store_and_hages_own_newest_first(stores):
    stores.user.session("ses_theirs", cwd="/work/theirs", title="Theirs", updated=T0)
    stores.own.session("ses_ours", cwd="/work/ours", title="Ours", updated=T0 + 5000)
    adapter = stores.adapter
    found = list(adapter.inventory_sessions())
    assert [(d.agent_session_id, d.cwd) for d in found] == [
        ("ses_ours", "/work/ours"),
        ("ses_theirs", "/work/theirs"),
    ]
    assert adapter.reported_title("ses_ours") == "Ours"
    assert adapter.reported_title("ses_theirs") == "Theirs"
    swept = list(adapter.enumerate_sessions(None))
    assert {d.agent_session_id for d in swept} == {"ses_ours", "ses_theirs"}


def test_a_session_is_read_from_the_store_that_holds_it(stores):
    two_turns(stores.own, "ses_ours")
    two_turns(stores.user, "ses_theirs")
    adapter = stores.adapter
    assert adapter.read_path_for("ses_ours") == f"{adapter.home.store}/ses_ours"
    assert adapter.read_path_for("ses_theirs") == f"{stores.user.path}/ses_theirs"
    assert len(read(adapter, "ses_ours").updates) == 9
    assert len(read(adapter, "ses_theirs").updates) == 9


def test_hages_store_alone_is_listed_when_the_user_has_none(tmp_path):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    adapter.hage_home = tmp_path / "hage"
    adapter.home.store.parent.mkdir(parents=True)
    own = Db(adapter.home.store)
    own.session("ses_ours")
    assert [d.agent_session_id for d in adapter.inventory_sessions()] == ["ses_ours"]
    own.close()


def test_only_a_session_outside_hages_store_has_a_terminal_command(stores):
    stores.own.session("ses_ours")
    stores.user.session("ses_theirs")
    adapter = stores.adapter
    ours = {"agentSessionId": "ses_ours", "transcript": adapter.read_path_for("ses_ours")}
    theirs = {"agentSessionId": "ses_theirs", "transcript": adapter.read_path_for("ses_theirs")}
    assert adapter.resume_argv(ours) is None
    assert adapter.resume_argv(theirs) == ["opencode", "-s", "ses_theirs"]


def forbid_store_reads_as_on_the_loop(monkeypatch) -> None:
    monkeypatch.setattr("hage.extensions.opencode.adapter.Store", None)
    monkeypatch.setattr("hage.extensions.opencode.adapter.holds_session", None)


def test_only_a_session_of_hages_store_is_resumed_once_a_listing_has_seen_it(stores, monkeypatch):
    stores.own.session("ses_ours")
    stores.user.session("ses_theirs")
    adapter = stores.adapter
    list(adapter.inventory_sessions())
    forbid_store_reads_as_on_the_loop(monkeypatch)
    for origin in ("created", "foreign"):
        assert adapter.refuse_resume("ses_ours", None, origin) is None
        assert "hage cannot resume" in adapter.refuse_resume("ses_theirs", None, origin)
    assert adapter.has_conversation("ses_ours", None)
    assert adapter.has_conversation("ses_theirs", None)


def test_a_rows_path_names_the_store_of_its_session(stores, monkeypatch):
    adapter = stores.adapter
    theirs = f"{stores.user.path}/ses_theirs"
    ours = f"{adapter.home.store}/ses_ours"
    forbid_store_reads_as_on_the_loop(monkeypatch)
    assert "hage cannot resume" in adapter.refuse_resume("ses_theirs", theirs, "created")
    assert adapter.has_conversation("ses_theirs", theirs)
    assert adapter.refuse_resume("ses_ours", ours, "foreign") is None
    assert adapter.has_conversation("ses_ours", ours)


def test_a_session_no_listing_has_seen_is_resumed_only_when_hage_created_it(stores, monkeypatch):
    adapter = stores.adapter
    forbid_store_reads_as_on_the_loop(monkeypatch)
    assert adapter.refuse_resume("ses_new", None, "created") is None
    assert "hage cannot resume" in adapter.refuse_resume("ses_new", None, "foreign")


def test_a_session_that_is_still_being_created_is_not_listed_until_the_grace_ends(stores):
    stores.own.session("ses_ours")
    adapter = stores.adapter
    adapter._fresh["ses_ours"] = time.monotonic() + 30
    assert list(adapter.enumerate_sessions(None)) == []
    adapter._fresh["ses_ours"] = time.monotonic() - 1
    assert [d.agent_session_id for d in adapter.enumerate_sessions(None)] == ["ses_ours"]
    assert adapter._fresh == {}


def test_doctor_reads_both_stores_and_names_the_one_it_cannot_read(stores):
    stores.own.db.execute("alter table session_part rename to session_part_gone")
    found = stores.adapter._store_found(None)
    assert found.state == "broken"
    assert found.found == stores.adapter.home.store.as_posix()


def credentials(path: Path, *rows: tuple[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(
        "create table credential (integration_id text, label text, method_id text, active integer)"
    )
    db.executemany("insert into credential values (?, 'label', null, ?)", rows)
    db.commit()
    db.close()


def test_doctor_says_signed_in_when_hages_store_has_an_active_credential(tmp_path):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    adapter.hage_home = tmp_path / "hage"
    credentials(adapter.home.store, ("claude-agent", 1))
    found = adapter._login_found(None)
    assert found.state == "ok"


@pytest.mark.parametrize("rows", [(), (("claude-agent", 0),)], ids=["no credential", "inactive"])
def test_doctor_warns_with_the_exact_login_command_when_there_is_no_active_credential(
    tmp_path, rows
):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    adapter.hage_home = tmp_path / "hage"
    credentials(adapter.home.store, *rows)
    found = adapter._login_found(None)
    assert found.state == "unknown"
    assert found.reason.startswith("warn:")
    for name in ("data", "config", "state", "cache"):
        assert f"{adapter.home.root / name}" in found.reason
    assert "opencode auth login --standalone" in found.reason


def test_doctor_warns_when_hage_has_no_opencode_store_yet(tmp_path):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    adapter.hage_home = tmp_path / "hage"
    found = adapter._login_found(None)
    assert found.state == "unknown"
    assert "does not exist yet" in found.reason
    assert not adapter.home.root.exists()


@pytest.mark.parametrize(
    "store", ["not a database", None], ids=["not sqlite", "no credential table"]
)
def test_doctor_says_when_hages_store_cannot_be_read_for_a_sign_in(tmp_path, store):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    adapter.hage_home = tmp_path / "hage"
    adapter.home.store.parent.mkdir(parents=True)
    if store is None:
        sqlite3.connect(adapter.home.store).close()
    else:
        adapter.home.store.write_text(store)
    found = adapter._login_found(None)
    assert found.state == "unknown"
    assert "could not read the sign-ins" in found.reason
    assert "does not exist yet" not in found.reason
    assert "opencode auth login --standalone" in found.reason


def test_the_login_check_uses_the_home_the_doctor_is_given(tmp_path):
    adapter = OpencodeAdapter(str(tmp_path / "none.db"))
    other = tmp_path / "other"
    credentials(OpencodeHome.under(other).store, ("claude-agent", 1))
    assert adapter._login_found(SimpleNamespace(home=other)).state == "ok"


def test_a_session_in_neither_store_has_no_read_path(stores):
    stores.user.session("ses_theirs")
    assert stores.adapter.read_path_for("ses_new") is None


def test_a_created_session_with_no_transcript_has_no_terminal_command(stores):
    adapter = stores.adapter
    created = {"agentSessionId": "ses_new", "origin": "created", "transcript": None}
    assert adapter.resume_argv(created) is None
    foreign = {"agentSessionId": "ses_new", "origin": "foreign", "transcript": None}
    assert adapter.resume_argv(foreign) == ["opencode", "-s", "ses_new"]


async def test_a_created_session_loads_hages_plugin_from_its_own_config_home(
    opencode_rigs, paths
) -> None:
    rig = opencode_rigs(root=paths.home / "rig")
    config = rig.root / "hage" / "opencode" / "config"
    plugin = config / "opencode" / "plugins" / "hage.ts"
    plugin.parent.mkdir(parents=True)
    plugin.write_text("// an older hage's plugin\n")
    await rig.create(mode="default")
    assert plugin.read_text() == HOOK.render(Paths.resolve(rig.root / "hage").socket)
    [env] = rig.fact("env")
    assert (env["XDG_CONFIG_HOME"], env["HAGE_STARTED"]) == (str(config), "1")

    os.utime(plugin, (1, 1))
    await rig.create(mode="default")
    assert plugin.stat().st_mtime == 1


def test_a_socket_path_past_the_unix_limit_writes_no_plugin_and_says_why(tmp_path, caplog):
    plugin = tmp_path / "config" / "opencode" / "plugins" / "hage.ts"
    with caplog.at_level("WARNING", logger="hage.extensions.opencode.adapter"):
        _write_plugin(plugin, tmp_path / ("h" * 120))
    assert not plugin.exists()
    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert "plugin" in record.getMessage()
