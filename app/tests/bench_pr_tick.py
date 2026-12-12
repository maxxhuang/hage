"""Time one session-node `prs.tick` on the 1,500-row store of `bench_session_list`, reading the
sessions through `extension_sessions(None)` (before #613) and through `extension_session_brief`
(after). git and gh are stubbed out, so it times only the read and the filter.

    uv run --directory app python tests/bench_pr_tick.py [--runs N]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import time
from types import SimpleNamespace

import bench_session_list as b
from bench_session_brief import timed
from conftest import builtin

node = builtin("session-node")


def tick(sessions: SimpleNamespace) -> None:
    hage = SimpleNamespace(settings={"pr": True}, sessions=sessions, session=None)
    node.Prs(hage, run=lambda argv, cwd: None).tick()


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
    full = SimpleNamespace(brief=lambda activeSince=None, ids=(): daemon.extension_sessions(None))
    brief = SimpleNamespace(
        brief=lambda activeSince=None, ids=(): daemon.extension_session_brief(
            activeSince, list(ids)
        )
    )
    print(
        json.dumps(
            {
                "rows": count,
                "shown": len(daemon.extension_session_brief(time.time() - node.RECENT, [])),
                "tickWithList": timed(lambda: tick(full), runs),
                "tickWithBrief": timed(lambda: tick(brief), runs),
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
