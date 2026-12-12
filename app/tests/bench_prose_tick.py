"""Measure the `prose` extension's 2 s tick and its `sweep.done` handler in a real daemon (#614).

    uv run --directory app python tests/bench_prose_tick.py [--rows 1500] [--no-path 100]
        [--writers 10] [--seconds 150] [--sweep 60] [--busy 0.3] [--out FILE]

Everything lives in a scratch HOME and HAGE_HOME under /tmp: claude transcripts, a store of
`--rows` adopted sessions (`--no-path` of them with no transcript path), and a daemon started
from this checkout in a child process. The child wraps each extension handler and timer, and
each `hage.*` call they make, and writes one JSON line per run of a prose handler. The parent
appends a turn to `--writers` transcripts every second, as live agents do, and sends
`daemon.ping` every 0.1 s: its reply time is the event loop's lag.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path


def _id(n: int) -> str:
    return str(uuid.UUID(int=n))


def _records(n: int, turns: int) -> str:
    lines = [{"type": "user", "message": {"role": "user", "content": f"Fix billing bug {n}"}}]
    for t in range(turns):
        lines.append(
            {
                "type": "assistant",
                "timestamp": "2026-11-20T10:00:00Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": f"Step {t}: " + "checked the ledger " * 40}
                    ],
                },
            }
        )
    return "".join(json.dumps(r) + "\n" for r in lines)


def seed(scratch: Path, rows: int, no_path: int) -> list[Path]:
    os.environ["HOME"] = str(scratch / "home")
    from hage.paths import Paths
    from hage.store import Store

    paths = Paths.resolve(scratch / "hage").ensure()
    store = Store.open(paths.db)
    projects = scratch / "home" / ".claude" / "projects"
    transcripts = []
    for i in range(rows):
        path = None
        if i >= no_path:
            folder = projects / f"-work-project-{i % 300}"
            folder.mkdir(parents=True, exist_ok=True)
            file = folder / f"{_id(i)}.jsonl"
            # Most transcripts are small; one in ten is past the 256 KB tail budget.
            file.write_text(_records(i, 400 if i % 10 == 0 else 20))
            transcripts.append(file)
            path = str(file)
        store.adopt(
            session_id=_id(10**9 + i),
            agent_type="claude",
            agent_session_id=_id(i),
            cwd=f"/work/project-{i % 300}",
            transcript_path=path,
            last_activity_at=1.0,
            discovered_at=1.0,
        )
    store.close()
    return transcripts


def _spin(busy: float, after: float) -> None:
    """Holds the GIL for `busy` of each 100 ms, as other daemon work on the loop or a thread does."""
    time.sleep(after)
    while True:
        end = time.perf_counter() + busy * 0.1
        while time.perf_counter() < end:
            pass
        time.sleep((1 - busy) * 0.1)


def serve(scratch: Path, sweep: float, busy: float, after: float, out: Path) -> None:
    """The child: a real daemon with every prose handler and `hage.*` call it makes timed."""
    os.environ["HOME"] = str(scratch / "home")
    os.environ["HAGE_HOME"] = str(scratch / "hage")
    os.environ["HAGE_INFERENCE"] = "off"
    from hage import daemon as daemon_module
    from hage import extension_api as api
    from hage.extension_host import ExtensionHost
    from hage.paths import Paths

    daemon_module.SWEEP_INTERVAL = sweep
    local = threading.local()
    sink = out.open("a", buffering=1)
    sink_lock = threading.Lock()

    def timed_call(label, fn):
        def wrapper(*args, **kw):
            run = getattr(local, "run", None)
            start = time.perf_counter()
            try:
                return fn(*args, **kw)
            finally:
                if run is not None:
                    run["calls"][label] += 1
                    run["ms"][label] += (time.perf_counter() - start) * 1000

        return wrapper

    for cls, name, label in (
        (api._Sessions, "list", "sessions.list"),
        (api._Sessions, "get", "sessions.get"),
        (api._Transcripts, "read", "transcripts.read"),
        (api._Transcripts, "tail", "transcripts.tail"),
        (api._Session, "set", "session.set"),
        (api._State, "put", "state.put"),
    ):
        setattr(cls, name, timed_call(label, getattr(cls, name)))

    on_loop = ExtensionHost.on_loop

    def timed_on_loop(self, fn):
        run = getattr(local, "run", None)
        if run is None or self.in_loop_thread():
            return on_loop(self, fn)
        ran = [0.0]

        def inner(core):
            start = time.perf_counter()
            try:
                return fn(core)
            finally:
                ran[0] = (time.perf_counter() - start) * 1000

        start = time.perf_counter()
        try:
            return on_loop(self, inner)
        finally:
            total = (time.perf_counter() - start) * 1000
            run["calls"]["on_loop"] += 1
            run["ms"]["on_loop.onLoop"] += ran[0]
            run["ms"]["on_loop.wait"] += total - ran[0]

    ExtensionHost.on_loop = timed_on_loop

    def traced(fn):
        name = getattr(fn, "__qualname__", "")
        if not name.startswith("Prose.") or asyncio.iscoroutinefunction(fn):
            return fn

        def wrapper(*args):
            local.run = {"calls": Counter(), "ms": Counter()}
            start, cpu = time.perf_counter(), time.thread_time()
            try:
                return fn(*args)
            finally:
                run, local.run = local.run, None
                line = {
                    "handler": name,
                    "at": time.time(),
                    "ms": round((time.perf_counter() - start) * 1000, 2),
                    "threadCpuMs": round((time.thread_time() - cpu) * 1000, 2),
                    "poolQueueMs": round(getattr(local, "queued_ms", 0.0), 2),
                    "calls": dict(run["calls"]),
                    "callMs": {k: round(v, 2) for k, v in run["ms"].items()},
                }
                with sink_lock:
                    sink.write(json.dumps(line) + "\n")

        return wrapper

    hage_on, hage_every = api.Hage.on, api.Hage.every
    api.Hage.on = lambda self, event, fn, **kw: hage_on(self, event, traced(fn), **kw)
    api.Hage.every = lambda self, seconds, fn: hage_every(self, seconds, traced(fn))
    in_pool = ExtensionHost._in_pool

    def queued_in_pool(self, fn):
        submitted = time.perf_counter()

        def started():
            local.queued_ms = (time.perf_counter() - submitted) * 1000
            return fn()

        return in_pool(self, started)

    ExtensionHost._in_pool = queued_in_pool
    if busy:
        threading.Thread(target=_spin, args=(busy, after), daemon=True).start()
    asyncio.run(daemon_module.run(Paths.resolve(None)))


async def drive(scratch: Path, transcripts: list[Path], writers: int, seconds: float) -> list:
    from hage.client import Client
    from hage.paths import Paths

    paths = Paths.resolve(scratch / "hage")
    for _ in range(300):
        try:
            client = await Client.connect(paths)
            await client.call("daemon.ping")
            break
        except OSError:
            await asyncio.sleep(0.1)
    else:
        raise SystemExit("the daemon did not start")
    lags = []
    live = transcripts[:writers]
    end = time.monotonic() + seconds
    next_write = 0.0
    turn = 0
    while time.monotonic() < end:
        now = time.monotonic()
        if now >= next_write:
            turn += 1
            for file in live:
                with file.open("a") as f:
                    f.write(_records(turn, turn).splitlines()[-1] + "\n")
            next_write = now + 1.0
        start = time.perf_counter()
        await client.call("daemon.ping")
        lags.append((time.time(), (time.perf_counter() - start) * 1000))
        await asyncio.sleep(0.1)
    await client.close()
    return lags


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return round(values[min(len(values) - 1, int(p * len(values)))], 1)


def report(lines: list[dict], lags: list, warm_from: float) -> dict:
    result = {}
    for handler in sorted({line["handler"] for line in lines}):
        runs = [x for x in lines if x["handler"] == handler]
        steady = [x for x in runs if x["at"] >= warm_from] or runs
        ms = [x["ms"] for x in steady]
        calls, call_ms = Counter(), Counter()
        for x in steady:
            calls.update(x["calls"])
            call_ms.update(x["callMs"])
        result[handler] = {
            "runs": len(runs),
            "firstRunMs": runs[0]["ms"],
            "steadyRuns": len(steady),
            "steadyMs": {"p50": _pct(ms, 0.5), "max": round(max(ms), 1)},
            "steadyThreadCpuMsP50": _pct([x["threadCpuMs"] for x in steady], 0.5),
            "steadyPoolQueueMsMax": round(max(x["poolQueueMs"] for x in steady), 1),
            "callsPerRun": {k: round(v / len(steady), 1) for k, v in sorted(calls.items())},
            "callMsPerRun": {k: round(v / len(steady), 1) for k, v in sorted(call_ms.items())},
        }
    steady_lags = [ms for at, ms in lags if at >= warm_from] or [ms for _, ms in lags]
    result["pingLagMs"] = {
        "n": len(steady_lags),
        **{p: _pct(steady_lags, q) for p, q in (("p50", 0.5), ("p90", 0.9), ("p99", 0.99))},
        "max": round(max(steady_lags), 1),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=1500)
    parser.add_argument("--no-path", type=int, default=100)
    parser.add_argument("--writers", type=int, default=10)
    parser.add_argument("--seconds", type=float, default=150)
    parser.add_argument("--sweep", type=float, default=60)
    parser.add_argument("--busy", type=float, default=0.0, help="GIL-holding share, 0 to 1")
    parser.add_argument("--busy-after", type=float, default=0.0)
    parser.add_argument("--warm", type=float, default=30, help="seconds left out of steady state")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--serve", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve:
        serve(args.serve, args.sweep, args.busy, args.busy_after, args.serve / "prose.jsonl")
        return
    scratch = Path(tempfile.mkdtemp(prefix="hage-prose-", dir="/tmp"))
    child = None
    try:
        transcripts = seed(scratch, args.rows, args.no_path)
        env = {**os.environ, "HOME": str(scratch / "home"), "HAGE_HOME": str(scratch / "hage")}
        child = subprocess.Popen(
            [
                sys.executable,
                __file__,
                "--serve",
                str(scratch),
                "--sweep",
                str(args.sweep),
                "--busy",
                str(args.busy),
                "--busy-after",
                str(args.busy_after),
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=(scratch / "daemon.err").open("w"),
        )
        started = time.time()
        lags = asyncio.run(drive(scratch, transcripts, args.writers, args.seconds))
        lines = [json.loads(x) for x in (scratch / "prose.jsonl").read_text().splitlines()]
        result = {
            "rows": args.rows,
            "noPath": args.no_path,
            "writers": args.writers,
            "seconds": args.seconds,
            "sweepEvery": args.sweep,
            "busy": args.busy,
            **report(lines, lags, started + args.warm),
            "lateHandlers": (scratch / "daemon.err").read_text().count("did not end"),
        }
        text = json.dumps(result, indent=2)
        print(text)
        if args.out:
            args.out.write_text(text + "\n")
            (args.out.with_suffix(".runs.jsonl")).write_text((scratch / "prose.jsonl").read_text())
    finally:
        if child is not None:
            child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
