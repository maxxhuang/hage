"""Does a Toad view open faster when hage acp-proxy sends tool calls without their bodies? (#607)

    uv run --directory app python tests/bench_titles_only.py [--samples N] [--out FILE]
        [--updates UPDATES.json ...] [--claude-transcript FILE.jsonl ...]

Each history goes through the real `Proxy` (its replay seam, `_on_daemon`), so Toad gets what the
proxy writes, `_meta` mark and all. The `titles` twin of each history is the same with every tool
call and update cut to its id, title, kind and status, and one empty text item where the original
carried details, so a closed card keeps its expand mark (`_has_details` in hage's Toad patch).

Histories: the synthetic ones are built here from no live data. `--updates` takes a JSON list of
daemon `session.update` bodies; `--claude-transcript` reads a claude transcript as the daemon's
replay does (from the latest compaction, the last ~250 updates). Neither is written to the report.

Per history it reports the bytes and the time the proxy takes to convert and write the replay,
the daemon's JSON encode of what it sends, and Toad's time until the last line shows, interleaved
full/titles, with the batch build. Both variants must show the same closed cards and text.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from bench_toad_replay import merged, mismatches, run, with_end  # noqa: E402
from test_conversation import toads_python  # noqa: E402

from hage import daemon  # noqa: E402
from hage.acp_proxy import REPLAY_LIMIT, Proxy  # noqa: E402

TOOL = ("tool_call", "tool_call_update")
KEEP = ("sessionUpdate", "toolCallId", "title", "kind", "status")
PLACEHOLDER = [{"type": "content", "content": {"type": "text", "text": ""}}]
CLAUDE_INFO = {"agent": "claude", "commandKeys": ["command"]}


def has_details(content: Any) -> bool:
    """As `_has_details` in hage's Toad patch: what gives a card its expand mark."""
    return isinstance(content, list) and any(
        isinstance(i, dict)
        and (
            (i.get("type") == "content" and "content" in i)
            or (i.get("type") == "diff" and {"path", "oldText", "newText"} <= i.keys())
        )
        for i in content
    )


def titles_only(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("sessionUpdate") not in TOOL:
        return body
    slim = {k: body[k] for k in KEEP if k in body}
    if "content" in body:
        slim["content"] = PLACEHOLDER if has_details(body["content"]) else body["content"]
    return slim


# -- histories, as the daemon sends them ------------------------------------------------------


def synthetic(turns: int, calls_per_turn: int, sizes: tuple[int, ...]) -> list[dict[str, Any]]:
    """claude-shaped: each output is in `content`, `rawOutput` and `_meta.claudeCode`, as the
    claude adapter forwards claude-agent-acp's updates."""
    notes: list[dict[str, Any]] = []
    n = 0

    def add(update: dict[str, Any]) -> None:
        notes.append({"sessionId": "agent-s", "update": update, "replay": True})

    for turn in range(turns):
        add(
            {
                "sessionUpdate": "user_message_chunk",
                "content": {"type": "text", "text": f"Turn {turn}: run the invoice checks."},
            }
        )
        add(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"Checking turn {turn}.\n"},
            }
        )
        for _ in range(calls_per_turn):
            call, size = f"toolu_{n:04d}", sizes[n % len(sizes)]
            n += 1
            command = f"pytest tests/test_invoices.py -k case_{n}"
            meta = {"claudeCode": {"toolName": "Bash"}}
            if n % 9 == 0:
                old = "".join(f"TAX_{i} = {n}\n" for i in range(size // 24))
                new = old.replace(f"= {n}\n", f"= {n + 1}\n")
                add(
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": call,
                        "title": f"Edit billing_{n}.py",
                        "kind": "edit",
                        "status": "pending",
                        "name": "Edit",
                        "rawInput": {"file_path": f"billing_{n}.py", "old": old, "new": new},
                        "content": [
                            {
                                "type": "diff",
                                "path": f"billing_{n}.py",
                                "oldText": old,
                                "newText": new,
                            }
                        ],
                        "locations": [{"path": f"billing_{n}.py"}],
                        "_meta": {"claudeCode": {"toolName": "Edit"}},
                    }
                )
                add(
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call,
                        "status": "completed",
                        "rawOutput": "ok",
                        "_meta": {"claudeCode": {"toolName": "Edit", "toolResponse": {"ok": 1}}},
                    }
                )
                continue
            add(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": call,
                    "title": command,
                    "kind": "execute",
                    "status": "pending",
                    "name": "Bash",
                    "rawInput": {"command": command, "description": "Run the invoice checks"},
                    "content": [{"type": "content", "content": {"type": "text", "text": command}}],
                    "_meta": meta,
                }
            )
            row = f"invoice {n} row accepted\n"
            output = row * (size // len(row)) + f"END_{n}"
            add(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call,
                    "status": "completed",
                    "rawOutput": output,
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": f"```console\n{output}\n```"},
                        }
                    ],
                    "_meta": {
                        "claudeCode": {"toolName": "Bash", "toolResponse": {"stdout": output}}
                    },
                }
            )
        add(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"Turn {turn} is done.\n"},
            }
        )
    return notes


