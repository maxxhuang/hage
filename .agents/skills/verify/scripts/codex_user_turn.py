#!/usr/bin/env python3
"""Appends a human turn to a fake codex rollout, which writes no user message itself.

usage: codex_user_turn.py <HV_ROOT> <agentSessionId> <text>
It finds the newest turn_context's turn id in the session's rollout under
$HV_ROOT/home/.codex/sessions and appends task_started, the user message and task_complete."""

import datetime
import glob
import json
import sys

root, native, text = sys.argv[1:4]
found = glob.glob(
    f"{root}/home/.codex/sessions/**/rollout-*{native}*.jsonl", recursive=True
)
if not found:
    sys.exit(f"no rollout for {native} under {root}/home/.codex/sessions")
path, turn = found[0], None
with open(path) as fh:
    for line in fh:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("type") == "turn_context":
            turn = record.get("payload", {}).get("turn_id")
now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
user = {
    "type": "message",
    "role": "user",
    "content": [{"type": "input_text", "text": text}],
    "turn_id": turn,
}
records = [
    {
        "timestamp": now,
        "type": "event_msg",
        "payload": {"type": "task_started", "turn_id": turn},
    },
    {"timestamp": now, "type": "response_item", "payload": user},
    {
        "timestamp": now,
        "type": "event_msg",
        "payload": {"type": "task_complete", "turn_id": turn},
    },
]
with open(path, "a") as fh:
    for record in records:
        fh.write(json.dumps(record) + "\n")
print(f"appended a user turn to {path} (turn {turn})")
