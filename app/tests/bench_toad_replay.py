"""Time a real Toad's replay of a tool-heavy history, with and without hage's patch (#559, #561).

    uv run --directory app python tests/bench_toad_replay.py [--samples N] [--out FILE]
        [--builds eager,lazy,batch] [--slices 0.25,...] [--fixture UPDATES.json]

Needs an installed `toad`. The short and large histories are built here, from no live data, and
their digests are pinned: a changed generator fails before it times anything. `--fixture` adds a
case from a JSON list of ACP updates, such as a local capture; it is never written to the report.
Builds: `eager` is Toad without the patch, `lazy` the patch on an unmarked replay (closed tool
cards build nothing), and `batch` the patch on a replay marked as hage acp-proxy marks it (fewer
repaints too); `--slices` times `batch` once for each slice length. Samples interleave the builds
for each history, in a rotated order. Each sample reports the seconds until the last line shows,
Toad's peak memory, and whether Toad kept every tool call's fields as ACP merges them. A negative
control replays the large history with one tool output removed and must be rejected by that same
check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from test_conversation import toads_python  # noqa: E402

from hage.web.views import TOAD_PATCH  # noqa: E402

DIGESTS = {
    "short": "39e458da6916bc0a9036b1def9d32a69bdb82c3e8037a3780376f04ec9de07ca",
    "large": "9a55ec5b322f1d6210e4eadeef31008da44300b50f1de6587a274fb94ff3f29c",
}


def history(turns: int, lines: int) -> list[dict]:
    updates = []
    for turn in range(turns):
        updates.append(
            {
                "sessionUpdate": "user_message_chunk",
                "content": {"type": "text", "text": f"Turn {turn}: check the billing-api result."},
            }
        )
        updates.append(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"Reading invoices for turn {turn}.\n"},
            }
        )
        call = f"call-{turn}"
        updates.append(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call,
                "title": "pytest tests/test_invoices.py",
                "kind": "execute",
                "status": "in_progress",
                "content": [],
            }
        )
        output = "```text\n" + f"invoice {turn} row accepted\n" * lines + f"END_{turn}\n```"
        updates.append(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call,
                "status": "completed",
                "content": [{"type": "content", "content": {"type": "text", "text": output}}],
            }
        )
        updates.append(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": f"edit-{turn}",
                "title": "Edit billing.py",
                "kind": "edit",
                "status": "completed",
                "content": [
                    {
                        "type": "diff",
                        "path": "billing.py",
                        "oldText": f"TAX = {turn}\n" * 20,
                        "newText": f"TAX = {turn + 1}\n" * 20,
                    }
                ],
            }
        )
        updates.append(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"Turn {turn} is done.\n"},
            }
        )
    updates.append(
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "REPLAY_DONE"}}
    )
    return updates


CASES = {"short": (5, 15), "large": (50, 1500)}


def merged(updates: list[dict]) -> dict:
    """What an ACP client keeps per call: each update's non-null fields over the call's."""
    calls: dict[str, dict] = {}
    for update in updates:
        if update["sessionUpdate"] == "tool_call":
            calls[update["toolCallId"]] = dict(update)
        elif update["sessionUpdate"] == "tool_call_update":
            calls[update["toolCallId"]].update({k: v for k, v in update.items() if v is not None})
    return calls


def mismatches(kept: dict, expected: dict) -> list[str]:
    fields = ("title", "kind", "status", "content")
    wrong = [i for i in expected if i not in kept]
    wrong += [
        i
        for i in expected
        if i in kept and any(kept[i].get(f) != expected[i].get(f) for f in fields)
    ]
    return sorted(set(wrong) | (set(kept) - set(expected)))


def run(fixture: Path, *, lazy: bool, root: Path, slice_seconds: str = "") -> dict:
    work = Path(tempfile.mkdtemp(dir=root))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(work),
        "PYTHONPATH": str(TOAD_PATCH) if lazy else "",
        "HAGE_REPLAY_SLICE": slice_seconds,
        **{k: str(work / k) for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")},
    }
    config = work / "XDG_CONFIG_HOME/toad"
    config.mkdir(parents=True)
    # hage's own Toad setting (`hage.toad.CONFIG`), for both builds.
    (config / "toad.json").write_text(json.dumps({"tools": {"expand": "never"}}))
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), "bench", str(fixture), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if out.returncode != 0:
        return {"error": out.stderr[-1500:]}
    return json.loads(out.stdout)


def summary(values: list[float]) -> dict:
    return {
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "all": values,
    }


def with_end(updates: list[dict]) -> list[dict]:
    """A message of its own after a call, as hage acp-proxy starts one: the last update of a
    capture can be inside a message, where REPLAY_DONE need not show as a line."""
    end = {"type": "content", "content": {"type": "text", "text": "END"}}
    return updates + [
        {
            "sessionUpdate": "tool_call",
            "toolCallId": "bench-end",
            "title": "end",
            "kind": "execute",
            "status": "completed",
            "content": [end],
        },
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""}},
        {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "REPLAY_DONE"},
        },
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--builds", default="eager,lazy,batch")
    parser.add_argument("--slices", default="")
    parser.add_argument("--cases", default="short,large")
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    if toads_python() is None:
        raise SystemExit("needs an installed toad")
    builds = []
    for build in args.builds.split(","):
        if build == "batch" and args.slices:
            builds += [f"batch@{s}" for s in args.slices.split(",")]
        else:
            builds.append(build)
    root = Path(tempfile.mkdtemp(prefix="hage-toad-bench-", dir="/tmp"))
    histories = {case: history(*CASES[case]) for case in args.cases.split(",") if case}
    if args.fixture:
        histories["fixture"] = with_end(json.loads(args.fixture.read_text()))
    fixtures, expected = {}, {}
    for case, updates in histories.items():
        data = json.dumps({"replay": updates}, sort_keys=True).encode()
        digest = hashlib.sha256(data).hexdigest()
        if case in DIGESTS and digest != DIGESTS[case]:
            raise SystemExit(f"the {case} history changed: {digest}")
        fixtures[case] = root / f"{case}.json"
        fixtures[case].write_bytes(data)
        (root / f"{case}-marked.json").write_text(json.dumps({"replay": updates, "marked": True}))
        expected[case] = merged(updates)
        print(f"{case}: {len(updates)} updates, {len(data)} bytes, sha256 {digest}", flush=True)

    results: dict = {}
    for case in fixtures:
        for sample in range(args.samples):
            shift = sample % len(builds)
            for build in builds[shift:] + builds[:shift]:
                batch = build.startswith("batch")
                got = run(
                    root / f"{case}-marked.json" if batch else fixtures[case],
                    lazy=build != "eager",
                    root=root,
                    slice_seconds=build.partition("@")[2],
                )
                row = results.setdefault(case, {}).setdefault(build, [])
                if "error" in got:
                    row.append({"error": got["error"]})
                else:
                    wrong = mismatches(got.pop("toolCalls"), expected[case])
                    got.pop("closedCards"), got.pop("textDigest")
                    row.append({**got, "mismatched": wrong})
                print(
                    case,
                    build,
                    sample,
                    {k: v for k, v in row[-1].items() if k != "error"} or row[-1],
                    flush=True,
                )

    if "large" not in fixtures:
        report = {"cases": {}}
        return finish(results, report, args, root)
    control = merged(json.loads(fixtures["large"].read_text())["replay"])
    broken = json.loads(fixtures["large"].read_text())
    for update in broken["replay"]:
        if update.get("toolCallId") == "call-7" and update["sessionUpdate"] == "tool_call_update":
            update["content"] = []
    removed = root / "large-without-call-7.json"
    removed.write_text(json.dumps(broken))
    got = run(removed, lazy=True, root=root)
    negative = {
        "mismatched": mismatches(got.get("toolCalls", {}), control),
        "error": got.get("error"),
    }
    print("negative control", negative, flush=True)

    finish(results, {"negativeControl": negative, "cases": {}}, args, root)


def finish(results: dict, report: dict, args: argparse.Namespace, root: Path) -> None:
    for case, builds in results.items():
        report["cases"][case] = {}
        for build, rows in builds.items():
            good = [r for r in rows if "error" not in r]
            report["cases"][case][build] = {
                "errors": len(rows) - len(good),
                "mismatchedSamples": sum(1 for r in good if r["mismatched"]),
                "shownSeconds": summary([r["shownSeconds"] for r in good]) if good else None,
                "maxRssMiB": summary([r["maxRssBytes"] / 2**20 for r in good]) if good else None,
                "cards": sorted({r["cards"] for r in good}),
                "widgets": sorted({r["widgets"] for r in good}),
            }
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text)
    shutil.rmtree(root)


if __name__ == "__main__":
    main()
