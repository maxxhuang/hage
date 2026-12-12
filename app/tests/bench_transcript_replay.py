"""Time a Conversation open (`session.watch` with `fromCompaction`) on a large claude transcript
(#605).

    uv run --directory app python tests/bench_transcript_replay.py [--mb N] [--repeats N]

Everything lives in a scratch HOME: one synthetic claude transcript of about `--mb` MB, with a
compaction at 90% of it, and a hage home whose journal begins at the transcript's end, as a
resumed session's does. The daemon is built in-process from this checkout and never serves; the
timed call is the `session.watch` handler. `firstMs` is the first open; `repeatMs` the median of
the next `--repeats` opens of the same, unchanged transcript. The digest covers the replay, so
two builds can be compared on the same transcript.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import statistics
import tempfile
import time
import uuid
from pathlib import Path

SCRATCH = Path(tempfile.mkdtemp(prefix="hage-bench-", dir="/tmp"))
os.environ["HOME"] = str(SCRATCH / "home")
os.environ["HAGE_HOME"] = str(SCRATCH / "hage")

import hage  # noqa: E402
from hage.daemon import Daemon  # noqa: E402
from hage.extensions.claude.adapter import ClaudeAdapter  # noqa: E402
from hage.paths import Paths  # noqa: E402
from hage.store import Store  # noqa: E402

SESSION = str(uuid.UUID(int=605))
OUTPUT = "test_billing.py::test_total " + "ok " * 300


def turn(n: int) -> list[dict]:
    stamp = f"2026-10-07T10:{n // 600 % 60:02d}:{n // 10 % 60:02d}.000Z"
    tool = f"toolu_{n:08d}"
    return [
        {
            "type": "user",
            "sessionId": SESSION,
            "timestamp": stamp,
            "message": {"role": "user", "content": f"Fix the failing test, step {n}"},
        },
        {
            "type": "assistant",
            "sessionId": SESSION,
            "timestamp": stamp,
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Run the tests first."},
                    {"type": "text", "text": f"I run the tests, step {n}."},
                    {
                        "type": "tool_use",
                        "id": tool,
                        "name": "Bash",
                        "input": {"command": "pytest -q", "description": "Run the tests"},
                    },
                ],
            },
        },
        {
            "type": "user",
            "sessionId": SESSION,
            "timestamp": stamp,
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": tool, "content": OUTPUT}],
            },
        },
    ]


COMPACTION = [
    {
        "type": "system",
        "subtype": "compact_boundary",
        "content": "Conversation compacted",
        "sessionId": SESSION,
        "timestamp": "2026-10-07T11:00:00.000Z",
    },
    {
        "type": "user",
        "isCompactSummary": True,
        "sessionId": SESSION,
        "timestamp": "2026-10-07T11:00:00.100Z",
        "message": {"role": "user", "content": "The user asked to fix the failing test."},
    },
]


def write_transcript(path: Path, mb: int) -> int:
    path.parent.mkdir(parents=True)
    target = mb * 1024 * 1024
    compacted, n = False, 0
    with path.open("w") as fh:
        while fh.tell() < target:
            if not compacted and fh.tell() >= target * 0.9:
                records, compacted = COMPACTION, True
            else:
                records, n = turn(n), n + 1
            for record in records:
                fh.write(json.dumps(record) + "\n")
        return fh.tell()


async def main(mb: int, repeats: int) -> None:
    transcript = SCRATCH / "home" / ".claude" / "projects" / "-work-billing-api" / "t.jsonl"
    size = write_transcript(transcript, mb)
    paths = Paths.resolve(SCRATCH / "hage", ledger=SCRATCH / "ledger").ensure()
    store = Store.open(paths.db)
    row = store.adopt(
        session_id=str(uuid.UUID(int=1)),
        agent_type="claude",
        agent_session_id=SESSION,
        cwd="/work/billing-api",
        transcript_path=str(transcript),
        last_activity_at=1.0,
        discovered_at=1.0,
    )
    daemon = Daemon(paths, store, {"claude": ClaudeAdapter()}, scan=lambda: [])
    daemon.journal.begin(row.session_id, transcript_size=size)

    async def open_once() -> tuple[float, list]:
        got: list = []

        async def send(message: bytes) -> None:
            got.append(message)

        start = time.perf_counter()
        await daemon._rpc_session_watch(
            {"sessionId": row.session_id, "follow": False, "fromCompaction": True}, send
        )
        return (time.perf_counter() - start) * 1000, got

    first, replay = await open_once()
    times = []
    for _ in range(repeats):
        took, again = await open_once()
        assert again == replay, "a repeated open replays the same"
        times.append(took)
    digest = hashlib.sha256(b"".join(replay)).hexdigest()[:16]
    print(
        json.dumps(
            {
                "hage": str(Path(hage.__file__).parent),
                "transcriptMb": round(size / 1024 / 1024, 1),
                "updates": sum(chunk.count(b"\n") for chunk in replay),
                "firstMs": round(first, 1),
                "repeatMs": round(statistics.median(times), 1),
                "repeatMinMs": round(min(times), 1),
                "repeatMaxMs": round(max(times), 1),
                "digest": digest,
            }
        )
    )
    store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mb", type=int, default=48)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    try:
        asyncio.run(main(args.mb, args.repeats))
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
