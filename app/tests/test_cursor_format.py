"""cursor-agent's format markers in `hage doctor` (#966, `docs/research/agent-format-markers.md`).

Stores and transcripts are synthetic, built in `tmp_path` by the helpers of
`test_cursor_adapter.py`. Nothing reads a real cursor home.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from test_cursor_adapter import (
    CHAT,
    WORKSPACE,
    assistant_step,
    build_store,
    one_turn_store,
    transcript,
    user_message,
)

from hage.agent_api import FORMAT_LOSS
from hage.extensions.cursor import store as cursor_store
from hage.extensions.cursor.adapter import CursorAdapter


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    chats, projects = tmp_path / "chats", tmp_path / "projects"
    chats.mkdir()
    projects.mkdir()
    return chats, projects


@pytest.fixture
def config(tmp_path: Path) -> Path:
    folder = tmp_path / "hage-cursor"
    folder.mkdir()
    return folder


def adapter_of(roots: tuple[Path, Path], config: Path) -> CursorAdapter:
    chats, projects = roots
    return CursorAdapter(chats=str(chats), projects=str(projects), config=str(config))


def check_of(adapter: CursorAdapter, check_id: str):
    checks, _ = adapter.checks()
    return next(c for c in checks if c.id == check_id)


def set_user_version(path: Path, version: int) -> None:
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()


def with_schema(store: Path, version: int = 1) -> None:
    """The chat's meta.json, with the `schemaVersion` cursor-agent writes."""
    meta = store.parent / "meta.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "schemaVersion": version}))


def acp_store(config: Path, *, version: int = 1, corrupt: bool = False) -> Path:
    """`acp-sessions/<chat>/store.db` in hage's config folder, as a created chat keeps it."""
    scratch = config.parent / "scratch"
    built = build_store(scratch, CHAT, [[user_message("Say hello")]], corrupt=corrupt)
    target = config / "acp-sessions" / CHAT / "store.db"
    target.parent.mkdir(parents=True)
    built.rename(target)
    set_user_version(target, version)
    return target


# -- cursor-store: user_version, the ACP store and meta.json schemaVersion -------------


def test_a_store_at_the_tested_user_version_is_ok(roots, config):
    chats, _ = roots
    path = one_turn_store(chats)
    set_user_version(path, 1)
    with_schema(path)
    assert check_of(adapter_of(roots, config), "cursor-store").probe(None).state == "ok"


def test_a_store_at_another_user_version_warns_with_both_numbers(roots, config):
    chats, _ = roots
    path = one_turn_store(chats)
    set_user_version(path, 2)
    with_schema(path)
    found = check_of(adapter_of(roots, config), "cursor-store").probe(None)
    assert found.state == "unknown"
    assert found.found == str(path)
    assert found.reason == "user_version found 2, tested 1"


def test_a_user_version_held_only_in_the_wal_is_read(roots, config):
    chats, _ = roots
    path = one_turn_store(chats)
    with_schema(path)
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("PRAGMA user_version = 1")
    writer.commit()
    try:
        assert check_of(adapter_of(roots, config), "cursor-store").probe(None).state == "ok"
    finally:
        writer.close()


def test_the_strict_parse_still_guards_a_store_with_the_tested_user_version(roots, config):
    chats, _ = roots
    path = build_store(chats, CHAT, [[user_message("hi")]], corrupt=True)
    set_user_version(path, 1)
    found = check_of(adapter_of(roots, config), "cursor-store").probe(None)
    assert found.state == "broken" and "hage shows transcripts" in found.reason


def test_the_newest_acp_store_is_examined_too(roots, config):
    chats, _ = roots
    cli = one_turn_store(chats)
    set_user_version(cli, 1)
    with_schema(cli)
    path = acp_store(config, version=2)
    found = check_of(adapter_of(roots, config), "cursor-store").probe(None)
    assert found.state == "unknown"
    assert found.found == str(path)
    assert found.reason == "user_version found 2, tested 1"


def test_an_acp_store_that_fails_the_guard_is_broken(roots, config):
    chats, _ = roots
    cli = one_turn_store(chats)
    set_user_version(cli, 1)
    with_schema(cli)
    path = acp_store(config, version=1, corrupt=True)
    found = check_of(adapter_of(roots, config), "cursor-store").probe(None)
    assert found.state == "broken"
    assert found.found == str(path)


