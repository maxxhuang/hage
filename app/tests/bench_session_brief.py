"""Time `extension_session_brief`, with and without a cutoff, against `extension_sessions(None)` on the 1,500-row store of
`bench_session_list` (#632).

    uv run --directory app python tests/bench_session_brief.py [--runs N]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics
import time

import bench_session_list as b


def timed(fn, runs: int) -> dict[str, float]:
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1000)
    return {"medianMs": round(statistics.median(times), 3), "maxMs": round(max(times), 3)}


async def main(runs: int) -> None:
    paths = b.Paths.resolve(b.SCRATCH / "hage", ledger=b.SCRATCH / "ledger").ensure()
    store = b.Store.open(paths.db)
    count = b.build(store)
    store._conn.execute(
        "UPDATE session SET last_activity_at = ? WHERE rowid % 70 = 0", (time.time(),)
    )
    adapters = {"claude": b.ClaudeAdapter(), "omp": b.OmpAdapter(), "pi": b.PiAdapter()}
    daemon = b.Daemon(paths, store, adapters, scan=lambda: [])
    daemon.swept_at = time.time()
    print(
        json.dumps(
            {
                "rows": count,
                "briefAll": timed(lambda: daemon.extension_session_brief(None, []), runs),
                "briefRecent": timed(
                    lambda: daemon.extension_session_brief(time.time() - 24 * 3600, []), runs
                ),
                "list": timed(lambda: daemon.extension_sessions(None), runs),
            }
        )
    )
    store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=15)
    try:
        asyncio.run(main(parser.parse_args().runs))
    finally:
        shutil.rmtree(b.SCRATCH, ignore_errors=True)
