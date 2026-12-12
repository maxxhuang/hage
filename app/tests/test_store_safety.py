"""The store at a daemon start: a backup before a migration, one transaction per
migration, and a refusal of a store from a newer hage."""

from __future__ import annotations

import fcntl
import sqlite3
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage import store as store_module
from hage.daemon import DaemonAlreadyRunning, run
from hage.paths import Paths
from hage.store import _MIGRATIONS, SCHEMA_VERSION, Store, StoreTooNew

OLD = SCHEMA_VERSION - 1


def _old_store(path: Path, version: int = OLD) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    for i, script in enumerate(_MIGRATIONS[:version]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.execute(
        "INSERT INTO session (session_id, agent_type, origin, cwd, liveness, created_at)"
        " VALUES ('s_1', 'claude', 'created', '/tmp', 'alive', 1.0)"
    )
    conn.close()


def _version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _backups(path: Path) -> list[Path]:
    folder = path.parent / "backups"
    return sorted(folder.glob("hage.db.v*")) if folder.exists() else []


def test_an_old_store_is_backed_up_before_it_migrates(tmp_path):
    path = tmp_path / "hage.db"
    _old_store(path)

    store = Store.open(path)

    migration = store.migration
    assert (migration.from_version, migration.to_version) == (OLD, SCHEMA_VERSION)
    assert migration.backup is not None
    assert migration.backup.parent == tmp_path / "backups"
    assert migration.backup.name.startswith(f"hage.db.v{OLD}.")
    assert _version(migration.backup) == OLD
    backed = sqlite3.connect(migration.backup)
    assert backed.execute("SELECT session_id FROM session").fetchall() == [("s_1",)]
    backed.close()
    store.close()


def test_a_fresh_store_migrates_with_no_backup(tmp_path):
    store = Store.open(tmp_path / "hage.db")

    assert store.migration.from_version == 0
    assert store.migration.backup is None
    assert _backups(tmp_path / "hage.db") == []
    store.close()


def test_a_current_store_opens_with_no_migration_and_no_new_backup(tmp_path):
    path = tmp_path / "hage.db"
    Store.open(path).close()

    store = Store.open(path)

    assert store.migration is None
    assert _backups(path) == []
    store.close()


def test_only_the_last_three_backups_are_kept(tmp_path):
    path = tmp_path / "hage.db"
    folder = tmp_path / "backups"
    folder.mkdir()
    older = [folder / f"hage.db.v{OLD}.2020010{n}-000000-000000" for n in range(4)]
    for old in older:
        old.write_bytes(b"")
    _old_store(path)

    store = Store.open(path)

    kept = _backups(path)
    assert len(kept) == 3
    assert store.migration.backup in kept
    assert older[0] not in kept
    assert older[1] not in kept
    store.close()


def test_a_failed_migration_leaves_its_version_and_its_tables_as_they_were(tmp_path, monkeypatch):
    path = tmp_path / "hage.db"
    _old_store(path)
    broken = "CREATE TABLE probe (x INTEGER); INSERT INTO no_such_table VALUES (1);"
    migrations = list(_MIGRATIONS)
    migrations[OLD] = broken
    monkeypatch.setattr(store_module, "_MIGRATIONS", migrations)

    with pytest.raises(sqlite3.OperationalError):
        Store.open(path)

    assert _version(path) == OLD
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert "probe" not in tables
    assert "session" in tables


def test_a_store_from_a_newer_hage_is_refused_and_left_alone(tmp_path):
    path = tmp_path / "hage.db"
    Store.open(path).close()
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()

    with pytest.raises(StoreTooNew) as refused:
        Store.open(path)

    message = str(refused.value)
    assert f"version {SCHEMA_VERSION + 1}" in message
    assert f"version {SCHEMA_VERSION}" in message
    assert "newer hage" in message
    assert "restore a backup" in message
    assert _version(path) == SCHEMA_VERSION + 1
    assert _backups(path) == []


async def test_a_daemon_that_cannot_lock_changes_nothing_in_an_old_store(paths: Paths):
    _old_store(paths.db)
    lock = paths.lock.open("a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    try:
        with pytest.raises(DaemonAlreadyRunning):
            await run(paths)
    finally:
        lock.close()

    assert _version(paths.db) == OLD
    assert _backups(paths.db) == []


async def test_a_daemon_refuses_a_newer_store_and_gives_the_lock_back(paths: Paths):
    Store.open(paths.db).close()
    conn = sqlite3.connect(paths.db)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()

    with pytest.raises(StoreTooNew):
        await run(paths)

    lock = paths.lock.open("a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock.close()


async def test_an_autostart_that_refuses_a_newer_store_says_why(paths: Paths, monkeypatch):
    from hage.client import AUTOSTART_ENV, DaemonUnreachable, connect_or_start

    monkeypatch.setenv(AUTOSTART_ENV, "1")

    Store.open(paths.db).close()
    conn = sqlite3.connect(paths.db)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()

    with pytest.raises(DaemonUnreachable) as refused:
        await connect_or_start(paths)

    message = str(refused.value)
    assert "stopped at start" in message
    assert f"version {SCHEMA_VERSION + 1}" in message
    assert f"version {SCHEMA_VERSION}" in message
    assert "newer hage" in message


async def test_ping_reports_the_migration_this_start_ran(paths: Paths, adapter):
    _old_store(paths.db)

    async with running_daemon(paths, adapter):
        first = await call(paths, "daemon.ping")
    async with running_daemon(paths, adapter):
        second = await call(paths, "daemon.ping")

    assert first["migration"]["from"] == OLD
    assert first["migration"]["to"] == SCHEMA_VERSION
    assert Path(first["migration"]["backup"]).parent == paths.home / "backups"
    assert second["migration"] is None
