#!/usr/bin/env bash
# The #1013 done check: does hage create and drive OpenCode sessions over `opencode acp`, with a real
# OpenCode in an isolated vh instance and a scripted local model? See ../features/opencode.md.
#
# usage: opencode_driven.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OCD_WAIT (s, default 40) for every condition. Exit 0 only on
#   "DONE CHECK: PASS"; 1 on a failed check; 2 when the walk could not be set up, or when a process
#   of the instance is left over at the end.
#
# hage runs `opencode acp` itself, so the daemon of the instance finds the binary on its PATH and
# gives it hage's own four XDG folders in the instance's hage home. The model is
# opencode_fakemodel.py, a provider in hage's OpenCode config folder. The script stops only the
# pids it recorded and never signals another process of the instance: it reports it as left over.
set -uo pipefail

usage() { sed -n '5,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
WAIT="${HV_OCD_WAIT:-40}"

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
FAKEMODEL="$HERE/opencode_fakemodel.py"
SETMODE="$HERE/opencode_set_mode.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-driven"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HAGE_HOME_DIR/opencode"
HDB="$OCH/data/opencode/opencode.db"
UDB="$HV_ROOT/home/.local/share/opencode/opencode.db"
PROJ="$HV_ROOT/work/proj"
FMLOG="$HV_ROOT/oc-fakemodel.jsonl"
mkdir -p "$PROJ" "$OCH/config/opencode"
chmod 700 "$OCH" "$OCH/config"
FAKEMODEL_PID="" PROMPT_PIDS=() SESSIONS=()
FAILS=0 LEFT_OVER=0 DETAIL=""

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }

# Polls `$1` (a command) every 0.5 s until it succeeds or $2 seconds pass.
wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

# One PASS or FAIL line: check <id> <label> <condition>; the condition is evaluated here, and
# DETAIL (set before the call) is printed with the line.
check() {
  local id="$1" label="$2" cond="$3"
  if eval "$cond"; then
    echo "PASS $id $label${DETAIL:+; $DETAIL}"
  else
    echo "FAIL $id $label${DETAIL:+; $DETAIL}"
    FAILS=$((FAILS + 1))
  fi
  DETAIL=""
}

# One field of a session's `hage ls --json` row; a string prints raw, anything else as JSON.
row_field() {
  "$VH" hage ls --all --temp --json 2>/dev/null | python3 -I -c '
import json, sys
rows = [r for r in json.load(sys.stdin)["sessions"] if r.get("sessionId") == sys.argv[1]]
v = rows[0].get(sys.argv[2]) if rows else None
print(v if isinstance(v, str) else json.dumps(v))
' "$1" "$2"
}

# "<askId> <tool name> <kinds, comma-separated>" of the first pending ask of session $1.
pending_ask() {
  "$VH" hage pending --json 2>/dev/null | python3 -I -c '
import json, sys
for a in json.load(sys.stdin).get("asks", []):
    if a.get("sessionId") == sys.argv[1]:
        print(a["askId"], a.get("name"), ",".join(a.get("kinds") or []))
        break
' "$1"
}

# The scripted model's log: count, the last request's model or offered tools, whether the user
# messages of the last (or any) request hold a text, and the last decision's text.
fm() {
  python3 -I - "$FMLOG" "$@" <<'PY'
import json, sys
path, op, *args = sys.argv[1:]
rows = [json.loads(line) for line in open(path) if line.strip()]
last = rows[-1] if rows else {}
if op == "count":
    print(len(rows))
elif op == "model":
    print(last.get("model"))
elif op == "last_users_has":
    print("yes" if any(args[0] in u for u in last.get("users", [])) else "no")
elif op == "any_users_has":
    print("yes" if any(args[0] in u for r in rows for u in r.get("users", [])) else "no")
elif op == "last_users_with":
    print("\n".join(u for u in last.get("users", []) if args[0] in u))
elif op == "decision_text":
    print(last.get("decision", ["", ""])[1])
PY
}

# Starts `hage prompt` in the background: bg_prompt <name> <session> <text>. It returns when the
# turn ends, and the output file then holds `stopReason=<reason>`.
bg_prompt() {
  : > "$OUT/$1-prompt.out"
  "$VH" hage prompt "$2" "$3" > "$OUT/$1-prompt.out" 2>&1 < /dev/null &
  PROMPT_PIDS+=($!)
}
prompt_ended() { grep -q 'stopReason=' "$OUT/$1-prompt.out"; }
stop_reason() { grep -o 'stopReason=[a-z_]*' "$OUT/$1-prompt.out" | tail -1 | cut -d= -f2; }

