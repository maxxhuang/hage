#!/usr/bin/env bash
# The #1089 done check: does hage list an OpenCode session's own automations in
# `session.list {schedules: true}`, and ask the agent to cancel one? A real OpenCode, driven by
# hage over `opencode acp` in an isolated vh instance, and a scripted local model. See
# ../features/opencode.md.
#
# usage: opencode_schedules.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OCS_WAIT (s, default 40) for a turn or a condition; HV_OCS_FIRE (s,
#   default 100) for the first automation fire. HV_OCS_SHOT (a folder) saves screenshots there:
#   the Schedules page, and the Conversation tab after the fire (S3d, with its rows as text).
#   Exit 0 only on "DONE CHECK: PASS" (no failed check and no skipped step);
#   1 on a failed check or a skipped step; 2 when the walk could not be set up, or when a process
#   of the instance is left over.
#
# It signals only the pids it recorded; another process of the instance is reported as left over.
set -uo pipefail

usage() { sed -n '5,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
FIRE_WAIT="${HV_OCS_FIRE:-100}"
FAKEMODEL="$HERE/opencode_fakemodel.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-schedules"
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

# The listed schedules of a session, as `session.list {schedules: true}` gives them (null: no row).
sched_json() {
  "$VH" rpc session.list "{\"ids\":[\"$1\"],\"schedules\":true,\"span\":\"all\",\"tempCwd\":\"show\"}" 2>/dev/null |
    python3 -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
    rows = (d.get("result") or d).get("sessions", [])
    print(json.dumps(rows[0].get("schedules") if rows else None))
except Exception:
    print("null")
'
}
# One line for each listed schedule: id source state cancellable fires.
sched_lines() {
  sched_json "$1" | python3 -I -c '
import json, sys
for s in json.load(sys.stdin) or []:
    print(s.get("id"), s.get("source"), s.get("state"), "cancellable=%s" % s.get("cancellable"), "fires=%d" % len(s.get("fires") or []))
'
}
sched_field() {
  sched_json "$1" | python3 -I -c '
import json, sys
rows = [s for s in json.load(sys.stdin) or [] if s.get("id") == sys.argv[1]]
v = rows[0].get(sys.argv[2]) if rows else None
print(json.dumps(v))
' "$2" "$3"
}
fires_len() { sched_field "$1" "$2" fires | python3 -I -c "import json, sys; print(len(json.load(sys.stdin) or []))"; }
# The listed fields of one schedule, as `key=value` words on one line (the keys come as arguments).
sched_pick() {
  sched_json "$1" | python3 -I -c '
import json, sys
rows = [s for s in json.load(sys.stdin) or [] if s.get("id") == sys.argv[1]]
print(" ".join("%s=%s" % (k, json.dumps(rows[0].get(k)) if rows else "none") for k in sys.argv[2:]))
' "$2" "${@:3}"
}
sched_count() { sched_json "$1" | python3 -I -c 'import json, sys; print(len(json.load(sys.stdin) or []))'; }
# The ids of the listed schedules, one per line.
sched_ids() { sched_json "$1" | python3 -I -c 'import json, sys; [print(s["id"]) for s in json.load(sys.stdin) or []]'; }

auto_id() { sqlite3 -readonly "$HDB" "select id from automation where session_id = '$1' and name = '$2'" 2>/dev/null; }
auto_count() { sqlite3 -readonly "$HDB" "select count(*) from automation${1:+ where session_id = '$1'}" 2>/dev/null; }
fire_count() { sqlite3 -readonly "$HDB" "select count(*) from session_message where session_id = '$1' and id like 'msg_aut_%'" 2>/dev/null; }

# Runs a prompt as a turn and answers any ask it opens, until the turn ends.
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

NEW_OUT=$("$VH" hage new --agent opencode --cwd "$PROJ" --mode default --model hvfake/scripted --name ocs 2>&1)
NEW_RC=$?
echo "$NEW_OUT" > "$OUT/A-new.txt"
SID=$(echo "$NEW_OUT" | tail -1)
[[ $NEW_RC == 0 && "$SID" == s_* ]] || setup_fail "hage new failed ($NEW_RC): $NEW_OUT"
SESSIONS+=("$SID")
AID=$(row_field "$SID" agentSessionId)
ACP=$(acp_of "$SID")
[[ -n "$ACP" ]] && RECORDED+=("$ACP|$(started "$ACP")")
say "hage session $SID, OpenCode session $AID, acp pid ${ACP:-none}"

# S1: the model creates a cron and an `at` automation through Code Mode.
CREATE='JS: const c = await tools.automation.create({name: "walk-cron", trigger: {type: "cron", cron: "* * * * *"}, action: {type: "prompt", prompt: "AUTOFIRE ping"}}); const a = await tools.automation.create({name: "walk-at", trigger: {type: "at", at: "in 1 minute"}, action: {type: "prompt", prompt: "AUTOFIRE at ping"}}); return [c.id, a.id]'
turn S1 "$SID" "$CREATE" || setup_fail "turn S1 did not end"
CRON_ID=$(auto_id "$AID" walk-cron)
AT_ID=$(auto_id "$AID" walk-at)
sqlite3 -readonly -json "$HDB" "select * from automation" > "$OUT/S1-automation.json" 2>&1
DETAIL="session $AID; cron ${CRON_ID:-none}, at ${AT_ID:-none}; stopReason=$(stop_reason S1); rows of the session: $(auto_count "$AID")"
check S1 "OpenCode's store has the cron and the at automation, with the session's id" \
  '[[ "$CRON_ID" == aut_* && "$AT_ID" == aut_* ]] && [ "$(auto_count "$AID")" = 2 ]'

# S2
wait_for '[[ "$(sched_count "$SID")" -ge 2 ]]' 10 > /dev/null
sched_json "$SID" > "$OUT/S2-schedules.json"
sched_lines "$SID" > "$OUT/S2-schedules.txt"
S2_LIVENESS=$(row_field "$SID" liveness)
DETAIL="listed: $(sched_count "$SID") ($(tr '\n' ';' < "$OUT/S2-schedules.txt")); liveness=$S2_LIVENESS"
check S2 "session.list schedules lists both, source opencode-automation, state active, cancellable" \
  '[ "$(sched_count "$SID")" = 2 ] && [ "$(grep -c " opencode-automation active cancellable=True " "$OUT/S2-schedules.txt")" = 2 ]'

# S3: a fire. The walk records who fired it; no fire is not faked.
say "S3: waiting up to ${FIRE_WAIT}s for an automation fire in $AID"
wait_for '[[ "$(fire_count "$AID")" -ge 1 ]]' "$FIRE_WAIT" > /dev/null
FIRES=$(fire_count "$AID")
sqlite3 -readonly -json "$HDB" "select id, seq, time_created, data from session_message where session_id = '$AID' order by seq" > "$OUT/S3-messages.json" 2>&1
sqlite3 -readonly -header "$HDB" "select id, status, run_count, last_run_at, next_due_at, last_message_id, last_outcome from automation" > "$OUT/S3-automation.txt" 2>&1
for p in $(children "$DAEMON_PID"); do echo "$p $(argv_of "$p" | cut -c1-120)"; done > "$OUT/S3-daemon-children.txt"
S3_ACP=$(acp_of "$SID")
{ for p in $(instance_processes); do echo "$p $(argv_of "$p" | cut -c1-120)"; done; } > "$OUT/S3-instance-processes.txt"
if (( FIRES >= 1 )); then
  wait_for '[[ "$(fires_len "$SID" "$CRON_ID")" -ge 1 ]]' 10 > /dev/null
  sched_lines "$SID" > "$OUT/S3-schedules.txt"
  sched_json "$SID" > "$OUT/S3-schedules.json"
  OUTSIDE=0
  for p in $(instance_processes); do
    [[ "$p" == "$S3_ACP" ]] || descendants "$S3_ACP" | grep -qx "$p" || OUTSIDE=$((OUTSIDE + 1))
  done
  AFTER_TYPES=$(sqlite3 -readonly "$HDB" "select group_concat(type, ',') from (select type from session_message where session_id = '$AID' and seq > (select min(seq) from session_message where session_id = '$AID' and id like 'msg_aut_%') order by seq)")
  say "S3 fact: $FIRES synthetic fire message(s) in the session; OpenCode processes of the instance outside the driven acp (pid ${S3_ACP:-gone}) and its children: $OUTSIDE; session liveness: $(row_field "$SID" liveness); message types after the first fire: $AFTER_TYPES"
  DETAIL="$FIRES fire message(s); fired in hage's own acp: ${S3_ACP:-none}; listed: $(tr '\n' ';' < "$OUT/S3-schedules.txt")"
  check S3 "a fire arrived while only hage's OpenCode runs, and the listed cron row has a fires entry" \
    '[[ "$(fires_len "$SID" "$CRON_ID")" -ge 1 ]]'
  fire_turn() {
    sched_field "$SID" "$CRON_ID" fires | python3 -I -c '
import json, sys
ids = [f.get("hageTurnId") for f in json.load(sys.stdin) or [] if f.get("hageTurnId")]
print(ids[0] if ids else "")
'
  }
  # One 60 s sweep scans the store (the fire sends no ACP update), plus margin.
  wait_for '[[ -n "$(fire_turn)" ]]' 75 > /dev/null
  HTID=$(fire_turn)
  DETAIL="fires: $(sched_field "$SID" "$CRON_ID" fires | cut -c1-300)"
  check S3b "the listed fire has a hageTurnId" '[[ -n "$HTID" ]]'
  # The human turn's line carries another id and is older than the fire; only the fire's
  # own line, logged at or after the fire's time, passes.
  FIRE_MS=$(sqlite3 -readonly "$HDB" "select min(time_created) from session_message where session_id = '$AID' and id like 'msg_aut_%'")
  fire_ended() {
    [[ -n "$HTID" ]] || return 1
    python3 -I -c '
import re, sys, time
log, sid, htid, fire_ms = sys.argv[1:]
want = re.compile(r"turn\.ended (?:" + re.escape(sid) + ":)?" + re.escape(htid) + r"(?: |:)")
for line in open(log, errors="replace"):
    stamp = line[:23]
    if want.search(line) and time.mktime(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")) + int(stamp[20:23]) / 1000 >= int(fire_ms) / 1000:
        sys.exit(0)
sys.exit(1)
' "$HAGE_HOME_DIR/daemon.log" "$SID" "$HTID" "$FIRE_MS"
  }
  wait_for 'fire_ended' 15 > /dev/null
  DETAIL="turn ${HTID:-none} (fire at ${FIRE_MS:-?} ms); last turn.ended lines: $(grep -E "turn\.ended" "$HAGE_HOME_DIR/daemon.log" | tail -4 | cut -c1-110 | tr '\n' '|')"
  check S3c "the daemon log has turn.ended for the fire's turn, logged at or after the fire" 'fire_ended'
  # The conversation replay shows the fire as its own turn (#1141): its prompt, and a second
  # turn end after the human turn's.
  fire_watched() {
    "$VH" hage watch "$SID" --no-follow > "$OUT/S3-watch.txt" 2>&1
    grep -qF "▶ (scheduled) AUTOFIRE ping" "$OUT/S3-watch.txt" \
      && [[ "$(grep -c "turn ended" "$OUT/S3-watch.txt")" -eq 2 ]]
  }
  wait_for 'fire_watched' 15 > /dev/null
  # The creating prompt holds "AUTOFIRE ping" too; the fire's prompt is that text alone.
  WATCH_FIRE=$(grep "AUTOFIRE ping" "$OUT/S3-watch.txt" | grep -vc "tools.automation")
  WATCH_TURNS=$(grep -c "turn ended" "$OUT/S3-watch.txt")
  say "S3d fact: the conversation replay (hage watch --no-follow) has the fire's prompt in $WATCH_FIRE line(s); turn ends in it: $WATCH_TURNS (the human turn is 1)"
  DETAIL="fire prompt lines: $(grep -F "(scheduled)" "$OUT/S3-watch.txt" | cut -c1-80 | tr '\n' '|'); turn ends: $WATCH_TURNS"
  check S3d "the conversation replay shows the fire's prompt and two turn ends" 'fire_watched'
  if [[ -n "${HV_OCS_SHOT:-}" ]]; then
    mkdir -p "$HV_OCS_SHOT"
    timeout 90 node "$HERE/conversation_shot.mjs" "$PORT" "$SID" "$HV_ROOT/conv-profile" "$HV_OCS_SHOT/S3d" > "$OUT/S3d-shot.txt" 2>&1
    say "S3d page fact: the Conversation tab's fire cards (from scheduled): $(grep -c "(from scheduled)" "$HV_OCS_SHOT/S3d.rows.txt" 2>/dev/null || echo 0) (rows in $HV_OCS_SHOT/S3d.rows.txt)"
  fi
  # S3e (#1157): a prompt sent as soon as the next fire's turn ends, before a sweep tells
  # the fire. The replay shows that fire before the prompt, as the store has them.
  BEFORE=$(fire_count "$AID")
  fire_idle() {
    [[ "$(sqlite3 -readonly "$HDB" "select count(*) from session_message where session_id = '$AID' and type = 'idle' and seq > (select max(seq) from session_message where session_id = '$AID' and id like 'msg_aut_%')")" -ge 1 ]]
  }
  if wait_for '[[ "$(fire_count "$AID")" -gt "$BEFORE" ]]' 75 > /dev/null \
    && wait_for 'fire_idle' 30 > /dev/null; then
    FIRES_BEFORE=$(fire_count "$AID")
    turn S3e "$SID" "S3e after the fire"
    fire_first() {
      "$VH" hage watch "$SID" --no-follow > "$OUT/S3e-watch.txt" 2>&1
      python3 -I -c '
import sys
lines = open(sys.argv[1], errors="replace").read().splitlines()
at = next((i for i, l in enumerate(lines) if "S3e after the fire" in l), None)
sys.exit(0 if at is not None and sum("(scheduled)" in l for l in lines[:at]) >= int(sys.argv[2]) else 1)
' "$OUT/S3e-watch.txt" "$FIRES_BEFORE"
    }
    wait_for 'fire_first' 15 > /dev/null
    DETAIL="fires in the store before the prompt: $FIRES_BEFORE; replay lines: $(grep -E "\(scheduled\)|S3e after the fire" "$OUT/S3e-watch.txt" | cut -c1-60 | tr '\n' '|')"
    check S3e "a fire that ended just before a prompt shows before the prompt's turn" 'fire_first'
  else
    skip S3e "no new fire with its idle message in 105s"
  fi
else
  say "S3 fact: NO automation fire arrived in ${FIRE_WAIT}s while only hage's OpenCode runs (acp ${S3_ACP:-gone}); S3 is skipped, not failed"
  echo "no fire in ${FIRE_WAIT}s; acp ${S3_ACP:-gone}" > "$OUT/S3-no-fire.txt"
  skip S3 "no automation fire in ${FIRE_WAIT}s"
fi

# Asks the agent to cancel one automation (name $3), answering its asks; sets ASK_RC.
ask_cancel() {
  local tag="$1" id="$2" name="$3"
  "$VH" hage schedule ask-cancel "$SID" "$id" > "$OUT/$tag-ask-cancel.txt" 2>&1
  ASK_RC=$?
  for _ in $(seq 1 $((WAIT * 2))); do
    [[ -z "$(auto_id "$AID" "$name")" ]] && break
    if [[ -n "$(pending_ask "$SID")" ]]; then
      read -r ASK _ <<< "$(pending_ask "$SID")"
      "$VH" hage allow "$ASK" >> "$OUT/$tag-allow.txt" 2>&1
    fi
    sleep 0.5
  done
  sleep 2
  sched_lines "$SID" > "$OUT/$tag-schedules.txt"
}

# S4: ask the agent to cancel the cron.
ask_cancel S4 "$CRON_ID" walk-cron
DETAIL="ask-cancel exit $ASK_RC: $(tr '\n' ' ' < "$OUT/S4-ask-cancel.txt" | cut -c1-200); store row: '$(auto_id "$AID" walk-cron)'; still listed: $(grep -c "^$CRON_ID " "$OUT/S4-schedules.txt")"
check S4 "hage schedule ask-cancel is accepted; the row leaves the store and the list" \
  '[ "$ASK_RC" = 0 ] && [[ -z "$(auto_id "$AID" walk-cron)" ]] && [ "$(grep -c "^$CRON_ID " "$OUT/S4-schedules.txt")" = 0 ]'

# P: an every row, a shell row and a paused row (#1111). Nothing here waits for a fire.
PCREATE='JS: const e = await tools.automation.create({name: "walk-every", trigger: {type: "every", every: "5 minutes"}, action: {type: "prompt", prompt: "AUTOFIRE every ping"}}); const s = await tools.automation.create({name: "walk-shell", trigger: {type: "every", every: "10 minutes"}, action: {type: "shell", command: "echo walk-shell"}}); const p = await tools.automation.create({name: "walk-paused", trigger: {type: "cron", cron: "0 3 1 1 *"}, action: {type: "prompt", prompt: "AUTOFIRE paused"}}); await tools.automation.pause({id: p.id}); return [e.id, s.id, p.id]'
turn P1 "$SID" "$PCREATE" || setup_fail "turn P1 did not end"
EVERY_ID=$(auto_id "$AID" walk-every)
SHELL_ID=$(auto_id "$AID" walk-shell)
PAUSED_ID=$(auto_id "$AID" walk-paused)
sqlite3 -readonly -header "$HDB" "select id, name, status, trigger, action from automation where session_id = '$AID'" > "$OUT/P1-automation.txt" 2>&1
PAUSED_STATUS=$(sqlite3 -readonly "$HDB" "select status from automation where id = '$PAUSED_ID'" 2>/dev/null)
DETAIL="every ${EVERY_ID:-none}, shell ${SHELL_ID:-none}, paused ${PAUSED_ID:-none} (status ${PAUSED_STATUS:-none})"
check P1 "OpenCode's store has an every row, a shell row and a paused row" \
  '[[ "$EVERY_ID" == aut_* && "$SHELL_ID" == aut_* && "$PAUSED_ID" == aut_* && "$PAUSED_STATUS" == paused ]]'

wait_for '[[ "$(sched_count "$SID")" -ge 4 ]]' 10 > /dev/null
sched_json "$SID" > "$OUT/P2-schedules.json"
EVERY_FACTS=$(sched_pick "$SID" "$EVERY_ID" every periodSeconds)
SHELL_FACTS=$(sched_pick "$SID" "$SHELL_ID" every command)
DETAIL="every row: $EVERY_FACTS; shell row: $SHELL_FACTS"
check P2 "the listed every row has every and periodSeconds, the listed shell row has command" \
  '[[ "$EVERY_FACTS" == *\"5\ minutes\"* && "$EVERY_FACTS" == *periodSeconds=300* && "$SHELL_FACTS" == *command=\"echo\ walk-shell\"* ]]'
PAUSED_FACTS=$(sched_pick "$SID" "$PAUSED_ID" state cancellable nextFireAt)
DETAIL="paused row: $PAUSED_FACTS"
check P3 "the paused automation lists with state paused, no next fire, and can be cancelled" \
  '[[ "$PAUSED_FACTS" == *state=\"paused\"* && "$PAUSED_FACTS" == *cancellable=true* && "$PAUSED_FACTS" == *nextFireAt=null* ]]'
shoot schedules

ask_cancel P4 "$PAUSED_ID" walk-paused
DETAIL="ask-cancel exit $ASK_RC: $(tr '\n' ' ' < "$OUT/P4-ask-cancel.txt" | cut -c1-200); store row: '$(auto_id "$AID" walk-paused)'; still listed: $(grep -c "^$PAUSED_ID " "$OUT/P4-schedules.txt")"
check P4 "hage schedule ask-cancel of the paused automation is accepted; the row leaves the store and the list" \
  '[ "$ASK_RC" = 0 ] && [[ -z "$(auto_id "$AID" walk-paused)" ]] && [ "$(grep -c "^$PAUSED_ID " "$OUT/P4-schedules.txt")" = 0 ]'
# S5: a fork does not carry the automation.
FORKJS='JS: const f = await tools.automation.create({name: "walk-fork", trigger: {type: "cron", cron: "0 * * * *"}, action: {type: "prompt", prompt: "AUTOFIRE fork ping"}}); return f.id'
turn S5a "$SID" "$FORKJS" || setup_fail "turn S5a did not end"
wait_for '[[ "$(sched_ids "$SID" | grep -c .)" -ge 1 ]]' 10 > /dev/null
PARENT_LISTED=$(sched_count "$SID")
BEFORE=$(auto_count)
FORK_OUT=$("$VH" hage new --parent "$SID" --start fork --name ocs-fork 2>&1)
echo "$FORK_OUT" > "$OUT/S5-fork.txt"
FID=$(echo "$FORK_OUT" | tail -1)
if [[ "$FID" != s_* ]]; then
  say "S5: fork not possible in vh: $FORK_OUT"
  skip S5 "fork: hage new --start fork failed: $(echo "$FORK_OUT" | tr '\n' ' ' | cut -c1-200)"
else
  SESSIONS+=("$FID")
  turn S5b "$FID" "after fork" || setup_fail "the turn of the fork did not end"
  FAID=$(row_field "$FID" agentSessionId)
  sched_json "$FID" > "$OUT/S5-fork-schedules.json"
  sched_json "$SID" > "$OUT/S5-parent-schedules.json"
  sqlite3 -readonly -header "$HDB" "select id, session_id, name from automation" > "$OUT/S5-automation.txt" 2>&1
  DETAIL="fork $FAID of $AID; parent listed $PARENT_LISTED, fork listed $(sched_count "$FID"); automation rows before the fork $BEFORE, after $(auto_count), of the fork: $(auto_count "$FAID")"
  check S5 "the fork lists no schedule, and the automation table has no copy for it" \
    '[ "$PARENT_LISTED" -ge 1 ] && [ "$(sched_count "$FID")" = 0 ] && [ "$(auto_count)" = "$BEFORE" ] && [ "$(auto_count "$FAID")" = 0 ]'
fi

for s in "${SESSIONS[@]}"; do "$VH" hage stop "$s" > /dev/null 2>&1; done
wait_for '[[ -z "$(instance_processes)" ]]' "$WAIT"
DETAIL="left: $(instance_processes | tr '\n' ' ')"
check END "after the stops, no OpenCode process of the instance is left" \
  '[[ -z "$(instance_processes)" ]]'

echo "TALLY: $PASSES PASS, $FAILS FAIL, $SKIPS SKIP"
if (( FAILS == 0 && SKIPS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
(( FAILS == 0 )) && { echo "DONE CHECK: INCOMPLETE ($SKIPS skipped)"; exit 1; }
echo "DONE CHECK: FAIL ($FAILS)"
exit 1
