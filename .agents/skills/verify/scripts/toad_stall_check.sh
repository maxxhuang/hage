#!/bin/bash
# Usage: HV_ROOT=<instance from vh up> toad_stall_check.sh <web|toad|all> <seconds> <sid,sid,...>
# Parks a Conversation view of each session (toad_stall_open.mjs), then pauses processes of this
# instance by exact pid with SIGSTOP for <seconds>, then SIGCONT, as a laptop sleep pauses them:
#   web:  the hage web pid, so a ping from Toad to hage web gets no answer.
#   toad: the process group of each Toad server of this hage web, the spare's too.
#   all:  both, paused and resumed together.
# After the pause it waits, then checks that each server and its apps still run, that a spare
# runs, and that a reopen of each session gets its parked view back (the same view url).
# Exits 1 on a lost view, on no spare, or when a Toad server that ran before the pause is gone;
# exits 2 when the views do not open or the run is stopped. Output goes to
# $EVIDENCE/toad-stall-<mode>-<time>/.
# Give each run new sessions: the open waits for the replay end, which a kept view does not show again.
set -u
HOW=$1; SECS=$2; SIDS=$3
case "$HOW" in web|toad|all) ;; *) echo "unknown pause $HOW"; exit 2 ;; esac
HERE=$(cd "$(dirname "$0")" && pwd)
. "$HV_ROOT/instance.env"
OUT="$EVIDENCE/toad-stall-$HOW-$(date -u +%H%M%S)"; mkdir -p "$OUT"
SERVERS="$HAGE_HOME_DIR/toad/servers.json"

timeout 600 node "$HERE/toad_stall_open.mjs" "$PORT" "$TOKEN" "$HV_ROOT/chrome-stall-$$" "$SIDS" > "$OUT/opened.json" 2> "$OUT/open.err" \
  || { echo "the views did not open"; cat "$OUT/open.err"; exit 2; }
sleep 3

servers() { "$PY" -c 'import json,sys
for s in json.load(open(sys.argv[1]))["servers"]:
    if s.get("web") == int(sys.argv[2]): print(s["pid"], s["session"])' "$SERVERS" "$WEB_PID"; }
alive() { kill -0 "$1" 2>/dev/null && echo alive || echo gone; }
apps_of() { ps -A -o pid=,pgid= | awk -v g="$1" '$2==g && $1!=g {n++} END{print n+0}'; }
reopen() { curl -s -m 60 -H "X-Hage-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"sessionId\":\"$1\"}" "http://127.0.0.1:$PORT/api/conversation" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("result",{}).get("url"))'; }

servers > "$OUT/servers-before.txt"
while read -r pid sid; do echo "$pid $sid $(alive "$pid") procs=$(apps_of "$pid")"; done < "$OUT/servers-before.txt" | tee "$OUT/before.txt"
grep -q " _spare " "$OUT/before.txt" || { echo "no spare before the pause"; exit 2; }

PIDS=()
case "$HOW" in web) PIDS=("$WEB_PID") ;; toad) PIDS=($(awk '{print "-"$1}' "$OUT/servers-before.txt")) ;;
  all) PIDS=("$WEB_PID" $(awk '{print "-"$1}' "$OUT/servers-before.txt")) ;; esac
{ echo "pause ${PIDS[*]} for $SECS s"; ps -ww -A -o pid=,ppid=,pgid=,stat=,command= | awk -v w="$WEB_PID" '$1==w || $2==w' | cut -c1-120; } | tee "$OUT/pause.txt"
trap 'kill -CONT "${PIDS[@]}" 2>/dev/null' EXIT
trap 'exit 2' INT TERM HUP
kill -STOP "${PIDS[@]}"
sleep "$SECS"
kill -CONT "${PIDS[@]}"
trap - EXIT INT TERM HUP
sleep 40

servers > "$OUT/servers-after.txt"
FAIL=0
echo "after the pause:" | tee "$OUT/after.txt"
while read -r pid sid; do
  state=$(alive "$pid"); echo "$pid $sid $state procs=$(apps_of "$pid")" | tee -a "$OUT/after.txt"
  [ "$state" = alive ] || FAIL=1
done < "$OUT/servers-before.txt"
spare=$(awk '$2=="_spare"{print $1}' "$OUT/servers-after.txt" | head -1)
if [ -n "$spare" ] && [ "$(alive "$spare")" = alive ]; then echo "spare: $spare alive" | tee -a "$OUT/after.txt"
else echo "spare: none" | tee -a "$OUT/after.txt"; FAIL=1; fi
for sid in ${SIDS//,/ }; do
  was=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$OUT/opened.json" "$sid")
  now=$(reopen "$sid")
  if [ "$was" = "$now" ]; then echo "$sid: parked view kept" | tee -a "$OUT/after.txt"
  else echo "$sid: parked view lost ($was -> $now)" | tee -a "$OUT/after.txt"; FAIL=1; fi
done
[ "$FAIL" = 0 ] && echo "PASS: every parked view and the spare outlived a $SECS s pause ($HOW)" | tee -a "$OUT/after.txt" \
  || echo "FAIL: a parked view, a Toad server or the spare ended after a $SECS s pause ($HOW)" | tee -a "$OUT/after.txt"
exit "$FAIL"
