#!/usr/bin/env bash
# The #1011, #1073 and #1095 done check: does hage tell which OpenCode sessions are live, with a real
# OpenCode in an isolated vh instance and a scripted local model? See ../features/opencode.md.
#
# usage: opencode_liveness.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OC_LIVE_WAIT (s, default 15) for a live state, HV_OC_WAIT (s, default 40)
#   for every other condition. Exit 0 only on "DONE CHECK: PASS"; 1 on a failed check; 2 when the
#   walk could not be set up, or when a process of the instance is left over at the end.
#
# The OpenCode processes get the instance HOME and XDG folders, so the store is the one the vh
# daemon reads, the shell tool reads no real ~/.zshenv, and `opencode run` joins only the scratch
# service (its own port, never 49374). The model is opencode_fakemodel.py. The script stops only the
# pids it recorded (with the descendants it saw) and never signals another process of the instance:
# it reports it as left over.
set -uo pipefail

usage() { sed -n '5,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
LIVE_WAIT="${HV_OC_LIVE_WAIT:-15}"
WAIT="${HV_OC_WAIT:-40}"

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
FAKEMODEL="$HERE/opencode_fakemodel.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HV_ROOT/home"
WORK="$HV_ROOT/work/opencode"
DB="$OCH/.local/share/opencode/opencode.db"
mkdir -p "$OCH/.config/opencode" "$OCH/.local/share" "$OCH/.local/state" "$OCH/.cache" "$WORK"
OC_ENV=(env -i PATH="$(dirname "$OC"):/usr/bin:/bin:/usr/sbin:/sbin" HOME="$OCH"
  XDG_CONFIG_HOME="$OCH/.config" XDG_DATA_HOME="$OCH/.local/share"
  XDG_STATE_HOME="$OCH/.local/state" XDG_CACHE_HOME="$OCH/.cache"
  OPENCODE_DISABLE_AUTOUPDATE=1 TMPDIR="$HV_ROOT/tmp" LANG=en_US.UTF-8 TERM=dumb)
FAKEMODEL_PID="" SERVICE_STARTED="" SERVICE_PID="" SERVICE_ID=""
RUN_A="" RUN_B="" RUN_D="" RUN_E="" RUN_F="" RUN_F2="" RUN_G=""
FAILS=0 LEFT_OVER=0

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
oc() { local t="$1"; shift; (cd "$WORK" && "${OC_ENV[@]}" timeout "$t" "$OC" "$@"); }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
# A pid's start time and argv, recorded when it is found; kill9 signals it only while both are the same.
ident() { printf '%s|%s' "$(started "$1")" "$(argv_of "$1")"; }
kill9() {
  local pid="$1" was="$2" step="$3" now
  now=$(ident "$pid")
  [[ -n "$was" && "$now" == "$was" ]] || setup_fail "$step: pid $pid is not the process found before (was [$was], now [$now]); not signalled"
  say "$step: kill -9 $pid ($(argv_of "$pid"))"
  kill -9 "$pid"
}
# Shell tool calls and requests the scripted model has answered so far.
shell_calls() { local n; n=$(grep -c '"shell"' "$HV_ROOT/oc-fakemodel.jsonl" 2>/dev/null); echo "${n:-0}"; }
model_requests() { local n; n=$(wc -l < "$HV_ROOT/oc-fakemodel.jsonl" 2>/dev/null | tr -d ' '); echo "${n:-0}"; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }

# Polls `$1` (a command) every 0.5 s until it succeeds or $2 seconds pass.
wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

# OpenCode processes that hold the store open (a server), one pid per line.
store_writers() {
  local p
  for p in $(lsof -t "$DB" 2>/dev/null | sort -u); do
    argv_of "$p" | grep -q 'opencode' && echo "$p"
  done
}

# The store row of a session: busy, idle or missing.
store_state() {
  sqlite3 -readonly "$DB" "select case when time_busy is not null and time_busy > coalesce(time_idle, -1)
    then 'busy' else 'idle' end from session_v2 where id = '$1'" 2>/dev/null || true
}
store_row() {
  sqlite3 -readonly -header "$DB" "select id, time_busy, time_idle, time_suspended from session_v2 where id = '$1'"
}
# The newest busy top-level session that is none of the ids given.
newest_busy_session() {
  local id skip="''"
  for id in "$@"; do skip+=", '$id'"; done
  sqlite3 -readonly "$DB" "select id from session_v2 where parent_id is null and time_busy is not null
    and time_busy > coalesce(time_idle, -1) and id not in ($skip)
    order by time_created desc limit 1" 2>/dev/null || true
}

# The STATE column of the `hage ls --all` row whose NATIVE id is $2, from the ls text in file $1.
ls_state() {
  python3 - "$1" "$2" <<'PY'
import re, sys
for line in open(sys.argv[1]):
    m = re.search(re.escape(sys.argv[2]) + r"\s+opencode\s+(.*?)\s+gate=", line)
    if m:
        print(re.split(r"\s{2,}", m.group(1).strip().rsplit(None, 1)[0])[-1])
        break
else:
    print("(no row)")
PY
}

# One sweep, then the row's state. Sets STATE; saves the outputs as <step>-<n>.
sweep_and_read() {
  local step="$1" sid="$2" n="$3"
  "$VH" hage discover > "$OUT/$step-discover-$n.txt" 2>&1
  "$VH" hage ls --all > "$OUT/$step-ls-$n.txt" 2>&1
  STATE=$(ls_state "$OUT/$step-ls-$n.txt" "$sid")
  say "$step sweep $n: $(grep -e 'newly adopted' -e opencode "$OUT/$step-discover-$n.txt" | sed 's/^ *//' | paste -sd ';' -) | state: $STATE"
}

# The live opencode processes hage's scan would count that do not have this instance's HOME
# (other walks, the user's own): the scan counts machine-wide.
outside_opencode() {
  "$PY" - "$HV_ROOT" <<'PY'
import subprocess, sys
from hage import discovery
from hage.agent_api import ProcessHandle
from hage.extensions.opencode.processes import NAMES, OpencodeSignature
signature = OpencodeSignature(names=NAMES)
count = 0
for p in discovery.table() or []:
    if not signature.matches(ProcessHandle(pid=p.pid, argv=p.argv)):
        continue
    env = subprocess.run(["ps", "eww", "-ww", "-o", "command=", "-p", str(p.pid)], capture_output=True, text=True).stdout
    # An empty read: the process exited after table().
    count += bool(env.strip()) and f" HOME={sys.argv[1]}/" not in env
print(count)
PY
}

unmatched_check() {
  local id="$1" step="$2" file="$OUT/$1-discover.txt" said count outside after
  outside=$(outside_opencode)
  "$VH" hage discover > "$file" 2>&1
  after=$(outside_opencode)
  (( after > outside )) && outside=$after
  said=$(grep -i 'opencode process(es) could not be matched' "$file" | sed 's/^ *//')
  count=${said%% *}
  if (( ${count:-0} <= outside )); then
    echo "PASS $id $step: hage discover names no unmatched live opencode process of this instance (${count:-0} unmatched, $outside outside it)"
  else
    echo "FAIL $id $step: hage discover says \"$said\", with $outside outside this instance"
    FAILS=$((FAILS + 1))
  fi
}

held_pid() {
  "$VH" hage ls --all --json > "$OUT/held-ls.json" 2>/dev/null
  "$PY" - "$HAGE_HOME_DIR/daemon.sock" "$OUT/held-ls.json" "$1" <<'PY'
import json, socket, sys
ids = {r["sessionId"] for r in json.load(open(sys.argv[2]))["sessions"] if r.get("agentSessionId") == sys.argv[3]}
conn = socket.socket(socket.AF_UNIX)
conn.connect(sys.argv[1])
conn.sendall(b'{"jsonrpc": "2.0", "id": 1, "method": "hook.channels"}\n')
buffer = b""
while b"\n" not in buffer:
    buffer += conn.recv(65536)
held = json.loads(buffer.split(b"\n", 1)[0])["result"]["sessions"]
print(next((str(h["pid"]) for h in held if h["sessionId"] in ids), ""))
PY
}

# The row's live fields in `hage ls --all --json`, saved as <step>-ls.json.
row_fields() {
  "$VH" hage ls --all --json > "$OUT/$1-ls.json" 2>/dev/null
  python3 - "$OUT/$1-ls.json" "$2" <<'PY'
import json, sys
rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId") == sys.argv[2]]
r = rows[0] if rows else {}
print(", ".join(f"{k}={r.get(k)!r}" for k in ("live", "noTerminal", "liveness", "livenessReason")))
PY
}

# Sweeps until the row's state is what `want` asks (live: exactly "live, no terminal"; viewed:
# exactly "live", a live row with a client as its terminal; notlive: a row whose state does not
# start with "live"), or the wait ends. `hold` is a condition that must
# stay true while it polls (the turn still busy), so a slow sweep cannot pass on a later state.
check() {
  local id="$1" step="$2" sid="$3" want="$4" limit="$5" hold="${6:-true}" n=0 ok=0
  local end=$((SECONDS + limit))
  while :; do
    n=$((n + 1))
    sweep_and_read "$id" "$sid" "$n"
    case "$want" in
      live) [[ "$STATE" == "live, no terminal" ]] && ok=1 ;;
      viewed) [[ "$STATE" == live ]] && ok=1 ;;
      notlive) [[ "$STATE" != "(no row)" && "$STATE" != live* ]] && ok=1 ;;
    esac
    (( ok )) && break
    (( SECONDS >= end )) && break
    eval "$hold" || { say "$step: the hold condition ended: $hold"; break; }
    sleep 1
  done
  local fields label
  fields=$(row_fields "$id" "$sid")
  label="$step: $sid expected not live"
  [[ $want == live ]] && label="$step: $sid expected \"live, no terminal\""
  [[ $want == viewed ]] && label="$step: $sid expected \"live\" (its -s client is the terminal)"
  if (( ok )); then
    echo "PASS $id $label; hage ls state \"$STATE\" ($fields)"
  else
    echo "FAIL $id $label; hage ls state \"$STATE\" ($fields)"
    FAILS=$((FAILS + 1))
  fi
}

