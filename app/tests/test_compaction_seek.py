"""A replay from the latest compaction finds it from the end of the transcript (#653)."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hage.adapters.base import AgentAdapter
from hage.adapters.files import FileSource
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

Record = dict[str, Any]


def claude_said(text: str) -> Record:
    return {"type": "user", "message": {"role": "user", "content": text}}


def claude_answer(text: str) -> Record:
    return {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def claude_compaction(summary: str) -> list[Record]:
    return [
        {"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted"},
        {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": summary}},
    ]


def claude_decoy() -> Record:
    """A tool result whose structured output holds the marker as JSON, not as a string."""
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "read it"}],
        },
        "toolUseResult": {"type": "system", "subtype": "compact_boundary"},
    }


def pi_family_said(text: str) -> Record:
    return {"type": "message", "message": {"role": "user", "content": text}}


def pi_family_answer(text: str) -> Record:
    return {
        "type": "message",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def pi_family_compaction(summary: str) -> list[Record]:
    return [{"type": "compaction", "summary": summary, "tokensBefore": 9, "tokensAfter": 1}]


def pi_family_decoy() -> Record:
    return {
        "type": "message",
        "message": {
            "role": "toolResult",
            "toolCallId": "t1",
            "toolName": "read",
            "content": [{"type": "text", "text": "read it"}],
            "details": {"type": "compaction"},
        },
    }


def agy_said(text: str) -> Record:
    return {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": text}


def agy_answer(text: str) -> Record:
    return {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": text}


def agy_compaction(summary: str) -> list[Record]:
    return [
        {
            "step_index": 3,
            "source": "SYSTEM",
            "type": "CHECKPOINT",
            "status": "DONE",
            "content": summary,
        }
    ]


def agy_decoy() -> Record:
    return {
        "step_index": 4,
        "type": "GENERIC",
        "content": "read it",
        "meta": {"type": "CHECKPOINT"},
    }


def codex_said(text: str) -> Record:
    return {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        },
    }


def codex_answer(text: str) -> Record:
    return {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text}],
        },
    }


def codex_compaction(summary: str) -> list[Record]:
    return [{"type": "compacted", "payload": {"message": ""}}]


def codex_decoy() -> Record:
    return {
        "type": "response_item",
        "payload": {
            "type": "function_call_output",
            "call_id": "c1",
            "output": "x",
            "meta": {"type": "compacted"},
        },
    }


class Agent:
    def __init__(self, make: Callable[[Path], AgentAdapter], said, answer, compaction, decoy):
        self.make, self.said, self.answer = make, said, answer
        self.compaction, self.decoy = compaction, decoy


AGENTS = {
    "claude": Agent(
        lambda home: ClaudeAdapter(), claude_said, claude_answer, claude_compaction, claude_decoy
    ),
    "omp": Agent(
        lambda home: OmpAdapter(),
        pi_family_said,
        pi_family_answer,
        pi_family_compaction,
        pi_family_decoy,
    ),
    "pi": Agent(
        lambda home: PiAdapter(),
        pi_family_said,
        pi_family_answer,
        pi_family_compaction,
        pi_family_decoy,
    ),
    "agy": Agent(
        lambda home: AgyAdapter(home=str(home)), agy_said, agy_answer, agy_compaction, agy_decoy
    ),
    "codex": Agent(
        lambda home: CodexAdapter(home=str(home)),
        codex_said,
        codex_answer,
        codex_compaction,
        codex_decoy,
    ),
}


def written(path: Path, records: list[Record]) -> list[int]:
    """Writes one record per line; returns where each line starts."""
    starts, at = [], 0
    with path.open("w") as fh:
        for record in records:
            line = json.dumps(record, separators=(",", ":")) + "\n"
            starts.append(at)
            at += len(line.encode())
            fh.write(line)
    return starts


def compacted(agent: Agent, *, decoy: bool = False) -> tuple[list[Record], int]:
    """A transcript with two compactions; the index of the record the latest one starts at."""
    records = [agent.said("first"), agent.answer("one")]
    records += agent.compaction("older summary")
    records += [agent.said("second"), agent.answer("two")]
    latest = len(records)
    records += agent.compaction("latest summary")
    records += [agent.said("third"), agent.answer("three")]
    if decoy:
        records += [agent.decoy(), agent.answer("four")]
    return records, latest


async def replay(daemon, adapter: AgentAdapter, path: Path) -> tuple[list[Record], Any]:
    key = (str(path), path.stat().st_size, True)
    daemon._replay_scans.clear()
    updates = await daemon._replay_scan(adapter, key)
    return updates, daemon._replay_scans[key][0]


async def forward(daemon, adapter: AgentAdapter, path: Path) -> tuple[list[Record], Any]:
    adapter.latest_compaction = None
    try:
        return await replay(daemon, adapter, path)
    finally:
        del adapter.latest_compaction


def found_at(adapter: AgentAdapter, path: Path) -> int | None:
    cursor = adapter.latest_compaction(str(path))
    return None if cursor is None else cursor.offset


def texts(updates: list[Record]) -> list[str | None]:
    return [(u.get("content") or {}).get("text") for u in updates]


@pytest.mark.parametrize("name", AGENTS)
@pytest.mark.parametrize("decoy", [False, True])
async def test_the_replay_from_the_backward_search_is_the_forward_scan(
    daemon, tmp_path: Path, name: str, decoy: bool
) -> None:
    agent = AGENTS[name]
    adapter = agent.make(tmp_path)
    path = tmp_path / "t.jsonl"
    records, latest = compacted(agent, decoy=decoy)
    starts = written(path, records)

    assert found_at(adapter, path) == starts[latest]
    assert await replay(daemon, adapter, path) == await forward(daemon, adapter, path)


@pytest.mark.parametrize("name", AGENTS)
async def test_with_no_compaction_the_replay_is_the_forward_scan(
    daemon, tmp_path: Path, name: str
) -> None:
    agent = AGENTS[name]
    adapter = agent.make(tmp_path)
    path = tmp_path / "t.jsonl"
    written(path, [agent.said("first"), agent.answer("one"), agent.decoy(), agent.answer("two")])

    assert found_at(adapter, path) is None
    assert await replay(daemon, adapter, path) == await forward(daemon, adapter, path)


def stub(summary: str = "Remote compaction preserved provider-native history") -> Record:
    return {"type": "compaction", "summary": summary}


@pytest.mark.parametrize(
    ("records", "latest"),
    [
        # A stub after the summary is no place to start: the summary before it is.
        (
            [
                pi_family_said("a"),
                stub(),
                pi_family_said("b"),
                *pi_family_compaction("s"),
                pi_family_said("c"),
                stub(),
                pi_family_answer("d"),
            ],
            3,
        ),
        # A stub just before the summary starts the replay with it, as a forward read does.
        (
            [
                pi_family_said("a"),
                *pi_family_compaction("s"),
                pi_family_said("b"),
                stub(),
                *pi_family_compaction("t"),
                pi_family_answer("c"),
            ],
            3,
        ),
        # Only stubs: no compaction to start at.
        ([pi_family_said("a"), stub(), pi_family_answer("b")], None),
    ],
)
async def test_an_omp_stub_places_the_replay_as_a_forward_read_does(
    daemon, tmp_path: Path, records: list[Record], latest: int | None
) -> None:
    adapter = OmpAdapter()
    path = tmp_path / "t.jsonl"
    starts = written(path, records)

    assert found_at(adapter, path) == (None if latest is None else starts[latest])
    assert await replay(daemon, adapter, path) == await forward(daemon, adapter, path)


async def test_a_compaction_still_being_written_is_not_found(tmp_path: Path) -> None:
    adapter = ClaudeAdapter()
    path = tmp_path / "t.jsonl"
    records, latest = compacted(AGENTS["claude"])
    starts = written(path, records)
    with path.open("a") as fh:
        fh.write('{"type":"system","subtype":"compact_boundary"')

    assert found_at(adapter, path) == starts[latest]


async def test_a_replay_read_in_small_steps_is_the_forward_scan(
    daemon, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hage.daemon.TRANSCRIPT_REPLAY_BUDGET", 64)
    agent = AGENTS["claude"]
    adapter = agent.make(tmp_path)
    path = tmp_path / "t.jsonl"
    records, _ = compacted(agent, decoy=True)
    written(path, records + [agent.answer(f"more {i}") for i in range(20)])

    updates, cursor = await replay(daemon, adapter, path)

    assert (updates, cursor) == await forward(daemon, adapter, path)
    assert texts(updates)[:2] == [None, "latest summary"]
    assert cursor.offset == path.stat().st_size


class OmpWith(OmpAdapter):
    """omp with another normalizer: one that hooks the search, or one that writes a record omp
    does not write."""

    def __init__(self, normalize: Callable[[Record], list[Record]]) -> None:
        super().__init__()
        self._normalize = normalize

    @property
    def files(self) -> FileSource:
        return replace(super().files, normalize=self._normalize)


omp_updates = OmpAdapter().files.normalize


def mixed_updates(record: Record) -> list[Record]:
    """`mixed` is one line that normalizes to a compaction and other updates."""
    if record.get("type") != "mixed":
        return omp_updates(record)
    compaction = omp_updates(pi_family_compaction(record["summary"])[0])
    said = omp_updates(pi_family_said(record["said"]))
    return compaction + said if record["compaction_first"] else said + compaction


def mixed(compaction_first: bool) -> Record:
    # The marker is in the line, as in every record of a compaction.
    return {
        "type": "mixed",
        "compaction_first": compaction_first,
        "summary": "mixed summary",
        "said": "in the same line",
        "meta": {"type": "compaction"},
    }


@pytest.mark.parametrize(
    "records",
    [
        # The latest compaction is in a mixed line, after the one the search can start at.
        [
            pi_family_said("a"),
            *pi_family_compaction("older"),
            pi_family_said("b"),
            mixed(compaction_first=True),
            pi_family_answer("c"),
        ],
        # A mixed line ends with a compaction, just before the latest summary.
        [
            pi_family_said("a"),
            *pi_family_compaction("older"),
            pi_family_said("b"),
            mixed(compaction_first=False),
            *pi_family_compaction("latest"),
            pi_family_answer("c"),
        ],
    ],
)
async def test_a_mixed_line_makes_the_search_go_further_back(
    daemon, tmp_path: Path, records: list[Record]
) -> None:
    adapter = OmpWith(mixed_updates)
    path = tmp_path / "t.jsonl"
    starts = written(path, records)

    assert found_at(adapter, path) == starts[1]
    assert await replay(daemon, adapter, path) == await forward(daemon, adapter, path)


async def test_a_failing_search_falls_back_to_the_forward_scan(daemon, tmp_path: Path) -> None:
    agent = AGENTS["claude"]
    adapter = agent.make(tmp_path)
    path = tmp_path / "t.jsonl"
    written(path, compacted(agent)[0])

    def broken(path: str) -> None:
        raise KeyError("a record the normalizer did not expect")

    adapter.latest_compaction = broken
    from_search = await replay(daemon, adapter, path)
    del adapter.latest_compaction

    assert from_search == await forward(daemon, adapter, path)


def on_first_call(act: Callable[[], None]) -> Callable[[Record], list[Record]]:
    done = []

    def normalize(record: Record) -> list[Record]:
        if not done:
            done.append(True)
            act()
        return omp_updates(record)

    return normalize


def test_a_transcript_cut_shorter_during_the_search_is_no_place_to_start(
    tmp_path: Path,
) -> None:
    path = tmp_path / "t.jsonl"
    written(path, compacted(AGENTS["omp"])[0])
    adapter = OmpWith(on_first_call(lambda: os.truncate(path, 0)))

    assert adapter.latest_compaction(str(path)) is None


def test_the_cursor_names_the_file_the_search_read(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    records, latest = compacted(AGENTS["omp"])
    starts = written(path, records)
    searched = path.stat().st_ino
    other = tmp_path / "other.jsonl"
    written(other, [pi_family_said("x" * 10_000), *records])
    adapter = OmpWith(on_first_call(lambda: os.replace(other, path)))

    cursor = adapter.latest_compaction(str(path))

    assert cursor is not None and cursor.offset == starts[latest]
    assert cursor.inode == searched
    assert adapter.read_session(str(path), cursor).reset
