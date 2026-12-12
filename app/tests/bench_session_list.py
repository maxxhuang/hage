"""Time `session.list` over a store at the scale of a long-used machine (#543).

    uv run --directory app python tests/bench_session_list.py [--runs N] [--poll N]
        [--rows N] [--recent-every K] [--tabs T] [--window W]

Everything lives in a scratch HOME: fake claude, omp, pi and codex record trees, and a hage
home. The daemon is built in-process from this checkout and never serves; the timed call is
the `session.list` handler, which runs on the event loop. The digest covers each row's
`resumable` and `notResumableReason`, so two builds can be compared on the same rows.

`--poll N` stands for the fleet page instead (#681): every row gets a transcript, then N calls
with the page's parameters, 2 s apart, while a ticker wakes every 10 ms. How late it wakes is
how long a `daemon.ping` waits behind the loop. It reports each call's time and JSON bytes
and the lag's p50, p90, p99 and max. `--tabs T` runs T open pages at once; `--window W` adds
the page's `window` parameter. `--rows N` pads the store to N rows; `--recent-every K` gives
every K-th row a recent activity time, so the rest sit outside a 7 d window.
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

from hage.daemon import Daemon  # noqa: E402
from hage.extensions.claude.adapter import ClaudeAdapter  # noqa: E402
from hage.extensions.codex.adapter import CodexAdapter  # noqa: E402
from hage.extensions.omp.adapter import OmpAdapter  # noqa: E402
from hage.extensions.pi.adapter import PiAdapter  # noqa: E402
from hage.paths import Paths  # noqa: E402
from hage.store import Store  # noqa: E402

HOME = Path(os.environ["HOME"])


def _id(n: int) -> str:
    return str(uuid.UUID(int=n))


def _touch(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    return str(path)


def build(store: Store, target: int = 0, recent_every: int = 0) -> int:
    """Rows of four agents: bound transcripts, rows whose file is gone, and rows found only
    by their id. The mix is the measured one of #543: about 550 claude rows and 10-20 omp rows
    with no bound file. Then claude rows with transcripts until `target`. Returns the row count."""
    rows = 0

    def adopt(agent: str, sid: str, path: str | None) -> None:
        nonlocal rows
        rows += 1
        recent = recent_every and rows % recent_every == 0
        store.adopt(
            session_id=_id(10**9 + rows),
            agent_type=agent,
            agent_session_id=sid,
            cwd=f"/srv/billing-api-{rows % 150}/src",
            transcript_path=path,
            last_activity_at=time.time() - 600 if recent else 1.0,
            discovered_at=1.0,
        )

    claude = HOME / ".claude" / "projects"
    folders = [claude / f"-work-project-{i}" for i in range(900)]
    for folder in folders:
        folder.mkdir(parents=True)
    for i in range(600):
        path = _touch(folders[i % 900] / f"{_id(i)}.jsonl")
        if i < 450:
            adopt("claude", _id(i), path)
        elif i < 500:
            adopt("claude", _id(i), None)
    for i in range(1000, 1450):
        adopt("claude", _id(i), None)
    for i in range(1500, 1550):
        adopt("claude", _id(i), str(folders[0] / f"{_id(i)}.jsonl"))

    omp = HOME / ".omp" / "agent" / "sessions"
    omp_folders = [omp / f"--work--project-{i}--" for i in range(500)]
    for folder in omp_folders:
        folder.mkdir(parents=True)
    for i in range(2000, 2250):
        path = _touch(omp_folders[i % 500] / f"2026-10-31T10-00-00-000Z_{_id(i)}.jsonl")
        adopt("omp", _id(i), path if i < 2240 else None)
    for i in range(2250, 2260):
        adopt("omp", _id(i), None)

    pi = HOME / ".pi" / "agent" / "sessions"
    for i in range(3000, 3050):
        path = _touch(pi / f"--work--p{i % 20}--" / f"2026-10-31T10-00-00-000Z_{_id(i)}.jsonl")
        adopt("pi", _id(i), path if i < 3025 else None)
    for i in range(3050, 3075):
        adopt("pi", _id(i), None)

    codex = HOME / ".codex" / "sessions"
    for i in range(4000, 4100):
        day = codex / "2026" / "10" / f"{i % 28 + 1:02d}"
        path = _touch(day / f"rollout-2026-10-31T10-00-00-{_id(i)}.jsonl")
        adopt("codex", _id(i), path if i < 4050 else None)
    for i in range(4100, 4150):
        adopt("codex", _id(i), None)
    filler = 0
    while rows < target:
        filler += 1
        path = _touch(folders[filler % 900] / f"{_id(20000 + filler)}.jsonl")
        adopt("claude", _id(20000 + filler), path)
    _history(store)
    return rows


def _history(store: Store) -> None:
    """Indexed turns with a request, a Session ask and an end line, and answered asks, so the
    per-row asks, trails and standing grants read what a used store holds."""
    for n, row in enumerate(store.list()):
        if n % 3:
            continue
        turns = [
            {
                "start_offset": k * 100,
                "end_offset": k * 100 + 90,
                "started_at": 1.0 + k,
                "ended_at": 1.5 + k,
                "end_reason": "end_turn",
                "source": "agent",
            }
            for k in range(12)
        ]
        store.save_turns(row.session_id, 1, {}, turns, reset=True)
        for t in turns:
            store.put_turn_text(
                row.session_id,
                t["start_offset"],
                t["end_offset"],
                {
                    "request": "fix the billing export",
                    "session_ask": "ship the export fix",
                    "line": "the export writes UTC dates now",
                },
            )
        for k in range(3):
            ask = store.create_ask(
                ask_id=f"a-{row.session_id}-{k}",
                session_id=row.session_id,
                tool_call_id=None,
                tool_call={"title": "Bash"},
                options=[],
                created_at=1.0,
            )
            store.answer_ask(
                ask.ask_id,
                option_id="o",
                kind="allow_always" if k == 2 else "allow_once",
                answered_by="web",
                answered_at=2.0,
            )


def bind_all(store: Store) -> None:
    """A transcript for each row that has none, as in a used store, where few rows lack one;
    the agents' fallback globs for them would swamp the poll."""
    for row in store.list():
        if not (row.transcript_path and os.path.isfile(row.transcript_path)):
            path = _touch(SCRATCH / "bound" / f"{row.session_id}.jsonl")
            store.set_transcript(row.session_id, path)


