#!/usr/bin/env python3
"""Run the loose-end prompt through `claude -p` with hage's driver flags, 6 calls in parallel.

    python3 -I run_model.py TURNS.jsonl JEV.jsonl VARIANT OUT.jsonl [MODEL]

VARIANT: b0 (#255 pipeline prompt), b1 (+ promotion rule), a0 (+ Jev's kind to confirm), a1 (both).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import jsonl, load_turns, tail  # noqa: E402
from prompts import system, user  # noqa: E402


def child_env():
    # As hage's `_child_env()`, plus the #364 fix (no hidden side call).
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CLAUDE_CODE_") and k not in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT")}
    env["MAX_THINKING_TOKENS"] = "0"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def parse(s):
    s = s.strip()
    s = re.sub(r"^```(json)?|```$", "", s).strip()
    m = re.search(r"\{.*\}", s, re.S)
    return json.loads(m.group(0))


def call(model, sysprompt, text, idx):
    cmd = ["claude", "-p", "--model", model, "--output-format", "json", "--system-prompt", sysprompt,
           "--tools", "", "--disable-slash-commands", "--setting-sources", "", "--strict-mcp-config",
           "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence"]
    for attempt in range(3):
        began = time.monotonic()
        p = subprocess.run(cmd, input=text, capture_output=True, text=True, env=child_env(),
                           cwd=tempfile.gettempdir(), timeout=180)
        ms = int((time.monotonic() - began) * 1000)
        try:
            reply = json.loads(p.stdout)
            out = parse(reply["result"])
            return dict(idx=idx, ms=ms, out=out, usage=reply.get("usage"), cost=reply.get("total_cost_usd"))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            err = f"{type(exc).__name__}: {exc}; stdout={p.stdout[:300]!r} stderr={p.stderr[:300]!r}"
            time.sleep(3)
    return dict(idx=idx, ms=ms, error=err)


def main():
    turns, jev, variant, out = load_turns(sys.argv[1]), {r["idx"]: r for r in jsonl(sys.argv[2])}, sys.argv[3], sys.argv[4]
    model = sys.argv[5] if len(sys.argv) > 5 else "claude-haiku-5-5"
    rule, confirm = variant.endswith("1"), variant.startswith("a")
    sp = system(rule, confirm)
    done = {r["idx"] for r in jsonl(out) if "error" not in r}
    todo = [(i, user(tail(t["text"]), jev[i]["kind"] if confirm else None))
            for i, t in enumerate(turns) if t["text"].strip() and i not in done]
    with ThreadPoolExecutor(6) as pool, open(out, "a") as fh:
        for r in pool.map(lambda a: call(model, sp, a[1], a[0]), todo):
            r["variant"] = variant
            fh.write(json.dumps(r) + "\n")
            fh.flush()
    rows = jsonl(out)
    print(variant, len(rows), "rows,", sum("error" in r for r in rows), "errors")


if __name__ == "__main__":
    main()
