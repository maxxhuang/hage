"""Claude Code sessions that OpenCode's `claude-agent` provider drives are not claude sessions (#1012).

Claude Code records the program that drives it (`CLAUDE_CODE_ENTRYPOINT`) as `entrypoint` on each
transcript record that has a `cwd` and in its heartbeat file. Measured with claude 2.1.311: the
provider's child has the value `opencode`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage.adapters.base import ProcessHandle
from hage.extensions.claude.adapter import ClaudeAdapter

PROVIDER_ARGV = (
    "claude",
    "--output-format",
    "stream-json",
    "--input-format",
    "stream-json",
    "--setting-sources=",
    "--session-id=ses-oc",
)


def write_transcript(home: Path, session_id: str, entrypoint: str | None) -> Path:
    """The head claude writes: `queue-operation` records with no `cwd` or `entrypoint`, then the
    records that carry both."""
    folder = home / ".claude" / "projects" / "-work"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session_id}.jsonl"
    extra = {} if entrypoint is None else {"entrypoint": entrypoint}
    records = [
        {"type": "queue-operation", "operation": "enqueue", "sessionId": session_id},
        {"type": "queue-operation", "operation": "dequeue", "sessionId": session_id},
        {
            "type": "user",
            "sessionId": session_id,
            "cwd": "/work",
            "timestamp": "2026-12-23T14:27:31.036Z",
            "message": {"role": "user", "content": "a prompt"},
            **extra,
        },
        {"type": "ai-title", "sessionId": session_id, "aiTitle": "A title", **extra},
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    return path


def write_heartbeat(home: Path, pid: int, session_id: str, entrypoint: str | None) -> None:
    folder = home / ".claude" / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    beat = {"pid": pid, "sessionId": session_id, "cwd": "/work", "kind": "interactive"}
    if entrypoint is not None:
        beat["entrypoint"] = entrypoint
    (folder / f"{pid}.json").write_text(json.dumps(beat))


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_a_sweep_leaves_out_a_transcript_the_opencode_provider_wrote(home):
    write_transcript(home, "ses-oc", "opencode")
    write_transcript(home, "ses-cli", "cli")
    write_transcript(home, "ses-old", None)

    found = {f.agent_session_id for f in ClaudeAdapter().files.enumerate(None)}

    assert found == {"ses-cli", "ses-old"}


def test_the_inventory_leaves_out_a_transcript_the_opencode_provider_wrote(home):
    write_transcript(home, "ses-oc", "opencode")
    write_transcript(home, "ses-cli", "cli")

    found = {f.agent_session_id for f in ClaudeAdapter().files.inventory()}

    assert found == {"ses-cli"}


@pytest.mark.parametrize("entrypoint", ["cli", "sdk-cli", "sdk-ts", None])
def test_a_process_of_another_program_is_a_claude_session(home, entrypoint):
    write_heartbeat(home, 321, "ses-1", entrypoint)
    handle = ProcessHandle(pid=321, argv=("claude",))
    adapter = ClaudeAdapter()

    found = adapter.recognize_process(handle)

    assert found is not None and found.agent_session_id == "ses-1"
    assert adapter.process_signature.matches(handle)


def test_a_process_the_opencode_provider_started_is_no_claude_session(home):
    write_heartbeat(home, 321, "ses-oc", "opencode")
    handle = ProcessHandle(pid=321, argv=PROVIDER_ARGV)
    adapter = ClaudeAdapter()

    assert adapter.recognize_process(handle) is None
    assert not adapter.process_signature.matches(handle)


def test_a_claude_process_with_no_heartbeat_is_still_one_hage_cannot_name(home):
    handle = ProcessHandle(pid=321, argv=("claude",))

    assert ClaudeAdapter().process_signature.matches(handle)


async def test_a_sweep_adopts_no_session_of_the_opencode_provider_and_counts_no_process(
    paths, adapter, home
):
    write_transcript(home, "ses-oc", "opencode")
    write_heartbeat(home, 102, "ses-oc", "opencode")
    write_transcript(home, "ses-cli", "cli")
    write_heartbeat(home, 101, "ses-cli", "cli")
    handles = [
        ProcessHandle(pid=101, argv=("claude",)),
        ProcessHandle(pid=102, argv=PROVIDER_ARGV),
    ]

    async with running_daemon(
        paths, adapter, scan=lambda: handles, adapters={"claude": ClaudeAdapter()}
    ) as d:
        swept = await call(paths, "session.discover")
        control = d.store.find_binding("claude", "ses-cli")
        provider = d.store.find_binding("claude", "ses-oc")

    assert control is not None
    assert provider is None
    assert swept["live"] == 1
    assert swept["unattributed"] == {}