FLEET_PAGE = {"tempCwd": "hide", "subagents": True, "skills": True, "plan": True}


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 1)


async def poll(daemon: Daemon, polls: int, tabs: int = 1, window: str | None = None) -> dict:
    """`tabs` open pages, each calling `session.list` every 2 s for `polls` times."""
    params = dict(FLEET_PAGE, **({"window": window} if window else {}))
    lags: list[float] = []
    stop = asyncio.Event()

    async def tick() -> None:
        while not stop.is_set():
            start = time.perf_counter()
            await asyncio.sleep(0.01)
            lags.append((time.perf_counter() - start - 0.01) * 1000)

    async def page(times: list[float], sizes: list[int], shown: list[int]) -> None:
        for _ in range(polls):
            start = time.perf_counter()
            listed = await daemon._rpc_session_list(dict(params), None)
            sizes.append(len(json.dumps(listed)))
            shown.append(len(listed["sessions"]))
            times.append((time.perf_counter() - start) * 1000)
            await asyncio.sleep(2)

    ticker = asyncio.create_task(tick())
    times: list[float] = []
    sizes: list[int] = []
    counts: list[int] = []
    cpu0, wall0 = time.process_time(), time.perf_counter()
    await asyncio.gather(*(page(times, sizes, counts) for _ in range(tabs)))
    cpu, wall = time.process_time() - cpu0, time.perf_counter() - wall0
    stop.set()
    await ticker
    return {
        "tabs": tabs,
        "window": window,
        "calls": len(times),
        "rowsReturned": _pct([float(c) for c in counts], 0.5),
        "listMs": {"p50": _pct(times, 0.5), "p90": _pct(times, 0.9), "max": round(max(times))},
        "bytes": {"p50": _pct([float(s) for s in sizes], 0.5), "max": max(sizes)},
        "cpuPct": round(100 * cpu / wall, 1),
        "lagMs": {
            "p50": _pct(lags, 0.5),
            "p90": _pct(lags, 0.9),
            "p99": _pct(lags, 0.99),
            "max": round(max(lags), 1),
        },
    }


