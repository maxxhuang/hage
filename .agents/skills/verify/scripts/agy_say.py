"""Append one agent message to the fake agy's transcript: agy_say.py <HV_ROOT> <text>."""
import glob
import json
import sys
import time

root, text = sys.argv[1], sys.argv[2]
[path] = glob.glob(root + "/home/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl")
step = 100 + sum(1 for _ in open(path))
record = {"source": "MODEL", "status": "DONE", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
          "step_index": step, "type": "PLANNER_RESPONSE", "content": text}
with open(path, "a") as f:
    f.write(json.dumps(record) + "\n")
