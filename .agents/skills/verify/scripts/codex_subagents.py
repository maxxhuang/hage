#!/usr/bin/env python3
"""Give a fake-codex session subagents, as codex writes them into the parent's rollout.

usage: codex_subagents.py <rollout.jsonl> <agentSessionId> <state>[,<state>...]
State is `running`, `done` or `stopped`; with no child rollout the reader takes each state from
the parent's `completed` or `interrupted` record. Subagent i starts i seconds after the last
record, so beads are in the order given.
"""

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone

rollout, thread, states = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
base = datetime.now(timezone.utc) - timedelta(minutes=5)


def line(at, payload, kind):
    return json.dumps({"timestamp": at.isoformat().replace("+00:00", "Z"), "type": kind, "payload": payload})


out = []
for i, state in enumerate(states):
    call, child, at = f"call-{i}", str(uuid.uuid4()), base + timedelta(seconds=i)
    out.append(line(at, {"type": "function_call", "name": "spawn_agent", "call_id": call,
                         "arguments": json.dumps({"task_name": f"probe {i + 1}", "agent_type": "explorer"})}, "response_item"))
    item = {"type": "SubAgentActivity", "id": call, "agent_thread_id": child, "agent_path": f"/root/probe{i + 1}"}
    out.append(line(at, {"type": "item_completed", "thread_id": thread, "item": {**item, "kind": "started"}}, "event_msg"))
    if state != "running":
        kind = "completed" if state == "done" else "interrupted"
        out.append(line(at + timedelta(seconds=40), {"type": "item_completed", "thread_id": thread, "item": {**item, "kind": kind}}, "event_msg"))
with open(rollout, "a") as f:
    f.write("\n".join(out) + "\n")