SLOW_REFRESH_S = 60.0
DAY = 86400.0


async def hinted(
    daemon: Daemon,
    tabs: int,
    seconds: float,
    change_every: float,
    full_every: float = SLOW_REFRESH_S,
    sweep_every: float = 0,
) -> dict:
    """The page after #728 step 2, for `seconds`: each of `tabs` pages reads its asks every 2 s,
    every row each `full_every` s, and the rows a `sessions.changed` hint names. A changer
    describes one windowed row every `change_every` s (0: the fleet is idle). The hints come
    from the daemon's own hub, through a subscriber, so the coalescing window is the real one.
    `sweep_every` runs the daemon's sweep that often and times each one (#733)."""
    daemon.extensions.start(asyncio.get_running_loop())
    params = dict(FLEET_PAGE, window="7d", keep=[])
    hub = daemon.extensions.subscribe()
    queues = [asyncio.Queue() for _ in range(tabs)]
    lags: list[float] = []
    stop = asyncio.Event()
    cut = time.time() - 7 * DAY
    picked = [r.session_id for r in daemon.store.list() if (r.last_activity_at or 0) > cut]
    out = {kind: {"ms": [], "bytes": [], "rows": []} for kind in ("full", "ids")}
    asks = {"n": 0}
    sweeps: list[float] = []
    # (kind, start, end) of each sweep and read, and (start, end) of each tick, to name what
    # ran during the longest stalls.
    spans: list[tuple[str, float, float]] = []
    ticks: list[tuple[float, float]] = []

    async def sweeper() -> None:
        while sweep_every and not stop.is_set():
            await asyncio.sleep(sweep_every)
            start = time.perf_counter()
            await daemon.sweep()
            spans.append(("sweep", start, time.perf_counter()))
            sweeps.append((time.perf_counter() - start) * 1000)

    async def tick() -> None:
        while not stop.is_set():
            start = time.perf_counter()
            await asyncio.sleep(0.01)
            ticks.append((start, time.perf_counter()))
            lags.append((time.perf_counter() - start - 0.01) * 1000)

    async def changer() -> None:
        n = 0
        while change_every and not stop.is_set():
            await asyncio.sleep(change_every)
            n += 1
            daemon.store.describe_session(picked[n % len(picked)], f"edit {n}")

    async def forward() -> None:
        while True:
            event = await hub.get()
            if event["event"] == "sessions.changed":
                for q in queues:
                    q.put_nowait(event["data"])

    async def timed(kind: str, p: dict) -> None:
        start = time.perf_counter()
        listed = await daemon._rpc_session_list(p, None)
        size = len(json.dumps(listed))
        out[kind]["ms"].append((time.perf_counter() - start) * 1000)
        out[kind]["bytes"].append(size)
        out[kind]["rows"].append(len(listed["sessions"]))
        spans.append((kind, start, time.perf_counter()))

    async def page(q: asyncio.Queue, end: float) -> None:
        clock = time.perf_counter
        next_full = next_asks = clock()
        while clock() < end:
            now = clock()
            if now >= next_full:
                next_full = now + full_every
                await timed("full", params)
                continue
            if now >= next_asks:
                next_asks = now + 2
                asks["n"] += 1
                await daemon._rpc_ask_pending({}, None)
                continue
            try:
                wait = max(0.001, min(next_asks, next_full) - now)
                hint = await asyncio.wait_for(q.get(), timeout=wait)
            except TimeoutError:
                continue
            # As the page: a sweep's `all` reads no row; the named ids are read.
            if hint["ids"]:
                await timed("ids", {**params, "ids": hint["ids"]})

    tasks = [
        asyncio.create_task(tick()),
        asyncio.create_task(changer()),
        asyncio.create_task(forward()),
        asyncio.create_task(sweeper()),
    ]
    cpu0, wall0 = time.process_time(), time.perf_counter()
    end = wall0 + seconds
    await asyncio.gather(*(page(q, end) for q in queues))
    cpu, wall = time.process_time() - cpu0, time.perf_counter() - wall0
    stop.set()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    daemon.extensions.unsubscribe(hub)

    def stats(kind: str) -> dict:
        d = out[kind]
        if not d["ms"]:
            return {"reads": 0}
        return {
            "reads": len(d["ms"]),
            "msP50": _pct(d["ms"], 0.5),
            "msP90": _pct(d["ms"], 0.9),
            "msMax": round(max(d["ms"]), 1),
            "bytesP50": _pct([float(b) for b in d["bytes"]], 0.5),
            "rowsP50": _pct([float(r) for r in d["rows"]], 0.5),
        }

    def at(t: float) -> float:
        return round(t - wall0, 1)

    def stalls(n: int = 5) -> list[dict]:
        longest = sorted(zip(lags, ticks, strict=True), reverse=True)[:n]
        return [
            {
                "lagMs": round(lag, 1),
                "atS": at(t0),
                "during": [
                    {"kind": kind, "startS": at(s), "ms": round((e - s) * 1000)}
                    for kind, s, e in spans
                    if s < t1 and e > t0
                ],
            }
            for lag, (t0, t1) in longest
        ]

    return {
        "tabs": tabs,
        "seconds": round(seconds),
        "changeEvery": change_every,
        "fullReads": stats("full"),
        "fullReadsAt": [
            {"startS": at(s), "ms": round((e - s) * 1000)} for kind, s, e in spans if kind == "full"
        ],
        "hintReads": stats("ids"),
        "askCalls": asks["n"],
        "bytesPerTab": round(sum(out["full"]["bytes"] + out["ids"]["bytes"]) / tabs),
        "sweepMs": {
            "n": len(sweeps),
            "p50": _pct(sweeps, 0.5) if sweeps else None,
            "max": round(max(sweeps), 1) if sweeps else None,
        },
        "cpuPct": round(100 * cpu / wall, 1),
        "lagMs": {
            "p50": _pct(lags, 0.5),
            "p90": _pct(lags, 0.9),
            "p99": _pct(lags, 0.99),
            "max": round(max(lags), 1),
        },
        "stalls": stalls(),
    }


