"""A turn the agent starts by itself, seen in its transcript, is a turn like any other (#231).

The records are omp's (`test_omp_own_turns.py`); the fake agent writes them to a file the
daemon follows, as it follows omp's transcript.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_acp_proxy import View, new_session
from test_omp_own_turns import assistant, async_result, tool_result, user

from hage import daemon as daemon_module
from hage.client import RemoteError
from hage.extensions.omp.own_turns import OwnTurns
from hage.paths import Paths


class OwnTurnAdapter(FakeAdapter):
    def __init__(self, transcript: Path) -> None:
        super().__init__()
        self.transcript = transcript

    def transcript_for(self, agent_session_id: str) -> str:
        return str(self.transcript)

    def own_turns(self) -> OwnTurns:
        return OwnTurns()


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch) -> None:
    monkeypatch.setattr(daemon_module, "OWN_TURN_POLL", 0.01)


def write(path: Path, *records: dict) -> None:
    with path.open("a") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")


def kinds(d: Any, sid: str) -> list[str]:
    return [e["update"]["sessionUpdate"] for e in d.journal.read(sid).entries]


async def until(test) -> Any:
    async with asyncio.timeout(5):
        while not (found := test()):
            await asyncio.sleep(0.01)
    return found


async def row(paths: Paths, sid: str) -> dict:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == sid)


async def test_the_agents_own_turn_is_a_turn_pair_in_the_journal_with_what_it_said(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    write(transcript, user("launch"), assistant("stop", "launched"))
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        write(transcript, async_result("SleepyProbe"))
        await until(lambda: "turn_started" in kinds(d, sid))
        running = await row(paths, sid)
        write(
            transcript,
            assistant("toolUse", tool="c1"),
            tool_result("c1"),
            assistant("stop", "got it"),
        )
        await until(lambda: "turn_ended" in kinds(d, sid))
        idle = await row(paths, sid)
        entries = d.journal.read(sid).entries
    start, end = entries[0]["update"], entries[-1]["update"]
    assert start == {
        "sessionUpdate": "turn_started",
        "requestId": start["requestId"],
        "from": "agent",
        "prompt": "Background job SleepyProbe has completed.",
    }
    assert end == {
        "sessionUpdate": "turn_ended",
        "requestId": start["requestId"],
        "stopReason": "end_turn",
    }
    said = [
        e["update"]["content"]["text"]
        for e in entries
        if e["update"]["sessionUpdate"] == "agent_message_chunk"
    ]
    assert said == ["got it"]
    # Older history is read from the transcript up to where the turn started.
    assert (
        entries[0]["transcriptSize"]
        == len(json.dumps(user("launch")) + json.dumps(assistant("stop", "launched"))) + 2
    )
    assert (running["turn"], running["duringTurn"], running["ownTurn"]) == (
        "running",
        "queue",
        True,
    )
    assert (idle["turn"], idle["ownTurn"]) == ("idle", False)


async def test_a_prompt_during_the_agents_own_turn_waits_for_its_end(
    paths: Paths, tmp_path: Path
) -> None:
    """omp 17.4.0 fails a prompt during its own turn ("Internal error") and drops it."""
    transcript = tmp_path / "t.jsonl"
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        write(transcript, async_result("A"))
        await until(lambda: "turn_started" in kinds(d, sid))

        sent = await call(paths, "session.prompt", {"sessionId": sid, "text": "next"})
        await asyncio.sleep(0.1)
        before = list(adapter.created[0].prompts)
        write(transcript, assistant("stop", "done"))
        await until(lambda: adapter.created[0].prompts)
        await until(lambda: kinds(d, sid).count("turn_ended") == 2)
        starts = [
            e["update"]
            for e in d.journal.read(sid).entries
            if e["update"]["sessionUpdate"] == "turn_started"
        ]
    assert sent["sent"] == "queued"
    assert before == []
    assert adapter.created[0].prompts == ["next"]
    assert [s.get("prompt") for s in starts] == ["Background job A has completed.", "next"]


async def test_the_agents_own_turn_cannot_be_interrupted(paths: Paths, tmp_path: Path) -> None:
    """omp 17.4.0 ignores an ACP cancel during its own turn."""
    transcript = tmp_path / "t.jsonl"
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        write(transcript, async_result("A"))
        await until(lambda: "turn_started" in kinds(d, sid))
        with pytest.raises(RemoteError, match="started this turn by itself"):
            await call(paths, "session.cancel", {"sessionId": sid})
    assert adapter.created[0].cancelled is False


async def test_a_stop_during_the_agents_own_turn_ends_it_with_no_known_outcome(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        write(transcript, async_result("A"))
        await until(lambda: "turn_started" in kinds(d, sid))
        await call(paths, "session.stop", {"sessionId": sid})
        end = d.journal.read(sid).entries[-1]["update"]
    assert (end["sessionUpdate"], end["outcome"]) == ("turn_ended", "unknown")


async def test_a_view_shows_the_agents_own_turn_as_a_card_with_the_notice(
    paths: Paths, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        view = View(paths, sid, "toad")
        await view.attached(sid)
        write(transcript, async_result("A"))
        card = await view.until(
            lambda m: str(
                ((m.get("params") or {}).get("update") or {}).get("toolCallId", "")
            ).startswith("hage-turn-")
        )
        write(transcript, assistant("stop", "all done"))
        await view.until(
            lambda m: ((m.get("params") or {}).get("update") or {}).get("status") == "completed"
        )
        await view.close()
    card = card["params"]["update"]
    assert card["title"] == "Turn running (from fake)"
    assert card["content"][0]["content"]["text"] == "Background job A has completed."
    assert view.texts("user_message_chunk") == []
    assert "all done" in view.texts("agent_message_chunk")


async def test_the_turn_ends_also_when_omp_rewrites_its_transcript_during_it(
    paths: Paths, tmp_path: Path
) -> None:
    """omp 17.4.0 rewrites the file to mark an older read superseded: it can shrink."""
    transcript = tmp_path / "t.jsonl"
    early = {**tool_result("c0"), "id": "m1"}
    early["message"]["content"] = [{"type": "text", "text": "file text " * 200}]
    write(
        transcript,
        {**user("launch"), "id": "m0"},
        early,
        {**assistant("stop", "launched"), "id": "m2"},
    )
    adapter = OwnTurnAdapter(transcript)
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        write(transcript, {**async_result("A"), "id": "m3"})
        await until(lambda: "turn_started" in kinds(d, sid))
        records = [json.loads(line) for line in transcript.read_text().splitlines()]
        records[1]["message"]["content"] = [{"type": "text", "text": "[Superseded]"}]
        temp = tmp_path / "t.tmp"
        write(temp, *records, {**assistant("stop", "done"), "id": "m4"})
        temp.replace(transcript)
        await until(lambda: "turn_ended" in kinds(d, sid))
