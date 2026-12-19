"""Append one agent message to the fake agy's transcript: agy_say.py <HV_ROOT> <text> [agentSessionId].
With more than one agy session in the instance, the agentSessionId names the transcript."""
import glob
import json
import sys
import time

root, text = sys.argv[1], sys.argv[2]
brain = sys.argv[3] if len(sys.argv) > 3 else "*"
paths = glob.glob(f"{root}/home/.gemini/antigravity-cli/brain/{brain}/.system_generated/logs/transcript.jsonl")
if len(paths) != 1:
    sys.exit(f"agy_say: {len(paths)} agy transcripts match; with more than one, pass the agentSessionId as the third argument")
[path] = paths
step = 100 + sum(1 for _ in open(path))
record = {"source": "MODEL", "status": "DONE", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
          "step_index": step, "type": "PLANNER_RESPONSE", "content": text}
with open(path, "a") as f:
    f.write(json.dumps(record) + "\n")
