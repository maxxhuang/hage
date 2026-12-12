"""What Toad 0.6.20 does per byte of each line from its agent, timed alone (#607).

    <toad python> bench_toad_bytes.py FIXTURE.json [FIXTURE.json ...] [--rounds N]

Each FIXTURE is a `{"replay": [update, ...]}` file as `bench_titles_only.py` writes them. Per line,
as `toad/acp/agent.py` does: decode, the f-string for its agent log, the log append in a file of
its own, and `json.loads`. Rounds interleave the fixtures. Reports CPU ms per fixture.
"""

import json
import statistics
import sys
import tempfile
import time
from pathlib import Path


def lines(fixture: Path) -> list[bytes]:
    meta = {"hage": {"replay": True}}
    return [
        (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": "s", "update": u, "_meta": meta},
                }
            )
            + "\n"
        ).encode()
        for u in json.loads(fixture.read_text())["replay"]
    ]


def one(data: list[bytes], log: Path) -> tuple[float, float]:
    """(CPU ms for decode and parse, CPU ms for the log write)."""
    parse = write = 0.0
    for line in data:
        started = time.process_time()
        text = line.decode("utf-8")
        logged = f"[agent] {text}"
        json.loads(text)
        between = time.process_time()
        with log.open("at") as out:
            out.write(f"{logged.rstrip()}\n")
        write += time.process_time() - between
        parse += between - started
    return parse * 1000, write * 1000


def main() -> None:
    args = sys.argv[1:]
    rounds = 15
    if "--rounds" in args:
        rounds = int(args[args.index("--rounds") + 1])
        args = args[: args.index("--rounds")]
    fixtures = {Path(a).name: lines(Path(a)) for a in args}
    out = {
        name: {"bytes": sum(map(len, d)), "parseMs": [], "logMs": []}
        for name, d in fixtures.items()
    }
    with tempfile.TemporaryDirectory() as tmp:
        for r in range(rounds):
            order = list(fixtures) if r % 2 == 0 else list(reversed(fixtures))
            for name in order:
                log = Path(tmp) / f"{name}-{r}.txt"
                parse, write = one(fixtures[name], log)
                out[name]["parseMs"].append(parse)
                out[name]["logMs"].append(write)
                log.unlink()
    for name, row in out.items():
        for key in ("parseMs", "logMs"):
            values = row[key]
            row[key] = {"median": statistics.median(values), "min": min(values), "max": max(values)}
        print(name, json.dumps(row))


if __name__ == "__main__":
    main()
