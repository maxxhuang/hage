"""The format checks of omp and pi (`omp-format`, `pi-format`): the session header `version`
against the tested 3, the newest file read, and omp's daemon record state (#963).

Synthetic files only, in `tmp_path` (concern 6). A version other than 3 still reads.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from hage.adapters.pi_family import omp_identity
from hage.extensions.omp import adapter as omp_adapter
from hage.extensions.omp import jobs as omp_jobs
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi import adapter as pi_adapter
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths

ID = "01JPI0000000000000000000AA"


def header(version: int | None = 3, cwd: str = "/work", ident: str = ID) -> dict:
    record = {"type": "session", "id": ident, "cwd": cwd}
    if version is not None:
        record["version"] = version
    return record


def write(path: Path, *records: dict | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in records]
    path.write_text("\n".join(lines) + "\n")
    return path


def omp_session(root: Path, version: int | None = 3) -> Path:
    """omp: line 1 is the 256-byte title slot, line 2 the session header."""
    return write(
        root / "-work" / f"2026_{ID}.jsonl",
        {"type": "title", "title": "t"},
        header(version),
        {"type": "message", "id": "m1", "message": {"role": "user", "content": "hi"}},
    )


def pi_session(root: Path, version: int | None = 3) -> Path:
    return write(
        root / "-work" / f"2026_{ID}.jsonl",
        header(version),
        {"type": "message", "id": "m1", "message": {"role": "user", "content": "hi"}},
    )


def age(path: Path, mtime: float) -> None:
    os.utime(path, (mtime, mtime))


def check(adapter, check_id: str, home: Path):
    checks, _ = adapter.checks()
    [found] = [c for c in checks if c.id == check_id]
    return found.probe(Paths(home))


def use_omp_sessions(monkeypatch, root: Path) -> None:
    monkeypatch.setattr(omp_adapter, "SESSIONS_ROOT", str(root))


def test_omp_identity_still_reads_the_id_and_cwd_from_the_header(tmp_path):
    assert omp_identity(str(omp_session(tmp_path, version=4))) == (ID, "/work")


def test_no_session_file_is_ok_with_no_file_yet(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found) == ("ok", "no file yet")


def test_omp_version_3_is_ok_and_names_the_tested_value(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    omp_session(tmp_path / "sessions", version=3)
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found, found.reason) == ("ok", "3", "tested 3")


def test_omp_version_4_warns_with_the_found_value_and_the_tested_3(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    omp_session(tmp_path / "sessions", version=4)
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found, found.reason) == ("unknown", "4", "found 4, tested 3")


def test_omp_header_less_session_warns_as_no_marker(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    omp_session(tmp_path / "sessions", version=None)
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found) == ("unknown", "no marker")
    assert found.reason == "found no marker, tested 3"


def test_an_omp_subagent_file_with_version_4_is_the_newest_and_warns(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    session = omp_session(tmp_path / "sessions", version=3)
    age(session, 500)
    sub = write(session.with_suffix("") / "0-Explore.jsonl", header(4, ident="sub"))
    age(sub, 1_000)
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found) == ("unknown", "4")


def test_a_changes_journal_is_skipped_and_the_session_is_checked(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    session = omp_session(tmp_path / "sessions", version=3)
    age(session, 500)
    journal = write(session.with_suffix("") / "changes.jsonl", {"op": "commit"})
    age(journal, 1_000)
    found = check(OmpAdapter(), "omp-format-session", tmp_path)
    assert (found.state, found.found) == ("ok", "3")


def test_a_version_4_omp_session_is_still_read(monkeypatch, tmp_path):
    use_omp_sessions(monkeypatch, tmp_path / "sessions")
    session = omp_session(tmp_path / "sessions", version=4)
    result = OmpAdapter().files.read(str(session), None)
    assert "user_message_chunk" in [u["sessionUpdate"] for u in result.updates]


def test_pi_version_4_warns_and_is_still_read(monkeypatch, tmp_path):
    monkeypatch.setattr(pi_adapter, "SESSIONS_ROOT", str(tmp_path / "sessions"))
    session = pi_session(tmp_path / "sessions", version=4)
    found = check(PiAdapter(), "pi-format-session", tmp_path)
    assert (found.state, found.found, found.reason) == ("unknown", "4", "found 4, tested 3")
    assert PiAdapter().files.read(str(session), None).updates


def test_pi_version_3_is_ok(monkeypatch, tmp_path):
    monkeypatch.setattr(pi_adapter, "SESSIONS_ROOT", str(tmp_path / "sessions"))
    pi_session(tmp_path / "sessions", version=3)
    found = check(PiAdapter(), "pi-format-session", tmp_path)
    assert (found.state, found.found) == ("ok", "3")


def test_a_pi_file_below_the_session_folder_is_not_the_newest(monkeypatch, tmp_path):
    monkeypatch.setattr(pi_adapter, "SESSIONS_ROOT", str(tmp_path / "sessions"))
    session = pi_session(tmp_path / "sessions", version=3)
    age(session, 500)
    deeper = write(session.with_suffix("") / "0-Explore.jsonl", header(4, ident="sub"))
    age(deeper, 1_000)
    found = check(PiAdapter(), "pi-format-session", tmp_path)
    assert (found.state, found.found) == ("ok", "3")


def test_omp_and_pi_declare_their_format_feature_as_optional_and_show_what_they_found():
    for adapter, agent in ((OmpAdapter(), "omp"), (PiAdapter(), "pi")):
        _, features = adapter.checks()
        [feature] = [f for f in features if f.id == f"{agent}-format"]
        assert feature.level == "optional" and feature.group == agent
        assert feature.show_found


def test_the_omp_daemon_state_warns_on_a_state_omp_does_not_have(monkeypatch, tmp_path):
    root = tmp_path / "daemons"
    meta = write(root / "scope" / "daemons" / "srv" / "meta.json", {"daemon": {"state": "ready"}})
    monkeypatch.setattr(omp_adapter, "DAEMONS_ROOT", str(root))
    assert check(OmpAdapter(), "omp-daemon-record", tmp_path).state == "ok"
    meta.write_text(json.dumps({"daemon": {"state": "zombie"}}))
    found = check(OmpAdapter(), "omp-daemon-record", tmp_path)
    assert (found.state, found.found) == ("unknown", "zombie")
    assert "starting, running, ready, restarting, stopping, exited, failed" in found.reason


def test_no_omp_daemon_record_is_ok(monkeypatch, tmp_path):
    monkeypatch.setattr(omp_adapter, "DAEMONS_ROOT", str(tmp_path / "none"))
    found = check(OmpAdapter(), "omp-daemon-record", tmp_path)
    assert (found.state, found.found) == ("ok", "no file yet")


def test_an_omp_daemon_record_in_an_unknown_state_is_kept_as_its_row(tmp_path):
    root = tmp_path / "daemons"
    write(
        root / "scope" / "daemons" / "srv" / "meta.json",
        {"daemon": {"id": "d1", "name": "srv", "state": "zombie"}},
    )
    record, other = omp_jobs._daemon_record(root, "srv", "d1")
    assert record is not None and record["state"] == "zombie" and other is False