# Waits for the pending ask of session $1 and sets ASK, ASK_TOOL and ASK_KINDS.
wait_ask() {
  local line end=$((SECONDS + WAIT))
  while [[ -z "$(line=$(pending_ask "$1"); echo "$line")" ]]; do
    (( SECONDS >= end )) && return 1
    sleep 0.5
  done
  read -r ASK ASK_TOOL ASK_KINDS <<< "$(pending_ask "$1")"
}

# The store row of a session in hage's store: busy or idle, and the row's times.
store_state() {
  sqlite3 -readonly "$HDB" "select case when time_busy is not null and time_busy > coalesce(time_idle, -1)
    then 'busy' else 'idle' end from session_v2 where id = '$1'" 2>/dev/null || true
}
store_row() {
  sqlite3 -readonly -header "$HDB" "select id, agent, model, fork_session_id, time_busy, time_idle, time_suspended, idle_outcome
    from session_v2 where id = '$1'" 2>/dev/null
}
store_value() { sqlite3 -readonly "$HDB" "select $2 from session_v2 where id = '$1'" 2>/dev/null; }

# The `opencode acp` process that hage started for hage session $1: a child of the instance daemon
# whose environment holds HAGE_SESSION_ID=$1 (its environment is never printed).
acp_of() {
  local p
  for p in $(children "$DAEMON_PID"); do
    [[ "$(argv_of "$p")" == *"opencode acp" ]] || continue
    ps eww -ww -p "$p" -o command= 2>/dev/null | tr ' ' '\n' | grep -qx "HAGE_SESSION_ID=$1" && { echo "$p"; return; }
  done
}
env_has() { ps eww -ww -p "$1" -o command= 2>/dev/null | tr ' ' '\n' | grep -qx -- "$2"; }
env_mentions() { ps eww -ww -p "$1" -o command= 2>/dev/null | grep -c -- "$2"; }

tree_has_command() {
  local p
  for p in $(descendants "$1"); do [[ "$(argv_of "$p")" == "$2" ]] && return 0; done
  return 1
}

TREE=()
record_tree() {
  local p
  TREE=()
  for p in $(descendants "$1") "$1"; do TREE+=("$p|$(started "$p")"); done
}
tree_left() {
  local entry p left=0
  for entry in ${TREE[@]+"${TREE[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && left=$((left + 1))
  done
  echo "$left"
}

# Every process whose environment holds the instance's OpenCode data folder: the acp processes and
# what they started. Only the pids print.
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
  # OpenCode's own log, without any line that names a password.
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
# The daemon finds the same binary on its PATH.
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
      "models": {"scripted": {"name": "Scripted"}, "scripted2": {"name": "Scripted Two"}}
    }
  }
}
JSON
say "scripted model: pid $FAKEMODEL_PID, port $MODEL_PORT; hage's OpenCode folders: $OCH"

# --- A: a created session --------------------------------------------------------------------
NEW_OUT=$("$VH" hage new --agent opencode --cwd "$PROJ" --mode default --model hvfake/scripted --name ocd 2>&1)
NEW_RC=$?
echo "$NEW_OUT" > "$OUT/A-new.txt"
SID=$(echo "$NEW_OUT" | tail -1)
[[ $NEW_RC == 0 && "$SID" == s_* ]] || setup_fail "hage new failed ($NEW_RC): $NEW_OUT"
SESSIONS+=("$SID")
AID=$(row_field "$SID" agentSessionId)
ACP=$(acp_of "$SID")
say "A: hage session $SID, OpenCode session $AID, acp pid ${ACP:-none}"
"$VH" hage ls --all --temp --json > "$OUT/A-ls.json" 2>&1
DETAIL="origin=$(row_field "$SID" origin) runsIn=$(row_field "$SID" runsIn) mode=$(row_field "$SID" mode) liveness=$(row_field "$SID" liveness)"
check A1 "hage new --agent opencode --mode default starts a created session" \
  '[ "$(row_field "$SID" origin)" = created ] && [ "$(row_field "$SID" agent)" = opencode ] && [[ "$AID" == ses_* ]]'
DETAIL="transcript=$(row_field "$SID" transcript); rows in hage's store: $(store_value "$AID" 'count(*)'); user's store file exists: $([[ -e "$UDB" ]] && echo yes || echo no)"
check A2 "its path is in hage's store, not the user's" \
  '[ "$(row_field "$SID" transcript)" = "$HDB/$AID" ] && [ "$(store_value "$AID" "count(*)")" = 1 ] && [[ ! -e "$UDB" ]]'
