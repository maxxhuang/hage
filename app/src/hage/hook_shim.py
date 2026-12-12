#!/usr/bin/env python3
"""The approval hook shim: stdlib only, run by an agent the app never started.

The agent runs this as an ordinary command with its hook payload on stdin. It carries the
payload to the daemon, untouched, and prints the reply the daemon built — that is all it
does. It knows no agent's format and decides nothing. An install can name the payloads an
entry steps aside for (`--skip-if-key`, `--skip-if-event-case`): claude's entries do so for
Cursor, which runs claude's hook file (#783).

Dependency-free on purpose. It is executed by whatever `python3` the foreign session
finds, in a process this app does not own, so it must not need the venv the daemon runs
in. Nothing here imports `hage`.

**Silence is the safe answer.** Every failure path here — no daemon, a dropped
connection, a malformed reply — prints nothing and exits 0. For most agents, silence
leaves their own dialog; some block a call whose hook ends with no decision. It never fails
to `allow`.

**There is no timeout.** This blocks until a human answers, the connection drops, or the
agent that started it is gone. A clock here would make the app state something it did
not observe. The parent check is not a clock: an agent killed with SIGKILL can leave its
hook running under pid 1, holding the question open for nobody.

`--standing` is the one exception: it asks for the standing text at session start (#531),
and an agent's start must not wait on hage, so it gives up after `STANDING_WAIT`. Any event
says nothing when the variable named by `--unless-env` is set: hage started that session.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time

SHIM_VERSION = 7
PARENT_CHECK = 1.0
STANDING_WAIT = 1.0
OPTIONS = (
    "--socket",
    "--agent",
    "--event",
    "--unless-env",
    "--skip-if-key",
    "--skip-if-event-case",
)


def main(argv: list[str]) -> int:
    options = _parse(argv)
    if "--socket" not in options:
        return 0
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    if _skipped(options, payload):
        return 0
    unless = options.get("--unless-env")
    if unless and os.environ.get(unless):
        return 0
    if "--standing" in argv:
        stdout = _standing(
            options["--socket"],
            {
                "agent": options.get("--agent"),
                "event": options.get("--event"),
                "payload": payload,
                "hageHome": os.environ.get("HAGE_HOME"),
            },
        )
        if stdout is not None:
            json.dump(stdout, sys.stdout)
        return 0
    parent = os.getppid()
    stdout = _ask(
        options["--socket"],
        parent,
        {
            # The daemon declines an entry that names no agent (one from before --agent).
            "agent": options.get("--agent"),
            "event": options.get("--event"),
            "payload": payload,
            "parentPid": parent,
            "hageHome": os.environ.get("HAGE_HOME"),
            # Always sent, None outside Herdr: the daemon tells an old shim from no pane by it.
            "herdrPane": os.environ.get("HERDR_PANE_ID"),
        },
    )
    if stdout is not None:
        json.dump(stdout, sys.stdout)
    return 0


def _skipped(options: dict[str, str], payload: dict) -> bool:
    key = options.get("--skip-if-key")
    if key is not None and key in payload:
        return True
    name = payload.get("hook_event_name")
    return (
        options.get("--skip-if-event-case") == "lower"
        and isinstance(name, str)
        and name[:1].islower()
    )


def _parse(argv: list[str]) -> dict[str, str]:
    return {flag: value for flag, value in zip(argv, argv[1:]) if flag in OPTIONS}


def _standing(socket_path: str, params: dict) -> dict | None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "hook.standing", "params": params}
    deadline = time.monotonic() + STANDING_WAIT
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(STANDING_WAIT)
            sock.connect(socket_path)
            sock.sendall((json.dumps(request) + "\n").encode())
            buffer = b""
            while b"\n" not in buffer:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                sock.settimeout(left)
                chunk = sock.recv(65536)
                if not chunk:
                    return None
                buffer += chunk
            message = json.loads(buffer.split(b"\n", 1)[0])
            stdout = (message.get("result") or {}).get("stdout")
            return stdout if isinstance(stdout, dict) else None
    except (OSError, ValueError):
        return None


def _ask(socket_path: str, parent: int, params: dict) -> dict | None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "hook.permission", "params": params}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            # A daemon that dies closes the socket, and the read below ends — so nothing
            # here hangs on a daemon that has gone.
            sock.connect(socket_path)
            sock.sendall((json.dumps(request) + "\n").encode())
            sock.settimeout(PARENT_CHECK)
            buffer = b""
            while True:
                try:
                    chunk = sock.recv(65536)
                except TimeoutError:
                    if os.getppid() != parent:
                        return None
                    continue
                if not chunk:
                    return None
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    message = json.loads(line)
                    if message.get("id") != 1:
                        continue
                    stdout = (message.get("result") or {}).get("stdout")
                    return stdout if isinstance(stdout, dict) else None
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
