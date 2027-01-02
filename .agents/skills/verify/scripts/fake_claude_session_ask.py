#!/usr/bin/env python3
"""A fake `claude -p` for the session-ask walk (../features/session-ask.md). Copy it to
$HV_ROOT/bin/claude. It answers every call with exit 0 and logs each call to <its path>.log.

The Request call (its system prompt names session_ask) gets {request, session_ask, control} by the
rules of the feature file; every other call gets {"line": "done"}."""

import json
import re
import sys

argv = sys.argv[1:]
system = argv[argv.index("--system-prompt") + 1] if "--system-prompt" in argv else ""
lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
with open(__file__ + ".log", "a") as log:
    log.write(
        json.dumps({"system": system[:60], "stdin": lines[:3] + lines[-1:]}) + "\n"
    )
if "session_ask" in system:
    first = lines[0] if lines else ""
    turn = re.sub(r"^[^:\s]+: ", "", lines[-1]) if lines else ""
    so_far = (
        first.removeprefix("Session ask so far: ")
        if first.startswith("Session ask so far: ")
        else None
    )
    # The whole token after "session": hage drops a "(from X's handoff)" whose X it was not given.
    handed = (
        re.search(r"session (\S+)", first)
        if first.startswith("Handed-off work:")
        else None
    )
    if "handoff" in turn:
        out = {"request": turn, "session_ask": "no request", "control": False}
    elif turn == "yes":
        out = {"request": turn, "session_ask": so_far or "no request", "control": True}
    elif handed:
        out = {
            "request": turn,
            "session_ask": f"{turn} (from {handed.group(1)}'s handoff)",
            "control": False,
        }
    else:
        out = {"request": turn, "session_ask": so_far or turn, "control": False}
else:
    out = {"line": "done"}
print(json.dumps({"result": json.dumps(out), "is_error": False}))
