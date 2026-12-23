#!/usr/bin/env bash
# The #1011 done check: does hage tell which OpenCode sessions are live, with a real OpenCode in an
# isolated vh instance and a scripted local model? See ../features/opencode.md.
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
FAKEMODEL_PID="" SERVICE_STARTED="" SERVICE_PID="" RUN_A="" RUN_B=""
FAILS=0 LEFT_OVER=0

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
oc() { local t="$1"; shift; (cd "$WORK" && "${OC_ENV[@]}" timeout "$t" "$OC" "$@"); }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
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
newest_busy_session() {
  sqlite3 -readonly "$DB" "select id from session_v2 where parent_id is null and time_busy is not null
    and time_busy > coalesce(time_idle, -1) and id != '${1:-}' order by time_created desc limit 1" 2>/dev/null || true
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

# Sweeps until the row's state is what `want` asks (live: exactly "live, no terminal"; notlive: a
# row whose state does not start with "live"), or the wait ends. `hold` is a condition that must
# stay true while it polls (the turn still busy), so a slow sweep cannot pass on a later state.
check() {
  local id="$1" step="$2" sid="$3" want="$4" limit="$5" hold="${6:-true}" n=0 ok=0
  local end=$((SECONDS + limit))
  while :; do
    n=$((n + 1))
    sweep_and_read "$id" "$sid" "$n"
    case "$want" in
      live) [[ "$STATE" == "live, no terminal" ]] && ok=1 ;;
      notlive) [[ "$STATE" != "(no row)" && "$STATE" != live* ]] && ok=1 ;;
    esac
    (( ok )) && break
    (( SECONDS >= end )) && break
    eval "$hold" || { say "$step: the hold condition ended: $hold"; break; }
    sleep 1
  done
  "$VH" hage ls --all --json > "$OUT/$id-ls.json" 2>/dev/null
  local fields
  fields=$(python3 - "$OUT/$id-ls.json" "$sid" <<'PY'
import json, sys
rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId") == sys.argv[2]]
r = rows[0] if rows else {}
print(", ".join(f"{k}={r.get(k)!r}" for k in ("live", "noTerminal", "liveness", "livenessReason")))
PY
  )
  local label="$step: $sid expected not live"
  [[ $want == live ]] && label="$step: $sid expected \"live, no terminal\""
  if (( ok )); then
    echo "PASS $id $label; hage ls state \"$STATE\" ($fields)"
  else
    echo "FAIL $id $label; hage ls state \"$STATE\" ($fields)"
    FAILS=$((FAILS + 1))
  fi
}

started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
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

instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/.local/share " | grep -v grep | awk '{print $1}'
}

cleanup() {
  local rc=$? p
  trap - EXIT
  say "cleanup"
  if [[ -n "$SERVICE_STARTED" ]]; then
    oc 30 service stop > "$OUT/service-stop.txt" 2>&1
    if [[ -n "$SERVICE_PID" ]] && alive "$SERVICE_PID" && argv_of "$SERVICE_PID" | grep -q 'serve --service'; then
      wait_for "! alive $SERVICE_PID" 10 || kill -TERM "$SERVICE_PID"
    fi
  fi
  [[ -n "$RUN_A" ]] && record_tree "$RUN_A"
  [[ -n "$RUN_B" ]] && record_tree "$RUN_B"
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
SERVICE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
[[ "$SERVICE_PORT" != 49374 ]] || setup_fail "the free port is OpenCode's default port"
oc 30 service set port "$SERVICE_PORT" > "$OUT/service-set.txt" 2>&1 || setup_fail "service set port; see $OUT/service-set.txt"
[[ "$(oc 30 service get port 2>/dev/null | tr -d '[:space:]')" == "$SERVICE_PORT" ]] || setup_fail "service get port is not $SERVICE_PORT"
SERVICE_STARTED=1
oc 60 service start > "$OUT/service-start.txt" 2>&1 || setup_fail "service start; see $OUT/service-start.txt"
say "service start: $(cat "$OUT/service-start.txt")"
wait_for '[[ -n "$(store_writers)" ]]' "$WAIT" || setup_fail "no OpenCode process holds $DB"
SERVICE_PID=$(store_writers | head -1)
argv_of "$SERVICE_PID" | grep -q 'serve --service' || setup_fail "the store writer is not the service: $(argv_of "$SERVICE_PID")"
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

# --- C: the same session after its turn ends cleanly ------------------------------------------
wait_for "! alive $RUN_A" 60 || setup_fail "turn A did not end"
wait "$RUN_A"; say "A: run client exited $?"
RUN_A=""
wait_for '[[ "$(store_state "$SID_A")" == idle ]]' "$WAIT" || setup_fail "session $SID_A did not go idle"
say "C: $(store_row "$SID_A" | tr '\n' ' ')"
check C "after a clean turn end" "$SID_A" notlive "$WAIT"

# --- B: a turn in a private writer, then a kill -9 of that writer ------------------------------
oc 30 service stop > "$OUT/service-stop-b.txt" 2>&1
wait_for "! alive $SERVICE_PID" "$WAIT" || setup_fail "the scratch service $SERVICE_PID did not stop"
SERVICE_STARTED=""
wait_for '[[ -z "$(store_writers)" ]]' "$WAIT" || setup_fail "the store still has a writer: $(store_writers)"
say "B: the scratch service stopped; the store has no writer"

"${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "RUN:sleep 40" > "$HV_ROOT/oc-b-run.out" 2>&1 < /dev/null &
RUN_B=$!
SID_B=""
wait_for 'SID_B=$(newest_busy_session "$SID_A"); [[ -n "$SID_B" ]]' "$WAIT" || setup_fail "turn B never made a busy row"
wait_for '[[ $(grep -c "\"shell\"" "$HV_ROOT/oc-fakemodel.jsonl") -ge 2 ]]' "$WAIT" || setup_fail "turn B never called the shell tool"
CLIENT_B=$(children "$RUN_B" | head -1)
WRITER_B=$(store_writers | head -1)
argv_of "$CLIENT_B" | grep -q ' run ' || setup_fail "no run client under $RUN_B"
[[ "$(store_writers | wc -l | tr -d ' ')" == 1 ]] || setup_fail "more than one writer: $(store_writers | tr '\n' ' ')"
argv_of "$WRITER_B" | grep -q 'serve --stdio' || setup_fail "the writer is not serve --stdio: $(argv_of "$WRITER_B")"
[[ "$(ps -o ppid= -p "$WRITER_B" | tr -d ' ')" == "$CLIENT_B" ]] || setup_fail "the writer $WRITER_B is not a child of the run client $CLIENT_B"
say "B: session $SID_B busy; run client $CLIENT_B; its only writer: $(ps -ww -o pid=,ppid=,command= -p "$WRITER_B")"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$RUN_B" -v c="$CLIENT_B" -v w="$WRITER_B" '$1==a || $2==a || $2==c || $2==w'; } > "$OUT/B-processes.txt"
check B1 "private writer turn" "$SID_B" live "$LIVE_WAIT" '[[ "$(store_state "$SID_B")" == busy ]]'

argv_of "$WRITER_B" | grep -q 'serve --stdio' || setup_fail "pid $WRITER_B is no longer the writer"
record_tree "$RUN_B"
say "B: kill -9 $WRITER_B ($(argv_of "$WRITER_B"))"
kill -9 "$WRITER_B"
wait_for "! alive $WRITER_B" 10 || setup_fail "the writer $WRITER_B did not end"
wait_for "! alive $RUN_B" 20 || say "B: the run client still runs after its writer died"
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