DETAIL="XDG_DATA_HOME set: $(env_has "${ACP:-0}" "XDG_DATA_HOME=$OCH/data" && echo yes || echo no); policy in OPENCODE_CONFIG_CONTENT: $(env_mentions "${ACP:-0}" 'experimental.tool.auto') match(es)"
check A3 "the acp process runs in hage's folders with the gate policy in its content config" \
  'env_has "${ACP:-0}" "XDG_DATA_HOME=$OCH/data" && [[ "$(env_mentions "${ACP:-0}" "experimental.tool.auto")" -ge 1 ]]'

# --- B: an ask with Allow and Deny only; Allow runs the command -------------------------------------
bg_prompt B "$SID" "RUN:touch $PROJ/b-allowed.txt"
wait_ask "$SID" || setup_fail "turn B made no ask"
"$VH" hage pending --json > "$OUT/B-pending.json" 2>&1
DETAIL="tool=$ASK_TOOL kinds=$ASK_KINDS"
check B1 "a shell command opens an ask that offers only Allow and Deny" \
  '[ "$ASK_TOOL" = shell ] && [ "$ASK_KINDS" = allow_once,reject_once ]'
"$VH" hage allow "$ASK" > "$OUT/B-allow.txt" 2>&1
wait_for 'prompt_ended B' "$WAIT" || setup_fail "turn B did not end"
DETAIL="stopReason=$(stop_reason B); file exists: $([[ -e "$PROJ/b-allowed.txt" ]] && echo yes || echo no)"
check B2 "Allow runs the command and the turn ends end_turn" \
  '[ "$(stop_reason B)" = end_turn ] && [[ -e "$PROJ/b-allowed.txt" ]]'

# --- C: a Deny ends the turn and the command does not run --------------------------------------
REQUESTS_C=$(fm count)
bg_prompt C "$SID" "RUN:touch $PROJ/c-denied.txt"
wait_ask "$SID" || setup_fail "turn C made no ask"
"$VH" hage deny "$ASK" > "$OUT/C-deny.txt" 2>&1
wait_for 'prompt_ended C' "$WAIT" || setup_fail "turn C did not end"
sleep 3
DETAIL="stopReason=$(stop_reason C); file exists: $([[ -e "$PROJ/c-denied.txt" ]] && echo yes || echo no); model requests after the deny: $(( $(fm count) - REQUESTS_C - 1 ))"
check C1 "Deny ends the turn, the command does not run, and the model is not called again" \
  '[ "$(stop_reason C)" = cancelled ] && [[ ! -e "$PROJ/c-denied.txt" ]] && [ "$(fm count)" = $((REQUESTS_C + 1)) ]'

# --- D: a prompt during a turn is steered, and a cancel ends the turn -------------------------------
bg_prompt D "$SID" "RUN:sleep 12"
wait_ask "$SID" || setup_fail "turn D made no ask"
"$VH" hage allow "$ASK" > /dev/null 2>&1
wait_for 'tree_has_command "$(acp_of "$SID")" "sleep 12"' "$WAIT" || setup_fail "turn D never ran its command"
"$VH" hage prompt "$SID" "STEER-D now" > "$OUT/D-steer.txt" 2>&1
wait_for 'prompt_ended D' "$WAIT" || setup_fail "turn D did not end"
DETAIL="steer output: $(tr '\n' ' ' < "$OUT/D-steer.txt"); first prompt stopReason=$(stop_reason D); model saw the steer: $(fm any_users_has 'STEER-D now')"
check D1 "a prompt during a turn is steered into it, reaches the model, and the turn ends end_turn" \
  'grep -q steered "$OUT/D-steer.txt" && [ "$(fm any_users_has "STEER-D now")" = yes ] && [ "$(stop_reason D)" = end_turn ]'
bg_prompt D2 "$SID" "RUN:sleep 40"
wait_ask "$SID" || setup_fail "turn D2 made no ask"
"$VH" hage allow "$ASK" > /dev/null 2>&1
wait_for '[[ "$(store_state "$AID")" == busy ]]' "$WAIT" || setup_fail "turn D2 never made the row busy"
"$VH" hage cancel "$SID" > "$OUT/D-cancel.txt" 2>&1
wait_for 'prompt_ended D2' "$WAIT" || setup_fail "turn D2 did not end after the cancel"
wait_for '[[ "$(store_state "$AID")" == idle ]]' "$WAIT"
DETAIL="cancel output: $(tr '\n' ' ' < "$OUT/D-cancel.txt"); stopReason=$(stop_reason D2); store row: $(store_state "$AID")"
check D2 "a cancel during a turn ends it cancelled and leaves the store row idle" \
  '[ "$(stop_reason D2)" = cancelled ] && [ "$(store_state "$AID")" = idle ]'

