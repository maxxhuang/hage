"""The claude format check (#962): the `version` of the newest transcript record that has one,
against the range measured for the writer named by the record's `entrypoint`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hage import preflight
from hage.adapters.transcripts import read_delta
from hage.extensions.claude.transcripts import claude_format_marker, claude_updates
from hage.paths import Paths

LOOKED_FOR = "the version of the newest claude transcript record"
TESTED = "cli and sdk-cli 2.1.285 to 2.1.311, sdk-ts 2.1.285 to 2.1.293"


def record(kind: str, version: str | None = None, entrypoint: str | None = None, **extra) -> dict:
    body = {"type": kind, "sessionId": "ses-1", **extra}
    if version is not None:
        body["version"] = version
    if entrypoint is not None:
        body["entrypoint"] = entrypoint
    return body


def write_transcript(home: Path, records: list[dict], name: str = "ses-1") -> Path:
    folder = home / ".claude" / "projects" / "-work"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def turns(version: str | None, entrypoint: str | None) -> list[dict]:
    """The head claude writes, then a turn that carries the version and the writer."""
    return [
        record("queue-operation", operation="enqueue"),
        record("queue-operation", operation="dequeue"),
        record(
            "user",
            version=version,
            entrypoint=entrypoint,
            cwd="/work",
            message={"role": "user", "content": "a prompt"},
        ),
        record("ai-title", aiTitle="A title"),
    ]


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def format_row(home: Path) -> tuple[preflight.Diagnosed, preflight.Unmet]:
    diagnosed = next(
        d for d in preflight.diagnose(Paths(home)).features if d.feature.id == "claude-format"
    )
    rows = [*diagnosed.unmet, *diagnosed.met]
    return diagnosed, next(u for u in rows if u.check.id == "claude-format")


def test_the_marker_is_the_version_of_the_newest_record_that_has_one(home):
    records = [
        record("queue-operation", operation="enqueue"),
        record("user", version="2.1.300", entrypoint="cli", cwd="/work"),
        record("assistant", version="2.1.311", entrypoint="cli", cwd="/work"),
        record("last-prompt", lastPrompt="a prompt"),
    ]
    path = write_transcript(home, records)
    assert claude_format_marker(str(path)) == ("2.1.311", "cli")


def test_a_transcript_with_no_version_has_no_marker(home):
    path = write_transcript(home, [record("queue-operation"), record("ai-title", aiTitle="t")])
    assert claude_format_marker(str(path)) is None


def test_with_no_transcript_the_check_is_ok_and_says_no_file_yet(home):
    (home / ".claude" / "projects").mkdir(parents=True)
    diagnosed, row = format_row(home)
    assert (diagnosed.state, row.state, row.found.found) == ("available", "ok", "no file yet")


@pytest.mark.parametrize(
    ("entrypoint", "version"),
    [("cli", "2.1.311"), ("sdk-cli", "2.1.311"), ("sdk-ts", "2.1.293"), ("cli", "2.1.285")],
)
def test_a_version_in_its_writers_range_is_ok(home, entrypoint, version):
    write_transcript(home, turns(version, entrypoint))
    diagnosed, row = format_row(home)
    assert (diagnosed.state, row.state) == ("available", "ok")


@pytest.mark.parametrize(
    ("entrypoint", "version", "found"),
    [
        ("cli", "2.2.0", "2.2.0 (cli)"),
        ("cli", "2.1.284", "2.1.284 (cli)"),
        ("sdk-ts", "2.1.311", "2.1.311 (sdk-ts)"),
        ("opencode", "2.1.311", "2.1.311 (opencode)"),
        (None, "2.1.311", "2.1.311 (no entrypoint)"),
    ],
)
def test_a_version_outside_its_writers_range_warns_with_the_found_and_tested_values(
    home, entrypoint, version, found
):
    write_transcript(home, turns(version, entrypoint))
    diagnosed, row = format_row(home)
    assert diagnosed.state == "unknown"
    assert row.state == "unknown"
    assert row.check.id == "claude-format"
    assert row.found.found == found
    assert row.found.looked_for == LOOKED_FOR
    assert row.reason == f"found {found}, tested {TESTED}"


def test_a_transcript_with_no_marker_warns_with_no_marker(home):
    write_transcript(home, turns(None, None))
    diagnosed, row = format_row(home)
    assert diagnosed.state == "unknown"
    assert row.found.found == "no marker"
    assert row.reason == f"found no marker, tested {TESTED}"


def test_a_mismatch_does_not_stop_the_reader_from_returning_its_records(home):
    path = write_transcript(home, turns("9.9.9", "cli"))
    result = read_delta(str(path), None, claude_updates)
    assert [u["sessionUpdate"] for u in result.updates] == [
        "user_message_chunk",
        "session_info_update",
    ]
