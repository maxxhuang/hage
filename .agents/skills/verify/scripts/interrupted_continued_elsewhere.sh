#!/bin/sh
# Done check for hage #912. Needs HV_ROOT (from `vh up`) and VH. Exit 0 when the mark clears.
set -e
mkdir -p "$HV_ROOT/work"
S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name t912 | tail -1)
"$VH" hage prompt "$S" echo:first > /dev/null
T=$("$VH" hage ls --json --temp | python3 -c "import json,sys; d=json.load(sys.stdin); rows=d if isinstance(d,list) else d['sessions']; print(next(r['agentSessionId'] for r in rows if r['sessionId']=='$S'))")
"$VH" hage daemon stop
sleep 10
ROLL="$HV_ROOT/home/.codex/sessions/2026/10/31/rollout-2026-10-31T10-00-00-$T.jsonl"
echo "rollout lines before the terminal run: $(wc -l < "$ROLL")"
{
  echo '{"id":1,"method":"initialize","params":{"clientInfo":{"name":"terminal","version":"0"}}}'
  echo "{\"id\":2,\"method\":\"thread/resume\",\"params\":{\"threadId\":\"$T\"}}"
  echo "{\"id\":3,\"method\":\"turn/start\",\"params\":{\"threadId\":\"$T\",\"input\":[{\"type\":\"text\",\"text\":\"echo:by-hand\"}]}}"
  sleep 2
} | env -i PATH="$PATH" HOME="$HV_ROOT/home" FAKE_CODEX_HOME="$HV_ROOT/home/.codex" timeout 20 "$HV_ROOT/bin/codex" app-server > /dev/null
echo "rollout lines after the terminal run: $(wc -l < "$ROLL")"
"$VH" hage daemon start
sleep 70  # one sweep (SWEEP_INTERVAL 60 s)
"$VH" hage ls --json --temp | python3 -c "
import json,sys
d=json.load(sys.stdin); rows=d if isinstance(d,list) else d['sessions']
mark=next(r.get('interrupted') for r in rows if r['sessionId']=='$S')
print('interrupted mark after the terminal run:', mark)
sys.exit(1 if mark else 0)"