async def world_check(daemon: Daemon, n: int) -> dict:
    """The sweep's added time (#733): `n` sweeps with the world check and `n` without it,
    alternated, and the check alone, which runs in a thread while a ticker measures the lag."""
    check = daemon._hint_world_changes

    async def skip(now: float) -> None:
        return None

    alone: list[float] = []
    lags: list[float] = []
    stop = asyncio.Event()

    async def tick() -> None:
        while not stop.is_set():
            start = time.perf_counter()
            await asyncio.sleep(0.01)
            lags.append((time.perf_counter() - start - 0.01) * 1000)

    async def timed_check(now: float) -> None:
        start = time.perf_counter()
        await check(now)
        alone.append((time.perf_counter() - start) * 1000)

    ticker = asyncio.create_task(tick())
    with_check: list[float] = []
    without: list[float] = []
    for _ in range(n):
        for fn, out in ((timed_check, with_check), (skip, without)):
            daemon._hint_world_changes = fn
            start = time.perf_counter()
            await daemon.sweep()
            out.append((time.perf_counter() - start) * 1000)
    stop.set()
    await ticker
    daemon._hint_world_changes = check
    return {
        "sweeps": n,
        "rowsChecked": len(daemon._world_seen),
        "sweepMsWithCheck": {"p50": _pct(with_check, 0.5), "max": round(max(with_check), 1)},
        "sweepMsWithout": {"p50": _pct(without, 0.5), "max": round(max(without), 1)},
        "checkMs": {"p50": _pct(alone, 0.5), "max": round(max(alone), 1)},
        "lagMs": {"p50": _pct(lags, 0.5), "p99": _pct(lags, 0.99), "max": round(max(lags), 1)},
    }


