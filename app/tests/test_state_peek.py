"""`hage.state.peek()`: a read of one extension's state that never creates hage.db (#737)."""

from __future__ import annotations

import sqlite3

from hage.extension_host import StateStore, _StatePeek, _StateView


def test_a_missing_db_reads_the_defaults_and_is_not_created(tmp_path):
    db = tmp_path / "hage.db"
    peek = _StatePeek(db, "scheduler")
    assert peek.get("switch", {"on": True}) == {"on": True}
    assert peek.items("s/") == []
    assert not db.exists()


def test_a_peek_reads_what_the_extension_stored_and_no_other(tmp_path):
    db = tmp_path / "hage.db"
    _StateView(StateStore(db), "scheduler").put("s/a", {"name": "nightly"})
    _StateView(StateStore(db), "scheduler").put("s/b", {"name": "weekly"})
    _StateView(StateStore(db), "other").put("s/c", {"name": "foreign"})
    peek = _StatePeek(db, "scheduler")
    assert peek.get("s/a") == {"name": "nightly"}
    assert peek.get("s/zz", "none") == "none"
    assert peek.items("s/") == [("s/a", {"name": "nightly"}), ("s/b", {"name": "weekly"})]


def test_a_peek_writes_nothing_to_a_db_that_exists(tmp_path):
    db = tmp_path / "hage.db"
    StateStore(db)
    before = _schema(db)
    _StatePeek(db, "scheduler").items()
    assert _schema(db) == before


def test_a_db_with_no_state_table_reads_the_defaults_and_gains_no_table(tmp_path):
    db = tmp_path / "hage.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE other (a TEXT)")
    con.commit()
    con.close()
    before = _schema(db)
    peek = _StatePeek(db, "scheduler")
    assert peek.get("switch", {"on": True}) == {"on": True}
    assert peek.items() == []
    assert _schema(db) == before


def _schema(db) -> list[tuple[str, str]]:
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT type, name FROM sqlite_master ORDER BY name").fetchall()
    finally:
        con.close()