# --- E: a stop during a turn leaves the row idle and no process of the session --------------------
bg_prompt E "$SID" "RUN:sleep 40"
wait_ask "$SID" || setup_fail "turn E made no ask"
"$VH" hage allow "$ASK" > /dev/null 2>&1
wait_for '[[ "$(store_state "$AID")" == busy ]]' "$WAIT" || setup_fail "turn E never made the row busy"
ACP=$(acp_of "$SID")
wait_for '[[ "$(descendants "$ACP" | wc -l | tr -d " ")" -ge 3 ]]' "$WAIT" || setup_fail "the acp tree has no pty daemon and no command"
record_tree "$ACP"
RECORDED+=("${TREE[@]}")
ps -ww -o pid=,ppid=,lstart=,command= -p "$(printf '%s\n' "${TREE[@]}" | cut -d'|' -f1 | paste -sd, -)" | cut -c1-220 > "$OUT/E-processes.txt"
DETAIL="${#TREE[@]} processes under acp $ACP before the stop; processes.json names it: $(grep -c "\"pid\": $ACP," "$OCH/processes.json")"
check E1 "while the acp runs, hage records its processes (server, pty daemon, command)" \
  '[ "${#TREE[@]}" -ge 4 ] && [ "$(grep -c "\"pid\": $ACP," "$OCH/processes.json")" -ge 1 ]'
"$VH" hage stop "$SID" > "$OUT/E-stop.txt" 2>&1
wait_for 'prompt_ended E' "$WAIT"
wait_for '[[ "$(tree_left)" == 0 ]]' "$WAIT"
store_row "$AID" > "$OUT/E-store-row.txt"
DETAIL="row: $(store_state "$AID"), time_idle set: $([[ -n "$(store_value "$AID" time_idle)" ]] && echo yes || echo no), time_suspended: '$(store_value "$AID" time_suspended)'; processes left: $(tree_left)"
check E2 "a stop during a turn leaves the store row idle (time_idle set, time_suspended empty)" \
  '[ "$(store_state "$AID")" = idle ] && [[ -n "$(store_value "$AID" time_idle)" ]] && [[ -z "$(store_value "$AID" time_suspended)" ]]'
check E3 "no process of the session is left (checked by pid and start time), and its record is gone" \
  '[ "$(tree_left)" = 0 ] && [ "$(grep -c "\"pid\": $ACP," "$OCH/processes.json")" = 0 ]'

# --- F: resume in a new process continues the session; a fork is a new session ---------------------
OLD_ACP=$ACP
"$VH" hage resume "$SID" > "$OUT/F-resume.txt" 2>&1
ACP=$(acp_of "$SID")
bg_prompt F "$SID" "after resume F"
wait_for 'prompt_ended F' "$WAIT" || setup_fail "the turn after the resume did not end"
DETAIL="new acp ${ACP:-none} (old $OLD_ACP); same OpenCode session: $([[ "$(row_field "$SID" agentSessionId)" == "$AID" ]] && echo yes || echo no); stopReason=$(stop_reason F); the model saw the first turn: $(fm last_users_has "$PROJ/b-allowed.txt"); a <system-update> message in the conversation: $(fm any_users_has "<system-update>")"
check F1 "a resume in a new process continues the same session and its conversation, and adds no <system-update> message" \
  '[[ -n "$ACP" && "$ACP" != "$OLD_ACP" ]] && [ "$(row_field "$SID" agentSessionId)" = "$AID" ] && [ "$(stop_reason F)" = end_turn ] && [ "$(fm last_users_has "$PROJ/b-allowed.txt")" = yes ] && [ "$(fm any_users_has "<system-update>")" = no ]'
