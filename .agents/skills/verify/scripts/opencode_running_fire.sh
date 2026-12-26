#!/usr/bin/env bash
# The #1163 done check: a prompt sent while an OpenCode automation fire runs waits for the
# fire's end, so the fire keeps its own reply and the journal keeps the store's order. A real
# OpenCode in mode auto (the fire's shell call then opens no ask), driven by hage over
# `opencode acp` in an isolated vh instance, and a scripted local model. See
# ../features/opencode.md.
#
# usage: opencode_running_fire.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. HV_OCS_WAIT (s, default 40) is the wait for a turn or a condition.
#   Exit 0 only on "DONE CHECK: PASS" (no failed check); 1 on a failed check; 2 when the walk
#   could not be set up, or when a process of the instance is left over.
#
# It signals only the pids it recorded; another process of the instance is reported as left over.
set -uo pipefail

usage() { sed -n '/^# usage:/,/^#$/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'; exit 2; }
OC="${OPENCODE_BIN:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --opencode) OC="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown argument $1" >&2; usage ;;
  esac
done
[[ -n "$OC" ]] || OC=$(command -v opencode || echo "$HOME/.opencode/bin/opencode")
[[ -x "$OC" ]] || { echo "SETUP: no opencode binary at $OC" >&2; exit 2; }
OC=$(cd "$(dirname "$OC")" && pwd -P)/$(basename "$OC")

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
WAIT="${HV_OCS_WAIT:-40}"
FAKEMODEL="$HERE/opencode_fakemodel.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/running-fire"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HAGE_HOME_DIR/opencode"
HDB="$OCH/data/opencode/opencode.db"
PROJ="$HV_ROOT/work/proj"
FMLOG="$HV_ROOT/oc-fakemodel.jsonl"
mkdir -p "$PROJ" "$OCH/config/opencode"
chmod 700 "$OCH" "$OCH/config"
FAKEMODEL_PID="" PROMPT_PIDS=() SESSIONS=()
FAILS=0 PASSES=0 SKIPS=0 LEFT_OVER=0 DETAIL=""

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

check() {
  local id="$1" label="$2" cond="$3"
  if eval "$cond"; then
    echo "PASS $id $label${DETAIL:+; $DETAIL}"
    PASSES=$((PASSES + 1))
  else
    echo "FAIL $id $label${DETAIL:+; $DETAIL}"
    FAILS=$((FAILS + 1))
  fi
  DETAIL=""
}

skip() {
  echo "SKIP $1 $2"
  SKIPS=$((SKIPS + 1))
}

shoot() {
  [[ -n "${HV_OCS_SHOT:-}" ]] || return 0
  mkdir -p "$HV_OCS_SHOT"
  timeout 90 node "$HERE/scheduler_shot.mjs" "$PORT" "$HV_ROOT/shot-profile" "$HV_OCS_SHOT/$1" 2>&1 | tee "$OUT/shot.json" | cut -c1-600
}

row_field() {
  "$VH" hage ls --all --temp --json 2>/dev/null | python3 -I -c '
import json, sys
rows = [r for r in json.load(sys.stdin)["sessions"] if r.get("sessionId") == sys.argv[1]]
v = rows[0].get(sys.argv[2]) if rows else None
print(v if isinstance(v, str) else json.dumps(v))
' "$1" "$2"
}

pending_ask() {
  "$VH" hage pending --json 2>/dev/null | python3 -I -c '
import json, sys
for a in json.load(sys.stdin).get("asks", []):
    if a.get("sessionId") == sys.argv[1]:
        print(a["askId"], a.get("name"), ",".join(a.get("kinds") or []))
        break
' "$1"
}

bg_prompt() {
  : > "$OUT/$1-prompt.out"
  "$VH" hage prompt "$2" "$3" > "$OUT/$1-prompt.out" 2>&1 < /dev/null &
  PROMPT_PIDS+=($!)
}
prompt_ended() { grep -q 'stopReason=' "$OUT/$1-prompt.out"; }
stop_reason() { grep -o 'stopReason=[a-z_]*' "$OUT/$1-prompt.out" | tail -1 | cut -d= -f2; }

store_state() {
  sqlite3 -readonly "$HDB" "select case when time_busy is not null and time_busy > coalesce(time_idle, -1)
    then 'busy' else 'idle' end from session_v2 where id = '$1'" 2>/dev/null || true
}
store_value() { sqlite3 -readonly "$HDB" "select $2 from session_v2 where id = '$1'" 2>/dev/null; }

# `ps eww` shows a process's environment: match on it, never print it.
acp_of() {
  local p
  for p in $(children "$DAEMON_PID"); do
    [[ "$(argv_of "$p")" == *"opencode acp" ]] || continue
    ps eww -ww -p "$p" -o command= 2>/dev/null | tr ' ' '\n' | grep -qx "HAGE_SESSION_ID=$1" && { echo "$p"; return; }
  done
}
env_has() { ps eww -ww -p "$1" -o command= 2>/dev/null | tr ' ' '\n' | grep -qx -- "$2"; }

instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/data " | grep -v grep | awk '{print $1}'
}

RECORDED=()
stop_recorded() {
  local entry p
  for entry in ${RECORDED[@]+"${RECORDED[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && kill "-$1" "$p" 2>/dev/null
  done
  return 0
}

cleanup() {
  local rc=$? p s
  trap - EXIT
  say "cleanup"
  for p in ${PROMPT_PIDS[@]+"${PROMPT_PIDS[@]}"}; do alive "$p" && kill "$p" 2>/dev/null; done
  for s in ${SESSIONS[@]+"${SESSIONS[@]}"}; do "$VH" hage stop "$s" > /dev/null 2>&1; done
  [[ -n "$FAKEMODEL_PID" ]] && alive "$FAKEMODEL_PID" && kill "$FAKEMODEL_PID" 2>/dev/null
  wait_for '[[ -z "$(instance_processes)" ]]' 15 > /dev/null
  stop_recorded TERM
  sleep 1
  stop_recorded KILL
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p" | cut -c1-200)"
    LEFT_OVER=1
  done
  cp "$HV_ROOT/oc-fakemodel.jsonl" "$HV_ROOT/oc-fakemodel.out" "$OUT/" 2>/dev/null
  cp "$OCH/config/opencode/opencode.json" "$OCH/processes.json" "$OUT/" 2>/dev/null
  grep -iv 'password' "$OCH/data/opencode/log/opencode.log" > "$OUT/opencode.log" 2>/dev/null
  "$VH" down
  (( LEFT_OVER )) && { say "SETUP FAIL: a process of this instance is left over; stop it by hand"; rc=2; }
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM


say "opencode: $OC ($("$OC" --version 2>&1)); tested with v2.6.6"
say "instance: $HV_ROOT; evidence: $EVIDENCE"
"$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"
ln -s "$OC" "$HV_ROOT/bin/opencode"

python3 -I "$FAKEMODEL" "$FMLOG" > "$HV_ROOT/oc-fakemodel.port" 2> "$HV_ROOT/oc-fakemodel.out" &
FAKEMODEL_PID=$!
wait_for "[[ -s '$HV_ROOT/oc-fakemodel.port' ]]" 10 || setup_fail "the scripted model did not start"
MODEL_PORT=$(head -1 "$HV_ROOT/oc-fakemodel.port")
cat > "$OCH/config/opencode/opencode.json" <<JSON
{
  "\$schema": "https://opencode.ai/config.json",
  "model": "hvfake/scripted",
  "autoupdate": false,
  "provider": {
    "hvfake": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "HV Fake",
      "options": {"baseURL": "http://127.0.0.1:$MODEL_PORT/v1", "apiKey": "hv-not-a-secret"},
      "models": {"scripted": {"name": "Scripted"}}
    }
  }
}
JSON

fire_count() { sqlite3 -readonly "$HDB" "select count(*) from session_message where session_id = '$1' and id like 'msg_aut_%'" 2>/dev/null; }
auto_id() { sqlite3 -readonly "$HDB" "select id from automation where session_id = '$1' and name = '$2'" 2>/dev/null; }
msgs() { sqlite3 -readonly -separator ' | ' "$HDB" "select seq, id, type, time_created, substr(data,1,160) from session_message where session_id = '$1' order by seq" 2>/dev/null; }
turn() {
  local name="$1" sid="$2" text="$3" end=$((SECONDS + WAIT))
  bg_prompt "$name" "$sid" "$text"
  while ! prompt_ended "$name"; do
    (( SECONDS >= end )) && return 1
    if [[ -n "$(pending_ask "$sid")" ]]; then
      read -r ASK _ <<< "$(pending_ask "$sid")"
      "$VH" hage allow "$ASK" >> "$OUT/$name-allow.txt" 2>&1
    fi
    sleep 0.5
  done
}

NEW_OUT=$("$VH" hage new --agent opencode --cwd "$PROJ" --mode auto --model hvfake/scripted --name ocrf 2>&1)
SID=$(echo "$NEW_OUT" | tail -1)
[[ "$SID" == s_* ]] || setup_fail "hage new failed: $NEW_OUT"
SESSIONS+=("$SID")
AID=$(row_field "$SID" agentSessionId)
ACP=$(acp_of "$SID")
[[ -n "$ACP" ]] && RECORDED+=("$ACP|$(started "$ACP")")
say "hage session $SID, OpenCode session $AID, acp pid ${ACP:-none}"

CREATE='JS: const a = await tools.automation.create({name: "slow-at", trigger: {type: "at", at: "in 1 minute"}, action: {type: "prompt", prompt: "RUN:sleep 30; echo FIREDONE"}}); return a.id'
turn R0 "$SID" "$CREATE" || setup_fail "turn R0 did not end"
say "automation: $(auto_id "$AID" slow-at)"

say "waiting up to 100s for the fire"
wait_for '[[ "$(fire_count "$AID")" -ge 1 ]]' 100 > /dev/null || setup_fail "no fire in 100s"
wait_for '[[ "$(store_state "$AID")" == busy ]]' 10 > /dev/null
sleep 3
FIRE_STATE=$(store_state "$AID")
say "the fire runs; store row: $FIRE_STATE"
"$VH" rpc session.prompt "{\"sessionId\":\"$SID\",\"text\":\"PROBE during fire\",\"wait\":false}" > "$OUT/R1-prompt.json" 2>&1
SENT=$(python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); print((d.get("result") or d).get("sent"))' "$OUT/R1-prompt.json" 2>/dev/null)
DETAIL="store row at the prompt: $FIRE_STATE; reply: $(tr '\n' ' ' < "$OUT/R1-prompt.json" | cut -c1-160)"
check R1 "a prompt sent while the fire runs is queued" '[[ "$FIRE_STATE" == busy && "$SENT" == queued ]]'

probe_done() {
  [[ "$(sqlite3 -readonly "$HDB" "select count(*) from session_message where session_id = '$AID' and type = 'idle' and seq > (select seq from session_message where session_id = '$AID' and type = 'user' and data like '%PROBE during fire%')")" -ge 1 ]]
}
wait_for probe_done 60 > /dev/null
msgs "$AID" > "$OUT/R2-messages.txt"
# The fire's own idle message comes before the prompt's user message, and the model answered
# the fire's tool result.
fire_whole() {
  python3 -I - "$HDB" "$AID" <<'PY2'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
rows = db.execute("select seq, id, type, data from session_message where session_id = ? order by seq", (sys.argv[2],)).fetchall()
fire = next(r[0] for r in rows if r[1].startswith("msg_aut_"))
probe = next(r[0] for r in rows if r[2] == "user" and "PROBE during fire" in r[3])
idle = any(r[2] == "idle" and fire < r[0] < probe for r in rows)
parts = db.execute("select data from session_part where session_id = ?", (sys.argv[2],)).fetchall() if db.execute("select 1 from sqlite_master where name = 'session_part'").fetchone() else []
replied = any("done: FIREDONE" in p[0] for p in parts) or any("done: FIREDONE" in r[3] for r in rows)
sys.exit(0 if idle and replied else 1)
PY2
}
DETAIL="messages: $(cut -d'|' -f1-3 "$OUT/R2-messages.txt" | tr -s ' ' | tr '\n' ';' | cut -c1-400)"
check R2 "the fire ends with its own idle message and reply before the prompt's message" fire_whole

journal_order() {
  python3 -I - "$HAGE_HOME_DIR/journals/$SID.ndjson" <<'PY2' > "$OUT/R3-journal-starts.txt"
import json, sys
starts = []
for line in open(sys.argv[1]):
    e = json.loads(line)
    u = e.get("update") or {}
    if u.get("sessionUpdate") == "turn_started":
        starts.append((u.get("from"), (u.get("prompt") or "")[:24], e.get("transcriptSize")))
for s in starts:
    print(*s)
sizes = [s[2] for s in starts]
froms = [s[0] for s in starts]
sys.exit(0 if len(starts) == 3 and froms[1] == "scheduled" and "PROBE" in starts[2][1] and sizes == sorted(sizes) else 1)
PY2
}
wait_for journal_order 75 > /dev/null
DETAIL="turn starts (from, prompt, transcriptSize): $(tr '\n' ';' < "$OUT/R3-journal-starts.txt")"
check R3 "the journal has the fire's turn before the prompt's, with sizes that rise" journal_order

fire_first() {
  "$VH" hage watch "$SID" --no-follow > "$OUT/R4-watch.txt" 2>&1
  python3 -I -c '
import sys
lines = open(sys.argv[1], errors="replace").read().splitlines()
fire = next((i for i, l in enumerate(lines) if "(scheduled)" in l), None)
probe = next((i for i, l in enumerate(lines) if "PROBE during fire" in l), None)
sys.exit(0 if fire is not None and probe is not None and fire < probe else 1)
' "$OUT/R4-watch.txt"
}
wait_for fire_first 15 > /dev/null
DETAIL="replay lines: $(grep -E "\(scheduled\)|PROBE during fire|FIREDONE" "$OUT/R4-watch.txt" | cut -c1-60 | tr '\n' '|')"
check R4 "the conversation replay shows the fire before the prompt" fire_first

for s in "${SESSIONS[@]}"; do "$VH" hage stop "$s" > /dev/null 2>&1; done
wait_for '[[ -z "$(instance_processes)" ]]' "$WAIT"
DETAIL="left: $(instance_processes | tr '\n' ' ')"
check END "after the stops, no OpenCode process of the instance is left" '[[ -z "$(instance_processes)" ]]'

echo "TALLY: $PASSES PASS, $FAILS FAIL"
if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1