# Sizes per call output, in bytes: most small, a few large, as on a real heavy session.
SYNTHETIC = {
    "synthetic-heavy": (10, 12, (400, 1500, 2500, 6000, 40000)),
    "synthetic-light": (10, 12, (200, 400, 800)),
}


def from_updates(path: Path) -> list[dict[str, Any]]:
    return [
        {"sessionId": "agent-s", "update": u, "replay": True} for u in json.loads(path.read_text())
    ]


def from_claude_transcript(path: Path) -> list[dict[str, Any]]:
    """As `session.watch` with `fromCompaction`, `fold` and the proxy's limit, for a session
    with no journal: the transcript tail from its latest compaction, then the last updates."""
    from hage.extensions.claude.adapter import ClaudeAdapter

    adapter, cursor, updates = ClaudeAdapter(), None, []
    while True:
        read = adapter.read_session(str(path), cursor, daemon.TRANSCRIPT_REPLAY_BUDGET)
        updates = read.updates if read.reset else updates + read.updates
        cursor = read.cursor
        if not read.truncated:
            break
    tail = daemon._replay_tail(updates, path.stat().st_size, True)
    cut = daemon._latest_compaction(tail)
    tail = tail[cut or 0 :]
    notes = [{"sessionId": "agent-s", "update": u, "replay": True} for u in tail]
    return daemon._latest_updates(notes, REPLAY_LIMIT)


# -- the proxy ----------------------------------------------------------------------------------


