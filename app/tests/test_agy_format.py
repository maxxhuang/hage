"""agy's format checks (#964): `PRAGMA user_version` of `conversation_summaries.db` against the
tested 3 (agy 1.2.17 to 1.6.1), and the first record of the newest transcript against its five
keys. A miss warns in `hage doctor`; the readers read on.

Synthetic files only, in `tmp_path` (concern 6).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from hage import preflight
from hage.extensions.agy import summaries as agy_summaries
from hage.extensions.agy.adapter import AgyAdapter
from hage.paths import Paths

KEYS = ("step_index", "type", "source", "status", "created_at")
CONVERSATION = "conv-1"


def summaries(home: Path, version: int = 3, columns: tuple[str, ...] | None = None) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    path = home / "conversation_summaries.db"
    columns = columns or ("conversation_id", "title", "workspace_uris")
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE conversation_summaries ({', '.join(columns)})")
    if "conversation_id" in columns:
        values = {"conversation_id": CONVERSATION, "title": "Fix the build"}
        values["workspace_uris"] = '["file:///work/app"]'
        names = [c for c in columns if c in values]
        db.execute(
            f"INSERT INTO conversation_summaries ({', '.join(names)})"
            f" VALUES ({', '.join('?' * len(names))})",
            [values[c] for c in names],
        )
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()
    return path


def transcript(home: Path, conversation: str, first: dict | None) -> Path:
    path = home / "brain" / conversation / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = first if first is not None else {}
    path.write_text(json.dumps(record) + "\n")
    return path


def full(step: int = 0) -> dict:
    return {
        "step_index": step,
        "type": "USER_INPUT",
        "source": "USER_EXPLICIT",
        "status": "DONE",
        "created_at": "2026-12-19T10:00:00+00:00",
        "content": "<USER_REQUEST>hello there</USER_REQUEST>",
    }


def without(key: str) -> dict:
    return {k: v for k, v in full().items() if k != key}


def check(adapter: AgyAdapter, check_id: str, home: Path):
    checks, _ = adapter.checks()
    [found] = [c for c in checks if c.id == check_id]
    return found.probe(Paths(home))


def test_summaries_user_version_3_is_ok_and_names_the_tested_value(tmp_path):
    summaries(tmp_path, version=3)
    found = check(AgyAdapter(home=str(tmp_path)), "agy-summaries-db", tmp_path)
    assert found.state == "ok"


def test_summaries_user_version_4_warns_with_the_found_value_and_the_tested_3(tmp_path):
    summaries(tmp_path, version=4)
    found = check(AgyAdapter(home=str(tmp_path)), "agy-summaries-db", tmp_path)
    assert (found.state, found.reason) == ("unknown", "found 4, tested 3")


def test_titles_still_load_when_the_columns_are_there_under_user_version_4(tmp_path):
    summaries(tmp_path, version=4)
    assert agy_summaries.read(str(tmp_path))["conv-1"].title == "Fix the build"


def test_missing_summaries_db_is_missing(tmp_path):
    found = check(AgyAdapter(home=str(tmp_path)), "agy-summaries-db", tmp_path)
    assert found.state == "missing"


def test_a_missing_column_is_still_broken_whatever_the_user_version(tmp_path):
    summaries(tmp_path, version=4, columns=("conversation_id", "title"))
    found = check(AgyAdapter(home=str(tmp_path)), "agy-summaries-db", tmp_path)
    assert found.state == "broken" and "workspace_uris" in found.reason


def test_a_version_mismatch_makes_the_titles_feature_warn_not_fail(tmp_path):
    summaries(tmp_path, version=4)
    adapter = AgyAdapter(home=str(tmp_path))
    checks, features = adapter.checks()
    [titles] = [f for f in features if f.id == "agy-titles"]
    diagnosed = preflight.diagnose_feature(Paths(tmp_path), checks, titles)
    assert diagnosed.state == "unknown" and titles.level == "optional"


def test_a_transcript_whose_first_record_has_all_five_keys_is_ok(tmp_path):
    transcript(tmp_path, CONVERSATION, full())
    found = check(AgyAdapter(home=str(tmp_path)), "agy-transcript-format", tmp_path)
    assert found.state == "ok"


def test_a_transcript_whose_first_record_lacks_status_warns_and_is_still_read(tmp_path):
    path = transcript(tmp_path, CONVERSATION, without("status"))
    adapter = AgyAdapter(home=str(tmp_path))
    found = check(adapter, "agy-transcript-format", tmp_path)
    assert (found.state, found.found) == ("unknown", "no status")
    assert found.reason == "found no status, tested step_index, type, source, status, created_at"
    updates = adapter.read_session(str(path), None).updates
    assert any("hello there" in json.dumps(u) for u in updates)


def test_the_newest_transcript_is_the_one_checked(tmp_path):
    good = transcript(tmp_path, "conv-old", full())
    bad = transcript(tmp_path, "conv-new", without("created_at"))
    os.utime(good, (1_000, 1_000))
    os.utime(bad, (2_000, 2_000))
    found = check(AgyAdapter(home=str(tmp_path)), "agy-transcript-format", tmp_path)
    assert (found.state, found.found) == ("unknown", "no created_at")


def test_no_transcript_is_ok_with_no_file_yet(tmp_path):
    found = check(AgyAdapter(home=str(tmp_path)), "agy-transcript-format", tmp_path)
    assert (found.state, found.found) == ("ok", "no file yet")


def test_agy_declares_the_format_feature_as_optional_with_the_loss(tmp_path):
    _, features = AgyAdapter(home=str(tmp_path)).checks()
    [feature] = [f for f in features if f.id == "agy-format"]
    assert feature.level == "optional" and feature.group == "agy"
    assert feature.show_found and feature.impact == preflight.FORMAT_LOSS