def test_a_meta_json_with_another_schema_version_warns_and_cwd_and_title_still_load(roots, config):
    chats, _ = roots
    folder = one_turn_store(chats).parent
    set_user_version(folder / "store.db", 1)
    meta = json.loads((folder / "meta.json").read_text())
    (folder / "meta.json").write_text(json.dumps({**meta, "schemaVersion": 2}))
    found = check_of(adapter_of(roots, config), "cursor-store").probe(None)
    assert found.state == "unknown"
    assert found.reason == "schemaVersion found 2, tested 1"
    assert cursor_store.chat_cwd(str(chats), CHAT) == WORKSPACE
    assert cursor_store.chat_meta(str(chats), CHAT)["title"] == "Example chat"


def test_a_meta_json_with_another_schema_version_is_read_without_a_log_line(roots, caplog):
    chats, _ = roots
    folder = one_turn_store(chats).parent
    meta = json.loads((folder / "meta.json").read_text())
    (folder / "meta.json").write_text(json.dumps({**meta, "schemaVersion": 2}))
    with caplog.at_level(logging.WARNING):
        assert cursor_store.chat_cwd(str(chats), CHAT) == WORKSPACE
    assert "schemaVersion" not in caplog.text


def test_a_store_at_another_user_version_that_fails_the_strict_parse_reads_the_transcript(
    roots, config, caplog
):
    chats, projects = roots
    store = build_store(chats, CHAT, [[user_message("hi"), assistant_step("hello")]], corrupt=True)
    set_user_version(store, 2)
    result = adapter_of(roots, config).read_session(str(transcript(projects, CHAT)), None)
    assert any(u["sessionUpdate"] == "tool_call_update" for u in result.updates)
    assert "reading its transcript instead" in caplog.text


def test_a_store_at_another_user_version_is_still_read_in_full(roots, config):
    chats, _ = roots
    path = one_turn_store(chats)
    set_user_version(path, 2)
    updates = cursor_store.chat_updates(str(path), CHAT)
    assert any(u.get("sessionUpdate") == "agent_message_chunk" for u in updates)


# -- cursor-format: the first record of the newest transcript -------------------------


def transcript_at(projects: Path, chat: str, lines: list[dict]) -> Path:
    folder = projects / "workspace-example" / "agent-transcripts" / chat
    folder.mkdir(parents=True)
    path = folder / f"{chat}.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def test_a_transcript_that_starts_with_message_and_role_is_ok(roots, config):
    _, projects = roots
    transcript_at(
        projects, CHAT, [{"role": "user", "message": {"content": [{"type": "text", "text": "hi"}]}}]
    )
    found = check_of(adapter_of(roots, config), "cursor-format").probe(None)
    assert found.state == "ok" and found.found == "message, role"


def test_a_transcript_that_starts_with_turn_ended_is_ok(roots, config):
    _, projects = roots
    transcript_at(projects, CHAT, [{"type": "turn_ended", "status": "success"}])
    assert check_of(adapter_of(roots, config), "cursor-format").probe(None).state == "ok"


def test_a_transcript_of_another_shape_warns_with_the_keys_it_has(roots, config):
    _, projects = roots
    transcript_at(projects, CHAT, [{"kind": "note", "body": "hi"}])
    found = check_of(adapter_of(roots, config), "cursor-format").probe(None)
    assert found.state == "unknown"
    assert found.found == "body, kind"
    assert "tested message, role" in found.reason


def test_no_transcript_yet_is_ok(roots, config):
    found = check_of(adapter_of(roots, config), "cursor-format").probe(None)
    assert found.state == "ok" and found.found == "no file yet"


def test_the_format_feature_is_optional_and_shows_what_it_found(roots, config):
    _, features = adapter_of(roots, config).checks()
    [feature] = [f for f in features if f.id == "cursor-format"]
    assert feature.level == "optional"
    assert feature.show_found is True
    assert feature.impact == FORMAT_LOSS
    assert [r.checks for r in feature.requirements] == [("cursor-format",)]
