#!/usr/bin/env python3
"""A stand-in for cursor-agent's `index.js` (#878): ACP over stdio for `acp`, and a
`worker-server` that starts a child, as the language server does.

An `acp` in a folder reuses the folder's worker while it lives, as cursor-agent does. Each
process it starts is written to $FAKE_CURSOR_PIDS as `<role> <pid>`. $FAKE_CURSOR_REFUSE=1
makes `session/new` fail after the worker starts. $FAKE_CURSOR_HOLD_PROMPT=1 holds each
`session/prompt` until a `session/cancel`, which ends it `cancelled`. Each method the `acp` gets is
appended to $FAKE_CURSOR_LOG.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

LOCK = "worker.pid"
CHILD = "import time\nwhile True:\n    time.sleep(1)"
HELD: list[dict] = []


def note(role: str, pid: int) -> None:
    if path := os.environ.get("FAKE_CURSOR_PIDS"):
        with open(path, "a") as fh:
            fh.write(f"{role} {pid}\n")


def worker_alive() -> bool:
    try:
        with open(LOCK) as fh:
            os.kill(int(fh.read()), 0)
    except OSError, ValueError:
        return False
    return True


def worker() -> None:
    child = subprocess.Popen([sys.executable, "-c", CHILD, os.environ.get("FAKE_CURSOR_PIDS", "")])
    note("child", child.pid)
    while True:
        time.sleep(1)


def log(method: str) -> None:
    if path := os.environ.get("FAKE_CURSOR_LOG"):
        with open(path, "a") as fh:
            fh.write(f"{method}\n")


def reply(message: dict, result: dict | None = None, error: str | None = None) -> None:
    body = {"jsonrpc": "2.0", "id": message["id"]}
    body.update({"error": {"code": -32000, "message": error}} if error else {"result": result})
    sys.stdout.write(json.dumps(body) + "\n")
    sys.stdout.flush()


def child_started() -> bool:
    path = os.environ.get("FAKE_CURSOR_PIDS", "")
    with open(path) as fh:
        return any(line.startswith("child ") for line in fh)


def acp() -> None:
    if not worker_alive():
        started = subprocess.Popen([sys.executable, __file__, "worker-server"])
        with open(LOCK, "w") as fh:
            fh.write(str(started.pid))
        note("worker", started.pid)
        # The handshake waits for the worker's child, so a test that stops early sees it.
        deadline = time.monotonic() + 30
        while not child_started() and time.monotonic() < deadline:
            time.sleep(0.05)
    note("acp", os.getpid())
    for line in sys.stdin:
        message = json.loads(line)
        method = message.get("method")
        if method is not None:
            log(method)
        if method == "session/cancel":
            for held in HELD:
                reply(held, {"stopReason": "cancelled"})
            HELD.clear()
            continue
        if "id" not in message:
            continue
        if method == "initialize":
            reply(message, {"protocolVersion": 1, "agentCapabilities": {}})
        elif method == "session/new" and os.environ.get("FAKE_CURSOR_REFUSE"):
            reply(message, error="refused")
        elif method == "session/new":
            reply(message, {"sessionId": f"fake-{os.getpid()}"})
        elif method == "session/prompt" and os.environ.get("FAKE_CURSOR_HOLD_PROMPT"):
            HELD.append(message)
        elif method == "session/prompt":
            reply(message, {"stopReason": "end_turn"})
        else:
            reply(message, {})


if "worker-server" in sys.argv:
    worker()
else:
    acp()