# The pid of an ended run can belong to another process by now; a child of this shell is still ours.
own_child() { [[ "$(ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ')" == "$$" ]]; }
RECORDED=()
# Start times are kept so a reused pid is never signalled.
record_tree() {
  local p
  for p in $(descendants "$1") "$1"; do RECORDED+=("$p|$(started "$p")"); done
}
stop_recorded() {
  local entry p
  for entry in ${RECORDED[@]+"${RECORDED[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && kill "-$1" "$p" 2>/dev/null
  done
  return 0
}

# Waits for the scratch service to hold the store; sets SERVICE_PID and SERVICE_ID.
find_service() {
  wait_for '[[ -n "$(store_writers)" ]]' "$WAIT" || setup_fail "$1: no OpenCode process holds $DB"
  SERVICE_PID=$(store_writers | head -1)
  argv_of "$SERVICE_PID" | grep -q 'serve --service' || setup_fail "$1: the store writer is not the service: $(argv_of "$SERVICE_PID")"
  SERVICE_ID=$(ident "$SERVICE_PID")
  record_tree "$SERVICE_PID"
}

instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/.local/share " | grep -v grep | awk '{print $1}'
}

cleanup() {
  local rc=$? p
  trap - EXIT
  say "cleanup"
  if [[ -n "$SERVICE_STARTED" ]]; then
    oc 30 service stop > "$OUT/service-stop.txt" 2>&1
    if [[ -n "$SERVICE_PID" ]] && alive "$SERVICE_PID" && [[ "$(ident "$SERVICE_PID")" == "$SERVICE_ID" ]]; then
      wait_for "! alive $SERVICE_PID" 10 || kill -TERM "$SERVICE_PID"
    fi
  fi
  for p in "$RUN_A" "$RUN_B" "$RUN_D" "$RUN_E" "$RUN_F" "$RUN_F2" "$RUN_G"; do
    [[ -n "$p" ]] && own_child "$p" && record_tree "$p"
  done
  stop_recorded TERM
  sleep 1
  stop_recorded KILL
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  cp "$OCH/.config/opencode/opencode.json" "$OUT/" 2>/dev/null
  # OpenCode's own log, without any line that names a password.
  grep -iv 'password' "$OCH/.local/share/opencode/log/opencode.log" > "$OUT/opencode.log" 2>/dev/null
  cp "$HV_ROOT"/oc-*.out "$HV_ROOT/oc-fakemodel.jsonl" "$OUT/" 2>/dev/null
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

python3 "$FAKEMODEL" "$HV_ROOT/oc-fakemodel.jsonl" > "$HV_ROOT/oc-fakemodel.port" 2> "$HV_ROOT/oc-fakemodel.out" &
FAKEMODEL_PID=$!
record_tree "$FAKEMODEL_PID"
wait_for "[[ -s '$HV_ROOT/oc-fakemodel.port' ]]" 10 || setup_fail "the scripted model did not start"
MODEL_PORT=$(head -1 "$HV_ROOT/oc-fakemodel.port")
cat > "$OCH/.config/opencode/opencode.json" <<JSON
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
say "scripted model: pid $FAKEMODEL_PID, port $MODEL_PORT"

# --- A: a turn in the shared service ---------------------------------------------------------
SERVICE_PORT=49374
while [[ "$SERVICE_PORT" == 49374 ]]; do
  SERVICE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
done
oc 30 service set port "$SERVICE_PORT" > "$OUT/service-set.txt" 2>&1 || setup_fail "service set port; see $OUT/service-set.txt"
[[ "$(oc 30 service get port 2>/dev/null | tr -d '[:space:]')" == "$SERVICE_PORT" ]] || setup_fail "service get port is not $SERVICE_PORT"
SERVICE_STARTED=1
oc 60 service start > "$OUT/service-start.txt" 2>&1 || setup_fail "service start; see $OUT/service-start.txt"
say "service start: $(cat "$OUT/service-start.txt")"
find_service A
say "store writer: $(ps -ww -o pid=,ppid=,command= -p "$SERVICE_PID")"

"${OC_ENV[@]}" timeout 120 "$OC" run --auto "RUN:sleep 25" > "$HV_ROOT/oc-a-run.out" 2>&1 < /dev/null &
RUN_A=$!
SID_A=""
wait_for 'SID_A=$(newest_busy_session); [[ -n "$SID_A" ]]' "$WAIT" || setup_fail "turn A never made a busy row"
wait_for 'grep -q "\"shell\"" "$HV_ROOT/oc-fakemodel.jsonl" 2>/dev/null' "$WAIT" || setup_fail "turn A never called the shell tool"
record_tree "$RUN_A"
record_tree "$SERVICE_PID"
say "A: session $SID_A busy; writers: $(store_writers | tr '\n' ' ')"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_A" -v s="$SERVICE_PID" '$1==a || $2==a || $1==s || $2==s'; } > "$OUT/A-processes.txt"
check A "shared service turn" "$SID_A" live "$LIVE_WAIT" '[[ "$(store_state "$SID_A")" == busy ]]'
[[ "$(store_state "$SID_A")" == busy ]] || setup_fail "turn A ended before the unmatched check"
unmatched_check A2 "a default-mode run client (no -s) during the service's turn"

# --- C: the same session after its turn ends cleanly ------------------------------------------
wait_for "! alive $RUN_A" 60 || setup_fail "turn A did not end"
wait "$RUN_A"; say "A: run client exited $?"
RUN_A=""
wait_for '[[ "$(store_state "$SID_A")" == idle ]]' "$WAIT" || setup_fail "session $SID_A did not go idle"
say "C: $(store_row "$SID_A" | tr '\n' ' ')"
check C "after a clean turn end" "$SID_A" notlive "$WAIT"

# --- F: the plugin names a private writer; the writer dies; the session goes on in the service ---
# The service runs on without a restart, so it has no plugin: a running server loads no plugin
# file added after its start. The `serve --stdio` of `run --standalone` starts now and loads it.
"$VH" hage hook install --agent opencode > "$OUT/install.txt" 2>&1 || setup_fail "hook install; see $OUT/install.txt"
say "F: $(tr '\n' ' ' < "$OUT/install.txt")"
SHELLS=$(shell_calls)
"${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "RUN:sleep 40" > "$HV_ROOT/oc-f-run.out" 2>&1 < /dev/null &
RUN_F=$!
SID_F=""
wait_for 'SID_F=$(newest_busy_session "$SID_A"); [[ -n "$SID_F" ]]' "$WAIT" || setup_fail "turn F never made a busy row"
wait_for '(( $(shell_calls) > SHELLS ))' "$WAIT" || setup_fail "turn F never called the shell tool"
CLIENT_F=$(children "$RUN_F" | head -1)
WRITER_F=$(for p in $(children "$CLIENT_F"); do argv_of "$p" | grep -q 'serve --stdio' && echo "$p"; done | head -1)
[[ -n "$WRITER_F" ]] || setup_fail "no serve --stdio under the run client $CLIENT_F"
WRITER_F_ID=$(ident "$WRITER_F")
grep -qx "$WRITER_F" <<< "$(store_writers)" || setup_fail "the private server $WRITER_F does not hold $DB"
grep -qx "$SERVICE_PID" <<< "$(store_writers)" || setup_fail "the service $SERVICE_PID does not hold $DB"
record_tree "$RUN_F"
say "F: session $SID_F busy; run client $CLIENT_F; writers: $(store_writers | tr '\n' ' ')(service $SERVICE_PID, private $WRITER_F)"
HELD_F=""
wait_for 'HELD_F=$(held_pid "$SID_F"); [[ -n "$HELD_F" ]]' "$WAIT"
if [[ "$HELD_F" == "$WRITER_F" ]]; then
  echo "PASS F1 the plugin in the private server holds $SID_F for its turn with the server pid $WRITER_F"
else
  echo "FAIL F1 the held plugin pid of $SID_F is \"$HELD_F\", not the private server $WRITER_F"
  FAILS=$((FAILS + 1))
fi
kill9 "$WRITER_F" "$WRITER_F_ID" F
wait_for "! alive $WRITER_F" 10 || setup_fail "the writer $WRITER_F did not end"
if wait_for "! alive $RUN_F" 20; then wait "$RUN_F"; say "F: run client exited $?"; RUN_F=""; fi
say "F: writers now: [$(store_writers | tr '\n' ' ')]; $(store_row "$SID_F" | tr '\n' ' ')"
grep -qx "$SERVICE_PID" <<< "$(store_writers)" || setup_fail "the service $SERVICE_PID no longer holds $DB"
[[ "$(store_state "$SID_F")" == busy ]] || setup_fail "$SID_F is not busy after the kill -9 of its writer"
check F2 "named private writer killed while the service holds the store" "$SID_F" notlive "$WAIT"

# A default-mode `run -s` joins the service, which has no plugin, so no hold names the service.
SHELLS=$(shell_calls)
"${OC_ENV[@]}" timeout 120 "$OC" run --auto -s "$SID_F" "RUN:sleep 30" > "$HV_ROOT/oc-f2-run.out" 2>&1 < /dev/null &
RUN_F2=$!
wait_for '(( $(shell_calls) > SHELLS )) || ! alive $RUN_F2' "$WAIT"
if (( $(shell_calls) > SHELLS )) && alive "$RUN_F2"; then
  record_tree "$RUN_F2"
  say "F: the service took the prompt into $SID_F; writers: $(store_writers | tr '\n' ' '); $(store_row "$SID_F" | tr '\n' ' ')"
  { ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_F2" -v s="$SERVICE_PID" '$1==a || $2==a || $1==s || $2==s'; } > "$OUT/F-processes.txt"
  check F3 "the session continued in the service without the plugin" "$SID_F" viewed "$LIVE_WAIT" \
    '[[ "$(store_state "$SID_F")" == busy ]] && alive $RUN_F2'
  wait_for "! alive $RUN_F2" 60 || setup_fail "the continued turn F did not end"
  wait "$RUN_F2"; say "F: continued run client exited $?"; RUN_F2=""
else
  echo "FAIL F3 the service ran no turn for the prompt into $SID_F; OpenCode said: $(tr '\n' ' ' < "$HV_ROOT/oc-f2-run.out")"
  FAILS=$((FAILS + 1))
  if wait_for "! alive $RUN_F2" 60; then wait "$RUN_F2"; say "F: continued run client exited $?"; RUN_F2=""; fi
fi
wait_for '[[ "$(store_state "$SID_F")" == idle ]]' "$WAIT" || say "F: $SID_F is still busy"
say "F: $(store_row "$SID_F" | tr '\n' ' ')"

# --- E: a turn in the service with hage's plugin: the plugin names the service (#1073) ---------
# A running server loads a new plugin file only at its next start.
oc 30 service stop > "$OUT/service-stop-e.txt" 2>&1
wait_for "! alive $SERVICE_PID" "$WAIT" || setup_fail "the scratch service $SERVICE_PID did not stop"
oc 60 service start > "$OUT/service-start-e.txt" 2>&1 || setup_fail "service start; see $OUT/service-start-e.txt"
find_service E
SHELLS=$(shell_calls)
"${OC_ENV[@]}" timeout 120 "$OC" run --auto "RUN:sleep 40" > "$HV_ROOT/oc-e-run.out" 2>&1 < /dev/null &
RUN_E=$!
SID_E=""
wait_for 'SID_E=$(newest_busy_session "$SID_A" "$SID_F"); [[ -n "$SID_E" ]]' "$WAIT" || setup_fail "turn E never made a busy row"
wait_for '(( $(shell_calls) > SHELLS ))' "$WAIT" || setup_fail "turn E never called the shell tool"
say "E: session $SID_E busy; writers: $(store_writers | tr '\n' ' ')(service $SERVICE_PID)"
check E1 "service turn with the plugin" "$SID_E" live "$LIVE_WAIT" '[[ "$(store_state "$SID_E")" == busy ]]'
HELD_E=""
wait_for 'HELD_E=$(held_pid "$SID_E"); [[ -n "$HELD_E" ]]' "$LIVE_WAIT"
if [[ "$HELD_E" == "$SERVICE_PID" ]]; then
  echo "PASS E2 the plugin in the service holds $SID_E for its turn with the service pid $SERVICE_PID"
else
  echo "FAIL E2 the held plugin pid of $SID_E is \"$HELD_E\", not the service $SERVICE_PID"
  FAILS=$((FAILS + 1))
fi
wait_for "! alive $RUN_E" 60 || setup_fail "turn E did not end"
wait "$RUN_E"; say "E: run client exited $?"; RUN_E=""
check E3 "after the service turn with the plugin ends" "$SID_E" notlive "$WAIT"

# --- G: the service with the plugin dies mid-turn; its next boot resumes the turn --------------
# A `CHILD:` prompt makes the scripted model count the tool results after that prompt, so the
# resumed turn goes on with the next steps (two more 4 s shell calls and a subagent). After a
# `RUN:` prompt it would answer the restart notice with plain text at once.
"${OC_ENV[@]}" timeout 120 "$OC" run --auto "CHILD: run the commands, then answer" > "$HV_ROOT/oc-g-run.out" 2>&1 < /dev/null &
RUN_G=$!
SID_G=""
wait_for 'SID_G=$(newest_busy_session "$SID_A" "$SID_F" "$SID_E"); [[ -n "$SID_G" ]]' "$WAIT" || setup_fail "turn G never made a busy row"
wait_for 'grep -q "child-fg1" "$HV_ROOT/oc-fakemodel.jsonl"' "$WAIT" || setup_fail "turn G never reached its first foreground shell call"
sleep 1
HELD_G=""
wait_for 'HELD_G=$(held_pid "$SID_G"); [[ "$HELD_G" == "$SERVICE_PID" ]]' "$LIVE_WAIT" || setup_fail "the plugin in the service $SERVICE_PID does not hold $SID_G (held \"$HELD_G\")"
record_tree "$SERVICE_PID"
record_tree "$RUN_G"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_G" -v s="$SERVICE_PID" '$1==a || $2==a || $1==s || $2==s'; } > "$OUT/G-processes.txt"
say "G: session $SID_G busy, held by the service $SERVICE_PID; $(store_row "$SID_G" | tr '\n' ' ')"
OLD_SERVICE=$SERVICE_PID
REQUESTS=$(model_requests)
kill9 "$SERVICE_PID" "$SERVICE_ID" G
wait_for "! alive $OLD_SERVICE" 10 || setup_fail "the service $OLD_SERVICE did not end"
if wait_for "! alive $RUN_G" 20; then wait "$RUN_G"; say "G: run client exited $?: $(tail -3 "$HV_ROOT/oc-g-run.out" | tr '\n' ' ')"; RUN_G=""; fi
if wait_for '[[ -n "$(store_writers)" ]]' 5; then
  say "G: a store writer came back with no start: $(store_writers | while read -r p; do argv_of "$p"; done | paste -sd ';' -)"
else
  say "G: no process holds the store 5 s after the kill; $(store_row "$SID_G" | tr '\n' ' ')"
fi
G_START=$(python3 -c 'import time; print(time.time())')
oc 60 service start > "$OUT/service-start-g.txt" 2>&1 || setup_fail "service start; see $OUT/service-start-g.txt"
find_service G
say "G: service start: $(cat "$OUT/service-start-g.txt"); new service $SERVICE_PID"
# One loop samples both while the resumed turn runs: the held pid (G1) and, once the new service
# asked the model and the row is busy, a sweep (G2).
since_start() { python3 -c "import time; print(f'{time.time() - $G_START:.1f}')"; }
G1_AT="" G2_OK=0 G2_FIELDS="" RESUMED=0 STATE="" n=0 end=$((SECONDS + WAIT))
while (( SECONDS < end )); do
  n=$((n + 1))
  HELD_G=$(held_pid "$SID_G")
  t=$(since_start)
  [[ -z "$G1_AT" && "$HELD_G" == "$SERVICE_PID" ]] && G1_AT=$t
  (( $(model_requests) > REQUESTS )) && RESUMED=1
  row=$(store_state "$SID_G")
  say "G: +${t}s after service start was called: held pid \"$HELD_G\", row $row, model asked: $RESUMED"
  if (( RESUMED && ! G2_OK )) && [[ "$row" == busy ]]; then
    sweep_and_read G2 "$SID_G" "$n"
    G2_FIELDS=$(row_fields G2 "$SID_G")
    [[ "$STATE" == "live, no terminal" && "$(store_state "$SID_G")" == busy ]] && G2_OK=1
  fi
  (( RESUMED )) && [[ "$row" == idle ]] && break
  sleep 0.5
done
if [[ -n "$G1_AT" ]]; then
  echo "MEASURED G1 the new service $SERVICE_PID holds $SID_G through the plugin ${G1_AT} s after service start was called"
else
  echo "MEASURED G1 the new service $SERVICE_PID never held $SID_G through the plugin in $n samples, up to the end of the resumed turn or ${WAIT}s"
fi
tail -n +"$((REQUESTS + 1))" "$HV_ROOT/oc-fakemodel.jsonl" > "$OUT/G-model-requests.jsonl"
say "G: model requests since the kill: $(python3 - "$OUT/G-model-requests.jsonl" "$G_START" <<'PY'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1])]
print("; ".join(f"+{r['t'] - float(sys.argv[2]):.1f}s {r['decision'][:2]}" for r in rows) or "none")
PY
)"
if (( G2_OK )); then
  echo "PASS G2 the resumed turn in the new service: $SID_G expected \"live, no terminal\"; hage ls state \"$STATE\" ($G2_FIELDS)"
elif (( RESUMED )); then
  echo "FAIL G2 the resumed turn in the new service: $SID_G expected \"live, no terminal\"; hage ls state \"$STATE\" ($G2_FIELDS)"
  FAILS=$((FAILS + 1))
else
  echo "FAIL G2 the new service sent no model request for $SID_G within ${WAIT}s; $(store_row "$SID_G" | tr '\n' ' ')"
  FAILS=$((FAILS + 1))
fi
wait_for '[[ "$(store_state "$SID_G")" == idle ]]' 60 || say "G: $SID_G is still busy"
record_tree "$SERVICE_PID"
say "G: $(store_row "$SID_G" | tr '\n' ' ')"

# --- D: with hage's plugin, a private writer killed while the service holds the store (#1073) ---
SHELLS=$(shell_calls)
"${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "RUN:sleep 40" > "$HV_ROOT/oc-d-run.out" 2>&1 < /dev/null &
RUN_D=$!
SID_D=""
wait_for 'SID_D=$(newest_busy_session "$SID_A" "$SID_F" "$SID_E" "$SID_G"); [[ -n "$SID_D" ]]' "$WAIT" || setup_fail "turn D never made a busy row"
wait_for '(( $(shell_calls) > SHELLS ))' "$WAIT" || setup_fail "turn D never called the shell tool"
CLIENT_D=$(children "$RUN_D" | head -1)
WRITER_D=$(for p in $(children "$CLIENT_D"); do argv_of "$p" | grep -q 'serve --stdio' && echo "$p"; done | head -1)
[[ -n "$WRITER_D" ]] || setup_fail "no serve --stdio under the run client $CLIENT_D"
WRITER_D_ID=$(ident "$WRITER_D")
grep -qx "$WRITER_D" <<< "$(store_writers)" || setup_fail "the private server $WRITER_D does not hold $DB"
grep -qx "$SERVICE_PID" <<< "$(store_writers)" || setup_fail "the service $SERVICE_PID does not hold $DB"
record_tree "$RUN_D"
say "D: session $SID_D busy; run client $CLIENT_D; writers: $(store_writers | tr '\n' ' ')(service $SERVICE_PID, private $WRITER_D)"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_D" -v c="$CLIENT_D" -v w="$WRITER_D" '$1==a || $2==a || $2==c || $2==w'; } > "$OUT/D-processes.txt"
HELD_D=""
wait_for 'HELD_D=$(held_pid "$SID_D"); [[ -n "$HELD_D" ]]' "$WAIT"
if [[ "$HELD_D" == "$WRITER_D" ]]; then
  echo "PASS D1 the plugin in the private server holds $SID_D for its turn with the server pid $WRITER_D"
else
  echo "FAIL D1 the held plugin pid of $SID_D is \"$HELD_D\", not the private server $WRITER_D"
  FAILS=$((FAILS + 1))
fi
check D2 "private writer turn beside the service" "$SID_D" live "$LIVE_WAIT" '[[ "$(store_state "$SID_D")" == busy ]]'
unmatched_check D3 "a run --standalone client (no -s) during its private server's turn"
kill9 "$WRITER_D" "$WRITER_D_ID" D
wait_for "! alive $WRITER_D" 10 || setup_fail "the writer $WRITER_D did not end"
if wait_for "! alive $RUN_D" 20; then wait "$RUN_D"; say "D: run client exited $?"; RUN_D=""; fi
say "D: writers now: [$(store_writers | tr '\n' ' ')]; $(store_row "$SID_D" | tr '\n' ' ')"
grep -qx "$SERVICE_PID" <<< "$(store_writers)" || setup_fail "the service $SERVICE_PID no longer holds $DB"
[[ "$(store_state "$SID_D")" == busy ]] || setup_fail "$SID_D is not busy after the kill -9 of its writer"
check D4 "private writer killed while the service holds the store" "$SID_D" notlive "$WAIT"

# B proves the path without the plugin.
"$VH" hage hook uninstall --agent opencode > "$OUT/uninstall.txt" 2>&1 || setup_fail "hook uninstall; see $OUT/uninstall.txt"

# --- B: a turn in a private writer, then a kill -9 of that writer ------------------------------
oc 30 service stop > "$OUT/service-stop-b.txt" 2>&1
wait_for "! alive $SERVICE_PID" "$WAIT" || setup_fail "the scratch service $SERVICE_PID did not stop"
SERVICE_STARTED=""
wait_for '[[ -z "$(store_writers)" ]]' "$WAIT" || setup_fail "the store still has a writer: $(store_writers)"
say "B: the scratch service stopped; the store has no writer"

SHELLS=$(shell_calls)
"${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "RUN:sleep 40" > "$HV_ROOT/oc-b-run.out" 2>&1 < /dev/null &
RUN_B=$!
SID_B=""
wait_for 'SID_B=$(newest_busy_session "$SID_A" "$SID_F" "$SID_E" "$SID_G" "$SID_D"); [[ -n "$SID_B" ]]' "$WAIT" || setup_fail "turn B never made a busy row"
wait_for '(( $(shell_calls) > SHELLS ))' "$WAIT" || setup_fail "turn B never called the shell tool"
CLIENT_B=$(children "$RUN_B" | head -1)
WRITER_B=$(store_writers | head -1)
argv_of "$CLIENT_B" | grep -q ' run ' || setup_fail "no run client under $RUN_B"
[[ "$(store_writers | wc -l | tr -d ' ')" == 1 ]] || setup_fail "more than one writer: $(store_writers | tr '\n' ' ')"
argv_of "$WRITER_B" | grep -q 'serve --stdio' || setup_fail "the writer is not serve --stdio: $(argv_of "$WRITER_B")"
WRITER_B_ID=$(ident "$WRITER_B")
[[ "$(ps -o ppid= -p "$WRITER_B" | tr -d ' ')" == "$CLIENT_B" ]] || setup_fail "the writer $WRITER_B is not a child of the run client $CLIENT_B"
say "B: session $SID_B busy; run client $CLIENT_B; its only writer: $(ps -ww -o pid=,ppid=,command= -p "$WRITER_B")"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_B" -v c="$CLIENT_B" -v w="$WRITER_B" '$1==a || $2==a || $2==c || $2==w'; } > "$OUT/B-processes.txt"
check B1 "private writer turn" "$SID_B" live "$LIVE_WAIT" '[[ "$(store_state "$SID_B")" == busy ]]'

record_tree "$RUN_B"
kill9 "$WRITER_B" "$WRITER_B_ID" B
wait_for "! alive $WRITER_B" 10 || setup_fail "the writer $WRITER_B did not end"
if wait_for "! alive $RUN_B" 20; then wait "$RUN_B"; RUN_B=""; else say "B: the run client still runs after its writer died"; fi
say "B: writers now: [$(store_writers | tr '\n' ' ')]; $(store_row "$SID_B" | tr '\n' ' ')"
if [[ "$(store_state "$SID_B")" == busy ]]; then
  echo "PASS B2 store: $SID_B still busy after kill -9 of its writer (time_busy > coalesce(time_idle, -1))"
else
  echo "FAIL B2 store: $SID_B is not busy after kill -9 of its writer ($(store_state "$SID_B"))"
  FAILS=$((FAILS + 1))
fi
check B3 "writer killed" "$SID_B" notlive "$WAIT"

if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1