class _Errors(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1


def proxied(notes: list[dict[str, Any]], *, titles: bool, sink: Any) -> tuple[int, float, int]:
    """Through the proxy's replay seam into `sink`: (bytes written, seconds, proxy errors)."""
    errors = _Errors()
    logging.getLogger("hage.acp_proxy").addHandler(errors)
    written = 0

    def write(message: dict[str, Any]) -> None:
        nonlocal written
        data = (json.dumps(message) + "\n").encode()
        written += len(data)
        sink(message, data)

    class Slim(Proxy):
        def _send_update(self, body: dict[str, Any], meta: dict[str, Any] | None) -> None:
            super()._send_update(titles_only(body), meta)

    async def go() -> float:
        proxy = (Slim if titles else Proxy)(None, "s", view="bench", write=write)  # type: ignore[arg-type]
        proxy.client_id, proxy.info, proxy._replaying = "s", dict(CLAUDE_INFO), True
        started = time.perf_counter()
        for note in notes:
            proxy._on_daemon("session.update", note)
        proxy._show_turns()
        spent = time.perf_counter() - started
        for task in list(proxy._tasks):
            task.cancel()
        return spent

    try:
        spent = asyncio.run(go())
    finally:
        logging.getLogger("hage.acp_proxy").removeHandler(errors)
    return written, spent, errors.count


def acp_bodies(notes: list[dict[str, Any]], *, titles: bool) -> list[dict[str, Any]]:
    bodies: list[dict[str, Any]] = []

    def keep(message: dict[str, Any], _data: bytes) -> None:
        if message.get("method") == "session/update":
            bodies.append(message["params"]["update"])

    *_, errors = proxied(notes, titles=titles, sink=keep)
    if errors:
        raise SystemExit(f"the proxy logged {errors} errors on this history")
    return bodies


def proxy_cost(notes: list[dict[str, Any]], *, titles: bool, rounds: int) -> dict[str, Any]:
    """Convert and write to /dev/null, flushed per message, as `serve` writes to Toad's stdin."""
    times = []
    with open(os.devnull, "wb") as out:

        def sink(_message: dict[str, Any], data: bytes) -> None:
            out.write(data)
            out.flush()

        for _ in range(rounds):
            written, spent, _ = proxied(notes, titles=titles, sink=sink)
            times.append(spent * 1000)
    return {"bytes": written, "ms": summary(times)}


def daemon_encode(notes: list[dict[str, Any]], *, titles: bool, rounds: int) -> dict[str, Any]:
    """The daemon's JSON encode of the replay it sends, if it cut the bodies itself."""
    sent = [
        {
            "jsonrpc": "2.0",
            "method": "session.update",
            "params": {**n, "update": titles_only(n["update"])} if titles else n,
        }
        for n in notes
    ]
    times, size = [], 0
    for _ in range(rounds):
        started = time.perf_counter()
        size = sum(len(json.dumps(m).encode()) + 1 for m in sent)
        times.append((time.perf_counter() - started) * 1000)
    return {"bytes": size, "ms": summary(times)}


# -- Toad -----------------------------------------------------------------------------------------


def summary(values: list[float]) -> dict[str, Any]:
    return {
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "all": values,
    }


def same_view(full: dict[str, Any], titles: dict[str, Any]) -> list[str]:
    wrong = []
    for key in ("cards", "closedCards", "textDigest"):
        if full[key] != titles[key]:
            wrong.append(key)
    fields = ("title", "kind", "status")
    kept_full, kept_titles = full["toolCalls"], titles["toolCalls"]
    if kept_full.keys() != kept_titles.keys() or any(
        kept_full[i].get(f) != kept_titles[i].get(f) for i in kept_full for f in fields
    ):
        wrong.append("toolCalls title/kind/status")
    return wrong


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=20, help="proxy and encode timings")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--fixtures", type=Path, help="keep each history's Toad fixtures here")
    parser.add_argument("--synthetic", default=",".join(SYNTHETIC))
    parser.add_argument("--updates", type=Path, action="append", default=[])
    parser.add_argument("--claude-transcript", type=Path, action="append", default=[])
    args = parser.parse_args()
    if toads_python() is None:
        raise SystemExit("needs an installed toad")

    histories: dict[str, list[dict[str, Any]]] = {
        name: synthetic(*SYNTHETIC[name]) for name in args.synthetic.split(",") if name
    }
    for i, path in enumerate(args.updates):
        histories[f"updates-{i + 1}"] = from_updates(path)
    for i, path in enumerate(args.claude_transcript):
        histories[f"claude-{i + 1}"] = from_claude_transcript(path)

    root = Path(tempfile.mkdtemp(prefix="hage-titles-bench-", dir="/tmp"))
    kept = args.fixtures
    if kept:
        kept.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    try:
        for name, notes in histories.items():
            entry: dict[str, Any] = {"daemonUpdates": len(notes)}
            fixtures, expected, sent = {}, {}, {}
            for variant in ("full", "titles"):
                bodies = sent[variant] = acp_bodies(notes, titles=variant == "titles")
                replay = with_end(bodies)
                fixtures[variant] = root / f"{name}-{variant}.json"
                fixtures[variant].write_text(json.dumps({"replay": replay, "marked": True}))
                expected[variant] = merged(replay)
                entry[variant] = {
                    "acpUpdates": len(bodies),
                    "toolCalls": sum(1 for b in bodies if b.get("sessionUpdate") == "tool_call"),
                    "proxy": proxy_cost(notes, titles=variant == "titles", rounds=args.rounds),
                    "daemonEncode": daemon_encode(
                        notes, titles=variant == "titles", rounds=args.rounds
                    ),
                    "toad": [],
                }
            entry["nonToolUpdatesEqual"] = [
                b for b in sent["full"] if b.get("sessionUpdate") not in TOOL
            ] == [b for b in sent["titles"] if b.get("sessionUpdate") not in TOOL]
            print(name, {k: v for k, v in entry.items() if k not in ("full", "titles")}, flush=True)
            for variant in ("full", "titles"):
                p = entry[variant]["proxy"]
                print(
                    f"  {variant}: {p['bytes']} bytes, proxy {p['ms']['median']:.1f} ms", flush=True
                )

            views: dict[str, dict[str, Any]] = {}
            for sample in range(args.samples):
                order = ("full", "titles") if sample % 2 == 0 else ("titles", "full")
                for variant in order:
                    got = run(fixtures[variant], lazy=True, root=root)
                    if "error" in got:
                        entry[variant]["toad"].append({"error": got["error"]})
                        print(name, variant, sample, "error", got["error"][-300:], flush=True)
                        continue
                    views.setdefault(variant, got)
                    row = {
                        "shownSeconds": got["shownSeconds"],
                        "cpuSeconds": got["cpuSeconds"],
                        "maxRssMiB": got["maxRssBytes"] / 2**20,
                        "cards": got["cards"],
                        "widgets": got["widgets"],
                        "mismatched": mismatches(got["toolCalls"], expected[variant]),
                    }
                    entry[variant]["toad"].append(row)
                    print(name, variant, sample, row, flush=True)
            if len(views) == 2:
                entry["viewDifferences"] = same_view(views["full"], views["titles"])
            for variant in ("full", "titles"):
                rows = [r for r in entry[variant]["toad"] if "error" not in r]
                entry[variant]["toadSummary"] = {
                    "errors": len(entry[variant]["toad"]) - len(rows),
                    "mismatchedSamples": sum(1 for r in rows if r["mismatched"]),
                    "shownSeconds": summary([r["shownSeconds"] for r in rows]) if rows else None,
                    "cpuSeconds": summary([r["cpuSeconds"] for r in rows]) if rows else None,
                    "maxRssMiB": summary([r["maxRssMiB"] for r in rows]) if rows else None,
                    "cards": sorted({r["cards"] for r in rows}),
                    "widgets": sorted({r["widgets"] for r in rows}),
                }
            report[name] = entry
            if args.out:
                args.out.write_text(json.dumps(report, indent=1))
    finally:
        if kept:
            for fixture in root.glob("*-*.json"):
                shutil.copy(fixture, kept)
        shutil.rmtree(root)
    for name, entry in report.items():
        print(name, "viewDifferences", entry.get("viewDifferences"))
        for variant in ("full", "titles"):
            s = entry[variant]["toadSummary"]
            print(
                f"  {variant}: {entry[variant]['proxy']['bytes']} B,"
                f" shown {s['shownSeconds'] and round(s['shownSeconds']['median'], 3)} s"
                f" [{s['shownSeconds'] and round(s['shownSeconds']['min'], 3)}"
                f"-{s['shownSeconds'] and round(s['shownSeconds']['max'], 3)}],"
                f" cpu {s['cpuSeconds'] and round(s['cpuSeconds']['median'], 3)} s"
                f" [{s['cpuSeconds'] and round(s['cpuSeconds']['min'], 3)}"
                f"-{s['cpuSeconds'] and round(s['cpuSeconds']['max'], 3)}],"
                f" rss {s['maxRssMiB'] and round(s['maxRssMiB']['median'])} MiB,"
                f" cards {s['cards']} widgets {s['widgets']} mismatched {s['mismatchedSamples']}"
                f" errors {s['errors']}"
            )


if __name__ == "__main__":
    main()