async def main(
    runs: int,
    polls: int,
    rows: int,
    recent_every: int,
    tabs: int,
    window: str | None,
    hint_seconds: float = 0,
    change_every: float = 0,
    full_every: float = SLOW_REFRESH_S,
    sweep_every: float = 0,
    world_checks: int = 0,
) -> None:
    paths = Paths.resolve(SCRATCH / "hage", ledger=SCRATCH / "ledger").ensure()
    store = Store.open(paths.db)
    count = build(store, rows, recent_every)
    adapters = {
        "claude": ClaudeAdapter(),
        "omp": OmpAdapter(),
        "pi": PiAdapter(),
        "codex": CodexAdapter(home=str(HOME / ".codex")),
    }
    daemon = Daemon(paths, store, adapters, scan=lambda: [])
    daemon.swept_at = time.time()
    if world_checks:
        bind_all(store)
        print(json.dumps({"rows": count, **await world_check(daemon, world_checks)}))
        store.close()
        return
    if hint_seconds:
        bind_all(store)
        print(
            json.dumps(
                {
                    "rows": count,
                    **await hinted(
                        daemon, tabs, hint_seconds, change_every, full_every, sweep_every
                    ),
                }
            )
        )
        store.close()
        return
    if polls:
        bind_all(store)
        print(json.dumps({"rows": count, **await poll(daemon, polls, tabs, window)}))
        store.close()
        return
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        listed = await daemon._rpc_session_list({}, None)
        times.append((time.perf_counter() - start) * 1000)
    sessions = listed["sessions"]
    verdicts = sorted(
        (r["agentSessionId"], r["agent"], r["resumable"], r["notResumableReason"]) for r in sessions
    )
    digest = hashlib.sha256(json.dumps(verdicts).encode()).hexdigest()[:16]
    resumable = sum(1 for v in verdicts if v[2])
    print(
        json.dumps(
            {
                "rows": count,
                "listed": len(sessions),
                "resumable": resumable,
                "runs": runs,
                "medianMs": round(statistics.median(times), 1),
                "minMs": round(min(times), 1),
                "maxMs": round(max(times), 1),
                "digest": digest,
            }
        )
    )
    store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=15)
    parser.add_argument("--poll", type=int, default=0)
    parser.add_argument("--rows", type=int, default=0)
    parser.add_argument("--recent-every", type=int, default=0)
    parser.add_argument("--tabs", type=int, default=1)
    parser.add_argument("--window", default=None)
    parser.add_argument("--hinted", type=float, default=0, metavar="SECONDS")
    parser.add_argument("--change-every", type=float, default=0)
    parser.add_argument("--full-every", type=float, default=SLOW_REFRESH_S)
    parser.add_argument("--sweep-every", type=float, default=0)
    parser.add_argument("--world-check", type=int, default=0, metavar="N")
    args = parser.parse_args()
    try:
        asyncio.run(
            main(
                args.runs,
                args.poll,
                args.rows,
                args.recent_every,
                args.tabs,
                args.window,
                args.hinted,
                args.change_every,
                args.full_every,
                args.sweep_every,
                args.world_check,
            )
        )
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