FORK_OUT=$("$VH" hage new --parent "$SID" --start fork --name ocd-fork 2>&1)
echo "$FORK_OUT" > "$OUT/F-fork.txt"
FID=$(echo "$FORK_OUT" | tail -1)
[[ "$FID" == s_* ]] || setup_fail "hage new --start fork failed: $FORK_OUT"
SESSIONS+=("$FID")
FAID=$(row_field "$FID" agentSessionId)
bg_prompt Ffork "$FID" "after fork F"
wait_for 'prompt_ended Ffork' "$WAIT" || setup_fail "the turn of the fork did not end"
store_row "$FAID" > "$OUT/F-fork-store-row.txt"
fm last_users_with "<system-update>" > "$OUT/F-fork-system-update.txt"
DETAIL="fork $FAID of $AID; fork_session_id=$(store_value "$FAID" fork_session_id); stopReason=$(stop_reason Ffork); the model saw the parent's turn: $(fm last_users_has "$PROJ/b-allowed.txt"); observed, not checked: a <system-update> message in the fork's first request: $(fm last_users_has "<system-update>") (F-fork-system-update.txt)"
check F2 "a fork is a new session with fork_session_id set, and it continues the parent's conversation" \
  '[[ "$FAID" == ses_* && "$FAID" != "$AID" ]] && [ "$(store_value "$FAID" fork_session_id)" = "$AID" ] && [ "$(stop_reason Ffork)" = end_turn ] && [ "$(fm last_users_has "$PROJ/b-allowed.txt")" = yes ]'

# --- G: a model change and a mode change reach the session -------------------------------------------
"$VH" hage config "$SID" --model hvfake/scripted2 > "$OUT/G-config.txt" 2>&1
bg_prompt G1 "$SID" "after the model change G"
wait_for 'prompt_ended G1' "$WAIT" || setup_fail "the turn after the model change did not end"
DETAIL="config output: $(tr '\n' ' ' < "$OUT/G-config.txt"); the model asked for: $(fm model)"
check G1 "a model change reaches the next turn (the request names the new model)" \
  '[ "$(fm model)" = scripted2 ]'
python3 -I "$SETMODE" "$VH" "$SID" plan > "$OUT/G-set-mode.txt" 2>&1
bg_prompt G2 "$SID" "after the mode change G"
wait_for 'prompt_ended G2' "$WAIT" || setup_fail "the turn after the mode change did not end"
DETAIL="set mode: $(tr '\n' ' ' < "$OUT/G-set-mode.txt"); hage mode=$(row_field "$SID" mode); OpenCode agent in the store: $(store_value "$AID" agent)"
check G2 "a mode change to plan (default to plan, through hage acp-proxy) reaches OpenCode's agent" \
  'grep -q "^ok plan" "$OUT/G-set-mode.txt" && [ "$(row_field "$SID" mode)" = plan ] && [ "$(store_value "$AID" agent)" = plan ]'

# --- H: the question tool becomes a Question ask, and the answer reaches the model ----------------------
QOUT=$("$VH" hage new --agent opencode --cwd "$PROJ" --mode default --model hvfake/scripted --name ocd-q 2>&1)
QID=$(echo "$QOUT" | tail -1)
[[ "$QID" == s_* ]] || setup_fail "hage new for step H failed: $QOUT"
SESSIONS+=("$QID")
bg_prompt H "$QID" "ASK: pick a color"
wait_ask "$QID" || setup_fail "turn H made no ask"
"$VH" hage show "$ASK" > "$OUT/H-show.txt" 2>&1
"$VH" hage pending --json > "$OUT/H-pending.json" 2>&1
DETAIL="tool=$ASK_TOOL kinds=$ASK_KINDS"
check H1 "the question tool is a Question ask (answer, reject) with no permission ask before it" \
  '[ "$ASK_TOOL" = question ] && [ "$ASK_KINDS" = answer,reject_once ] && grep -q Blue "$OUT/H-show.txt"'
"$VH" hage answer "$ASK" 1=Blue > "$OUT/H-answer.txt" 2>&1
wait_for 'prompt_ended H' "$WAIT" || setup_fail "turn H did not end after the answer"
DETAIL="stopReason=$(stop_reason H); the model's next text: $(fm decision_text | cut -c1-160)"
check H2 "the answer reaches the model and the turn ends end_turn" \
  '[ "$(stop_reason H)" = end_turn ] && [[ "$(fm decision_text)" == *\"Blue\"* ]]'

# --- the end: stop every session; no OpenCode process of the instance is left ------------------------
for s in "${SESSIONS[@]}"; do "$VH" hage stop "$s" > /dev/null 2>&1; done
wait_for '[[ -z "$(instance_processes)" ]]' "$WAIT"
DETAIL="left: $(instance_processes | tr '\n' ' ')"
check END "after the stops, no OpenCode process of the instance is left" \
  '[[ -z "$(instance_processes)" ]]'

if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1
